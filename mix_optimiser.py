"""
mix_optimiser.py: mean-variance portfolio optimisation (Markowitz).

Pure functions. Returns and covariance can be in any unit, as long as the
risk-free rate passed in uses the same one.
"""

import random

import numpy as np
from scipy.optimize import minimize

from config import MIX


def _pct_returns(prices: list) -> list:
    return [(prices[i] - prices[i - 1]) / prices[i - 1] * 100
            for i in range(1, len(prices)) if prices[i - 1] != 0]


def compute_covariance_matrix(returns_dict: dict) -> tuple:
    """(coins, mean_returns, covariance). Series of different lengths are cut to
    their most recent common length, so the days line up."""
    coins = list(returns_dict)
    length = min(len(returns_dict[c]) for c in coins)
    matrix = np.array([returns_dict[c][-length:] for c in coins])
    return coins, matrix.mean(axis=1), np.atleast_2d(np.cov(matrix))


def _portfolio_return(weights, mean_rets):
    return np.dot(weights, mean_rets)


def _portfolio_volatility(weights, cov):
    return np.sqrt(max(float(np.dot(weights, np.dot(cov, weights))), 0.0))


def _random_weights(n: int, min_w: float) -> list:
    """Random long-only weights that sum to one, each at least min_w."""
    spare = 1.0 - n * min_w
    raw = [random.random() for _ in range(n)]
    total = sum(raw)
    return [min_w + spare * r / total for r in raw]


def _describe(weights, mean_rets, cov, rf) -> dict:
    ret = float(_portfolio_return(weights, mean_rets))
    vol = float(_portfolio_volatility(weights, cov))
    return {
        "weights": [float(w) for w in weights],
        "exp_ret": round(ret, 6),
        "exp_risk": round(vol, 6),
        "sharpe": round((ret - rf) / vol, 6) if vol > 0 else 0.0,
    }


def _solve(objective, n: int, min_w: float, extra: list = None):
    constraints = [{"type": "eq", "fun": lambda w: np.sum(w) - 1}] + (extra or [])
    return minimize(objective, np.full(n, 1.0 / n), method="SLSQP",
                    bounds=[(min_w, 1.0)] * n, constraints=constraints,
                    options={"maxiter": 300, "ftol": 1e-10})


def max_sharpe_portfolio(mean_rets, cov, rf=None, min_w=0.05) -> dict:
    rf = MIX["risk_free_rate"] if rf is None else rf

    def negative_sharpe(w):
        vol = _portfolio_volatility(w, cov)
        return 999.0 if vol < 1e-10 else -(_portfolio_return(w, mean_rets) - rf) / vol

    return _describe(_solve(negative_sharpe, len(mean_rets), min_w).x, mean_rets, cov, rf)


def min_volatility_portfolio(mean_rets, cov, rf=None, min_w=0.05) -> dict:
    rf = MIX["risk_free_rate"] if rf is None else rf
    result = _solve(lambda w: _portfolio_volatility(w, cov), len(mean_rets), min_w)
    return _describe(result.x, mean_rets, cov, rf)


def max_return_portfolio(mean_rets, cov, rf=None, min_w=0.05) -> dict:
    rf = MIX["risk_free_rate"] if rf is None else rf
    result = _solve(lambda w: -_portfolio_return(w, mean_rets), len(mean_rets), min_w)
    return _describe(result.x, mean_rets, cov, rf)


def efficient_frontier(mean_rets, cov, rf=None, n_points=None, min_w=0.05) -> list:
    """The least volatile mix for each target return, from the lowest-risk mix
    up to the highest-return one."""
    rf = MIX["risk_free_rate"] if rf is None else rf
    n_points = n_points or MIX["frontier_points"]
    low = min_volatility_portfolio(mean_rets, cov, rf, min_w)["exp_ret"]
    high = max_return_portfolio(mean_rets, cov, rf, min_w)["exp_ret"]

    points = []
    for target in np.linspace(low, high, n_points):
        hit_target = {"type": "eq",
                      "fun": lambda w, t=target: _portfolio_return(w, mean_rets) - t}
        result = _solve(lambda w: _portfolio_volatility(w, cov), len(mean_rets), min_w,
                        [hit_target])
        if result.success:
            points.append(_describe(result.x, mean_rets, cov, rf))
    return points
