"""Trend charts and the numbers quoted next to them.  python -m ngwx.report"""
import json

import matplotlib
import matplotlib.dates
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from .config import KALSHI_HOLDOUT
from .evaluate import REPORTS, gas_features, load, steady_data, storage_nowcast

BLUE, ORANGE, INK, MUTED, GRID = "#257de0", "#f47230", "#191919", "#666666", "#e6e6e6"
plt.rcParams.update({"font.size": 10, "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "xtick.color": MUTED,
                     "ytick.color": MUTED, "text.color": INK, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.grid": True, "axes.grid.axis": "y", "grid.color": GRID, "axes.axisbelow": True,
                     "axes.titlelocation": "left", "axes.titlesize": 12, "axes.titleweight": "bold"})


def save(fig, name):
    fig.tight_layout()
    fig.savefig(REPORTS / f"{name}.png", dpi=170)
    plt.close(fig)


def forecast_reaction(f: pd.DataFrame) -> dict:
    r = np.log(f["ung"]).diff() * 100
    q = pd.qcut(f["rev_z"], 5, labels=False)
    same, nxt = r.groupby(q).mean(), r.shift(-1).groupby(q).mean()
    fig, ax = plt.subplots(figsize=(7, 3.8))
    x = np.arange(5)
    ax.bar(x - 0.19, same, 0.35, color=BLUE, label="Same day")
    ax.bar(x + 0.19, nxt, 0.35, color=ORANGE, label="Next day")
    ax.axhline(0, color=MUTED, lw=0.8)
    ax.set_xticks(x, ["Much less\ndemand", "Less", "Little change", "More", "Much more\ndemand"])
    ax.set_ylabel("Average UNG move (%)")
    ax.set_title("Gas reacts to forecast changes the same day")
    ax.legend(frameon=False, loc="upper left")
    save(fig, "forecast_reaction")
    nd = np.log(f["ung"]).shift(-1) - np.log(f["ung"])
    return {"corr_same_day": round(f["rev_z"].corr(r), 3), "corr_next_day": round(f["rev_z"].corr(nd), 3)}


def volatility(prices: pd.DataFrame) -> dict:
    r = np.log(prices["ung_close"]).diff()
    v = r.groupby(r.index.month).std() * np.sqrt(252) * 100
    fig, ax = plt.subplots(figsize=(7, 3.4))
    ax.bar(range(12), v, 0.62, color=BLUE)
    ax.set_xticks(range(12), "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split())
    ax.set_ylabel("Yearly volatility (%)")
    ax.set_title("Gas is most volatile from November to February")
    save(fig, "volatility_by_month")
    return {"vol_jan": round(v[1]), "vol_aug": round(v[8])}


def storage_chart(storage: pd.DataFrame, observed: pd.DataFrame) -> dict:
    s = storage[storage.index >= "2024-01-01"]
    fig, ax = plt.subplots(figsize=(7, 3.6))
    ax.plot(s.index, s["bcf"], color=BLUE, lw=2, label="Actual")
    ax.plot(s.index, s["avg5"], color=ORANGE, lw=2, label="Five-year average")
    ax.set_ylabel("US gas in storage (Bcf)")
    ax.set_title("Storage against its five-year average", pad=26)
    ax.xaxis.set_major_locator(matplotlib.dates.MonthLocator((1, 7)))
    ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%b %Y"))
    ax.legend(frameon=False, ncol=2, loc="lower left", bbox_to_anchor=(-0.01, 1.0))
    save(fig, "storage")
    n = storage_nowcast(storage, observed)
    base = storage["avg5_change"].reindex(n.index)
    last = storage.iloc[-1]
    return {"nowcast_error_bcf": round((n["actual"] - n["expected"]).abs().mean(), 1),
            "average_error_bcf": round((n["actual"] - base).abs().mean(), 1),
            "latest_week": str(storage.index[-1].date()), "latest_bcf": last["bcf"],
            "latest_surplus": round(last["surplus_pct"], 3)}


def kalshi_reliability(m: pd.DataFrame, name="kalshi_reliability") -> dict:
    """How often buckets came true at each quoted price, against the model's probability."""
    m = m[(m["yes_bid"] > 0) & (m["yes_ask"] < 1)].copy()
    m["mid"] = (m["yes_bid"] + m["yes_ask"]) / 2
    fig, ax = plt.subplots(figsize=(5.4, 4.8))
    ax.plot([0, 1], [0, 1], color=MUTED, lw=1, ls=(0, (4, 3)))
    ax.text(0.80, 0.86, "perfect", color=MUTED, rotation=41, fontsize=9)
    for col, color, label in (("mid", ORANGE, "Kalshi price"), ("p", BLUE, "Forecast model")):
        g = m.groupby(pd.cut(m[col], [0, .05, .1, .2, .3, .4, .5, .7, 1]), observed=True).agg(
            x=(col, "mean"), y=("won", "mean"), n=("won", "size"))
        g = g[g["n"] >= 15]
        ax.plot(g["x"], g["y"], color=color, lw=2, marker="o", ms=7, mec="white", mew=1.5, label=label)
    ax.set(xlabel="Stated probability", ylabel="How often it happened", xlim=(0, 1), ylim=(0, 1))
    ax.set_title("Kalshi prices against outcomes")
    ax.legend(frameon=False)
    save(fig, name)
    return {"markets": len(m), "city_days": int(m.groupby(["station", "date"]).ngroups),
            "brier_market": round(((m["mid"] - m["won"]) ** 2).mean(), 4),
            "brier_model": round(((m["p"] - m["won"]) ** 2).mean(), 4),
            "median_spread": round((m["yes_ask"] - m["yes_bid"]).median(), 3)}


def main():
    REPORTS.mkdir(exist_ok=True)
    storage = load("storage", "week_ending", "release", index="week_ending")
    out = {"forecast": forecast_reaction(gas_features()), "volatility": volatility(load("prices", "date", index="date")),
           "storage": storage_chart(storage, load("degree_days", "date", index="date"))}
    out["kalshi"] = kalshi_reliability(steady_data())
    (REPORTS / "trends.json").write_text(json.dumps(out, indent=2, default=float) + "\n")
    print(json.dumps(out, indent=2, default=float))


if __name__ == "__main__":
    main()
