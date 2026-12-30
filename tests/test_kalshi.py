from ngwx.sources.kalshi import strikes


def test_missing_strikes_are_rebuilt_from_the_label():
    s = lambda label: strikes({"strike_type": None, "yes_sub_title": label})
    assert s("70° to 71°") == {"strike_type": "between", "floor_strike": 70, "cap_strike": 71}
    assert s("84° or above") == {"strike_type": "greater", "floor_strike": 83}
    assert s("37° or below") == {"strike_type": "less", "cap_strike": 38}
    assert strikes({"strike_type": "less", "yes_sub_title": "37° or below"}) == {}
