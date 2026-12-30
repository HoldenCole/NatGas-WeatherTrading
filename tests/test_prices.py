from datetime import date

import pandas as pd

from ngwx.sources.prices import ng_expiry, roll_adjusted_returns
from ngwx.sources.storage import add_features


def test_expiry_is_three_business_days_before_delivery_month():
    assert ng_expiry(2024, 3) == date(2024, 2, 27)
    assert ng_expiry(2023, 12) == date(2023, 11, 28)


def test_roll_day_uses_yesterdays_second_contract():
    idx = pd.to_datetime(["2024-02-26", "2024-02-27", "2024-02-28"])
    r = roll_adjusted_returns(pd.Series([1.0, 1.1, 2.2], idx), pd.Series([1.9, 2.0, 2.5], idx))
    assert round(r.iloc[1], 6) == 0.1
    assert round(r.iloc[2], 6) == 0.1        # 2.2 / 2.0, not 2.2 / 1.1


def test_storage_is_stamped_after_publication():
    s = pd.Series([100.0, 90.0], pd.to_datetime(["2024-01-05", "2024-01-12"]))
    f = add_features(s)
    assert f["release"].iloc[1] == pd.Timestamp("2024-01-19")
    assert f["change"].iloc[1] == -10
