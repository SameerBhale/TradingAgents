"""V1-V6 for a card (roles/quant.md of ath-quant-desk, run locally). A card stops at its first failed stage."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from datetime import date
from functools import lru_cache
from typing import Callable

import numpy as np
import pandas as pd

from tradingagents.desk import metrics as M
from tradingagents.desk import settings as S
from tradingagents.desk import strategies as st
from tradingagents.desk.ledger import Ledger


@dataclass
class Card:
    id: str
    title: str
    file: str
    fn: Callable
    defaults: dict
    blocks: list[dict] = field(default_factory=list)
    beat_nifty_pp: float | None = None
    long_only: bool = True


CARDS = {c.id: c for c in [
    Card("D-001", "Turn of the month, Nifty", "docs/desk/cards/D-001-turn-of-month.md", st.turn_of_month,
         {"enter_days": 1, "exit_days": 3}, [{"enter_days": [1, 2, 3, 4], "exit_days": [1, 2, 3, 4, 5]}]),
    Card("D-002", "Residual momentum, liquid NSE stocks", "docs/desk/cards/D-002-residual-momentum.md",
         st.residual_momentum, {"formation": 12, "hold": 20},
         [{"formation": [6, 9, 12]}, {"hold": [10, 15, 20, 30]}], beat_nifty_pp=2.0),
    Card("D-003", "Low volatility, liquid NSE stocks", "docs/desk/cards/D-003-low-volatility.md",
         st.low_volatility, {"lookback": 250, "hold": 20},
         [{"lookback": [60, 125, 250]}, {"hold": [10, 20, 30]}], beat_nifty_pp=2.0),
]}
OPTIONS_CARD = "D-004"
TRY_STAGES = ("V1", "V2", "V2-cliff", "final", "V3-cost")


@lru_cache(maxsize=4)
def _panel(end: date) -> st.Panel:
    return st.research_panel().cut(end)


class Desk:
    def __init__(self, card: Card, log=print):
        self.card, self.log = card, log
        self.ledger = Ledger(card.id)

    # -- one run -------------------------------------------------------------------------------
    def run(self, params: dict, start: date, end: date, stage: str, stressed: bool = False):
        self.ledger.check_window(end, stage)
        p = _panel(end)
        daily, trades = self.card.fn(p, start, end, S.cost_side(stressed), **params)
        summ = M.summary(daily, trades, p.nifty.pct_change())
        summ["run"] = self.ledger.record(stage, {**params, **({"stressed": True} if stressed else {})}, summ, daily)
        return summ, daily, trades

    def bar(self, s: dict, min_pf: float = S.MIN_PROFIT_FACTOR) -> tuple[bool, str]:
        need = M.trades_needed(s["years"])
        why = []
        if s["pf"] < min_pf:
            why.append(f"PF {s['pf']} < {min_pf}")
        if s["trades"] < need:
            why.append(f"trades {s['trades']} < {need}")
        if self.card.beat_nifty_pp is not None and s["cagr_pct"] - s.get("bench_cagr_pct", 0) < self.card.beat_nifty_pp:
            why.append(f"return {s['cagr_pct']}%/yr vs Nifty {s.get('bench_cagr_pct')}%/yr: "
                       f"not {self.card.beat_nifty_pp} points better")
        return not why, "; ".join(why)

    # -- stages ---------------------------------------------------------------------------------
    def v1(self):
        s, _, _ = self.run(self.card.defaults, S.DATA_START, S.DEV_END, "V1")
        ok, why = self.bar(s)
        self.ledger.stage("V1", "pass" if ok else "fail", {"params": self.card.defaults, "result": s, "why": why})
        self.log(f"V1 {'PASS' if ok else 'FAIL'}: {_fmt(s)}{'  ' + why if why else ''}")
        return ok, s

    def _sweep(self, grid: dict, base: dict, start: date, end: date, stage: str):
        axes = list(grid)
        shape = [len(grid[a]) for a in axes]
        res = {}
        for combo in itertools.product(*[range(n) for n in shape]):
            params = {**base, **{a: grid[a][k] for a, k in zip(axes, combo)}}
            s, _, _ = self.run(params, start, end, stage)
            res[combo] = (params, s)
        floors = {}
        for combo, (_, s) in res.items():
            near = [res[c][1]["recovery"] for c in _neighbours(combo, shape) if c in res]
            floors[combo] = min([s["recovery"], *near])
        return res, floors

    def v2(self, v1s: dict):
        cur, cur_s = dict(self.card.defaults), v1s
        rows = []
        for b, grid in enumerate(self.card.blocks, 1):
            res, floors = self._sweep(grid, cur, S.DATA_START, S.DEV_END, "V2")
            ok = [c for c in res if self.bar(res[c][1])[0]]
            if not ok:
                rows.append({"block": b, "decision": "keep (no candidate clears the V1 bar)", "values": cur})
                self.log(f"V2 block {b}: no candidate clears the V1 bar; keeps {cur}")
                continue
            pick = max(ok, key=lambda c: floors[c])
            params, s = res[pick]
            better = (s["recovery"] >= cur_s["recovery"] * (1 + S.MIN_IMPROVEMENT)
                      and (s["net_pct"] >= cur_s["net_pct"] * (1 - S.MAX_PROFIT_GIVEBACK) if cur_s["net_pct"] > 0
                           else s["net_pct"] > cur_s["net_pct"]))
            if better and params != cur:
                rows.append({"block": b, "decision": "kept", "from": cur, "to": params,
                             "rf": [cur_s["recovery"], s["recovery"]], "net": [cur_s["net_pct"], s["net_pct"]]})
                self.log(f"V2 block {b}: KEPT {_diff(cur, params)} (RF {cur_s['recovery']} -> {s['recovery']}, "
                         f"net {cur_s['net_pct']}% -> {s['net_pct']}%)")
                cur, cur_s = params, s
            else:
                rows.append({"block": b, "decision": "keep current", "pick": params,
                             "rf": [cur_s["recovery"], s["recovery"]], "net": [cur_s["net_pct"], s["net_pct"]]})
                self.log(f"V2 block {b}: pick {_diff(cur, params) or 'same'} not clearly better "
                         f"(RF {cur_s['recovery']} vs {s['recovery']}); keeps current")
        cliff = []
        for b, grid in enumerate(self.card.blocks):
            for a, vals in grid.items():
                if cur[a] == self.card.defaults[a]:
                    continue
                k = vals.index(cur[a])
                for j in (k - 1, k + 1):
                    if 0 <= j < len(vals):
                        s, _, _ = self.run({**cur, a: vals[j]}, S.DATA_START, S.DEV_END, "V2-cliff")
                        cliff.append({"param": a, "value": vals[j], "pf": s["pf"]})
        bad = [c for c in cliff if c["pf"] <= 1]
        ok = not bad
        self.ledger.stage("V2", "pass" if ok else "fail", {"blocks": rows, "final": cur, "result": cur_s,
                                                           "cliff": cliff})
        self.log(f"V2 {'PASS' if ok else 'FAIL (cliff)'}: final {cur}; cliff runs "
                 f"{[(c['param'], c['value'], c['pf']) for c in cliff] or 'none (nothing changed)'}")
        return ok, cur, cur_s

    def v3(self, params: dict, final_s: dict, daily: pd.Series):
        st_s, _, _ = self.run(params, S.DATA_START, S.DEV_END, "V3-cost", stressed=True)
        cost_ok = st_s["pf"] >= S.MIN_PROFIT_FACTOR_STRESSED
        mc = M.monte_carlo(daily)
        mc_ok = mc.get("ruined_share", 1) <= S.MC_MAX_RUINED_SHARE and mc.get("dd_p95", 1) <= S.MC_MAX_DD_P95
        a, b = pd.Timestamp(final_s["start"]), pd.Timestamp(final_s["end"])
        edges = pd.date_range(a, b, periods=S.BLOCKS + 1)
        blocks = []
        for i in range(S.BLOCKS):
            lo = edges[i].date() if i == 0 else (edges[i] + pd.Timedelta(days=1)).date()
            s, _, _ = self.run(params, lo, edges[i + 1].date(), "V3-block")
            blocks.append({"from": str(lo), "to": str(edges[i + 1].date()), "pf": s["pf"], "trades": s["trades"],
                           "cagr_pct": s["cagr_pct"], "bench_cagr_pct": s.get("bench_cagr_pct")})
        blk_ok = sum(x["pf"] > 1 for x in blocks) >= S.MIN_PROFITABLE_BLOCKS
        ok = cost_ok and mc_ok and blk_ok
        self.ledger.stage("V3", "pass" if ok else "fail", {"stressed": st_s, "monte_carlo": mc, "blocks": blocks})
        self.log(f"V3 {'PASS' if ok else 'FAIL'}: stressed PF {st_s['pf']} ({'ok' if cost_ok else 'FAIL'}); "
                 f"MC dd p95 {mc.get('dd_p95')} ruined {mc.get('ruined_share')} ({'ok' if mc_ok else 'FAIL'}); "
                 f"blocks PF {[x['pf'] for x in blocks]} ({'ok' if blk_ok else 'FAIL'})")
        return ok

    def v4(self, params: dict, final_s: dict):
        if not self.card.blocks or params == self.card.defaults and not any(
                r.get("decision") == "kept" for r in self.ledger.data["stages"].get("V2", {}).get("blocks", [])):
            self.ledger.stage("V4", "skipped", {"why": "V2 changed nothing"})
            self.log("V4 skipped: V2 changed nothing")
            return
        start = pd.Timestamp(final_s["start"])
        months = (S.DEV_END.year - start.year) * 12 + S.DEV_END.month - start.month
        ins, out = S.WF_IN_MONTHS, S.WF_OUT_MONTHS
        folds = (months - ins) // out
        if folds < S.WF_MIN_FOLDS:
            ins = months - S.WF_MIN_FOLDS * out
            folds = S.WF_MIN_FOLDS
        if ins < 12:
            self.ledger.warn("not walked forward: too little history")
            self.ledger.stage("V4", "warning", {"why": "too little history"})
            self.log("V4: not walked forward (too little history) - warning")
            return
        grid = self.card.blocks[0]
        rows = []
        for k in range(folds):
            a = start + pd.DateOffset(months=k * out)
            m = a + pd.DateOffset(months=ins)
            z = min(m + pd.DateOffset(months=out), pd.Timestamp(S.DEV_END))
            res, floors = self._sweep(grid, params, a.date(), (m - pd.Timedelta(days=1)).date(), "V4-is")
            pick = max(res, key=lambda c: floors[c])
            p_is, s_is = res[pick]
            s_oos, _, _ = self.run(p_is, m.date(), z.date(), "V4-oos")
            rows.append({"is": [str(a.date()), str(m.date())], "pick": {x: p_is[x] for x in grid},
                         "is_cagr": s_is["cagr_pct"], "oos_cagr": s_oos["cagr_pct"], "oos_pf": s_oos["pf"]})
        is_mean = np.mean([r["is_cagr"] for r in rows])
        eff = float(np.mean([r["oos_cagr"] for r in rows]) / is_mean) if is_mean > 0 else 0.0
        share = float(np.mean([r["oos_pf"] > 1 for r in rows]))
        warns = []
        if eff < S.WF_MIN_EFFICIENCY:
            warns.append(f"walk-forward efficiency {eff:.2f} < {S.WF_MIN_EFFICIENCY}")
        if share < S.WF_MIN_PROFITABLE_FOLDS:
            warns.append(f"only {share:.0%} of walk-forward folds made money out of sample")
        for w in warns:
            self.ledger.warn(w)
        self.ledger.stage("V4", "warning" if warns else "pass", {"folds": rows, "efficiency": round(eff, 3),
                                                                 "profitable_share": share})
        self.log(f"V4 {'WARNING' if warns else 'ok'}: efficiency {eff:.2f}, profitable folds {share:.0%}, "
                 f"picks {[r['pick'] for r in rows]} (V2: { {x: params[x] for x in grid} })")

    def v5(self, final_s: dict, daily: pd.Series):
        # Tries = the alternatives chosen among on the same sample (full development window). Sub-window runs
        # (V3 blocks, V4 folds) are checks on other samples, not alternatives: their Sharpe ratios differ by
        # period, and counting them would inflate the luck bar (fixed 2026-12-16 after D-002's first V5).
        runs = [r for r in self.ledger.data["runs"] if r["stage"] in TRY_STAGES]
        series = [self.ledger.series[r["id"]] for r in runs]
        reps = M.independent_tries(series)
        srs = []
        for i in reps:
            x = series[i]
            sd = x.std(ddof=1)
            srs.append(float(x.mean() / sd) if sd > 0 else 0.0)
        d = M.deflated_sharpe(daily.to_numpy(), srs, n_trials=len(reps))
        ok = d["probability"] >= S.DSR_FAIL
        warns = []
        if ok and d["probability"] < S.DSR_WARN:
            warns.append(f"deflated Sharpe probability {d['probability']} < {S.DSR_WARN}")
        if (self.card.long_only and final_s["in_market_pct"] >= S.LONG_BIASED_SHARE * 100
                and final_s["cagr_pct"] <= final_s.get("bench_cagr_pct", -1e9)):
            warns.append(f"long-biased and not beating Nifty ({final_s['cagr_pct']}% vs {final_s.get('bench_cagr_pct')}%)")
        for w in warns:
            self.ledger.warn(w)
        self.ledger.stage("V5", "pass" if ok else "fail", {"dsr": d, "variants": len(runs), "independent": len(reps)})
        self.log(f"V5 {'PASS' if ok else 'FAIL'}: deflated Sharpe probability {d['probability']} over {len(runs)} "
                 f"runs ({len(reps)} independent tries){'; ' + '; '.join(warns) if warns else ''}")
        return ok

    def v6(self, params: dict):
        s, _, trades = self.run(params, S.HOLDOUT_START, S.HOLDOUT_END, "V6")
        ok, why = self.bar(s)
        self.ledger.stage("V6", "pass" if ok else "fail", {"params": params, "result": s, "why": why})
        self.log(f"V6 HOLD-OUT {'PASS' if ok else 'FAIL'}: {_fmt(s)}{'  ' + why if why else ''}")
        return ok

    def redo_v5(self) -> str:
        """Re-run V5 after the validator fix above, for a card it retired before its hold-out was read."""
        d = self.ledger.data
        if d["status"] != "retired at V5" or d.get("holdout"):
            self.log(f"{self.card.id}: nothing to redo ({d['status']})")
            return d["status"]
        d.setdefault("amendments", []).append(
            "2026-12-16: V5 re-run after a validator fix (sub-window runs were counted as tries); "
            f"first V5 verdict was {d['stages']['V5']}")
        params = d["final_params"]
        s, daily, _ = self.run(params, S.DATA_START, S.DEV_END, "final")
        status = "retired at V5"
        if self.v5(s, daily):
            self.ledger.save()
            status = "incubation" if self.v6(params) else "retired at V6"
        d["status"] = status
        self.ledger.save()
        return status

    # -- the whole card ---------------------------------------------------------------------------
    def validate(self) -> str:
        if self.ledger.data["status"] not in ("new",):
            self.log(f"{self.card.id} already decided: {self.ledger.data['status']} (the desk never re-runs a card)")
            return self.ledger.data["status"]
        self.ledger.data["status"] = "running"
        try:
            status = self._validate()
        except Exception:
            self.ledger.data["status"] = "error"
            self.ledger.save()
            raise
        self.ledger.data["status"] = status
        self.ledger.save()
        return status

    def _validate(self) -> str:
        ok, s1 = self.v1()
        if not ok:
            return "retired at V1"
        ok, params, s2 = self.v2(s1)
        if not ok:
            return "retired at V2"
        s, daily, _ = self.run(params, S.DATA_START, S.DEV_END, "final")
        self.ledger.data["final_params"] = params
        if not self.v3(params, s, daily):
            return "retired at V3"
        self.v4(params, s)
        if not self.v5(s, daily):
            return "retired at V5"
        self.ledger.save()                 # the hold-out is about to be spent: keep the record first
        if not self.v6(params):
            return "retired at V6"
        return "incubation"


def _neighbours(combo, shape):
    for ax in range(len(combo)):
        for d in (-1, 1):
            j = combo[ax] + d
            if 0 <= j < shape[ax]:
                yield combo[:ax] + (j,) + combo[ax + 1:]


def _diff(a: dict, b: dict) -> str:
    return ", ".join(f"{k} {a[k]} -> {b[k]}" for k in b if a.get(k) != b[k])


def _fmt(s: dict) -> str:
    return (f"{s['start']}..{s['end']} trades {s['trades']} PF {s['pf']} win {s['win_pct']}% "
            f"CAGR {s['cagr_pct']}% (Nifty {s.get('bench_cagr_pct')}%) maxDD {s['max_dd_pct']}% RF {s['recovery']} "
            f"Sharpe {s['sharpe']}")
