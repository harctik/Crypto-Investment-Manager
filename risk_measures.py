"""
risk_measures.py: technical indicators, risk measures and a
one-day return forecast that is always reported with its own back-tested error.

Pure functions. Prices are daily closes, oldest first.
"""

import statistics

import numpy as np

from config import PREDICTION


# ── Indicators ────────────────────────────────────────────────────────────────

def moving_average(prices: list, window: int) -> list:
    out, total = [None] * len(prices), 0.0
    for i, price in enumerate(prices):
        total += price
        if i >= window:
            total -= prices[i - window]
        if i >= window - 1:
            out[i] = total / window
    return out


def RSI(prices: list, period: int = 14) -> list:
    """Relative Strength Index (0 to 100), Wilder smoothing."""
    rsi = [None] * len(prices)
    if len(prices) < period + 1:
        return rsi

    changes = [prices[i] - prices[i - 1] for i in range(1, len(prices))]
    gain = sum(max(c, 0) for c in changes[:period]) / period
    loss = sum(max(-c, 0) for c in changes[:period]) / period

    for i in range(period, len(prices)):
        if i > period:
            change = changes[i - 1]
            gain = (gain * (period - 1) + max(change, 0)) / period
            loss = (loss * (period - 1) + max(-change, 0)) / period
        rsi[i] = 100.0 if loss == 0 else round(100 - 100 / (1 + gain / loss), 4)
    return rsi


def MACD(prices: list, fast: int = 12, slow: int = 26, signal: int = 9) -> dict:
    """Moving Average Convergence Divergence: line, signal and histogram."""
    def ema(data, span):
        result = [None] * len(data)
        start = next((i for i, v in enumerate(data) if v is not None), len(data))
        if start + span > len(data):
            return result
        k = 2 / (span + 1)
        result[start + span - 1] = sum(data[start:start + span]) / span
        for i in range(start + span, len(data)):
            result[i] = data[i] * k + result[i - 1] * (1 - k)
        return result

    fast_ema, slow_ema = ema(prices, fast), ema(prices, slow)
    line = [None if f is None or s is None else f - s for f, s in zip(fast_ema, slow_ema)]
    signal_line = ema(line, signal)
    histogram = [None if m is None or s is None else m - s for m, s in zip(line, signal_line)]
    return {"macd_line": line, "signal_line": signal_line, "histogram": histogram}


def bollinger_bands(prices: list, period: int = 20, num_std: float = 2) -> dict:
    n = len(prices)
    middle, upper, lower, pct_b = [None] * n, [None] * n, [None] * n, [None] * n
    for i in range(period - 1, n):
        window = prices[i - period + 1:i + 1]
        mean = sum(window) / period
        std = (sum((x - mean) ** 2 for x in window) / period) ** 0.5
        middle[i], upper[i], lower[i] = mean, mean + num_std * std, mean - num_std * std
        if upper[i] != lower[i]:
            pct_b[i] = (prices[i] - lower[i]) / (upper[i] - lower[i])
    return {"middle": middle, "upper": upper, "lower": lower, "pct_b": pct_b}


def signals(prices: list) -> dict:
    """Where the latest close sits against three common indicators. A reading of
    past prices, not advice."""
    short_w, long_w = PREDICTION["ma_short_window"], PREDICTION["ma_long_window"]
    if len(prices) < long_w:
        return {}
    short = sum(prices[-short_w:]) / short_w
    long = sum(prices[-long_w:]) / long_w
    gap = (short - long) / long * 100
    rsi = RSI(prices, PREDICTION["rsi_period"])[-1]
    pct_b = bollinger_bands(prices, PREDICTION["bollinger_period"],
                            PREDICTION["bollinger_std"])["pct_b"][-1]
    return {
        "trend": "up" if gap > 1 else "down" if gap < -1 else "flat",
        "ma_gap_pct": round(gap, 2),
        "rsi": None if rsi is None else round(rsi, 1),
        "pct_b": None if pct_b is None else round(pct_b, 2),
    }


# ── Risk measures ─────────────────────────────────────────────────────────────
# Returns are in percent. Losses come back as positive numbers.

def _pct_returns(prices):
    return [(prices[i] - prices[i - 1]) / prices[i - 1] * 100
            for i in range(1, len(prices)) if prices[i - 1] != 0]


def max_drawdown(prices) -> float:
    peak, worst = 0.0, 0.0
    for price in prices:
        peak = max(peak, price)
        if peak > 0:
            worst = max(worst, (peak - price) / peak * 100)
    return worst


def VaR(returns: list, confidence: float = 0.95) -> float:
    """Historical Value-at-Risk: the loss that the worst (1 - confidence) share
    of past days met or exceeded."""
    if len(returns) < 5:
        return 0.0
    ordered = sorted(returns)
    index = max(0, min(int((1 - confidence) * len(ordered)), len(ordered) - 1))
    return round(-ordered[index], 4)


def CVaR(returns: list, confidence: float = 0.95) -> float:
    """Expected shortfall: the average loss across those worst days."""
    if len(returns) < 5:
        return 0.0
    ordered = sorted(returns)
    tail = ordered[:max(1, int((1 - confidence) * len(ordered)))]
    return round(-sum(tail) / len(tail), 4)


def sortino_ratio(returns: list, rf: float = 0.0):
    """Mean excess return over downside deviation. None when there is no
    downside to divide by."""
    if len(returns) < 2:
        return None
    downside = [(r - rf) ** 2 for r in returns if r < rf]
    if not downside:
        return None
    deviation = (sum(downside) / len(returns)) ** 0.5
    if deviation < 1e-10:
        return None
    return round((statistics.mean(returns) - rf) / deviation, 4)


# ── Forecast ──────────────────────────────────────────────────────────────────

_LAGS = 5
_RIDGE_PENALTY = 10.0
_WARMUP = 20


def _features(returns: np.ndarray, t: int) -> list:
    """What is known before day t: recent returns, their mean and spread."""
    recent = returns[t - _WARMUP:t]
    return [*returns[t - _LAGS:t][::-1], recent[-5:].mean(), recent.mean(), recent.std()]


def _ridge(x: np.ndarray, y: np.ndarray, query: np.ndarray) -> float:
    mean, std = x.mean(axis=0), x.std(axis=0)
    std[std == 0] = 1.0
    z = (x - mean) / std
    weights = np.linalg.solve(z.T @ z + _RIDGE_PENALTY * np.eye(z.shape[1]),
                              z.T @ (y - y.mean()))
    return float((query - mean) / std @ weights + y.mean())


def forecast(prices: list, test_days: int = None) -> dict:
    """Ridge regression on lagged returns for the next day's return, scored by
    walking forward: each of the last `test_days` days is predicted using only
    the days before it. The comparison is the simplest guess there is, no change.

    Returns {} when there is too little history to test."""
    test_days = test_days or PREDICTION["test_days"]
    p = np.asarray(prices, dtype=float)
    if len(p) < _WARMUP + test_days + 40:
        return {}
    returns = np.diff(p) / p[:-1] * 100
    x = np.array([_features(returns, t) for t in range(_WARMUP, len(returns))])
    y = returns[_WARMUP:]

    start = len(y) - test_days
    predicted = np.array([_ridge(x[:i], y[:i], x[i]) for i in range(start, len(y))])
    actual = y[start:]
    model_error = float(np.mean(np.abs(predicted - actual)))
    naive_error = float(np.mean(np.abs(actual)))
    moved = actual != 0
    hits = np.sign(predicted[moved]) == np.sign(actual[moved])

    return {
        "next_return_pct": round(_ridge(x, y, np.array(_features(returns, len(returns)))), 3),
        "mean_error_pct": round(model_error, 3),
        "no_change_error_pct": round(naive_error, 3),
        "direction_hit_pct": round(float(hits.mean()) * 100, 1) if moved.any() else None,
        "beats_no_change": model_error < naive_error,
        "test_days": test_days,
    }
