"""
database.py: storage for accounts, holdings, trades, alerts, notes and watchlists.

SQLite by default. Set DATABASE_URL to a postgres:// address to use Postgres.
Price data comes from market.py; the price functions here are thin wrappers that
keep the command line tools working.
"""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from config import DATABASE

DATABASE_URL = DATABASE["url"]
DB_FILE = DATABASE["file"]
_local = threading.local()


def is_postgres() -> bool:
    return DATABASE_URL.startswith(("postgres://", "postgresql://"))


class _Cursor:
    """One small surface over both drivers: execute() with ? placeholders,
    returning a cursor whose rows can be read like dicts."""

    def __init__(self, raw, postgres):
        self._raw = raw
        self._postgres = postgres

    def execute(self, sql, params=()):
        if self._postgres:
            sql = sql.replace("?", "%s")
        cur = self._raw.cursor()
        cur.execute(sql, tuple(params))
        return cur


def _connect():
    if is_postgres():
        import psycopg
        from psycopg.rows import dict_row
        # prepare_threshold=None keeps pooled (pgbouncer) connections working.
        return psycopg.connect(DATABASE_URL, row_factory=dict_row,
                               connect_timeout=8, prepare_threshold=None)
    parent = os.path.dirname(DB_FILE)
    if parent:
        os.makedirs(parent, exist_ok=True)
    raw = sqlite3.connect(DB_FILE, check_same_thread=False, timeout=10)
    raw.row_factory = sqlite3.Row
    raw.execute("PRAGMA journal_mode=WAL")
    raw.execute("PRAGMA synchronous=NORMAL")
    return raw


def _open_connection():
    raw = getattr(_local, "connection", None)
    if raw is not None and getattr(raw, "closed", False):
        raw = None
    if raw is not None and is_postgres():
        # A serverless function can sit idle long enough for the server to hang up.
        if time.monotonic() - getattr(_local, "used_at", 0) > 60:
            try:
                raw.execute("SELECT 1")
                raw.commit()
            except Exception:
                raw = None
    if raw is None:
        raw = _local.connection = _connect()
    _local.used_at = time.monotonic()
    return raw


@contextmanager
def conn():
    """A transaction on this thread's connection: commits on success."""
    raw = _open_connection()
    try:
        yield _Cursor(raw, is_postgres())
        raw.commit()
    except Exception:
        try:
            raw.rollback()
        except Exception:
            _local.connection = None
        raise


def close():
    raw = getattr(_local, "connection", None)
    if raw is not None:
        raw.close()
        _local.connection = None


def _now(offset_seconds: int = 0) -> str:
    when = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return when.strftime("%Y-%m-%d %H:%M:%S")


# ── Schema ────────────────────────────────────────────────────────────────────

_TABLES = """
CREATE TABLE IF NOT EXISTS users (
    id {pk},
    username      TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    salt          TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'Trader',
    avatar        TEXT NOT NULL DEFAULT 'U',
    theme         TEXT NOT NULL DEFAULT 'dark',
    is_demo       INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS portfolio (
    id {pk},
    user_id    INTEGER NOT NULL,
    coin_id    TEXT NOT NULL,
    symbol     TEXT NOT NULL,
    amount     {real} NOT NULL DEFAULT 0,
    avg_buy    {real} NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL DEFAULT {now},
    UNIQUE(user_id, coin_id)
);
CREATE TABLE IF NOT EXISTS trades (
    id {pk},
    user_id    INTEGER NOT NULL,
    coin_id    TEXT NOT NULL,
    symbol     TEXT NOT NULL,
    side       TEXT NOT NULL CHECK(side IN ('buy','sell')),
    amount     {real} NOT NULL,
    price      {real} NOT NULL,
    fee        {real} NOT NULL DEFAULT 0,
    note       TEXT DEFAULT '',
    traded_at  TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS price_alerts (
    id {pk},
    user_id    INTEGER NOT NULL,
    coin_id    TEXT NOT NULL,
    symbol     TEXT NOT NULL,
    condition  TEXT NOT NULL CHECK(condition IN ('above','below')),
    target     {real} NOT NULL,
    note       TEXT DEFAULT '',
    triggered  INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS coin_notes (
    id {pk},
    user_id    INTEGER NOT NULL,
    coin_id    TEXT NOT NULL,
    note       TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT {now},
    UNIQUE(user_id, coin_id)
);
CREATE TABLE IF NOT EXISTS user_watchlist (
    id {pk},
    user_id    INTEGER NOT NULL,
    coin_id    TEXT NOT NULL,
    symbol     TEXT NOT NULL,
    name       TEXT NOT NULL DEFAULT '',
    added_at   TEXT NOT NULL DEFAULT {now},
    UNIQUE(user_id, coin_id)
);
CREATE TABLE IF NOT EXISTS market_cache (
    cache_key  TEXT PRIMARY KEY,
    payload    TEXT NOT NULL,
    fetched_at {real} NOT NULL
);
CREATE TABLE IF NOT EXISTS rate_limits (
    bucket       TEXT PRIMARY KEY,
    hits         INTEGER NOT NULL,
    window_start {real} NOT NULL
);
CREATE TABLE IF NOT EXISTS price_history (
    id {pk},
    coin_id    TEXT NOT NULL,
    symbol     TEXT NOT NULL,
    name       TEXT NOT NULL,
    price_usd  {real} NOT NULL,
    market_cap {real},
    volume_24h {real},
    change_24h {real},
    fetched_at TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS mix_results (
    id {pk},
    label      TEXT NOT NULL,
    coin_ids   TEXT NOT NULL,
    weights    TEXT NOT NULL,
    exp_return {real},
    exp_risk   {real},
    created_at TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS risk_snapshots (
    id {pk},
    coin_id    TEXT NOT NULL,
    volatility {real},
    sharpe     {real},
    max_dd     {real},
    risk_tier  TEXT,
    saved_at   TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS predictions (
    id {pk},
    coin_id       TEXT NOT NULL,
    current_price {real} NOT NULL,
    pred_linreg   TEXT NOT NULL,
    pred_ma       {real} NOT NULL,
    trend         TEXT NOT NULL,
    signal        TEXT NOT NULL,
    saved_at      TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS alerts (
    id {pk},
    coin_id    TEXT NOT NULL,
    alert_type TEXT NOT NULL,
    message    TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT {now}
);
CREATE TABLE IF NOT EXISTS rebalance_log (
    id {pk},
    description TEXT NOT NULL,
    created_at  TEXT NOT NULL DEFAULT {now}
);
CREATE INDEX IF NOT EXISTS idx_portfolio_user ON portfolio(user_id);
CREATE INDEX IF NOT EXISTS idx_trades_user    ON trades(user_id, traded_at);
CREATE INDEX IF NOT EXISTS idx_alerts_user    ON price_alerts(user_id, triggered);
CREATE INDEX IF NOT EXISTS idx_users_demo     ON users(is_demo, created_at)
"""

# Columns that databases created by earlier versions do not have.
_ADDED_COLUMNS = (
    ("portfolio", "user_id INTEGER NOT NULL DEFAULT 1"),
    ("price_alerts", "user_id INTEGER NOT NULL DEFAULT 1"),
    ("trades", "user_id INTEGER NOT NULL DEFAULT 1"),
    ("coin_notes", "user_id INTEGER NOT NULL DEFAULT 1"),
    ("users", "is_demo INTEGER NOT NULL DEFAULT 0"),
)


def _statements():
    if is_postgres():
        dialect = {"pk": "SERIAL PRIMARY KEY", "real": "DOUBLE PRECISION",
                   "now": "to_char(now() at time zone 'utc', 'YYYY-MM-DD HH24:MI:SS')"}
    else:
        dialect = {"pk": "INTEGER PRIMARY KEY AUTOINCREMENT", "real": "REAL",
                   "now": "(datetime('now'))"}
    return [s.strip() for s in _TABLES.format(**dialect).split(";") if s.strip()]


def _migrate():
    for table, column in _ADDED_COLUMNS:
        if is_postgres():
            with conn() as c:
                c.execute(f"ALTER TABLE IF EXISTS {table} ADD COLUMN IF NOT EXISTS {column}")
            continue
        try:
            with conn() as c:
                c.execute(f"ALTER TABLE {table} ADD COLUMN {column}")
        except sqlite3.OperationalError:
            pass  # no such table yet, or the column is already there


def init_db() -> list:
    """Create or upgrade the tables. Returns the ids of any starter accounts
    created just now."""
    _migrate()
    with conn() as c:
        if is_postgres():
            # Two cold starts must not create the same table at the same time.
            c.execute("SELECT pg_advisory_xact_lock(724113)")
        for statement in _statements():
            c.execute(statement)
    return _seed_default_users()


# ── Accounts ──────────────────────────────────────────────────────────────────

# Starter accounts are opt-in: each is created only when its password is supplied.
SEED_ACCOUNTS = (
    ("admin",  "SEED_ADMIN_PASSWORD",  "Admin"),
    ("trader", "SEED_TRADER_PASSWORD", "Trader"),
    ("demo",   "SEED_DEMO_PASSWORD",   "Viewer"),
)
SEED_MIN_PASSWORD_LENGTH = 8
PBKDF2_ROUNDS = 100_000


def _seed_default_users() -> list:
    """On a table with no real users, create the accounts whose password is set
    in the environment. There are no built-in passwords."""
    with conn() as c:
        if c.execute("SELECT COUNT(*) AS n FROM users WHERE is_demo=0").fetchone()["n"]:
            return []
    created = []
    for username, variable, role in SEED_ACCOUNTS:
        password = os.getenv(variable, "")
        if not password:
            continue
        if len(password) < SEED_MIN_PASSWORD_LENGTH:
            print(f"  [DB] {variable} is shorter than {SEED_MIN_PASSWORD_LENGTH} "
                  f"characters; '{username}' was not created")
            continue
        if create_user(username, password, role=role):
            created.append(user_id_for(username))
    return created


def _hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(),
                               PBKDF2_ROUNDS).hex()


def _hash_password_legacy(password: str, salt: str) -> str:
    return hashlib.sha256((password + salt).encode()).hexdigest()


def verify_user(username: str, password: str):
    user = get_user(username)
    if not user or user["is_demo"]:
        return None
    if hmac.compare_digest(_hash_password(password, user["salt"]), user["password_hash"]):
        return user
    if hmac.compare_digest(_hash_password_legacy(password, user["salt"]), user["password_hash"]):
        with conn() as c:
            c.execute("UPDATE users SET password_hash=? WHERE id=?",
                      (_hash_password(password, user["salt"]), user["id"]))
        return user
    return None


def create_user(username: str, password: str, role: str = "Trader",
                is_demo: bool = False) -> bool:
    salt = secrets.token_hex(16)
    with conn() as c:
        cur = c.execute("""
            INSERT INTO users (username,password_hash,salt,role,avatar,is_demo,created_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(username) DO NOTHING
        """, (username, _hash_password(password, salt), salt, role,
              username[:1].upper(), int(is_demo), _now()))
        return cur.rowcount == 1


def get_user(username: str):
    with conn() as c:
        row = c.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    return dict(row) if row else None


def get_user_by_id(user_id: int):
    with conn() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    return dict(row) if row else None


def user_id_for(username: str):
    user = get_user(username)
    return user["id"] if user else None


def update_user_theme(user_id: int, theme: str):
    with conn() as c:
        c.execute("UPDATE users SET theme=? WHERE id=?", (theme, user_id))


_USER_TABLES = ("portfolio", "trades", "price_alerts", "coin_notes", "user_watchlist")


def clear_user_data(user_id: int):
    with conn() as c:
        for table in _USER_TABLES:
            c.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,))


def delete_demo_users(older_than_seconds: int = 24 * 3600) -> int:
    """Remove demo accounts, and everything they own, past their lifetime."""
    cutoff = _now(-older_than_seconds)
    with conn() as c:
        for table in _USER_TABLES:
            c.execute(f"DELETE FROM {table} WHERE user_id IN "
                      f"(SELECT id FROM users WHERE is_demo=1 AND created_at < ?)", (cutoff,))
        return c.execute("DELETE FROM users WHERE is_demo=1 AND created_at < ?",
                         (cutoff,)).rowcount


# ── Rate limiting ─────────────────────────────────────────────────────────────

def rate_limit_hit(bucket: str, limit: int, window: int) -> bool:
    """Count one attempt. True when the bucket is over its limit."""
    now = time.time()
    with conn() as c:
        c.execute("""
            INSERT INTO rate_limits (bucket,hits,window_start) VALUES (?,1,?)
            ON CONFLICT(bucket) DO UPDATE SET
                hits = CASE WHEN rate_limits.window_start < ? THEN 1
                            ELSE rate_limits.hits + 1 END,
                window_start = CASE WHEN rate_limits.window_start < ?
                                    THEN excluded.window_start
                                    ELSE rate_limits.window_start END
        """, (bucket, now, now - window, now - window))
        row = c.execute("SELECT hits FROM rate_limits WHERE bucket=?", (bucket,)).fetchone()
    return row["hits"] > limit


def rate_limit_reset(bucket: str):
    with conn() as c:
        c.execute("DELETE FROM rate_limits WHERE bucket=?", (bucket,))


# ── Market cache ──────────────────────────────────────────────────────────────

def cache_get(key: str):
    """(payload, fetched_at) or None."""
    with conn() as c:
        row = c.execute("SELECT payload, fetched_at FROM market_cache WHERE cache_key=?",
                        (key,)).fetchone()
    return (json.loads(row["payload"]), row["fetched_at"]) if row else None


def cache_get_many(keys: list) -> dict:
    if not keys:
        return {}
    marks = ",".join("?" * len(keys))
    with conn() as c:
        rows = c.execute(f"SELECT cache_key, payload, fetched_at FROM market_cache "
                         f"WHERE cache_key IN ({marks})", keys).fetchall()
    return {r["cache_key"]: (json.loads(r["payload"]), r["fetched_at"]) for r in rows}


def cache_put(key: str, payload, fetched_at: float = None):
    with conn() as c:
        c.execute("""
            INSERT INTO market_cache (cache_key,payload,fetched_at) VALUES (?,?,?)
            ON CONFLICT(cache_key) DO UPDATE SET
                payload=excluded.payload, fetched_at=excluded.fetched_at
        """, (key, json.dumps(payload, separators=(",", ":"), allow_nan=False),
              time.time() if fetched_at is None else fetched_at))


# ── Prices (command line tools) ───────────────────────────────────────────────

def get_prices(coin_ids: list) -> list:
    """Current prices under the CoinGecko field names the command line tools use."""
    import market
    return [{
        "id": cid, "symbol": q["symbol"], "name": q["name"],
        "current_price": q["price"], "market_cap": q.get("market_cap", 0),
        "total_volume": q.get("volume", 0),
        "price_change_percentage_24h": q["change_24h"],
    } for cid, q in market.get_quotes(coin_ids).items()]


def search_coins(query: str) -> list:
    import market
    return market.search(query)


def get_trending() -> list:
    import market
    return market.trending()


def get_history(coin_id: str, limit: int = 365) -> list:
    """Daily closes, newest first."""
    import market
    rows = market.get_history(coin_id)[-limit:]
    return [{"price_usd": p, "change_24h": None, "fetched_at": d}
            for d, p in reversed(rows)]


def save_price(coin: dict):
    save_prices_batch([coin])


def save_prices_batch(coins: list):
    with conn() as c:
        for coin in coins:
            c.execute("""
                INSERT INTO price_history
                    (coin_id,symbol,name,price_usd,market_cap,volume_24h,change_24h,fetched_at)
                VALUES (?,?,?,?,?,?,?,?)
            """, (coin["id"], coin["symbol"], coin["name"], coin["current_price"],
                  coin.get("market_cap"), coin.get("total_volume"),
                  coin.get("price_change_percentage_24h"), _now()))


def cleanup_old_history(retention_days: int = DATABASE["retention_days"]):
    cutoff = _now(-retention_days * 86400)
    with conn() as c:
        c.execute("DELETE FROM price_history WHERE fetched_at < ?", (cutoff,))


# ── Command line reports ──────────────────────────────────────────────────────

def save_mix(label, coin_ids, weights, exp_return, exp_risk):
    with conn() as c:
        c.execute("INSERT INTO mix_results (label,coin_ids,weights,exp_return,exp_risk) "
                  "VALUES (?,?,?,?,?)",
                  (label, json.dumps(coin_ids), json.dumps(weights), exp_return, exp_risk))


def save_risk(coin_id, volatility, sharpe, max_dd, risk_tier):
    with conn() as c:
        c.execute("INSERT INTO risk_snapshots (coin_id,volatility,sharpe,max_dd,risk_tier) "
                  "VALUES (?,?,?,?,?)", (coin_id, volatility, sharpe, max_dd, risk_tier))


def save_prediction(coin_id, current_price, pred_linreg, pred_ma, trend, signal):
    with conn() as c:
        c.execute("INSERT INTO predictions "
                  "(coin_id,current_price,pred_linreg,pred_ma,trend,signal) VALUES (?,?,?,?,?,?)",
                  (coin_id, current_price, json.dumps(pred_linreg), pred_ma, trend, signal))


def save_alert(coin_id, alert_type, message):
    with conn() as c:
        c.execute("INSERT INTO alerts (coin_id,alert_type,message) VALUES (?,?,?)",
                  (coin_id, alert_type, message))


def log_rebalance(description: str):
    with conn() as c:
        c.execute("INSERT INTO rebalance_log (description) VALUES (?)", (description,))


# ── Portfolio ─────────────────────────────────────────────────────────────────

def upsert_position(coin_id, symbol, amount, avg_buy, user_id=1):
    with conn() as c:
        c.execute("""
            INSERT INTO portfolio (user_id,coin_id,symbol,amount,avg_buy,updated_at)
            VALUES (?,?,?,?,?,?)
            ON CONFLICT(user_id,coin_id) DO UPDATE SET
                symbol=excluded.symbol, amount=excluded.amount,
                avg_buy=excluded.avg_buy, updated_at=excluded.updated_at
        """, (user_id, coin_id, symbol, amount, avg_buy, _now()))


def delete_position(coin_id, user_id=1) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM portfolio WHERE coin_id=? AND user_id=?",
                         (coin_id, user_id)).rowcount > 0


def get_portfolio(user_id=1):
    with conn() as c:
        rows = c.execute("SELECT * FROM portfolio WHERE user_id=? ORDER BY id",
                         (user_id,)).fetchall()
    return [dict(r) for r in rows]


# ── Price alerts ──────────────────────────────────────────────────────────────

def add_price_alert(coin_id, symbol, condition, target, note="", user_id=1):
    with conn() as c:
        c.execute("""
            INSERT INTO price_alerts (user_id,coin_id,symbol,condition,target,note,created_at)
            VALUES (?,?,?,?,?,?,?)
        """, (user_id, coin_id, symbol.upper(), condition, float(target), note, _now()))


def get_price_alerts(include_triggered=False, user_id=1):
    where = "" if include_triggered else " AND triggered=0"
    with conn() as c:
        rows = c.execute(f"SELECT * FROM price_alerts WHERE user_id=?{where} ORDER BY id DESC",
                         (user_id,)).fetchall()
    return [dict(r) for r in rows]


def delete_price_alert(alert_id, user_id=1) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM price_alerts WHERE id=? AND user_id=?",
                         (alert_id, user_id)).rowcount > 0


def check_and_fire_alerts(live_prices: dict, user_id: int) -> list:
    """Mark this user's alerts that the given prices satisfy, and return them."""
    fired = []
    with conn() as c:
        rows = c.execute("SELECT * FROM price_alerts WHERE triggered=0 AND user_id=?",
                         (user_id,)).fetchall()
        for row in [dict(r) for r in rows]:
            price = live_prices.get(row["coin_id"])
            if price is None:
                continue
            above = row["condition"] == "above"
            if not (price >= row["target"] if above else price <= row["target"]):
                continue
            if c.execute("UPDATE price_alerts SET triggered=1 WHERE id=? AND triggered=0",
                         (row["id"],)).rowcount:
                fired.append({**row, "triggered": 1, "current_price": price})
    return fired


# ── Trades ────────────────────────────────────────────────────────────────────

def add_trade(user_id, coin_id, symbol, side, amount, price, fee=0, note="", traded_at=None):
    with conn() as c:
        c.execute("""
            INSERT INTO trades (user_id,coin_id,symbol,side,amount,price,fee,note,traded_at)
            VALUES (?,?,?,?,?,?,?,?,?)
        """, (user_id, coin_id, symbol.upper(), side, float(amount), float(price),
              float(fee), note, traded_at or _now()))


def get_trades(user_id=1, coin_id=None, limit=100):
    where, params = "user_id=?", [user_id]
    if coin_id:
        where += " AND coin_id=?"
        params.append(coin_id)
    with conn() as c:
        rows = c.execute(f"SELECT * FROM trades WHERE {where} "
                         f"ORDER BY traded_at DESC, id DESC LIMIT ?", (*params, limit)).fetchall()
    return [dict(r) for r in rows]


def get_realised_pnl(user_id=1):
    """First in, first out realised P&L per coin, fees included."""
    coins = {}
    for t in reversed(get_trades(user_id, limit=10000)):
        c = coins.setdefault(t["coin_id"], {"symbol": t["symbol"], "lots": [],
                                            "realised": 0.0, "bought": 0.0, "sold": 0.0})
        value = t["amount"] * t["price"]
        c["realised"] -= t["fee"]
        if t["side"] == "buy":
            c["lots"].append([t["amount"], t["price"]])
            c["bought"] += value
            continue
        c["sold"] += value
        left = t["amount"]
        while left > 1e-12 and c["lots"]:
            lot = c["lots"][0]
            matched = min(left, lot[0])
            c["realised"] += matched * (t["price"] - lot[1])
            lot[0] -= matched
            left -= matched
            if lot[0] <= 1e-12:
                c["lots"].pop(0)
    return [{"coin_id": cid, "symbol": v["symbol"], "realised_pnl": round(v["realised"], 2),
             "total_bought": round(v["bought"], 2), "total_sold": round(v["sold"], 2)}
            for cid, v in coins.items()]


# ── Notes ─────────────────────────────────────────────────────────────────────

def upsert_coin_note(user_id, coin_id, note):
    with conn() as c:
        c.execute("""
            INSERT INTO coin_notes (user_id,coin_id,note,updated_at) VALUES (?,?,?,?)
            ON CONFLICT(user_id,coin_id) DO UPDATE SET
                note=excluded.note, updated_at=excluded.updated_at
        """, (user_id, coin_id, note, _now()))


def get_coin_notes(user_id=1) -> dict:
    with conn() as c:
        rows = c.execute("SELECT coin_id, note, updated_at FROM coin_notes WHERE user_id=?",
                         (user_id,)).fetchall()
    return {r["coin_id"]: {"note": r["note"], "updated_at": r["updated_at"]} for r in rows}


# ── Watchlist ─────────────────────────────────────────────────────────────────

def get_user_watchlist(user_id=1) -> list:
    with conn() as c:
        rows = c.execute("SELECT coin_id, symbol, name FROM user_watchlist "
                         "WHERE user_id=? ORDER BY id", (user_id,)).fetchall()
    return [dict(r) for r in rows]


def add_to_watchlist(user_id, coin_id, symbol, name=""):
    with conn() as c:
        c.execute("INSERT INTO user_watchlist (user_id,coin_id,symbol,name) VALUES (?,?,?,?) "
                  "ON CONFLICT(user_id,coin_id) DO NOTHING",
                  (user_id, coin_id, symbol.upper(), name))


def remove_from_watchlist(user_id, coin_id):
    with conn() as c:
        c.execute("DELETE FROM user_watchlist WHERE user_id=? AND coin_id=?", (user_id, coin_id))
