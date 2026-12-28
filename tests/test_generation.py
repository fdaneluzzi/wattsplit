"""A solar inverter without a reading: asleep, or lost?"""

from engine import IdleGeneration


def test_an_inverter_that_is_offline_at_night_produces_nothing():
    assert IdleGeneration().read("pv", None, sun_down=True) == 0.0  # also right after a restart


def test_an_inverter_lost_in_daylight_is_missing_not_zero():
    pv = IdleGeneration()
    assert pv.read("pv", None, sun_down=False) is None
    assert pv.read("pv", 600.0, sun_down=False) == 600.0
    assert pv.read("pv", None, sun_down=False) is None


def test_an_inverter_that_faded_out_stays_at_zero_until_it_is_back():
    pv = IdleGeneration()
    pv.read("pv", 8.0, sun_down=False)
    assert pv.read("pv", None, sun_down=False) == 0.0  # dusk
    assert pv.read("pv", None, sun_down=True) == 0.0
    assert pv.read("pv", None, sun_down=False) == 0.0  # dawn, still too dark for it
    assert pv.read("pv", 15.0, sun_down=False) == 15.0


def test_inverters_are_judged_one_by_one():
    pv = IdleGeneration()
    pv.read("roof", 900.0, sun_down=False)
    pv.read("balcony", 5.0, sun_down=False)
    assert pv.read("balcony", None, sun_down=False) == 0.0
    assert pv.read("roof", None, sun_down=False) is None
