import pandas as pd

from ngwx.backtest import apply_stop, size_position


def test_small_budget_uses_ung_and_large_uses_micro():
    assert size_position(100, 3.0, 10.0, 0.04, 5, 3500)[0] == "UNG"
    assert size_position(2000, 3.0, 10.0, 0.04, 5, 3500) == ("MNG", 3)


def test_ung_never_exceeds_capital():
    assert size_position(100, 3.0, 10.0, 0.001, 1, 3500) != ("MNG", 0)
    unit, n = size_position(1, 3.0, 10.0, 0.0001, 1, 3500)
    assert unit == "MNG" or n * 10 <= 3500


def test_stop_blocks_later_trades():
    d = pd.to_datetime(["2025-01-01", "2025-01-02", "2025-01-05"])
    t = pd.DataFrame({"entry": d, "exit": d + pd.Timedelta(days=1), "pnl": [-300.0, -300.0, 900.0]})
    assert len(apply_stop(t, 500)) == 2
    assert len(apply_stop(t, 5000)) == 3
