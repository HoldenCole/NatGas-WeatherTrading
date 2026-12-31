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
PACE = 0.35
DIR = RAW / "quarter"
COLS = ["entry", "exit", "asset", "ticker", "side", "contracts", "cost", "pnl"]


def epoch(day) -> int:
    return int(pd.Timestamp(day, tz="UTC").timestamp())


def fetch_contracts(asset: str, first: str, last: str) -> pd.DataFrame:
    """Contracts closing after `first` 00:00 and up to the end of `last`, UTC, with strike, settlement and result."""
    rows, cursor, page = [], "", 0
    while True:
        body = json.loads(get(f"{API}/markets", DIR / f"{asset}_{first}_{last}_{page}.json", PACE, {
            "series_ticker": f"KX{asset}15M", "status": "settled", "min_close_ts": epoch(first) + 1,
            "max_close_ts": epoch(last) + 86400, "limit": 1000, "cursor": cursor}))
        rows += [{"asset": asset, "ticker": m["ticker"], "close": pd.Timestamp(m["close_time"]), "strike": m.get("floor_strike"),
                  "settle": pd.to_numeric(m.get("expiration_value"), errors="coerce"), "result": m["result"],
                  "volume": float(m.get("volume_fp") or 0)} for m in body["markets"]]
        cursor, page = body.get("cursor"), page + 1
        if not cursor or not body["markets"]:
            return pd.DataFrame(rows)


def fetch_quotes(tickers: dict[str, pd.Timestamp], block: pd.Timestamp) -> list[dict]:
    """Bid and ask at the end of minutes 1-14 for every contract closing in the 75 minutes after `block`.
    One request covers five closing times in all series, which stays inside Kalshi's 10,000-row limit."""
    start = int(block.timestamp())
    body = json.loads(get(f"{API}/markets/candlesticks", DIR / f"candles_{start}.json", PACE, {
        "market_tickers": ",".join(tickers), "start_ts": start, "end_ts": start + 75 * 60, "period_interval": 1}))
    rows = []
    for m in body["markets"]:
        r = {"ticker": m["market_ticker"]}
        for k in m["candlesticks"]:
            minute = 15 - round((tickers[r["ticker"]].timestamp() - k["end_period_ts"]) / 60)
            if 1 <= minute <= 14:
                r[f"bid{minute}"] = float(k["yes_bid"].get("close_dollars") or "nan")
                r[f"ask{minute}"] = float(k["yes_ask"].get("close_dollars") or "nan")
        rows.append(r)
    return rows


def download(first: str, last: str) -> pd.DataFrame:
    df = pd.concat([fetch_contracts(a, first, last) for a in SERIES], ignore_index=True)
    print(len(df), "contracts", time.strftime("%H:%M:%S"), flush=True)
    origin = pd.Timestamp(first, tz="UTC")
    block = origin + ((df["close"] - origin - pd.Timedelta(minutes=15)) // pd.Timedelta(minutes=75)) * pd.Timedelta(minutes=75)
    rows = []
    for n, (b, g) in enumerate(df.groupby(block)):
        rows += fetch_quotes(dict(zip(g["ticker"], g["close"])), b)
        if n % 50 == 0:
            print(n, b, time.strftime("%H:%M:%S"), flush=True)
    df = df.merge(pd.DataFrame(rows), on="ticker", how="left")
    df.to_pickle(DIR / f"table_{first}_{last}.pkl")
    print("done", flush=True)
    return df


def load_quarters(first: str, last: str) -> pd.DataFrame:
    """The downloaded table with `won` and `prev_move`, the last contract's move in usual moves."""
    return prepare(pd.read_pickle(DIR / f"table_{first}_{last}.pkl"))


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    df = df[df["result"].isin(["yes", "no"])].sort_values(["asset", "close"]).reset_index(drop=True)
    df["won"] = (df["result"] == "yes").astype(int)
    df["change"] = np.log(df["settle"].astype(float) / df["strike"].astype(float))
    usual = df.groupby("asset")["change"].transform(lambda s: s.abs().rolling(96, min_periods=48).mean())
    adjacent = df.groupby("asset")["close"].diff() == pd.Timedelta(minutes=15)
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
