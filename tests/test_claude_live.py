"""Claude live option calls: fixed-rule checks, the journal, automatic exits and the review."""
from datetime import date, datetime

import pandas as pd
import pytest

from tradingagents.options import claude_live as CL


@pytest.fixture
def jpath(tmp_path, monkeypatch):
    monkeypatch.setattr(CL, "_spot", lambda symbol, now: 25900.0)
    monkeypatch.setattr(CL, "choose_expiry", lambda sym, now, rule: EXP)
    return str(tmp_path / "calls.json")


EXP = date(2026, 12, 8)


def _exp(sym, now):
    return EXP


def test_rules_refuse_bad_calls(jpath):
    now = datetime(2026, 12, 2, 10, 30)
    exp = _exp("NIFTY", now)
    assert CL.check_call([], "NIFTY", "PE", 25900, exp, 60, 40, 100, now) == []
    assert any("stop < entry" in b for b in CL.check_call([], "NIFTY", "PE", 25900, exp, 60, 70, 100, now))
    assert any("10:00-13:00" in b for b in CL.check_call([], "NIFTY", "PE", 25900, exp, 60, 40, 100,
                                                           datetime(2026, 12, 2, 13, 15)))
    assert any("BUY" in b or "buying" in b for b in CL.check_call([], "NIFTY", "XX", 25900, exp, 60, 40, 100, now))
    wrong = date(2030, 1, 1)
    assert any("noon rule" in b for b in CL.check_call([], "NIFTY", "PE", 25900, wrong, 60, 40, 100, now))


def test_journal_open_close_and_limits(jpath):
    now = datetime(2026, 12, 2, 10, 30)
    exp = _exp("NIFTY", now)
    c = CL.new_call("NIFTY", "PE", 25900, exp, 60, 40, 100, "test", now=now, send=False, path=jpath)
    assert c["status"] == "open" and c["name"] == CL.NAME
    with pytest.raises(ValueError, match="still open"):
        CL.new_call("NIFTY", "CE", 25900, exp, 60, 40, 100, "again", now=now, send=False, path=jpath)
    done = CL.close_call(c["id"], 90, "early exit", "test", now=now, send=False, path=jpath)
    assert done["status"] == "closed" and "+30.0 pts" in CL.card(done, "SELL")
    assert "Won 1 of 1" in CL.review(jpath)


def test_settle_hits_target_on_a_fall(monkeypatch):
    # a put: the index falls 1% in 30 minutes, so the premium reaches its target
    idx = pd.date_range("2026-12-02 10:30", periods=60, freq="1min")
    px = [25900 - i * 9 for i in range(60)]
    one = pd.DataFrame({"open": px, "high": [p + 2 for p in px], "low": [p - 2 for p in px], "close": px}, index=idx)
    vix = pd.DataFrame({"open": 15.0, "high": 15.0, "low": 15.0, "close": 15.0}, index=idx)
    now = datetime(2026, 12, 2, 10, 30)
    exp = _exp("NIFTY", now)
    c = {"ts": "2026-12-02T10:30:00", "symbol": "NIFTY", "side": "PE", "strike": 25900.0,
         "expiry": exp.isoformat(), "entry": 60.0, "stop": 40.0, "target": 100.0, "spot": 25900.0}
    px_, when, reason = CL.settle(c, one, vix)
    assert reason == "target hit" and px_ == 100.0
    c["side"] = "CE"       # the same fall stops a call out
    assert CL.settle(c, one, vix)[2] == "stoploss hit"


def test_arm_fires_same_minute_and_expires(jpath, monkeypatch):
    monkeypatch.setattr(CL, "_entry_premium", lambda c, spot, now, vix: (60.0, "NSE ask"))
    now = datetime(2026, 12, 2, 10, 30)
    c = CL.arm("NIFTY", "PE", 25900, EXP, 25880, datetime(2026, 1, 1, 11, 30).time(), 20, 40, "test",
               now=now, send=False, path=jpath, spot=25900)
    assert c["status"] == "armed"
    with pytest.raises(ValueError, match="already through"):
        CL.arm("NIFTY", "PE", 25900, EXP, 25950, datetime(2026, 1, 1, 11, 30).time(), 20, 40, "x",
               now=now, send=False, path=jpath, spot=25900)
    assert CL.fire_armed({"NIFTY": 25885.0}, datetime(2026, 12, 2, 10, 31), send=False, path=jpath) == []
    fired = CL.fire_armed({"NIFTY": 25879.5}, datetime(2026, 12, 2, 10, 32, 15), send=False, path=jpath)
    assert len(fired) == 1 and fired[0]["entry"] == 60.0 and fired[0]["stop"] == 40.0 and fired[0]["target"] == 100.0
    # a Sensex setup that never triggers is cancelled at its time limit
    CL.arm("SENSEX", "CE", 84500, EXP, 84600, datetime(2026, 1, 1, 11, 0).time(), 60, 120, "x",
           now=now, send=False, path=jpath, spot=84400)
    CL.fire_armed({"SENSEX": 84450.0}, datetime(2026, 12, 2, 11, 0, 5), send=False, path=jpath)
    st = {c["symbol"]: c["status"] for c in CL.load(jpath)}
    assert st == {"NIFTY": "open", "SENSEX": "expired"}


def test_early_arm_fires_only_from_ten_and_never_chases(jpath, monkeypatch):
    monkeypatch.setattr(CL, "_entry_premium", lambda c, spot, now, vix: (60.0, "NSE ask"))
    t = datetime(2026, 1, 1, 11, 0).time()
    CL.arm("NIFTY", "PE", 25900, EXP, 25880, t, 20, 40, "x", now=datetime(2026, 12, 2, 9, 45),
           send=False, path=jpath, spot=25900)
    assert CL.fire_armed({"NIFTY": 25870.0}, datetime(2026, 12, 2, 9, 50), send=False, path=jpath) == []
    assert CL.load(jpath)[0]["status"] == "armed"
    # by 10:00 the index is 0.4% past the trigger: cancelled, not chased
    CL.fire_armed({"NIFTY": 25776.0}, datetime(2026, 12, 2, 10, 0, 10), send=False, path=jpath)
    assert CL.load(jpath)[0]["status"] == "expired"
    with pytest.raises(ValueError, match="10:00-13:00"):
        CL.arm("NIFTY", "PE", 25900, EXP, 25880, t, 20, 40, "x", now=datetime(2026, 12, 2, 9, 20),
               send=False, path=jpath, spot=25900)
