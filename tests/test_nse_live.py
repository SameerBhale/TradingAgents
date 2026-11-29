"""NSE live MCP client: parsing and fallback (no network)."""

import json
from unittest import mock

from tradingagents.dataflows.vendors import nse_live


def _resp(payload, is_error=False):
    r = mock.Mock()
    r.raise_for_status = lambda: None
    r.text = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {
        "content": [{"type": "text", "text": json.dumps(payload)}], "isError": is_error}})
    return r


def fake_post(url, json=None, **kw):
    name, args = json["params"]["name"], json["params"]["arguments"]
    if name == "cm_get_index_quote":
        return _resp({"index": {"last": 25607.2, "open": 25839.25, "high": 25909.15, "low": 25565.9,
                                "previousClose": 25884.5, "timeVal": "27-Nov-2026 15:40"}})
    if args["symbol"] == "RELIANCE":
        return _resp({"stock": {"lastTradedPrice": 1382.6, "openPrice": 1393.8, "highPrice": 1398.0,
                                "lowPrice": 1373.1, "volume": 12173225, "preClosePrice": 1396.2}})
    return _resp({"error": "not found"}, is_error=True)


def test_quotes_parse_stock_and_index_and_skip_missing():
    with mock.patch.object(nse_live.requests, "post", side_effect=fake_post):
        q = nse_live.quotes(["RELIANCE.NS", "^NSEI", "NOPE.NS"])
    assert q["RELIANCE.NS"]["price"] == 1382.6 and q["RELIANCE.NS"]["high"] == 1398.0
    assert q["^NSEI"]["price"] == 25607.2 and q["^NSEI"]["prev_close"] == 25884.5
    assert "NOPE.NS" not in q


def test_live_quotes_fills_missing_from_yahoo():
    yahoo = {"NOPE.NS": {"open": 1.0, "price": 2.0, "high": 2.0, "volume": 10.0}}
    with mock.patch.object(nse_live.requests, "post", side_effect=fake_post), \
         mock.patch("tradingagents.dataflows.vendors.yahoo.bulk.intraday_quotes", return_value=yahoo) as yq:
        q = nse_live.live_quotes(["RELIANCE.NS", "NOPE.NS"])
    yq.assert_called_once_with(["NOPE.NS"])
    assert q["RELIANCE.NS"]["source"] == "nse" and q["NOPE.NS"]["price"] == 2.0


def test_network_failure_returns_none():
    with mock.patch.object(nse_live.requests, "post", side_effect=OSError("down")):
        assert nse_live.cm_tool("cm_get_stock_quote", {"symbol": "X"}) is None
