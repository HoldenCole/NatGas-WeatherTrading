# Natgas and Weather Strategies Implementation Plan

> **For agentic workers:** executed natively in-session (superpowers:executing-plans). Steps use checkbox syntax.

**Goal:** A point-in-time natgas/weather dataset, a trends report, and three backtested strategies sized for $10,000.

**Architecture:** Each source has a paced, cached downloader writing one tidy table to `data/processed/`. Pure functions turn tables into features, signals and trades. One report command renders the results. No order code.

**Tech Stack:** Python 3.11+, pandas, numpy, scipy, matplotlib, python-calamine, pytest.

**Spec:** docs/superpowers/specs/2026-12-30-natgas-weather-strategies-design.md

## Global Constraints
- Capital $10,000: steady $5,000, regular $3,500, high risk $1,500.
- Risk per trade: $50 / $100 / $200. Stop levels: $500 / $525 / $450.
- Kalshi taker fee: ceil to the cent of 0.07 x contracts x P x (1-P). Fill at the ask, never the mid.
- Held-back periods, fixed now and scored once: gas from 2025-01-01, Kalshi from 2026-01-01.
- No information after the decision time. No live orders.

## Review Focus
1. Futures roll day: no fake return may reach P&L (Task 1).
2. Missing or partial forecast run: skip that day, never forward-fill silently (Task 2).
3. Kalshi bucket edges: "B44.5" is 44-45 inclusive, tails are strict; probabilities sum to 1 (Task 3).
4. Empty or one-sided Kalshi book (ask 0 or 1): no trade (Task 3).
5. Stop level reached mid-backtest: no later trades (Task 4).

### Task 1: Gas prices, storage, degree days
**Files:** `src/ngwx/{config,http}.py`, `src/ngwx/sources/{prices,storage,degree_days}.py`, `tests/test_prices.py`, `tests/test_storage.py`
**Produces:** `roll_adjusted_returns(c1: Series, c2: Series) -> Series`; `ng_expiry(year, month) -> date`; tables `prices`, `storage`, `degree_days`.
- [ ] Tests: on a roll day the return is C1[t]/C2[t-1]-1; expiry is 3 business days before the 1st; storage is stamped with its release date, not its week-ending date.
- [ ] Implement, download, check ranges, commit.

### Task 2: Archived forecasts and observed highs
**Files:** `src/ngwx/sources/forecasts.py`, `tests/test_forecasts.py`
**Produces:** `forecasts_city` (station, runtime, date, high, sd), `forecasts_gas` (runtime, date, dd), `observed` (station, date, high, low).
- [ ] Tests: a 00Z max belongs to the previous local day; a run missing a station yields no national value.
- [ ] Implement, download, commit.

### Task 3: Kalshi history and steady strategy
**Files:** `src/ngwx/sources/kalshi.py`, `src/ngwx/steady.py`, `tests/test_steady.py`
**Produces:** `bucket_prob(lo, hi, mean, sd)`, `taker_fee(contracts, price)`, `steady_trades(...) -> DataFrame`.
- [ ] Tests: buckets sum to 1; fee(100, 0.50) = 1.75; no trade on a one-sided book; calibration uses only earlier days.
- [ ] Implement, download (paced, resumable), commit.

### Task 4: Regular and high-risk strategies
**Files:** `src/ngwx/{features,backtest,regular,highrisk}.py`, `tests/test_backtest.py`
**Produces:** `size_position(risk_usd, price, daily_vol, hold_days)`, `apply_stop(trades, limit)`, `spread_value(...)`, `regular_trades(...)`, `highrisk_trades(...)`.
- [ ] Tests: MNG used only when one contract fits the $100 budget, otherwise UNG; a spread never loses more than its premium; stop halts later trades; signals shift by one day.
- [ ] Implement, commit.

### Task 5: Trends report and verdicts
**Files:** `src/ngwx/report.py`, `reports/`, `README.md`
- [ ] Tune on the early period, freeze, score the held-back period once, write verdicts, commit, push.
