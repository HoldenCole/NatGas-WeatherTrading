"""Tune on the early period, freeze the choice, then score the held-back period.

    python -m ngwx.evaluate tune      # never touches held-back results
    python -m ngwx.evaluate holdout   # uses reports/frozen.json, run once

Verdict rule, fixed before any result was seen. Paper trade only if all hold:
  - tuning t-statistic of at least 2,
  - luck probability at most 10% divided by the number of ideas tried on that market. For gas it is how
    often the best of the same grid does as well with the signal on unrelated dates; for Kalshi, how
    often it does as well when outcomes are redrawn as if the market's prices were exactly right,
  - held-back profit is positive with a t-statistic of at least 1.
"""
import itertools
import json
import sys
from functools import lru_cache

import numpy as np
import pandas as pd

from .backtest import apply_stop, summary
from .config import CAPITAL, GAS_HOLDOUT, KALSHI_HOLDOUT, LOWS_HOLDOUT, PROCESSED, ROOT, STOP_LOSS
from .features import daily_features, overnight_revision, storage_nowcast
from .highrisk import highrisk_trades
from .regular import decay_trades, open_trades, regular_trades
from .sameday import DAY_HOURS, calibrated_days, score_day_markets
from .steady import calibrate, longshot_trades, maker_trades, redraw_outcomes, score_markets, steady_trades, taker_fee

REPORTS = ROOT / "reports"
MIN_TRADES = 30
IDEAS_TRIED = {"gas": 4, "kalshi": 5}      # raise this with every new idea: it tightens the luck limit
KALSHI = ("steady", "longshot", "lows", "maker", "sameday")


def luck_limit(name: str) -> float:
    return 0.10 / IDEAS_TRIED["kalshi" if name in KALSHI else "gas"]


SLEEVE = {"decay": "regular", "open": "regular", "longshot": "steady", "lows": "steady", "maker": "steady", "sameday": "steady"}      # the redesigned regular strategy uses the same capital


def load(name, *dates, index=None):
    df = pd.read_csv(PROCESSED / f"{name}.csv", parse_dates=list(dates))
    return df.set_index(index) if index else df


def gas_features() -> pd.DataFrame:
    prices = load("prices", "date", index="date")
    storage = load("storage", "week_ending", "release", index="week_ending")
    observed = load("degree_days", "date", index="date")
    f = daily_features(prices, storage, observed, load("forecasts_gas", "runtime", "date"))
    f = f[f.index >= "2020-10-01"].copy()
    # Cold-snap signal: winter only, in units of its own past spread.
    a = f["anom"].where(f.index.month.isin([11, 12, 1, 2, 3]))
    f["cold_z"] = a / a.rolling(250, min_periods=40).std().shift(1)
    # Storage signal: expected draw versus the five-year average, two trading days before Friday.
    gap = storage_nowcast(storage, observed)["gap"]
    z = -(gap / gap.rolling(52, min_periods=26).std().shift(1))      # bigger draw -> bullish
    z.index = z.index + pd.Timedelta(days=5)                          # the Wednesday before the report
    f["stor_z"] = z.reindex(f.index)
    return f


def decay_features() -> pd.DataFrame:
    """Longer history than the forecast archive allows."""
    p = load("prices", "date", index="date")
    st = load("storage", "week_ending", "release", index="week_ending").set_index("release")["surplus_pct"].dropna()
    f = pd.DataFrame({"ung": p["ung_close"]})
    f["vol"] = np.log(f["ung"]).diff().rolling(20).std()
    f["surplus"] = st.reindex(st.index.union(f.index)).ffill(limit=10).reindex(f.index)
    return f[f.index >= "2015-01-15"]


def open_features() -> pd.DataFrame:
    p = load("prices", "date", index="date")
    f = pd.DataFrame({"open": p["ung_open"], "ung": p["ung_close"]})
    f["vol"] = np.log(f["ung"]).diff().rolling(20).std().shift(1)       # up to yesterday's close
    n = overnight_revision(load("forecasts_gas_morning", "runtime", "date"), load("forecasts_gas", "runtime", "date"), f.index)
    f["night_z"] = (n / n.rolling(250, min_periods=60).std().shift(1)).reindex(f.index)
    return f[f.index >= "2020-10-01"]


GRIDS = {
    "longshot": [dict(max_price=x) for x in (0.10, 0.20, 0.30)],
    "open": [dict(threshold=t, direction=d) for t, d in itertools.product([0.5, 1.0, 1.5], [1, -1])],
    "decay": [dict(hold=h, storage_filter=s, skip_winter=w)
              for h, s, w in itertools.product([5, 10], [False, True], [False, True])],
    "regular": [dict(threshold=t, hold=h, direction=d, storage_filter=s)
                for t, h, d, s in itertools.product([0.5, 1.0, 1.5], [2, 5, 10], [1, -1], [False, True])],
    "highrisk": [dict(signal=g, threshold=t, hold=h, direction=d)
                 for g, t, h, d in itertools.product(["cold_z", "stor_z"], [0.75, 1.5], [3, 10], [1, -1])],
    "steady": [dict(min_edge=e, model_weight=w)
               for e, w in itertools.product([0.03, 0.06, 0.10, 0.15], [0.3, 0.6, 1.0])],
}
GRIDS["lows"] = GRIDS["steady"]
GRIDS["maker"] = [dict(min_gap=g, improve=k, hours=h)
                  for g, k, h in itertools.product([0.03, 0.05, 0.08], [0.0, 0.01], [2, 8])]
GRIDS["sameday"] = [dict(hour=h, min_edge=e, model_weight=w)
                    for h, e, w in itertools.product(DAY_HOURS, [0.03, 0.06, 0.10], [0.5, 1.0])]


def run(name: str, data: pd.DataFrame, p: dict) -> pd.DataFrame:
    if name == "decay":
        return decay_trades(data, **p)
    if name == "sameday":
        q = dict(p)
        t = steady_trades(data[data["hour"] == q.pop("hour")], **q)
        return t.assign(entry=t["exit"])
    if name == "maker":
        return maker_trades(data, low_tape(), **p)
    if name == "longshot":
        return longshot_trades(data, **p)
    if name == "open":
        return open_trades(data, **p)
    if name == "regular":
        return regular_trades(data, **p)
    if name == "highrisk":
        q = dict(p)
        return highrisk_trades(data, data[q.pop("signal")], **q)
    return steady_trades(data, **p)


def grid(name: str, data: pd.DataFrame) -> pd.DataFrame:
    rows = [{"params": p, **summary(run(name, data, p), CAPITAL[SLEEVE.get(name, name)])} for p in GRIDS[name]]
    return pd.DataFrame(rows)


def best(g: pd.DataFrame) -> pd.Series | None:
    ok = g[g["trades"] >= MIN_TRADES]
    return None if ok.empty else ok.loc[ok["t"].idxmax()]


def luck(name: str, data: pd.DataFrame, observed_t: float, runs: int = 100) -> float:
    """Share of date-shifted signals whose best grid result matches the real one."""
    if name == "sameday":
        return sameday_luck(data, observed_t)
    if name == "maker":
        return maker_luck(data, observed_t)
    if name in KALSHI:
        return kalshi_luck(name, data, observed_t)
    if name == "decay":
        return decay_luck(data, observed_t)
    cols = {"open": ["night_z"], "regular": ["rev_z", "surplus"], "highrisk": ["cold_z", "stor_z"]}[name]
    rng, hits = np.random.default_rng(1), 0
    for _ in range(runs):
        k = int(rng.integers(40, len(data) - 40))
        fake = data.copy()
        for c in cols:
            fake[c] = np.roll(data[c].to_numpy(), k)
        b = best(grid(name, fake))
        hits += b is not None and b["t"] >= observed_t
    return (hits + 1) / (runs + 1)


def decay_luck(data: pd.DataFrame, observed_t: float, runs: int = 300) -> float:
    """Same grid on returns whose sign is flipped at random in 20-day blocks: no drift to collect."""
    rng, hits = np.random.default_rng(1), 0
    r = np.log(data["ung"]).diff().fillna(0).to_numpy()
    for _ in range(runs):
        sign = np.repeat(rng.choice([-1, 1], len(r) // 20 + 1), 20)[:len(r)]
        fake = data.assign(ung=100 * np.exp(np.cumsum(r * sign)))
        b = best(grid("decay", fake))
        hits += b is not None and b["t"] >= observed_t
    return (hits + 1) / (runs + 1)


def kalshi_luck(name: str, data: pd.DataFrame, observed_t: float, runs: int = 1000) -> float:
    """Trades are chosen from prices and forecasts, so only their outcomes need redrawing."""
    sets = [t.assign(fee=[taker_fee(n, c) for n, c in zip(t["contracts"], t["cost"])])
            for t in (run(name, data, p) for p in GRIDS[name]) if len(t) >= MIN_TRADES]
    rng, hits = np.random.default_rng(1), 0
    for _ in range(runs):
        won = pd.Series(redraw_outcomes(data, rng).to_numpy(), index=data["ticker"].to_numpy())
        ts = []
        for t in sets:
            w = won.loc[t["ticker"]].to_numpy()
            w = np.where(t["side"] == "yes", w, 1 - w)
            daily = pd.Series(t["contracts"].to_numpy() * (w - t["cost"].to_numpy()) - t["fee"].to_numpy()).groupby(t["exit"].to_numpy()).sum()
            ts.append(daily.mean() / daily.std() * np.sqrt(len(daily)))
        hits += max(ts, default=-np.inf) >= observed_t
    return (hits + 1) / (runs + 1)


def sameday_luck(data: pd.DataFrame, observed_t: float, runs: int = 1000) -> float:
    """As kalshi_luck, redrawing outcomes separately from the prices quoted at each decision time."""
    sets = {h: [t.assign(fee=[taker_fee(n, c) for n, c in zip(t["contracts"], t["cost"])])
                for t in (run("sameday", data, p) for p in GRIDS["sameday"] if p["hour"] == h) if len(t) >= MIN_TRADES]
            for h in DAY_HOURS}
    rng, hits = np.random.default_rng(1), 0
    for _ in range(runs):
        ts = [-np.inf]
        for h, trades in sets.items():
            d = data[data["hour"] == h]
            won = pd.Series(redraw_outcomes(d, rng).to_numpy(), index=d["ticker"].to_numpy())
            for t in trades:
                w = won.loc[t["ticker"]].to_numpy()
                pnl = t["contracts"] * (np.where(t["side"] == "yes", w, 1 - w) - t["cost"]) - t["fee"]
                daily = pnl.groupby(t["exit"]).sum()
                ts.append(daily.mean() / daily.std() * np.sqrt(len(daily)))
        hits += max(ts) >= observed_t
    return (hits + 1) / (runs + 1)


def maker_luck(data: pd.DataFrame, observed_t: float, runs: int = 1000) -> float:
    """Flip the sign of each date's result at random, the same way for every version."""
    sets = [t.groupby("exit")["pnl"].sum() for t in (run("maker", data, p) for p in GRIDS["maker"]) if len(t) >= MIN_TRADES]
    dates = pd.Index(sorted(set().union(*[s.index for s in sets])))
    rng, hits = np.random.default_rng(1), 0
    for _ in range(runs):
        sign = pd.Series(rng.choice([-1, 1], len(dates)), index=dates)
        flipped = [s * sign.loc[s.index] for s in sets]
        hits += max(d.mean() / d.std() * np.sqrt(len(d)) for d in flipped) >= observed_t
    return (hits + 1) / (runs + 1)


@lru_cache
def low_tape() -> pd.DataFrame:
    t = pd.read_csv(PROCESSED / "kalshi_low_trades.csv.gz")
    return t.assign(time=pd.to_datetime(t["time"], format="ISO8601", utc=True))


DATA = {"open": open_features, "decay": decay_features, "regular": gas_features, "highrisk": gas_features, "steady": lambda: steady_data(),
        "longshot": lambda: steady_data(), "lows": lambda: steady_data("low"),
        "maker": lambda: steady_data("low"), "sameday": lambda: sameday_data()}


def sameday_data() -> pd.DataFrame:
    days = calibrated_days(load("sameday", "date"), load("observed", "date"))
    return score_day_markets(load("kalshi_low_markets", "date"), load("kalshi_low_day_quotes"), days)


def steady_data(kind: str = "high") -> pd.DataFrame:
    cal = calibrate(load("forecasts_city", "runtime", "date"), load("observed", "date"), kind)
    table = {"high": "kalshi", "low": "kalshi_low"}[kind]
    return score_markets(load(f"{table}_markets", "date"), load(f"{table}_quotes"), cal)


def split(name: str, data: pd.DataFrame, held_back: bool) -> pd.DataFrame:
    cut = LOWS_HOLDOUT if name in ("lows", "maker", "sameday") else KALSHI_HOLDOUT if name in KALSHI else GAS_HOLDOUT
    when = data["date"] if name in KALSHI else data.index
    return data[when >= cut] if held_back else data[when < cut]


def tune(names) -> None:
    REPORTS.mkdir(exist_ok=True)
    path = REPORTS / "frozen.json"
    frozen = json.loads(path.read_text()) if path.exists() else {}
    for name in names:
        data = split(name, DATA[name](), False)
        g = grid(name, data)
        g.to_csv(REPORTS / f"tuning_{name}.csv", index=False)
        b = best(g)
        if b is None:
            print(name, "has too few trades to judge")
            continue
        frozen[name] = {"params": b["params"], "tuning": {k: float(b[k]) for k in g.columns if k != "params"}}
        frozen[name]["luck"] = round(float(luck(name, data, b["t"])), 3)
        print(name, frozen[name], flush=True)
        print(g.sort_values("t", ascending=False).head(6).to_string(), flush=True)
    path.write_text(json.dumps(frozen, indent=2) + "\n")


def holdout(names) -> None:
    frozen = json.loads((REPORTS / "frozen.json").read_text())
    path = REPORTS / "results.json"
    results = json.loads(path.read_text()) if path.exists() else {}
    for name in names:
        fz = frozen[name]
        data = split(name, DATA[name](), True)
        t = run(name, data, fz["params"])
        s = summary(apply_stop(t, STOP_LOSS[SLEEVE.get(name, name)]), CAPITAL[SLEEVE.get(name, name)])
        s["pnl_without_stop"] = summary(t, CAPITAL[SLEEVE.get(name, name)])["pnl"]
        t.to_csv(REPORTS / f"holdout_trades_{name}.csv", index=False)
        passed = fz["tuning"]["t"] >= 2 and fz["luck"] <= luck_limit(name) and s["pnl"] > 0 and s["t"] >= 1
        results[name] = {**fz, "holdout": s, "verdict": "paper trade" if passed else "drop"}
        print(name, json.dumps(results[name], default=float))
    path.write_text(json.dumps(results, indent=2, default=float) + "\n")


if __name__ == "__main__":
    names = sys.argv[2:] or list(GRIDS)
    {"tune": tune, "holdout": holdout}[sys.argv[1]](names)
