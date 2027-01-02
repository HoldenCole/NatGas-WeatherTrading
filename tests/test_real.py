import base64
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pandas as pd
import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

from ngwx import real
from ngwx.quarter import fee

NOW = pd.Timestamp("2027-01-04 12:05", tz="UTC")
CLOSE = pd.Timestamp("2027-01-04 12:15", tz="UTC")


class Fake:
    """Kalshi as its documentation describes it: signed requests, one Yes book, prices in dollars."""

    def __init__(self, key):
        self.key, self.orders, self.mode, self.posts = key, {}, "fill", 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, code, body):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def signed(self):
                stamp, path = self.headers["KALSHI-ACCESS-TIMESTAMP"], self.path.split("?")[0]
                message, raw = f"{stamp}{self.command}{path}".encode(), base64.b64decode(self.headers["KALSHI-ACCESS-SIGNATURE"])
                assert abs(int(stamp) - time.time() * 1000) < 30_000 and self.headers["KALSHI-ACCESS-KEY"] == "me"
                pub = fake.key.public_key()
                if isinstance(fake.key, rsa.RSAPrivateKey):
                    pub.verify(raw, message, padding.PSS(padding.MGF1(hashes.SHA256()), 32), hashes.SHA256())
                else:
                    pub.verify(raw, message)

            def do_POST(self):
                self.signed()
                fake.posts += 1
                o = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                assert self.path == "/trade-api/v2/portfolio/events/orders" and o["time_in_force"] == "immediate_or_cancel"
                if fake.mode == "refuse":
                    return self.reply(400, {"error": {"code": "insufficient_balance", "message": "x"}})
                n = 0.0 if fake.mode == "miss" else float(o["count"])
                fake.orders[o["client_order_id"]] = {"order_id": f"id{fake.posts}", **o, "filled": n}
                if fake.mode == "lose answer":
                    return self.reply(504, {"error": {"code": "context_deadline_exceeded"}})
                extra = {"average_fill_price": o["price"], "average_fee_paid": "0.0030"} if n else {}
                self.reply(201, {"order_id": f"id{fake.posts}", "fill_count": f"{n:.2f}", "remaining_count": "0.00", "ts_ms": 1, **extra})

            def do_GET(self):
                self.signed()
                if "/portfolio/orders" in self.path:
                    return self.reply(200, {"orders": [{"order_id": o["order_id"], "client_order_id": c, "status": "executed", "fill_count_fp": f"{o['filled']:.2f}"} for c, o in fake.orders.items()], "cursor": ""})
                if "/portfolio/fills" in self.path:
                    o = next(o for o in fake.orders.values() if f"order_id={o['order_id']}&" in self.path + "&")
                    side = "yes" if o["side"] == "bid" else "no"
                    if fake.mode == "wrong side":
                        side = "no" if side == "yes" else "yes"
                    yes = float(o["price"])
                    fills = [{"count_fp": f"{o['filled']:.2f}", "yes_price_dollars": f"{yes:.4f}", "no_price_dollars": f"{1 - yes:.4f}",
                              "outcome_side": side, "fee_cost": f"{0.003 * o['filled']:.6f}"}] if o["filled"] and fake.mode != "lagging" else []
                    return self.reply(200, {"fills": fills, "cursor": ""})
                if "/portfolio/balance" in self.path:
                    return self.reply(200, {"balance_breakdown": [{"exchange_index": 0, "balance": "1.00"}, {"exchange_index": 2, "balance": "499.00"}]})
                self.reply(404, {"error": {"code": "not_found"}})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.api = real.Kalshi(f"http://127.0.0.1:{self.server.server_port}", "me", key)


@pytest.fixture(params=["ed25519", "rsa"])
def fake(request, monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    f = Fake(ed25519.Ed25519PrivateKey.generate() if request.param == "ed25519" else rsa.generate_private_key(65537, 2048))
    yield f
    f.server.shutdown()


def bet(ticker="T-yes", side="yes", cost=0.96, count=10, entry=NOW, exit=CLOSE):
    return {"ticker": ticker, "asset": "BTC", "side": side, "cost": cost, "count": count, "wanted": count, "entry": entry, "exit": exit}


def snap(n=1, bid=0.955, ask=0.96, size=500.0, shard=2, late=1):
    return pd.DataFrame({"asset": "BTC", "ticker": [f"T{i}" for i in range(n)], "close": CLOSE, "seen": NOW + pd.Timedelta(seconds=late), "strike": 1.0,
                         "bid": bid, "ask": ask, "bid_size": size, "ask_size": size, "won": 0, "prev_move": float("nan"), "shard": shard})


def past(pnl, n=1, entry=NOW - pd.Timedelta(hours=1)):
    """Settled orders that made `pnl` in all."""
    return {f"old{i}": {"status": "checked", "side": "yes", "result": "no", "filled": 1.0, "price": 0.0, "paid_fee": -pnl / n, "entry": entry,
                        "count": 1, "cost": 0.96} for i in range(n)}


def test_yes_and_no_orders_are_the_same_trade_in_kalshis_yes_prices():
    yes, no = real.order_body(bet()), real.order_body(bet(side="no", cost=0.957))
    assert (yes["side"], yes["price"], yes["count"]) == ("bid", "0.9600", "10.00")
    assert (no["side"], no["price"]) == ("ask", "0.0430")                     # selling Yes at 4.3c is buying No at 95.7c


@pytest.mark.parametrize("side", ["yes", "no"])
def test_a_filled_order_is_recorded_and_agrees_with_kalshis_record(fake, tmp_path, side):
    book = real.Book(tmp_path / "o.jsonl")
    assert "filled 10" in real.place(fake.api, book, bet(side=side))
    assert real.confirm(fake.api, book, NOW) is None
    o = book.orders()["T-yes"]
    assert (o["status"], o["filled"], o["price"], o["paid_fee"]) == ("checked", 10, 0.96, 0.03)
    book.add(ticker="T-yes", result=side)
    assert real.standing(book.orders(), NOW)["profit"] == pytest.approx(10 * 0.04 - 0.03)


def test_a_lost_answer_counts_as_at_risk_and_is_looked_up_not_sent_again(fake, tmp_path):
    fake.mode = "lose answer"
    book = real.Book(tmp_path / "o.jsonl")
    real.place(fake.api, book, bet())
    assert book.orders()["T-yes"]["status"] == "unknown"
    assert real.standing(book.orders(), NOW)["open"] == pytest.approx(9.6 + float(fee(10, 0.96)))
    fake.mode = "fill"
    assert real.confirm(fake.api, book, NOW) is None
    assert book.orders()["T-yes"]["status"] == "checked" and book.orders()["T-yes"]["filled"] == 10 and fake.posts == 1


def test_a_lost_answer_with_lagging_fills_stays_at_risk(fake, tmp_path):
    fake.mode = "lose answer"
    book = real.Book(tmp_path / "o.jsonl")
    real.place(fake.api, book, bet())
    fake.mode, now = "lagging", pd.Timestamp.now("UTC")
    assert real.confirm(fake.api, book, now) is None
    assert book.orders()["T-yes"]["status"] == "unknown" and real.standing(book.orders(), NOW)["open"] > 9.6
    assert "Kalshi lists 0 bought" in real.confirm(fake.api, book, now + pd.Timedelta(minutes=6))


def test_a_line_cut_short_by_a_crash_is_skipped_and_the_next_one_survives(tmp_path):
    book = real.Book(tmp_path / "o.jsonl")
    book.add(**bet("A"), status="sent")
    with book.path.open("a") as f:
        f.write('{"ticker": "A", "status": "fil')
    assert real.standing(book.orders(), NOW)["open"] > 9.6
    book.add(**bet("B"), status="sent")
    assert set(book.orders()) == {"A", "B"}


def test_an_answer_cut_off_halfway_is_unknown(fake, tmp_path, monkeypatch):
    import http.client
    def cut(*a, **k):
        raise http.client.IncompleteRead(b"{")
    monkeypatch.setattr(real.urllib.request, "urlopen", cut)
    book = real.Book(tmp_path / "o.jsonl")
    real.place(fake.api, book, bet())
    assert book.orders()["T-yes"]["status"] == "unknown"


def test_a_contract_settled_at_a_value_pays_that_value(tmp_path):
    class Api:
        def get(self, path, **q):
            return {"markets": [{"ticker": t, "result": "scalar", "status": "finalized", "settlement_value_dollars": "0.3000"} for t in q["tickers"].split(",")]}
    book = real.Book(tmp_path / "o.jsonl")
    for t, side in (("Y", "yes"), ("N", "no")):
        book.add(**bet(t, side), status="checked", filled=10.0, price=0.96, paid_fee=0.0)
    real.results(Api(), book, CLOSE + pd.Timedelta(minutes=2))
    o = book.orders()
    assert real.profit(o["Y"]) == pytest.approx(-6.6) and real.profit(o["N"]) == pytest.approx(-2.6)


def test_a_bet_without_a_result_counts_as_lost_for_the_daily_limit():
    o = {"A": bet(entry=NOW - pd.Timedelta(hours=1), exit=NOW - pd.Timedelta(minutes=50)) | {"status": "checked", "filled": 10.0, "price": 0.96, "paid_fee": 0.03}}
    assert real.standing(o, NOW)["today"] == pytest.approx(-9.63) and real.standing(o, NOW)["profit"] == 0


def test_no_connection_is_unknown_and_never_reached_is_settled_later(fake, tmp_path):
    book = real.Book(tmp_path / "o.jsonl")
    real.place(real.Kalshi("http://127.0.0.1:1", "me", fake.key), book, bet())
    assert book.orders()["T-yes"]["status"] == "unknown"
    later = pd.Timestamp.now("UTC")
    real.confirm(fake.api, book, later)
    assert book.orders()["T-yes"]["status"] == "unknown"
    real.confirm(fake.api, book, later + pd.Timedelta(minutes=6))
    assert book.orders()["T-yes"]["status"] == "refused" and real.standing(book.orders(), later)["open"] == 0


def test_refused_and_missed_orders_cost_nothing(fake, tmp_path):
    book = real.Book(tmp_path / "o.jsonl")
    fake.mode = "refuse"
    assert "insufficient_balance" in real.place(fake.api, book, bet("A"))
    fake.mode = "miss"
    real.place(fake.api, book, bet("B"))
    assert real.confirm(fake.api, book, NOW) is None
    s = real.standing(book.orders(), NOW)
    assert (s["open"], s["bets"], s["profit"]) == (0, 0, 0)


def test_a_record_that_disagrees_is_reported(fake, tmp_path):
    book = real.Book(tmp_path / "o.jsonl")
    real.place(fake.api, book, bet())
    fake.mode = "wrong side"
    assert "other than what was ordered" in real.confirm(fake.api, book, NOW)


def test_bets_are_ten_dollars_and_match_the_paper_rule():
    o, = real.choose(snap(), {}, {2: 500.0}, NOW)
    assert (o["side"], o["cost"], o["count"], o["skip"]) == ("yes", 0.96, 10, None)
    o, = real.choose(snap(bid=0.04, ask=0.045), {}, {2: 500.0}, NOW)
    assert (o["side"], o["cost"], o["count"]) == ("no", 0.96, 10)
    assert real.choose(snap(size=3.0), {}, {2: 500.0}, NOW)[0]["count"] == 3
    assert real.choose(snap(bid=0.90, ask=0.92), {}, {2: 500.0}, NOW) == []


@pytest.mark.parametrize("kwargs, orders, cash, why", [
    ({}, {"T0": past(0)["old0"]}, 500, "already ordered"),
    ({"late": 21}, {}, 500, "quote too old"),
    ({"size": 0.0}, {}, 500, "nothing on offer"),
    ({}, {}, 5, "no money on shard 2"),
    ({}, past(-30), 500, "daily limit"),
    ({}, past(-141, entry=NOW - pd.Timedelta(days=2)), 500, "total limit"),
    ({}, past(0, 200), 500, "number of bets reached"),
])
def test_every_limit_stops_a_bet(kwargs, orders, cash, why):
    assert real.choose(snap(**kwargs), orders, {2: cash}, NOW)[0]["skip"] == why


def test_the_trial_can_never_lose_more_than_its_limit_even_if_every_open_bet_loses():
    picks = real.choose(snap(20), {}, {2: 500.0}, NOW)
    at_risk = sum(o["count"] * o["cost"] + float(fee(o["count"], o["cost"])) for o in picks if not o["skip"])
    assert 140 < at_risk <= 150 and {o["skip"] for o in picks} == {None, "total limit"}
    assert real.finished({"bets": 3, "profit": -141.0}) and real.finished({"bets": 200, "profit": 5.0}) and not real.finished({"bets": 3, "profit": -130.0})


def test_nothing_is_sent_while_switched_off(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(real, "HOME", tmp_path)
    monkeypatch.setattr(real, "quotes", lambda body, close: snap(3).drop(columns=["shard", "prev_move"]))
    monkeypatch.setattr(fake.api, "get", lambda path, tries=4, **q: {"markets": [{"ticker": f"T{i}", "exchange_index": 2} for i in range(3)]})
    book = real.Book(tmp_path / "o.jsonl")
    assert all("would buy" in x for x in real.trade(fake.api, book, {2: 500.0}, NOW)) and fake.posts == 0 and not book.orders()
    (tmp_path / "ON").touch()
    assert all("filled 10" in x for x in real.trade(fake.api, book, {2: 500.0}, NOW)) and fake.posts == 3
    assert all("already ordered" in x for x in real.trade(fake.api, book, {2: 500.0}, NOW)) and fake.posts == 3      # as after a restart


def test_it_switches_off_when_the_trial_is_over(fake, tmp_path, monkeypatch):
    monkeypatch.setattr(real, "HOME", tmp_path)
    book = real.Book(tmp_path / "o.jsonl")
    (tmp_path / "ON").touch()
    real.tidy(fake.api, book, NOW)
    assert real.is_on()
    for i in range(15):
        book.add(**bet(f"L{i}"), status="checked", filled=10.0, price=0.96, paid_fee=0.03, result="no")
    real.tidy(fake.api, book, NOW)
    assert not real.is_on() and "loss limit" in (tmp_path / "why-off.txt").read_text()


def test_losing_sight_of_the_orders_switches_it_off(tmp_path, monkeypatch):
    monkeypatch.setattr(real, "HOME", tmp_path)
    class Api:
        def get(self, path, **q):
            if "markets" in path:
                return {"markets": [{"ticker": "T-yes", "result": "no"}]}
            raise real.Refused("insufficient_scope:_read_required")
    book = real.Book(tmp_path / "o.jsonl")
    book.add(**bet(), status="filled", order_id="x", filled=10.0, price=0.96, paid_fee=0.03)
    (tmp_path / "ON").touch()
    real.tidy(Api(), book, CLOSE + pd.Timedelta(minutes=2))
    assert not real.is_on() and book.orders()["T-yes"]["result"] == "no"


def test_a_read_is_repeated_when_kalshi_is_busy(monkeypatch):
    answers = iter([real.Refused("too_many_requests"), real.Unknown("timeout"), {"ok": 1}])
    def call(*a, **k):
        x = next(answers)
        if isinstance(x, Exception):
            raise x
        return x
    api = real.Kalshi("http://x")
    monkeypatch.setattr(api, "call", call)
    monkeypatch.setattr(real.time, "sleep", lambda s: None)
    assert api.get("/markets") == {"ok": 1}


def test_money_is_read_shard_by_shard(fake):
    assert real.money_by_shard(fake.api) == {0: 1.0, 2: 499.0}


def test_comparison_with_paper():
    filled = {"status": "checked", "filled": 10.0, "price": 0.96, "paid_fee": 0.03, "result": "yes"}
    same = {f"T{i}": bet() | filled for i in range(10)}
    c = real.compare(same)
    assert c["share"] == 1 and c["gap"] <= 0.01 and c["trusted"]
    c = real.compare(same | {f"M{i}": bet() | {"status": "checked", "filled": 0.0, "result": "yes"} for i in range(2)})
    assert (c["sent"], c["bets"], c["missed"], c["missed_won"]) == (12, 10, 2, 2) and round(c["share"], 2) == 0.83 and not c["trusted"]


def test_setup_keeps_the_key_private_and_starts_switched_off(tmp_path, monkeypatch):
    monkeypatch.setattr(real, "HOME", tmp_path / "h")
    monkeypatch.setattr(real, "check", lambda: True)
    pem = ed25519.Ed25519PrivateKey.generate().private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()
    answers = iter(["live", "abc", *pem.strip().splitlines()])
    monkeypatch.setattr("builtins.input", lambda *_: next(answers))
    real.setup()
    assert (tmp_path / "h" / "key.pem").stat().st_mode & 0o777 == 0o600 and not real.is_on()
    api, book, site = real.connect()
    assert site == "live" and api.key_id == "abc" and book.path.name == "orders-live.jsonl"
