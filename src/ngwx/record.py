"""Save tomorrow's Kalshi temperature markets with full order-book depth. Reads public data only.

    python -m ngwx.record [output folder]     # default: data/recorded

One row per price level. `side` yes/no is what the resting order wants to buy, so a seller of YES
fills against yes rows, and a buyer of YES pays 1 - price against no rows. A market with an empty
book keeps one row with no side, so "nobody was quoting" differs from "not recorded".
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from .config import CITIES, ROOT
from .http import get
from .sources.kalshi import API, event_date

LOWS = ["KXLOWTNYC", "KXLOWTCHI", "KXLOWTMIA", "KXLOWTAUS", "KXLOWTDEN", "KXLOWTPHIL", "KXLOWTLAX"]
FIELDS = ["strike_type", "floor_strike", "cap_strike"]


def level_rows(market: dict, book: dict) -> list[dict]:
    base = {"ticker": market["ticker"], **{k: market.get(k) for k in FIELDS}}
    rows = [{**base, "side": side, "price": float(p), "contracts": float(n)}
            for side in ("yes", "no") for p, n in book.get(f"{side}_dollars") or []]
    return rows or [{**base, "side": None, "price": None, "contracts": None}]


def record_series(series: str, day: pd.Timestamp) -> list[dict]:
    body = json.loads(get(f"{API}/markets", None, 0.5, {"series_ticker": series, "status": "open", "limit": 200}))
    markets = {m["ticker"]: m for m in body["markets"] if event_date(m["event_ticker"]) == day}
    if not markets:
        raise RuntimeError(f"no open markets for {day.date()}")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    books = json.loads(get(f"{API}/markets/orderbooks", None, 0.5, [("tickers", t) for t in markets]))["orderbooks"]
    got = {b["ticker"]: b["orderbook_fp"] for b in books}
    missing = set(markets) - set(got)
    if missing:
        raise RuntimeError(f"no order book returned for {sorted(missing)}")
    return [{"recorded_at": now, "series": series, "date": day.date(), **r}
            for t, m in markets.items() for r in level_rows(m, got[t])]


def tomorrow(now: datetime) -> pd.Timestamp:
    """Tomorrow in New York, so a run delayed past midnight UTC still records the right day."""
    return pd.Timestamp(now.astimezone(ZoneInfo("America/New_York")).date() + timedelta(days=1))


def main(folder: Path) -> int:
    start = datetime.now(timezone.utc)
    day = tomorrow(start)
    rows, failed = [], []
    for series in [*CITIES, *LOWS]:
        try:
            rows += record_series(series, day)
        except Exception as e:                       # keep the other cities, report this one
            failed.append(f"{series}: {e}")
    if rows:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{day.date()}_{start:%H%M}Z.csv.gz"
        df = pd.DataFrame(rows)
        df.to_csv(path, index=False)
        print(f"saved {path}: {df['series'].nunique()} of {len(CITIES) + len(LOWS)} series, "
              f"{df['ticker'].nunique()} markets, {len(df)} price levels")
    for f in failed:
        print("FAILED", f)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "data" / "recorded"))
