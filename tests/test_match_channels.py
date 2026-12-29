"""Matching a step by the phase it is on (issue #25)."""

from engine import DeviceSpec, Disaggregator, Edge, PowerMode


def specs():
    return [
        DeviceSpec("hob", "Hob", power_levels_w=(1800.0,), power_mode=PowerMode.KNOWN,
                   match_channels=("l1",)),
        DeviceSpec("kettle", "Kettle", power_levels_w=(1900.0,), power_mode=PowerMode.KNOWN,
                   match_channels=("l3",)),
    ]


def test_same_power_is_told_apart_by_phase():
    diss = Disaggregator(specs())
    assert diss.on_edge(Edge(100.0, 1850.0, parts=(("l3", 1850.0),))) == "kettle"
    assert diss.on_edge(Edge(200.0, 1850.0, parts=(("l1", 1850.0),))) == "hob"


def test_wrong_phase_matches_nobody():
    diss = Disaggregator(specs())
    assert diss.on_edge(Edge(100.0, 1850.0, parts=(("l2", 1850.0),))) is None


def test_without_selection_or_breakdown_nothing_changes():
    diss = Disaggregator([DeviceSpec("hob", "Hob", power_levels_w=(1800.0,), power_mode=PowerMode.KNOWN)])
    assert diss.on_edge(Edge(100.0, 1800.0, parts=(("l2", 1800.0),))) == "hob"
    diss = Disaggregator(specs())
    assert diss.on_edge(Edge(100.0, 1800.0)) is not None
