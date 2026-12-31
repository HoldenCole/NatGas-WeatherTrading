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
    n = 54
    assert np.isclose(t.loc[0, "pnl"], n * 0.08 - np.ceil(7 * n * 0.92 * 0.08) / 100)
    assert np.isclose(t.loc[1, "pnl"], -125 * 0.40 - np.ceil(7 * 125 * 0.24) / 100)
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
