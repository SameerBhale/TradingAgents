"""Weekly plan helpers: grades of logged calls and the 'still enterable' rule."""

from tradingagents.weekly import _still_enterable, grade_of


def test_grade_of_reads_tier_then_verdict():
    assert grade_of({"tier": "BEST", "verdict": "GOOD: x"}) == "BEST"
    assert grade_of({"verdict": "BETTER: this setup"}) == "BETTER"
    assert grade_of({"verdict": "OK, half size: mixed"}) == "OK"
    assert grade_of({"verdict": "OK: small cap: bigger swings"}) == "OK"
    assert grade_of({"verdict": "AVOID: losing"}) == "AVOID"
    assert grade_of({"verdict": "VALUE"}) == "GOOD"
    assert grade_of({"verdict": "PAPER / HALF SIZE"}) == "OK"


def test_still_enterable():
    r = {"status": "open", "entry": 100.0, "stop": 94.0, "target": 112.0}
    assert _still_enterable(r, 101.0)
    assert not _still_enterable(r, 104.0)            # ran more than 3% past the entry
    assert not _still_enterable(r, 93.0)             # below the stop
    assert not _still_enterable({**r, "status": "stop"}, 100.0)
    assert not _still_enterable({**r, "half_sold": True}, 100.0)
    assert not _still_enterable(r, None)
