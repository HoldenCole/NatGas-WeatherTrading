"""Daily-low odds during the day itself, from public airport readings and the morning forecast."""
import io
import re
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy.stats import norm

from .config import LOWS, PROCESSED, RAW
from .http import get
from .sources.forecasts import select_runs
from .sources.kalshi import DAY_HOURS
from .steady import bounds

ASOS = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
MISS = (-3, -2, -1, 0, 1, 2)      # official low minus the rounded lowest reading


def c_to_f(sign: str, tenths: str) -> float:
    return (-1 if sign == "1" else 1) * int(tenths) / 10 * 9 / 5 + 32


def parse_report(metar: str) -> tuple[float, float]:
    """(temperature, 6-hour minimum) in F from the remarks of one airport report; NaN where absent."""
    rmk = metar.partition(" RMK ")[2]
    t, lo = re.search(r"\bT([01])(\d{3})[01]\d{3}\b", rmk), re.search(r" 1[01]\d{3} 2([01])(\d{3})(?= |$)", rmk)      # always follows the 6-hour maximum
    return (c_to_f(*t.groups()) if t else np.nan), (c_to_f(*lo.groups()) if lo else np.nan)


def fetch_readings(station: str, first=2025, last=2026) -> pd.DataFrame:
    frames = []
    for y in range(first, last + 1):
        body = get(ASOS, RAW / "asos" / f"{station}_{y}.csv", 1.5, {
            "station": station[1:], "data": "metar", "year1": y, "month1": 1, "day1": 1, "year2": y + 1, "month2": 1,
            "day2": 1, "tz": "Etc/UTC", "format": "onlycomma", "latlon": "no", "missing": "empty", "report_type": "3,4"})
        frames.append(pd.read_csv(io.BytesIO(body)))
    d = pd.concat(frames).dropna(subset=["metar"]).drop_duplicates()
    d["valid"] = pd.to_datetime(d["valid"])
    d[["temp", "low6"]] = [parse_report(m) for m in d["metar"]]
    return d[["valid", "temp", "low6"]].sort_values("valid").reset_index(drop=True)


def day_minimum(d: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> float:
    """Lowest reading in (start, end], with 6-hour minimums whose whole window lies inside it."""
    v = d["valid"].to_numpy()
    d = d.iloc[np.searchsorted(v, start.to_datetime64(), "right"):np.searchsorted(v, end.to_datetime64(), "right")]
    six = d.loc[d["valid"] - pd.Timedelta(hours=6) >= start - pd.Timedelta(minutes=10), "low6"]
    return float(np.nanmin([np.inf, d["temp"].min(), six.min()]))


def rest_of_day_forecast(run: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp, now_temp: float) -> float:
    """Lowest temperature from the latest reading at `start` through the forecast's 3-hour steps to `end`."""
    run = run.dropna(subset=["tmp"])
    run = run[run["ftime"] > start]
    if run.empty or np.isnan(now_temp) or run["ftime"].max() < end:
        return np.nan
    grid = pd.date_range(start, end, freq="1h")
    x = lambda t: (t - end) / pd.Timedelta(hours=1)
    return float(np.interp(x(grid), np.r_[x(start), x(pd.DatetimeIndex(run["ftime"]))], np.r_[now_temp, run["tmp"]]).min())


def low_distribution(so_far: float, rest_mean: float, rest_sd: float, miss: dict[int, float]) -> dict[int, float]:
    """Chance of each whole-degree official low."""
    top = int(np.floor(so_far + 0.5))
    low = {k: norm.cdf(k + 0.5, rest_mean, rest_sd) - norm.cdf(k - 0.5, rest_mean, rest_sd) for k in range(top - 40, top)}
    low[top] = 1 - sum(low.values())
    out: dict[int, float] = {}
    for k, p in low.items():
        for m, q in miss.items():
            out[k + m] = out.get(k + m, 0.0) + p * q
    return out


def station_days(station: str, offset: int) -> pd.DataFrame:
    """Per day and decision hour: lowest reading so far, forecast and actual rest-of-day low."""
    readings = fetch_readings(station)
    valid = readings["valid"].to_numpy()
    runs = []
    for y in (2025, 2026):
        d = pd.read_csv(RAW / "mos" / f"NBS_{station}_{y}.csv", usecols=["runtime", "ftime", "tmp"])
        runs.append(select_runs(d, 13))
    fc = pd.concat(runs).drop_duplicates()
    fc["runtime"], fc["ftime"] = pd.to_datetime(fc["runtime"]), pd.to_datetime(fc["ftime"])
    runs = {k: g.sort_values("ftime") for k, g in fc.groupby(fc["runtime"].dt.normalize())}
    rows = []
    for date in pd.date_range("2025-01-02", readings["valid"].max().normalize() - pd.Timedelta(days=1)):
        midnight = date - pd.Timedelta(hours=offset)
        end = midnight + pd.Timedelta(hours=24)
        i, j = np.searchsorted(valid, [midnight.to_datetime64(), end.to_datetime64()], "right")
        obs = readings.iloc[i:j]
        for h in DAY_HOURS:
            now = midnight + pd.Timedelta(hours=h)
            recent = obs[(obs["valid"] > now - pd.Timedelta(hours=2)) & (obs["valid"] <= now)]["temp"].dropna()
            rows.append({"station": station, "date": date, "hour": h, "so_far": day_minimum(obs, midnight, now),
                         "rest_actual": day_minimum(obs, now, end),
                         "rest_fc": rest_of_day_forecast(runs[date], now, end, recent.iloc[-1] if len(recent) else np.nan) if date in runs else np.nan})
    return pd.DataFrame(rows).replace([np.inf, -np.inf], np.nan)


def calibrated_days(days: pd.DataFrame, official: pd.DataFrame) -> pd.DataFrame:
    """Add rest-of-day mean and sd (past 90 days) and the miss table (past 365), known two days earlier."""
    d = days.merge(official[["station", "date", "low"]], on=["station", "date"], how="left")
    out = []
    for _, g in d.sort_values("date").groupby(["station", "hour"]):
        g = g.set_index("date").asfreq("D")
        err = (g["rest_actual"] - g["rest_fc"]).shift(2)
        g["rest_mean"] = g["rest_fc"] + err.rolling(90, min_periods=45).mean()
        g["rest_sd"] = err.rolling(90, min_periods=45).std().clip(lower=1.0)
        settled = g["rest_actual"] > g["so_far"] + 1                    # the low had already happened
        miss = (g["low"] - np.floor(g["so_far"] + 0.5)).where(settled).shift(2)
        counts = pd.DataFrame({m: (miss == m).astype(float) for m in MISS}).rolling(365, min_periods=45).sum()
        table = (counts + 0.3).div((counts + 0.3).sum(axis=1), axis=0)
        table[miss.rolling(365, min_periods=1).count() < 45] = np.nan
        out.append(g.join(table.add_prefix("m")).reset_index())
    return pd.concat(out).dropna(subset=["station", "so_far", "rest_mean", "rest_sd", "m0"])


def build_days() -> pd.DataFrame:
    with ProcessPoolExecutor() as pool:
        df = pd.concat(pool.map(station_days, *zip(*LOWS.values())), ignore_index=True)
    df.to_csv(PROCESSED / "sameday.csv", index=False, float_format="%.2f")
    return df


def score_day_markets(markets: pd.DataFrame, quotes: pd.DataFrame, days: pd.DataFrame) -> pd.DataFrame:
    m = markets.merge(quotes, on="ticker")
    m["station"] = m["series"].map(lambda s: LOWS[s][0])
    m = m[m["result"].isin(["yes", "no"])].merge(days.drop(columns=["low", "rest_actual"]), on=["station", "date", "hour"])
    p = []
    for r in m.to_dict("records"):
        dist = low_distribution(r["so_far"], r["rest_mean"], r["rest_sd"], {k: r[f"m{k}"] for k in MISS})
        lo, hi = bounds(r["strike_type"], r["floor_strike"], r["cap_strike"])
        p.append(sum(q for k, q in dist.items() if lo < k < hi))
    return m.assign(p=p, won=(m["result"] == "yes").astype(int))


if __name__ == "__main__":
    print(len(build_days()))
