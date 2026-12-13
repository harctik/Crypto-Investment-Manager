"""
config.py — All settings loaded from .env (with safe fallbacks).
Install python-dotenv:  pip install python-dotenv
"""

import os
import secrets
from pathlib import Path

# ── Load .env file ────────────────────────────────────────────────────────────
try:
    from dotenv import load_dotenv
    load_dotenv(dotenv_path=Path(__file__).parent / ".env")
except ImportError:
    pass  # python-dotenv not installed — os.getenv() still works for system env vars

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


# ── App ───────────────────────────────────────────────────────────────────────
APP = {
    "name":       "CryptoManager",
    "env":        os.getenv("APP_ENV", "development"),
    "debug":      _bool("DEBUG", "false"),
    # No fixed fallback: a key published in the source would let anyone forge a session.
    # Without SECRET_KEY, sessions end when the process restarts.
    "secret_key": os.getenv("SECRET_KEY") or secrets.token_hex(32),
    "host":       os.getenv("HOST", "0.0.0.0"),
    "port":       _int("PORT", 5000),
}

# ── Database ──────────────────────────────────────────────────────────────────
_IS_VERCEL = os.getenv("VERCEL", "") == "1"

if _IS_VERCEL:
    import shutil
    DATA_DIR = Path("/tmp/data")
    DATA_DIR.mkdir(exist_ok=True)
    _SRC_DB = Path(__file__).parent / "data" / "crypto_data.db"
    _DST_DB = DATA_DIR / "crypto_data.db"
    if _SRC_DB.exists() and not _DST_DB.exists():
        shutil.copy2(str(_SRC_DB), str(_DST_DB))
else:
    DATA_DIR = Path(__file__).parent / "data"
    DATA_DIR.mkdir(exist_ok=True)

DATABASE = {
    "file": os.getenv("DB_FILE", str(DATA_DIR / "crypto_data.db")),
}

# ── CoinGecko API ─────────────────────────────────────────────────────────────
COINGECKO = {
    "base_url":    "https://api.coingecko.com/api/v3",
    "api_key":     os.getenv("COINGECKO_API_KEY", ""),
    "timeout_sec": 10,
    "min_gap_sec": 2.0,
    "user_agent":  "CryptoManager/1.0",
    "vs_currency": "usd",
    "watchlist": [
        "bitcoin", "ethereum", "binancecoin", "solana",
        "cardano", "ripple", "matic-network", "chainlink"
    ],
    "endpoints": {
        "markets": "/coins/markets",
        "search":  "/search",
        "trending":"/search/trending",
        "coin":    "/coins/{id}",
        "ping":    "/ping",
    },
    "markets_params": {
        "order":     "market_cap_desc",
        "sparkline": "false",
        "page":      1,
    },
    "search_limit":   8,
    "trending_limit": 7,
}

WATCHLIST = COINGECKO["watchlist"]

# Ticker symbols for when CoinGecko is unreachable. static/js/dashboard.js has the same map.
SYMBOLS = {
    "bitcoin": "BTC", "ethereum": "ETH", "binancecoin": "BNB", "solana": "SOL",
    "cardano": "ADA", "ripple": "XRP", "matic-network": "MATIC", "chainlink": "LINK",
    "dogecoin": "DOGE", "usd-coin": "USDC",
}


def symbol_for(coin_id):
    return SYMBOLS.get(coin_id) or coin_id[:6].upper()


# Display names. static/js/dashboard.js has the same map.
COIN_NAMES = {
    "bitcoin": "Bitcoin", "ethereum": "Ethereum", "binancecoin": "BNB", "solana": "Solana",
    "cardano": "Cardano", "ripple": "XRP", "matic-network": "Polygon", "chainlink": "Chainlink",
    "dogecoin": "Dogecoin", "usd-coin": "USD Coin",
}


def coin_name(coin_id):
    return COIN_NAMES.get(coin_id) or coin_id.replace("-", " ").title()

API = {
    "base_url":    COINGECKO["base_url"],
    "vs_currency": COINGECKO["vs_currency"],
    "min_gap_sec": COINGECKO["min_gap_sec"],
    "timeout_sec": COINGECKO["timeout_sec"],
}

# ── Portfolio Mix Calculator ───────────────────────────────────────────────────
MIX = {
    "iterations":     _int("MIX_ITERATIONS", 1000),
    "min_weight":     0.05,
    "risk_free_rate": _float("RISK_FREE_RATE", 0.02),
    "history_limit":  60,
    "frontier_points": 50,          # points on efficient frontier
    "annualise_factor": 365,        # crypto trades 365 days/year
}

# ── Risk Checker ──────────────────────────────────────────────────────────────
RISK = {
    "alert_threshold_pct": _float("ALERT_THRESHOLD_PCT", 0.1),
    "risk_free_rate":      _float("RISK_FREE_RATE", 0.02),
    "volatility_low":      3.0,
    "volatility_high":     8.0,
    "history_limit":       60,
    "parallel_workers":    4,
    "var_confidence":      0.95,    # Value-at-Risk confidence level
}

# ── Prediction Engine ─────────────────────────────────────────────────────────
PREDICTION = {
    "history_limit":    40,
    "ma_short_window":   5,
    "ma_long_window":   15,
    "linreg_periods":    5,
    "rsi_period":       14,
    "macd_fast":        12,
    "macd_slow":        26,
    "macd_signal":       9,
    "bollinger_period": 20,
    "bollinger_std":     2,
}

# ── Reports ───────────────────────────────────────────────────────────────────
# Vercel's filesystem is read-only apart from /tmp.
REPORT_DIR = DATA_DIR / "reports" if _IS_VERCEL else Path("reports")
REPORT_DIR.mkdir(exist_ok=True)

REPORTS = {
    "output_dir": str(REPORT_DIR),
}

# ── Email Alerts ──────────────────────────────────────────────────────────────
EMAIL = {
    "enabled":        _bool("EMAIL_ENABLED", "false"),
    "provider":       os.getenv("EMAIL_PROVIDER", "smtp"),   # "resend" or "smtp"
    "resend_api_key": os.getenv("RESEND_API_KEY", ""),
    "smtp_host":      "smtp.gmail.com",
    "smtp_port":      587,
    "sender":         os.getenv("EMAIL_SENDER", ""),
    "password":       os.getenv("EMAIL_APP_PASSWORD", ""),
    "recipient":      os.getenv("EMAIL_RECIPIENT", ""),
}

# ── Portfolio Spread Rules ────────────────────────────────────────────────────
SPREAD = {
    "max_single_alloc_pct": 40.0,
    "min_single_alloc_pct":  5.0,
    "rebalance_drift_pct":  10.0,
    "monte_carlo_sims":     _int("MONTE_CARLO_SIMS", 10000),
    "stress_scenarios": {
        "bull_market":   30.0,
        "bear_market":  -40.0,
        "flash_crash":  -20.0,
        "black_swan":   -60.0,
        "mild_dip":     -10.0,
        "strong_rally":  50.0,
    },
}

# ── Database Maintenance ──────────────────────────────────────────────────────
DATABASE["retention_days"] = _int("DB_RETENTION_DAYS", 90)