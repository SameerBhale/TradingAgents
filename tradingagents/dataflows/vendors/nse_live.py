"""NSE's own live cash-market feed, read from its public MCP servers (no account or key).

NSE runs two MCP servers (https://www.nseindia.in/nse-mcp):

- ``cm-market``   https://mcp.nseindia.in/cmmkt/mcp         live quotes and indices, ~1 min behind
- ``nse-bhavcopy`` https://mcp.nseindia.in/bhavcopy/cm/mcp  5 years of end-of-day data, breadth, VIX

This module calls them over plain JSON-RPC so the CLI and alerts get NSE's own last traded
price instead of Yahoo's (which can lag several minutes or miss a symbol):

    q = quotes(["RELIANCE.NS", "^NSEI"])   # {"RELIANCE.NS": {"open", "price", "high", "low", "volume", ...}}
    mood = bhavcopy_tool("get_market_mood", {})

Quotes come back in the same shape as ``yahoo.bulk.intraday_quotes``; symbols NSE does not
return are simply missing, so callers can fill them from Yahoo. Outside 09:15-15:30 IST the
feed holds the last session's prices. Not investment advice.
"""

from __future__ import annotations

import concurrent.futures as cf
import json
import logging

import requests

logger = logging.getLogger(__name__)

CM_MARKET = "https://mcp.nseindia.in/cmmkt/mcp"
BHAVCOPY = "https://mcp.nseindia.in/bhavcopy/cm/mcp"
_HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
# Yahoo-style index tickers -> NSE index names.
INDEX_NAMES = {"^NSEI": "NIFTY 50", "^NSEBANK": "NIFTY BANK", "^INDIAVIX": "INDIA VIX",
               "^CNXSC": "NIFTY SMALLCAP 100", "^NSEMDCP50": "NIFTY MIDCAP 50"}


def _call(url: str, tool: str, args: dict, timeout: float = 20) -> dict | None:
    """Call one MCP tool; returns its JSON payload, or None on any failure."""
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": args}}
    try:
        r = requests.post(url, json=body, headers=_HEADERS, timeout=timeout)
        r.raise_for_status()
        text = r.text
        if text.startswith("event:") or text.startswith("data:"):  # SSE framing, if the server switches
            text = next(line[5:] for line in text.splitlines() if line.startswith("data:"))
        res = json.loads(text).get("result") or {}
        if res.get("isError"):
            return None
        return json.loads(res["content"][0]["text"])
    except Exception as exc:  # network, JSON, or a missing symbol: the caller falls back
        logger.debug("NSE MCP %s %s failed: %s", tool, args, exc)
        return None


def cm_tool(tool: str, args: dict | None = None) -> dict | None:
    return _call(CM_MARKET, tool, args or {})


def bhavcopy_tool(tool: str, args: dict | None = None) -> dict | None:
    return _call(BHAVCOPY, tool, args or {})


def _stock(sym: str) -> tuple[str, dict] | None:
    d = cm_tool("cm_get_stock_quote", {"symbol": sym.removesuffix(".NS")})
    s = (d or {}).get("stock") or {}
    ltp = s.get("lastTradedPrice")
    if not ltp:
        return None
    return sym, {"open": float(s.get("openPrice") or ltp), "price": float(ltp),
                 "high": float(s.get("highPrice") or ltp), "low": float(s.get("lowPrice") or ltp),
                 "volume": float(s.get("volume") or 0), "prev_close": float(s.get("preClosePrice") or 0),
                 "time": s.get("latestTimestamp"), "source": "nse"}


def _index(sym: str) -> tuple[str, dict] | None:
    d = cm_tool("cm_get_index_quote", {"indexName": INDEX_NAMES[sym]})
    i = (d or {}).get("index") or {}
    last = i.get("last")
    if not last:
        return None
    return sym, {"open": float(i.get("open") or last), "price": float(last), "high": float(i.get("high") or last),
                 "low": float(i.get("low") or last), "volume": 0.0, "prev_close": float(i.get("previousClose") or 0),
                 "time": i.get("timeVal"), "source": "nse"}


def quotes(symbols: list[str], workers: int = 8) -> dict[str, dict]:
    """Live quotes for NSE stocks (``XYZ.NS``) and the indices in INDEX_NAMES."""
    syms = sorted({s for s in symbols if s.endswith(".NS") or s in INDEX_NAMES})
    out: dict[str, dict] = {}
    with cf.ThreadPoolExecutor(max_workers=workers) as pool:
        for res in pool.map(lambda s: _index(s) if s in INDEX_NAMES else _stock(s), syms):
            if res:
                out[res[0]] = res[1]
    return out


def live_quotes(symbols: list[str], nse_max: int = 60) -> dict[str, dict]:
    """NSE first for a short watch list, Yahoo for the rest and anything NSE missed."""
    from tradingagents.dataflows.vendors.yahoo.bulk import intraday_quotes

    symbols = list(dict.fromkeys(symbols))
    out = quotes(symbols[:nse_max])
    rest = [s for s in symbols if s not in out]
    if rest:
        try:
            out.update(intraday_quotes(rest))
        except Exception as exc:
            logger.warning("Yahoo intraday quotes failed: %s", exc)
    return out
