"""Archived National Weather Service forecasts (Iowa State mirror) and official observed highs.

A forecast row's `ftime` is UTC. NBM reports the daytime high at 00Z of the
following day, so a 00Z maximum belongs to the previous calendar day.
"""
import io
import json

import pandas as pd

from ..config import CITIES, GAS_STATIONS, PROCESSED, RAW
from ..http import get

MOS = "https://mesonet.agron.iastate.edu/cgi-bin/request/mos.py"
CLI = "https://mesonet.agron.iastate.edu/json/cli.py"


def daily_extremes(raw: pd.DataFrame) -> pd.DataFrame:
    """NBM csv rows -> one row per runtime and local date with high, low and their spreads."""
    d = raw.dropna(subset=["txn"]).copy()
    d["runtime"], d["ftime"] = pd.to_datetime(d["runtime"]), pd.to_datetime(d["ftime"])
    hi = d[d["ftime"].dt.hour == 0].copy()
    hi["date"] = hi["ftime"].dt.normalize() - pd.Timedelta(days=1)
    lo = d[d["ftime"].dt.hour == 12].copy()
    lo["date"] = lo["ftime"].dt.normalize()
    key = ["runtime", "date"]
    out = hi[key + ["txn", "xnd"]].rename(columns={"txn": "high", "xnd": "high_sd"}).merge(
        lo[key + ["txn", "xnd"]].rename(columns={"txn": "low", "xnd": "low_sd"}), on=key, how="outer")
    return out.sort_values(key).reset_index(drop=True)


def national_degree_days(by_station: dict[str, pd.DataFrame], weights: dict[str, float]) -> pd.DataFrame:
    """Weighted heating and cooling degree days per run and date. Any missing station -> no value."""
    parts = []
    for st, df in by_station.items():
        mean = (df["high"] + df["low"]) / 2
        parts.append(pd.DataFrame({
            "runtime": df["runtime"], "date": df["date"], "station": st,
            "hdd": (65 - mean).clip(lower=0) * weights[st], "cdd": (mean - 65).clip(lower=0) * weights[st],
        })[mean.notna()])
    g = pd.concat(parts).groupby(["runtime", "date"]).agg(hdd=("hdd", "sum"), cdd=("cdd", "sum"), n=("station", "nunique"))
    g = g[g["n"] == len(weights)] / [sum(weights.values()), sum(weights.values()), 1]
    return g[["hdd", "cdd"]].reset_index()


def fetch_runs(station: str, model: str, hour: int, start: str, end: str) -> pd.DataFrame:
    frames = []
    for m in pd.period_range(start, end, freq="M"):
        cache = RAW / "mos" / f"{model}_{station}_{m}.csv"
        t0, t1 = m.start_time, (m + 1).start_time
        body = get(MOS, cache, 0.8, {"station": station, "model": model, "sts": f"{t0:%Y-%m-%dT%H:%MZ}",
                                     "ets": f"{t1:%Y-%m-%dT%H:%MZ}", "format": "csv"})
        d = pd.read_csv(io.BytesIO(body), usecols=["runtime", "ftime", "txn", "xnd"])
        frames.append(d[pd.to_datetime(d["runtime"]).dt.hour == hour])
    return daily_extremes(pd.concat(frames)).drop_duplicates(["runtime", "date"])


def build_city(start="2023-01", end="2026-12") -> pd.DataFrame:
    """19Z short-range run for each Kalshi city: tomorrow's high and its spread."""
    out = []
    for st, _ in CITIES.values():
        d = fetch_runs(st, "NBS", 19, start, end)
        d = d[(d["date"] - d["runtime"].dt.normalize()).dt.days == 1]
        out.append(d.assign(station=st))
    df = pd.concat(out)[["station", "runtime", "date", "high", "high_sd", "low", "low_sd"]]
    df.to_csv(PROCESSED / "forecasts_city.csv", index=False)
    return df


def build_gas(start="2020-06", end="2026-12") -> pd.DataFrame:
    """13Z extended run (about 11 days ahead) for the gas-demand stations."""
    df = national_degree_days({s: fetch_runs(s, "NBE", 13, start, end) for s in GAS_STATIONS}, GAS_STATIONS)
    df.to_csv(PROCESSED / "forecasts_gas.csv", index=False, float_format="%.4g")
    return df


def build_observed(first=2023, last=2026) -> pd.DataFrame:
    rows = []
    for st, _ in CITIES.values():
        for y in range(first, last + 1):
            body = json.loads(get(CLI, RAW / "cli" / f"{st}_{y}.json", 0.8, {"station": st, "year": y}))
            rows += [{"station": st, "date": r["valid"], "high": r["high"], "low": r["low"]} for r in body["results"]]
    df = pd.DataFrame(rows)
    for c in ("high", "low"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df = df.dropna()
    df.to_csv(PROCESSED / "observed.csv", index=False)
    return df


def build():
    return build_observed(), build_city(), build_gas()
