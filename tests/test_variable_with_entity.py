"""Variable power for an appliance that has an on/off entity (issue #26)."""

from engine import DeviceSpec, Disaggregator, Edge, PowerMode


def make():
    spec = DeviceSpec(
        "dw", "Dishwasher", power_levels_w=(2200.0,), has_state=True,
        power_mode=PowerMode.VARIABLE,
    )
    return Disaggregator([spec])


def power(diss):
    return diss.snapshot()["dw"].power_w


def test_follows_the_steps_while_the_entity_is_on():
    diss = make()
    diss.on_state("dw", True, 0.0)
    assert diss.on_edge(Edge(100.0, 2110.0)) == "dw"
    assert power(diss) == 2110.0
    assert diss.on_edge(Edge(2000.0, -2110.0)) == "dw"
    assert power(diss) == 0.0
    diss.on_state("dw", False, 3000.0)
    assert power(diss) == 0.0


def test_steps_while_off_are_not_its_own():
    diss = make()
    assert diss.on_edge(Edge(100.0, 2110.0)) is None


def test_a_step_beyond_its_maximum_is_left_to_others():
    diss = make()
    diss.on_state("dw", True, 0.0)
    assert diss.on_edge(Edge(100.0, 4000.0)) is None


def test_off_resets_the_level():
    diss = make()
    diss.on_state("dw", True, 0.0)
    diss.on_edge(Edge(100.0, 2110.0))
    diss.on_state("dw", False, 500.0)
    diss.on_state("dw", True, 900.0)
    assert power(diss) == 0.0
