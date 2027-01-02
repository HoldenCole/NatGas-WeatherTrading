import numpy as np
import pandas as pd

from ngwx.quarter import buy, carry_over, favourite, leader, ties


def table(**over):
    close = pd.Timestamp("2026-12-01 00:15", tz="UTC")
    rows = [dict(asset=a, ticker=a, close=close, won=w, prev_move=p, **{f"{s}{m}": v for m in range(1, 15) for s, v in (("bid", b), ("ask", b + 0.02))})
            for a, w, p, b in (("BTC", 1, 1.5, 0.90), ("ETH", 1, -0.5, 0.60), ("WTI", 0, 2.5, 0.49))]
    return pd.DataFrame(rows).assign(**over)


def test_buy_pays_ask_or_one_minus_bid_plus_fee():
    t = buy(table(), pd.Series([True, False, True]), 5)
    assert np.allclose(t["cost"], [0.92, 0.40, 0.51])
    n = 108
    assert np.isclose(t.loc[0, "pnl"], n * 0.08 - np.ceil(7 * n * 0.92 * 0.08) / 100)
    assert np.isclose(t.loc[1, "pnl"], -250 * 0.40 - np.ceil(7 * 250 * 0.24) / 100)
    assert t.loc[0, "entry"] == pd.Timestamp("2026-12-01 00:05", tz="UTC")


def test_ideas_pick_the_right_contracts_and_sides():
    d = table()
    assert favourite(d, 5, 0.9, "favourite")[["ticker", "side"]].values.tolist() == [["BTC", "yes"]]
    assert favourite(d, 5, 0.9, "longshot")["side"].tolist() == ["no"]
    assert carry_over(d, 1, 1)["side"].tolist() == ["yes", "yes"] and carry_over(d, 0, -1)["side"].tolist() == ["no", "yes", "no"]
    assert leader(d, 3, 0.2, 1)[["ticker", "side"]].values.tolist() == [["ETH", "yes"]]
    assert ties(d, 1, 0.1)["ticker"].tolist() == ["WTI"]


def test_empty_book_is_never_traded():
    assert buy(table(bid5=0.0, ask5=1.0), pd.Series([True, True, True]), 5).empty


def test_previous_move_never_uses_the_contract_itself():
    from ngwx.quarter import prepare
    close = pd.date_range("2026-12-01", periods=60, freq="15min", tz="UTC").delete(55)
    d = pd.DataFrame({"asset": "BTC", "ticker": range(59), "close": close, "strike": 100.0, "settle": 101.0, "result": "yes"})
    a = prepare(d)["prev_move"]
    b = prepare(d.assign(settle=[101.0] * 58 + [150.0]))["prev_move"]
    assert np.isclose(a.iloc[50], 1) and np.isnan(a.iloc[55]) and np.isclose(a.iloc[58], b.iloc[58])


def test_luck_is_high_for_noise_and_low_for_a_steady_edge():
    from ngwx.quarter_eval import luck, summary
    rng = np.random.default_rng(0)
    when = pd.date_range("2026-12-01", periods=800, freq="15min", tz="UTC")
    make = lambda x: pd.DataFrame({"exit": when, "pnl": x, "contracts": 1.0})
    noise = [make(rng.normal(0, 1, 800)) for _ in range(6)]
    top = max(summary(t)["t"] for t in noise)
    assert luck(noise, top) > 0.05
    edge = make(rng.normal(0.25, 1, 800))
    assert luck(noise + [edge], summary(edge)["t"]) < 0.01


def test_paper_orders_match_the_backtest_and_respect_what_is_on_offer():
    from ngwx.quarter_live import decide, ticker_for
    assert ticker_for("NATGAS", pd.Timestamp("2026-12-31 00:15", tz="UTC")) == "KXNATGAS15M-26DEC301915-15"
    d = table()
    snap = d[["asset", "ticker", "close", "won", "prev_move"]].assign(bid=d["bid5"], ask=d["ask5"], bid_size=500.0, ask_size=7.0, seen=pd.Timestamp.now("UTC"))
    rule = {"favourite": {"params": {"minute": 5, "level": 0.9, "side": "favourite", "exits": "50/30"}}}
    t = decide(snap, 5, rule)
    b = favourite(d, 5, 0.9, "favourite")
    assert t["wanted"].tolist() == b["contracts"].tolist() and t["contracts"].tolist() == [7] and "pnl" not in t
    assert decide(snap, 6, rule).empty


def test_exits_sell_at_the_quoted_bid_and_pay_a_second_fee():
    from ngwx.quarter import fee, with_exit
    d = table().iloc[[1]]                                              # ETH, bid 0.60, ask 0.62, Yes wins
    t = buy(d, pd.Series([True], index=d.index), 5)
    n = 161
    assert with_exit(t, d, "30/30")["sold"].tolist() == [15]           # never moves enough: held, pays 1
    up = d.assign(bid7=0.84, ask7=0.86)
    x = with_exit(t, up, "30/30").iloc[0]
    assert x["sold"] == 7 and np.isclose(x["pnl"], n * 0.22 - fee(n, 0.62) - fee(n, 0.84))
    gap = d.assign(bid6=0.10, ask6=0.15, bid7=0.84)                    # jumps far past the stop
    x = with_exit(t, gap, "50/30").iloc[0]
    assert x["sold"] == 6 and x["pnl"] < -80
    none = d.assign(bid6=0.0, ask6=0.05)                               # no bid: nobody to sell to
    assert with_exit(t, none, "50/30")["sold"].tolist() == [15]


def test_daily_limit_stops_new_trades_only_after_losses_are_known():
    from ngwx.quarter_eval import daily_limit
    at = lambda s: pd.Timestamp("2026-12-01 " + s, tz="UTC")
    t = pd.DataFrame({"entry": [at("00:05"), at("00:06"), at("00:20"), at("23:50"), pd.Timestamp("2026-12-02 00:05", tz="UTC")],
                      "exit": [at("00:15"), at("00:15"), at("00:30"), pd.Timestamp("2026-12-02", tz="UTC"), pd.Timestamp("2026-12-02 00:15", tz="UTC")],
                      "sold": 15, "pnl": [-310.0, -50.0, 5.0, 5.0, 5.0]})
    assert daily_limit(t).index.tolist() == [0, 1, 4]


def test_oil_to_crypto_uses_oils_last_move():
    from ngwx.quarter import oil_to_crypto
    t = oil_to_crypto(table(), 1)
    assert t[["ticker", "side"]].values.tolist() == [["BTC", "yes"], ["ETH", "yes"]] and oil_to_crypto(table(), 3).empty


def test_paper_score_counts_each_bet_once_and_reports_fills(tmp_path, monkeypatch, capsys):
    from ngwx import quarter_live as live
    monkeypatch.setattr(live, "LIVE", tmp_path)
    monkeypatch.setattr(live, "fetch", lambda *a: {"markets": [{"ticker": "BTC", "result": "yes"}]})
    d = table()
    snap = d[["asset", "ticker", "close", "won", "prev_move"]].assign(bid=0.96, ask=0.97, bid_size=9.0, ask_size=50.0, seen=pd.Timestamp.now("UTC"))
    for _ in range(2):
        live.append(live.decide(snap, 5, {"favourite": {"params": {"minute": 5, "level": 0.95, "side": "favourite", "exits": "hold"}}}), "ledger.csv")
        live.append(snap.drop(columns=["won"]).assign(minute=5), "quotes_2026-12-01.csv")
    t = live.score()
    assert len(t) == 1 and np.isclose(t["pnl"].iloc[0], 50 * 0.03 - np.ceil(7 * 50 * 0.97 * 0.03) / 100)
    assert "0% of 3 orders fully filled" in capsys.readouterr().out


def test_bigger_sizes_are_limited_by_what_was_on_offer():
    from ngwx.quarter_live import by_size
    t = by_size(pd.DataFrame({"side": ["no"], "result": ["no"], "cost": [0.96], "offered": [300.0]})).set_index("bet")
    assert t["fully_filled"].tolist() == [1, 1, 0, 0] and t.loc[1000, "average_filled"] == 288


def test_score_page_and_charts():
    from xml.dom.minidom import parseString
    from ngwx.quarter_page import balance_chart, render, strategy_charts
    now = pd.Timestamp("2027-01-02 12:00", tz="UTC")
    led = pd.DataFrame({"rule": "favourite", "entry": [now - pd.Timedelta(days=1, minutes=10), now - pd.Timedelta(minutes=10)],
                        "exit": [now - pd.Timedelta(days=1), now], "asset": "S&P 500", "side": "yes", "cost": 0.97, "contracts": 100.0,
                        "wanted": 103.0, "offered": 100.0, "result": ["no", "yes"], "pnl": [-97.21, 2.79]})
    page = render(led, led, now)
    assert "$9,905.58" in page and "| Bets lost | 1 of 2 |" in page and "| Favourites | -$94.42 | 2 | 1 | 2 | too early |" in page
    for chart in (balance_chart(led, now), strategy_charts(led, now), strategy_charts(led.iloc[:0], now)):
        parseString(chart)


def test_hourly_pick_takes_the_favourite_nearest_95_cents():
    from ngwx.quarter_live import hourly_pick
    close = pd.Timestamp("2027-01-02 12:00", tz="UTC")
    m = lambda t, b, a, c=close: {"ticker": t, "close_time": c.isoformat(), "yes_bid_dollars": b, "yes_ask_dollars": a, "yes_bid_size_fp": 40, "yes_ask_size_fp": 900}
    markets = [m("deep", .98, .99), m("near", .03, .04), m("coin", .50, .52), m("empty", 0, .04), m("later", .95, .96, close + pd.Timedelta(hours=1))]
    o = hourly_pick("BTC", markets, close, close)
    assert (o["ticker"], o["side"], o["cost"], o["contracts"], o["wanted"]) == ("near", "no", 0.97, 40, 103)
    assert hourly_pick("BTC", markets[2:], close, close) is None


def test_daily_and_weekly_profit_use_new_york_days():
    from ngwx.quarter_page import pnl_tables
    ny = lambda t: pd.Timestamp(t, tz="America/New_York").tz_convert("UTC")
    exits = ["2027-01-03 23:45", "2027-01-04 00:15", "2027-01-05 00:00", "2027-01-05 21:00"]      # Sunday, Monday, Monday, Tuesday
    done = pd.DataFrame({"rule": "favourite", "exit": [ny(t) for t in exits], "pnl": [-100.0, 3.0, 4.0, 5.0]})
    page = "\n".join(pnl_tables(done, ny("2027-01-05 22:00")))
    assert "| **Today**, Tue 05 Jan | ▲ +$5.00 | 1 | 1 | 0 |" in page
    assert "| **This week**, from Mon 04 Jan | ▲ +$12.00 | 3 | 3 | 0 |" in page
    assert "| **Total**, from Sun 03 Jan | ▼ -$88.00 | 4 | 3 | 1 |" in page
    assert "| **All running** | +$7.00 | +$5.00 | +$12.00 | -$88.00 |" in page
    assert "| Mon 04 Jan | ▲ +$7.00 | -$93.00 | 2 | 0 |" in page and "| 28 Dec to 03 Jan | ▼ -$100.00 | 1 | 0 | 1 |" in page
    assert "| **Total**" in "\n".join(pnl_tables(done.iloc[:0], ny("2027-01-05 22:00")))


def test_opposite_buys_the_other_side_at_its_own_price():
    from ngwx.quarter import buy, opposite
    df = pd.DataFrame({"close": pd.Timestamp("2027-01-04 12:00", tz="UTC"), "asset": "BTC", "ticker": ["a", "b"], "won": [1, 0], "bid5": [0.40, 0.55], "ask5": [0.42, 0.58]})
    first = buy(df, pd.Series([True, False]), 5)
    other = opposite(first, df, 5)
    assert first["side"].tolist() == ["yes", "no"] and other["side"].tolist() == ["no", "yes"]
    assert other["cost"].round(2).tolist() == [0.60, 0.58]
    assert (first["pnl"] / first["contracts"] + other["pnl"] / other["contracts"] < 0).all()      # a pair always loses the gap and fees


def test_retired_strategies_stop_betting_but_stay_on_the_page():
    from ngwx.quarter_live import active, retired
    from ngwx.quarter_page import NAMES, render
    assert "favourite" in active() and not set(active()) & set(retired()) and set(active()) | set(retired()) == set(NAMES)
    now = pd.Timestamp("2027-01-04 12:00", tz="UTC")
    led = pd.DataFrame({"rule": ["favourite", "ties"], "entry": now - pd.Timedelta(minutes=10), "exit": now, "asset": "BTC", "side": "yes", "cost": 0.97,
                        "contracts": 100.0, "wanted": 103.0, "offered": 100.0, "result": ["yes", "no"], "pnl": [2.79, -97.21]})
    page = render(led, led, now, 1.0, {"ties": "1 Jan"})
    assert "# Paper trading: +$2.79 from the" in page and "| The 1 retired strategies | ▼ -$97.21 | 1 | 0 | 1 |" in page
    assert "| Everything, retired included | ▼ -$94.42 | 2 | 1 | 1 |" in page and "| Ties | -$97.21 | 1 | 1 | 1 | retired 1 Jan |" in page


def test_monthly_goals_count_each_bet_once_and_only_finished_months():
    from ngwx.quarter_page import goal_lines
    ny = lambda t: pd.Timestamp(t, tz="America/New_York").tz_convert("UTC")
    done = pd.DataFrame({"exit": [ny("2027-01-31 23:00"), ny("2027-02-01 00:00"), ny("2027-02-01 00:15"), ny("2027-02-01 00:15")],
                         "rule": ["favourite", "hourly_crypto", "favourite", "favourite_90"], "pnl": [150.0, 60.0, 30.0, 999.0]})
    page = "\n".join(goal_lines(done, ny("2027-02-10 12:00")))
    assert "**February so far: +$30.00 of the $500 goal.**" in page          # January's $210 met the first goal
    assert "| January 2027 | +$210.00 | $200 | reached |" in page and "| February 2027 | +$30.00 | $500 | 10 of 28 days |" in page
    early = "\n".join(goal_lines(done, ny("2027-01-31 23:30")))
    assert "of the $200 goal" in early and "reached" not in early
