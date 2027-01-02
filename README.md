# Natgas and weather trading research

Research and backtests only. Nothing here can place an order.

## Results so far (sized for $10,000)

Settings were chosen on the early period, frozen, then scored once on held-back data (gas: 2025-2026, Kalshi highs: 2026).
To pass, a strategy needs a tuning t-statistic of 2, a luck probability of at most 10% divided by the number of ideas tried on that market, and a held-back profit with t of at least 1.

| Strategy | Tuning | Held back | Verdict |
|---|---|---|---|
| Regular: follow forecast changes when storage agrees | +$607, t 1.6, luck 24% | -$83 (32 trades) | drop |
| Regular, redesign: short UNG for its roll cost | +$247, t 0.4, luck 7% | -$127 (41 trades) | drop |
| High risk: UNG option spreads (modelled prices) | -$1,895, t -3.7 | -$513, stopped out (9 trades) | drop |
| Regular, idea 4: trade UNG from open to close on overnight forecast changes | -$147, t -0.5 | not scored | drop |
| Steady: Kalshi daily highs, forecast against price | +$1,208, t 1.7, luck 3% | -$520, stopped out (35 trades) | drop |
| Steady, idea 6: sell cheap "longshot" ranges | +$11, t 0.0 | not scored | drop |
| Steady, idea 7: the first idea on daily lows, a newer market | +$255, t 0.5, luck 34% | not scored | drop |
| Steady, idea 8: earn the gap on daily lows with resting orders | +$34, t 0.6, luck 79% | not scored | drop |
| Steady, idea 9: daily lows during the day, from airport readings | +$749, t 1.2, luck 26% | not scored | drop |

### 15-minute contracts (20 Kalshi markets, $100 bets, 26 November to 30 December 2026)
| Idea | Tuning | Held back | Verdict |
|---|---|---|---|
| Favourite: buy the side at 95c or more after 5 minutes, hold | +$1,221, t 3.0, luck 2.9% (limit 2.5%) | +$277, t 0.7 | drop; forward test running |
| Oil to crypto: follow oil's last move | +$13,924, t 1.4, luck 35% | -$884, t -0.2 | drop |
| Carry-over, leader, ties | t -0.1, 0.2, 0.1 | not scored | drop |

Profit targets with a 30% stop did worse than holding in 40 of 51 versions. Related markets move together in the same
15 minutes (WTI and Brent 0.95, BTC and ETH 0.87, gold and silver 0.85; natural gas with almost nothing), but one
market's move says almost nothing about another's next one. Links: `reports/links_same.csv`, `links_next.csv`.

    .venv/bin/python -m ngwx.quarter download 2026-11-26 2026-12-30
    .venv/bin/python -m ngwx.quarter_live run 0        # paper only, no way to place an order
    .venv/bin/python -m ngwx.quarter_live score

## What the data shows
- Gas prices react to forecast changes the same day (correlation 0.22) and almost not at all the next day (0.02).
  Overnight changes are already in the opening gap (0.23); nothing is left from open to close (-0.03).
- Degree days predict the weekly storage change within 20 Bcf on average, against 32 Bcf for the five-year average.
  Whether that beats analysts is untested: there is no free history of analyst estimates.
- UNG volatility runs near 66% a year in January and 38% in August.
- The calibrated forecast misses a city's next-day high by about 1.9F on average.

- Kalshi's daily-high market has matured: its median spread fell from 6c (2024) to 1c (2026), and its prices now beat
  the public forecast. The forecast itself is as accurate as before.
- Daily-low prices beat the forecast from the start of 2026. Resting orders there lost about 1c per contract on average.
- During the day itself, Kalshi's prices were also more accurate than a model built on live airport readings.

The search on past Kalshi prices has ended: nine ideas across gas and Kalshi, none passed.

![Kalshi](reports/kalshi_reliability.png)
![Forecast reaction](reports/forecast_reaction.png)
![Volatility](reports/volatility_by_month.png)
![Storage](reports/storage.png)

## Running it
```
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
.venv/bin/python -m ngwx.sources.kalshi 60 high   # resumable quote download: minutes, high or low
.venv/bin/python -m ngwx.evaluate tune steady
.venv/bin/python -m ngwx.evaluate holdout steady
.venv/bin/python -m ngwx.report
```
Tables are in `data/processed/`; raw downloads are cached in `data/raw/` and not committed.

## Forward test (31 December 2026 to 29 January 2027)
A scheduled task runs `python -m ngwx.quarter_forward collect` at about 17:37 UTC each day. It saves every finished day of
15-minute contracts to `data/forward/` and shows no results. `python -m ngwx.quarter_forward score` runs once, after all
30 days are saved. The pass rule is in the design document.

## Live paper trading (no real orders)
**[SCORE.md](SCORE.md) is the live page**: profit and loss by day, week and strategy, trend charts, and the latest bets. It redraws every
15 minutes while the paper trader runs. Fifteen strategies run at once, each with its own $10,000 on paper: the five frozen
15-minute rules (`reports/frozen_quarter.json`) and ten added on 31 December 2026 (`reports/live_strategies.json`), three of
them on hourly contracts for crypto, stock indexes, and oil, gold and temperature. 

**Retired on 1 January 2027** (`reports/retired.json`): nine of the fifteen no longer bet, because the past data says they lose or would
need more than six months to prove. Favourites, favourites from 90c, favourites with exits and the three hourly groups carry on.

**The opposite of the losing strategies** (`python -m ngwx.quarter_opposite`, `reports/results_opposite.json`), 26 November to
30 December, $100 bets. All four fail: a bet pays the price gap and a fee on either side, so losing slowly does not make the other side win.

| Strategy | Original | Opposite | Score of the opposite |
|---|---|---|---|
| Oil to crypto | +$14,775 | -$38,623 | -3.1 |
| Ties | -$2,000 | -$18,298 | -3.7 |
| Carry-over | +$7,555 | -$80,198 | -5.5 |
| Favourites from 90c | +$3,456 | -$103,881 | -4.9 |

To run it on a Mac or Linux computer that stays on (no Kalshi login needed; pushing the page needs a GitHub login):

    git clone https://github.com/HoldenCole/NatGas-WeatherTrading.git
    cd NatGas-WeatherTrading && ./run-paper.sh

The script installs what it needs, takes over from the cloud copy (`data/paper/host.txt` says which machine is running it),
keeps the computer from going to sleep on its own, and restarts the paper trader if it stops. Ctrl+C stops it. Closing a
laptop's lid still pauses it.

The daily weather recording (`python -m ngwx.record`, `data/recorded/`) ran once, on 30 December 2026, and was replaced.

## Real-money trial (off by default)
`src/ngwx/real.py` can place small real orders for Favourites on a server you control, to check that real orders fill like the paper
ones. It needs a Kalshi key that is never stored here, and it bets only after you type START. Steps: [docs/real-money-trial.md](docs/real-money-trial.md).

## Known limits
- Option premiums are Black-Scholes values, not quotes. Costs are assumptions: 8% of value each way plus commission.
- Storage history includes later revisions by EIA.
- Kalshi fills assume the last quoted price in the hour before 22:00 UTC the day before, up to 200 contracts. Depth is unknown.
- UNG borrow cost is assumed at 4% a year.
- Demand weights for the 12 forecast cities are estimates.
- IBKR futures and options permissions and margins have not been checked.
