import pandas as pd

from ngwx.sources.forecasts import daily_extremes, national_degree_days


def test_midnight_utc_high_belongs_to_previous_day():
    raw = pd.DataFrame({"runtime": ["2025-01-10 19:00:00"] * 2,
                        "ftime": ["2025-01-11 12:00:00", "2025-01-12 00:00:00"], "txn": [29, 36], "xnd": [2, 3]})
    d = daily_extremes(raw)
    assert len(d) == 1 and d["date"].iloc[0] == pd.Timestamp("2025-01-11")
    assert (d["low"].iloc[0], d["high"].iloc[0]) == (29, 36)


def test_missing_station_gives_no_national_value():
    def st(days):
        return pd.DataFrame({"runtime": pd.Timestamp("2025-01-10 13:00"), "date": pd.to_datetime(days),
                             "high": 40.0, "low": 20.0})
    r = national_degree_days({"A": st(["2025-01-11", "2025-01-12"]), "B": st(["2025-01-11"])}, {"A": 0.5, "B": 0.5})
    assert list(r["date"]) == [pd.Timestamp("2025-01-11")]
    assert r["hdd"].iloc[0] == 35


def test_relabelled_cycle_is_kept_once_per_day():
    from ngwx.sources.forecasts import select_runs
    d = pd.DataFrame({"runtime": ["2026-05-01 18:00:00", "2026-05-01 19:00:00", "2026-05-02 18:00:00", "2026-05-02 12:00:00"]})
    assert list(select_runs(d, 19)["runtime"]) == ["2026-05-01 19:00:00", "2026-05-02 18:00:00"]
