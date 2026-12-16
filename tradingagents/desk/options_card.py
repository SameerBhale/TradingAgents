"""D-004: the dormant put rule through the stages it can take (V1, V3, V5). No V6: it has no unseen data."""

from __future__ import annotations

import numpy as np
import pandas as pd

from tradingagents.desk import metrics as M
from tradingagents.desk import settings as S
from tradingagents.desk.ledger import Ledger

CARD = "D-004"
TRIES = 300            # option research tries on record (docs/OPTIONS.md), a conservative round figure
RISK = 0.02            # each trade risks 2% of the account (the bot's 1-2% rule, upper end)


INCUBATION_START = "2026-12-17"     # first session after the card's validation: forward paper from here


def put_rule_trades(slip_factor: float = 1.0, start=None) -> pd.DataFrame:
    """The live put rule's trade list, as `tradingagents options backtest` builds it."""
    from tradingagents.options import backtest as bt
    from tradingagents.options import live

    old = bt.SLIP
    bt.SLIP = old * slip_factor
    try:
        parts = [bt.run(symbols=[s], setups=[live.SETUP], v=live.rule_for(s), start=start) for s in live.SYMBOLS]
    finally:
        bt.SLIP = old
    parts = [p for p in parts if len(p)]
    if not parts:
        return pd.DataFrame()
    tr = pd.concat(parts, ignore_index=True)
    tr = tr[tr["side"].isin(live.SIDES)].copy()
    tr["symord"] = tr["symbol"].map({s: i for i, s in enumerate(live.SYMBOLS)})
    keep, busy, cnt = [], None, {}
    for i, r in tr.sort_values(["fill_ts", "dte", "symord"]).iterrows():
        if cnt.get(r["date"], 0) >= live.MAX_TRADES_DAY or (busy is not None and r["fill_ts"] < busy):
            continue
        keep.append(i)
        cnt[r["date"]] = cnt.get(r["date"], 0) + 1
        busy = r["exit_ts"]
    return tr.loc[keep].sort_values("fill_ts").reset_index(drop=True)


def _summ(tr: pd.DataFrame) -> dict:
    years = max((pd.Timestamp(tr["date"].max()) - pd.Timestamp(tr["date"].min())).days / 365.25, 0.25)
    eq = np.cumsum(tr["r"].to_numpy())
    return {"start": str(tr["date"].min()), "end": str(tr["date"].max()), "years": round(years, 2),
            "trades": len(tr), "pf": round(M.profit_factor(tr["ret"]), 3), "win_pct": round(tr["win"].mean() * 100, 1),
            "avg_r": round(float(tr["r"].mean()), 3), "max_dd_r": round(float((eq - np.maximum.accumulate(eq)).min()), 2),
            "net_pct": round(float(tr["r"].sum() * RISK * 100), 2), "cagr_pct": None, "max_dd_pct": None,
            "recovery": None, "sharpe": None}


def validate(log=print) -> str:
    led = Ledger(CARD)
    if led.data["status"] != "new":
        log(f"{CARD} already decided: {led.data['status']}")
        return led.data["status"]
    led.warn("no clean hold-out: the rule was chosen after seeing 2022-2026; only live paper trading can test it")
    led.warn("model premiums (VIX-based), not real option fills")
    tr = put_rule_trades()
    s = _summ(tr)
    led.record("V1", {"slip_factor": 1}, s, tr["r"].to_numpy())
    need = M.trades_needed(s["years"])
    v1 = s["pf"] >= S.MIN_PROFIT_FACTOR and s["trades"] >= need
    led.stage("V1", "pass" if v1 else "fail", {"result": s, "trades_needed": need})
    log(f"V1 {'PASS' if v1 else 'FAIL'}: {s['start']}..{s['end']} trades {s['trades']} (need {need}) PF {s['pf']} "
        f"win {s['win_pct']}% avg {s['avg_r']}R maxDD {s['max_dd_r']}R")
    status = "retired at V1"
    if v1:
        stressed = put_rule_trades(S.STRESSED_SLIPPAGE_FACTOR)
        ss = _summ(stressed)
        led.record("V3-cost", {"slip_factor": S.STRESSED_SLIPPAGE_FACTOR}, ss, stressed["r"].to_numpy())
        cost_ok = ss["pf"] >= S.MIN_PROFIT_FACTOR_STRESSED
        mc = M.monte_carlo_trades(tr["r"], RISK)
        mc_ok = mc["ruined_share"] <= S.MC_MAX_RUINED_SHARE and mc["dd_p95"] <= S.MC_MAX_DD_P95
        parts = [tr.iloc[ix] for ix in np.array_split(np.arange(len(tr)), S.BLOCKS)]
        blocks = [{"from": str(b["date"].min()), "to": str(b["date"].max()), "trades": len(b),
                   "pf": round(M.profit_factor(b["ret"]), 3)} for b in parts]
        blk_ok = sum(b["pf"] > 1 for b in blocks) >= S.MIN_PROFITABLE_BLOCKS
        v3 = cost_ok and mc_ok and blk_ok
        led.stage("V3", "pass" if v3 else "fail", {"stressed": ss, "monte_carlo": mc, "blocks": blocks})
        log(f"V3 {'PASS' if v3 else 'FAIL'}: premium slippage x{S.STRESSED_SLIPPAGE_FACTOR} PF {ss['pf']} "
            f"({'ok' if cost_ok else 'FAIL'}); MC at {RISK:.0%}/trade dd p95 {mc['dd_p95']} ruined {mc['ruined_share']} "
            f"({'ok' if mc_ok else 'FAIL'}); blocks PF {[b['pf'] for b in blocks]} ({'ok' if blk_ok else 'FAIL'})")
        status = "retired at V3"
        if v3:
            d = M.deflated_sharpe(tr["r"].to_numpy(), n_trials=TRIES)
            v5 = d["probability"] >= S.DSR_FAIL
            if v5 and d["probability"] < S.DSR_WARN:
                led.warn(f"deflated Sharpe probability {d['probability']} < {S.DSR_WARN}")
            led.stage("V5", "pass" if v5 else "fail", {"dsr": d})
            log(f"V5 {'PASS' if v5 else 'FAIL'}: deflated Sharpe probability {d['probability']} with {TRIES} tries "
                f"(per-trade Sharpe {d['sr']} vs expected best of luck {d['sr_expected_max']})")
            status = "incubation (paper only, no hold-out)" if v5 else "retired at V5"
    led.stage("V6", "unavailable", {"why": "no unseen data"})
    led.data["status"] = status
    led.save()
    return status


def paper(log=print) -> dict:
    """Forward paper record since INCUBATION_START: the rule replayed on each finished session (model premiums)."""
    from datetime import date

    led = Ledger(CARD)
    if not led.data["status"].startswith("incubation"):
        return {"status": led.data["status"]}
    start = date.fromisoformat(INCUBATION_START)
    tr = put_rule_trades(start=start) if date.today() >= start else pd.DataFrame()
    out = {"status": led.data["status"], "since": INCUBATION_START, "trades": len(tr),
           "weeks": max((date.today() - start).days // 7, 0)}
    if len(tr):
        out.update({"pf": round(M.profit_factor(tr["ret"]), 3), "win_pct": round(tr["win"].mean() * 100, 1),
                    "avg_r": round(float(tr["r"].mean()), 3), "sum_r": round(float(tr["r"].sum()), 2),
                    "last": tr.tail(5)[["date", "symbol", "side", "strike", "r"]].to_dict("records")})
    ready = out["trades"] >= S.INCUBATION_MIN_TRADES and out["weeks"] >= S.INCUBATION_MIN_WEEKS
    out["verdict"] = ("ready for a verdict" if ready else
                      f"collecting: needs {S.INCUBATION_MIN_TRADES} trades and {S.INCUBATION_MIN_WEEKS} weeks")
    return out
