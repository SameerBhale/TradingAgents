# Desk results

First run: 2026-12-16. Cards and engine were committed before any run (34182cf, 59173f1).

| Card | Development (2016/18 - 2024-11) | Hold-out (2024-12 - 2026-11) | Status |
|---|---|---|---|
| D-001 Turn of the month | 95 trades, PF 1.29, 2.2%/yr (Nifty 14.1%) | not run | retired at V1 (trades < 100) |
| D-002 Residual momentum | 698 trades, PF 2.46, 30.4%/yr (Nifty 14.6%), max DD 41% | 230 trades, PF 0.83, -5.8%/yr (Nifty -1.5%) | retired at V6 |
| D-003 Low volatility | 198 trades, PF 5.31, 17.6%/yr (Nifty 14.6%), max DD 25% | 71 trades, PF 0.86, -1.5%/yr (Nifty -1.5%) | retired at V6 |
| D-004 Put rule (options) | 142 trades 2022-01 - 2026-12, PF 3.33, 45% win, +0.64R a trade, max DD -7.8R; slippage x3 PF 3.01; 4 blocks PF 1.9-4.4; deflated Sharpe 0.90 with 300 tries | none possible (rule chosen with all years seen) | paper incubation from 2026-12-17 |
| D-005 Momentum + 52-week high | 10.8-17.2%/yr over four review days (live score 10.2-13.8%) | none possible (all years seen) | paper from the 2026-12-31 review |

What it says:

- Both stock portfolios looked excellent on 2018-2024 and lost money on the two sealed years.
  Without the hold-out, D-002 would have been sold as "30% a year". This is the desk's purpose.
- V2 changed no default on any card: the published parameters were already the most stable.
- D-004 passes every check it can take, but all of them on data that was seen while choosing it.
  Only the forward paper record (20 trades and 4 weeks at least) can say whether it holds.

Process notes (kept so the record is complete):

- D-002's first V5 failed (probability 0.28) because the validator counted V3's time-block runs as
  tries. Fixed in d692a0a before its hold-out was read; V5 re-run: 0.9988 over 11 runs.
- The stock cache held one ETF (LIQUIDBEES); D-002 and D-003 each held it for one spell. Excluded
  from now on; too small to change either V6 verdict.
- The hold-out years have now been seen through D-002 and D-003 (momentum and low volatility
  both failed 2025-26). A new stock card designed after this knows that; its V6 is weaker
  evidence, and a forward paper record should be required before real money.
