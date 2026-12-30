"""Kalshi settled temperature markets and their hourly quotes (public data, no login)."""
import json
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd

from ..config import CITIES, PROCESSED, RAW
from ..http import get

API = "https://api.elections.kalshi.com/trade-api/v2"
PACE = 0.6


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
    return pd.to_datetime(event_ticker.split("-")[1], format="%y%b%d")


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
