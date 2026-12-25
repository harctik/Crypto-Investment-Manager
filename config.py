"""
config.py: settings, read from the environment (and from .env when present).
"""

import os
import secrets
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=Path(__file__).parent / ".env")
except ImportError:
    pass  # python-dotenv not installed: os.getenv() still reads system variables


def _bool(key, default="false") -> bool:
    return os.getenv(key, default).lower() in ("true", "1", "yes")


def _float(key, default) -> float:
    try:
        return float(os.getenv(key, str(default)))
    except ValueError:
        return default


def _int(key, default) -> int:
    try:
        return int(os.getenv(key, str(default)))
    except ValueError:
        return default


ROOT = Path(__file__).parent

# ── App ───────────────────────────────────────────────────────────────────────
ON_VERCEL = os.getenv("VERCEL", "") == "1"
PRODUCTION = (ON_VERCEL
              or os.getenv("FLASK_ENV", "").lower() == "production"
              or os.getenv("APP_ENV", "").lower() == "production")

APP = {
    "name":       "QuantRisk",
    "debug":      _bool("DEBUG"),
    # A key published in the source would let anyone forge a session, so there is
    # no fixed fallback. app.py refuses to start in production without SECRET_KEY.
    "secret_key": os.getenv("SECRET_KEY") or secrets.token_hex(32),
    "host":       os.getenv("HOST", "127.0.0.1"),
    "port":       _int("PORT", 5000),
}

# ── Storage ───────────────────────────────────────────────────────────────────
# DATABASE_URL (postgres://...) keeps data across restarts. Without it the app
# uses a SQLite file; on Vercel that file lives in /tmp and is temporary.
DATA_DIR = Path("/tmp/data") if ON_VERCEL else ROOT / "data"

DATABASE = {
    "url":            os.getenv("DATABASE_URL", "").strip(),
    "file":           os.getenv("DB_FILE", str(DATA_DIR / "crypto_data.db")),
    "retention_days": _int("DB_RETENTION_DAYS", 90),
}

STORAGE_IS_TEMPORARY = ON_VERCEL and not DATABASE["url"]

# ── Market data (CoinGecko) ───────────────────────────────────────────────────
WATCHLIST = [
    "bitcoin", "ethereum", "binancecoin", "solana",
    "cardano", "ripple", "polygon-ecosystem-token", "chainlink",
]

MARKET = {
    "base_url":      "https://api.coingecko.com/api/v3",
    "api_key":       os.getenv("COINGECKO_API_KEY", ""),
    "timeout_sec":   6,
    "user_agent":    "QuantRisk/1.0",
    "quote_ttl":     60,
    "history_ttl":   12 * 3600,
    "history_days":  365,
    # How many stale histories one request may refresh, to stay inside the free
    # API's rate limit without making a visitor wait.
    "history_batch": 2,
    "offline":       _bool("MARKET_OFFLINE"),
    "snapshot_file": ROOT / "data" / "market_snapshot.json",
    "search_limit":  8,
}

MAX_WATCHLIST = 16

# Symbols and names for coins shown before CoinGecko has answered.
SYMBOLS = {
    "bitcoin": "BTC", "ethereum": "ETH", "binancecoin": "BNB", "solana": "SOL",
    "cardano": "ADA", "ripple": "XRP", "polygon-ecosystem-token": "POL",
    "chainlink": "LINK", "dogecoin": "DOGE", "usd-coin": "USDC",
}

COIN_NAMES = {
    "bitcoin": "Bitcoin", "ethereum": "Ethereum", "binancecoin": "BNB", "solana": "Solana",
    "cardano": "Cardano", "ripple": "XRP", "polygon-ecosystem-token": "Polygon",
    "chainlink": "Chainlink", "dogecoin": "Dogecoin", "usd-coin": "USD Coin",
}


def symbol_for(coin_id):
    return SYMBOLS.get(coin_id) or coin_id[:6].upper()


def coin_name(coin_id):
    return COIN_NAMES.get(coin_id) or coin_id.replace("-", " ").title()


# ── Portfolio mix calculator ──────────────────────────────────────────────────
MIX = {
    "min_weight":      0.05,
    "risk_free_rate":  _float("RISK_FREE_RATE", 0.02),   # annual, 0.02 = 2%
    "history_limit":   365,
    "frontier_points": 30,
    "annualise":       365,                              # crypto trades every day
}

# ── Risk checker ──────────────────────────────────────────────────────────────
RISK = {
    "alert_threshold_pct": _float("ALERT_THRESHOLD_PCT", 5.0),  # 24h move
    "risk_free_rate":      MIX["risk_free_rate"],
    "volatility_low":      3.0,     # daily volatility, percent
    "volatility_high":     5.0,
    "history_limit":       365,
    "parallel_workers":    4,
    "var_confidence":      0.95,
}

# ── Signals and forecast ──────────────────────────────────────────────────────
PREDICTION = {
    "history_limit":    365,
    "ma_short_window":   10,
    "ma_long_window":    30,
    "rsi_period":        14,
    "macd_fast":        12,
    "macd_slow":        26,
    "macd_signal":       9,
    "bollinger_period":  20,
    "bollinger_std":      2,
    "test_days":         60,       # walk-forward window for the forecast error
}

# ── Reports and email (command line only) ─────────────────────────────────────
REPORTS = {
    "output_dir": str(DATA_DIR / "reports") if ON_VERCEL else "reports",
}

EMAIL = {
    "enabled":        _bool("EMAIL_ENABLED"),
    "provider":       os.getenv("EMAIL_PROVIDER", "smtp"),   # "resend" or "smtp"
    "resend_api_key": os.getenv("RESEND_API_KEY", ""),
    "smtp_host":      "smtp.gmail.com",
    "smtp_port":      587,
    "sender":         os.getenv("EMAIL_SENDER", ""),
    "password":       os.getenv("EMAIL_APP_PASSWORD", ""),
    "recipient":      os.getenv("EMAIL_RECIPIENT", ""),
}

# ── Spread rules ──────────────────────────────────────────────────────────────
SPREAD = {
    "max_single_alloc_pct": 40.0,
    "min_single_alloc_pct":  5.0,
    "rebalance_drift_pct":  10.0,
    "monte_carlo_sims":     _int("MONTE_CARLO_SIMS", 4000),
    "monte_carlo_days":     30,
    # A move in Bitcoin, in percent. Each holding is scaled by its own beta.
    "stress_scenarios": {
        "mild_dip":    -10.0,
        "flash_crash": -20.0,
        "bear_market": -40.0,
        "black_swan":  -60.0,
        "bull_market":  30.0,
    },
}
