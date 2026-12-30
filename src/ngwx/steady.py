"""Steady: Kalshi daily-high markets, traded when the forecast disagrees with the price by more than costs."""
import math

import numpy as np
import pandas as pd
from scipy.stats import norm

from .config import CITIES, LOWS, RISK_PER_TRADE

WINDOW = 90            # days of past forecast errors used for calibration
MIN_HISTORY = 45
MAX_CONTRACTS = 200    # the books are thin; do not assume more


def taker_fee(contracts: int, price: float) -> float:
    return math.ceil(round(7 * contracts * price * (1 - price), 6)) / 100


def bounds(strike_type: str, floor_strike, cap_strike) -> tuple[float, float]:
    """Whole-degree outcomes as a continuous interval: 44-45 inclusive is (43.5, 45.5)."""
    if strike_type == "between":
        return floor_strike - 0.5, cap_strike + 0.5
    if strike_type == "greater":
        return floor_strike + 0.5, math.inf
    if strike_type == "less":
        return -math.inf, cap_strike - 0.5
    raise ValueError(strike_type)


def bucket_prob(lo: float, hi: float, mean: float, sd: float) -> float:
    return float(norm.cdf(hi, mean, sd) - norm.cdf(lo, mean, sd))


def calibrate(fc: pd.DataFrame, obs: pd.DataFrame, kind: str = "high") -> pd.DataFrame:
    """Forecast mean and sd corrected with that station's errors up to two days earlier
    (the previous day's official high is not published yet at decision time)."""
    fc = fc[["station", "date", kind, f"{kind}_sd"]].set_axis(["station", "date", "high", "high_sd"], axis=1)
    df = fc.merge(obs[["station", "date", kind]].rename(columns={kind: "actual"}), on=["station", "date"], how="left")
    out = []
    for _, g in df.sort_values("date").groupby("station"):
        g = g.set_index("date")
        g = g.reindex(pd.date_range(g.index.min(), g.index.max()))
        g.index.name = "date"
        err = (g["actual"] - g["high"]).shift(2)
        bias = err.rolling(WINDOW, min_periods=MIN_HISTORY).mean()
        z2 = ((err - bias) / g["high_sd"].clip(lower=1).shift(2)) ** 2
        scale = np.sqrt(z2.rolling(WINDOW, min_periods=MIN_HISTORY).mean())
        g["mean"], g["sd"] = g["high"] + bias, (g["high_sd"].clip(lower=1) * scale).clip(lower=0.8)
        out.append(g.dropna(subset=["station", "mean", "sd"]).reset_index())
    return pd.concat(out)[["station", "date", "mean", "sd", "actual"]]


def score_markets(markets: pd.DataFrame, quotes: pd.DataFrame, cal: pd.DataFrame) -> pd.DataFrame:
    """One row per quoted market: model probability, bid, ask, outcome."""
    m = markets.merge(quotes, on="ticker")
    m["station"] = m["series"].map(lambda s: {**CITIES, **LOWS}[s][0])
    m = m.merge(cal[["station", "date", "mean", "sd"]], on=["station", "date"])
    m = m[m["result"].isin(["yes", "no"])].copy()
    m["p"] = [bucket_prob(*bounds(t, f, c), mu, sd) for t, f, c, mu, sd in
              zip(m["strike_type"], m["floor_strike"], m["cap_strike"], m["mean"], m["sd"])]
    m["won"] = (m["result"] == "yes").astype(int)
    return m


def steady_trades(scored: pd.DataFrame, min_edge: float, model_weight: float) -> pd.DataFrame:
    """At most one trade per city and day: the side with the largest edge after the fee."""
    rows = []
    for r in scored.itertuples():
        if not (0 < r.yes_bid < r.yes_ask < 1):
            continue                                  # one-sided or empty book
        p = model_weight * r.p + (1 - model_weight) * (r.yes_bid + r.yes_ask) / 2
        for side, prob, cost, win in (("yes", p, r.yes_ask, r.won), ("no", 1 - p, 1 - r.yes_bid, 1 - r.won)):
            edge = prob - cost - 0.07 * cost * (1 - cost)
            if edge < min_edge:
                continue
            n = min(int(RISK_PER_TRADE["steady"] / (cost + 0.07 * cost * (1 - cost))), MAX_CONTRACTS)
            rows.append({"entry": r.date - pd.Timedelta(days=1), "exit": r.date, "station": r.station,
                         "ticker": r.ticker, "side": side, "contracts": n, "cost": cost, "prob": prob, "edge": edge,
                         "pnl": n * (win - cost) - taker_fee(n, cost)})
    if not rows:
        return pd.DataFrame(columns=["entry", "exit", "station", "ticker", "side", "contracts", "cost", "prob", "edge", "pnl"])
    t = pd.DataFrame(rows).sort_values("edge", ascending=False)
    return t.drop_duplicates(["station", "exit"]).sort_values("exit").reset_index(drop=True)


def longshot_trades(scored: pd.DataFrame, max_price: float) -> pd.DataFrame:
    """Sell one cheap bucket per city-day: the dearest one still priced between 3 cents and `max_price`.
    Uses prices only, no forecast."""
    m = scored[(scored["yes_bid"] >= 0.03) & (scored["yes_ask"] < 1) & (scored["yes_bid"] < scored["yes_ask"])]
    m = m[(m["yes_bid"] + m["yes_ask"]) / 2 <= max_price]
    m = m.sort_values("yes_bid", ascending=False).drop_duplicates(["station", "date"])
    rows = []
    for r in m.itertuples():
        cost = 1 - r.yes_bid
        n = min(int(RISK_PER_TRADE["steady"] / (cost + 0.07 * cost * (1 - cost))), MAX_CONTRACTS)
        rows.append({"entry": r.date - pd.Timedelta(days=1), "exit": r.date, "station": r.station, "ticker": r.ticker,
                     "side": "no", "contracts": n, "cost": cost, "pnl": n * (1 - r.won - cost) - taker_fee(n, cost)})
    cols = ["entry", "exit", "station", "ticker", "side", "contracts", "cost", "pnl"]
    return pd.DataFrame(rows, columns=cols).sort_values("exit").reset_index(drop=True)


def redraw_outcomes(scored: pd.DataFrame, rng: np.random.Generator) -> pd.Series:
    """Pretend Kalshi's prices are exactly right: draw one winning bucket per city-day from them."""
    mid = ((scored["yes_bid"] + scored["yes_ask"]) / 2).where(scored["yes_ask"] - scored["yes_bid"] < 1, 0.005)
    # Gumbel trick: the largest log-weight plus noise is a draw in proportion to the weights.
    key = np.log(mid.clip(lower=1e-4)) + rng.gumbel(size=len(mid))
    top = key.groupby([scored["station"], scored["date"]]).transform("max")
    return (key == top).astype(int)


def maker_trades(scored: pd.DataFrame, tape: pd.DataFrame, min_gap: float, improve: float, hours: int,
                 size: int = 50) -> pd.DataFrame:
    """Rest a Yes buy and a No buy in every wide-gap bucket and hold fills to settlement. An order fills only
    from real trades at a strictly worse price than ours, up to their size. Resting orders pay no fee."""
    tapes = dict(list(tape.groupby("ticker")))
    rows = []
    for r in scored.itertuples():
        gap = round(r.yes_ask - r.yes_bid, 4)
        if not (0 < r.yes_bid and r.yes_ask < 1) or gap < min_gap or r.ticker not in tapes:
            continue
        t = tapes[r.ticker]
        t = t[t["time"] <= r.date.tz_localize("UTC") + pd.Timedelta(hours=hours - 2)]      # placed at 22:00 the day before
        buy, sell = round(r.yes_bid + improve, 4), round(r.yes_ask - improve, 4)
        for side, cost, win, hit in (("yes", buy, r.won, (t["taker"] == "no") & (t["yes_price"] < buy - 1e-6)),
                                     ("no", 1 - sell, 1 - r.won, (t["taker"] == "yes") & (t["yes_price"] > sell + 1e-6))):
            n = min(int(t.loc[hit, "count"].sum()), size)
            if n:
                rows.append({"entry": r.date - pd.Timedelta(days=1), "exit": r.date, "station": r.station,
                             "ticker": r.ticker, "side": side, "contracts": n, "cost": cost, "pnl": n * (win - cost)})
    cols = ["entry", "exit", "station", "ticker", "side", "contracts", "cost", "pnl"]
    return pd.DataFrame(rows, columns=cols).sort_values("exit").reset_index(drop=True)
