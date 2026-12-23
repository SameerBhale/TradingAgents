"""The calls log: every published call, its real outcome, and your feedback.

Each `setups` run appends its calls to ``~/.tradingagents/calls.jsonl`` (once per
date, symbol and kind). ``review`` replays each swing/value call on the prices
that followed (same mechanics as the backtest: buy-stop or buy at the next open,
stop, target, time exit; swing calls since 2026-11-05: half at the target,
the rest on a 20-EMA close; a call that opens at or below its stop is
"invalidated", not a trade; a limit order waits up to LIMIT_DAYS sessions; prices logged before a split or bonus are
rescaled to Yahoo's adjusted bars) and summarizes the hit rate by verdict and strategy:
after costs, open trades included, against the Nifty over the same days, and with a
stock counted once while its earlier call of the same kind is still running.
``feedback`` attaches your notes. Together they show which calls
deserve more trust, and which need a rule change.
"""

from __future__ import annotations

import json
import math
import os
from datetime import date

import pandas as pd

NIFTY = "^NSEI"
COST_PCT = 0.30       # round trip, as in the backtests
LIMIT_DAYS = 60       # sessions a demand-zone limit order (a standing GTT) is left waiting
MAX_CHASE = 1.03      # a buy-stop that opens further above its trigger is not chased (daily.max_entry_for)
VERDICT_WORDS = ("BEST", "BETTER", "GOOD", "OK", "AVOID")


def calls_path() -> str:
    return os.environ.get("TRADINGAGENTS_CALLS_PATH") or os.path.join(
        os.path.expanduser("~"), ".tradingagents", "calls.jsonl"
    )


def _load(path: str | None = None) -> list[dict]:
    path = path or calls_path()
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh if line.strip()]


def _save(rows: list[dict], path: str | None = None) -> None:
    path = path or calls_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, default=str) + "\n")
    os.replace(tmp, path)


def record(setups: dict, path: str | None = None) -> int:
    """Log the swing, value and core calls of a ``setups`` result. Returns how many are new."""
    rows = _load(path)
    seen = {(r["as_of"], r["symbol"], r["kind"]) for r in rows}
    as_of = setups["as_of"]
    new = []
    for i in setups["swing"]["ideas"]:
        new.append({"as_of": as_of, "kind": "swing", "symbol": i["symbol"], "strategy": i["strategy"],
                    "grade": i["grade"], "tier": i.get("tier") or i["grade"], "cap": i["cap"],
                    "entry_type": i["entry_type"], "entry": i["entry"],
                    "stop": i["stop"], "target": i["target"], "hold_sessions": i["hold_sessions"],
                    "verdict": i["verdict"], "exit": "half_ema20", "money_flow": i.get("money_flow"), "ref_close": i.get("close")})
    for v in setups.get("value", {}).get("picks", []):
        new.append({"as_of": as_of, "kind": "value", "symbol": v["symbol"], "strategy": "value", "grade": "V",
                    "cap": v["cap"], "entry_type": "open", "entry": v["entry"], "stop": v["stop"],
                    "target": v["target"], "hold_sessions": 120, "verdict": v.get("verdict", "VALUE"),
                    "ref_close": v.get("close")})
    for p in setups.get("core", {}).get("picks", []):
        if p["action"].startswith(("BUY", "WAIT")):
            new.append({"as_of": as_of, "kind": "core", "symbol": p["symbol"], "strategy": "momentum",
                        "grade": "M", "cap": p["cap"], "entry_type": "open", "entry": p["close"],
                        "stop": p["stop"], "target": None, "hold_sessions": 63, "verdict": p["action"],
                        "ref_close": p["close"]})
    added = [r for r in new if (r["as_of"], r["symbol"], r["kind"]) not in seen]
    if added:
        _save(rows + added, path)
    return len(added)


def feedback(symbol: str, note: str, rating: str | None = None, as_of: str | None = None,
             path: str | None = None) -> dict:
    """Attach a note (and good/bad) to the latest call on ``symbol`` (or the one on ``as_of``)."""
    rows = _load(path)
    sym = symbol.upper()
    matches = [r for r in rows if r["symbol"].upper().removesuffix(".NS") == sym.removesuffix(".NS")
               and (as_of is None or r["as_of"] == as_of)]
    if not matches:
        raise ValueError(f"no logged call on {symbol}" + (f" from {as_of}" if as_of else ""))
    target = max(matches, key=lambda r: r["as_of"])
    target.setdefault("feedback", []).append({"on": date.today().isoformat(), "note": note, "rating": rating})
    _save(rows, path)
    return target


# Split and bonus ratios seen on NSE (1:1 bonus = 2, 5-for-1 split = 5, ...).
_SPLIT_RATIOS = (1.5, 2.0, 2.5, 3.0, 4.0, 5.0, 6.0, 8.0, 10.0, 20.0, 25.0, 50.0, 100.0)


def split_factor(call: dict, bars: pd.DataFrame) -> float:
    """How many times Yahoo's adjusted bars shrank the call's prices (1.0 = no split since).

    Yahoo back-adjusts history for splits and bonuses, so a call logged before
    one carries prices on the old share count. The call's reference price
    (``ref_close``, or the entry for older calls) is compared with the adjusted
    close of its own day; only a ratio close to a real split ratio counts, so a
    buy-stop a few percent above the close is never mistaken for one.
    """
    upto = bars[bars.index <= pd.Timestamp(call["as_of"])]
    ref = call.get("ref_close") or call.get("entry")
    if upto.empty or not ref:
        return 1.0
    f = float(ref) / float(upto["Close"].iloc[-1])
    if 0.7 < f < 1.35:
        return 1.0
    for r in _SPLIT_RATIOS:
        for cand in (r, 1 / r):
            if abs(math.log(f / cand)) < 0.08:
                return cand
    return 1.0


def outcome(call: dict, bars: pd.DataFrame) -> dict:
    """What happened after a swing/value/core call, on the daily bars that followed."""
    after = bars[bars.index > pd.Timestamp(call["as_of"])]
    if after.empty:
        return {"status": "pending"}
    f = split_factor(call, bars)
    adj = {}
    if f != 1.0:
        call = {**call, **{k: (call[k] / f if call.get(k) else call.get(k)) for k in ("entry", "stop", "target")}}
        adj = {"split_factor": f}
    first = after.iloc[0]
    if call["entry_type"] == "stop":
        if first["High"] < call["entry"]:
            return {"status": "not triggered", **adj}
        entry = max(call["entry"], first["Open"])
        if entry > call["entry"] * MAX_CHASE:
            return {"status": "not triggered", **adj}
    elif call["entry_type"] == "limit":
        hit = (after["Low"].iloc[:LIMIT_DAYS] <= call["entry"]).to_numpy()
        if not hit.any():
            return {"status": "waiting" if len(after) < LIMIT_DAYS else "not triggered", **adj}
        after = after.iloc[int(hit.argmax()):]
        first = after.iloc[0]
        entry = min(call["entry"], first["Open"])
    else:
        entry = first["Open"]
    stop, target = call["stop"], call.get("target")
    if entry <= stop:
        # Opened at or below the stop: the plan is void before the buy, so no trade.
        return {"status": "invalidated", "gap_pct": round((first["Open"] / call["entry"] - 1) * 100, 2), **adj}
    res = _replay(call, bars, after, entry, stop, target)
    out = after.index[res["days"] - 1]
    return {**res, "entry_date": str(after.index[0].date()), "last_date": str(out.date()), **adj}


def _replay(call: dict, bars: pd.DataFrame, after: pd.DataFrame, entry: float, stop: float,
            target: float | None) -> dict:
    if call.get("exit") == "half_ema20" and target:
        return _outcome_trailing(bars, after, entry, stop, entry + (target - call["entry"]))
    window = after.iloc[: call["hold_sessions"]]
    for k, (_, b) in enumerate(window.iterrows()):
        if b["Low"] <= stop:
            px = min(stop, b["Open"]) if k > 0 else stop
            return {"status": "stop", "ret_pct": round((px / entry - 1) * 100, 2), "days": k + 1}
        if target and b["High"] >= target:
            px = max(target, b["Open"]) if k > 0 else target
            return {"status": "target", "ret_pct": round((px / entry - 1) * 100, 2), "days": k + 1}
    last = window.iloc[-1]
    if len(window) < call["hold_sessions"]:
        return {"status": "open", "ret_pct": round((last["Close"] / entry - 1) * 100, 2), "days": len(window)}
    return {"status": "time", "ret_pct": round((last["Close"] / entry - 1) * 100, 2), "days": len(window)}


def _outcome_trailing(bars: pd.DataFrame, after: pd.DataFrame, entry: float, stop: float,
                      target: float) -> dict:
    """The no-time-limit swing exit: half at the target, the rest on a 20-EMA close."""
    from tradingagents.scanner.strategies import run_exit

    ema20 = bars["Close"].ewm(span=20, adjust=False).mean().reindex(after.index)
    arr = [after[k].to_numpy(dtype=float) for k in ("Open", "High", "Low", "Close")]
    res = run_exit(*arr, ema20.to_numpy(dtype=float), 0, entry, stop, target)
    if res is None:
        hit = bool((after["High"] >= target).any())
        return {"status": "open", "ret_pct": round((after["Close"].iloc[-1] / entry - 1) * 100, 2),
                "days": len(after), "half_sold": hit}
    gross, j, outcome = res
    status = "stop" if outcome == "stop" else "target"
    return {"status": status, "exit_detail": outcome, "ret_pct": round(gross * 100, 2), "days": j + 1}


def _nifty_pct(r: dict, nifty: pd.DataFrame | None) -> float | None:
    """The Nifty from the open of the call's entry day to the close of its exit (or latest) day."""
    if nifty is None or nifty.empty or not r.get("entry_date"):
        return None
    w = nifty.loc[r["entry_date"]: r["last_date"]]
    return round(float(w["Close"].iloc[-1] / w["Open"].iloc[0] - 1) * 100, 2) if len(w) else None


def _mark_repeats(rows: list[dict]) -> None:
    """``repeat``: a call on a stock whose earlier bought call of the same kind had not exited yet."""
    busy: dict[tuple, str] = {}
    for r in sorted(rows, key=lambda r: r["as_of"]):
        key = (r["kind"], r["symbol"])
        r["repeat"] = r["as_of"] < busy.get(key, "")
        if r.get("ret_pct") is not None and not r["repeat"]:
            busy[key] = "9999" if r["status"] == "open" else r["last_date"]


def _verdict_word(r: dict) -> str:
    for text in (r.get("tier"), r.get("verdict")):
        word = str(text or "").replace(":", " ").replace(",", " ").split(" ")[0]
        if word in VERDICT_WORDS:
            return word
    return "older scale"


def _stats(d: pd.DataFrame) -> dict:
    out = {"n": int(len(d)), "open": int((d["status"] == "open").sum()),
           "win_rate": round(float((d["net_pct"] > 0).mean() * 100), 0),
           "avg_ret_pct": round(float(d["net_pct"].mean()), 2)}
    v = d.dropna(subset=["nifty_pct"])
    if len(v):
        edge = v["net_pct"] - v["nifty_pct"]
        out |= {"nifty_pct": round(float(v["nifty_pct"].mean()), 2), "vs_nifty_pct": round(float(edge.mean()), 2),
                "beat_nifty": round(float((edge > 0).mean() * 100), 0)}
    return out


def review(bars_by_symbol: dict[str, pd.DataFrame], path: str | None = None) -> dict:
    """Every call's outcome, and the results by group. ``bars_by_symbol`` may carry the Nifty
    (``^NSEI``) for the comparison. Rows keep the gross ``ret_pct``; ``net_pct`` and all averages
    are after COST_PCT."""
    nifty = bars_by_symbol.get(NIFTY)
    out = []
    for r in _load(path):
        bars = bars_by_symbol.get(r["symbol"])
        row = {**r, **(outcome(r, bars) if bars is not None else {"status": "no data"})}
        row["net_pct"] = round(row["ret_pct"] - COST_PCT, 2) if row.get("ret_pct") is not None else None
        row["nifty_pct"] = _nifty_pct(row, nifty)
        row["verdict_word"] = _verdict_word(row)
        out.append(row)
    if not out:
        return {"calls": 0, "rows": []}
    _mark_repeats(out)
    df = pd.DataFrame(out)
    df[["net_pct", "nifty_pct"]] = df[["net_pct", "nifty_pct"]].astype(float)
    bought = df[df["net_pct"].notna() & ~df["repeat"].astype(bool)]
    closed = bought[bought["status"] != "open"]

    def group(col):
        return {str(k): _stats(g) for k, g in bought.groupby(col)}

    return {
        "calls": int(len(df)),
        "by_status": df["status"].value_counts().to_dict(),
        "repeats": int((df["repeat"].astype(bool) & df["net_pct"].notna()).sum()),
        "bought": int(len(bought)),
        "closed": int(len(closed)),
        "win_rate": round(float((closed["net_pct"] > 0).mean() * 100), 1) if not closed.empty else None,
        "avg_ret_pct": round(float(closed["net_pct"].mean()), 2) if not closed.empty else None,
        "by_kind": group("kind"), "by_grade": group("grade"), "by_strategy": group("strategy"),
        "by_verdict": {f"{k} {w}": _stats(g) for (k, w), g in bought.groupby(["kind", "verdict_word"])},
        "feedback": [r for r in out if r.get("feedback")],
        "rows": out,
    }
