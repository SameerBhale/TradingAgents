"""Record of every option trade given to the user (shown by /optiontrade or mailed by the watcher), its
outcome, and the user's feedback, so the rule can be checked against real life and improved.

    ~/.tradingagents/options/trades.json   {key: record}

A record is written the first time a trade is shown or alerted (with the levels given and the live NSE
premium at that moment), settled after the close (the day is replayed through the same engine, so the
outcome is exactly what the rule did: half at target, stop, trail, 15:15), and can carry feedback
("took it at 98, sold at 135" / "skipped: late"). `review` compares the live record with the backtest.
"""

from __future__ import annotations

import json
import os
from datetime import date, datetime, time

from tradingagents.options.data import INDICES

BACKTEST = {"PUT": "win 41-53%, PF 2.60-4.81 (2022-24 / 2025-26)",          # docs/OPTIONS.md
            "ORB": "win ~41%, PF 1.51-1.92 by year 2022-26"}
MIN_FOR_REVIEW = 20


def _path() -> str:
    p = os.path.join(os.path.expanduser("~"), ".tradingagents", "options")
    os.makedirs(p, exist_ok=True)
    return os.path.join(p, "trades.json")


def load() -> dict:
    p = _path()
    return json.load(open(p, encoding="utf-8")) if os.path.exists(p) else {}


def save(db: dict) -> None:
    tmp = _path() + ".tmp"
    json.dump(db, open(tmp, "w", encoding="utf-8"), indent=1, default=str)
    os.replace(tmp, _path())


def trade_id(t) -> str:
    return f"{t.signal_ts:%Y-%m-%d}-{t.key()}"


def record(t, via: str) -> None:
    """Note a trade the moment it is given (via 'optiontrade' or 'alert'). Idempotent per trade."""
    db = load()
    k = trade_id(t)
    r = db.get(k)
    from tradingagents.options.live import contract
    rule = getattr(t, "rule", "PUT")
    if r is None:
        r = db[k] = {
            "id": k, "rule": rule, "date": t.signal_ts.date().isoformat(), "symbol": t.symbol,
            "contract": contract(t) + (" (expiry-day ORB)" if rule == "ORB" and not t.strike else ""),
            "expiry": str(t.expiry), "grade": t.grade if rule == "PUT" else "ORB", "trigger": t.trigger,
            "idx_stop": t.idx_stop, "first_seen": datetime.now().isoformat(timespec="seconds"), "via": [],
            "state_seen": t.state, "outcome": None, "feedback": None}
    if via not in r["via"]:
        r["via"].append(via)
    if t.fill_ts and not r.get("entry"):            # keep the levels exactly as given at the BUY
        r.update({"entry": t.entry, "sl": t.sl, "target": t.target, "fill_ts": str(t.fill_ts),
                  "price_source": t.source, "live_quote": t.quote or None, "contract": contract(t),
                  "expiry": str(t.expiry), "trigger": t.trigger, "idx_stop": t.idx_stop,
                  "idx_target": getattr(t, "idx_target", None)})
    save(db)


def _result(t) -> dict:
    """Outcome from the engine's exits: % of premium per half, averaged, after charges for one lot."""
    from tradingagents.options.backtest import LOT, charges
    if not t.fill_ts or not t.exits:
        return {"status": "not triggered" if t.state == "CANCELLED" else "no fill"}
    legs = t.exits if len(t.exits) == 2 else t.exits * 2      # a full exit counts for both halves
    out_px = sum(e["premium"] for e in legs) / 2
    lot = LOT[t.symbol]
    ch = charges(t.symbol, t.entry * lot, out_px * lot, t.signal_ts.date())
    ret = ((out_px - t.entry) * lot - ch) / (t.entry * lot)
    return {"status": "closed", "exit_avg": round(out_px, 2), "ret%": round(100 * ret, 1), "win": ret > 0,
            "exits": [{k: (str(v) if k == "ts" else v) for k, v in e.items()} for e in t.exits]}


def settle(today: date | None = None) -> int:
    """Fill the outcome of every recorded trade whose day has closed. Returns how many were settled."""
    from tradingagents.options import live
    today = today or date.today()
    now = datetime.now()
    db = load()
    days = sorted({r["date"] for r in db.values() if r.get("outcome") is None})
    n = 0
    for ds in days:
        d = date.fromisoformat(ds)
        if d > today or (d == today and now.time() < time(15, 31)):
            continue
        by_key = {trade_id(t): t for t in live.all_trades(d, now=datetime.combine(d, time(15, 31)), live_quote=False)}
        for k, r in db.items():
            if r["date"] != ds or r.get("outcome") is not None:
                continue
            t = by_key.get(k)
            if t is None:
                r["outcome"] = {"status": "filtered out on replay"}
                continue
            if r.get("entry"):                         # score against the levels the user was given
                t.entry, t.sl, t.target = r["entry"], r["sl"], r["target"]
            r["outcome"] = _result(t)
            n += 1
    save(db)
    return n


def feedback(trade: str, took: bool | None, note: str) -> dict:
    db = load()
    matches = [k for k in db if k == trade or k.endswith(trade) or trade.upper() in k]
    if len(matches) != 1:
        raise ValueError(f"{len(matches)} trades match '{trade}'. Use the id from `tradingagents options review`.")
    r = db[matches[0]]
    r["feedback"] = {"took": took, "note": note, "at": datetime.now().isoformat(timespec="seconds")}
    save(db)
    return r


def review() -> str:
    settle()
    db = load()
    rows = sorted(db.values(), key=lambda r: r["id"])
    if not rows:
        return "No option trades given yet."
    lines = ["| Id | Contract | Grade | Entry | SL | Target | Outcome | Result | You |", "|---|---|---|---|---|---|---|---|---|"]
    closed: dict[str, list] = {"PUT": [], "ORB": []}
    for r in rows:
        o = r.get("outcome") or {"status": "open / today"}
        res = f"{o['ret%']:+.1f}%" if o.get("status") == "closed" else "-"
        how = " + ".join(e["reason"] for e in o.get("exits", [])) or o["status"]
        fb = r.get("feedback") or {}
        you = ("took" if fb.get("took") else "skipped" if fb.get("took") is False else "") + \
            (f": {fb['note']}" if fb.get("note") else "")
        lines.append(f"| {r['id']} | {r['contract']} | {r.get('grade', '')} | {r.get('entry', '-')} | {r.get('sl', '-')} | "
                     f"{r.get('target', '-')} | {how} | {res} | {you} |")
        if o.get("status") == "closed":
            closed.setdefault(r.get("rule", "PUT"), []).append(o)
    lines.append("")
    for rule, cl in closed.items():
        name = "Put rule" if rule == "PUT" else "Expiry-day ORB"
        if not cl:
            lines.append(f"{name}: no closed trades yet.")
            continue
        wins = [o["ret%"] for o in cl if o["win"]]
        losses = [o["ret%"] for o in cl if not o["win"]]
        pf = (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else float("inf")
        lines.append(f"{name}: {len(cl)} closed | win {100 * len(wins) / len(cl):.0f}% | avg "
                     f"{sum(o['ret%'] for o in cl) / len(cl):+.1f}% of premium | profit factor "
                     f"{'n/a' if pf == float('inf') else f'{pf:.2f}'} (backtest: {BACKTEST.get(rule, '-')})"
                     + (f". Too few to judge yet ({len(cl)} of {MIN_FOR_REVIEW}); no rule change."
                        if len(cl) < MIN_FOR_REVIEW else ". Enough to judge: compare with the backtest."))
    return "\n".join(lines)
