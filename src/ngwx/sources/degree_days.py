"""NOAA CPC observed degree days, weighted for gas-heated homes (HDD) and population (CDD)."""
import pandas as pd

from ..config import PROCESSED, RAW
from ..http import get

BASE = "https://ftp.cpc.ncep.noaa.gov/htdocs/degree_days/weighted/daily_data"


def parse(text: str) -> pd.Series:
    lines = [l for l in text.splitlines() if "|" in l]
    days = lines[0].split("|")[1:]
    conus = next(l for l in lines if l.startswith("CONUS")).split("|")[1:]
    s = pd.Series(pd.to_numeric(conus, errors="coerce"), index=pd.to_datetime(days, format="%Y%m%d"))
    return s[s >= 0]


def build(first: int = 2010, last: int = 2026) -> pd.DataFrame:
    parts = {}
    for name, file in (("hdd", "UtilityGas.Heating.txt"), ("cdd", "Population.Cooling.txt")):
        parts[name] = pd.concat([
            parse(get(f"{BASE}/{y}/{file}", RAW / "cpc" / f"{y}_{file}", 0.3).decode()) for y in range(first, last + 1)])
    out = pd.DataFrame(parts).sort_index()
    out.index.name = "date"
    out.to_csv(PROCESSED / "degree_days.csv", float_format="%.6g")
    return out
