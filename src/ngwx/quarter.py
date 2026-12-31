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

API = "https://api.elections.kalshi.com/trade-api/v2"
SERIES = ["BTC", "ETH", "XRP", "SOL", "DOGE", "HYPE", "ZEC", "BNB", "NEAR", "GOLD", "SILVER", "COPPER", "PLATINUM",
          "PALLADIUM", "WTI", "BRENT", "NATGAS", "EURUSD", "USDJPY", "GBPUSD"]
LEADER = {**{c: "BTC" for c in SERIES[1:9]}, **{m: "GOLD" for m in SERIES[10:14]}, "BRENT": "WTI", "NATGAS": "WTI",
          "GBPUSD": "EURUSD"}
CENT_ROUNDED = ("WTI", "BRENT", "SILVER")
STAKE = 100.0
MAX_CONTRACTS = 1000
PACE = 0.35
DIR = RAW / "quarter"
COLS = ["entry", "exit", "asset", "ticker", "side", "contracts", "cost", "pnl"]
EXITS = {"hold": None, "30/30": (0.30, 0.30), "50/30": (0.50, 0.30), "100/30": (1.00, 0.30)}      # (target, stop)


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


def fetch_table(first: str, last: str) -> pd.DataFrame:
    df = pd.concat([fetch_contracts(a, first, last) for a in SERIES], ignore_index=True)
    print(len(df), "contracts", time.strftime("%H:%M:%S"), flush=True)
    origin = pd.Timestamp(first, tz="UTC")
    block = origin + ((df["close"] - origin - pd.Timedelta(minutes=15)) // pd.Timedelta(minutes=75)) * pd.Timedelta(minutes=75)
    rows = []
    for n, (b, g) in enumerate(df.groupby(block)):
        rows += fetch_quotes(dict(zip(g["ticker"], g["close"])), b)
        if n % 50 == 0:
            print(n, b, time.strftime("%H:%M:%S"), flush=True)
    return df.merge(pd.DataFrame(rows), on="ticker", how="left")


def download(first: str, last: str) -> pd.DataFrame:
    df = fetch_table(first, last)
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


def fee(n, price):
    return np.ceil(np.round(7 * n * price * (1 - price), 6)) / 100


def buy(df: pd.DataFrame, yes: pd.Series, minute: int, delay: int = 0) -> pd.DataFrame:
    """Buy Yes where `yes` is true, else No, for each row, at the ask at the end of `minute` plus `delay`,
    and hold to settlement."""
    bid, ask = df[f"bid{minute + delay}"], df[f"ask{minute + delay}"]
    cost = np.where(yes, ask, 1 - bid)
    ok = (bid > 0) & (ask < 1) & (bid < ask) & (cost > 0) & (cost < 1)
    d, cost, yes = df[ok], cost[ok], np.asarray(yes)[ok]
    n = np.minimum(np.floor(STAKE / cost), MAX_CONTRACTS)
    won = np.where(yes, d["won"], 1 - d["won"])
    return pd.DataFrame({"entry": d["close"] - pd.Timedelta(minutes=15 - minute - delay), "exit": d["close"],
                         "asset": d["asset"], "ticker": d["ticker"], "side": np.where(yes, "yes", "no"), "contracts": n,
                         "cost": cost, "pnl": n * (won - cost) - fee(n, cost)}, columns=COLS).reset_index(drop=True)


def with_exit(t: pd.DataFrame, df: pd.DataFrame, plan: str) -> pd.DataFrame:
    """Sell at the first minute-end bid that is at the profit target or the stop; otherwise hold to settlement.
    `sold` is the minute of sale, 15 when held. `exit` stays the contract's close, which groups results."""
    t = t.assign(sold=15)
    if EXITS[plan] is None or t.empty:
        return t
    target, stop = EXITS[plan]
    q = df.set_index("ticker").loc[t["ticker"]]
    n, cost = t["contracts"].to_numpy(), t["cost"].to_numpy()
    is_yes = (t["side"] == "yes").to_numpy()
    entered = 15 - ((t["exit"] - t["entry"]).dt.total_seconds() / 60).round().astype(int).to_numpy()
    pnl, sold, live = t["pnl"].to_numpy().copy(), t["sold"].to_numpy().copy(), np.ones(len(t), bool)
    for m in range(int(entered.min()) + 1, 15):
        price = np.where(is_yes, q[f"bid{m}"], 1 - q[f"ask{m}"])
        gain = price / cost - 1
        hit = live & (m > entered) & (price > 0) & ((gain >= target - 1e-9) | (gain <= -stop + 1e-9))
        pnl[hit] = (n * (price - cost) - fee(n, cost) - fee(n, np.clip(price, 0, 1)))[hit]
        sold[hit], live = m, live & ~hit
    return t.assign(pnl=pnl, sold=sold)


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


def oil_to_crypto(df, threshold, delay=0):
    oil = df[df["asset"] == "WTI"].set_index("close")["prev_move"]
    d = df[df["asset"].isin(SERIES[:9])]
    move = d["close"].map(oil)
    d = d[move.abs().ge(threshold) & (move != 0)]
    return buy(d, move[d.index] > 0, 1, delay)


def opposite(t: pd.DataFrame, df: pd.DataFrame, minute: int) -> pd.DataFrame:
    """The other side of the same contracts at the same minute, at that side's own asking price, held to settlement."""
    d = df[df["ticker"].isin(t["ticker"])]
    return buy(d, d["ticker"].map(t.set_index("ticker")["side"]) == "no", minute)


if __name__ == "__main__":
    download(*sys.argv[2:4])
