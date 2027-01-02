"""A pulse train of a variable appliance reads as one steady use (issue #5)."""

from engine import DeviceSpec, Disaggregator, Edge, PowerMode


def make():
    spec = DeviceSpec("hob", "Hob", power_levels_w=(7350.0,), power_mode=PowerMode.VARIABLE)
    return Disaggregator([spec])


def feed_pulses(diss, n, start=100.0, on_s=10.0, off_s=10.0, watts=2000.0):
    t = start
    for _ in range(n):
        diss.on_edge(Edge(t, watts))
        diss.on_edge(Edge(t + on_s, -watts))
        t += on_s + off_s
    return t


def est(diss):
    return diss.snapshot()["hob"]


def test_a_pulse_train_shows_its_average_and_stays_on():
    diss = make()
    end = feed_pulses(diss, 5)  # 50 % duty
    diss._now = end - 10.0 + 5.0  # 5 s after the last fall
    e = est(diss)
    assert e.is_on
    assert 900.0 <= e.power_w <= 1200.0


def test_the_session_ends_after_the_quiet_gap():
    diss = make()
    end = feed_pulses(diss, 5)
    diss._now = end - 10.0 + 200.0
    assert not est(diss).is_on
    assert est(diss).power_w == 0.0


def test_two_pulses_are_not_a_session():
    diss = make()
    end = feed_pulses(diss, 2)
    diss._now = end - 10.0 + 5.0
    assert not est(diss).is_on


def test_a_long_run_reads_as_it_is():
    diss = make()
    diss.on_edge(Edge(100.0, 2000.0))
    diss._now = 400.0
    assert est(diss).power_w == 2000.0
    diss.on_edge(Edge(500.0, -2000.0))
    assert not est(diss).is_on
