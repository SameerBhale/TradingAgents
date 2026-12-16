# D-003 Low volatility, liquid NSE stocks

Status: RETIRED at V6 (2026-12-16): hold-out PF 0.86, -1.5%/yr vs Nifty -1.5%/yr (development: PF 5.31, 17.6%/yr)  
Card written before any run: R passed
Instruments: the 200 most liquid NSE stocks at each rebalance (as D-002). Daily closes.

## Hypothesis and evidence

The least volatile stocks earn about the market's return with much less risk, so better
risk-adjusted returns. Mechanism: leverage-constrained and benchmarked investors overpay for
volatile stocks (Frazzini & Pedersen 2014; Baker, Bradley & Wurgler 2011). Evidence: Blitz &
van Vliet (2007); Frazzini & Pedersen (2014, 20 countries); Joshipura & Joshipura (2016, India).
Tier A.

## Rules

- At each month's last close: volatility = standard deviation of daily returns over the
  past `lookback` sessions. Drop a stock with a daily move over 45% in that window.
- Hold the `hold` lowest-volatility stocks, equal weight, bought at the first close of the new
  month, kept untouched for the month.
- A trade = one stock's spell in the portfolio, costs both sides.

Defaults: lookback = 250, hold = 20.

## Optimization plan (V2, once, in this order)

1. Block 1 (the setup): lookback 60, 125, 250.
2. Block 2 (breadth): hold 10, 20, 30.

## Criteria (written before results)

Desk bars, plus a card criterion at V1, V2's final run and V6: annual return beats Nifty's over
the same window by at least 2 percentage points. (Low volatility with a market-like return is
a risk choice, not an edge worth a separate algo.)

## Warnings (known before running)

- Survivorship, as D-002.
- Long only; the long-bias check (V5) applies.
