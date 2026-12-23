"""Silent paper record of every desk strategy (user, 2026-12-16: "paper trade it for a few days, no alerts,
just a record"). Run after each close; appends a snapshot to ~/.tradingagents/desk/paper.jsonl."""

from __future__ import annotations

import json
import os
from datetime import date, datetime

import pandas as pd

from tradingagents.desk import metrics as M
from tradingagents.desk import settings as S
from tradingagents.desk import strategies as st
from tradingagents.desk.ledger import desk_dir

PAPER_START = date(2026, 12, 17)


MOMENTUM_START = date(2026, 12, 31)   # D-005: first monthly review of the paper test (bought at the next open)
HIGH_WEIGHT = 1.0


def momentum_pair(frames: dict[str, pd.DataFrame]) -> dict:
    """Card D-005: the live momentum rules (top 20, keep within 40, -15% stop, balanced market switch)
    with the live score and with nearness to the 52-week high added, side by side since MOMENTUM_START."""
    from tradingagents.scanner import core_review as cr
    from tradingagents.scanner.data import NIFTY, MarketData

    nifty = frames[NIFTY]
    last = nifty.index[-1].date()
    out = {"title": "Momentum score + nearness to the 52-week high", "since": str(MOMENTUM_START)}
    if last <= MOMENTUM_START:
        return {**out, "note": f"starts with the {MOMENTUM_START} review"}
    md = MarketData({s: d for s, d in frames.items() if s not in st.NOT_STOCKS and s != NIFTY and len(d) > 260},
                    {}, nifty, last, last, {})
    reviews = cr.month_end_sessions(md, MOMENTUM_START, last)
    for name, weight in (("live_score", 0.0), ("with_high", HIGH_WEIGHT)):
        total = bench = 1.0
        for c in cr.rules_chain(md, reviews, last, high_weight=weight):
            total *= 1 + c["ret_pct"] / 100
            bench *= 1 + c["nifty_pct"] / 100
        out[f"{name}_pct"], out["nifty_pct"] = round((total - 1) * 100, 2), round((bench - 1) * 100, 2)
    return {**out, "reviews": sum(r < last for r in reviews)}


def _path() -> str:
    return os.path.join(desk_dir(), "paper.jsonl")


def snapshot(panel: st.Panel | None = None) -> dict:
    from tradingagents.desk import options_card
    from tradingagents.desk.pipeline import CARDS

    frames = None
    if panel is None:
        frames = st.fresh_frames()
        panel = st.panel_from_frames(frames)
    last = panel.close.index[-1].date()
    out = {"at": datetime.now().isoformat(timespec="seconds"), "session": str(last), "since": str(PAPER_START),
           "cards": {}}
    bench = panel.nifty.pct_change()
    for c in CARDS.values():
        params = c.defaults
        if last < PAPER_START:
            out["cards"][c.id] = {"note": "starts at the first close on/after " + str(PAPER_START)}
            continue
        if c.id in st.PICKERS:
            daily, trades = st.monthly_portfolio(panel, PAPER_START, last, S.cost_side(),
                                                 lambda q, i, f=st.PICKERS[c.id]: f(q, i, **params), enter_now=True)
        else:
            daily, trades = c.fn(panel, PAPER_START, last, S.cost_side(), **params)
        s = M.summary(daily, trades, bench) if len(daily) else {}
        out["cards"][c.id] = {"title": c.title, "return_pct": s.get("net_pct"), "nifty_pct":
                              round(float((1 + bench.loc[pd.Timestamp(PAPER_START):]).prod() - 1) * 100, 2),
                              "trades_incl_open": s.get("trades", 0), "max_dd_pct": s.get("max_dd_pct")}
    put = options_card.put_rule_trades(start=PAPER_START) if date.today() >= PAPER_START else pd.DataFrame()
    out["cards"]["D-004"] = {"title": "Put rule (replay, model premiums)", "trades": len(put),
                             "total_r": round(float(put["r"].sum()), 2) if len(put) else 0.0,
                             "pf": round(M.profit_factor(put["ret"]), 2) if len(put) else None}
    if frames is not None:
        try:
            out["cards"]["D-005"] = momentum_pair(frames)
        except Exception as exc:      # one card failing must not lose the day's record
            out["cards"]["D-005"] = {"error": f"{type(exc).__name__}: {exc}"}
    out["live_journal"] = _live_journals()
    return out


def _live_journals() -> dict:
    """What the silent watcher recorded: the main put rule (journal) and the pullback15 put."""
    from tradingagents.options import guard, journal

    ev = guard.evaluate(journal.load())
    pb_path = os.path.join(os.path.expanduser("~"), ".tradingagents", "options", "pullback15_trades.json")
    pb = json.load(open(pb_path, encoding="utf-8")) if os.path.exists(pb_path) else []
    pb = [r for r in pb if str(r.get("date", ""))[:10] >= str(PAPER_START)]
    return {"put_rule": {"closed": ev["trades"], "total_r": ev["total_r"]}, "pullback15": {"trades": len(pb)}}


def record() -> dict:
    snap = snapshot()
    with open(_path(), "a", encoding="utf-8") as f:
        f.write(json.dumps(snap, default=str) + "\n")
    return snap


def history() -> list[dict]:
    p = _path()
    return [json.loads(x) for x in open(p, encoding="utf-8")] if os.path.exists(p) else []
