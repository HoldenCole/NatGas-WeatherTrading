"""Live PAPER trading of the frozen 15-minute rules. Reads public prices only; it has no way to place an order.

    python -m ngwx.quarter_live run <minutes>     # 0 runs until stopped; writes each decision down before its outcome is known
    python -m ngwx.quarter_live score             # settles the ledger against Kalshi's published results

Fills are limited to the contracts actually on offer at the asking price when the decision is made.
"""
import json
import subprocess
import sys
import time

import pandas as pd

from .config import ROOT
from .quarter import API, SERIES
from .quarter import fee, with_exit
from .quarter_eval import REPORTS, RULES, daily_limit, summary

LIVE = ROOT / "data" / "paper"
SIDE_COLS = ["yes_bid_dollars", "yes_ask_dollars", "yes_bid_size_fp", "yes_ask_size_fp"]


def fetch(path: str, tries: int = 12):
    for _ in range(tries):
        r = subprocess.run(["curl", "-s", "-m", "8", f"{API}/{path}"], capture_output=True, text=True).stdout
        try:
            body = json.loads(r)
        except ValueError:
            body = {"error": r[:80]}
        if "error" not in body:
            return body
        time.sleep(0.7)
    return None


def ticker_for(asset: str, close: pd.Timestamp) -> str:
    """Kalshi names contracts by their New York closing time."""
    return f"KX{asset}15M-{close.tz_convert('America/New_York').strftime('%y%b%d%H%M').upper()}-{close.minute:02d}"


def snapshot(close: pd.Timestamp) -> pd.DataFrame | None:
    body = fetch("markets?limit=100&tickers=" + ",".join(ticker_for(a, close) for a in SERIES))
    if not body or not body.get("markets"):
        return None
    now = pd.Timestamp.now("UTC")
    rows = []
    for m in body["markets"]:
        bid, ask, bid_n, ask_n = (float(m.get(c) or 0) for c in SIDE_COLS)
        rows.append({"asset": m["ticker"][2:].split("15M-")[0], "ticker": m["ticker"], "close": close, "seen": now,
                     "strike": m.get("floor_strike"), "bid": bid, "ask": ask, "bid_size": bid_n, "ask_size": ask_n, "won": 0})
    return pd.DataFrame(rows)


def decide(snap: pd.DataFrame, minute: int, frozen: dict) -> pd.DataFrame:
    """Paper orders of every rule that acts at this minute. `pnl` is unknown now and dropped."""
    d = snap.rename(columns={"bid": f"bid{minute}", "ask": f"ask{minute}"})
    out = []
    for name, f in frozen.items():
        p = {k: v for k, v in f["params"].items() if k != "exits"}
        if p.get("minute", 1) != minute:
            continue
        t = RULES[name](d, **p).drop(columns=["pnl"]).merge(snap[["ticker", "seen", "bid_size", "ask_size"]], on="ticker")
        offered = t["ask_size"].where(t["side"] == "yes", t["bid_size"])
        out.append(t.assign(rule=name, minute=minute, wanted=t["contracts"], contracts=t["contracts"].clip(upper=offered // 1)))
    return pd.concat(out).drop(columns=["bid_size", "ask_size"]) if out else pd.DataFrame()


def previous_moves(done: pd.DataFrame | None, usual: dict, snap: pd.DataFrame) -> pd.Series:
    """The last contract's move in usual moves: its strike against the new strike, which is where it settled."""
    if done is None:
        return pd.Series(float("nan"), index=snap.index)
    last = done.set_index("asset")["strike"].astype(float)
    move = snap["strike"].astype(float) / snap["asset"].map(last) - 1
    return move / snap["asset"].map(usual)


def append(df: pd.DataFrame, name: str) -> None:
    LIVE.mkdir(parents=True, exist_ok=True)
    path = LIVE / name
    df.to_csv(path, mode="a", header=not path.exists(), index=False)


def run(minutes: float) -> None:
    frozen = json.loads((REPORTS / "frozen_quarter.json").read_text())
    usual = json.loads((REPORTS / "usual_moves.json").read_text())
    stop, last = time.time() + minutes * 60 if minutes else float("inf"), None
    current = None
    while time.time() < stop:
        time.sleep(60 - time.time() % 60 + 0.2)                       # just after each minute ends
        now = pd.Timestamp.now("UTC").floor("min")
        minute = now.minute % 15
        if minute == 0:
            last, current = current, None
            continue
        close = now.floor("15min") + pd.Timedelta(minutes=15)
        snap = snapshot(close)
        if snap is None:
            print(now, "no data", flush=True)
            continue
        if last is not None and last["close"].iloc[0] != close - pd.Timedelta(minutes=15):
            last = None
        snap["prev_move"] = previous_moves(last, usual, snap)
        current = snap
        append(snap.drop(columns=["won"]).assign(minute=minute), f"quotes_{now:%Y-%m-%d}.csv")
        orders = decide(snap, minute, frozen)
        if len(orders):
            append(orders, "ledger.csv")
        print(now, minute, len(snap), "markets", len(orders), "paper orders", round((snap["seen"].iloc[0] - now).total_seconds(), 1), "s late", flush=True)


def wide_quotes() -> pd.DataFrame:
    """The recorded minute quotes as bid1..ask14, one row per contract."""
    q = pd.concat([pd.read_csv(f) for f in sorted(LIVE.glob("quotes_*.csv"))]).drop_duplicates(["ticker", "minute"])
    w = q.pivot(index="ticker", columns="minute", values=["bid", "ask"])
    w.columns = [f"{side}{m}" for side, m in w.columns]
    return w.reindex(columns=[f"{side}{m}" for side in ("bid", "ask") for m in range(1, 15)]).reset_index()


SIZES = (100, 250, 500, 1000)


def by_size(led: pd.DataFrame, quotes: pd.DataFrame) -> pd.DataFrame:
    """The same settled bets at bigger sizes, buying only what was on offer at the asking price. No daily limit."""
    q = quotes.drop_duplicates(["ticker", "minute"])[["ticker", "minute", "bid_size", "ask_size"]]
    t = led.merge(q, on=["ticker", "minute"])
    offered = t["ask_size"].where(t["side"] == "yes", t["bid_size"]) // 1
    won = (t["side"] == t["result"]).astype(int)
    rows = []
    for size in SIZES:
        n = (size / t["cost"] // 1).clip(upper=offered)
        rows.append({"bet": size, "bets": len(t), "fully_filled": round((offered >= size / t["cost"] // 1).mean(), 2),
                     "average_filled": round((n * t["cost"]).mean()), "profit": round((n * (won - t["cost"]) - fee(n, t["cost"])).sum(), 2)})
    return pd.DataFrame(rows)


def score() -> pd.DataFrame:
    """Entries come from the ledger, exits from the quotes recorded each minute, results from Kalshi."""
    frozen = json.loads((REPORTS / "frozen_quarter.json").read_text())
    led = pd.read_csv(LIVE / "ledger.csv", parse_dates=["entry", "exit", "seen"])
    led = led.drop_duplicates(["rule", "ticker"])                     # two runs at once must not count twice
    results = {}
    tickers = sorted(led["ticker"].unique())
    for i in range(0, len(tickers), 100):
        body = fetch("markets?limit=100&tickers=" + ",".join(tickers[i:i + 100]), 60)
        results |= {m["ticker"]: m["result"] for m in (body or {}).get("markets", []) if m.get("result") in ("yes", "no")}
    led["result"] = led["ticker"].map(results)
    done = led[led["result"].notna() & (led["contracts"] > 0)].copy()
    done["pnl"] = done["contracts"] * ((done["side"] == done["result"]).astype(int) - done["cost"]) - fee(done["contracts"], done["cost"])
    quotes, parts = wide_quotes(), []
    for name, t in done.groupby("rule"):
        t = daily_limit(with_exit(t.reset_index(drop=True), quotes, frozen[name]["params"]["exits"]))
        parts.append(t)
        w = led[led["rule"] == name]
        print(f"{name}: {len(t)} settled bets, {(t['pnl'] < 0).sum()} lost, profit ${t['pnl'].sum():.2f}, "
              f"score {summary(t)['t']}; {(w['contracts'] >= w['wanted']).mean():.0%} of {len(w)} orders fully filled, "
              f"${(w['contracts'] * w['cost']).sum():,.0f} of ${(w['wanted'] * w['cost']).sum():,.0f} wanted")
    print(len(led), "paper orders,", len(done), "settled and filled")
    fav = done[done["rule"] == "favourite"]
    if len(fav):
        raw = pd.concat([pd.read_csv(f) for f in sorted(LIVE.glob("quotes_*.csv"))])
        print("favourite at bigger sizes, only what was on offer:\n" + by_size(fav, raw).to_string(index=False))
    out = pd.concat(parts)
    out.to_csv(LIVE / "settled.csv", index=False)
    return out


if __name__ == "__main__":
    run(float(sys.argv[2])) if sys.argv[1] == "run" else score()
