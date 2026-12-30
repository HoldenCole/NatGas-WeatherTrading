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
