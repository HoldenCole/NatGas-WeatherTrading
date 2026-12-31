"""Kalshi 15-minute contracts: download, tables and the four registered ideas (10a-10d).

    python -m ngwx.quarter download <first day> <last day>
"""
import json
import sys
import time

import numpy as np
import pandas as pd

from .config import RAW
from .http import get
from .steady import MAX_CONTRACTS

API = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = ["BTC", "ETH", "XRP", "SOL", "DOGE", "HYPE", "ZEC", "BNB", "NEAR", "GOLD", "SILVER", "COPPER", "PLATINUM",
          "PALLADIUM", "WTI", "BRENT", "NATGAS", "EURUSD", "USDJPY", "GBPUSD"]
LEADER = {**{c: "BTC" for c in SERIES[1:9]}, **{m: "GOLD" for m in SERIES[10:14]}, "BRENT": "WTI", "NATGAS": "WTI",
          "GBPUSD": "EURUSD"}
CENT_ROUNDED = ("WTI", "BRENT", "SILVER")
STAKE = 50.0
DIR = RAW / "quarter"
COLS = ["entry", "exit", "asset", "ticker", "side", "contracts", "cost", "pnl"]


def epoch(day) -> int:
    return int(pd.Timestamp(day, tz="UTC").timestamp())


def fetch_day(asset: str, day: str) -> pd.DataFrame:
    """One row per contract closing that UTC day: strike, settlement, result, and bid/ask at the end of each minute."""
    start, pace = epoch(day), 0.35
    body = json.loads(get(f"{API}/markets", DIR / f"{asset}_{day}_m.json", pace, {
        "series_ticker": f"KX{asset}15M", "status": "settled", "min_close_ts": start + 1, "max_close_ts": start + 86400,
        "limit": 1000}))
    rows = {}
    for m in body["markets"]:
        close = pd.Timestamp(m["close_time"])
        rows[m["ticker"]] = {"asset": asset, "ticker": m["ticker"], "close": close, "strike": m.get("floor_strike"),
                             "settle": pd.to_numeric(m.get("expiration_value"), errors="coerce"), "result": m["result"],
                             "volume": float(m.get("volume_fp") or 0)}
    if not rows:
        return pd.DataFrame()
    c = json.loads(get(f"{API}/markets/candlesticks", DIR / f"{asset}_{day}_c.json", pace, {
        "market_tickers": ",".join(rows), "start_ts": start - 900, "end_ts": start + 86400, "period_interval": 1}))
    for m in c["markets"]:
        r = rows[m["market_ticker"]]
        for k in m["candlesticks"]:
            minute = 15 - round((r["close"].timestamp() - k["end_period_ts"]) / 60)
            if 1 <= minute <= 14:
                r[f"bid{minute}"] = float(k["yes_bid"].get("close_dollars") or "nan")
                r[f"ask{minute}"] = float(k["yes_ask"].get("close_dollars") or "nan")
    return pd.DataFrame(rows.values())


def download(first: str, last: str) -> None:
    for asset in SERIES:
        for day in pd.date_range(first, last).strftime("%Y-%m-%d"):
            fetch_day(asset, day)
        print(asset, time.strftime("%H:%M:%S"), flush=True)
    print("done", flush=True)


def load_quarters(first: str, last: str) -> pd.DataFrame:
    """Every contract closing after `first` 00:00 and up to the end of `last`, UTC. `move` is in usual moves."""
    df = pd.concat([fetch_day(a, d) for a in SERIES for d in pd.date_range(first, last).strftime("%Y-%m-%d")])
    df = df[df["result"].isin(["yes", "no"])].sort_values(["asset", "close"]).reset_index(drop=True)
    df["won"] = (df["result"] == "yes").astype(int)
    df["change"] = np.log(df["settle"].astype(float) / df["strike"].astype(float))
    g = df.groupby("asset")
    usual = g["change"].transform(lambda s: s.abs().rolling(96, min_periods=48).mean())
    adjacent = g["close"].diff() == pd.Timedelta(minutes=15)
    df["prev_move"] = (df["change"] / usual.replace(0, np.nan)).groupby(df["asset"]).shift(1).where(adjacent)
    return df


def buy(df: pd.DataFrame, yes: pd.Series, minute: int, delay: int = 0) -> pd.DataFrame:
    """Buy Yes where `yes` is true, else No, for each row, at the ask at the end of `minute` plus `delay`."""
    bid, ask = df[f"bid{minute + delay}"], df[f"ask{minute + delay}"]
    cost = np.where(yes, ask, 1 - bid)
    ok = (bid > 0) & (ask < 1) & (bid < ask) & (cost > 0) & (cost < 1)
    d, cost, yes = df[ok], cost[ok], np.asarray(yes)[ok]
    n = np.minimum(np.floor(STAKE / cost), MAX_CONTRACTS)
    fee = np.ceil(np.round(7 * n * cost * (1 - cost), 6)) / 100
    won = np.where(yes, d["won"], 1 - d["won"])
    return pd.DataFrame({"entry": d["close"] - pd.Timedelta(minutes=15 - minute - delay), "exit": d["close"],
                         "asset": d["asset"], "ticker": d["ticker"], "side": np.where(yes, "yes", "no"), "contracts": n,
                         "cost": cost, "pnl": n * (won - cost) - fee}, columns=COLS).reset_index(drop=True)


def mid(df: pd.DataFrame, minute: int) -> pd.Series:
    bid, ask = df[f"bid{minute}"], df[f"ask{minute}"]
    return ((bid + ask) / 2).where((ask > bid) & (ask - bid < 0.5))


def favourite(df, minute, level, side, delay=0):
    m = mid(df, minute)
    d = df[np.maximum(m, 1 - m) >= level]
    up = mid(d, minute) >= 0.5
    return buy(d, up if side == "favourite" else ~up, minute, delay)


def carry_over(df, threshold, direction, delay=0):
    d = df[df["prev_move"].abs().ge(threshold) & (df["prev_move"] != 0)]
    return buy(d, d["prev_move"] * direction > 0, 1, delay)


def leader(df, minute, gap, direction, delay=0):
    m = mid(df, minute)
    lead = pd.Series(m.to_numpy(), index=pd.MultiIndex.from_frame(df[["asset", "close"]]))
    key = pd.MultiIndex.from_arrays([df["asset"].map(LEADER), df["close"]])
    diff = pd.Series(lead.reindex(key).to_numpy(), index=df.index) - m
    d = df[diff.abs() >= gap]
    return buy(d, diff[d.index] * direction > 0, minute, delay)


def ties(df, minute, width, delay=0):
    d = df[df["asset"].isin(CENT_ROUNDED) & ((mid(df, minute) - 0.5).abs() <= width)]
    return buy(d, pd.Series(True, index=d.index), minute, delay)


if __name__ == "__main__":
    download(*sys.argv[2:4])
