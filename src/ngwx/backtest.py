"""Shared trade accounting."""
import math

import numpy as np
import pandas as pd

MNG_MULT = 1000        # MMBtu per micro contract
MNG_COST = 5.0         # dollars per contract, round trip: commission plus one tick of slippage each way
UNG_COST = 0.0010      # fraction of notional, each way


def size_position(risk_usd: float, ng_price: float, ung_price: float, daily_vol: float,
                  hold_days: int, capital: float) -> tuple[str, int]:
    """Units whose two-sigma move over the holding period costs at most `risk_usd`.
    Micro futures if one contract fits the budget, otherwise UNG shares (no leverage)."""
    move = 2 * daily_vol * math.sqrt(hold_days)
    contracts = int(risk_usd // (ng_price * MNG_MULT * move))
    if contracts >= 1:
        return "MNG", contracts
    return "UNG", int(min(risk_usd / (ung_price * move), capital / ung_price))


def apply_stop(trades: pd.DataFrame, limit: float) -> pd.DataFrame:
    """Drop every trade opened after realised losses from the starting capital reach `limit`."""
    if trades.empty:
        return trades
    t = trades.sort_values(["exit", "entry"])
    cum = t["pnl"].cumsum()
    hit = t.loc[cum <= -limit, "exit"]
    return trades if hit.empty else trades[trades["entry"] <= hit.iloc[0]]


def summary(trades: pd.DataFrame, capital: float) -> dict:
    """Headline numbers. `t` is the t-statistic of the mean daily P&L (by exit day)."""
    if trades.empty:
        return {"trades": 0, "pnl": 0.0, "return": 0.0, "win": np.nan, "max_dd": 0.0, "sharpe": np.nan, "t": np.nan}
    daily = trades.groupby("exit")["pnl"].sum()
    eq = daily.cumsum()
    dd = float((eq - eq.cummax().clip(lower=0)).min())
    span = pd.bdate_range(trades["entry"].min(), trades["exit"].max())
    full = daily.reindex(span.union(daily.index), fill_value=0.0)
    sd = full.std()
    active_sd = daily.std()
    return {
        "trades": len(trades), "pnl": round(float(trades["pnl"].sum()), 2),
        "return": round(float(trades["pnl"].sum()) / capital, 4),
        "win": round(float((trades["pnl"] > 0).mean()), 3), "max_dd": round(dd, 2),
        "sharpe": round(float(full.mean() / sd * math.sqrt(252)), 2) if sd else np.nan,
        "t": round(float(daily.mean() / active_sd * math.sqrt(len(daily))), 2) if active_sd else np.nan,
    }
