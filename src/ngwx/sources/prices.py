"""Natgas prices. Futures returns are roll-adjusted; UNG is the share-sized instrument."""
import io
import json
from datetime import date

import numpy as np
import pandas as pd
from pandas.tseries.holiday import USFederalHolidayCalendar
from pandas.tseries.offsets import CustomBusinessDay

from ..config import PROCESSED, RAW
from ..http import get

_BDAY = CustomBusinessDay(calendar=USFederalHolidayCalendar())


def ng_expiry(year: int, month: int) -> date:
    """Last trading day of the contract delivering in (year, month): 3 business days before the 1st."""
    return (pd.Timestamp(year, month, 1) - 3 * _BDAY).date()


def roll_adjusted_returns(c1: pd.Series, c2: pd.Series) -> pd.Series:
    """Daily returns of the front contract. The day after an expiry, yesterday's
    second contract is today's front, so that is the correct base price."""
    df = pd.concat({"c1": c1, "c2": c2}, axis=1).dropna()
    expiries = {ng_expiry(y, m) for y in range(df.index[0].year, df.index[-1].year + 2) for m in range(1, 13)}
    prev = df.shift(1)
    prev_date = pd.Series(df.index, index=df.index).shift(1)
    rolled = [
        pd.notna(p) and any(p.date() <= e < d.date() for e in expiries if abs((e - d.date()).days) < 10)
        for p, d in zip(prev_date, df.index)
    ]
    base = np.where(rolled, prev["c2"], prev["c1"])
    return (df["c1"] / base - 1).rename("ng_ret")


def _yahoo(symbol: str) -> pd.DataFrame:
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    body = get(url, RAW / "prices" / f"{symbol}.json", 1.0,
               {"period1": 1262304000, "period2": 1798675200, "interval": "1d", "events": "split"})
    r = json.loads(body)["chart"]["result"][0]
    q = r["indicators"]["quote"][0]
    idx = pd.to_datetime(r["timestamp"], unit="s", utc=True).tz_convert("America/New_York").tz_localize(None).normalize()
    df = pd.DataFrame({k: q[k] for k in ("open", "high", "low", "close", "volume")}, index=idx)
    df = df[~df.index.duplicated(keep="last")].dropna(subset=["close"])
    # A bar dated the day it was downloaded is still trading: drop it.
    fetched = pd.Timestamp(r["meta"]["regularMarketTime"], unit="s", tz="UTC").tz_convert("America/New_York")
    return df[df.index < fetched.tz_localize(None).normalize()]


def _eia(name: str) -> pd.Series:
    raw = get(f"https://www.eia.gov/dnav/ng/hist_xls/{name}.xls", RAW / "prices" / f"{name}.xls")
    d = pd.read_excel(io.BytesIO(raw), sheet_name="Data 1", skiprows=2, engine="calamine").dropna()
    return pd.Series(d.iloc[:, 1].astype(float).values, index=pd.to_datetime(d.iloc[:, 0]))


def build() -> pd.DataFrame:
    ung, ng = _yahoo("UNG"), _yahoo("NG=F")
    out = pd.DataFrame({"ung_open": ung["open"], "ung_close": ung["close"], "ung_high": ung["high"],
                        "ung_low": ung["low"]})
    out["ng_front"] = ng["close"]          # price level only: has roll jumps
    out["hh_spot"] = _eia("RNGWHHDd")
    out["ng_ret"] = roll_adjusted_returns(_eia("RNGC1d"), _eia("RNGC2d"))   # ends 2024-04-05
    out.index.name = "date"
    out.to_csv(PROCESSED / "prices.csv", float_format="%.6g")
    return out
