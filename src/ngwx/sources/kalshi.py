"""Kalshi settled temperature markets and their hourly quotes (public data, no login)."""
import json
import sys
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

from ..config import CITIES, PROCESSED, RAW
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
    df = pd.DataFrame(rows)
    df["series"] = series
    df["date"] = df["event_ticker"].map(event_date)
    keep = ["series", "ticker", "date", "strike_type", "floor_strike", "cap_strike", "result", "volume_fp"]
    return df.reindex(columns=keep)[df["date"] >= since].reset_index(drop=True)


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


def build_markets(since="2024-01-01") -> pd.DataFrame:
    df = pd.concat([list_markets(s, since) for s in CITIES], ignore_index=True)
    df.to_csv(PROCESSED / "kalshi_markets.csv", index=False)
    return df


def download_quotes(minutes: float, since="2024-01-01") -> None:
    """Fetch day-ahead quotes for whole city-days in a fixed random order, so stopping at any
    point leaves an unbiased sample. Rerun to continue where it stopped."""
    markets = pd.concat([list_markets(s, since) for s in CITIES], ignore_index=True)
    groups = {k: g["ticker"].tolist() for k, g in markets.groupby(["series", "date"])}
    order = pd.Series(sorted(groups)).sample(frac=1, random_state=7)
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


def build_quotes() -> pd.DataFrame:
    """Collect every cached quote. Only complete city-days are kept."""
    markets = pd.read_csv(PROCESSED / "kalshi_markets.csv", parse_dates=["date"])
    rows = []
    for t, d in zip(markets["ticker"], markets["date"]):
        if (RAW / "kalshi" / "candles" / f"{t}_{int(decision_time(d).timestamp())}.json").exists():
            q = quote_at(t, decision_time(d))
            rows.append(q or {"ticker": t, "yes_bid": 0.0, "yes_ask": 1.0})
    q = pd.DataFrame(rows)
    m = markets.merge(q, on="ticker", how="left")
    full = m.groupby(["series", "date"])["yes_bid"].transform(lambda x: x.notna().all())
    q = m.loc[full, ["ticker", "yes_bid", "yes_ask"]]
    q.to_csv(PROCESSED / "kalshi_quotes.csv", index=False)
    return q


if __name__ == "__main__":
    download_quotes(float(sys.argv[1]))
