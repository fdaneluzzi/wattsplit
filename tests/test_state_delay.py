"""An on/off entity that reports well after the power changed (issue #27)."""

from engine import DeviceSpec, Disaggregator, Edge, PowerMode


def make(delay):
    spec = DeviceSpec(
        "hp", "Heat pump", power_levels_w=(2035.0,), has_state=True,
        power_mode=PowerMode.KNOWN, state_delay_s=delay,
    )
    return Disaggregator([spec])


def test_late_entity_takes_the_step_before_it():
    diss = make(120.0)
    diss.on_edge(Edge(1000.0, 1940.0))
    diss.on_state("hp", True, 1091.0)
    assert diss.snapshot()["hp"].is_on
    assert diss._on_since["hp"] == 1000.0
    assert not diss.discovery._edges  # the step is no longer an unknown load
    diss.on_edge(Edge(2000.0, -1940.0))
    diss.on_state("hp", False, 2090.0)
    assert not diss.discovery._edges
    assert diss._on_intervals["hp"] == [(1000.0, 2000.0)]


def test_without_delay_nothing_changes():
    diss = make(0.0)
    diss.on_edge(Edge(1000.0, 1940.0))
    diss.on_state("hp", True, 1091.0)
    assert len(diss.discovery._edges) == 1
    assert diss._on_since["hp"] == 1091.0


def test_two_fitting_steps_take_none():
    diss = make(120.0)
    diss.on_edge(Edge(1000.0, 1940.0))
    diss.on_edge(Edge(1050.0, 2100.0))
    diss.on_state("hp", True, 1091.0)
    assert len(diss.discovery._edges) == 2
    assert diss._on_since["hp"] == 1091.0


def test_a_step_of_another_size_is_left_alone():
    diss = make(120.0)
    diss.on_edge(Edge(1000.0, 500.0))
    diss.on_state("hp", True, 1091.0)
    assert len(diss.discovery._edges) == 1
