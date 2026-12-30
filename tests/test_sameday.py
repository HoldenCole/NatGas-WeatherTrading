import numpy as np
import pandas as pd

from ngwx.sameday import calibrated_days, day_minimum, low_distribution, parse_report


def test_parse_report_reads_temperature_and_six_hour_minimum():
    t, lo = parse_report("KNYC 090551Z AUTO 30005KT 10SM CLR 14/01 A2998 RMK AO2 SLP144 T01440011 10178 20144 53011 $")
    assert np.isclose(t, 57.92) and np.isclose(lo, 57.92)
    t, lo = parse_report("KMDW 121253Z 30005KT 10SM CLR M12/M15 A2998 RMK AO2 SLP144 T11171150 11100 21133")
    assert np.isclose(t, 10.94) and np.isclose(lo, 8.06)
    assert np.isnan(parse_report("KNYC 090651Z AUTO 14/01 A2998 RMK AO2 SLP144 T01440011")[1])
    assert np.isnan(parse_report("KMDW 121253Z 20020G28KT 20/10 A2998 RMK AO2 PK WND 20028/1215 T02000100")[1])


def test_day_minimum_ignores_windows_reaching_before_the_day():
    at = pd.Timestamp
    d = pd.DataFrame({"valid": [at("2026-03-10 05:51"), at("2026-03-10 11:51"), at("2026-03-10 14:51")],
                      "temp": [50.0, 45.0, 55.0], "low6": [40.0, 44.0, np.nan]})
    assert day_minimum(d, at("2026-03-10 05:00"), at("2026-03-10 15:00")) == 44.0
    assert day_minimum(d, at("2026-03-10 05:00"), at("2026-03-10 11:00")) == 50.0      # nothing from the future


def test_low_distribution_sums_to_one_and_respects_the_reading_so_far():
    exact = {0: 1.0}
    warm = low_distribution(40.2, 60, 2, exact)
    assert np.isclose(sum(warm.values()), 1) and warm[40] > 0.999 and max(warm) == 40
    cold = low_distribution(40.2, 30, 2, exact)
    assert cold[40] < 0.001 and np.isclose(sum(p for k, p in cold.items() if k <= 30), 0.6, atol=0.02)


def test_calibration_uses_only_results_two_days_old():
    dates = pd.date_range("2025-01-01", periods=120)
    days = pd.DataFrame({"station": "KNYC", "date": dates, "hour": 10, "so_far": 40.0, "rest_actual": 50.0, "rest_fc": 50.0})
    off = pd.DataFrame({"station": "KNYC", "date": dates, "low": 40.0})
    a = calibrated_days(days, off).set_index("date")
    late = days.assign(rest_actual=days["rest_actual"].where(days["date"] < dates[-2], 90.0))
    off2 = off.assign(low=off["low"].where(off["date"] < dates[-2], 38.0))
    b = calibrated_days(late, off2).set_index("date")
    assert a.loc[dates[-1], "rest_mean"] == b.loc[dates[-1], "rest_mean"] == 50
    assert a.loc[dates[-1], "m0"] == b.loc[dates[-1], "m0"]


def test_rest_of_day_forecast_starts_from_the_current_reading():
    from ngwx.sameday import rest_of_day_forecast
    at = pd.Timestamp
    run = pd.DataFrame({"ftime": [at("2026-03-10 18:00"), at("2026-03-11 00:00"), at("2026-03-11 06:00")], "tmp": [60.0, 50.0, 44.0]})
    assert rest_of_day_forecast(run, at("2026-03-10 15:00"), at("2026-03-11 00:00"), 40.0) == 40.0
    assert np.isclose(rest_of_day_forecast(run, at("2026-03-10 15:00"), at("2026-03-11 05:00"), 52.0), 45.0)
    assert np.isnan(rest_of_day_forecast(run, at("2026-03-10 15:00"), at("2026-03-11 07:00"), 52.0))
