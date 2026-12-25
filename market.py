"""
market.py: the single source of prices.

Every screen reads from here, so the ticker, the cards and the totals agree.
Order of preference: CoinGecko, the last good CoinGecko response held in the
database, then the snapshot committed in data/market_snapshot.json. Nothing is
ever invented: a coin with no data has no price.
"""

import json
import logging
import math
import threading
import time
from datetime import datetime, timezone

import requests

import database
from config import MARKET, coin_name

log = logging.getLogger(__name__)

_lock = threading.Lock()
_snapshot = None
_retry_after = 0.0


def snapshot() -> dict:
    """The committed market snapshot: {taken_at, quotes, history}."""
    global _snapshot
    if _snapshot is None:
        try:
            with open(MARKET["snapshot_file"], encoding="utf-8") as f:
                _snapshot = json.load(f)
        except (OSError, ValueError):
            log.warning("No usable market snapshot at %s", MARKET["snapshot_file"])
            _snapshot = {"taken_at": "", "quotes": {}, "history": {}}
    return _snapshot


def _get(path: str, params: dict = None):
    """One CoinGecko request. Returns None on any failure, and backs off."""
    global _retry_after
    if MARKET["offline"] or time.time() < _retry_after:
        return None
    headers = {"Accept": "application/json", "User-Agent": MARKET["user_agent"]}
    if MARKET["api_key"]:
        headers["x-cg-demo-api-key"] = MARKET["api_key"]
    try:
        response = requests.get(MARKET["base_url"] + path, params=params, headers=headers,
                                timeout=MARKET["timeout_sec"])
        if response.status_code == 429:
            _retry_after = time.time() + 60
            return None
        if response.status_code == 404:
            return None  # an unknown coin says nothing about the service
        response.raise_for_status()
        return response.json()
    except (requests.RequestException, ValueError) as error:
        _retry_after = time.time() + 15
        log.warning("CoinGecko request failed: %s", type(error).__name__)
        return None


def _positive(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Quotes ────────────────────────────────────────────────────────────────────

def _fetch_quotes(coin_ids: list) -> dict:
    data = _get("/coins/markets", {"vs_currency": "usd", "ids": ",".join(coin_ids),
                                   "per_page": len(coin_ids), "sparkline": "false"})
    if not isinstance(data, list):
        return {}
    quotes = {}
    for c in data:
        if not _positive(c.get("current_price")):
            continue
        change = c.get("price_change_percentage_24h")
        quotes[c["id"]] = {
            "symbol": str(c.get("symbol", "")).upper(),
            "name": c.get("name") or coin_name(c["id"]),
            "price": c["current_price"],
            "change_24h": round(change, 4)
            if isinstance(change, (int, float)) and math.isfinite(change) else 0.0,
            "market_cap": c.get("market_cap") or 0, "volume": c.get("total_volume") or 0,
        }
    return quotes


def get_quotes(coin_ids) -> dict:
    """{coin_id: {symbol, name, price, change_24h, source, as_of}}. A coin with
    no price anywhere is left out."""
    coin_ids = list(dict.fromkeys(coin_ids))
    if not coin_ids:
        return {}
    now = time.time()
    with _lock:
        cached = database.cache_get_many([f"quote:{cid}" for cid in coin_ids])
        stale = any(f"quote:{cid}" not in cached
                    or now - cached[f"quote:{cid}"][1] >= MARKET["quote_ttl"]
                    for cid in coin_ids)
        if stale:
            # Refresh every requested coin together so their timestamps match.
            for cid, quote in _fetch_quotes(coin_ids).items():
                database.cache_put(f"quote:{cid}", quote, now)
                cached[f"quote:{cid}"] = (quote, now)

    saved = snapshot()
    result = {}
    for cid in coin_ids:
        hit = cached.get(f"quote:{cid}")
        if hit:
            quote, at = hit
            source = "live" if now - at < MARKET["quote_ttl"] * 5 else "cached"
            result[cid] = {**quote, "source": source, "as_of": _iso(at)}
        elif cid in saved["quotes"]:
            result[cid] = {**saved["quotes"][cid], "source": "snapshot",
                           "as_of": saved["taken_at"]}
    return result


def describe_source(quotes: dict) -> dict:
    """What to tell the reader about the figures on screen."""
    if not quotes:
        return {"mode": "none", "as_of": "", "label": "No market data right now"}
    order = {"snapshot": 0, "cached": 1, "live": 2}
    worst = min(quotes.values(), key=lambda q: order[q["source"]])
    mode, as_of = worst["source"], worst["as_of"]
    day, clock = as_of[:10], as_of[11:16]
    label = {"live": f"CoinGecko prices at {clock} UTC",
             "cached": f"CoinGecko unreachable. Prices from {day} {clock} UTC",
             "snapshot": f"Saved CoinGecko prices from {day}, not live"}[mode]
    return {"mode": mode, "as_of": as_of, "label": label}


# ── History ───────────────────────────────────────────────────────────────────

def _fetch_history(coin_id: str) -> list:
    data = _get(f"/coins/{coin_id}/market_chart",
                {"vs_currency": "usd", "days": MARKET["history_days"], "interval": "daily"})
    if not isinstance(data, dict):
        return []
    days = {}
    for stamp, price in data.get("prices", []):
        if _positive(price):
            days[_iso(stamp / 1000)[:10]] = float(f"{price:.8g}")
    return [list(row) for row in sorted(days.items())[-MARKET["history_days"]:]]


def get_histories(coin_ids) -> dict:
    """{coin_id: [(date, close), ...]} oldest first. Refreshes at most
    MARKET['history_batch'] stale series per call; the rest come from the cache
    or the snapshot until a later request."""
    coin_ids = list(dict.fromkeys(coin_ids))
    now = time.time()
    saved = snapshot()
    result, budget = {}, MARKET["history_batch"]
    with _lock:
        cached = database.cache_get_many([f"history:{cid}" for cid in coin_ids])
        for cid in coin_ids:
            hit = cached.get(f"history:{cid}")
            fresh = hit and now - hit[1] < MARKET["history_ttl"]
            have_fallback = bool(hit) or cid in saved["history"]
            # A coin with no data at all is always fetched; a stale one only
            # while the budget lasts.
            if not fresh and (budget > 0 or not have_fallback):
                rows = _fetch_history(cid)
                budget -= 1
                if rows:
                    database.cache_put(f"history:{cid}", rows, now)
                    hit = (rows, now)
            rows = hit[0] if hit else saved["history"].get(cid, [])
            result[cid] = [(d, p) for d, p in rows]
    return result


def stored_histories(coin_ids) -> dict:
    """get_histories without any request to CoinGecko: the cache, else the
    snapshot. For pages that must not wait on the network."""
    cached = database.cache_get_many([f"history:{cid}" for cid in coin_ids])
    result = {}
    for cid in coin_ids:
        hit = cached.get(f"history:{cid}")
        rows = hit[0] if hit else snapshot()["history"].get(cid, [])
        result[cid] = [(d, p) for d, p in rows]
    return result


def get_history(coin_id: str) -> list:
    return get_histories([coin_id])[coin_id]


MIN_POINTS = 30


def aligned(coin_ids, days: int = None, quotes: dict = None):
    """Closes on the dates every coin has in common, as
    (dates, {coin_id: [price, ...]}, coins_left_out). With quotes, a series whose
    last date is not after the quote's date ends at the current price."""
    return align(get_histories(coin_ids), days, quotes)


def align(histories: dict, days: int = None, quotes: dict = None):
    """aligned(), for histories already loaded with get_histories."""
    series = {cid: dict(rows) for cid, rows in histories.items()}
    for cid, quote in (quotes or {}).items():
        points = series.get(cid)
        day = (quote.get("as_of") or "")[:10]
        if points and day and day >= max(points):
            points[day] = quote["price"]
    usable = [cid for cid in series if len(series[cid]) >= MIN_POINTS]
    missing = [cid for cid in series if cid not in usable]
    if not usable:
        return [], {}, missing
    common = set(series[usable[0]])
    for cid in usable[1:]:
        common &= set(series[cid])
    dates = sorted(common)
    if days:
        dates = dates[-(days + 1):]
    return dates, {cid: [series[cid][d] for d in dates] for cid in usable}, missing


# ── Search ────────────────────────────────────────────────────────────────────

def search(query: str) -> list:
    data = _get("/search", {"query": query})
    if isinstance(data, dict):
        found = [{"id": c["id"], "symbol": str(c.get("symbol", "")).upper(),
                  "name": c.get("name", "")} for c in data.get("coins", [])]
    else:  # CoinGecko unavailable: search the coins the snapshot knows
        q = query.lower()
        found = [{"id": cid, "symbol": s["symbol"], "name": s["name"]}
                 for cid, s in snapshot()["quotes"].items()
                 if q in cid or q in s["name"].lower() or q in s["symbol"].lower()]
    return found[:MARKET["search_limit"]]


def trending() -> list:
    data = _get("/search/trending")
    if not isinstance(data, dict):
        return []
    return [{"id": c["item"]["id"], "symbol": c["item"]["symbol"].upper(),
             "name": c["item"]["name"]} for c in data.get("coins", [])[:7]]
