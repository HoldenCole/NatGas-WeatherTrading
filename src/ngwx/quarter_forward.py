"""Forward test of the frozen Favourite rule on contracts closing 31 December 2026 to 30 January 2027 00:00 UTC.

    python -m ngwx.quarter_forward collect     # saves every finished day not saved yet; shows no results
    python -m ngwx.quarter_forward score       # refuses until all 30 days are saved

Collecting never prints wins, losses or profit, so nobody can be tempted to stop or adjust the test early.
"""
import json
import sys

import numpy as np
import pandas as pd

from .config import ROOT
from .quarter import fetch_table, prepare
from .quarter_eval import REPORTS, daily_limit, summary, trades

FORWARD = ROOT / "data" / "forward"
DAYS = pd.date_range("2026-12-31", "2027-01-29").strftime("%Y-%m-%d").tolist()


def missing(today: pd.Timestamp) -> list[str]:
    """Finished test days without a saved file."""
    return [d for d in DAYS if d < f"{today:%Y-%m-%d}" and not (FORWARD / f"{d}.csv.gz").exists()]


def rule() -> dict:
    return json.loads((REPORTS / "frozen_quarter.json").read_text())["favourite"]["params"]


def collect() -> None:
    FORWARD.mkdir(parents=True, exist_ok=True)
    for day in missing(pd.Timestamp.now("UTC")):
        df = fetch_table(day, day)
        quoted = df["ask5"].notna().mean()
        if df["asset"].nunique() < 9 or quoted < 0.95:
            print(f"FAILED {day}: {df['asset'].nunique()} markets, {quoted:.0%} with quotes; not saved")
            continue
        df.to_csv(FORWARD / f"{day}.csv.gz", index=False)
        print(f"saved {day}: {len(df)} contracts, {df['asset'].nunique()} markets, {len(trades('favourite', prepare(df), rule()))} bets")
    print(f"{sum((FORWARD / f'{d}.csv.gz').exists() for d in DAYS)} of {len(DAYS)} days saved")


def few_losses_chance(t: pd.DataFrame, runs: int = 20000) -> float:
    """Chance of this few losing bets if each price were right, with all bets in one 15 minutes moving as one."""
    slot = t.groupby("exit").ngroup().to_numpy()
    u = np.random.default_rng(1).random((runs, slot.max() + 1))
    return float(((u[:, slot] < 1 - t["cost"].to_numpy()).sum(1) <= (t["pnl"] < 0).sum()).mean())


def score() -> None:
    lost = [d for d in DAYS if not (FORWARD / f"{d}.csv.gz").exists()]
    if lost:
        sys.exit(f"Not scored: {len(lost)} of {len(DAYS)} days are not saved yet, first {lost[0]}")
    df = prepare(pd.concat([pd.read_csv(FORWARD / f"{d}.csv.gz", parse_dates=["close"]) for d in DAYS]))
    t = daily_limit(trades("favourite", df, rule()))
    s = {**summary(t), "losing_bets": int((t["pnl"] < 0).sum()), "few_losses_chance": round(few_losses_chance(t), 4)}
    s["verdict"] = "paper trade at real sizes" if s["pnl"] > 0 and s["t"] >= 2 and s["few_losses_chance"] < 0.05 else "drop"
    (REPORTS / "forward_favourite.json").write_text(json.dumps(s, indent=2, default=float) + "\n")
    print(json.dumps(s, default=float))


if __name__ == "__main__":
    {"collect": collect, "score": score}[sys.argv[1]]()
