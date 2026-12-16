from datetime import date

import numpy as np
import pandas as pd
import pytest

from tradingagents.desk import metrics as M
from tradingagents.desk import settings as S
from tradingagents.desk import strategies as st
from tradingagents.desk.ledger import Ledger, SealError


def _panel(n_days=300, n_stocks=4, seed=0):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2020-01-01", periods=n_days)
    close = pd.DataFrame(100 * np.cumprod(1 + rng.normal(0.0005, 0.01, (n_days, n_stocks)), axis=0),
                         index=idx, columns=[f"S{i}" for i in range(n_stocks)])
    nifty = pd.Series(100 * np.cumprod(1 + rng.normal(0.0003, 0.008, n_days)), idx)
    return st.Panel(close, close * 1e6, nifty)


def test_portfolio_matches_hand_count():
    p = _panel()
    names = {}

    def pick(q, i):                       # alternate between two fixed pairs each month
        k = len(names)
        names[i] = ["S0", "S1"] if k % 2 == 0 else ["S1", "S2"]
        return names[i]

    daily, trades = st.monthly_portfolio(p, date(2020, 1, 1), p.close.index[-1].date(), 0.0, pick)
    # zero costs: the account's growth equals the product of each month's equal-split, buy-and-hold result
    idx = p.close.index
    ends = st._month_ends(idx)
    entries = [e + 1 for e in ends if e + 1 < len(idx)]
    held, cash, value = {}, 1.0, 1.0
    for n, t in enumerate(entries):
        want = ["S0", "S1"] if n % 2 == 0 else ["S1", "S2"]
        for k in [k for k in held if k not in want]:
            cash += held.pop(k)
        new = [k for k in want if k not in held]
        for k in new:
            held[k] = cash / len(new)
        cash = 0.0
        stop = entries[n + 1] if n + 1 < len(entries) else len(idx) - 1
        for k in held:
            held[k] *= p.close[k].iloc[stop] / p.close[k].iloc[t]
        value = cash + sum(held.values())
        if stop == len(idx) - 1:
            break
    assert (1 + daily).prod() == pytest.approx(value, rel=1e-9)
    assert len(trades) > 0 and set(trades.columns) >= {"symbol", "entry_date", "exit_date", "ret"}


def test_turn_of_month_daily_equals_trades():
    p = _panel(n_days=400)
    daily, trades = st.turn_of_month(p, date(2020, 1, 1), date(2021, 6, 1), 0.001, enter_days=1, exit_days=3)
    assert (1 + daily).prod() == pytest.approx(np.prod([(1 + r) for r in trades["ret"]]), rel=2e-3)
    assert 12 <= len(trades) <= 18


def test_seal(tmp_path, monkeypatch):
    monkeypatch.setattr("tradingagents.desk.ledger.desk_dir", lambda: str(tmp_path))
    led = Ledger("T-1")
    led.check_window(S.DEV_END, "V1")
    with pytest.raises(SealError):
        led.check_window(date(2025, 1, 1), "V2")
    led.check_window(S.HOLDOUT_END, "V6")
    led.record("V6", {}, {}, np.zeros(3))
    with pytest.raises(SealError):
        led.check_window(S.HOLDOUT_END, "V6")


def test_deflated_sharpe_falls_with_tries():
    r = np.random.default_rng(3).normal(0.0006, 0.01, 1500)
    one = M.deflated_sharpe(r, n_trials=1)["probability"]
    many = M.deflated_sharpe(r, n_trials=300)["probability"]
    assert one > many
    assert M.profit_factor([1, -1, 2]) == 3.0
