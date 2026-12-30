"""Kalshi settled temperature markets and their hourly quotes (public data, no login)."""
import json
import re
import sys
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

from ..config import CITIES, LOWS, PROCESSED, RAW
from ..http import HttpError, get

API = "https://api.elections.kalshi.com/trade-api/v2"
PACE = 0.35


def list_markets(series: str, since: str) -> pd.DataFrame:
    """All settled markets of a series back to `since`, newest first."""
    rows, cursor, page = [], "", 0
    while True:
        cache = RAW / "kalshi" / "markets" / f"{series}_{page:03d}.json"
        body = json.loads(get(f"{API}/historical/markets", cache, PACE,
                              {"series_ticker": series, "limit": 1000, "cursor": cursor}))
        rows += body.get("markets", [])
        cursor, page = body.get("cursor"), page + 1
        if not cursor or not body.get("markets"):
            break
        if event_date(rows[-1]["event_ticker"]) < pd.Timestamp(since):
            break
    df = pd.DataFrame([{**r, **strikes(r)} for r in rows])
    df["series"] = series
    df["date"] = df["event_ticker"].map(event_date)
    keep = ["series", "ticker", "date", "strike_type", "floor_strike", "cap_strike", "result", "volume_fp"]
    return df.reindex(columns=keep)[df["date"] >= since].reset_index(drop=True)


def strikes(m: dict) -> dict:
    """Strike fields, rebuilt from the label where Kalshi left them empty. In January and February
    2025 they are missing on winning markets only, so dropping those rows would bias any test."""
    if m.get("strike_type"):
        return {}
    label = m.get("yes_sub_title") or ""
    if hit := re.fullmatch(r"(-?\d+)° to (-?\d+)°", label):
        return {"strike_type": "between", "floor_strike": int(hit[1]), "cap_strike": int(hit[2])}
    if hit := re.fullmatch(r"(-?\d+)° or above", label):
        return {"strike_type": "greater", "floor_strike": int(hit[1]) - 1}
    if hit := re.fullmatch(r"(-?\d+)° or below", label):
        return {"strike_type": "less", "cap_strike": int(hit[1]) + 1}
    return {}


def event_date(event_ticker: str) -> pd.Timestamp:
    """Missing (NaT) for the few test or multi-day events with other names."""
    return pd.to_datetime(event_ticker.split("-")[1], format="%y%b%d", errors="coerce")


def quote_at(ticker: str, when: datetime) -> dict | None:
    """Last hourly candle ending at or before `when` (looks back six hours)."""
    end = int(when.timestamp())
    cache = RAW / "kalshi" / "candles" / f"{ticker}_{end}.json"
    body = json.loads(get(f"{API}/historical/markets/{ticker}/candlesticks", cache, PACE,
                          {"start_ts": end - 6 * 3600, "end_ts": end, "period_interval": 60}))
    candles = [c for c in body.get("candlesticks", []) if c["end_period_ts"] <= end]
    if not candles:
        return None
    c = candles[-1]
    pick = lambda side: float(side.get("close_dollars") or side.get("close") or "nan")
    return {"ticker": ticker, "yes_bid": pick(c["yes_bid"]), "yes_ask": pick(c["yes_ask"])}


def decision_time(date: pd.Timestamp) -> datetime:
    """22:00 UTC the day before: the 19Z forecast run is out, the day has not started."""
    return (date.to_pydatetime() - timedelta(days=1)).replace(hour=22, tzinfo=timezone.utc)


def build_markets(kind="high", since="2024-01-01") -> pd.DataFrame:
    df = pd.concat([list_markets(s, since) for s in KINDS[kind][0]], ignore_index=True)
    df.to_csv(PROCESSED / f"{KINDS[kind][1]}_markets.csv", index=False)
    return df


KINDS = {"high": (CITIES, "kalshi"), "low": (LOWS, "kalshi_low")}      # series, table prefix
SAMPLE = 500           # city-days, fixed before tuning


def sample_order(keys) -> list:
    return pd.Series(sorted(keys)).sample(frac=1, random_state=7).tolist()


def download_quotes(minutes: float, kind="high", since="2024-01-01") -> None:
    """Fetch day-ahead quotes for whole city-days in a fixed random order, so stopping at any
    point leaves an unbiased sample. Rerun to continue where it stopped."""
    markets = pd.concat([list_markets(s, since) for s in KINDS[kind][0]], ignore_index=True)
    groups = {k: g["ticker"].tolist() for k, g in markets.groupby(["series", "date"])}
    order = sample_order(groups)
    stop = time.monotonic() + minutes * 60
    for n, key in enumerate(order):
        if time.monotonic() > stop:
            break
        for ticker in groups[key]:
            try:
                quote_at(ticker, decision_time(key[1]))
            except HttpError as e:
                print(e, flush=True)
        if n % 25 == 0:
            print(n, "city-days", time.strftime("%H:%M:%S"), flush=True)


def build_quotes(kind="high") -> pd.DataFrame:
    """The first SAMPLE city-days, in the fixed random order, whose quotes are all cached."""
    markets = pd.read_csv(PROCESSED / f"{KINDS[kind][1]}_markets.csv", parse_dates=["date"])
    groups = {k: g["ticker"].tolist() for k, g in markets.groupby(["series", "date"])}
    rows, done = [], 0
    for key in sample_order(groups):
        when = decision_time(key[1])
        files = [RAW / "kalshi" / "candles" / f"{t}_{int(when.timestamp())}.json" for t in groups[key]]
        if not all(f.exists() for f in files):
            continue
        # No candle means nobody was quoting: recorded as an empty book, which is never traded.
        rows += [quote_at(t, when) or {"ticker": t, "yes_bid": 0.0, "yes_ask": 1.0} for t in groups[key]]
        done += 1
        if done == SAMPLE:
            break
    q = pd.DataFrame(rows)
    q.to_csv(PROCESSED / f"{KINDS[kind][1]}_quotes.csv", index=False)
    return q


def trades_after(ticker: str, when: datetime, hours: int = 8) -> pd.DataFrame:
    """Every public trade in the hours after `when`. `yes_price` is what Yes traded at; `taker` is the side
    that crossed the gap."""
    start, rows, cursor, page = int(when.timestamp()), [], "", 0
    while True:
        cache = RAW / "kalshi" / "trades" / f"{ticker}_{start}_{page}.json"
        body = json.loads(get(f"{API}/historical/trades", cache, PACE, {
            "ticker": ticker, "min_ts": start, "max_ts": start + hours * 3600, "limit": 1000, "cursor": cursor}))
        rows += body.get("trades", [])
        cursor, page = body.get("cursor"), page + 1
        if not cursor or not body.get("trades"):
            break
    return pd.DataFrame({"ticker": ticker, "time": [r["created_time"] for r in rows],
                         "taker": [r["taker_side"] for r in rows], "yes_price": [float(r["yes_price_dollars"]) for r in rows],
                         "count": [float(r["count_fp"]) for r in rows]})


def build_trades(kind="low", min_gap=0.03) -> pd.DataFrame:
    """Trades after decision time in every sampled market quoted on both sides with at least `min_gap`."""
    prefix = KINDS[kind][1]
    q = pd.read_csv(PROCESSED / f"{prefix}_quotes.csv").merge(
        pd.read_csv(PROCESSED / f"{prefix}_markets.csv", parse_dates=["date"]), on="ticker")
    q = q[(q["yes_bid"] > 0) & (q["yes_ask"] < 1) & ((q["yes_ask"] - q["yes_bid"]).round(4) >= min_gap)]
    parts = []
    for n, r in enumerate(q.itertuples()):
        parts.append(trades_after(r.ticker, decision_time(r.date)))
        if n % 100 == 0:
            print(n, "of", len(q), "markets", time.strftime("%H:%M:%S"), flush=True)
    df = pd.concat([p for p in parts if len(p)], ignore_index=True)
    df.to_csv(PROCESSED / f"{prefix}_trades.csv.gz", index=False)
    print("done", len(df), "trades", flush=True)
    return df


DAY_HOURS = (10, 14, 18)      # decision times on the day itself, local standard time


def day_quotes(ticker: str, date: pd.Timestamp, offset: int) -> list[dict]:
    """Last hourly quote at or before each decision time, from one request covering 06:00 to 18:00."""
    midnight = int((date.tz_localize("UTC") - pd.Timedelta(hours=offset)).timestamp())
    start, end = midnight + 6 * 3600, midnight + max(DAY_HOURS) * 3600
    body = json.loads(get(f"{API}/historical/markets/{ticker}/candlesticks", RAW / "kalshi" / "day" / f"{ticker}.json",
                          PACE, {"start_ts": start, "end_ts": end, "period_interval": 60}))
    rows = []
    for h in DAY_HOURS:
        past = [c for c in body.get("candlesticks", []) if c["end_period_ts"] <= midnight + h * 3600]
        pick = lambda side: float(side.get("close_dollars") or side.get("close") or "nan")
        rows.append({"ticker": ticker, "hour": h, "yes_bid": pick(past[-1]["yes_bid"]) if past else 0.0,
                     "yes_ask": pick(past[-1]["yes_ask"]) if past else 1.0})
    return rows


def build_day_quotes() -> pd.DataFrame:
    q = pd.read_csv(PROCESSED / "kalshi_low_quotes.csv")[["ticker"]].merge(
        pd.read_csv(PROCESSED / "kalshi_low_markets.csv", parse_dates=["date"]), on="ticker")
    rows = []
    for n, r in enumerate(q.itertuples()):
        rows += day_quotes(r.ticker, r.date, LOWS[r.series][1])
        if n % 200 == 0:
            print(n, "of", len(q), "markets", time.strftime("%H:%M:%S"), flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(PROCESSED / "kalshi_low_day_quotes.csv", index=False)
    print("done", len(df), flush=True)
    return df


if __name__ == "__main__":
    if sys.argv[1] == "day":
        build_day_quotes()
        sys.exit()
    if sys.argv[1] == "trades":
        build_trades(*sys.argv[2:3])
    else:
        download_quotes(float(sys.argv[1]), *sys.argv[2:3])
