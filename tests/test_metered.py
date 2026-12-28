"""Steps left over by a metered appliance that reports later than the meter."""

import pytest
from engine import Edge, MeteredLag


def run(edges, metered, until=100):
    """``metered(t)``: what is subtracted from channel ``c``, sampled every 2 s."""
    lag, out = MeteredLag(hold_s=20.0), []
    for t in range(0, until, 2):
        lag.observe(t, {"a": 0.0, "c": metered(t)})
        for edge in edges:
            if edge.seen_ts == t:
                lag.hold(edge)
        out += lag.release(t)
    return out


def step(ts, delta_w, channel="c"):
    return Edge(ts, delta_w, ts + 6, ((channel, delta_w),))


@pytest.mark.parametrize("late", [2, 6, 10, 16])
def test_a_late_plug_leaves_no_steps(late):
    on = 40 + late
    edges = [step(40, 2050.0), step(on, -2050.0)]
    assert run(edges, lambda t: 2000.0 if t >= on else 3.0) == []


def test_a_real_load_is_kept_with_its_own_time():
    (edge,) = run([step(40, 1500.0)], lambda t: 80.0)
    assert (edge.ts, edge.delta_w) == (40, 1500.0)
    assert edge.seen_ts >= 60


def test_a_load_of_another_size_or_phase_is_not_taken_for_the_plug():
    def plug(t):
        return 2000.0 if t >= 44 else 0.0

    assert len(run([step(40, 1200.0)], plug)) == 1
    assert len(run([step(40, 2000.0, "a")], plug)) == 1


def test_only_the_explained_part_of_a_step_is_dropped():
    both = Edge(40, 2500.0, 46, (("a", 500.0), ("c", 2000.0)))
    (edge,) = run([both], lambda t: 2000.0 if t >= 44 else 0.0)
    assert (edge.delta_w, edge.parts) == (500.0, (("a", 500.0),))
