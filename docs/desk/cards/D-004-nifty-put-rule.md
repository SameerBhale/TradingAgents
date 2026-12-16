# D-004 The Nifty/Sensex intraday put rule (options)

Status: PAPER INCUBATION from 2026-12-17 (V1, V3, V5 passed 2026-12-16; no hold-out possible)  
Card written before any run: R passed with a warning
Instruments: NIFTY and SENSEX weekly index options, bought only. 1-minute index bars from 2022,
premiums modelled from India VIX (tradingagents/options/backtest.py).

## What it is

The bot's existing live put rule (docs/OPTIONS.md), dormant since the user stopped options on
2026-12-04: bearish 9/21 EMA with price under the session average, confirmation candle,
1 strike OTM put, premium stop 20 pts Nifty / 60 Sensex, half at 2x the stop, rest trailed on
the 21 EMA, entries 10:00-13:00, India VIX up on the day, one trade at a time, max 3 a day,
no expiring contract after 12:00 on expiry day.

## Why it cannot get a clean hold-out

The rule was picked after seeing every year 2022-2026 (2025-26 was called "unseen" but was
looked at while choosing among many variants: docs/OPTIONS.md lists hundreds of option tries).
So V6 is not available. The desk runs V1, V3 and V5 on the whole history, with the try count
set from the research record (300 tries, a conservative round figure), and the only real test
left is P: live paper calls from 2026-12-16, matched against the backtest.

## Criteria (written before results)

- V1: PF >= 1.15, trades >= 100 per 8 years (scaled to the 4.9 years of data).
- V3: premium slippage x3 (0.75% -> 2.25% a side) keeps PF >= 1.0; Monte Carlo of the trade
  order: p95 drawdown <= 50% of the risked capital at 1R = 2% of it; 3 of 4 time blocks PF > 1.
- V5: deflated Sharpe probability with N = 300 tries: < 0.5 fails, < 0.95 warns.
- P: 20 closed paper trades and 4 weeks before any live verdict.

No V2 (no tuning here) and no V4.

## Warnings

- No clean hold-out (above).
- Model premiums, not real fills.
- Intraday options were stopped on 2026-12-04 for the user's health. This card gives
  end-of-day paper results only; it does not restart live alerts.
