from datetime import datetime, timezone

from ngwx.record import level_rows, tomorrow

M = {"ticker": "T", "strike_type": "between", "floor_strike": 44, "cap_strike": 45}


def test_each_level_is_a_row():
    r = level_rows(M, {"yes_dollars": [["0.5100", "12.00"]], "no_dollars": [["0.4800", "73.15"], ["0.4900", "3.01"]]})
    assert [(x["side"], x["price"], x["contracts"]) for x in r] == [("yes", 0.51, 12.0), ("no", 0.48, 73.15), ("no", 0.49, 3.01)]
    assert r[0]["floor_strike"] == 44


def test_empty_book_is_still_recorded():
    assert [x["side"] for x in level_rows(M, {"yes_dollars": None, "no_dollars": []})] == [None]


def test_late_run_still_records_the_same_day():
    days = {tomorrow(datetime(2026, 12, d, h, 7, tzinfo=timezone.utc)).day for d, h in ((30, 22), (31, 1))}
    assert days == {31}
