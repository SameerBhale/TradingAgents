# D-005 Momentum score + nearness to the 52-week high

Status: PAPER from the 2026-12-31 review (silent; `tradingagents desk paper`)
Instruments: the momentum core's universe (100 most traded NSE stocks, above their 200-DMA).

## Hypothesis and evidence

Stocks near their 52-week high keep rising because buyers anchor on the old high and react
slowly to good news (George & Hwang 2004). Some replications disagree.

## Rules

The live momentum core unchanged (top 20, keep within rank 40, -15% closing stop, balanced
market switch, monthly), except the score: z(12-1 month return / volatility) +
1.0 x z(close / highest close of 252 sessions).

## What the 10-year data said (2026-12-23, Dec 2017 - Nov 2026, after costs)

| Review day | Live score, a year | With the high, a year | Live worst drop | With the high |
|---|---|---|---|---|
| month end | 13.8% | 17.2% | 25.0% | 21.6% |
| +5 sessions | 13.0% | 15.6% | 28.6% | 26.4% |
| +10 | 11.0% | 11.3% | 32.7% | 28.4% |
| +15 | 10.2% | 10.8% | 33.9% | 37.5% |

Weights 0.5 to 2 gave 16.4-18.2% at month end.

## Warnings

- 16 variants were compared, all on years already seen, so part of the gain is luck.
- In 2025-26 it did worse than the live score on three of the four review days.
- Delisted stocks are missing from the data, which flatters both.

## Decision rule (written before the paper test)

No look before 6 monthly reviews; decide at 12. Adopt only if it is ahead of the live score
after costs and its worst drop is no more than 3 points deeper. Otherwise retire it.
