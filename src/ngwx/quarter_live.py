"""Live PAPER trading of the frozen 15-minute rules. Reads public prices only; it has no way to place an order.

    python -m ngwx.quarter_live run <minutes>     # 0 runs until stopped; writes each decision down before its outcome is known
    python -m ngwx.quarter_live score             # settles the ledger against Kalshi's published results
    python -m ngwx.quarter_live publish           # writes SCORE.md, commits and pushes it; `run 0` does this every 15 minutes

Fills are limited to the contracts actually on offer at the asking price when the decision is made.
"""
import json
import os
import shutil
import subprocess
import sys
import time

import pandas as pd

from .config import ROOT
from .quarter import API, SERIES, STAKE
from .quarter import fee, opposite, with_exit
from .quarter_eval import REPORTS, RULES, daily_limit, summary

LIVE = ROOT / "data" / "live"            # working files, git-ignored
PAPER = ROOT / "data" / "paper"          # what is committed
SCORE = ROOT / "SCORE.md"
HOST = PAPER / "host.txt"                # which machine runs this: cloud, moving, or own computer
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
    return quotes(fetch("markets?limit=100&tickers=" + ",".join(ticker_for(a, close) for a in SERIES)), close)


def quotes(body: dict | None, close: pd.Timestamp) -> pd.DataFrame | None:
    if not body or not body.get("markets"):
        return None
    now = pd.Timestamp.now("UTC")
    rows = []
    for m in body["markets"]:
        bid, ask, bid_n, ask_n = (float(m.get(c) or 0) for c in SIDE_COLS)
        rows.append({"asset": m["ticker"][2:].split("15M-")[0], "ticker": m["ticker"], "close": close, "seen": now,
                     "strike": m.get("floor_strike"), "bid": bid, "ask": ask, "bid_size": bid_n, "ask_size": ask_n, "won": 0})
    return pd.DataFrame(rows)


def strategies() -> dict:
    """The five frozen rules plus the ones added for live paper trading."""
    return json.loads((REPORTS / "frozen_quarter.json").read_text()) | json.loads((REPORTS / "live_strategies.json").read_text())


def retired() -> dict:
    """Strategies that no longer place paper bets, with the day each stopped. Their results are kept."""
    return json.loads((REPORTS / "retired.json").read_text())


def active() -> dict:
    return {k: v for k, v in strategies().items() if k not in retired()}


HOURLY_MINUTE = 20      # a third of the way through the hour


def hourly_pick(asset: str, markets: list[dict], close: pd.Timestamp, seen: pd.Timestamp) -> dict | None:
    """The contract closing at `close` whose favourite is at 95c or more and nearest to it, as a $100 paper order."""
    best = None
    for m in markets:
        bid, ask, bid_n, ask_n = (float(m.get(c) or 0) for c in SIDE_COLS)
        mid = (bid + ask) / 2
        if pd.Timestamp(m["close_time"]) != close or not 0 < bid < ask < 1 or max(mid, 1 - mid) < 0.95:
            continue
        if best is None or max(mid, 1 - mid) < best[0]:
            yes = mid > 0.5
            best = (max(mid, 1 - mid), m["ticker"], "yes" if yes else "no", ask if yes else 1 - bid, (ask_n if yes else bid_n) // 1)
    if best is None:
        return None
    _, ticker, side, cost, offered = best
    wanted = STAKE / cost // 1
    return {"entry": close - pd.Timedelta(minutes=60 - HOURLY_MINUTE), "exit": close, "asset": asset, "ticker": ticker, "side": side,
            "contracts": min(wanted, offered), "cost": cost, "seen": seen, "minute": HOURLY_MINUTE, "wanted": wanted, "offered": offered}


def hourly_orders(now: pd.Timestamp, frozen: dict) -> pd.DataFrame:
    close, rows = now.floor("h") + pd.Timedelta(hours=1), []
    for name, f in frozen.items():
        for asset, series in f.get("series", {}).items():
            body = fetch(f"markets?series_ticker={series}&status=open&limit=1000&max_close_ts={int(close.timestamp())}", 4)
            order = hourly_pick(asset, (body or {}).get("markets", []), close, pd.Timestamp.now("UTC"))
            if order:
                rows.append({**order, "rule": name})
    return pd.DataFrame(rows)


def decide(snap: pd.DataFrame, minute: int, frozen: dict) -> pd.DataFrame:
    """Paper orders of every rule that acts at this minute. `pnl` is unknown now and dropped."""
    d = snap.rename(columns={"bid": f"bid{minute}", "ask": f"ask{minute}"})
    out = []
    for name, f in frozen.items():
        p = {k: v for k, v in f["params"].items() if k != "exits"}
        if "series" in f or p.get("minute", 1) != minute:
            continue
        t = RULES[f.get("rule", name)](d, **p)
        if f.get("opposite"):
            t = opposite(t, d, minute)
        t = t.drop(columns=["pnl"]).merge(snap[["ticker", "seen", "bid_size", "ask_size"]], on="ticker")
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


LEDGER = ["entry", "exit", "asset", "ticker", "side", "contracts", "cost", "seen", "rule", "minute", "wanted", "offered"]


def append(df: pd.DataFrame, name: str) -> None:
    LIVE.mkdir(parents=True, exist_ok=True)
    path = LIVE / name
    df.to_csv(path, mode="a", header=not path.exists(), index=False)


def restore() -> None:
    """On a fresh machine, carry on from the last committed ledger."""
    LIVE.mkdir(parents=True, exist_ok=True)
    if not (LIVE / "ledger.csv").exists() and (PAPER / "ledger.csv").exists():
        shutil.copy(PAPER / "ledger.csv", LIVE)
        for f in PAPER.glob("quotes_*.csv.gz"):                       # exits are worked out from the minute quotes
            pd.read_csv(f).to_csv(LIVE / f.name[:-3], index=False)


def run(minutes: float) -> None:
    restore()
    frozen = active()
    usual = json.loads((REPORTS / "usual_moves.json").read_text())
    stop, last = time.time() + minutes * 60 if minutes else float("inf"), None
    current = None
    while time.time() < stop:
        time.sleep(60 - time.time() % 60 + 0.2)                       # just after each minute ends
        now = pd.Timestamp.now("UTC").floor("min")
        minute = now.minute % 15
        if minute == 0:
            last, current = current, None
            frozen = active()                                         # picks up a retirement without a restart
            continue
        if minute == 3 and not minutes:                               # the last window's results are out by now
            subprocess.Popen([sys.executable, "-m", "ngwx.quarter_live", "publish"])          # never delays trading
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
            append(orders[LEDGER], "ledger.csv")
        if now.minute == HOURLY_MINUTE:
            hourly = hourly_orders(now, frozen)
            if len(hourly):
                append(hourly[LEDGER], "ledger.csv")
            print(now, len(hourly), "hourly paper orders", flush=True)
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
    frozen = strategies()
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


def hours_watched(now: pd.Timestamp) -> float:
    """Hours of the last 24 in which prices were read, at 14 readings to each 15 minutes."""
    files = [f for d in (now - pd.Timedelta(days=1), now) for f in LIVE.glob(f"quotes_{d:%Y-%m-%d}*.csv")]
    seen = [pd.read_csv(f, usecols=["close", "minute", "seen"], parse_dates=["seen"]) for f in files]
    if not seen:
        return 0.0
    q = pd.concat(seen)
    return len(q[q["seen"] > now - pd.Timedelta(days=1)].drop_duplicates(["close", "minute"])) / 56


def publish() -> None:
    """Write the score and save it with the ledger. Finished days of quotes are saved compressed, once."""
    from .quarter_page import balance_chart, render, strategy_charts
    led, done = settle()
    now = pd.Timestamp.now("UTC")
    done.to_csv(LIVE / "settled.csv", index=False)
    PAPER.mkdir(parents=True, exist_ok=True)
    SCORE.write_text(render(led, done, now, hours_watched(now), retired()), encoding="utf-8")
    (PAPER / "balance.svg").write_text(balance_chart(done, now, retired()))
    (PAPER / "strategies.svg").write_text(strategy_charts(done, now, retired()))
    shutil.copy(LIVE / "ledger.csv", PAPER)
    if now.minute < 15:                                               # rebuilt from the ledger, so hourly is enough
        shutil.copy(LIVE / "settled.csv", PAPER)
    for f in LIVE.glob("quotes_*.csv"):
        if f.stem[7:] < f"{now:%Y-%m-%d}" and not (PAPER / f"{f.name}.gz").exists():
            pd.read_csv(f).to_csv(PAPER / f"{f.name}.gz", index=False)
    save(f"Paper score {now:%Y-%m-%d %H:%M} UTC")


def git(*args: str) -> subprocess.CompletedProcess:
    env = os.environ | {"GIT_TERMINAL_PROMPT": "0"}                   # fail rather than wait for a password
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, env=env)


def save(message: str) -> bool:
    """Commit and push the score and the record, on top of whatever else has been pushed."""
    git("add", "SCORE.md", "data/paper")
    if not HOST.exists() or HOST.read_text().strip() != "own computer":
        credit = git("log", "-1", "--grep=^Co-Authored-By:", "--format=%(trailers)").stdout.strip()      # same credit lines as before
        message += f"\n\n{credit}"
    steps = [("commit", "-m", message, "--", "SCORE.md", "data/paper"), ("pull", "--rebase", "--autostash"), ("push", "origin", "HEAD")]
    for step in steps:
        done = git(*step)
        if done.returncode and step[0] != "commit" or "tell me who you are" in done.stderr:
            if step[0] == "pull":
                git("rebase", "--abort")
            print(f"{step[0]} failed: {done.stderr[-300:]}", flush=True)
            return False
    print("published", flush=True)
    return True


def handover() -> None:
    """Run here once the paper trader has stopped: leave everything the next machine needs."""
    git("pull", "--rebase", "--autostash")
    for f in LIVE.glob("quotes_*.csv"):
        target = PAPER / f"{f.name}.gz"
        if not target.exists():
            pd.read_csv(f).to_csv(target.with_name(f"{f.stem}_cloud.csv.gz"), index=False)      # today, so far
    shutil.copy(LIVE / "ledger.csv", PAPER)
    HOST.write_text("own computer\n")
    save("Hand the paper trader over")


if __name__ == "__main__":
    run(float(sys.argv[2])) if sys.argv[1] == "run" else {"score": score, "publish": publish, "handover": handover}[sys.argv[1]]()
