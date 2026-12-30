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


def test_spread_never_loses_more_than_budget():
    from ngwx.highrisk import spread_trade
    for move in (-0.6, -0.1, 0.0, 0.1, 0.9):
        for kind in (1, -1):
            n, pnl = spread_trade(kind, move, 10, 0.6, 0.6)
            assert n >= 1 and pnl >= -200


def test_revision_compares_the_same_days_and_skips_gaps():
    from ngwx.features import revision
    rows = []
    for run, bump in (("2025-01-01", 0), ("2025-01-02", 2), ("2025-01-04", 9)):
        r = pd.Timestamp(run)
        rows += [{"runtime": r + pd.Timedelta(hours=13), "date": r + pd.Timedelta(days=k), "hdd": 20.0 + bump, "cdd": 0.0}
                 for k in range(1, 11)]
    out = revision(pd.DataFrame(rows))
    assert list(out.index) == [pd.Timestamp("2025-01-02")]       # Jan 4 has no Jan 3 run to compare with
    assert out.iloc[0] == 16.0


def test_overnight_revision_uses_previous_session_and_same_days():
    from ngwx.features import overnight_revision

    def run(day, hour, level):
        r = pd.Timestamp(day)
        return pd.DataFrame([{"runtime": r + pd.Timedelta(hours=hour), "date": r + pd.Timedelta(days=k),
                              "hdd": float(level), "cdd": 0.0} for k in range(1, 11)])
    fri, mon = "2025-01-10", "2025-01-13"
    out = overnight_revision(run(mon, 7, 23), run(fri, 13, 20), pd.to_datetime([fri, mon]))
    assert out.to_dict() == {pd.Timestamp(mon): 18.0}
