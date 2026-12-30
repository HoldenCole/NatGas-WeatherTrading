"""Regular: hold natgas for several days after a large forecast revision."""
import numpy as np
import pandas as pd

from .backtest import MNG_COST, MNG_MULT, UNG_COST, size_position
from .config import CAPITAL, RISK_PER_TRADE

BORROW = 0.04          # assumed yearly cost of shorting UNG


def regular_trades(f: pd.DataFrame, threshold: float, hold: int, direction: int, storage_filter: bool) -> pd.DataFrame:
    """direction +1 follows the revision, -1 fades it. With the storage filter, longs need
    storage below its five-year average and shorts need it above. One position at a time."""
    rows, i, idx = [], 0, f.index
    while i < len(f) - hold:
        r = f.iloc[i]
        if not np.isfinite([r["rev_z"], r["vol"], r["ng"]]).all() or abs(r["rev_z"]) < threshold:
            i += 1
            continue
        side = int(np.sign(r["rev_z"])) * direction
        if storage_filter and not (side * r["surplus"] < 0):
            i += 1
            continue
        unit, n = size_position(RISK_PER_TRADE["regular"], r["ng"], r["ung"], r["vol"], hold, CAPITAL["regular"])
        ret = f["ung"].iloc[i + hold] / r["ung"] - 1
        if unit == "MNG":
            notional, cost = n * MNG_MULT * r["ng"], n * MNG_COST
        else:
            notional = n * r["ung"]
            cost = 2 * UNG_COST * notional + (BORROW * hold / 252 * notional if side < 0 else 0) + 2.0
        rows.append({"entry": idx[i], "exit": idx[i + hold], "unit": unit, "side": side, "units": n,
                     "notional": notional, "ret": side * ret, "pnl": side * ret * notional - cost})
        i += hold
    return pd.DataFrame(rows, columns=["entry", "exit", "unit", "side", "units", "notional", "ret", "pnl"])


def decay_trades(f: pd.DataFrame, hold: int, storage_filter: bool, skip_winter: bool) -> pd.DataFrame:
    """Short UNG in `hold`-day blocks to collect its futures-roll cost."""
    rows, i, idx = [], 0, f.index
    ung, vol, sur = (f[c].to_numpy() for c in ("ung", "vol", "surplus"))
    while i < len(f) - hold:
        if (not np.isfinite(vol[i]) or (storage_filter and not sur[i] > 0)
                or (skip_winter and idx[i].month in (11, 12, 1, 2))):
            i += 1
            continue
        move = 2 * vol[i] * np.sqrt(hold)
        notional = min(RISK_PER_TRADE["regular"] / move, CAPITAL["regular"])
        cost = 2 * UNG_COST * notional + BORROW * hold / 252 * notional + 2.0
        ret = 1 - ung[i + hold] / ung[i]
        rows.append({"entry": idx[i], "exit": idx[i + hold], "unit": "UNG", "side": -1, "units": notional / ung[i],
                     "notional": notional, "ret": ret, "pnl": ret * notional - cost})
        i += hold
    return pd.DataFrame(rows, columns=["entry", "exit", "unit", "side", "units", "notional", "ret", "pnl"])


def open_trades(f: pd.DataFrame, threshold: float, direction: int) -> pd.DataFrame:
    """Buy or short UNG at the open on the overnight forecast change, out at the same day's close."""
    d = f[(f["night_z"].abs() >= threshold) & f["vol"].notna()]
    side = np.sign(d["night_z"]) * direction
    notional = (RISK_PER_TRADE["regular"] / (2 * d["vol"])).clip(upper=CAPITAL["regular"])
    ret = side * (d["ung"] / d["open"] - 1)
    return pd.DataFrame({"entry": d.index, "exit": d.index, "unit": "UNG", "side": side.values,
                         "units": (notional / d["open"]).values, "notional": notional.values, "ret": ret.values,
                         "pnl": (ret * notional - 2 * UNG_COST * notional - 2.0).values})
