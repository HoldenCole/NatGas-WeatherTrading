"""Live PAPER trading of the frozen 15-minute rules. Reads public prices only; it has no way to place an order.

    python -m ngwx.quarter_live run <minutes>     # 0 runs until stopped; writes each decision down before its outcome is known
    python -m ngwx.quarter_live score             # settles the ledger against Kalshi's published results
    python -m ngwx.quarter_live publish           # writes SCORE.md, commits and pushes it; `run 0` does this hourly

Fills are limited to the contracts actually on offer at the asking price when the decision is made.
"""
import json
import shutil
import subprocess
import sys
import time

import pandas as pd

from .config import ROOT
from .quarter import API, SERIES
from .quarter import fee, with_exit
from .quarter_eval import REPORTS, RULES, daily_limit, summary

LIVE = ROOT / "data" / "live"            # working files, git-ignored
PAPER = ROOT / "data" / "paper"          # what is committed
SCORE = ROOT / "SCORE.md"
ACCOUNT = 10_000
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
        out.append(t.assign(rule=name, minute=minute, wanted=t["contracts"], offered=offered // 1, contracts=t["contracts"].clip(upper=offered // 1)))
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


def restore() -> None:
    """On a fresh machine, carry on from the last committed ledger."""
    LIVE.mkdir(parents=True, exist_ok=True)
    if not (LIVE / "ledger.csv").exists() and (PAPER / "ledger.csv").exists():
        shutil.copy(PAPER / "ledger.csv", LIVE)


def run(minutes: float) -> None:
    restore()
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
            if now.minute == 0 and not minutes:
                subprocess.Popen([sys.executable, "-m", "ngwx.quarter_live", "publish"])      # never delays trading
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


def by_size(t: pd.DataFrame) -> pd.DataFrame:
    """The same settled bets at bigger sizes, buying only what was on offer at the asking price. No daily limit."""
    won = (t["side"] == t["result"]).astype(int)
    rows = []
    for size in SIZES:
        n = (size / t["cost"] // 1).clip(upper=t["offered"])
        rows.append({"bet": size, "fully_filled": round((t["offered"] >= size / t["cost"] // 1).mean(), 2),
                     "average_filled": round((n * t["cost"]).mean()), "profit": round((n * (won - t["cost"]) - fee(n, t["cost"])).sum(), 2)})
    return pd.DataFrame(rows)


def outcomes(tickers: list[str]) -> dict[str, str]:
    """Published results, asking Kalshi only for contracts not already known."""
    path = LIVE / "results.json"
    known = json.loads(path.read_text()) if path.exists() else {}
    ask = [t for t in tickers if t not in known]
    for i in range(0, len(ask), 100):
        body = fetch("markets?limit=100&tickers=" + ",".join(ask[i:i + 100]), 60)
        known |= {m["ticker"]: m["result"] for m in (body or {}).get("markets", []) if m.get("result") in ("yes", "no")}
    path.write_text(json.dumps(known))
    return known


def settle() -> tuple[pd.DataFrame, pd.DataFrame]:
    """(every paper order, the settled and filled ones with profit after the daily limit)."""
    frozen = json.loads((REPORTS / "frozen_quarter.json").read_text())
    led = pd.read_csv(LIVE / "ledger.csv", parse_dates=["entry", "exit", "seen"])
    led = led.drop_duplicates(["rule", "ticker"]).reset_index(drop=True)      # two runs at once must not count twice
    led["result"] = led["ticker"].map(outcomes(sorted(led["ticker"].unique())))
    done = led[led["result"].notna() & (led["contracts"] > 0)].copy()
    done["pnl"] = done["contracts"] * ((done["side"] == done["result"]).astype(int) - done["cost"]) - fee(done["contracts"], done["cost"])
    parts = []
    for name, t in done.groupby("rule"):
        plan = frozen[name]["params"]["exits"]
        t = t.reset_index(drop=True)
        parts.append(daily_limit(t.assign(sold=15) if plan == "hold" else with_exit(t, wide_quotes(), plan)))
    return led, pd.concat(parts) if parts else done.assign(sold=15)


def score() -> pd.DataFrame:
    led, done = settle()
    for name, t in done.groupby("rule"):
        w = led[led["rule"] == name]
        print(f"{name}: {len(t)} settled bets, {(t['pnl'] < 0).sum()} lost, profit ${t['pnl'].sum():.2f}, "
              f"score {summary(t)['t']}; {(w['contracts'] >= w['wanted']).mean():.0%} of {len(w)} orders fully filled, "
              f"${(w['contracts'] * w['cost']).sum():,.0f} of ${(w['wanted'] * w['cost']).sum():,.0f} wanted")
    fav = done[done["rule"] == "favourite"]
    if len(fav):
        print("favourite at bigger sizes, only what was on offer:\n" + by_size(fav).to_string(index=False))
    done.to_csv(LIVE / "settled.csv", index=False)
    return done


NAMES = {"favourite": "Favourites", "oil_to_crypto": "Oil to crypto", "leader": "Followers", "carry_over": "Carry-over", "ties": "Ties"}


def hours_watched(now: pd.Timestamp) -> float:
    """Hours of the last 24 in which prices were read, at 14 readings to each 15 minutes."""
    files = [LIVE / f"quotes_{d:%Y-%m-%d}.csv" for d in (now - pd.Timedelta(days=1), now)]
    seen = [pd.read_csv(f, usecols=["close", "minute", "seen"], parse_dates=["seen"]) for f in files if f.exists()]
    if not seen:
        return 0.0
    q = pd.concat(seen)
    return len(q[q["seen"] > now - pd.Timedelta(days=1)].drop_duplicates(["close", "minute"])) / 56


def render(led: pd.DataFrame, done: pd.DataFrame, now: pd.Timestamp, hours: float = 0.0) -> str:
    money = lambda x: f"{'-' if x < 0 else '+'}${abs(x):,.2f}"
    fav, all_fav = done[done["rule"] == "favourite"].sort_values("exit"), led[led["rule"] == "favourite"]
    profit, lost = fav["pnl"].sum(), int((fav["pnl"] < 0).sum())
    today = fav.loc[fav["exit"] > now.floor("D"), "pnl"].sum()
    even = (1 - fav["cost"] - 0.07 * fav["cost"] * (1 - fav["cost"])).sum()
    waiting = int((all_fav["result"].isna() & (all_fav["contracts"] > 0)).sum())
    out = [f"# Paper portfolio: ${ACCOUNT + profit:,.2f}", "",
           f"Updated {now:%d %B %Y %H:%M} UTC. Paper money only; no real orders. Started at ${ACCOUNT:,}.", "",
           "| Favourites, $100 bets | |", "|---|---|", f"| Profit so far | {money(profit)} |", f"| Today (UTC) | {money(today)} |",
           f"| Bets settled | {len(fav)} |", f"| Bets lost | {lost} |", f"| Losses that would break even | {even:.1f} |",
           f"| Waiting for a result | {waiting} |", f"| Filled in full | {(all_fav['contracts'] >= all_fav['wanted']).mean():.0%} |",
           f"| Hours watched in the last 24 | {hours:.1f} |", ""]
    if len(fav) < 200:
        out += [f"Too early to judge: {len(fav)} of 200 bets.", ""]
    out += ["## The same bets at bigger sizes", "Only what was really on offer.", "", "| Bet | Filled in full | Average filled | Profit |", "|---|---|---|---|"]
    out += [f"| ${r.bet:,} | {r.fully_filled:.0%} | ${r.average_filled:,.0f} | {money(r.profit)} |" for r in by_size(fav).itertuples()] if len(fav) else []
    out += ["", "## Other ideas, for comparison", "| Idea | Bets | Lost | Profit |", "|---|---|---|---|"]
    for name in list(NAMES)[1:]:
        t = done[done["rule"] == name]
        out.append(f"| {NAMES[name]} | {len(t)} | {(t['pnl'] < 0).sum()} | {money(t['pnl'].sum())} |")
    out += ["", "## Last 15 favourites bets", "| Closed (UTC) | Market | Side | Price | Bet | Result |", "|---|---|---|---|---|---|"]
    out += [f"| {r.exit:%d %b %H:%M} | {r.asset} | {r.side} | {100 * r.cost:.1f}c | ${r.contracts * r.cost:,.0f} | {money(r.pnl)} |"
            for r in fav.iloc[::-1].head(15).itertuples()]
    return "\n".join(out) + "\n"


def publish() -> None:
    """Write the score and save it with the ledger. Finished days of quotes are saved compressed, once."""
    led, done = settle()
    now = pd.Timestamp.now("UTC")
    done.to_csv(LIVE / "settled.csv", index=False)
    SCORE.write_text(render(led, done, now, hours_watched(now)))
    PAPER.mkdir(parents=True, exist_ok=True)
    for f in ("ledger.csv", "settled.csv"):
        shutil.copy(LIVE / f, PAPER)
    for f in LIVE.glob("quotes_*.csv"):
        if f.stem[7:] < f"{now:%Y-%m-%d}" and not (PAPER / f"{f.name}.gz").exists():
            pd.read_csv(f).to_csv(PAPER / f"{f.name}.gz", index=False)
    git = lambda *a: subprocess.run(["git", "-C", str(ROOT), *a], capture_output=True, text=True)
    git("add", "SCORE.md", "data/paper")
    credit = git("log", "-1", "--grep=^Co-Authored-By:", "--format=%(trailers)").stdout.strip()      # same credit lines as before
    message = f"Paper score {now:%Y-%m-%d %H:%M} UTC\n\n{credit}"
    git("commit", "-m", message, "--", "SCORE.md", "data/paper")
    push = git("push", "origin", "HEAD")
    print("published" if push.returncode == 0 else f"push failed: {push.stderr[-200:]}", flush=True)


if __name__ == "__main__":
    run(float(sys.argv[2])) if sys.argv[1] == "run" else {"score": score, "publish": publish}[sys.argv[1]]()
