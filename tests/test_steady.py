import math

import numpy as np
import pandas as pd
import pytest

from ngwx.steady import bounds, bucket_prob, calibrate, steady_trades, taker_fee


def test_fee_matches_schedule():
    assert taker_fee(100, 0.50) == 1.75
    assert taker_fee(1, 0.50) == 0.02


def test_buckets_cover_everything_once():
    ks = [("less", None, 41), ("between", 41, 42), ("between", 43, 44), ("between", 45, 46), ("greater", 46, None)]
    assert sum(bucket_prob(*bounds(*k), 43.7, 2.1) for k in ks) == pytest.approx(1)


def row(**kw):
    base = dict(date=pd.Timestamp("2025-01-11"), station="KNYC", ticker="T", yes_bid=0.30, yes_ask=0.32, p=0.60, won=1)
    return pd.DataFrame([{**base, **kw}])


def test_buys_at_ask_and_pays_fee():
    t = steady_trades(row(), 0.05, 1.0).iloc[0]
    assert t["side"] == "yes" and t["cost"] == 0.32
    assert t["pnl"] == pytest.approx(t["contracts"] * 0.68 - taker_fee(t["contracts"], 0.32))
    assert t["contracts"] * t["cost"] <= 50


@pytest.mark.parametrize("bid,ask", [(0, 0.32), (0.3, 1.0), (0, 1)])
def test_one_sided_book_is_skipped(bid, ask):
    assert steady_trades(row(yes_bid=bid, yes_ask=ask, p=0.99), 0.05, 1.0).empty


def test_calibration_ignores_the_last_two_days():
    days = pd.date_range("2025-01-01", periods=130)
    rng = np.random.default_rng(0)
    fc = pd.DataFrame({"station": "KNYC", "date": days, "high": 50.0, "high_sd": 2.0})
    obs = pd.DataFrame({"station": "KNYC", "date": days, "high": 50 + rng.normal(1, 2, 130)})
    a = calibrate(fc, obs).set_index("date").loc[days[-1]]
    obs.loc[obs.index[-2:], "high"] = 500
    b = calibrate(fc, obs).set_index("date").loc[days[-1]]
    assert a["mean"] == b["mean"] and a["sd"] == b["sd"]


def test_longshot_sells_one_cheap_bucket_per_city_day():
    from ngwx.steady import longshot_trades
    m = pd.concat([row(ticker="A", yes_bid=0.05, yes_ask=0.07, won=0), row(ticker="B", yes_bid=0.12, yes_ask=0.14, won=0),
                   row(ticker="C", yes_bid=0.60, yes_ask=0.62, won=1)], ignore_index=True)
    t = longshot_trades(m, 0.20)
    assert list(t["ticker"]) == ["B"] and t["cost"].iloc[0] == 0.88 and t["pnl"].iloc[0] > 0


def test_redrawn_outcomes_follow_prices_with_one_winner():
    from ngwx.steady import redraw_outcomes
    m = pd.concat([row(ticker="A", yes_bid=0.19, yes_ask=0.21), row(ticker="B", yes_bid=0.79, yes_ask=0.81)], ignore_index=True)
    rng = np.random.default_rng(0)
    draws = np.array([redraw_outcomes(m, rng).to_numpy() for _ in range(2000)])
    assert (draws.sum(axis=1) == 1).all()
    assert draws[:, 0].mean() == pytest.approx(0.2, abs=0.03)


def test_low_calibration_uses_low_columns():
    days = pd.date_range("2025-01-01", periods=130)
    fc = pd.DataFrame({"station": "KNYC", "date": days, "high": 90.0, "high_sd": 9.0, "low": 30.0, "low_sd": 2.0})
    rng = np.random.default_rng(0)
    obs = pd.DataFrame({"station": "KNYC", "date": days, "high": 90.0, "low": 30 + rng.normal(0, 2, 130)})
    assert abs(calibrate(fc, obs, "low")["mean"].iloc[-1] - 30) < 1


def test_resting_orders_fill_only_from_worse_prices_in_time():
    from ngwx.steady import maker_trades
    day = pd.Timestamp("2026-03-10")
    m = pd.DataFrame([{"ticker": "T", "date": day, "station": "KNYC", "yes_bid": 0.40, "yes_ask": 0.50, "won": 1}])
    at = lambda s: pd.Timestamp(s, tz="UTC")
    tape = pd.DataFrame([
        ("T", at("2026-03-09 22:30"), "no", 0.40, 99.0),       # at our price: we may be behind others, no fill
        ("T", at("2026-03-09 23:00"), "no", 0.38, 7.0),        # through our price: fills 7 Yes
        ("T", at("2026-03-09 23:10"), "yes", 0.55, 80.0),      # through our offer: fills 50 No, the cap
        ("T", at("2026-03-10 03:00"), "no", 0.30, 20.0),       # after a 2-hour order was cancelled
    ], columns=["ticker", "time", "taker", "yes_price", "count"])
    t = maker_trades(m, tape, 0.03, 0.0, 2).set_index("side")
    assert t.loc["yes", "contracts"] == 7 and t.loc["no", "contracts"] == 50
    assert np.isclose(t.loc["yes", "pnl"], 7 * 0.60) and np.isclose(t.loc["no", "pnl"], -50 * 0.50)
    assert maker_trades(m, tape, 0.03, 0.0, 8).set_index("side").loc["yes", "contracts"] == 27
    assert maker_trades(m, tape, 0.03, 0.01, 2).set_index("side").loc["yes", "contracts"] == 50
    assert maker_trades(m, tape, 0.12, 0.0, 2).empty


def test_both_daily_low_ideas_hold_back_from_july():
    from ngwx.evaluate import split
    d = pd.DataFrame({"date": pd.to_datetime(["2026-06-30", "2026-07-01"])})
    for name in ("lows", "maker", "sameday"):
        assert split(name, d, False)["date"].tolist() == [pd.Timestamp("2026-06-30")]
