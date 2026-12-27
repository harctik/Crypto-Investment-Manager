"""
spread_rules.py: how concentrated a portfolio is, and what an
inverse-volatility (risk parity) split would look like instead.
"""

from config import SPREAD


def risk_parity_target(volatility: dict) -> dict:
    """{coin_id: percent}. Each coin's share is proportional to 1 / volatility,
    so calmer coins get more. Shares are held between the per-coin floor and cap
    where the number of coins allows it."""
    inverse = {cid: 1.0 / v for cid, v in volatility.items() if v and v > 0}
    if not inverse:
        return {}
    total = sum(inverse.values())
    shares = {cid: value / total * 100 for cid, value in inverse.items()}

    n = len(shares)
    floor = min(SPREAD["min_single_alloc_pct"], 100.0 / n)
    cap = max(SPREAD["max_single_alloc_pct"], 100.0 / n)
    fixed = {}
    for _ in range(n):
        free = {cid: s for cid, s in shares.items() if cid not in fixed}
        if not free:
            break
        scale = (100.0 - sum(fixed.values())) / sum(free.values())
        scaled = {cid: s * scale for cid, s in free.items()}
        outside = {cid: min(max(s, floor), cap) for cid, s in scaled.items()
                   if s > cap + 1e-9 or s < floor - 1e-9}
        if not outside:
            return {cid: round(s, 2) for cid, s in {**fixed, **scaled}.items()}
        worst = max(outside, key=lambda cid: abs(scaled[cid] - outside[cid]))
        fixed[worst] = outside[worst]
    return {cid: round(s, 2) for cid, s in {**shares, **fixed}.items()}


def check_rules(allocation: dict, target: dict, symbols: dict) -> list:
    """Plain-language findings for {coin_id: percent of portfolio value}."""
    cap = SPREAD["max_single_alloc_pct"]
    floor = SPREAD["min_single_alloc_pct"]
    drift_limit = SPREAD["rebalance_drift_pct"]
    findings = []
    for cid, share in sorted(allocation.items(), key=lambda item: -item[1]):
        symbol = symbols.get(cid, cid)
        if share > cap:
            findings.append({"coin_id": cid, "rule": "cap",
                             "text": f"{symbol} is {share:.1f}% of the portfolio. "
                                     f"The cap is {cap:.0f}%."})
        elif share < floor:
            findings.append({"coin_id": cid, "rule": "floor",
                             "text": f"{symbol} is {share:.1f}% of the portfolio, under the "
                                     f"{floor:.0f}% floor."})
        if cid in target and abs(share - target[cid]) > drift_limit:
            direction = "above" if share > target[cid] else "below"
            findings.append({"coin_id": cid, "rule": "drift",
                             "text": f"{symbol} is {abs(share - target[cid]):.1f} points "
                                     f"{direction} its risk parity share of {target[cid]:.1f}%."})
    return findings
