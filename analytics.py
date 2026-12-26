"""
analytics.py: turns stored holdings and market.py prices into the figures each
screen shows. Every number in the web app is computed here, from one set of
quotes, so the screens agree with each other.
"""

import datetime as dt
import math

import numpy as np

import database
import market
import mix_optimiser as mix_math
import risk_measures as risk_math
import spread_rules as rules_math
import backtests
import seed
from config import (MIX, PREDICTION, RISK, SPREAD, WATCHLIST, coin_name,
                    symbol_for)

YEAR = MIX["annualise"]
MARKET_PROXY = "bitcoin"      # beta and the stress scenarios are measured against it
MAX_COMPARED = 10             # coins in the correlation grid and the mix search


def num(value, digits: int = 4):
    """A JSON-safe number: None rather than NaN or infinity."""
    if value is None or not math.isfinite(value):
        return None
    return round(float(value), digits)


def _returns(prices) -> np.ndarray:
    p = np.asarray(prices, dtype=float)
    return np.diff(p) / p[:-1]


def watchlist_ids(user_id: int) -> list:
    rows = database.get_user_watchlist(user_id)
    return [r["coin_id"] for r in rows] or list(WATCHLIST)


def _coins(user_id: int) -> list:
    """Holdings first, then the rest of the watchlist."""
    held = [r["coin_id"] for r in database.get_portfolio(user_id)]
    return list(dict.fromkeys(held + watchlist_ids(user_id)))


class Book:
    """One request's view of the market for one user."""

    def __init__(self, user_id: int, extra: list = ()):
        self.user_id = user_id
        self.rows = database.get_portfolio(user_id)
        self.held = [r["coin_id"] for r in self.rows]
        self.coins = list(dict.fromkeys(self.held + watchlist_ids(user_id) + list(extra)))
        self.quotes = market.get_quotes(self.coins)
        self._histories = None

    def symbol(self, coin_id: str) -> str:
        quote = self.quotes.get(coin_id)
        return quote["symbol"] if quote else symbol_for(coin_id)

    def name(self, coin_id: str) -> str:
        quote = self.quotes.get(coin_id)
        return quote["name"] if quote else coin_name(coin_id)

    def source(self) -> dict:
        return market.describe_source(self.quotes)

    def series(self, coin_ids: list, days: int = YEAR):
        """(dates, {coin_id: closes}, coins_left_out), ending at today's price."""
        if self._histories is None:
            wanted = list(dict.fromkeys(self.coins + [MARKET_PROXY]))
            self._histories = market.get_histories(wanted)
        histories = {cid: self._histories.get(cid, []) for cid in coin_ids}
        quotes = {cid: self.quotes[cid] for cid in coin_ids if cid in self.quotes}
        return market.align(histories, days, quotes)

    # ── Holdings ──

    def portfolio(self) -> dict:
        positions = []
        for row in self.rows:
            cid = row["coin_id"]
            quote = self.quotes.get(cid)
            cost = row["amount"] * row["avg_buy"]
            price = quote["price"] if quote else None
            value = row["amount"] * price if price else None
            positions.append({
                "coin_id": cid, "symbol": self.symbol(cid), "name": self.name(cid),
                "amount": row["amount"], "avg_buy": row["avg_buy"],
                "price": price, "change_24h": quote["change_24h"] if quote else None,
                "value": num(value, 2), "cost": num(cost, 2),
                "pnl": None if value is None else num(value - cost, 2),
                "pnl_pct": None if value is None or not cost else num((value / cost - 1) * 100, 2),
            })

        priced = [p for p in positions if p["value"] is not None]
        value = sum(p["value"] for p in priced)
        cost = sum(p["cost"] for p in priced)
        day = sum(p["value"] - p["value"] / (1 + p["change_24h"] / 100)
                  for p in priced if p["change_24h"] > -100)
        for p in positions:
            p["share"] = num(p["value"] / value * 100, 2) if value and p["value"] is not None else None
        positions.sort(key=lambda p: -(p["value"] or 0))
        return {
            "positions": positions,
            "totals": {
                "value": num(value, 2), "cost": num(cost, 2), "pnl": num(value - cost, 2),
                "pnl_pct": num((value / cost - 1) * 100, 2) if cost else None,
                "day_change": num(day, 2),
                "day_change_pct": num(day / (value - day) * 100, 2) if value - day > 0 else None,
                "unpriced": [p["symbol"] for p in positions if p["value"] is None],
            },
        }

    def value_series(self):
        """What today's holdings would have been worth on each past day."""
        amounts = {r["coin_id"]: r["amount"] for r in self.rows if r["coin_id"] in self.quotes}
        dates, prices, missing = self.series(list(amounts))
        if not prices:
            return [], np.array([]), missing
        values = sum(amounts[cid] * np.asarray(prices[cid]) for cid in prices)
        return dates, values, missing

    # ── Per coin ──

    def coin_stats(self, coin_id: str):
        dates, prices, _ = self.series([coin_id])
        if not prices or len(dates) < market.MIN_POINTS:
            return None
        closes = prices[coin_id]
        daily = _returns(closes) * 100
        vol_day = float(np.std(daily, ddof=1))
        vol_year = vol_day * math.sqrt(YEAR)
        mean_year = float(np.mean(daily)) * YEAR
        tier = ("lower" if vol_day < RISK["volatility_low"]
                else "high" if vol_day > RISK["volatility_high"] else "medium")
        return {
            "coin_id": coin_id, "symbol": self.symbol(coin_id), "name": self.name(coin_id),
            "held": coin_id in self.held,
            "days": len(dates) - 1,
            "volatility_pct": num(vol_year, 1),
            "max_drawdown_pct": num(risk_math.max_drawdown(closes), 1),
            "return_pct": num((closes[-1] / closes[0] - 1) * 100, 1),
            "sharpe": num((mean_year - RISK["risk_free_rate"] * 100) / vol_year, 2)
            if vol_year else None,
            "var_pct": num(risk_math.VaR(daily.tolist(), RISK["var_confidence"]), 2),
            "beta": num(self.beta(coin_id), 2),
            "tier": tier,
        }

    def beta(self, coin_id: str):
        if coin_id == MARKET_PROXY:
            return 1.0
        dates, prices, missing = self.series([coin_id, MARKET_PROXY])
        if missing or len(dates) < market.MIN_POINTS:
            return None
        coin, proxy = _returns(prices[coin_id]), _returns(prices[MARKET_PROXY])
        variance = float(np.var(proxy, ddof=1))
        return float(np.cov(coin, proxy)[0, 1]) / variance if variance else None


# ── Screens ───────────────────────────────────────────────────────────────────

def overview(user_id: int) -> dict:
    alert_coins = [a["coin_id"] for a in database.get_price_alerts(user_id=user_id)]
    book = Book(user_id, extra=alert_coins)
    # Alerts only fire against current prices, never against the saved snapshot.
    live = {cid: q["price"] for cid, q in book.quotes.items() if q["source"] == "live"}
    fired = database.check_and_fire_alerts(live, user_id)
    threshold = RISK["alert_threshold_pct"]
    watched = watchlist_ids(user_id)
    ticker = [{"coin_id": cid, "symbol": book.symbol(cid), "price": book.quotes[cid]["price"],
               "change_24h": book.quotes[cid]["change_24h"]}
              for cid in watched if cid in book.quotes]
    return {
        "source": book.source(), **book.portfolio(), "ticker": ticker,
        "movers": [t for t in ticker if abs(t["change_24h"]) >= threshold],
        "move_threshold_pct": threshold,
        "fired": [{"symbol": a["symbol"], "condition": a["condition"], "target": a["target"],
                   "price": a["current_price"]} for a in fired],
    }


def risk(user_id: int) -> dict:
    book = Book(user_id)
    portfolio = book.portfolio()
    out = {"source": book.source(), "totals": portfolio["totals"],
           "empty": not portfolio["positions"], "confidence": RISK["var_confidence"]}

    dates, values, missing = book.value_series()
    out["left_out"] = [book.symbol(cid) for cid in missing]
    if len(dates) >= market.MIN_POINTS and values[-1] > 0:
        peaks = np.maximum.accumulate(values)
        drawdown = (values / peaks - 1) * 100
        trough = int(np.argmin(drawdown))
        peak = int(np.argmax(values[:trough + 1]))
        daily = (_returns(values) * 100).tolist()
        var = risk_math.VaR(daily, RISK["var_confidence"])
        cvar = risk_math.CVaR(daily, RISK["var_confidence"])
        current = float(values[-1])
        out["series"] = {"dates": dates,
                         "values": [num(v, 2) for v in values],
                         "drawdown": [num(d, 2) for d in drawdown]}
        out["headline"] = {
            "max_drawdown_pct": num(-drawdown[trough], 1),
            "current_drawdown_pct": num(-drawdown[-1], 1),
            "peak_date": dates[peak], "trough_date": dates[trough],
            "peak_value": num(values[peak], 2), "trough_value": num(values[trough], 2),
            "fall_usd": num(values[peak] - values[trough], 2),
            "days": len(dates) - 1,
        }
        out["measures"] = {
            "var_pct": num(var, 2), "var_usd": num(current * var / 100, 2),
            "cvar_pct": num(cvar, 2), "cvar_usd": num(current * cvar / 100, 2),
            "volatility_pct": num(float(np.std(daily, ddof=1)) * math.sqrt(YEAR), 1),
        }

    ranking = [s for s in (book.coin_stats(cid) for cid in book.coins) if s]
    shares = {p["coin_id"]: p["share"] for p in portfolio["positions"]}
    for row in ranking:
        row["share"] = shares.get(row["coin_id"])
    out["ranking"] = sorted(ranking, key=lambda r: -r["volatility_pct"])
    out["correlation"] = correlation(book, [r["coin_id"] for r in ranking])
    out["stress"] = stress(book, portfolio)
    return out


def correlation(book: Book, coin_ids: list) -> dict:
    """How closely each pair of coins has moved together (daily returns)."""
    wanted = sorted(coin_ids, key=lambda cid: cid not in book.held)[:MAX_COMPARED]
    dates, prices, _ = book.series(wanted)
    coins = [cid for cid in wanted if cid in prices]
    if len(coins) < 2 or len(dates) < market.MIN_POINTS:
        return {"symbols": [], "matrix": [], "days": 0}
    with np.errstate(invalid="ignore", divide="ignore"):
        matrix = np.corrcoef(np.array([_returns(prices[cid]) for cid in coins]))
    return {"symbols": [book.symbol(cid) for cid in coins],
            "matrix": [[num(v, 2) for v in row] for row in matrix],
            "days": len(dates) - 1}


def stress(book: Book, portfolio: dict) -> list:
    """Each scenario is a move in Bitcoin; a holding moves by its beta times that."""
    held = [(p, book.beta(p["coin_id"])) for p in portfolio["positions"] if p["value"]]
    total = portfolio["totals"]["value"]
    if not held or not total:
        return []
    out = []
    for key, move in SPREAD["stress_scenarios"].items():
        change = sum(p["value"] * max((1.0 if b is None else b) * move, -100) / 100
                     for p, b in held)
        out.append({"key": key, "name": key.replace("_", " "), "bitcoin_move_pct": move,
                    "change_usd": num(change, 2), "change_pct": num(change / total * 100, 1),
                    "value_after": num(total + change, 2)})
    return sorted(out, key=lambda s: s["bitcoin_move_pct"])


def simulate(user_id: int, sims: int) -> dict:
    """Resample whole past days of the portfolio's returns to build possible
    paths. The same holdings and data give the same result."""
    book = Book(user_id)
    out = {"source": book.source(), "sims": sims, "days": SPREAD["monte_carlo_days"]}
    dates, values, missing = book.value_series()
    out["left_out"] = [book.symbol(cid) for cid in missing]
    if len(dates) < market.MIN_POINTS or values[-1] <= 0:
        return {**out, "empty": True}

    daily = _returns(values)
    start, days = float(values[-1]), out["days"]
    rng = np.random.default_rng(20240101)
    paths = start * np.cumprod(1 + daily[rng.integers(0, len(daily), (sims, days))], axis=1)
    paths = np.hstack([np.full((sims, 1), start), paths])
    levels = (5, 25, 50, 75, 95)
    bands = np.percentile(paths, levels, axis=0)
    final = paths[:, -1]
    return {
        **out, "empty": False, "start": num(start, 2), "history_days": len(daily),
        "bands": {f"p{level}": [num(v, 2) for v in row] for level, row in zip(levels, bands)},
        "end": {f"p{level}": num(bands[i][-1], 2) for i, level in enumerate(levels)},
        "chance_below_start_pct": num(float(np.mean(final < start)) * 100, 1),
    }


def mixes(user_id: int) -> dict:
    """Past-year mean-variance analysis of the held coins (or the watchlist when
    fewer than two are held)."""
    book = Book(user_id)
    positions = {p["coin_id"]: p for p in book.portfolio()["positions"] if p["value"]}
    basis = "holdings" if len(positions) >= 2 else "watchlist"
    wanted = (list(positions) if basis == "holdings" else book.coins)[:MAX_COMPARED]
    dates, prices, _ = book.series(wanted)
    coins = [cid for cid in wanted if cid in prices]
    out = {"source": book.source(), "basis": basis,
           "risk_free_pct": num(MIX["risk_free_rate"] * 100, 2)}
    if len(coins) < 2 or len(dates) < market.MIN_POINTS:
        return {**out, "error": "At least two coins with a month of price history are needed."}

    _, mean, cov = mix_math.compute_covariance_matrix({c: _returns(prices[c]) for c in coins})
    mean, cov = mean * YEAR, cov * YEAR
    floor = MIX["min_weight"] if len(coins) * MIX["min_weight"] <= 1 else 0.0
    rf = MIX["risk_free_rate"]
    symbols = [book.symbol(cid) for cid in coins]

    def shape(mix):
        return {"return_pct": num(mix["exp_ret"] * 100, 1),
                "risk_pct": num(mix["exp_risk"] * 100, 1),
                "sharpe": num(mix["sharpe"], 2),
                "weights": [{"symbol": s, "pct": num(w * 100, 1)}
                            for s, w in zip(symbols, mix["weights"])]}

    named = {
        "lowest_risk": shape(mix_math.min_volatility_portfolio(mean, cov, rf, floor)),
        "best_return": shape(mix_math.max_return_portfolio(mean, cov, rf, floor)),
    }
    # With no coin ahead of cash, "best return per unit of risk" has no meaning.
    if float(np.max(mean)) > rf:
        named["best_ratio"] = shape(mix_math.max_sharpe_portfolio(mean, cov, rf, floor))

    held_value = sum(positions[c]["value"] for c in coins if c in positions)
    if held_value:
        weights = np.array([positions[c]["value"] / held_value if c in positions else 0.0
                            for c in coins])
        ret = float(weights @ mean)
        vol = float(mix_math._portfolio_volatility(weights, cov))
        named["yours"] = shape({"weights": weights, "exp_ret": ret, "exp_risk": vol,
                                "sharpe": (ret - rf) / vol if vol else 0.0})

    return {
        **out, "days": len(dates) - 1, "floor_pct": num(floor * 100, 1),
        "mixes": named,
        "frontier": [{"risk_pct": num(p["exp_risk"] * 100, 2),
                      "return_pct": num(p["exp_ret"] * 100, 2)}
                     for p in mix_math.efficient_frontier(mean, cov, rf, None, floor)],
        "assets": [{"symbol": s, "risk_pct": num(math.sqrt(cov[i][i]) * 100, 1),
                    "return_pct": num(mean[i] * 100, 1)}
                   for i, s in enumerate(symbols)],
    }


def rules(user_id: int) -> dict:
    book = Book(user_id)
    positions = [p for p in book.portfolio()["positions"] if p["value"]]
    volatility = {}
    for p in positions:
        stats = book.coin_stats(p["coin_id"])
        if stats:
            volatility[p["coin_id"]] = stats["volatility_pct"]
    allocation = {p["coin_id"]: p["share"] for p in positions}
    symbols = {p["coin_id"]: p["symbol"] for p in positions}
    target = rules_math.risk_parity_target(volatility)
    return {
        "source": book.source(),
        "cap_pct": SPREAD["max_single_alloc_pct"],
        "floor_pct": SPREAD["min_single_alloc_pct"],
        "drift_points": SPREAD["rebalance_drift_pct"],
        "rows": [{"symbol": symbols[cid], "share": share, "target": target.get(cid),
                  "volatility_pct": volatility.get(cid)} for cid, share in allocation.items()],
        "findings": [{"symbol": symbols[f["coin_id"]], "rule": f["rule"], "text": f["text"]}
                     for f in rules_math.check_rules(allocation, target, symbols)],
    }


def signals(user_id: int) -> dict:
    book = Book(user_id)
    rows = []
    for cid in book.coins:
        dates, prices, _ = book.series([cid])
        if cid not in prices:
            continue
        reading = risk_math.signals(prices[cid])
        if reading:
            rows.append({"coin_id": cid, "symbol": book.symbol(cid), **reading,
                         "forecast": risk_math.forecast(prices[cid]) or None})
    return {"source": book.source(), "rows": rows,
            "test_days": PREDICTION["test_days"]}


def coin(user_id: int, coin_id: str):
    book = Book(user_id, extra=[coin_id])
    quote = book.quotes.get(coin_id)
    if not quote:
        return None
    dates, prices, _ = book.series([coin_id])
    closes = prices.get(coin_id, [])
    bands = risk_math.bollinger_bands(closes, PREDICTION["bollinger_period"],
                                      PREDICTION["bollinger_std"])
    note = database.get_coin_notes(user_id).get(coin_id, {})

    def line(values):
        return [num(v, 8) for v in values]

    return {
        "source": book.source(), "coin_id": coin_id,
        "symbol": quote["symbol"], "name": quote["name"], "price": quote["price"],
        "change_24h": quote["change_24h"], "note": note.get("note", ""),
        "dates": dates, "prices": line(closes),
        "average_short": line(risk_math.moving_average(closes, PREDICTION["ma_short_window"])),
        "average_long": line(risk_math.moving_average(closes, PREDICTION["ma_long_window"])),
        "band_upper": line(bands["upper"]), "band_lower": line(bands["lower"]),
        "stats": book.coin_stats(coin_id),
    }


def backtest(user_id: int, coin_id: str, strategy: str, short_w: int, long_w: int,
             capital: float):
    book = Book(user_id, extra=[coin_id])
    if coin_id not in book.quotes:
        return None
    dates, prices, _ = book.series([coin_id])
    closes = prices.get(coin_id, [])
    result = backtests.run(strategy, closes, short_w, long_w, capital)
    if "error" in result:
        return {"error": result["error"]}
    hold = backtests.backtest_buy_and_hold(closes, capital)

    def summary(r):
        return {key: num(r[key], 2) for key in
                ("final_value", "total_return", "max_drawdown", "total_trades", "win_rate")}

    trades = [{"bought": dates[t["idx"]], "buy_price": num(t["price"], 8),
               "sold": dates[t["sell_idx"]], "sell_price": num(t["sell_price"], 8),
               "profit": num(t["pnl"], 2), "buy_index": t["idx"], "sell_index": t["sell_idx"]}
              for t in result["trades"]]
    still_open = result["open_position"]
    return {
        "source": book.source(), "symbol": book.symbol(coin_id), "strategy": strategy,
        "capital": capital, "dates": dates, "equity": result["equity"],
        "hold_equity": hold["equity"], "result": summary(result), "hold": summary(hold),
        "trades": trades,
        "open_since": {"date": dates[still_open["idx"]], "index": still_open["idx"]}
        if still_open else None,
    }


def _day_label(iso: str) -> str:
    d = dt.date.fromisoformat(iso)
    return f"{d.day} {d:%b %Y}"


def example_drawdown() -> dict:
    """The landing page chart: how far the example portfolio has been below its
    highest point, day by day, from stored closes. Needs no network."""
    amounts = {cid: amount for cid, amount, _ in seed.POSITIONS}
    dates, prices, _ = market.align(market.stored_histories(list(amounts)), YEAR)
    if len(dates) < market.MIN_POINTS:
        return {}
    values = sum(amounts[cid] * np.asarray(prices[cid]) for cid in prices)
    drawdown = (values / np.maximum.accumulate(values) - 1) * 100
    trough = int(np.argmin(drawdown))
    return {
        "from": dates[0], "to": dates[-1],
        "from_label": _day_label(dates[0]), "to_label": _day_label(dates[-1]),
        "deepest_label": _day_label(dates[trough]),
        "drawdown": [num(d, 2) for d in drawdown],
        "deepest_pct": num(-drawdown[trough], 1), "deepest_date": dates[trough],
        "deepest_index": trough, "now_pct": num(-drawdown[-1], 1),
        "coins": [symbol_for(cid) for cid in prices],
    }


def report_rows(user_id: int) -> list:
    """Holdings with their risk figures, for the CSV download."""
    book = Book(user_id)
    rows = []
    for p in book.portfolio()["positions"]:
        stats = book.coin_stats(p["coin_id"]) or {}
        rows.append({
            "coin": p["symbol"], "amount": p["amount"], "average_buy_usd": p["avg_buy"],
            "price_usd": p["price"], "value_usd": p["value"], "profit_usd": p["pnl"],
            "share_pct": p["share"], "annual_volatility_pct": stats.get("volatility_pct"),
            "max_drawdown_pct": stats.get("max_drawdown_pct"),
            "one_day_var_95_pct": stats.get("var_pct"),
            "price_source": book.source()["label"],
        })
    return rows
