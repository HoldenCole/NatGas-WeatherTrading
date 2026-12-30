"""High risk: UNG option spreads, premium is the most that can be lost.

Historical option prices are not freely available. Premiums are Black-Scholes values using
recent realised volatility times a markup, so these results are the least reliable here.
"""
import math

import numpy as np
import pandas as pd
from scipy.stats import norm

from .config import RISK_PER_TRADE

IV_MARKUP = 1.20       # options usually cost more than recent volatility implies
SLIPPAGE = 0.08        # fraction of spread value lost to the bid/ask, each way
COMMISSION = 2.60      # per spread, round trip (four legs)
SHARE = 10.0           # typical UNG share price, used to turn percentages into dollars
WIDTH = 0.15
DAYS = 45              # calendar days to expiry at entry


def option(kind: int, s: float, k: float, t: float, vol: float) -> float:
    """Black-Scholes, zero rates. kind +1 call, -1 put."""
    if t <= 0 or vol <= 0:
        return max(kind * (s - k), 0.0)
    d1 = (math.log(s / k) + vol * vol * t / 2) / (vol * math.sqrt(t))
    return kind * (s * norm.cdf(kind * d1) - k * norm.cdf(kind * (d1 - vol * math.sqrt(t))))


def spread_value(kind: int, s: float, t: float, vol: float, width: float = WIDTH) -> float:
    """Buy at the money (strike 1), sell `width` further out."""
    return option(kind, s, 1.0, t, vol) - option(kind, s, 1 + kind * width, t, vol)


def spread_trade(kind: int, move: float, days_held: int, vol_in: float, vol_out: float) -> tuple[int, float]:
    """(number of spreads, P&L). vols are annualised realised volatilities."""
    paid = spread_value(kind, 1.0, DAYS / 365, vol_in * IV_MARKUP) * (1 + SLIPPAGE) * SHARE * 100
    n = int(RISK_PER_TRADE["highrisk"] // (paid + COMMISSION))
    got = spread_value(kind, 1 + move, (DAYS - days_held) / 365, vol_out * IV_MARKUP) * (1 - SLIPPAGE) * SHARE * 100
    return n, n * (got - paid - COMMISSION)


def highrisk_trades(f: pd.DataFrame, signal: pd.Series, threshold: float, hold: int, direction: int) -> pd.DataFrame:
    """signal is in standard units and known by the close of its date; one position at a time."""
    rows, i, idx = [], 0, f.index
    s = signal.reindex(idx)
    while i < len(f) - hold:
        x, v0, v1 = s.iloc[i], f["vol"].iloc[i], f["vol"].iloc[i + hold]
        if not np.isfinite([x, v0, v1]).all() or x * direction == 0 or abs(x) < threshold:
            i += 1
            continue
        kind = int(np.sign(x)) * direction
        held = (idx[i + hold] - idx[i]).days
        move = f["ung"].iloc[i + hold] / f["ung"].iloc[i] - 1
        n, pnl = spread_trade(kind, move, held, v0 * math.sqrt(252), v1 * math.sqrt(252))
        if n:
            rows.append({"entry": idx[i], "exit": idx[i + hold], "kind": kind, "spreads": n, "move": move, "pnl": pnl})
        i += hold
    return pd.DataFrame(rows, columns=["entry", "exit", "kind", "spreads", "move", "pnl"])
