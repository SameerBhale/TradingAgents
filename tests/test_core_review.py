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
