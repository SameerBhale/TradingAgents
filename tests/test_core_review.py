import numpy as np
import pandas as pd

from tradingagents.scanner.core_review import hold


def test_closing_stop_sells_next_open():
    idx = pd.bdate_range("2026-12-01", periods=6)
    d = pd.DataFrame({"Open": [100, 100, 95, 84, 83, 90], "Close": [100, 96, 84, 84, 88, 90]}, index=idx, dtype=float)
    r = hold(d, idx[0], 100.0, idx[-1].date())
    assert r["stopped"] == str(idx[2].date()) and r["exit"] == 84.0   # close 84 <= 85, out at next open 84
    r2 = hold(d.assign(Close=[100, 96, 90, 90, 90, 92]), idx[0], 100.0, idx[-1].date())
    assert r2["stopped"] is None and np.isclose(r2["exit"], 92.0)


def _md(n_days=320, n=30):
    from tradingagents.scanner.data import MarketData

    idx = pd.bdate_range(end="2027-02-15", periods=n_days)
    rng = np.random.default_rng(1)
    def frame(drift):
        c = 200 * np.exp(np.cumsum(drift + rng.normal(0, 0.01, n_days)))
        return pd.DataFrame({"Open": c, "High": c, "Low": c, "Close": c, "Volume": 1e6}, index=idx)
    stocks = {f"S{k}.NS": frame(0.001 + k * 5e-5) for k in range(n)}
    return MarketData(stocks, {}, frame(0.001), idx[-1].date(), idx[-1].date(), {})


def test_high_weight_changes_only_the_paper_score():
    from tradingagents.scanner import momentum as M

    md = _md()
    live, high = M.ranking(md), M.ranking(md, 1.0)
    assert list(live["score"]) == list(live["ret"] / live["vol"])
    assert set(live["symbol"]) == set(high["symbol"]) and list(live["symbol"]) != list(high["symbol"])


def test_paper_momentum_pair_waits_for_its_first_review():
    from tradingagents.desk import paper

    md = _md()
    frames = {**md.stocks, "^NSEI": md.nifty}
    res = paper.momentum_pair(frames)
    assert res["reviews"] == 2 and {"live_score_pct", "with_high_pct", "nifty_pct"} <= set(res)
    early = paper.momentum_pair({s: d.loc[:"2026-12-30"] for s, d in frames.items()})
    assert "note" in early and "reviews" not in early
