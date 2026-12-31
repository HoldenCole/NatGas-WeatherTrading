import pandas as pd
import pytest

from ngwx import quarter_forward as f


def test_only_finished_unsaved_days_are_collected(tmp_path, monkeypatch):
    monkeypatch.setattr(f, "FORWARD", tmp_path)
    (tmp_path / "2026-12-31.csv.gz").touch()
    assert f.missing(pd.Timestamp("2027-01-03 22:00", tz="UTC")) == ["2027-01-01", "2027-01-02"]
    assert len(f.DAYS) == 30 and f.missing(pd.Timestamp("2027-03-01", tz="UTC"))[-1] == "2027-01-29"


def test_score_refuses_until_every_day_is_saved(tmp_path, monkeypatch):
    monkeypatch.setattr(f, "FORWARD", tmp_path)
    with pytest.raises(SystemExit, match="Not scored"):
        f.score()


def test_few_losses_chance_treats_a_slot_as_one_bet():
    one = pd.DataFrame({"exit": pd.date_range("2027-01-01", periods=50, freq="15min").repeat(10), "cost": 0.98, "pnl": 1.0})
    many = one.assign(exit=range(500))
    assert f.few_losses_chance(one) == pytest.approx(0.98 ** 50, abs=0.02) and f.few_losses_chance(many) < 0.001
