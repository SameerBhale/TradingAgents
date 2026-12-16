from tradingagents.options import guard


def _db(rs, entry=100.0, sl=80.0):
    # ret% such that R = ret * entry / (entry - sl)
    return {f"t{i}": {"id": f"t{i}", "date": f"2027-01-{i + 1:02d}", "fill_ts": f"2027-01-{i + 1:02d} 10:00",
                      "entry": entry, "sl": sl, "live_quote": None,
                      "outcome": {"status": "closed", "ret%": r * (entry - sl) / entry * 100}}
            for i, r in enumerate(rs)}


def test_drawdown_pause():
    ev = guard.evaluate(_db([3, -1] * 2 + [-1] * 12))
    assert ev["drawdown_r"] >= 12 and ev["pause"]


def test_rolling_pf_pause_and_healthy():
    assert guard.evaluate(_db([1, -1.5] * 10))["pause"]          # PF 0.67 over 20
    ok = guard.evaluate(_db([2, -1] * 10))
    assert ok["pause"] is None and ok["rolling_pf"] == 2.0
