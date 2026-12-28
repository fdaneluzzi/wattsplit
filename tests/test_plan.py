import pytest
from engine import (
    Sources,
    channel_values,
    choose_plan,
    consumption_w,
)


def periods(**by_sensor):
    return lambda sensor: by_sensor.get(sensor)


def reader(**values):
    return lambda sensor: values.get(sensor)


def test_slow_inverter_next_to_a_fast_meter_becomes_evidence_not_part_of_detection():
    src = Sources(grid=("grid1",), generation=("inv1",))
    plan = choose_plan(src, periods(grid1=15, inv1=61))

    assert plan.kind == "grid" and plan.detect == ("grid",)
    assert plan.sensors_of("grid") == ("grid1",)
    assert plan.evidence == ("inv1",)


def test_equally_fast_generation_is_composed_into_the_detection_signal():
    src = Sources(grid=("grid1",), generation=("inv1",), battery=("bat",))
    plan = choose_plan(src, periods(grid1=15, inv1=15, bat=20))

    assert plan.kind == "composed" and plan.detect == ("composed",)
    assert plan.sensors_of("composed") == ("grid1", "inv1", "bat")
    assert plan.evidence == ()  # already inside the signal


def test_unknown_rates_do_not_compose_until_they_are_measured():
    src = Sources(grid=("grid1",), generation=("inv1",))
    assert choose_plan(src, periods()).kind == "grid"


def test_several_solar_systems_and_a_battery_are_all_evidence():
    src = Sources(grid=("grid1",), generation=("inv1", "inv2"), battery=("bat",))
    plan = choose_plan(src, periods(grid1=15, inv1=61, inv2=120, bat=30))

    assert plan.kind == "grid"
    assert set(plan.evidence) == {"inv1", "inv2", "bat"}


def test_two_utility_meters_are_two_channels():
    src = Sources(grid=("meterA", "meterB"))
    plan = choose_plan(src, periods(meterA=15, meterB=15))

    assert plan.detect == ("meterA", "meterB")
    assert plan.sensors_of("meterB") == ("meterB",)


def test_load_sensors_are_the_channels_and_evidence_is_opt_in():
    src = Sources(load=("a", "b", "c"), generation=("inv1",))
    assert choose_plan(src, periods()).detect == ("a", "b", "c")
    assert choose_plan(src, periods()).evidence == ()
    assert choose_plan(src, periods(), evidence=["inv1"]).evidence == ("inv1",)
    # a sensor already inside the detection signal is never also evidence
    assert choose_plan(src, periods(), evidence=["a", "inv1"]).evidence == ("inv1",)


def test_a_ready_made_house_sensor_is_a_single_channel():
    plan = choose_plan(Sources(house="casa", grid=("g",)), periods())
    assert plan.kind == "house" and plan.detect == ("house",)


def test_consumption_is_rebuilt_from_grid_generation_and_battery():
    src = Sources(grid=("g",), generation=("s1", "s2"), battery=("b",))
    read = reader(g=-800.0, s1=1500.0, s2=900.0, b=-200.0)  # exporting, battery charging
    assert consumption_w(src, read) == pytest.approx(1400.0)


def test_inverted_grid_meters_are_corrected():
    src = Sources(grid=("g",), generation=("s",), invert_grid=True)
    assert consumption_w(src, reader(g=-300.0, s=1000.0)) == pytest.approx(1300.0)


def test_consumption_prefers_house_then_load_sum_and_waits_for_missing_sensors():
    assert consumption_w(Sources(house="h", load=("a",)), reader(h=700.0, a=1.0)) == 700.0
    assert consumption_w(Sources(load=("a", "b")), reader(a=100.0, b=250.0)) == 350.0
    assert consumption_w(Sources(load=("a", "b")), reader(a=100.0)) is None
    assert consumption_w(Sources(grid=("g",), generation=("s",)), reader(g=5.0)) is None


def test_channel_values_skip_unavailable_channels_and_correct_signs():
    src = Sources(load=("a", "b"))
    plan = choose_plan(src, periods())
    assert channel_values(plan, src, reader(a=120.0)) == {"a": 120.0}

    src = Sources(grid=("g1", "g2"), invert_grid=True)
    plan = choose_plan(src, periods())
    assert channel_values(plan, src, reader(g1=-400.0, g2=250.0)) == {"g1": 400.0, "g2": -250.0}

    src = Sources(grid=("g",), generation=("s",))
    plan = choose_plan(src, periods(g=15, s=15))
    assert plan.kind == "composed"
    assert channel_values(plan, src, reader(g=-200.0, s=900.0)) == {"composed": 700.0}


def test_nested_meters_are_counted_once():
    from engine import metered_total

    # a metered plug (100 W) feeding a strip with two metered outlets (30 W + 20 W)
    values = {"plug": 100.0, "a": 30.0, "b": 20.0, "lamp": 10.0}
    parents = {"a": "plug", "b": "plug"}
    assert metered_total(values, parents) == 110.0
    assert metered_total(values, {}) == 160.0  # without a parent, the old double count


def test_a_parent_that_lags_its_children_does_not_go_negative():
    from engine import metered_total

    assert metered_total({"plug": 40.0, "a": 30.0, "b": 20.0}, {"a": "plug", "b": "plug"}) == 50.0


def test_a_parent_that_is_not_reading_leaves_the_children_counted():
    from engine import metered_total

    assert metered_total({"a": 30.0}, {"a": "plug"}) == 30.0


PHASES = ("a", "b", "c")


def test_a_metered_appliance_is_taken_off_its_own_phase_only():
    from engine import metered_by_channel

    values = {"dishwasher": 2000.0, "fridge": 80.0}
    phase_of = {"dishwasher": "c", "fridge": "a"}
    assert metered_by_channel(values, {}, phase_of, PHASES) == {"a": 80.0, "b": 0.0, "c": 2000.0}


def test_a_metered_appliance_without_a_known_phase_is_not_guessed():
    from engine import metered_by_channel

    # none set, or set to a sensor that is no longer a detection channel
    for phase_of in ({}, {"dishwasher": "gone"}):
        assert metered_by_channel({"dishwasher": 2000.0}, {}, phase_of, PHASES) == dict.fromkeys(PHASES, 0.0)


def test_with_one_channel_every_metered_appliance_is_inside_it():
    from engine import metered_by_channel

    values = {"dishwasher": 2000.0, "fridge": 80.0}
    assert metered_by_channel(values, {}, {"fridge": "a"}, ("grid",)) == {"grid": 2080.0}


def test_nested_meters_share_the_phase_of_the_outer_one_and_are_counted_once():
    from engine import metered_by_channel, metered_phases

    values = {"strip": 100.0, "pc": 60.0}
    parents = {"pc": "strip"}
    for phase_of in ({"strip": "b"}, {"strip": "b", "pc": "a"}):
        phases = metered_phases(list(values), parents, phase_of)
        assert phases == {"strip": "b", "pc": "b"}
        assert metered_by_channel(values, parents, phases, PHASES) == {"a": 0.0, "b": 100.0, "c": 0.0}
    # only the inner one says where it is: the outer one stays unknown
    assert metered_phases(list(values), parents, {"pc": "b"}) == {"pc": "b"}


def test_appliances_that_name_each_other_as_parent_do_not_hang():
    from engine import metered_phases

    assert metered_phases(["a", "b"], {"a": "b", "b": "a"}, {"a": "x"}) == {"a": "x", "b": "x"}
