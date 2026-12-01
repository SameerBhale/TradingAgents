"""Pick the best stock from a list the user gives, and say whether it is a swing or a value buy.

    r = pick(["WELSPUNLIV", "CYIENT", "CDSL", "LEMONTREE"])
    r["best"]     # {"symbol": ..., "kind": "swing" | "value" | None, "verdict": ...}
    r["rows"]     # one row per stock: swing check, value check, sources, concerns

Every stock runs the same rules as /trade-setups:

- Swing: the eight tested setups on the last close, the 5-10% stop / 10-20% target band,
  the delivery-% money filter (money leaving = AVOID) and each setup's live record for
  the GOOD / OK / AVOID grade, split into BEST / BETTER by success rate, U/D volume, RS.
- Value: the value screen's tests (stage-2 chart, ROE, debt, margin, growth, PEG, the
  one-off and cyclical traps) on Yahoo's snapshot cross-checked with Screener.in (P/E,
  ROE, debt and the latest quarter from the exchange filings) and NSE (promoter pledge).
  Fundamentals pass but the chart is not in stage 2 = OK (half size, or wait).

Nothing here is invented: a stock that fails both is reported as such, not forced.
"""

from __future__ import annotations

import pandas as pd

from tradingagents.dataflows import india
from tradingagents.dataflows.vendors import nse_results, screener as SCR
from tradingagents.dataflows.vendors.yahoo.bulk import fundamentals_snapshot
from tradingagents.scanner import (
    daily as D,
    data as data_mod,
    engine as E,
    strategies as S,
    value as V,
)

ORDER = {"BEST": 0, "BETTER": 1, "GOOD": 2, "OK": 3, "AVOID": 4}


def _f(x, n: int = 2):
    try:
        return None if x is None or x != x else round(float(x), n)
    except (TypeError, ValueError):
        return None


def _swing(sym: str, ind: pd.DataFrame, market: pd.DataFrame, records: dict, micro_records: dict,
           is_micro: bool) -> dict:
    row, tail = ind.iloc[-1], ind.iloc[-260:]
    out = {"verdict": "AVOID", "setup": None, "why": "no tested setup on the last close"}
    if S.has_jump(tail):
        return {**out, "why": "a demerger or unadjusted split in the last year: levels are not reliable"}
    recent = []
    best = None
    shared: dict = {}
    for name in S.STRATEGIES:
        sig = S.signals(name, tail, market, shared)
        if sig.iloc[-10:-1].any():
            recent.append(S.LABELS[name])
        if not bool(sig.iloc[-1]):
            continue
        s = S.setup_for(name, row)
        if s is None or s.entry <= s.stop:
            continue
        target = s.target if s.target is not None else s.entry
        reward = (target - s.entry) / s.entry * 100
        if name not in S.STOP_BAND_EXEMPT and not D.SWING_TARGET_BAND[0] - 0.05 <= reward <= D.SWING_TARGET_BAND[1] + 0.05:
            continue
        mf = S.money_flow(name, row)
        rec = (micro_records if is_micro else records).get(name, {})
        if mf == "out":
            grade, why = "AVOID", f"funds are cutting delivery ({_f(row.get('dp_trend'))}x): the worst group in every test"
        elif is_micro and D.micro_research_avoid(name):
            grade, why = "AVOID", "micro caps lost on this setup in the 10-year test"
        else:
            grade = (D._grade(name, rec, D.MICRO_MIN_YEAR, D.MICRO_MIN_SIX) if is_micro
                     else D._grade(name, records.get(name, {})))
            if grade == "GOOD" and mf != "in" and mf != "exempt":
                grade = "OK"
            why = D._record_reason(rec) if grade != "GOOD" else "setup making money lately, funds taking delivery"
        confirmed = D.confirmations(None, row, rec) if grade == "GOOD" else []
        tier = D.tier_of(grade, confirmed)
        cand = {
            "verdict": tier, "setup": S.LABELS[name], "why": why, "confirmed": confirmed,
            "entry": s.entry, "entry_type": s.entry_type, "max_entry": D.max_entry_for(s),
            "stop": s.stop, "target": round(target, 2),
            "risk_pct": round((s.entry - s.stop) / s.entry * 100, 1), "reward_pct": round(reward, 1),
            "money_flow": mf, "record_12m": rec.get("12m", {}),
        }
        if best is None or ORDER[cand["verdict"]] < ORDER[best["verdict"]]:
            best = cand
    out = best or out
    out["recent_signals"] = recent
    return out


def _value(sym: str, ind: pd.DataFrame, f: dict, x: dict, pledge: float | None, cap: str) -> dict:
    fails, concerns = [], list(SCR.concerns(x))
    pe = x.get("pe") or f.get("trailingPE")
    roe = (x["roe"] / 100) if x.get("roe") is not None else f.get("returnOnEquity")
    de = x["debt_equity"] * 100 if x.get("debt_equity") is not None else f.get("debtToEquity")
    rg, eg, om = f.get("revenueGrowth"), f.get("earningsGrowth"), f.get("operatingMargins")
    # Growth: Screener's latest quarter (filings) wins over Yahoo's snapshot when present.
    if x.get("q_sales_yoy") is not None:
        rg = x["q_sales_yoy"] / 100
    if x.get("q_profit_yoy") is not None:
        eg = x["q_profit_yoy"] / 100
    if pe is None or pe <= 0:
        fails.append("no positive P/E (losses)")
    if roe is None or roe < 0.15:
        fails.append(f"ROE {_f((roe or 0) * 100, 1)}% (needs 15%+)")
    if de is not None and de > 100:
        fails.append(f"debt/equity {de:.0f}% (max 100%)")
    if om is not None and om < 0.10:
        fails.append(f"operating margin {om * 100:.1f}% (needs 10%+)")
    if rg is None or rg <= 0:
        fails.append("sales not growing")
    if eg is None or eg <= 0:
        fails.append("profit not growing")
    if eg is not None and rg is not None and eg > 1.0 and rg < 0.30:
        fails.append("profit jump far ahead of sales: a one-off or a low base")
    sector = (india.industry(sym) or f.get("sector") or "").lower()
    if pe and pe < 8 and any(w in sector for w in V.CYCLICAL):
        fails.append("cyclical at a very low P/E: peak earnings")
    peg = pe / (eg * 100) if pe and eg and eg > 0 else None
    if peg is not None and peg > 1.5:
        fails.append(f"PEG {peg:.1f} (max 1.5): the price already assumes the growth")
    if pledge:
        concerns.append(f"{pledge:.1f}% of promoter shares pledged (NSE)")
    if cap == "Micro":
        concerns.append("micro cap: thin float, operator and circuit risk; half of the size")
    pattern = V._pattern(ind)
    r = ind.iloc[-1]
    entry = round(float(r["Close"]), 2)
    stop = max(min(float(r["sma50"]) * 0.98, entry * (1 - V.STOP_MIN / 100)), entry * (1 - V.STOP_MAX / 100))
    target = entry + V.TARGET_R * (entry - stop)
    if fails:
        verdict, why = "AVOID", "; ".join(fails)
    elif pattern is None:
        verdict, why = "OK", "fundamentals pass, but the chart is not in a stage-2 uptrend yet: half size, or wait"
    elif concerns:
        verdict, why = "OK", "; ".join(concerns)
    else:
        verdict, why = "GOOD", "quality growth at a fair price, in an uptrend"
    return {
        "verdict": verdict, "why": why, "fails": fails, "concerns": concerns, "chart": pattern or "not stage 2",
        "pe": _f(pe, 1), "roe_pct": _f((roe or 0) * 100, 1) if roe is not None else None,
        "debt_equity_pct": _f(de, 0), "sales_growth_pct": _f((rg or 0) * 100, 1) if rg is not None else None,
        "profit_growth_pct": _f((eg or 0) * 100, 1) if eg is not None else None, "peg": _f(peg),
        "entry": entry, "stop": round(stop, 2), "target": round(target, 2),
        "risk_pct": round((entry - stop) / entry * 100, 1), "reward_pct": round((target / entry - 1) * 100, 1),
        "analyst_target": _f(f.get("targetMeanPrice")),
    }


def pick(symbols: list[str], md=None) -> dict:
    md = md or data_mod.load()
    market = E.market_frame(md.nifty, md.stocks)
    S.warm_indicators([*md.stocks.values(), *getattr(md, "micro", {}).values()])
    inds = {s: S.indicators(d) for s, d in md.stocks.items()}
    micro = {s: S.indicators(d) for s, d in getattr(md, "micro", {}).items()}
    wanted = []
    for raw in symbols:
        sym = (india.resolve_india_symbol(raw) or raw.strip().upper())
        sym = sym if sym.endswith(".NS") else sym.removesuffix(".BO") + ".NS"
        if sym not in wanted:
            wanted.append(sym)
    # Stocks outside the scanned universe: fetch their bars the same way (Upstox, Yahoo, NSE).
    extra_secs = {s: sec for s in wanted if s not in inds and s not in micro and (sec := india.lookup(s))}
    extra = {}
    if extra_secs:
        frames, _ = data_mod.fetch_prices(extra_secs, md.settled)
        extra = {s: S.indicators(d) for s, d in frames.items() if len(d) > 260}
    S.add_rs_rank(inds, {**micro, **extra})
    deliv = D._delivery(market.index)
    for s in wanted:
        ind = inds.get(s) if s in inds else micro.get(s, extra.get(s))
        if ind is not None:
            col = s.removesuffix(".NS")
            S.add_delivery(ind, deliv.get(col))
    records = D._records(inds, market, f"{md.last.isoformat()}-{len(inds)}")
    micro_records = (D._records(micro, market, f"{md.last.isoformat()}-{len(micro)}",
                                min_turnover_cr=data_mod.MICRO_MIN_TURNOVER_CR, tag="-micro") if micro else {})
    have = [s for s in wanted if s in inds or s in micro or s in extra]
    funds = fundamentals_snapshot(sorted(have), stamp=str(md.last)) if have else {}

    rows = []
    for s in wanted:
        ind = inds.get(s) if s in inds else micro.get(s, extra.get(s))
        sec = md.securities.get(s) or india.lookup(s)
        row = {"symbol": s, "name": sec.name if sec else s, "cap": india.cap_class(s), "industry": india.industry(s)}
        if ind is None:
            rows.append({**row, "error": "no price history found (check the NSE symbol)"})
            continue
        last = ind.iloc[-1]
        is_micro = s in micro or row["cap"] == "Micro"
        try:
            x = SCR.checks(SCR.company(s, md.last))
        except Exception:
            x = {}
        try:
            own = nse_results.shareholding(s)
        except Exception:
            own = {}
        row.update({
            "date": str(ind.index[-1].date()), "close": _f(last["Close"]),
            "from_high_pct": _f((last["Close"] / last["high52_incl"] - 1) * 100, 1),
            "rs_rank": _f(last.get("rs_rank"), 0), "ud_ratio": _f(last.get("ud_ratio")),
            "dp_trend": _f(last.get("dp_trend")), "deliv_pct": _f(last.get("deliv_pct"), 1),
            "ret_12m_pct": _f((last["Close"] / ind["Close"].iloc[-250] - 1) * 100, 1) if len(ind) > 250 else None,
            "screener": x, "pledged_pct": own.get("pledged_pct"), "promoter_pct_nse": own.get("promoter_pct"),
            "sources": " + ".join(n for n, ok in (("Screener.in", bool(x)), ("NSE", bool(own)),
                                                  ("Yahoo", bool(funds.get(s)))) if ok) or "prices only",
        })
        row["swing"] = _swing(s, ind, market, records, micro_records, is_micro)
        row["value"] = _value(s, ind, funds.get(s) or {}, x, own.get("pledged_pct"), row["cap"])
        sw, va = row["swing"], row["value"]
        if ORDER[sw["verdict"]] <= ORDER[va["verdict"]] and sw["verdict"] != "AVOID":
            row["kind"], row["verdict"] = "swing", sw["verdict"]
        elif va["verdict"] != "AVOID":
            row["kind"], row["verdict"] = "value", va["verdict"]
        else:
            row["kind"], row["verdict"] = None, "AVOID"
        rows.append(row)

    def key(r):
        if r.get("error"):
            return (9, 0, 0)
        kind = r.get("kind")
        q = r["value"] if kind == "value" else r["swing"]
        # Ties: fewer concerns, then the market leader.
        return (ORDER[r["verdict"]], len(q.get("concerns", [])) + len(SCR.concerns(r["screener"])),
                -(r.get("rs_rank") or 0))

    rows.sort(key=key)
    best = rows[0] if rows and rows[0].get("verdict") not in (None, "AVOID") and not rows[0].get("error") else None
    return {
        "as_of": str(md.last),
        "best": {"symbol": best["symbol"], "kind": best["kind"], "verdict": best["verdict"]} if best else None,
        "rows": rows,
        "note": "Swing grades come from each setup's live record; value is not backtested. "
                "Fundamentals: Screener.in (filings) over Yahoo, pledge from NSE.",
    }


def render(r: dict) -> str:
    out = [f"# Pick from your list | close {r['as_of']}", ""]
    b = r["best"]
    if b:
        out.append(f"**Best: {b['symbol'].removesuffix('.NS')}, a {b['kind'].upper()} buy, {b['verdict']}**")
    else:
        out.append("**No stock on the list passes the swing or value rules today.**")
    out += ["", "| # | Stock | Cap | Swing | Value | Funds | Verdict |", "|---|---|---|---|---|---|---|"]
    for n, x in enumerate(r["rows"], 1):
        t = x["symbol"].removesuffix(".NS")
        if x.get("error"):
            out.append(f"| {n} | {t} | - | - | - | - | {x['error']} |")
            continue
        sw, va, sc = x["swing"], x["value"], x["screener"]
        swing = f"{sw['setup']}: {sw['verdict']}" if sw.get("setup") else "no setup"
        value = f"{va['verdict']}" + (f" ({va['fails'][0]})" if va["fails"] else "")
        funds = (f"deliv {x['dp_trend']}x" if x.get("dp_trend") is not None else "deliv n/a")
        if sc.get("inst_change_4q") is not None:
            funds += f"; FII+DII {sc['inst_change_4q']:+.1f} pts/yr"
        kind = f"{x['kind'].upper()} " if x.get("kind") else ""
        out.append(f"| {n} | {x['name']} ({t}) | {x['cap']} | {swing} | {value} | {funds} | **{kind}{x['verdict']}** |")
    out.append("")
    for x in r["rows"]:
        if x.get("error"):
            continue
        t, sw, va, sc = x["symbol"].removesuffix(".NS"), x["swing"], x["value"], x["screener"]
        out.append(f"**{t}** ({x['sources']}): close {x['close']:,}, {x['from_high_pct']}% from 52w high, "
                   f"RS {x['rs_rank']}, 12m {x['ret_12m_pct']}%")
        if sw.get("setup"):
            how = (f"limit buy at {sw['entry']:,}" if sw.get("entry_type") == "limit"
                   else f"buy above {sw['entry']:,} (max {sw['max_entry']:,})")
            out.append(f"- Swing {sw['setup']} **{sw['verdict']}**: {how}, "
                       f"stop {sw['stop']:,} -{sw['risk_pct']}%, target {sw['target']:,} +{sw['reward_pct']}% (half). {sw['why']}")
        else:
            rec = f" (signalled in the last 10 sessions: {', '.join(sw['recent_signals'])})" if sw.get("recent_signals") else ""
            out.append(f"- Swing: {sw['why']}{rec}")
        out.append(f"- Value **{va['verdict']}**: P/E {va['pe']}, ROE {va['roe_pct']}%, D/E {va['debt_equity_pct']}%, "
                   f"sales {va['sales_growth_pct']}% / profit {va['profit_growth_pct']}%, PEG {va['peg']}, chart {va['chart']}. "
                   f"{va['why']}")
        if va["verdict"] != "AVOID":
            out.append(f"  Plan: limit buy at or below {va['entry']:,}, stop {va['stop']:,} -{va['risk_pct']}%, "
                       f"target {va['target']:,} +{va['reward_pct']}%; review each quarterly result.")
        if sc.get("quarter"):
            out.append(f"- Filings ({sc['quarter']}, Screener): sales {sc.get('q_sales_yoy')}% / profit "
                       f"{sc.get('q_profit_yoy')}% YoY; promoters {sc.get('promoter_pct')}% "
                       f"({sc.get('promoter_change_4q') or 0:+.1f} pts/yr); pledged {x.get('pledged_pct')}% (NSE)")
        extra = [c for c in SCR.concerns(sc) if c not in va["concerns"]]
        if va["concerns"] or extra:
            out.append("- Concerns: " + "; ".join(va["concerns"] + extra))
        out.append("")
    out.append(r["note"] + " Not investment advice.")
    return "\n".join(out)
