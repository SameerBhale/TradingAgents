# D-001 Turn of the month, Nifty

Status: RETIRED at V1 (2026-12-16): 95 trades < 100; PF 1.29, 2.2%/yr vs Nifty 14.1%/yr  
Card written before any run: R passed
Instrument: NIFTY 50 (traded as NIFTYBEES ETF). Daily closes.

## Hypothesis and evidence

Index returns cluster in the last trading day of a month and the first few of the next.
Mechanism: salary and pension flows and fund window dressing put cash into the market at
month end (Ogden 1990). Evidence: Lakonishok & Smidt (1988, 90 years of the Dow);
McConnell & Xu (2008, 35 countries, holds after publication); Indian studies report it on
Nifty/Sensex too. Evidence tier A (replicated, holds after publication).

## Rules

- Buy NIFTYBEES at the close of the trading day `enter_days` + 1 before the month's last
  trading day is over, i.e. hold the last `enter_days` trading days of the month.
- Sell at the close of the `exit_days`-th trading day of the new month.
- Flat otherwise. One trade a month. Fills at the close.

Defaults: enter_days = 1, exit_days = 3 (the Lakonishok-Smidt window: last day + first three).

## Optimization plan (V2, once, in this order)

1. Block 1 (the setup): enter_days 1..4 step 1, exit_days 1..5 step 1.

## Criteria (written before results)

Desk bars as in docs/desk/README.md. Card criterion: none beyond the desk bars.
Note before running: ~12 trades a year gives ~96 in the 8-year development window, under the
100 bar. If V1 fails on trade count, the card is retired as written; the bar is not lowered.

## Warnings

- Long only, in the market ~20% of days; the long-bias check (V5) applies.
