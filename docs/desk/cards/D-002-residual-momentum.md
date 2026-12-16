# D-002 Residual momentum, liquid NSE stocks

Status: RETIRED at V6 (2026-12-16): hold-out PF 0.83, -5.8%/yr vs Nifty -1.5%/yr (development: PF 2.46, 30.4%/yr)  
Card written before any run: R passed
Instruments: the 200 most liquid NSE stocks at each rebalance (126-day median traded value,
price >= Rs 50, 500+ sessions of history). Daily closes.

## Hypothesis and evidence

Stocks with strong stock-specific (residual) returns over the past year keep outperforming for
a few months. Using the residual after removing the market's move avoids the crashes of plain
momentum when the market turns. Mechanism: slow diffusion of firm news (underreaction).
Evidence: Blitz, Huij & Martens (2011, US 1930-2009); Chaves (2016, 21 countries);
Blitz, Hanauer & Vidojevic (2020, international, after publication). Tier A.

## Rules

- At each month's last close: for each stock, regress its monthly returns over the past 24
  months on the Nifty's (CAPM). Score = sum of residuals over months t-`formation` .. t-2
  divided by their standard deviation (skips the latest month: short-term reversal).
- Drop a stock with a daily move over 45% in the formation window (likely a bad corporate
  action adjustment).
- Hold the top `hold` by score, equal weight, bought at the first close of the new month,
  kept untouched for the month. Stocks still in the top list are not traded.
- A trade = one stock's spell in the portfolio, from entry to exit, with costs both sides.

Defaults: formation = 12, hold = 20.

## Optimization plan (V2, once, in this order)

1. Block 1 (the setup): formation 6, 9, 12.
2. Block 2 (breadth): hold 10, 15, 20, 30.

## Criteria (written before results)

Desk bars, plus a card criterion at V1, V2's final run and V6: the portfolio's annual return
beats Nifty's over the same window by at least 2 percentage points.

## Warnings (known before running)

- Survivorship: the universe is today's listed stocks; delisted losers are missing.
- Family contamination: the bot's momentum core (raw 12-month momentum) was studied over all
  10 years, hold-out years included. Residual momentum is a different signal but the same
  family; a V6 pass is weaker evidence than for an unrelated idea.
- Development starts 2018-11 (24 months of regression + formation needs history).
