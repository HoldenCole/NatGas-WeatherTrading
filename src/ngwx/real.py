"""The small REAL-MONEY trial of Favourites on Kalshi (Revision 3g). Off until someone types START.

    python -m ngwx.real setup            # asks for the Kalshi key and checks it
    python -m ngwx.real check            # can it log in, and is the money where the contracts trade?
    python -m ngwx.real test             # practice site only: sends two 1c orders and reads them back
    python -m ngwx.real on | off         # start or stop real bets; `run` keeps going either way
    python -m ngwx.real run              # watches the clock; the server's service runs this
    python -m ngwx.real status | report  # where the trial stands; real bets against their paper twins

The key, switch and records live in ~/.ngwx-real, outside the repository. Every order is written down before it is sent
and is never sent twice. Nothing here can move or withdraw money.
"""
import base64
import fcntl
import http.client
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from .quarter import SERIES, fee
from .quarter_live import decide, quotes, strategies, ticker_for

HOME = Path(os.environ.get("NGWX_REAL_HOME", Path.home() / ".ngwx-real"))
HOSTS = {"live": "https://api.elections.kalshi.com", "demo": "https://demo-api.kalshi.co"}
SHARD_PAGE = {"live": "kalshi.com/account/exchange-indexes", "demo": "demo.kalshi.co/account/exchange-indexes"}
PREFIX = "/trade-api/v2"
RULE = "favourite"
MINUTE = 5
LATE = 20                       # seconds after the minute; an older quote is not traded
LOWEST_PRICE = 0.90             # a favourite can never cost less, so a cheaper "favourite" means something is wrong
LIMITS = {"bet": 10.0, "daily_loss": 30.0, "total_loss": 150.0, "bets": 200}


class Refused(Exception):
    """Kalshi said no: nothing was bought."""


class Unknown(Exception):
    """No usable answer: the order may or may not have gone through."""


# ---------- talking to Kalshi

def load_key(pem: bytes):
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    return load_pem_private_key(pem, password=None)


def sign(key, message: bytes) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding, rsa
    if isinstance(key, rsa.RSAPrivateKey):
        raw = key.sign(message, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32), hashes.SHA256())
    else:
        raw = key.sign(message)
    return base64.b64encode(raw).decode()


class Kalshi:
    def __init__(self, host: str, key_id: str = "", key=None):
        self.host, self.key_id, self.key = host, key_id, key

    def call(self, method: str, path: str, query: dict | None = None, body: dict | None = None, timeout: float = 8) -> dict:
        path = PREFIX + path
        headers = {"Content-Type": "application/json", "User-Agent": "paper-trader"}
        if self.key is not None:
            stamp = str(int(time.time() * 1000))
            headers |= {"KALSHI-ACCESS-KEY": self.key_id, "KALSHI-ACCESS-TIMESTAMP": stamp,
                        "KALSHI-ACCESS-SIGNATURE": sign(self.key, f"{stamp}{method}{path}".encode())}
        url = self.host + path + ("?" + urllib.parse.urlencode(query) if query else "")
        req = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None, headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                error = json.loads(e.read())
                error = error.get("error", error)
                code = error.get("code") or error.get("message") or str(e.code)
            except (ValueError, AttributeError, OSError, http.client.HTTPException):
                code = str(e.code)
            # a duplicate id means an order of ours is already there, so that one is not a plain no
            unclear = e.code == 408 or e.code >= 500 or code in ("order_in_progress", "order_already_exists")
            raise (Unknown if unclear else Refused)(code) from None
        except (OSError, ValueError, http.client.HTTPException) as e:                            # dropped line, timeout, or half an answer
            raise Unknown(type(e).__name__) from None

    def get(self, path: str, tries: int = 4, **query) -> dict | None:
        """A read can be repeated safely. None if Kalshi did not answer."""
        for _ in range(tries):
            try:
                return self.call("GET", path, query)
            except Unknown:
                pass
            except Refused as e:
                if str(e) != "too_many_requests":
                    raise
            time.sleep(0.7)
        return None


# ---------- the record: one line per event, added and never changed

class Book:
    def __init__(self, path: Path):
        self.path, self.lock = path, threading.Lock()

    def add(self, **event) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.lock, self.path.open("a+b") as f:
            if f.tell() and (f.seek(-1, 2), f.read(1))[1] != b"\n":
                f.write(b"\n")                                        # the last line was cut short by a crash
            f.write((json.dumps(event | {"at": f"{pd.Timestamp.now('UTC'):%Y-%m-%d %H:%M:%S}"}, default=str) + "\n").encode())
            f.flush()
            os.fsync(f.fileno())

    def orders(self) -> dict[str, dict]:
        """Every order by contract, with what is known about it so far. status: sent, unknown, refused, filled or checked.
        A line cut short by a crash is skipped: without its "sent" line an order was never sent, and without its answer it
        stays at risk until Kalshi's record settles it."""
        out = {}
        if self.path.exists():
            for line in self.path.read_text(errors="replace").splitlines():
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                out.setdefault(e["ticker"], {}).update(e)
        return out


def cost_of(o: dict) -> float:
    """Money this order has used, or might have used if that is not known yet."""
    if o["status"] in ("sent", "unknown"):
        return o["count"] * o["cost"] + float(fee(o["count"], o["cost"]))
    return o.get("filled", 0) * o.get("price", 0) + o.get("paid_fee", 0) if o["status"] != "refused" else 0.0


def settled(o: dict) -> bool:
    return bool(o.get("result")) and o["status"] not in ("sent", "unknown")


def payout(o: dict) -> float:
    """What each contract paid: a dollar or nothing, or in between when Kalshi settles at a value."""
    yes = o.get("value", float(o["result"] == "yes"))
    return yes if o["side"] == "yes" else 1 - yes


def profit(o: dict) -> float:
    return o.get("filled", 0) * payout(o) - cost_of(o)


def standing(orders: dict, now: pd.Timestamp) -> dict:
    done = [o for o in orders.values() if settled(o)]
    today = [o for o in orders.values() if pd.Timestamp(o["entry"]).floor("D") == now.floor("D")]
    late = [o for o in today if not settled(o) and pd.Timestamp(o["exit"]) < now]      # no result yet: counted as lost for the day
    return {"profit": sum(map(profit, done)), "today": sum(profit(o) for o in today if settled(o)) - sum(map(cost_of, late)),
            "open": sum(cost_of(o) for o in orders.values() if not settled(o)),
            "bets": sum(o.get("filled", 0) > 0 for o in orders.values())}


# ---------- deciding

def choose(snap: pd.DataFrame, orders: dict, cash: dict, now: pd.Timestamp, limits: dict = LIMITS) -> list[dict]:
    """Favourites' bets from this quote, each with a reason in `skip` if it must not be sent."""
    signals = decide(snap.drop(columns=["shard"]), MINUTE, {RULE: strategies()[RULE]})
    if not len(signals):
        return []
    s, cash, out = standing(orders, now), dict(cash), []
    shard = snap.set_index("ticker")["shard"]
    for o in signals.to_dict("records"):
        wanted = int(limits["bet"] / o["cost"] + 1e-9)
        count = int(min(wanted, o["offered"]))
        need, where = count * o["cost"] + float(fee(count, o["cost"])), int(shard[o["ticker"]])
        skip = ("already ordered" if o["ticker"] in orders
                else "nothing on offer" if count < 1
                else "price out of range" if not LOWEST_PRICE <= o["cost"] < 1
                else "quote too old" if (o["seen"] - now).total_seconds() > LATE
                else "number of bets reached" if s["bets"] >= limits["bets"]
                else "daily limit" if s["today"] <= -limits["daily_loss"]
                else "total limit" if s["profit"] - s["open"] - need < -limits["total_loss"]
                else f"no money on shard {where}" if cash.get(where, 0) < need
                else None)
        if skip is None:
            s["open"] += need
            s["bets"] += 1
            cash[where] -= need
        out.append({"ticker": o["ticker"], "asset": o["asset"], "side": o["side"], "cost": round(o["cost"], 4), "count": count, "wanted": wanted,
                    "entry": now, "exit": o["exit"], "skip": skip})
    return out


def finished(s: dict, limits: dict = LIMITS) -> str | None:
    """Why the trial is over, if it is."""
    if s["bets"] >= limits["bets"]:
        return f"{limits['bets']} bets are done"
    if s["profit"] - 1.01 * limits["bet"] < -limits["total_loss"]:
        return f"the ${limits['total_loss']:.0f} loss limit leaves no room for another bet"
    return None


# ---------- ordering

def order_body(o: dict) -> dict:
    """Kalshi quotes everything as Yes: buying No at 96c is selling Yes at 4c."""
    yes = o["side"] == "yes"
    return {"ticker": o["ticker"], "client_order_id": f"fav-{o['ticker']}", "side": "bid" if yes else "ask", "count": f"{o['count']:.2f}",
            "price": f"{o['cost'] if yes else 1 - o['cost']:.4f}", "time_in_force": "immediate_or_cancel",
            "self_trade_prevention_type": "taker_at_cross", "cancel_order_on_pause": True}


def place(api: Kalshi, book: Book, o: dict) -> str:
    """Write the order down, send it once, and write down the answer."""
    book.add(status="sent", **{k: v for k, v in o.items() if k != "skip"})
    try:
        r = api.call("POST", "/portfolio/events/orders", body=order_body(o))
        filled = float(r["fill_count"])
        event = {"status": "filled", "order_id": r["order_id"], "filled": filled}
        if filled:
            price = float(r.get("average_fill_price") or (o["cost"] if o["side"] == "yes" else 1 - o["cost"]))
            event |= {"price": round(price if o["side"] == "yes" else 1 - price, 6),
                      "paid_fee": round(filled * float(r["average_fee_paid"]), 6) if r.get("average_fee_paid") else float(fee(filled, o["cost"]))}
    except Refused as e:
        event = {"status": "refused", "why": str(e)}
    except (Unknown, KeyError, TypeError, ValueError) as e:
        event = {"status": "unknown", "why": str(e)}
    book.add(ticker=o["ticker"], **event)
    return f"{o['asset']} {o['side']} {o['count']} at {100 * o['cost']:.1f}c: {event['status']} {event.get('filled', event.get('why', ''))}"


def confirm(api: Kalshi, book: Book, now: pd.Timestamp) -> str | None:
    """Compare each order with Kalshi's own record. Returns what is wrong if they disagree."""
    for ticker, o in book.orders().items():
        if o["status"] not in ("sent", "unknown", "filled"):
            continue
        order_id, bought = o.get("order_id"), o.get("filled")
        age = now - pd.Timestamp(o["at"], tz="UTC")
        if order_id is None:                                          # the answer was lost: look the order up
            found = api.get("/portfolio/orders", ticker=ticker, limit=100)
            if found is None:
                continue
            mine = next((x for x in found["orders"] if x.get("client_order_id") == f"fav-{ticker}"), None)
            if mine is None:
                if pd.Timedelta(minutes=5) < age < pd.Timedelta(days=1):      # older orders may be archived, so stay careful
                    book.add(ticker=ticker, status="refused", why="never reached Kalshi")
                continue
            if mine["status"] == "resting":
                continue
            order_id, bought = mine["order_id"], float(mine["fill_count_fp"])
        if not bought:
            book.add(ticker=ticker, status="checked", order_id=order_id, filled=0.0)
            continue
        page = api.get("/portfolio/fills", order_id=order_id, limit=100)
        if page is None:
            continue
        fills = page["fills"]
        filled = sum(float(f["count_fp"]) for f in fills)
        if abs(filled - bought) > 0.005:
            if age < pd.Timedelta(minutes=5):
                continue                                              # Kalshi's record can lag a little
            return f"{ticker}: Kalshi lists {filled:g} bought, the order said {bought:g}"
        paid = sum(float(f["count_fp"]) * float(f[f"{o['side']}_price_dollars"]) for f in fills)
        price = paid / filled
        if any(f["outcome_side"] != o["side"] for f in fills) or filled > o["count"] + 0.005 or price > o["cost"] + 0.0001:
            return f"{ticker}: bought something other than what was ordered"
        book.add(ticker=ticker, status="checked", order_id=order_id, filled=filled, price=round(price, 6),
                 paid_fee=round(sum(float(f["fee_cost"]) for f in fills), 6))
    return None


def results(api: Kalshi, book: Book, now: pd.Timestamp) -> None:
    ask = [t for t, o in book.orders().items() if not o.get("result") and pd.Timestamp(o["exit"]) < now]
    for i in range(0, len(ask), 100):
        body = api.get("/markets", limit=100, tickers=",".join(ask[i:i + 100])) or {}
        for m in body.get("markets", []):
            if m.get("result") in ("yes", "no"):
                book.add(ticker=m["ticker"], result=m["result"])
            elif m.get("status") in ("determined", "finalized", "settled") and m.get("settlement_value_dollars"):
                book.add(ticker=m["ticker"], result="value", value=float(m["settlement_value_dollars"]))


def money_by_shard(api: Kalshi) -> dict[int, float] | None:
    b = api.get("/portfolio/balance")
    if b is None:
        return None
    return {int(x["exchange_index"]): float(x["balance"]) for x in b.get("balance_breakdown", [])}


# ---------- the trial on this machine

def settings() -> dict:
    path = HOME / "settings.json"
    if not path.exists():
        sys.exit("Not set up yet. Run: setup")
    return json.loads(path.read_text())


def connect() -> tuple[Kalshi, Book, str]:
    s = settings()
    return Kalshi(HOSTS[s["site"]], s["key_id"], load_key((HOME / "key.pem").read_bytes())), Book(HOME / f"orders-{s['site']}.jsonl"), s["site"]


def is_on() -> bool:
    return (HOME / "ON").exists()


def turn_off(why: str) -> None:
    HOME.mkdir(parents=True, exist_ok=True)
    (HOME / "ON").unlink(missing_ok=True)
    (HOME / "why-off.txt").write_text(f"{pd.Timestamp.now('UTC'):%d %b %H:%M} UTC: {why}\n")
    print("SWITCHED OFF:", why, flush=True)


def trade(api: Kalshi, book: Book, cash: dict, now: pd.Timestamp) -> list[str]:
    """One look at the market at minute 5, and the orders it leads to."""
    close = now.floor("15min") + pd.Timedelta(minutes=15)
    body = api.get("/markets", 12, limit=100, tickers=",".join(ticker_for(a, close) for a in SERIES))      # as patient as paper
    snap = quotes(body, close)
    if snap is None:
        return ["no data"]
    snap["shard"] = snap["ticker"].map({m["ticker"]: m.get("exchange_index") or 0 for m in body["markets"]})
    picks = choose(snap.assign(prev_move=float("nan")), book.orders(), cash, now)
    say = [f"{o['asset']} {o['side']} at {100 * o['cost']:.1f}c: skipped, {o['skip']}" for o in picks if o["skip"]]
    go = [o for o in picks if not o["skip"]]
    if not is_on():                                                   # read at the last moment, so `off` always wins
        return say + [f"{o['asset']} {o['side']} {o['count']} at {100 * o['cost']:.1f}c: would buy (switched off)" for o in go]
    with ThreadPoolExecutor(5) as pool:
        return say + list(pool.map(lambda o: place(api, book, o), go))


def tidy(api: Kalshi, book: Book, now: pd.Timestamp) -> None:
    """Between bets: check the orders, collect results, and stop if the trial is over."""
    try:
        wrong = confirm(api, book, now)
    except Refused as e:                                              # the limits must keep working without it
        wrong = f"Kalshi will not show the orders: {e}" if str(e) != "too_many_requests" else None
    results(api, book, now)
    over = wrong or finished(standing(book.orders(), now))
    if over and is_on():
        turn_off(over)


def run() -> None:
    lock = (HOME / "lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        sys.exit("It is already running.")
    api, book, site = connect()
    print(f"Watching the {site} site. Real bets are {'ON' if is_on() else 'off'}.", flush=True)
    try:
        cash = money_by_shard(api)
    except Refused as e:
        cash = None
        print("Kalshi refused:", e, flush=True)
    while True:
        time.sleep(60 - time.time() % 60 + 0.2)                       # just after each minute ends, like the paper trader
        now = pd.Timestamp.now("UTC").floor("min")
        try:
            if now.minute % 15 == MINUTE:
                lines = trade(api, book, cash, now) if cash is not None else ["could not read the balance, so no bets"]
                print(f"{now:%d %b %H:%M}", "; ".join(lines) or "no bets", flush=True)
                cash = None
            elif now.minute % 15 in (2, 7, 11):
                tidy(api, book, now)
            elif now.minute % 15 in (3, 4) and cash is None:
                cash = money_by_shard(api)
        except Refused as e:
            print(f"{now:%d %b %H:%M} Kalshi refused: {e}", flush=True)


# ---------- commands

def setup() -> None:
    turn_off("setup was run")
    HOME.chmod(0o700)
    site = input("Which site, live or demo? ").strip().lower()
    if site not in HOSTS:
        sys.exit("Please answer live or demo.")
    key_id = input("Key ID: ").strip()
    print("Paste the private key, including the BEGIN and END lines:")
    lines = []
    while not (lines and lines[-1].startswith("-----END")):
        lines.append(input().strip())
    pem = ("\n".join(x for x in lines if x) + "\n").encode()
    try:
        load_key(pem)
    except ValueError:
        sys.exit("That is not a complete private key. Nothing was saved.")
    (HOME / "key.pem").touch(mode=0o600)
    (HOME / "key.pem").write_bytes(pem)
    (HOME / "settings.json").write_text(json.dumps({"site": site, "key_id": key_id}) + "\n")
    print("Saved on this machine only.")
    check()


def check() -> bool:
    api, _, site = connect()
    try:
        cash = money_by_shard(api)
    except Refused as e:
        print(f"Kalshi did not accept the key for the {site} site: {e}")
        return False
    if cash is None:
        print("Kalshi did not answer. Try again in a minute.")
        return False
    print(f"Logged in to the {site} site. Money by shard: " + (", ".join(f"{k}: ${v:,.2f}" for k, v in sorted(cash.items())) or "none"))
    close = pd.Timestamp.now("UTC").floor("15min") + pd.Timedelta(minutes=15)
    body = api.get("/markets", limit=100, tickers=",".join(ticker_for(a, close) for a in SERIES)) or {}
    shards = {}
    for m in body.get("markets", []):
        shards.setdefault(m.get("exchange_index") or 0, []).append(m["ticker"][2:].split("15M-")[0])
    for k, names in sorted(shards.items()):
        enough = cash.get(k, 0) >= LIMITS["bet"] * 1.01
        print(f"  Shard {k} ({', '.join(names)}): " + ("ready" if enough else f"NO MONEY, so these are skipped. Move some at {SHARD_PAGE[site]}"))
    return any(cash.get(k, 0) >= LIMITS["bet"] * 1.01 for k in shards)


def practice() -> None:
    """Two orders on the practice site, a Yes and a No at 1c, so they cost at most a few pretend cents."""
    api, _, site = connect()
    if site != "demo":
        sys.exit("This command is for the practice site only. Run setup with a demo key first.")
    close = pd.Timestamp.now("UTC").floor("15min") + pd.Timedelta(minutes=15)
    book, now = Book(HOME / "practice.jsonl"), pd.Timestamp.now("UTC")
    book.path.unlink(missing_ok=True)
    for asset, side in (("BTC", "yes"), ("ETH", "no")):
        ticker = ticker_for(asset, close)
        o = {"ticker": ticker, "asset": asset, "side": side, "cost": 0.01, "count": 1, "wanted": 1, "entry": now, "exit": close}
        print(place(api, book, o))
        time.sleep(3)
        print("  Kalshi's record:", confirm(api, book, pd.Timestamp.now("UTC")) or book.orders()[ticker]["status"])


def turn_on() -> None:
    _, book, site = connect()
    s = standing(book.orders(), pd.Timestamp.now("UTC"))
    over = finished(s)
    if over:
        sys.exit(f"The trial is over: {over}.")
    if not check():
        sys.exit("Not switched on: there is no money where these contracts trade.")
    print(f"\n{'REAL MONEY' if site == 'live' else 'Practice money'}. Favourites, ${LIMITS['bet']:.0f} a bet, no new bets after losing "
          f"${LIMITS['daily_loss']:.0f} in a day.\nThe trial can lose at most ${LIMITS['total_loss']:.0f} in total and stops after {LIMITS['bets']} bets."
          f"\nSo far: {s['bets']} bets, {s['profit']:+.2f} dollars.")
    if input("Type START to switch it on: ").strip() != "START":
        sys.exit("Not switched on.")
    (HOME / "ON").touch()
    print("On. It looks for bets 5 minutes into every quarter hour.")


def status() -> None:
    _, book, site = connect()
    s = standing(book.orders(), pd.Timestamp.now("UTC"))
    why = HOME / "why-off.txt"
    print(f"{site} site, bets {'ON' if is_on() else 'off'}" + (f" ({why.read_text().strip()})" if why.exists() and not is_on() else ""))
    print(f"Bets {s['bets']} of {LIMITS['bets']}, profit {s['profit']:+.2f}, today {s['today']:+.2f}, still open ${s['open']:.2f}")
    print(f"Room before the ${LIMITS['total_loss']:.0f} limit: ${LIMITS['total_loss'] + s['profit'] - s['open']:.2f}")


def compare(orders: dict) -> dict:
    """Real bets against what paper would have booked from the same quotes: every contract on offer, at the price seen."""
    done = [o for o in orders.values() if settled(o)]
    n = sum(o["count"] for o in done)
    if not n:
        return {"bets": 0}
    paper = sum(o["count"] * (payout(o) - o["cost"]) - float(fee(o["count"], o["cost"])) for o in done)
    real = sum(map(profit, done))
    share, gap = sum(o.get("filled", 0) for o in done) / n, 100 * (paper - real) / n
    missed = [o for o in done if not o.get("filled")]
    return {"bets": sum(o.get("filled", 0) > 0 for o in done), "sent": len(done), "missed": len(missed), "missed_won": sum(payout(o) > 0.5 for o in missed),
            "share": share, "real": real, "paper": paper, "gap": gap, "trusted": share >= 0.90 and gap <= 0.5}


def report() -> None:
    _, book, site = connect()
    c = compare(book.orders())
    if not c.get("sent"):
        print("No settled bets yet.")
        return
    print(f"{site} site: {c['sent']} orders settled, {c['bets']} filled, {c['missed']} missed ({c['missed_won']} of those would have won)")
    print(f"Contracts filled: {c['share']:.0%} of what paper counts (needs 90%)")
    print(f"Real profit {c['real']:+.2f}, paper {c['paper']:+.2f}: {abs(c['gap']):.2f}c a contract {'worse' if c['gap'] > 0 else 'better'} (up to 0.5c worse is allowed)")
    print("Too early to judge." if c["bets"] < LIMITS["bets"] else "The paper fills can be trusted." if c["trusted"] else "Real fills are clearly worse than paper.")


if __name__ == "__main__":
    commands = {"setup": setup, "check": check, "test": practice, "on": turn_on, "off": lambda: turn_off("by hand"), "run": run,
                "status": status, "report": report}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    try:
        commands[sys.argv[1]]()
    except Refused as e:
        sys.exit(f"Kalshi refused: {e}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")
