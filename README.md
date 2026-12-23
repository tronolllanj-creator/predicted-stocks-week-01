# predicted-stocks-week-01

[![make.fun · predicted-stocks-week-01](https://make.fun/badge/predicted-stocks-week-01.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![rank](https://make.fun/badge/predicted-stocks-week-01/tronolllanj-creator/predicted-stocks-week-01/rank.svg)](https://make.fun/bounty/predicted-stocks-week-01/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)
[![reward](https://make.fun/badge/predicted-stocks-week-01/tronolllanj-creator/predicted-stocks-week-01/reward.svg)](https://make.fun/bounty/predicted-stocks-week-01?utm_source=github&utm_medium=readme&utm_campaign=predicted-stocks-week-01)

## Quiet Meridian Week

This repository implements a cautious live paper-trading bot for the predicted.gg "Quiet Meridian Week" race running across five NYSE sessions: December 23, 24 (early close 13:00 ET), 28, 29, and 30, 2026.

### Objective

The scoring metric is annualized MPPM (Mean Periodic Portfolio Metric) with gamma=10 over five trading-day splits. Variance is punished steeply; liquidation scores -100; beating cash par (MPPM > 0) qualifies for paid places.

### Strategy Summary

- **Small diversified long exposure**: Targets approximately 12% of the $100,000 paper equity
- **Universe**: SPY, QQQ, AAPL, MSFT, NVDA, AMZN (stock only)
- **Trend filter**: Only names with a positive causal trend — fast EMA (5-day) above slow EMA (13-day) confirmed by positive 5-day momentum
- **Position sizing**: Weights scaled by trend strength and inverse volatility, clamped to per-symbol cap of 3.5% and portfolio cap of 12%
- **Risk controls**: Adverse stop at -2.5% vs average entry, take-profit at +4%, hard gross exposure cap at 15% equity
- **Execution**: Sliced market orders targeting at least 10 fills per position change, maximum 6 orders per cycle
- **Order tagging**: Each order carries `client_order_id` format `mf1.<commit8>.<n>` where `commit8` comes from `RACE_COMMIT8` env var and `n` is a monotonic counter persisted in `bot_state.json`
- **Final flatten**: Full liquidation on December 30, 2026 at or after 15:30 ET, or within 30 minutes before `DEADLINE_UTC` while in session
- **Data sources**: Yahoo Finance chart API (primary) with Stooq CSV fallback; browser User-Agent header required

### Files

- `strategy.py` — Pure logic: EMA, momentum, realized volatility, trend signals, target weights, slice planning, risk checks
- `bot.py` — Live runner: session-aware loop, Yahoo/Stooq fetching, predicted.gg API integration, state persistence, dry-run and single-cycle modes
- `main.py` — Sandbox entrypoint: copies `PREDICTED.json` to output directory, no network, no secrets
- `backtest.py` — Offline validation: 3-month Yahoo daily data walk-forward with next-day returns, 0.02% fee per rebalance, prints JSON with total return, max drawdown, trades, and MPPM gamma=10 estimate

### Running the Bot

Set required environment variables:

```bash
# Required
CT_API_KEY=your_predicted_gg_bearer_token
RACE_COMMIT8=abcdef12

# Optional
PREDICTED_API_URL=https://api.predicted.gg
STATE_FILE=bot_state.json
DEADLINE_UTC=2026-12-30T22:13:00Z
```

Run modes:

```bash
# Live loop (900-second cycles)
python bot.py

# Single cycle and exit
python bot.py --once

# Dry-run: print order plan as JSON without placing orders
python bot.py --dry-run
python bot.py --once --dry-run
```

The bot logs each cycle, handles errors gracefully (never crashes on a failed cycle), and persists counter, peak equity, fills estimate, and last cycle timestamp in the state file.

### Backtesting

```bash
python backtest.py
```

Fetches 3 months of daily closes for the universe, walks day-by-day applying `target_weights` with next-day returns, applies 0.02% fee per rebalance, and outputs JSON with:
- `total_return_pct`
- `max_drawdown_pct`
- `trades`
- `mpmm_gamma10` estimate from daily returns

### Sandbox Entrypoint

```bash
MAKEFUN_OUTPUT_DIR=/output python main.py
```

Copies `PREDICTED.json` (resolved from beside `main.py` or `/bot/PREDICTED.json`) to the output directory byte-identically, creates the directory if needed, prints one summary line. No network calls, no secrets accessed.

### License

MIT License.

<sub>Hosted on [make.fun](https://make.fun) · predicted-stocks-week-01</sub>
