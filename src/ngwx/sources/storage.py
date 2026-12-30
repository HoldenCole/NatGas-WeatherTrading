"""EIA weekly storage, stamped with the day it was published."""
import io

import pandas as pd

from ..config import PROCESSED, RAW
from ..http import get


def add_features(s: pd.Series) -> pd.DataFrame:
    """s: Lower-48 working gas (Bcf) indexed by week-ending Friday."""
    df = pd.DataFrame({"bcf": s.astype(float)})
    df["change"] = df["bcf"].diff()
    # Same week in the five previous years: 52 weeks per year keeps weekdays aligned.
    df["avg5"] = sum(df["bcf"].shift(52 * k) for k in range(1, 6)) / 5
    df["avg5_change"] = sum(df["change"].shift(52 * k) for k in range(1, 6)) / 5
    df["surplus_pct"] = df["bcf"] / df["avg5"] - 1
    # Published the following Thursday 10:30 ET; Friday is assumed so holiday delays never leak.
    df["release"] = df.index + pd.Timedelta(days=7)
    return df


def build() -> pd.DataFrame:
    raw = get("https://ir.eia.gov/ngs/ngshistory.xls", RAW / "storage" / "ngshistory.xls")
    d = pd.read_excel(io.BytesIO(raw), sheet_name="html_report_history", header=None, engine="calamine")
    week = pd.to_datetime(d[0], errors="coerce", format="mixed")
    s = pd.Series(pd.to_numeric(d.loc[week.notna(), 9]).values, index=week[week.notna()])
    out = add_features(s.sort_index())
    out.index.name = "week_ending"
    out.to_csv(PROCESSED / "storage.csv", float_format="%.6g")
    return out
