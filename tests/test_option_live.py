import pandas as pd

from tradingagents.options.option_live import settle


def _trade():
    return {"id": "t", "date": "2026-12-03", "index": "NIFTY", "strike": 25600.0, "kind": "PE",
            "expiry": "2026-12-08", "key": "k", "lot": 65, "entry": 155.0, "entry_time": "10:04",
            "stop": 135.0, "half": 175.0, "target": 195.0, "state": "OPEN"}


def _bars(rows):
    idx = pd.to_datetime([f"2026-12-03 {t}" for t, *_ in rows])
    return pd.DataFrame([r[1:] for r in rows], index=idx, columns=["open", "high", "low", "close"])


def test_straight_to_stoploss_ignores_entry_minute():
    t = _trade()
    settle(t, _bars([("10:04", 150, 160, 120, 150), ("10:05", 150, 160, 134, 140)]))
    assert t["outcome"] == "STOPLOSS" and t["points"] == -20


def test_half_then_cost():
    t = _trade()
    settle(t, _bars([("10:05", 160, 176, 158, 170), ("10:06", 170, 172, 154, 156)]))
    assert t["outcome"] == "HALF_THEN_COST" and t["half_time"] == "10:05" and t["points"] == 10


def test_half_then_target():
    t = _trade()
    settle(t, _bars([("10:05", 160, 176, 158, 170), ("10:20", 180, 196, 178, 190)]))
    assert t["outcome"] == "TARGET" and t["points"] == 30


def test_same_candle_stop_and_half_counts_stop():
    t = _trade()
    settle(t, _bars([("10:05", 155, 180, 130, 160)]))
    assert t["outcome"] == "STOPLOSS"


def test_time_exit_and_incremental_check():
    t = _trade()
    settle(t, _bars([("10:05", 155, 160, 150, 158)]))
    assert t["state"] == "OPEN" and t["checked_to"] == "10:05"
    settle(t, _bars([("10:05", 155, 160, 120, 158), ("15:00", 160, 165, 158, 162)]))
    assert t["outcome"] == "TIME" and t["exit_price"] == 162
