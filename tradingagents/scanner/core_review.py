"""Momentum core review: how each recent top-20 list did, and how the rules did month by month.

User request 2026-12-16: "analyse the list you gave me at month end along with the last 3 months' lists".
Lists: each month-end review in the window (rebuilt with momentum.ranking on data cut at that close, so a
past list sees only what was known then; a saved scan's list is used when one exists for that date) plus
any extra dates asked for (the 2026-12-16 list the user was shown).
Fills: buy at the next session's open, 0.15% costs a side. Stop: a close 15%+ under the buy price sells at
the next open (momentum.STOP_PCT, closing basis). Results to the end date's close.
"""

from __future__ import annotations

import glob
import json
import os
from dataclasses import replace
from datetime import date

import pandas as pd

from tradingagents.scanner import momentum as M
from tradingagents.scanner.data import MarketData

COST = 0.0015


def cut(md: MarketData, day: date) -> MarketData:
    ts = pd.Timestamp(day)
    return replace(md, stocks={s: d[d.index <= ts] for s, d in md.stocks.items()},
                   nifty=md.nifty[md.nifty.index <= ts], last=min(md.last, day))


def month_end_sessions(md: MarketData, start: date, end: date) -> list[date]:
    idx = md.nifty.index
    m = idx.to_period("M")
    ends = [idx[i].date() for i in range(len(idx) - 1) if m[i] != m[i + 1]]
    if idx[-1].date() == end and M.month_end(end) == end:
        ends.append(end)
    return [d for d in ends if start <= d <= end]


def saved_list(day: date) -> list[str] | None:
    for f in glob.glob(os.path.join(os.path.expanduser("~"), ".tradingagents", "scans", f"setups-{day}.json")):
        core = json.load(open(f, encoding="utf-8")).get("core") or {}
        picks = core.get("picks") if isinstance(core, dict) else None
        if picks:
            return [p["symbol"] for p in sorted(picks, key=lambda p: p["rank"])][: M.TOP_N]
    return None


def top_list(md: MarketData, day: date) -> tuple[list[str], dict, str]:
    view = cut(md, day)
    rank = M.ranking(view)
    ranks = dict(zip(rank["symbol"], rank["rank"], strict=False)) if not rank.empty else {}
    saved = saved_list(day)
    return (saved or list(rank["symbol"][: M.TOP_N])), ranks, ("saved scan" if saved else "rebuilt")


def _next_open(d: pd.DataFrame, after: date) -> tuple[pd.Timestamp, float] | None:
    later = d[d.index > pd.Timestamp(after)]
    return (later.index[0], float(later["Open"].iloc[0])) if len(later) else None


def hold(d: pd.DataFrame, entry_ts: pd.Timestamp, entry: float, end: date) -> dict:
    """Hold from an open to the end close, with the -15% closing stop."""
    w = d[(d.index >= entry_ts) & (d.index <= pd.Timestamp(end))]
    stop = entry * (1 - M.STOP_PCT / 100)
    hit = w.index[w["Close"] <= stop]
    if len(hit):
        after = w[w.index > hit[0]]
        px = float(after["Open"].iloc[0]) if len(after) else float(w["Close"].loc[hit[0]])
        return {"exit": px, "stopped": str(hit[0].date()), "ret": px / entry * (1 - COST) ** 2 - 1}
    px = float(w["Close"].iloc[-1])
    return {"exit": px, "stopped": None, "ret": px / entry * (1 - COST) ** 2 - 1}


def nifty_ret(md: MarketData, start: date, end: date) -> float:
    n = md.nifty
    o = _next_open(n, start)
    c = n[n.index <= pd.Timestamp(end)]["Close"].iloc[-1]
    return float(c / o[1] - 1) if o else 0.0


def list_result(md: MarketData, day: date, end: date) -> dict:
    names, _, src = top_list(md, day)
    rows = []
    for s in names:
        d = md.stocks.get(s)
        o = _next_open(d, day) if d is not None else None
        if o is None:
            continue
        r = hold(d, o[0], o[1], end)
        rows.append({"symbol": s.removesuffix(".NS"), "buy": round(o[1], 2), "exit": round(r["exit"], 2),
                     "ret_pct": round(r["ret"] * 100, 1), "stopped": r["stopped"]})
    avg = sum(r["ret_pct"] for r in rows) / len(rows) if rows else 0.0
    return {"list_date": str(day), "source": src, "stocks": rows, "avg_pct": round(avg, 2),
            "winners": sum(r["ret_pct"] > 0 for r in rows), "stopped": sum(bool(r["stopped"]) for r in rows),
            "nifty_pct": round(nifty_ret(md, day, end) * 100, 2)}


def rules_chain(md: MarketData, reviews: list[date], end: date, mode: str = "balanced",
                high_weight: float = 0.0) -> list[dict]:
    """Follow the rules from the first review: keep a holding while it ranks within 40, fill to 20, monthly.
    Approximation: slots equal-weighted at each review; a stopped slot sits in cash until the next review."""
    held: dict[str, float] = {}                       # symbol -> buy price
    out = []
    for k, r in enumerate(reviews):
        stop_at = reviews[k + 1] if k + 1 < len(reviews) else end
        if r >= end:
            break
        view = cut(md, r)
        rank = M.ranking(view, high_weight)
        ranks = dict(zip(rank["symbol"], rank["rank"], strict=False)) if not rank.empty else {}
        keep = [s for s in held if ranks.get(s, 10**9) <= M.KEEP_RANK]
        new = [s for s in rank["symbol"] if s not in keep][: M.TOP_N - len(keep)]
        on = M.regime_on(view)
        invested = 1.0 if on else M.MODES[mode]["invested_when_off"]
        sold = [s for s in held if s not in keep]
        slot = []
        for s in keep + new:
            d = md.stocks[s]
            o = _next_open(d, r)
            if o is None:
                continue
            if s in held:
                ent_ts, ent_px, base = o[0], o[1], held[s]
            else:
                ent_ts, ent_px, base = o[0], o[1] * (1 + COST), o[1] * (1 + COST)
                held[s] = base
            w = d[(d.index >= ent_ts) & (d.index <= pd.Timestamp(stop_at))]
            stop = base * (1 - M.STOP_PCT / 100)
            hit = w.index[w["Close"] <= stop]
            if len(hit):
                after = w[w.index > hit[0]]
                px = float(after["Open"].iloc[0]) if len(after) else float(w["Close"].loc[hit[0]])
                held.pop(s, None)
                slot.append(px * (1 - COST) / ent_px - 1)
            else:
                nxt = _next_open(d, stop_at) if stop_at < end else None
                px = nxt[1] if nxt else float(w["Close"].iloc[-1])
                slot.append(px / ent_px - 1)
        for s in sold:
            held.pop(s, None)
        ret = invested * sum(slot) / M.TOP_N - COST * len(sold) / M.TOP_N
        out.append({"review": str(r), "to": str(stop_at), "regime_on": on, "kept": len(keep), "new": len(new),
                    "sold": len(sold), "ret_pct": round(ret * 100, 2),
                    "nifty_pct": round(nifty_ret(md, r, stop_at) * 100, 2)})
    return out


def report(md: MarketData, start: date, end: date, extra: list[date]) -> str:
    reviews = month_end_sessions(md, start, end)
    lines = [f"# Momentum core review: lists from {start} to {end} (results to the {md.last} close)", ""]
    if md.last < end:
        lines += [f"Note: prices reach only {md.last}; results are to that close.", ""]
    lines += ["## Each list on its own (bought at the next open, held to the end, -15% closing stop)", "",
              "| List of | Source | Stocks | Average | Winners | Stopped | Nifty same days |", "|---|---|---|---|---|---|---|"]
    detail = []
    for day in sorted(set(r for r in reviews if r < md.last) | set(e for e in extra if e < md.last)):
        res = list_result(md, day, md.last)
        lines.append(f"| {res['list_date']} | {res['source']} | {len(res['stocks'])} | {res['avg_pct']:+.2f}% | "
                     f"{res['winners']}/{len(res['stocks'])} | {res['stopped']} | {res['nifty_pct']:+.2f}% |")
        best = sorted(res["stocks"], key=lambda x: -x["ret_pct"])
        detail.append(f"- {res['list_date']}: best " + ", ".join(f"{x['symbol']} {x['ret_pct']:+.1f}%" for x in best[:3])
                      + "; worst " + ", ".join(f"{x['symbol']} {x['ret_pct']:+.1f}%" for x in best[-3:][::-1])
                      + ("; stopped: " + ", ".join(f"{x['symbol']} ({x['stopped']})" for x in best if x["stopped"])
                         if res["stopped"] else ""))
    lines += ["", *detail, ""]
    chain = rules_chain(md, reviews, md.last)
    if chain:
        lines += ["## Following the rules from the first review (keep within top 40, refill to 20, monthly)", "",
                  "| Review | Held to | Market switch | Kept | New | Sold | Core | Nifty |", "|---|---|---|---|---|---|---|---|"]
        tot, ntot = 1.0, 1.0
        for c in chain:
            tot *= 1 + c["ret_pct"] / 100
            ntot *= 1 + c["nifty_pct"] / 100
            lines.append(f"| {c['review']} | {c['to']} | {'on' if c['regime_on'] else 'OFF'} | {c['kept']} | {c['new']} | "
                         f"{c['sold']} | {c['ret_pct']:+.2f}% | {c['nifty_pct']:+.2f}% |")
        lines += ["", f"Total: core {100 * (tot - 1):+.2f}%, Nifty {100 * (ntot - 1):+.2f}% "
                  "(approximation: slots equal-weighted at each review; 0.15% costs a side; cash in LIQUIDBEES counted at 0%, "
                  "it pays about 0.5% a month).", ""]
    lines += ["Three months is a very short test: the long record had flat and losing years. "
              + M.record_line() + " "
              "Use this to check the lists behave as expected, not to judge the strategy."]
    return "\n".join(lines)
