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

## Revision 1 (2026-12-30, written before its results and before any held-back scoring)
Tuning-period results only: following or fading forecast revisions did not reach t = 2 in any of 36 versions, and
all 16 option-spread versions lost money. Forecast changes are priced the same day.

One replacement for the regular strategy, "decay": short UNG to collect its futures-roll cost, with storage and
winter as filters. Same capital, risk per trade, stop, cost and verdict rules.
- Grid (8 versions): hold 5 or 10 trading days; only when storage is above its five-year average, or always;
  skip November-February entries, or not.
- Tuning years 2015-2024 (storage averages start in 2015). Held-back period unchanged: from 2025-01-01.
- Luck test: the same grid on UNG returns whose sign is flipped at random in 20-day blocks.
- Short UNG can lose more than planned in a price spike; the stop limits further trades, not the size of a gap.

No second redesign of any gas strategy will be made on this data.

## Steady sample size (fixed 2026-12-30, before tuning)
Quotes come from a fixed random order of city-days (seed 7). Tuning and held-back scoring use the first 500 complete
city-days, about two thirds of them before 2026. The sample is not extended in response to results.

## Revision 2: continued search (2026-12-30, at the user's request; written before results)
This replaces the "no second redesign" rule. Searching until something passes finds luck, so:
- Every idea gets a stated reason and a small fixed grid here before it is run, and stays listed after it fails.
- The luck limit is 10% divided by the number of ideas tried so far on that market (gas: 3 already tried).
- 2025-2026 gas data has now been scored for three ideas, and monthly UNG averages were viewed over all years, so it
  is weaker evidence than before. Passing earns paper trading only; real money needs new, future data.

| # | Market | Idea | Reason it could work | Grid |
|---|---|---|---|---|
| 1-3 | Gas | follow/fade revisions; UNG decay; option spreads | see above | all dropped |
| 4 | Gas | "Open": trade UNG open to close on the change between yesterday's 13Z and today's 07Z forecast | prices move with forecasts the same day; some of it may come after the open | threshold 0.5/1.0/1.5, follow or fade |
| 5 | Kalshi | Steady: forecast model against price | model may be better calibrated than the crowd | edge x model weight, 12 versions |
| 6 | Kalshi | "Longshot": sell buckets priced cheaply | bettors tend to overpay for unlikely outcomes | highest price sold 0.10/0.20/0.30 |

Idea 4: 2-sigma one-day sizing on the $100 budget, same UNG costs as before. Tuning before 2025, minimum 30 trades.

Idea 4 result: dropped on the tuning years (best version -$147, t -0.5). The overnight forecast change correlates 0.23
with UNG's opening gap and -0.03 with the move from open to close: it is priced before the open. Held-back years were
not scored.

Kalshi luck test (written before results): redraw every city-day's outcome as if the quoted prices were exactly right,
1,000 times, and count how often the best of the grid does as well as the real one. Limit 5% (two ideas).

Idea 5 result: dropped. Tuning +$1,208, t 1.73 (needed 2), luck 3%. Held back (2026): -$520, stopped out.
Cause: the forecast's accuracy did not change, the market's did. Median spread fell from 6c (2024) to 4c (2025) to 1c
(2026), and in 2026 Kalshi's prices beat the forecast model with t = 5.4.
Idea 6 result: dropped. Best version +$11 in 314 trades, t 0.03. Held back not scored.

| # | Market | Idea | Reason it could work | Grid |
|---|---|---|---|---|
| 7 | Kalshi | "Lows": idea 5 on daily-low markets, listed since December 2025 | the same edge existed in daily highs while that market was young | same 12 versions as idea 5 |

Idea 7 rules, written before its data was downloaded: 500 city-days in a fixed random order (seed 7) from the first
listing to 23 November 2026; tuning before 1 July 2026, held back from then; best version by t, at least 30 trades;
tuning t of 2, luck at most 3.3% (three Kalshi ideas), held-back profit with t of at least 1.

Idea 7 result: dropped on the tuning months. Best version +$255 in 47 trades, t 0.54 (needed 2), luck 34%; 7 of 12
versions made money. Before July 2026 the market's prices were already more accurate than the forecast (mean squared
error 0.124 against 0.133), and the median spread at decision time was 1-3c, not the 8c seen in the trial snapshot on
30 December. Months from July 2026 were not scored.

| # | Market | Idea | Reason it could work | Grid |
|---|---|---|---|---|
| 8 | Kalshi | "Maker": earn the bid-ask gap on daily lows with resting orders | price takers pay the gap and a fee, resting orders pay neither (the series fee type is plain "quadratic"); the risk is being filled mostly when wrong | gap of at least 3/5/8c; join the best price or improve it by 1c; cancel after 2 or 8 hours: 12 versions |

Idea 8 rules, written before any past trades were downloaded in bulk: the same 500 city-days as idea 7, tuning before
1 July 2026, held back from then (never scored by any idea). At 22:00 UTC the day before, rest one order to buy Yes and
one to buy No in every bucket with quotes on both sides and a wide enough gap, up to 50 contracts each, held to
settlement. Our place in the queue is unknown, so an order fills only from real trades at a strictly worse price than
ours, and never for more than those trades' size. No reaction by other traders to our orders is modelled.
Best version by t with at least 30 fills; tuning t of 2; luck at most 2.5% (four Kalshi ideas); held-back profit with t
of at least 1. Luck test: flip the sign of each date's result at random, the same way for all versions, 1,000 times, and
count how often the best version does as well.

Idea 8 result: dropped on the tuning months. Best version with 30 fills: +$34 in 51 fills, t 0.59 (needed 2), luck 79%;
3 of 12 versions made money, and orders left in for 8 hours lost up to $769 (t -2.6). The fill rule is strict, so it leans
against the idea; as a cross-check, all resting orders behind the 235,511 contracts traded in the same markets and
hours lost 1.0c per contract before July (t -0.6), so a kinder rule would not rescue it. Not scored from July 2026.
Correction: the first run used the daily-highs cutoff (1 January) by mistake and saw only December 2025. The cutoff
was corrected to the registered 1 July and the run repeated; the rules and versions did not change.

| # | Market | Idea | Reason it could work | Grid |
|---|---|---|---|---|
| 9 | Kalshi | "Same day": trade daily lows during the day itself, from airport readings | by late morning the low has usually happened and is public; prices may be slow to reflect it, or misjudge the evening | decide at 10:00/14:00/18:00 local standard time; edge 3/6/10c; model weight 0.5/1: 18 versions |

Idea 9 rules, written before its prices were downloaded: the same 500 city-days as idea 7, tuning before 1 July 2026,
held back from then (still never scored). Model: lowest airport reading so far today (hourly reports plus their 6-hour
minimums), the 13Z forecast for the rest of the local-standard day, and that station's own past differences between
airport readings and the official low, using results up to two days earlier. Buy the best side at the hourly closing ask
at decision time, pay the taker fee, at most one trade per city-day, $50 risk, 200 contracts, held to settlement.
Best version by t with at least 30 trades; tuning t of 2; luck at most 2% (five Kalshi ideas); held-back profit with t of
at least 1. Luck test: outcomes redrawn from the quoted prices, separately at each decision time.
If this fails the search on past Kalshi prices ends.

Idea 9 result: dropped on the tuning months. Best version (18:00, 3c edge, full model weight) +$749 in 109 trades,
t 1.23 (needed 2), luck 26% (limit 2%); 13 of 18 versions made money. The model matched official lows well, but Kalshi's
prices were more accurate at all three times (mean squared error 0.038/0.036/0.032 against 0.048/0.043/0.039).
Not scored from July 2026. Two input mistakes (forecast start, peak-wind notes) were fixed before any price was scored.

The search on past Kalshi prices ends here, as registered: nine ideas, none passed.

## Revision 3: 15-minute contracts (2026-12-31, at the user's request; written before any outcome was seen)
Kalshi lists "is the price at least where it was 15 minutes ago" contracts around the clock. This is a new market, so
its ideas are counted separately (10a-10d, four ideas). Twenty series with over $50M traded to date: BTC, ETH, XRP,
SOL, DOGE, HYPE, ZEC, BNB, NEAR; gold, silver, copper, platinum, palladium; WTI, Brent, natural gas; EURUSD, USDJPY,
GBPUSD. Minute quotes from 26 November 2026. **Tuning: to 17 December. Held back: 18 to 30 December. After that, live
paper trading on contracts that did not exist when the rules were written.**

| # | Idea | Reason it could work | Grid |
|---|---|---|---|
| 10a | "Favourite": buy the favourite, or the longshot, at a set minute | small traders tend to overpay for longshots | minute 5/10/13; favourite at 80/90/95c or more; favourite or longshot: 18 versions |
| 10b | "Carry-over": trade the next contract in or against the direction of the last 15 minutes | moves may persist or bounce, and new contracts open near 50c | last move at least 0/1/2 usual moves; follow or fade: 6 versions |
| 10c | "Leader": when a leader's contract has moved further than a follower's, buy the follower that way | related markets may catch up late | minute 3/7/11; gap 10/20/30c; follow or fade: 18 versions |
| 10d | "Ties": buy Yes in markets rounded to a cent | an unchanged price pays Yes, and coarse rounding makes that common | WTI, Brent, silver; minute 1/5/13; price within 10c or 20c of 50c: 6 versions |

Leaders: BTC for other crypto; gold for other metals; WTI for Brent and natural gas; EURUSD for GBPUSD.
Trades: $50 each, at most 200 contracts, bought at the asking price at the close of the decision minute, taker fee paid,
held to settlement. 10b trades at the close of minute 1. A "usual move" is that series' average absolute move over the
previous 96 contracts. Best version by t with at least 200 trades; t counts all trades in the same 15 minutes as one
result. Pass: tuning t of 2, luck at most 2.5% (signs of each 15-minute slot flipped at random, 1,000 times, best of all
versions), held-back profit with t of at least 1. A pass earns live paper trading only.
Known limits: quotes do not show how many contracts were available, and a real order arrives a little later than the
minute's close. Results are therefore also shown with a one-minute delay, which is not part of the pass rule.

### Revision 3a: bet size and exits (2026-12-31, the user's rules; written before any 15-minute result was seen)
- Bets are $100 instead of $50, with no fixed contract cap (1,000 at most). How much was really on offer is only
  known live, so the paper trader limits fills to it.
- Every version of 10a-10d is run with four exit plans: hold to settlement; or stop at -30% ($30 on $100) with a
  profit target of +30%, +50% or +100%. The version counts become 72, 24, 72 and 24, and the luck test covers them all.
- Exits are checked at the end of each minute and sell at the bid actually quoted then, with a second taker fee. Prices
  can jump past a stop, so a $100 bet can lose more than $30, and all of it if there is no bid.
- Daily limit: after $300 of losses in a UTC day, no new trades until the next day. It is applied to the held-back days
  and to paper trading, not to tuning.
- Scaling, paper or real: 1% of the account per bet, at least $100, stepping up only after 200 paper trades at the
  current size with a profit and t of at least 1; the stop stays 30% of the bet and never more than $300 (a $1,000 bet).
The pass rule does not change.

Tuning results, 10a-10d (26 November to 17 December): carry-over t -0.1, leader t 0.2, ties t 0.1: dropped. Favourite
(minute 5, 95c or more, held to settlement): +$1,221 in 821 trades, t 3.03, luck 2.9%. That misses the 2.5% limit, so it
does not pass, whatever the held-back days show. It is scored on them once for information and followed on live paper,
because the user asked for live testing and that costs nothing.

| # | Idea | Reason it could work | Grid |
|---|---|---|---|
| 10e | "Oil to crypto": buy the next crypto contract in the direction of WTI's last 15-minute move | seen in the tuning days' link table (rank correlation 0.06-0.10 with all nine coins' next move; no other market had this); both react to macro news, oil perhaps first | last WTI move at least 0/1/2 usual moves; the four exit plans: 12 versions |

Written before any trade result for it. It was picked from a table of 400 links, so tuning flatters it and the held-back
days are the real test. Same rules; luck limit now 2% (five ideas). Trades at the close of minute 1.

10e result: dropped on tuning (+$13,924 in 1,809 trades but only 201 separate moments, t 1.35, luck 35%). Held back:
-$884, t -0.2 with the daily limit.
Favourite, held back, for information: +$277 in 426 trades with the daily limit, t 0.65 (needed 1). Over both periods
23 of 1,284 bets lost against about 38 at break-even. Still dropped: it misses both limits.
Exits: over the tuning data to 17 December, holding to settlement beat all three target/stop plans in 40 of 51 versions,
because each sale pays the gap and a second fee.

**Forward test of Favourite (written 31 December, before any of its days):** the frozen version, contracts closing from
31 December 2026 00:15 to 30 January 2027 00:00 UTC, scored once at the end with the $300 daily limit. It passes to
paper trading with real order sizes if it makes a profit, t is at least 2, and that few losses would happen less than 5%
of the time if prices were right, treating all bets in the same 15 minutes as one.

The daily task only collects data. Until all 30 days are saved nobody looks at wins, losses or profit for these days; the
live paper run of 31 December is used for order sizes only.

### Revision 3b: near-misses are paper traded (31 December 2026, the user's rule)
An idea that made money after costs in both the tuning and the held-back period is paper traded live even when it misses
the score or luck limit. Today that is Favourite only. The live trader also follows the other four 15-minute rules, for
comparison. Rules stay frozen while they are paper traded, and paper results are shown as they come in: this replaces
the sentence above about the live run being used for sizes only. The 30-day test on every contract is still scored once,
at the end, with its pass rule unchanged. Neither one leads to real orders without the user's approval.

No limit on bets placed at the same time (the user's decision, 31 December 2026). The $300 daily limit only blocks new
bets after losses are known, so one 15-minute window can lose more than $300: up to about $1,100 with the 11 bets at once
seen in past data.

### Revision 3c: eleven strategies on paper at once (31 December 2026, at the user's request; written before any of the new ones traded)
Each has its own $10,000 paper account and $100 bets, buys only what is on offer, pays the taker fee, and has the $300
daily limit. The five frozen 15-minute rules carry on. New:
- **Favourites from 90c**: as Favourite, but from 90c (tuning +$3,066, t 1.8).
- **Late favourites**: 95c or more after 10 of the 15 minutes (tuning +$1,373, t 0.8).
- **Favourites with exits**: Favourite with a +50% target and a 30% stop (tuning +$709, t 1.8). The user's exit rules, live.
- **Hourly favourites**, in three groups: crypto (BTC, ETH, SOL, XRP), stocks (S&P 500, Nasdaq), and oil, gold and
  temperature (WTI, gold, New York, Miami). The same one-third-of-its-life moment: 20 minutes past the hour, in contracts
  closing on the next hour, one bet per market, on the contract whose favourite is at 95c or more and nearest to it. Not
  backtested: live paper is their first test.

With eleven running, luck alone will make some look good. A strategy counts as working only with at least 200 bets in
at least 100 separate windows, a profit, and a score of at least 2.6 (5% shared across eleven). Favourite's own 30-day
test is unchanged. No strategy is added, dropped or adjusted because of its paper results without a new entry here.

### Revision 3d: the opposite of the losing strategies (31 December 2026, at the user's request; written before any of it was run)
The four 15-minute strategies that were losing in live paper trading at 21:32 UTC on 31 December: oil to crypto, ties,
carry-over, and favourites from 90c. The opposite takes the same contracts at the same minute and buys the other side at its
own asking price, $100, held to settlement. It is not the original's result with the sign flipped: both sides pay the gap
between bid and ask and the fee, so the two together always lose that amount.

**Past data:** no settings are chosen, so all of 26 November to 30 December is scored once, split into the tuning days and
the later days. The losers were picked from live results, not from this data. But carry-over's direction was the better of
two on the tuning days, so for its opposite only the later days are a fair test. An opposite passes with a profit in both parts and a
score of at least 2.24 overall (5% shared across four).

**Live:** all four are paper traded whatever the past data says, each with its own $10,000. That makes fifteen strategies, so
the score needed to count as working rises from 2.6 to 2.7 for all of them.

**Result, 31 December:** all four opposites fail on past data, losing in both parts with scores from -3.1 to -5.5
(`reports/results_opposite.json`). They are paper traded live from 31 December as registered.

### Revision 3e: retiring strategies (1 January 2027, at the user's request)
Live bets are too few to judge, so the first cut uses the past data, 26 November to 30 December (5.1 weeks). If a strategy's
past score were its real edge, reaching a score of 2.7 takes about 5.1 x (2.7 / score)^2 weeks. Anything that would need more than
six months, or that lost on past data, stops placing paper bets:

| Strategy | Past score | Weeks to prove | |
|---|---|---|---|
| Favourites | 2.54 | 6 | keep |
| Favourites with exits | 2.38 | 7 | keep |
| Favourites from 90c | 1.53 | 16 | keep |
| Oil to crypto | 1.11 | 30 | retire |
| Late favourites | 0.72 | 72 | retire |
| Carry-over | 0.53 | 133 | retire |
| Ties, followers, all four opposites | below 0 | never | retire |
| Three hourly groups | no past data | | keep |

This was written after seeing two days of live results, in which the kept six were ahead and the retired nine behind, so the kept
group's live profit up to now is flattered by the choice. The six also share one idea, favourites, and are not six separate proofs.

**From now on** a strategy is retired when it is down $500 live, or is losing after 200 bets in at least 100 windows. Retired
results stay on the page and in the full total. The bar to count as working stays at 2.7. The 30-day favourites test is unchanged.

### Revision 3f: monthly goals (2 January 2027, set by the user)
The goals are $200 a month, then $500, then $1,000. They are measured on paper over calendar months, New York time, from January 2027,
for one $10,000 account: Favourites plus the three hourly strategies at $100 a bet. Favourites from 90c and with exits are left out
because they mostly repeat Favourites' bets. A goal is reached only by a finished month, and the next month then gets the next goal.

A goal changes no rule. Reaching one is not proof of an edge: the score of 2.7 and the 30-day test still decide that, and bets do not
get bigger to catch up after a slow month.

What Favourites might make in 30 days, by drawing 30 random days from the 14 held-back days and scaling to the money live bets
really got filled (40 bets so far). This assumes that the small held-back edge (score 0.66, not proven) is real:

| Bet | Average filled | Average month | Eight months in ten | Chance of $200 / $500 / $1,000 | Chance of a losing month |
|---|---|---|---|---|---|
| $100 | $83 | +$508 | -$176 to +$1,155 | 73% / 53% / 17% | 16% |
| $250 | $182 | +$1,113 | -$387 to +$2,532 | 79% / 72% / 56% | 16% |

The past days had about 33 bets each; the first two live days had 16 (with a 1h40 gap in watching) and 24. At that pace the average month is roughly 40% lower.

### Revision 3g: a small real-money trial (2 January 2027, approved by the user)
Paper can show whether Favourites has an edge; only real orders show whether they fill like the paper ones. The trial answers the
second question only. The 30-day test and the 2.7 bar still decide the first.

- **What it trades:** Favourites exactly as frozen, at the same minute as paper. Nothing else.
- **Bet:** $10, whole contracts, never more than was on offer. Each order is "fill now or cancel" at the asking price seen, never higher.
- **Limits:** no new bets after losing $30 in a UTC day; bets already open can take that day further down. A bet is refused if losing everything open plus that bet would take the
  trial below -$150, so $150 is the most it can lose, fees included. It switches itself off there, and after 200 filled bets.
- **Off by default.** It only trades after the user types START on the machine that runs it, and `off` stops it. When off, it
  prints what it would have done. It can place orders only; it cannot move or withdraw money.
- **Unknown outcomes:** every order is written down before it is sent and is never sent twice. If an answer is lost, the full bet
  counts as at risk until Kalshi's own record says what happened. If Kalshi's record disagrees with what was ordered, it switches off.
- **Private:** the key, orders and results stay on that machine, outside this public repository.
- **Judged once, after 200 filled bets,** against the paper version of the same bets from the same quotes. The paper fills can be
  trusted if real orders filled at least 90% of the contracts paper counted, and real profit is at most 0.5c a contract worse.
