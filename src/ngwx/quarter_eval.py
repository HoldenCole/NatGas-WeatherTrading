"""Tune the 15-minute ideas up to 17 December, freeze, then score 18-30 December once.

    python -m ngwx.quarter_eval tune | holdout <names> | links
"""
import itertools
import json
import sys

import numpy as np
import pandas as pd

from .config import ROOT
from .quarter import EXITS, SERIES, carry_over, favourite, leader, load_quarters, oil_to_crypto, ties, with_exit

REPORTS = ROOT / "reports"
SPAN = ("2026-11-26", "2026-12-30")
HOLDOUT = pd.Timestamp("2026-12-18", tz="UTC")
MIN_TRADES = 200
IDEAS = 5
RULES = {"favourite": favourite, "carry_over": carry_over, "leader": leader, "ties": ties, "oil_to_crypto": oil_to_crypto}
GRIDS = {
    "favourite": [dict(minute=m, level=v, side=s) for m, v, s in itertools.product([5, 10, 13], [0.80, 0.90, 0.95], ["favourite", "longshot"])],
    "carry_over": [dict(threshold=t, direction=d) for t, d in itertools.product([0, 1, 2], [1, -1])],
    "leader": [dict(minute=m, gap=g, direction=d) for m, g, d in itertools.product([3, 7, 11], [0.10, 0.20, 0.30], [1, -1])],
    "oil_to_crypto": [dict(threshold=t) for t in (0, 1, 2)],
    "ties": [dict(minute=m, width=w) for m, w in itertools.product([1, 5, 13], [0.10, 0.20])],
}
GRIDS = {name: [{**p, "exits": e} for p in g for e in EXITS] for name, g in GRIDS.items()}
DAILY_LIMIT = 300.0


def trades(name: str, df: pd.DataFrame, p: dict, delay: int = 0) -> pd.DataFrame:
    p = dict(p)
    plan = p.pop("exits")
    return with_exit(RULES[name](df, **p, delay=delay), df, plan)


def daily_limit(t: pd.DataFrame) -> pd.DataFrame:
    """Drop trades entered after that UTC day's settled or sold trades have lost the daily limit."""
    ended = t["exit"] - pd.to_timedelta(15 - t["sold"], unit="min")
    keep = pd.Series(True, index=t.index)
    for _, g in t.groupby(t["entry"].dt.floor("D")):
        for now, slot in g.sort_values("entry").groupby("entry"):
            before = g.index[(ended[g.index] <= now) & keep[g.index]]
            if t.loc[before, "pnl"].sum() <= -DAILY_LIMIT:
                keep[g.index[g["entry"] >= now]] = False
                break
    return t[keep]


def split(df: pd.DataFrame, held_back: bool) -> pd.DataFrame:
    return df[df["close"] > HOLDOUT] if held_back else df[df["close"] <= HOLDOUT]


def slot_t(slots: np.ndarray) -> float:
    return float(slots.mean() / slots.std(ddof=1) * np.sqrt(len(slots))) if len(slots) > 1 else np.nan


def summary(t: pd.DataFrame) -> dict:
    slots = t.groupby("exit")["pnl"].sum()
    daily = t.groupby(t["exit"].dt.floor("D"))["pnl"].sum()
    return {"trades": len(t), "slots": len(slots), "pnl": round(t["pnl"].sum(), 2), "cents_per_contract": round(100 * t["pnl"].sum() / t["contracts"].sum(), 3),
            "win": round((t["pnl"] > 0).mean(), 3), "t": round(slot_t(slots.to_numpy()), 2), "days_up": f"{(daily > 0).sum()}/{len(daily)}"}


def luck(sets: list[pd.DataFrame], observed: float, runs: int = 1000) -> float:
    """How often the best version does as well when each 15-minute slot's sign is a coin flip shared by all versions."""
    table = pd.concat([t.groupby("exit")["pnl"].sum() for t in sets], axis=1).to_numpy()
    n = (~np.isnan(table)).sum(0)
    x = np.nan_to_num(table)
    total_sq = (x ** 2).sum(0)
    signs = np.random.default_rng(1).choice([-1.0, 1.0], size=(runs, len(x)))
    mean = signs @ x / n
    sd = np.sqrt((total_sq - n * mean ** 2) / (n - 1))
    return float(((mean / sd * np.sqrt(n)).max(1) >= observed).sum() + 1) / (runs + 1)


def tune(names) -> None:
    df = split(load_quarters(*SPAN), False)
    path = REPORTS / "frozen_quarter.json"
    frozen = json.loads(path.read_text()) if path.exists() else {}
    for name in names:
        sets = [trades(name, df, p) for p in GRIDS[name]]
        g = pd.DataFrame([{**p, **summary(t)} for p, t in zip(GRIDS[name], sets) if len(t) >= MIN_TRADES])
        keep = [(p, t) for p, t in zip(GRIDS[name], sets) if len(t) >= MIN_TRADES]
        g.to_csv(REPORTS / f"tuning_quarter_{name}.csv", index=False)
        p, t = keep[int(g["t"].idxmax())]
        frozen[name] = {"params": p, "tuning": summary(t), "luck": round(luck([k[1] for k in keep], summary(t)["t"]), 4),
                        "one_minute_late": summary(trades(name, df, p, 1))}
        print(f"\n{name}: {frozen[name]}\n{g.sort_values('t', ascending=False).head(12).to_string(index=False)}", flush=True)
    path.write_text(json.dumps(frozen, indent=2, default=float) + "\n")


def holdout(names) -> None:
    frozen = json.loads((REPORTS / "frozen_quarter.json").read_text())
    df = split(load_quarters(*SPAN), True)
    path = REPORTS / "results_quarter.json"
    results = json.loads(path.read_text()) if path.exists() else {}
    for name in names:
        fz = frozen[name]
        s = summary(daily_limit(trades(name, df, fz["params"])))
        ok = fz["tuning"]["t"] >= 2 and fz["luck"] <= 0.10 / IDEAS and s["pnl"] > 0 and s["t"] >= 1
        results[name] = {**fz, "holdout": s, "holdout_no_daily_limit": summary(trades(name, df, fz["params"])), "holdout_one_minute_late": summary(daily_limit(trades(name, df, fz["params"], 1))),
                         "verdict": "live paper trade" if ok else "drop"}
        print(name, json.dumps(results[name], default=float))
    path.write_text(json.dumps(results, indent=2, default=float) + "\n")


def links() -> None:
    """How the markets move together, tuning days only: same 15 minutes, and one market's move against the next."""
    df = split(load_quarters(*SPAN), False)
    w = df.pivot(index="close", columns="asset", values="change")[SERIES]
    w = w.asfreq("15min")
    now = w.corr(method="spearman", min_periods=300)
    after = pd.DataFrame({b: {a: w[a].shift(1).corr(w[b], method="spearman", min_periods=300) for a in SERIES} for b in SERIES})
    now.round(3).to_csv(REPORTS / "links_same.csv")
    after.round(3).to_csv(REPORTS / "links_next.csv")
    print("same 15 minutes\n", now.round(2).to_string(), "\nrow's move against column's NEXT move\n", after.round(2).to_string())
    print(df.groupby("asset").agg(contracts=("won", "size"), yes=("won", "mean"), ties=("change", lambda s: (s == 0).mean()),
                                  usual_move_pct=("change", lambda s: 100 * s.abs().mean()),
                                  gap_c=("ask1", lambda s: 100 * (s - df.loc[s.index, "bid1"]).median()), volume=("volume", "median")).reindex(SERIES).round(3).to_string())


if __name__ == "__main__":
    if sys.argv[1] == "links":
        links()
    else:
        {"tune": tune, "holdout": holdout}[sys.argv[1]](sys.argv[2:] or list(RULES))
