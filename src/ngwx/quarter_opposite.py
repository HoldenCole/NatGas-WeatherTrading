"""The opposite of the losing 15-minute strategies on past data (Revision 3d).  python -m ngwx.quarter_opposite"""
import json

import pandas as pd

from .quarter import load_quarters, opposite
from .quarter_eval import REPORTS, RULES, SPAN, split, summary


def main() -> None:
    df, out = load_quarters(*SPAN), {}
    live = json.loads((REPORTS / "live_strategies.json").read_text())
    for name, f in live.items():
        if not f.get("opposite"):
            continue
        p = {k: v for k, v in f["params"].items() if k != "exits"}
        first = RULES[f["rule"]](df, **p)
        other = opposite(first, df, p.get("minute", 1))
        dated = other.assign(close=other["exit"])
        parts = {"tuning_days": split(dated, False), "later_days": split(dated, True)}
        s = {"all": summary(other), **{k: summary(t) for k, t in parts.items()}, "original_all": summary(first)}
        s["passes"] = s["all"]["t"] >= 2.24 and s["tuning_days"]["pnl"] > 0 and s["later_days"]["pnl"] > 0
        out[name] = s
        print("\n" + name, "passes" if s["passes"] else "fails")
        print(pd.DataFrame({k: v for k, v in s.items() if k != "passes"}).T.to_string())
        both = first.merge(other, on="ticker", suffixes=("", "_o"))
        print("cost of buying both sides, cents a pair:", round(100 * (both["cost"] + both["cost_o"] - 1).mean(), 2), "plus fees")
    (REPORTS / "results_opposite.json").write_text(json.dumps(out, indent=2, default=float) + "\n")


if __name__ == "__main__":
    main()
