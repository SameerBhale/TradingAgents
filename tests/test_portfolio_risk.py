import numpy as np
import pandas as pd

from tradingagents.portfolio_risk import portfolio_risk


def _series(rets, start=100.0):
    idx = pd.bdate_range("2026-01-01", periods=len(rets) + 1)
    return pd.Series(start * np.cumprod(np.r_[1.0, 1 + np.asarray(rets)]), index=idx)


def test_shares_sum_to_one_and_twins_flagged():
    rng = np.random.default_rng(0)
    a = rng.normal(0, 0.02, 150)
    b = a + rng.normal(0, 0.002, 150)       # near-copy of a
    c = rng.normal(0, 0.02, 150)            # independent
    r = portfolio_risk({"A": _series(a), "B": _series(b), "C": _series(c)}, {"A": 1, "B": 1, "C": 1})
    assert abs(sum(h["risk_share_pct"] for h in r["holdings"]) - 100) < 0.5
    assert [(x, y) for x, y, _ in r["high_pairs"]] == [("A", "B")]
    assert 1.5 < r["effective_by_risk"] < 2.5       # three stocks, about two bets
    assert r["effective_by_weight"] == 3.0
    assert r["var95_pct"] > 0 and r["shortfall95_pct"] >= r["var95_pct"]


def test_needs_two_holdings_and_enough_history():
    s = _series(np.full(150, 0.001))
    assert "error" in portfolio_risk({"A": s}, {"A": 1, "B": 1})
    short = _series(np.random.default_rng(1).normal(0, 0.01, 30))
    assert "error" in portfolio_risk({"A": short, "B": short * 2}, {"A": 1, "B": 1})
