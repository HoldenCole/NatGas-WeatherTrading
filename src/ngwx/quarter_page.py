"""The score page: text and two small SVG charts, drawn by hand so each update stays a few kilobytes."""
from html import escape

import pandas as pd

from .quarter_live import ACCOUNT, by_size
from .quarter_eval import summary

NAMES = {"favourite": "Favourites", "favourite_90": "Favourites from 90c", "favourite_late": "Late favourites",
         "favourite_exits": "Favourites with exits", "hourly_crypto": "Hourly: crypto", "hourly_stocks": "Hourly: stocks",
         "hourly_other": "Hourly: oil, gold, temperature", "oil_to_crypto": "Oil to crypto", "leader": "Followers",
         "carry_over": "Carry-over", "ties": "Ties", "opposite_oil_to_crypto": "Opposite: oil to crypto",
         "opposite_ties": "Opposite: ties", "opposite_carry_over": "Opposite: carry-over", "opposite_favourite_90": "Opposite: from 90c"}
BLUE, INK, MUTED, GRID = "#257de0", "#191919", "#666666", "#dddddd"


def money(x: float, cents: bool = True) -> str:
    return f"{'-' if x < 0 else '+'}${abs(x):,.{2 if cents else 0}f}"


def curve(t: pd.DataFrame) -> pd.Series:
    """Running profit by closing time."""
    return t.groupby("exit")["pnl"].sum().sort_index().cumsum()


def line(c: pd.Series, start, end, box, width=2) -> str:
    """A step line from zero at `start`, its zero line, and a dot on the latest value, inside box = (x, y, w, h)."""
    x0, y0, w, h = box
    lo, hi = min(0.0, c.min() if len(c) else 0), max(0.0, c.max() if len(c) else 0)
    pad = max((hi - lo) * 0.08, 1)
    lo, hi = lo - pad, hi + pad
    X = lambda t: x0 + w * ((t - start) / (end - start))
    Y = lambda v: y0 + h * (hi - v) / (hi - lo)
    out = f'<line x1="{x0}" x2="{x0 + w}" y1="{Y(0):.1f}" y2="{Y(0):.1f}" stroke="{GRID}"/>'
    if len(c):
        d = f"M{x0} {Y(0):.1f}" + "".join(f"H{X(t):.1f}V{Y(v):.1f}" for t, v in c.items()) + f"H{x0 + w}"
        out += f'<path d="{d}" fill="none" stroke="{BLUE}" stroke-width="{width}" stroke-linejoin="round"/>'
        out += f'<circle cx="{x0 + w}" cy="{Y(c.iloc[-1]):.1f}" r="4" fill="{BLUE}" stroke="#fff" stroke-width="2"/>'
    return out


def text(x, y, s, size=13, fill=INK, weight=400, anchor="start") -> str:
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" text-anchor="{anchor}">{escape(s)}</text>'


def svg(w, h, body) -> str:
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" font-family="Helvetica,Arial,sans-serif">'
            f'<rect width="{w}" height="{h}" fill="#ffffff"/>{body}</svg>\n')


def span(done: pd.DataFrame, now: pd.Timestamp):
    start = (done["entry"].min() if len(done) else now - pd.Timedelta(hours=1)).floor("h")
    return start, max(now, start + pd.Timedelta(hours=1))


def balance_chart(done: pd.DataFrame, now: pd.Timestamp, gone: dict = {}) -> str:
    start, end = span(done, now)
    done = done[~done["rule"].isin(gone)]
    c = curve(done)
    total = c.iloc[-1] if len(c) else 0.0
    body = text(24, 36, f"Running strategies: {money(total)}", 22, weight=700) + text(24, 58, f"Paper profit or loss since {start:%d %B}. The grey line is zero.", 13, MUTED)
    body += line(c, start, end, (24, 76, 740, 190), 2.5)
    body += text(24, 290, f"{start:%d %b %H:%M}", 12, MUTED) + text(764, 290, f"{now:%d %b %H:%M} UTC", 12, MUTED, anchor="end")
    if len(c):
        body += text(24, 312, f"Best {money(c.max())}   Worst {money(min(0, c.min()))}", 12, MUTED)
    return svg(800, 326, body)


def strategy_charts(done: pd.DataFrame, now: pd.Timestamp, gone: dict = {}) -> str:
    start, end = span(done, now)
    names = {k: v for k, v in NAMES.items() if k not in gone}
    body = text(24, 32, "Each running strategy, profit so far", 18, weight=700) + text(24, 52, "Each panel has its own scale. The grey line is zero.", 13, MUTED)
    for i, (rule, name) in enumerate(names.items()):
        x, y = 24 + (i % 3) * 256, 76 + (i // 3) * 128
        t = done[done["rule"] == rule]
        c = curve(t)
        body += text(x, y + 12, name, 13, weight=700)
        body += text(x, y + 30, f"{money(c.iloc[-1], False)}, {len(t)} bets" if len(c) else "No settled bets yet", 13, MUTED)
        body += line(c, start, end, (x, y + 40, 226, 62))
    return svg(800, 76 + -(-len(names) // 3) * 128, body)


def updown(x: float) -> str:
    return f"{'▲' if x > 0 else '▼' if x < 0 else '–'} {money(x)}"


def trading_day(t):
    """The New York date a bet closed on; one closing at midnight belongs to the day that just ended."""
    return (t - pd.Timedelta(seconds=1)).dt.tz_convert("America/New_York").dt.tz_localize(None).dt.normalize()


def pnl_tables(done: pd.DataFrame, now: pd.Timestamp, gone: dict = {}) -> list[str]:
    """Today, week to date and total; then each day of this week by strategy; then every day and week so far."""
    today = now.tz_convert("America/New_York").tz_localize(None).normalize()
    monday = today - pd.Timedelta(days=today.weekday())
    d = done.assign(day=trading_day(done["exit"]))
    d["week"] = d["day"] - pd.to_timedelta(d["day"].dt.day_of_week, unit="D")
    first = min(d["day"].min(), today) if len(d) else today
    every, d = d, d[~d["rule"].isin(gone)]
    old = every[every["rule"].isin(gone)]
    row = lambda label, t: f"| {label} | {updown(t['pnl'].sum())} | {len(t)} | {(t['pnl'] > 0).sum()} | {(t['pnl'] < 0).sum()} |"
    head = ["| | Profit or loss | Bets | Won | Lost |", "|---|---|---|---|---|"]
    out = ["## Profit and loss", *head, row(f"**Today**, {today:%a %d %b}", d[d["day"] == today]),
           row(f"**This week**, from {monday:%a %d %b}", d[d["week"] == monday]), row(f"**Total**, from {first:%a %d %b}", d)]
    if gone:
        out += [row(f"The {len(gone)} retired strategies", old), row("Everything, retired included", every)]
    out += ["",
           "Days run midnight to midnight, New York time. A bet counts on the day it closes.", ""]
    days = pd.date_range(max(monday, first), today)
    out += ["## This week by strategy", "| Strategy | " + " | ".join(f"{x:%a %d}" for x in days) + " | Week | Total |", "|---" * (len(days) + 3) + "|"]
    for name, t in [(NAMES[k], d[d["rule"] == k]) for k in NAMES if k not in gone] + [("**All running**", d)] + ([("Retired", old)] if gone else []):
        cells = [t.loc[t["day"] == x, "pnl"].sum() for x in days] + [t.loc[t["week"] == monday, "pnl"].sum(), t["pnl"].sum()]
        out.append(f"| {name} | " + " | ".join(money(c) for c in cells) + " |")
    out += ["", "## Every day so far", "| Day | Profit or loss | Running total | Bets | Lost |", "|---|---|---|---|---|"]
    for x in pd.date_range(first, today)[::-1]:
        t = d[d["day"] == x]
        out.append(f"| {x:%a %d %b} | {updown(t['pnl'].sum())} | {money(d.loc[d['day'] <= x, 'pnl'].sum())} | {len(t)} | {(t['pnl'] < 0).sum()} |")
    out += ["", "## Every week so far", *head]
    out += [row(f"{w:%d %b} to {w + pd.Timedelta(days=6):%d %b}", d[d["week"] == w])
            for w in pd.date_range(first - pd.Timedelta(days=first.weekday()), monday, freq="7D")[::-1]]
    return out + [""]


GOALS = [200, 500, 1000]                                             # the user's monthly targets, in order
ONE_ACCOUNT = ["favourite", "hourly_crypto", "hourly_stocks", "hourly_other"]   # never bet on the same contract twice


def goal_lines(done: pd.DataFrame, now: pd.Timestamp) -> list[str]:
    """Each New York month against the current goal. A finished month that meets its goal moves on to the next one."""
    today = now.tz_convert("America/New_York").tz_localize(None).normalize()
    d = done[done["rule"].isin(ONE_ACCOUNT)]
    month = trading_day(d["exit"]).dt.to_period("M")
    step, rows = 0, []
    for m in pd.period_range("2027-01", today.to_period("M"), freq="M"):
        profit, goal = d.loc[month == m, "pnl"].sum(), GOALS[step]
        over = m < today.to_period("M")
        state = ("reached" if profit >= goal else "missed") if over else f"{today.day} of {m.days_in_month} days"
        rows.append(f"| {m:%B %Y} | {money(profit)} | ${goal:,} | {state} |")
        if over and profit >= goal:
            step = min(step + 1, len(GOALS) - 1)
    return ["## Monthly goal", f"**{m:%B} so far: {money(profit)} of the ${goal:,} goal.** The goals are $200 a month, then $500, then $1,000.", "",
            "This counts one $10,000 account: Favourites plus the three hourly strategies, $100 a bet. The other two are left out because "
            "they mostly repeat the bets Favourites makes.", "", "| Month | Profit or loss | Goal | |", "|---|---|---|---|", *rows[::-1], ""]


def verdict(t: pd.DataFrame) -> str:
    if len(t) < 200 or t["exit"].nunique() < 100:
        return "too early"
    s = summary(t)
    return "working" if s["pnl"] > 0 and s["t"] >= 2.7 else "not proven" if s["pnl"] > 0 else "losing"


def render(led: pd.DataFrame, done: pd.DataFrame, now: pd.Timestamp, hours: float = 0.0, gone: dict = {}) -> str:
    fav, orders = done[done["rule"] == "favourite"].sort_values("exit"), led[led["rule"] == "favourite"]
    even = (1 - fav["cost"] - 0.07 * fav["cost"] * (1 - fav["cost"])).sum()
    placed = led[led["contracts"] > 0].sort_values("entry", kind="stable")
    recent = (placed["entry"] > now - pd.Timedelta(hours=1)).sum()
    latest = f" Latest: {NAMES.get(placed['rule'].iloc[-1])}, {placed['asset'].iloc[-1]}, {placed['entry'].iloc[-1]:%H:%M} UTC." if len(placed) else ""
    out = [f"# Paper trading: {money(done.loc[~done['rule'].isin(gone), 'pnl'].sum())} from the {len(NAMES) - len(gone)} running strategies", "",
           f"**{recent} bets placed in the last hour, {len(placed)} in total.**{latest}", "",
           f"Updated {now:%d %B %Y %H:%M} UTC, every 15 minutes while the paper trader runs. Paper money only; no real orders.", "",
           f"Favourites, the main strategy, stands at ${ACCOUNT + fav['pnl'].sum():,.2f}. It only bets when a price reaches 95c five minutes in, "
           "so its line can stay flat for hours.", "",
           *goal_lines(done, now), *pnl_tables(done, now, gone), "## Trend", "![Profit of the running strategies](data/paper/balance.svg)", "", "![Profit of every strategy](data/paper/strategies.svg)", "",
           "## Every strategy", f"Each has its own $10,000 and $100 bets. With {len(NAMES)} tried, some will look good by luck. Retired ones no longer bet: "
           "the past data says they lose, or would need more than six months to prove.", "",
           "| Strategy | Profit | Bets | Lost | Windows | Verdict |", "|---|---|---|---|---|---|"]
    for rule, name in sorted(NAMES.items(), key=lambda kv: kv[0] in gone):
        t = done[done["rule"] == rule]
        out.append(f"| {name} | {money(t['pnl'].sum())} | {len(t)} | "
                   f"{(t['pnl'] < 0).sum()} | {t['exit'].nunique()} | {'retired ' + gone[rule] if rule in gone else verdict(t)} |")
    out += ["", "## Favourites in detail", "| | |", "|---|---|", f"| Bets lost | {(fav['pnl'] < 0).sum()} of {len(fav)} |",
            f"| Losses that would break even | {even:.1f} |",
            f"| Waiting for a result | {(orders['result'].isna() & (orders['contracts'] > 0)).sum()} |",
            f"| Filled in full | {(orders['contracts'] >= orders['wanted']).mean():.0%} |",
            f"| Hours watched in the last 24 | {hours:.1f} |", "",
            "The same bets at bigger sizes, buying only what was really on offer:", "", "| Bet | Filled in full | Average filled | Profit |", "|---|---|---|---|"]
    out += [f"| ${r.bet:,} | {r.fully_filled:.0%} | ${r.average_filled:,.0f} | {money(r.profit)} |" for r in by_size(fav).itertuples()] if len(fav) else []
    out += ["", "## Last 20 bets", "| Closed (UTC) | Strategy | Market | Side | Price | Bet | Result |", "|---|---|---|---|---|---|---|"]
    out += [f"| {r.exit:%d %b %H:%M} | {NAMES.get(r.rule, r.rule)} | {r.asset} | {r.side} | {100 * r.cost:.1f}c | ${r.contracts * r.cost:,.0f} | {money(r.pnl)} |"
            for r in done.sort_values("exit", kind="stable").iloc[::-1].head(20).itertuples()]
    return "\n".join(out) + "\n"
