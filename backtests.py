"""
backtests.py: replay trading rules over past daily closes.

All in or all out, filled at the day's close, with no fees or slippage.
"""

from risk_measures import (MACD, RSI, bollinger_bands, max_drawdown,
                                       moving_average)

__all__ = ["MACD", "RSI", "bollinger_bands", "backtest_ma_crossover", "backtest_rsi",
           "backtest_bollinger", "backtest_ensemble", "backtest_buy_and_hold", "run"]


def _replay(prices: list, capital: float, signal) -> dict:
    """signal(i, holding) returns "buy", "sell" or None for day i."""
    cash, units = capital, 0.0
    trades, equity, entry = [], [], None

    for i, price in enumerate(prices):
        action = signal(i, units > 0)
        if action == "buy" and units == 0:
            units, cash = cash / price, 0.0
            entry = {"type": "BUY", "price": price, "idx": i}
        elif action == "sell" and units > 0:
            pnl = units * (price - entry["price"])
            trades.append({**entry, "sell_price": price, "sell_idx": i,
                           "pnl": round(pnl, 4), "win": price > entry["price"]})
            cash, units, entry = units * price, 0.0, None
        equity.append(round(units * price + cash, 2))

    final = units * prices[-1] + cash
    wins = sum(1 for t in trades if t["win"])
    return {
        "capital": capital,
        "final_value": round(final, 2),
        "total_return": round((final - capital) / capital * 100, 2),
        "max_drawdown": round(max_drawdown([capital, *equity]), 2),
        "total_trades": len(trades),
        "win_rate": round(wins / len(trades) * 100, 1) if trades else 0,
        "trades": trades,
        "open_position": entry,
        "equity": equity,
        "snapshots": len(prices),
    }


def _too_short(prices, needed):
    if len(prices) < needed:
        return {"error": f"Not enough history: {needed} days needed, {len(prices)} available."}
    return None


def _crossed(short, long, i):
    """"up" or "down" on the day the short average crosses the long one."""
    if i == 0 or None in (short[i], long[i], short[i - 1], long[i - 1]):
        return None
    if short[i] > long[i] and short[i - 1] <= long[i - 1]:
        return "up"
    if short[i] < long[i] and short[i - 1] >= long[i - 1]:
        return "down"
    return None


def backtest_ma_crossover(prices: list, short_w: int, long_w: int,
                          capital: float = 1000.0) -> dict:
    """Buy when the short average crosses above the long one, sell on the
    opposite cross."""
    error = _too_short(prices, long_w + 2)
    if error:
        return error
    short, long = moving_average(prices, short_w), moving_average(prices, long_w)
    return _replay(prices, capital,
                   lambda i, holding: {"up": "buy", "down": "sell"}.get(_crossed(short, long, i)))


def backtest_rsi(prices: list, period: int = 14, buy_threshold: float = 30,
                 sell_threshold: float = 70, capital: float = 1000.0) -> dict:
    error = _too_short(prices, period + 5)
    if error:
        return error
    rsi = RSI(prices, period)

    def signal(i, holding):
        if rsi[i] is None:
            return None
        if rsi[i] < buy_threshold:
            return "buy"
        return "sell" if rsi[i] > sell_threshold else None

    return _replay(prices, capital, signal)


def backtest_bollinger(prices: list, period: int = 20, num_std: float = 2,
                       capital: float = 1000.0) -> dict:
    """Buy at or below the lower band, sell at or above the upper band."""
    error = _too_short(prices, period + 5)
    if error:
        return error
    bands = bollinger_bands(prices, period, num_std)

    def signal(i, holding):
        if bands["lower"][i] is None:
            return None
        if prices[i] <= bands["lower"][i]:
            return "buy"
        return "sell" if prices[i] >= bands["upper"][i] else None

    return _replay(prices, capital, signal)


def backtest_ensemble(prices: list, short_w: int = 5, long_w: int = 15,
                      rsi_period: int = 14, bb_period: int = 20,
                      capital: float = 1000.0) -> dict:
    """The three rules above vote; 1.5 votes are needed to trade."""
    error = _too_short(prices, max(long_w, rsi_period, bb_period) + 5)
    if error:
        return error
    short, long = moving_average(prices, short_w), moving_average(prices, long_w)
    rsi = RSI(prices, rsi_period)
    bands = bollinger_bands(prices, bb_period, 2)

    def signal(i, holding):
        buy = sell = 0.0
        cross = _crossed(short, long, i)
        if cross == "up":
            buy += 1
        elif cross == "down":
            sell += 1
        elif short[i] is not None and long[i] is not None:
            buy += 0.5 if short[i] > long[i] else 0
            sell += 0.5 if short[i] < long[i] else 0
        if rsi[i] is not None:
            buy += 1 if rsi[i] < 30 else 0.3 if rsi[i] < 45 else 0
            sell += 1 if rsi[i] > 70 else 0.3 if rsi[i] > 55 else 0
        if bands["lower"][i] is not None:
            buy += 1 if prices[i] <= bands["lower"][i] else 0
            sell += 1 if prices[i] >= bands["upper"][i] else 0
        if not holding and buy >= 1.5:
            return "buy"
        return "sell" if holding and sell >= 1.5 else None

    return _replay(prices, capital, signal)


def backtest_buy_and_hold(prices: list, capital: float = 1000.0) -> dict:
    """The benchmark: buy on the first day and do nothing."""
    return _replay(prices, capital, lambda i, holding: None if holding else "buy")


def run(strategy: str, prices: list, short_w: int, long_w: int,
        capital: float) -> dict:
    if strategy == "rsi":
        return backtest_rsi(prices, capital=capital)
    if strategy == "bollinger":
        return backtest_bollinger(prices, capital=capital)
    if strategy == "ensemble":
        return backtest_ensemble(prices, short_w, long_w, capital=capital)
    return backtest_ma_crossover(prices, short_w, long_w, capital)
