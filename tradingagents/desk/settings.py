"""The desk's thresholds (ath-quant-desk settings.example.yaml defaults, NSE costs). docs/desk/README.md."""

from datetime import date

DATA_START = date(2016, 11, 3)
DEV_END = date(2024, 11, 1)          # last development session (80% of 2016-11-03 .. 2026-11-02)
HOLDOUT_START = date(2024, 11, 4)
HOLDOUT_END = date(2026, 11, 2)

COST_CHARGES = 0.0010                # per side
SLIPPAGE = 0.0005                    # per side
STRESSED_SLIPPAGE_FACTOR = 3

MIN_PROFIT_FACTOR = 1.15
MIN_TRADES_PER_8_YEARS = 100

MIN_IMPROVEMENT = 0.10               # V2 keep rule: recovery factor up this share...
MAX_PROFIT_GIVEBACK = 0.20           # ...and net profit down at most this share

MIN_PROFIT_FACTOR_STRESSED = 1.0
MC_RUNS = 1000
MC_BLOCK_DAYS = 5
MC_MAX_RUINED_SHARE = 0.0            # ruin = equity down 90%
MC_MAX_DD_P95 = 0.50
BLOCKS = 4
MIN_PROFITABLE_BLOCKS = 3

WF_IN_MONTHS = 36
WF_OUT_MONTHS = 12
WF_MIN_FOLDS = 3
WF_MIN_EFFICIENCY = 0.5
WF_MIN_PROFITABLE_FOLDS = 0.6

DSR_FAIL = 0.5
DSR_WARN = 0.95
LONG_BIASED_SHARE = 0.5

INCUBATION_MIN_TRADES = 20
INCUBATION_MIN_WEEKS = 4
SESSIONS_PER_YEAR = 248


def cost_side(stressed: bool = False) -> float:
    return COST_CHARGES + SLIPPAGE * (STRESSED_SLIPPAGE_FACTOR if stressed else 1)
