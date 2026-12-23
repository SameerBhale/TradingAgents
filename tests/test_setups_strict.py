"""Strict view (/trade-setup default) and --all."""

from cli.setups import render_brief, strict_view


def _r():
    def idea(rank, sym, grade, tier=""):
        return {"rank": rank, "symbol": sym + ".NS", "name": sym, "cap": "Small", "strategy": "vcp", "grade": grade,
                "tier": tier, "verdict": f"{tier or grade}: reason", "entry": 100.0, "max_entry": 103.0, "stop": 94.0,
                "risk_pct": 6.0, "target": 112.0, "reward_pct": 12.0, "bull": ["b"], "bear": ["x"]}

    def val(rank, sym, verdict):
        return {"rank": rank, "symbol": sym + ".NS", "name": sym, "cap": "Large", "verdict": verdict, "pe": 10,
                "sector_pe": 20, "roe_pct": 20, "revenue_growth_pct": 10, "earnings_growth_pct": 10,
                "max_entry": 50.0, "stop": 45.0, "risk_pct": 10.0, "target": 60.0, "reward_pct": 20.0, "concall": []}

    return {"as_of": "2026-11-30",
            "swing": {"market": {"nifty": 1, "nifty_sma200": 0, "breadth_pct": 50}, "notes": [], "records": {},
                      "ideas": [idea(1, "AAA", "GOOD", "BEST"), idea(2, "BBB", "OK"), idea(3, "CCC", "GOOD", "GOOD"),
                                idea(4, "DDD", "AVOID")]},
            "value": {"picks": [val(1, "VG", "GOOD"), val(2, "VO", "OK: small cap: bigger swings"),
                                val(3, "VA", "AVOID: bad news")]}}


def test_strict_swing_keeps_best_better_good_only():
    s = strict_view(_r())
    assert [i["symbol"] for i in s["swing"]["ideas"]] == ["AAA.NS", "CCC.NS"]
    assert [i["rank"] for i in s["swing"]["ideas"]] == [1, 2]


def test_strict_value_keeps_good_and_ok_hides_avoid():
    s = strict_view(_r())
    assert [v["symbol"] for v in s["value"]["picks"]] == ["VG.NS", "VO.NS"]
    assert any("1 AVOID value" in n for n in s["swing"]["notes"])


def test_strict_does_not_touch_the_original():
    r = _r()
    strict_view(r)
    assert len(r["swing"]["ideas"]) == 4 and len(r["value"]["picks"]) == 3


def test_strict_says_no_trade_when_nothing_qualifies():
    r = _r()
    r["swing"]["ideas"] = [i for i in r["swing"]["ideas"] if i["grade"] != "GOOD"]
    s = strict_view(r)
    assert s["swing"]["ideas"] == [] and any("no trade" in n for n in s["swing"]["notes"])


def test_all_flag_turns_on_core_and_multibagger_and_off_strict(monkeypatch):
    import cli.setups as cs
    from typer.testing import CliRunner

    from cli.main import app

    seen = {}

    def fake(*a):
        seen["args"] = a
        return 0

    monkeypatch.setattr(cs, "setups_command", fake)
    CliRunner().invoke(app, ["setups", "--brief", "--strict", "--all"])
    top, value, refresh, as_json, markdown, no_news, with_core, mode, micro, multibagger, brief, strict, limit = seen["args"]
    assert with_core and multibagger and brief and not strict


def test_strict_lists_demand_zones_first():
    r = _r()
    r["swing"]["ideas"][2]["strategy"] = "demand"
    assert [i["symbol"] for i in strict_view(r)["swing"]["ideas"]] == ["CCC.NS", "AAA.NS"]
