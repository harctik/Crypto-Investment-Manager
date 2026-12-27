"""
seed.py: the example portfolio given to demo visitors and seeded accounts.

The quantities are made up for illustration. Every price in it is a real close
taken from data/market_snapshot.json, so nothing needs the network.
"""

import database
import market
from config import WATCHLIST, symbol_for

# (coin, amount, days before the snapshot it was bought)
POSITIONS = (
    ("bitcoin",     0.18, 300),
    ("ethereum",    2.5,  260),
    ("solana",      24.0, 200),
    ("binancecoin", 4.0,  150),
    ("cardano",     3500.0, 240),
    ("chainlink",   120.0,  90),
)
# (coin, side, amount, days before the snapshot)
EXTRA_TRADES = (
    ("solana", "buy",  6.0, 320),
    ("solana", "sell", 6.0, 220),
)


def example_portfolio(user_id: int):
    """Fill an empty account. Does nothing to one that already holds anything."""
    if database.get_portfolio(user_id):
        return
    history = market.snapshot()["history"]

    def close(coin_id, days_ago):
        rows = history.get(coin_id) or []
        return rows[max(0, len(rows) - 1 - days_ago)] if rows else None

    trades = []
    for coin_id, amount, days_ago in POSITIONS:
        row = close(coin_id, days_ago)
        if not row:
            continue
        day, price = row
        database.upsert_position(coin_id, symbol_for(coin_id), amount, price, user_id)
        trades.append((day, coin_id, "buy", amount, price))
    for coin_id, side, amount, days_ago in EXTRA_TRADES:
        row = close(coin_id, days_ago)
        if row:
            trades.append((row[0], coin_id, side, amount, row[1]))
    for day, coin_id, side, amount, price in sorted(trades):
        database.add_trade(user_id, coin_id, symbol_for(coin_id), side, amount, price,
                           traded_at=f"{day}T12:00:00Z")

    for coin_id, condition, factor in (("bitcoin", "above", 1.10), ("ethereum", "below", 0.90)):
        row = close(coin_id, 0)
        if row:
            database.add_price_alert(coin_id, symbol_for(coin_id), condition,
                                     float(f"{row[1] * factor:.4g}"), "", user_id)

    for coin_id in WATCHLIST:
        database.add_to_watchlist(user_id, coin_id, symbol_for(coin_id), "")
