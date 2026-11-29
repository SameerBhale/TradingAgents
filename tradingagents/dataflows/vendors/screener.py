"""Screener.in company pages: a second source for Indian fundamentals next to Yahoo.

    c = company("LEMONTREE")
    c["ratios"]        # {"pe": 36.7, "roe": 19.2, "roce": 14.1, "market_cap_cr": 9789, ...}
    c["quarters"]      # [{"period": "Sep 2026", "sales": 361, "op_profit": 159, "opm": 44, "profit": 80}, ...]
    c["annual"]        # [{"period": "Mar 2026", "sales": 1444, "profit": 288}, ..., {"period": "TTM", ...}]
    c["holding"]       # [{"period": "Sep 2026", "promoters": 22.32, "fii": 18.27, "dii": 14.80, ...}, ...]
    checks(c)          # latest quarter vs a year ago, institutions and promoters over 4 quarters

Why: Yahoo's snapshot for Indian stocks is often stale or on a different basis (ROE,
"earnings growth" off a tiny base). Screener publishes the exchange filings as tables,
including the 2025+ quarters that NSE's XBRL API no longer lists (SEBI's integrated
filing). Figures are Rs crore, consolidated when the company reports it, else standalone.

Public pages only, one request per stock per day (cached), paced politely. Any failure
returns {} so callers fall back to Yahoo alone.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from datetime import date
from html import unescape

import requests

from tradingagents.dataflows.config import get_config

logger = logging.getLogger(__name__)

_URL = "https://www.screener.in/company/{sym}/{basis}"
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Accept": "text/html,*/*"}
_MIN_GAP = 1.2  # seconds between requests
_lock = threading.Lock()
_last_call = 0.0

_RATIO_KEYS = {
    "Market Cap": "market_cap_cr", "Current Price": "price", "Stock P/E": "pe", "Book Value": "book_value",
    "Dividend Yield": "dividend_yield", "ROCE": "roce", "ROE": "roe",
}
_QUARTER_ROWS = {"Sales": "sales", "Revenue": "sales", "Operating Profit": "op_profit", "Financing Profit": "op_profit",
                 "OPM": "opm", "Financing Margin": "opm", "Net Profit": "profit", "EPS in Rs": "eps"}
_ANNUAL_ROWS = {"Sales": "sales", "Revenue": "sales", "Net Profit": "profit", "EPS in Rs": "eps"}
_HOLDING_ROWS = {"Promoters": "promoters", "FIIs": "fii", "DIIs": "dii", "Government": "govt", "Public": "public"}


def _folder() -> str:
    base = get_config().get("data_cache_dir") or os.path.join(os.path.expanduser("~"), ".tradingagents", "cache")
    path = os.path.join(base, "screener")
    os.makedirs(path, exist_ok=True)
    return path


def _get(url: str) -> str | None:
    global _last_call
    with _lock:
        wait = _MIN_GAP - (time.time() - _last_call)
        if wait > 0:
            time.sleep(wait)
        _last_call = time.time()
    try:
        r = requests.get(url, headers=_HEADERS, timeout=30)
    except requests.RequestException as exc:
        logger.warning("Screener fetch failed (%s)", type(exc).__name__)
        return None
    return r.text if r.status_code == 200 else None


def _num(text: str) -> float | None:
    t = text.replace(",", "").replace("%", "").replace("₹", "").replace("Cr.", "").replace("+", "").strip()
    try:
        return float(t)
    except ValueError:
        return None


def _cells(row: str) -> list[str]:
    return [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", unescape(c))).replace("\xa0", " ").strip()
            for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", row, re.S)]


def _table(html: str, section: str, wanted: dict[str, str]) -> list[dict]:
    """Columns of a Screener table as a list of {period, key: value}, oldest first."""
    m = re.search(rf'<section id="{section}".*?</section>', html, re.S)
    if not m:
        return []
    body = m.group(0)
    # Shareholding has a quarterly and a yearly table: keep the first (quarterly).
    t = re.search(r"<table.*?</table>", body, re.S)
    rows = re.findall(r"<tr[^>]*>(.*?)</tr>", t.group(0) if t else body, re.S)
    if not rows:
        return []
    periods = _cells(rows[0])[1:]
    cols = [{"period": p} for p in periods]
    for r in rows[1:]:
        c = _cells(r)
        if not c:
            continue
        label = c[0].rstrip(" %").strip()
        key = next((v for k, v in wanted.items() if label.startswith(k)), None)
        if key is None:
            continue
        for col, val in zip(cols, c[1:], strict=False):
            if key not in col:
                col[key] = _num(val)
    return [c for c in cols if c.get("period")]


def parse(html: str) -> dict:
    ratios = {}
    top = re.search(r'<ul id="top-ratios">(.*?)</ul>', html, re.S)
    if top:
        for li in re.findall(r"<li.*?</li>", top.group(1), re.S):
            name = re.search(r'<span class="name">(.*?)</span>', li, re.S)
            vals = re.findall(r'<span class="number">(.*?)</span>', li, re.S)
            if not name or not vals:
                continue
            key = _RATIO_KEYS.get(re.sub(r"\s+", " ", unescape(name.group(1))).strip())
            if key:
                ratios[key] = _num(vals[0])
    debt = _table(html, "balance-sheet", {"Borrowings": "borrowings", "Equity Capital": "equity_capital",
                                          "Reserves": "reserves"})
    return {
        "ratios": ratios,
        "quarters": _table(html, "quarters", _QUARTER_ROWS),
        "annual": _table(html, "profit-loss", _ANNUAL_ROWS),
        "balance": debt,
        "holding": _table(html, "shareholding", _HOLDING_ROWS),
    }


def company(symbol: str, day: date | None = None) -> dict:
    """Screener's tables for one NSE symbol (consolidated when filed), cached for the day."""
    sym = symbol.removesuffix(".NS").upper()
    stamp = (day or date.today()).isoformat()
    path = os.path.join(_folder(), f"{re.sub(r'[^A-Z0-9_&-]', '_', sym)}-{stamp}.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            pass
    out: dict = {}
    for basis in ("consolidated/", ""):
        html = _get(_URL.format(sym=sym, basis=basis))
        if not html:
            continue
        parsed = parse(html)
        if parsed["quarters"] and any(q.get("sales") for q in parsed["quarters"]):
            out = {**parsed, "basis": "Consolidated" if basis else "Standalone", "source": "screener.in"}
            break
    if out:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(out, fh)
    return out


def _yoy(now: float | None, then: float | None) -> float | None:
    if now is None or then is None or then <= 0:
        return None
    return round((now / then - 1) * 100, 1)


def checks(c: dict) -> dict:
    """The cross-checks the screens use (each key is None when Screener lacks the data)."""
    if not c:
        return {}
    q, h, a = c.get("quarters") or [], c.get("holding") or [], c.get("annual") or []
    out: dict = {"basis": c.get("basis"), **{k: c.get("ratios", {}).get(k) for k in ("pe", "roe", "roce")}}
    if len(q) >= 5:
        last, year_ago = q[-1], q[-5]
        out["quarter"] = last["period"]
        out["q_sales_yoy"] = _yoy(last.get("sales"), year_ago.get("sales"))
        out["q_profit_yoy"] = _yoy(last.get("profit"), year_ago.get("profit"))
        out["q_profit"] = last.get("profit")
        out["q_profit_year_ago"] = year_ago.get("profit")
    fy = [r for r in a if r["period"] != "TTM"]
    ttm = next((r for r in a if r["period"] == "TTM"), None)
    if ttm and fy:
        out["ttm_profit"] = ttm.get("profit")
        out["best_fy_profit"] = max((r.get("profit") or 0) for r in fy[-3:])
    if len(fy) >= 4 and (fy[-4].get("sales") or 0) > 0 and (fy[-1].get("sales") or 0) > 0:
        out["sales_cagr_3y"] = round(((fy[-1]["sales"] / fy[-4]["sales"]) ** (1 / 3) - 1) * 100, 1)
    if len(h) >= 5:
        inst = lambda r: (r.get("fii") or 0) + (r.get("dii") or 0)  # noqa: E731
        out["inst_pct"] = round(inst(h[-1]), 2)
        out["inst_change_4q"] = round(inst(h[-1]) - inst(h[-5]), 2)
        if h[-1].get("promoters") is not None and h[-5].get("promoters") is not None:
            out["promoter_pct"] = h[-1]["promoters"]
            out["promoter_change_4q"] = round(h[-1]["promoters"] - h[-5]["promoters"], 2)
    b = c.get("balance") or []
    if b:
        eq = (b[-1].get("equity_capital") or 0) + (b[-1].get("reserves") or 0)
        if eq > 0 and b[-1].get("borrowings") is not None:
            out["debt_equity"] = round(b[-1]["borrowings"] / eq, 2)
    return out


INST_CUT = -3.0       # FIIs + DIIs cut 3+ points of the company in a year: funds are leaving
PROMOTER_CUT = -2.0   # promoters sold 2+ points in a year


def concerns(x: dict) -> list[str]:
    """Plain-word warnings from checks(); empty when nothing is wrong (or no data)."""
    out = []
    if not x:
        return out
    if (x.get("inst_change_4q") or 0) <= INST_CUT:
        out.append(f"funds (FII+DII) cut their stake {abs(x['inst_change_4q']):.1f} pts in a year")
    if (x.get("promoter_change_4q") or 0) <= PROMOTER_CUT:
        out.append(f"promoters sold {abs(x['promoter_change_4q']):.1f} pts in a year")
    yoy = x.get("q_profit_yoy")
    if yoy is not None and yoy < 0:
        out.append(f"latest quarter ({x.get('quarter')}) profit down {abs(yoy):.0f}% on a year ago")
    elif (x.get("q_profit_year_ago") or 0) > 0 and yoy is not None and yoy > 300:
        out.append(f"latest quarter profit up {yoy:.0f}% off a tiny base: a recovery, not growth yet")
    if x.get("ttm_profit") is not None and x.get("best_fy_profit") and x["ttm_profit"] < 0.85 * x["best_fy_profit"]:
        out.append("12-month profit still below its best recent year")
    return out
