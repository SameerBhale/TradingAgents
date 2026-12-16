"""Pause rules for the live put alerts, agreed 2026-12-16 before any live trade (algo desk D-004).

PAUSE (new BUY / GET READY alerts stop; exits of an open trade still go out) when either:
  - the live record falls MAX_DD_R from its peak (1.5 x the backtest's worst, -7.8R), or
  - the last ROLLING trades have a profit factor under MIN_ROLLING_PF.
REVIEW (a warning, alerts continue) when the NSE premium seen at the alerts runs more than
PREMIUM_GAP worse than the model's entry on the median of the last PREMIUM_N trades.
A pause stays until the user resumes it (`tradingagents options resume`).
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from statistics import median

MAX_DD_R = 12.0
ROLLING = 20
MIN_ROLLING_PF = 0.8
PREMIUM_GAP = 0.05
PREMIUM_N = 10


def _path() -> str:
    p = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")
    os.makedirs(p, exist_ok=True)
    return os.path.join(p, "guard.json")


def state() -> dict:
    p = _path()
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {"paused": False}


def _save(s: dict) -> None:
    json.dump(s, open(_path(), "w", encoding="utf-8"), indent=1)


def paused() -> bool:
    return bool(state().get("paused"))


def closed_r(db: dict) -> list[dict]:
    """Closed live trades in order, each with its R (return on premium x entry / risk per unit)."""
    rows = []
    for r in db.values():
        o = r.get("outcome") or {}
        if o.get("status") != "closed" or not r.get("entry") or not r.get("sl") or r["entry"] <= r["sl"]:
            continue
        rows.append({"id": r["id"], "at": r.get("fill_ts") or r["date"],
                     "r": o["ret%"] / 100 * r["entry"] / (r["entry"] - r["sl"]),
                     "entry": r["entry"], "quote": r.get("live_quote")})
    return sorted(rows, key=lambda x: x["at"])


def evaluate(db: dict) -> dict:
    rows = closed_r(db)
    eq, peak, dd = 0.0, 0.0, 0.0
    for x in rows:
        eq += x["r"]
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    out = {"trades": len(rows), "total_r": round(eq, 2), "drawdown_r": round(peak - eq, 2), "worst_dd_r": round(dd, 2),
           "rolling_pf": None, "premium_gap": None, "pause": None, "review": None}
    if peak - eq >= MAX_DD_R:
        out["pause"] = f"live record {peak - eq:.1f}R below its peak (limit {MAX_DD_R:.0f}R)"
    if len(rows) >= ROLLING:
        last = [x["r"] for x in rows[-ROLLING:]]
        loss = -sum(v for v in last if v < 0)
        pf = sum(v for v in last if v > 0) / loss if loss > 0 else float("inf")
        out["rolling_pf"] = round(pf, 2)
        if pf < MIN_ROLLING_PF and not out["pause"]:
            out["pause"] = f"profit factor of the last {ROLLING} trades {pf:.2f} (limit {MIN_ROLLING_PF})"
    gaps = [x["quote"] / x["entry"] - 1 for x in rows[-PREMIUM_N:] if isinstance(x["quote"], (int, float)) and x["entry"]]
    if len(gaps) >= PREMIUM_N:
        out["premium_gap"] = round(median(gaps), 4)
        if out["premium_gap"] > PREMIUM_GAP:
            out["review"] = (f"NSE premiums ran {out['premium_gap']:.1%} above the model's entry over the last "
                             f"{PREMIUM_N} trades (limit {PREMIUM_GAP:.0%}): the backtest may be too kind")
    return out


def check(send: bool = True) -> dict:
    """Evaluate after the day's trades settle; pause (once) and tell the user."""
    from tradingagents.options import journal

    ev = evaluate(journal.load())
    s = state()
    msgs = []
    if ev["pause"] and not s.get("paused"):
        s.update({"paused": True, "reason": ev["pause"], "since": datetime.now().isoformat(timespec="seconds")})
        _save(s)
        msgs.append(("[Option] PUT ALERTS PAUSED",
                     f"Pause rule hit: {ev['pause']}.\nNo new BUY alerts until you resume "
                     "(tradingagents options resume). Rules agreed 2026-12-16, before any live trade."))
    if ev["review"] and s.get("review_sent") != ev["review"]:
        s["review_sent"] = ev["review"]
        _save(s)
        msgs.append(("[Option] REVIEW: premiums vs backtest", ev["review"]))
    if send:
        from tradingagents.options.notify import send as notify
        for subject, body in msgs:
            try:
                notify(subject, body)
            except Exception:
                pass
    return {**ev, "paused": s.get("paused", False), "reason": s.get("reason")}


def resume() -> None:
    s = state()
    s.update({"paused": False, "resumed": datetime.now().isoformat(timespec="seconds")})
    _save(s)
