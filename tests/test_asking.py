"""Silent metered appliances (#40) and what the Next step hint counts (#39)."""

from types import SimpleNamespace

from engine.asking import askable, is_stale


def load(count=5, level=300.0, coherent=True, duration=600.0, name="a"):
    return SimpleNamespace(
        name=name, count=count, level_w=level, coherent=coherent, median_duration_s=duration
    )


def test_silent_house_sensor_goes_stale_after_the_limit():
    assert not is_stale(899, 900, metered=False)
    assert is_stale(901, 900, metered=False)


def test_silent_metered_appliance_never_goes_stale():
    assert not is_stale(3600 * 24, 900, metered=True)


def test_hint_counts_only_what_repairs_asks():
    seen = [
        load(name="ok"),
        load(count=2, name="twice"),
        load(level=100, name="small"),
        load(coherent=False, name="spread"),
        load(name="ignored"),
    ]
    asked = askable(seen, lambda c: c.name == "ignored", min_count=3, min_level_w=150)
    assert [c.name for c in asked] == ["ok"]


def test_biggest_first():
    small, big = load(level=200, name="s"), load(level=2000, name="b")
    asked = askable([small, big], lambda c: False, min_count=3, min_level_w=150)
    assert [c.name for c in asked] == ["b", "s"]
