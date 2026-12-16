# The algo desk

A strict research pipeline for new NSE algos, adapted from
[ath-quant-desk](https://github.com/GiacomoGhi/ath-quant-desk) (MIT). That repo is a set of
role playbooks for the AlgoTradingHub platform (forex, CFDs, crypto) and holds no strategies or
results. What we took is its validation pipeline, run here in Python on our own NSE data
(`tradingagents/desk/`). Command: `tradingagents desk ...`. Skill: `/algo-desk`.

## Rules (from the desk's charter)

1. **Criteria before results.** Every idea is a card in `cards/` with its rules, defaults,
   optimization plan and pass bars, committed to git before its first run.
2. **Research, not mining.** Each card comes from published research with an economic reason.
3. **The hold-out is sealed.** The 10-year history (2016-11-03 to 2026-11-02) is split 80/20.
   Development: up to 2024-11-01. Hold-out: 2024-11-04 to 2026-11-02, read by one run per card
   (V6). The code refuses any development run that reaches the hold-out and a second V6 run.
   A card that fails V6 is retired, never retuned.
4. **Every run is a try.** All runs of a card go into its ledger (`~/.tradingagents/desk/`) and
   V5 judges the final result against all of them (deflated Sharpe).
5. **Report numbers precisely**, failures included. A card that fails gives no trades.

## Stages and bars (`tradingagents/desk/settings.py`)

| Stage | What | Pass |
|---|---|---|
| V1 Baseline | default parameters, development window, base costs | profit factor >= 1.15; trades >= 100 per 8 years (scaled) |
| V2 Optimization | the card's blocks of 1-2 parameters, once, in order; pick by neighbourhood floor of recovery factor; keep only if RF +10% and profit -20% at most; then a cliff check (one step each side must keep PF > 1) | cliff check |
| V3 Robustness | slippage x3; Monte Carlo of trade order (1,000); development window in 4 blocks | stressed PF >= 1.0; no ruin; p95 drawdown <= 50%; 3 of 4 blocks PF > 1 |
| V4 Walk-forward | first block re-picked on 36 months, traded on the next 12 | warning only |
| V5 Selection bias | deflated Sharpe probability over every try in the ledger | < 0.5 fails, < 0.95 warns; long-biased and not beating Nifty warns |
| V6 Hold-out | one run on the sealed 2 years | the V1 bar, trades scaled to 2 years, plus any card criterion |
| P Incubation | paper/live calls logged and matched against the backtest | 20 trades and 4 weeks before any verdict |

Base costs: 0.10% charges + 0.05% slippage per side (0.30% round trip, the bot's standard).
Stressed: slippage x3 = 0.25% per side.

## Known limits

- **Survivorship.** The 10-year cache holds stocks listed today; delisted losers are missing.
  This flatters long-only stock portfolios. Every stock card carries the warning.
- **Daily bars only** for stock cards; fills at the close or the next open as each card says.
- Options use the bot's 1-minute index data (2022 onward) and model premiums (VIX-based
  Black-Scholes), not real option prices.
