# Natgas and weather trading: design

Status: approved 2026-12-30, sized for $10,000.

## Intent
One research base for natural gas and weather, with three strategies on top: steady, regular, high risk. Venues: Kalshi and IBKR.

## Goals
- Point-in-time dataset: nothing in a backtest may use information published after the decision time.
- A trends report, then backtests with fees and spread, judged on periods held back from tuning.
- A plain verdict per strategy: paper trade it, or drop it.

## Non-goals
- No live orders. Nothing in this repo sends an order.
- No intraday or high-frequency trading.

## Anti-goals
- A backtest that looks good because of roll jumps, look-ahead, mid-price fills or repeated tuning.

## Strategies

| | Trade | Capital | Risk per trade (of total) | Stop trading at (sleeve loss) |
|---|---|---|---|---|
| Steady | Kalshi daily city temperature markets, when model probability beats price after fee and spread | $5,000 | 0.5% ($50) | 10% ($500) |
| Regular | Natgas, 2-10 day holds, forecast degree-day changes versus storage | $3,500 | 1% ($100) | 15% ($525) |
| High risk | Defined-risk natgas option spreads around cold snaps and storage reports | $1,500 | 2% ($200), all of which can be lost | 30% ($450) |

"Steady" means many small bets, not guaranteed profit.

## Approaches considered
1. **Weather on Kalshi, gas on IBKR (picked).** Each trade goes where its liquidity is.
2. Everything on Kalshi. Simple, but its daily natgas market traded about 1,200 contracts in 24 hours on 2026-12-30.
3. Everything on IBKR. Leaves out the weather markets, the only place a temperature forecast is traded directly.

## Constraints found in recon
- EIA's daily futures series stops 2024-04-05. Yahoo's NG=F is stitched, so roll days carry fake returns.
- No free historical natgas option prices: the high-risk backtest uses modelled premiums and is the least trustworthy.
- The IBKR connection was down on 2026-12-30: account, permissions and margin are unverified.
- Kalshi, IEM and Open-Meteo rate-limit: downloads must be paced and cached.

## Calls made by the builder (not explicitly chosen by the user)
- Python, with raw downloads cached locally and small processed tables committed.
- Risk percentages are of the total $10,000; stop levels are of each strategy's own capital.
- **Regular strategy uses UNG shares when one micro contract exceeds the $100 risk budget.** UNG carries roll cost and an expense ratio, both already in its price history.
- Fills are assumed at the ask/bid, never at the midpoint.
- The held-back period is fixed before any strategy result is viewed, and is scored once.
