"""Screener.in parsing and cross-checks (offline: a small fixture page)."""

from tradingagents.dataflows.vendors import screener as S


def _table(section: str, periods: list[str], rows: dict[str, list[str]]) -> str:
    head = "<tr><th></th>" + "".join(f"<th>{p}</th>" for p in periods) + "</tr>"
    body = "".join(f"<tr><td class='text'>{k}&nbsp;<span>+</span></td>" + "".join(f"<td>{v}</td>" for v in vals) + "</tr>"
                   for k, vals in rows.items())
    return f'<section id="{section}"><table>{head}{body}</table></section>'


Q = ["Sep 2025", "Dec 2025", "Mar 2026", "Jun 2026", "Sep 2026"]
HTML = (
    '<ul id="top-ratios">'
    '<li><span class="name">Stock P/E</span><span class="number">36.7</span></li>'
    '<li><span class="name">ROE</span> <span class="number">19.2</span> %</li>'
    '<li><span class="name">Market Cap</span>₹ <span class="number">9,789</span> Cr.</li></ul>'
    + _table("quarters", Q, {"Sales": ["306", "406", "416", "345", "361"],
                             "OPM %": ["43%", "50%", "52%", "43%", "44%"],
                             "Net Profit": ["42", "82", "116", "57", "80"]})
    + _table("profit-loss", ["Mar 2024", "Mar 2025", "Mar 2026", "TTM"],
             {"Sales": ["1,071", "1,286", "1,444", "1,528"], "Net Profit": ["182", "243", "288", "335"]})
    + _table("balance-sheet", ["Mar 2026", "Sep 2026"],
             {"Equity Capital": ["792", "792"], "Reserves": ["600", "708"], "Borrowings": ["2,004", "1,838"]})
    + _table("shareholding", Q, {"Promoters": ["22.28%", "22.28%", "22.32%", "22.32%", "22.32%"],
                                 "FIIs": ["21.45%", "21.50%", "21.59%", "19.44%", "18.27%"],
                                 "DIIs": ["19.71%", "19.45%", "15.67%", "14.35%", "14.80%"]})
)


def test_parse_and_checks():
    c = S.parse(HTML)
    assert c["ratios"] == {"pe": 36.7, "roe": 19.2, "market_cap_cr": 9789.0}
    assert c["quarters"][-1] == {"period": "Sep 2026", "sales": 361.0, "opm": 44.0, "profit": 80.0}
    x = S.checks(c)
    assert x["q_sales_yoy"] == 18.0 and x["q_profit_yoy"] == 90.5
    assert x["inst_change_4q"] == -8.09
    assert x["debt_equity"] == 1.23
    assert x["ttm_profit"] == 335.0
    assert any("cut their stake 8.1" in w for w in S.concerns(x))


def test_concerns_tiny_base_and_falling_profit():
    assert any("tiny base" in w for w in S.concerns({"q_profit_yoy": 1033.0, "q_profit_year_ago": 15.0}))
    assert any("profit down 8%" in w for w in S.concerns({"q_profit_yoy": -7.7, "quarter": "Sep 2026"}))
    assert S.concerns({}) == []
