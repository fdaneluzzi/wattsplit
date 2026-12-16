import pytest
from engine import (
    DeviceSpec,
    Disaggregator,
    Edge,
    EdgeLog,
    PowerMode,
    StepDetector,
    replay,
)
from sim import (
    DT,
    Load,
    aggregate,
    busy_ac_house,
    run,
)


def test_mode_defaults_follow_declared_levels():
    assert DeviceSpec("a", "a", has_state=True).mode is PowerMode.LEARN
    assert DeviceSpec("a", "a", (900,), has_state=True).mode is PowerMode.PRIOR
    assert DeviceSpec("a", "a", (5500,)).mode is PowerMode.KNOWN
    assert DeviceSpec("a", "a").mode is PowerMode.LEARN
    pinned = DeviceSpec("a", "a", (900,), has_state=True, power_mode=PowerMode.PINNED)
    assert pinned.mode is PowerMode.PINNED


def _ac_cycles(watts: float, n: int = 6):
    loads, events = [], []
    for k in range(n):
        start = 300 + k * 900
        loads.append(Load(start, start + 400, watts))
        events += [(start, "ac", True), (start + 400, "ac", False)]
    return loads, events


def test_step_consensus_learns_a_small_ac_in_a_busy_single_channel_house():
    right, confident_wrong = 0, []
    for seed in range(1, 31):
        samples, events = busy_ac_house(seed)
        diss = Disaggregator([DeviceSpec("ac", "A/C", has_state=True)])
        est = run(samples, diss, events)[-1][1]["ac"]
        learned = diss._state["ac"].learned_w
        if learned and abs(learned - 340) <= 0.2 * 340:
            right += 1
        elif learned is not None and est.confidence > 0.3:
            confident_wrong.append((seed, learned, est.confidence))

    assert right >= 27
    assert not confident_wrong, confident_wrong  # when unsure, it says so


def test_known_state_device_uses_declared_power_and_never_learns():
    ac = DeviceSpec("ac", "A/C", (900,), has_state=True, power_mode=PowerMode.KNOWN)
    loads, events = _ac_cycles(1300)  # real draw differs from the declared 900 W
    hist = run(aggregate(6000, loads), Disaggregator([ac]), events)
    mid = dict(hist)[300.0 + 5 * 900 + 100]["ac"]

    assert mid.is_on and mid.power_w == 900
    assert mid.source == "declared"


def test_prior_mode_moves_from_hint_to_observed_power():
    ac = DeviceSpec("ac", "A/C", (900,), has_state=True)  # PRIOR
    loads, events = _ac_cycles(1100)  # within the 50% band, but not 900
    hist = run(aggregate(6000, loads), Disaggregator([ac]), events)
    mid = dict(hist)[300.0 + 5 * 900 + 100]["ac"]

    assert mid.power_w == pytest.approx(1100, rel=0.05)
    assert mid.source == "learned_from_state"


def test_pinned_value_survives_later_changes():
    ac = DeviceSpec("ac", "A/C", has_state=True)
    diss = Disaggregator([ac])
    loads, events = _ac_cycles(900, n=4)
    run(aggregate(4000, loads), diss, events)
    diss.pin("ac")

    # The device now draws 1500 W (e.g. a dirty filter). Pinned value must hold.
    diss.on_state("ac", True, 10_000.0)
    snap = diss.snapshot()["ac"]
    assert snap.source == "declared"
    assert snap.power_w == pytest.approx(900, rel=0.05)
    assert snap.confidence == 1.0


def _dishwasher_house():
    # Three recurring 4 400 W cycles of ~10 min, plus a one-off kettle.
    loads = [Load(s, s + 600, 4400) for s in (300, 1500, 2700)]
    loads.append(Load(2000, 2080, 1800))
    return aggregate(3600, loads)


def test_latent_device_without_power_waits_then_gets_assigned_a_candidate():
    dishwasher = DeviceSpec("dishwasher", "Dishwasher")  # no power declared
    diss = Disaggregator([dishwasher])
    hist = run(_dishwasher_house(), diss)

    waiting = hist[-1][1]["dishwasher"]
    assert waiting.source == "awaiting_discovery" and not waiting.is_on

    # The inbox shows the recurring load, not the one-off kettle.
    (cand,) = diss.candidates(min_count=2)
    assert cand.level_w == pytest.approx(4400, rel=0.05)
    assert cand.count == 3
    assert cand.median_duration_s == pytest.approx(600, abs=3 * DT)

    diss.assign_candidate("dishwasher", cand.level_w)
    assert diss.candidates(min_count=1)[0].level_w == pytest.approx(1800, rel=0.1)

    # From now on the same load is recognised as the dishwasher.
    later = [(t + 10_000, p) for t, p in aggregate(1400, [Load(300, 900, 4400)])]
    hist = dict(run(later, diss, detector=StepDetector(dt_s=DT)))
    assert hist[10_000.0 + 600]["dishwasher"].is_on
    assert hist[10_000.0 + 600]["dishwasher"].source == "inferred_from_edges"


def test_unmatched_state_step_is_not_lost_to_discovery():
    ac = DeviceSpec("ac", "A/C", (900,), has_state=True)
    diss = Disaggregator([ac])
    run(aggregate(900, [Load(300, 600, 6400)]), diss, [(300, "ac", True)])
    (cand,) = diss.candidates(min_count=1)
    assert cand.level_w == pytest.approx(6400, rel=0.05)


def _logged_run(specs, samples, state_events, log):
    diss = Disaggregator(specs)
    det = StepDetector(dt_s=DT)
    events = sorted(state_events)
    for ts, power in samples:
        while events and events[0][0] <= ts:
            ev_ts, dev, on = events.pop(0)
            diss.on_state(dev, on, ev_ts)
            log.add_state(ev_ts, dev, on)
        for toggle in diss.on_sample(ts, {"total": power}):
            log.add_toggle(toggle)
        if edge := det.update(ts, power):
            log.add_edge(edge, diss.on_edge(edge))
    return diss


def test_replay_from_sqlite_log_reproduces_live_result(tmp_path):
    specs = [
        DeviceSpec("shower", "Shower", (5500,)),
        DeviceSpec("ac", "A/C", has_state=True),
    ]
    ac_loads, ac_events = _ac_cycles(900, n=5)
    samples = aggregate(5200, ac_loads + [Load(1000, 1500, 5500)])

    path = tmp_path / "wattsplit.db"
    log = EdgeLog(path)
    live = _logged_run(specs, samples, ac_events, log)
    log.close()

    reopened = EdgeLog(path)  # survives a restart
    replayed = replay(reopened, specs)

    assert replayed.snapshot() == live.snapshot()
    assert replayed.snapshot()["ac"].power_w == 0  # off at the end
    assert replayed._state["ac"].learned_w == pytest.approx(900, rel=0.05)
    # Early A/C steps, seen before anything was learned, stay unexplained;
    # once it knows its power every later step is claimed.
    unexplained = reopened.edges(unexplained_only=True)
    assert unexplained and all(e.ts < 2400 for e, _ in unexplained)


def test_replay_can_try_a_different_parameter():
    ac = DeviceSpec("ac", "A/C", (900,), has_state=True, power_mode=PowerMode.KNOWN)
    log = EdgeLog()
    # The state flips 30 s before the step shows up (slow meter).
    _logged_run([ac], aggregate(1200, [Load(330, 730, 900)]), [(300, "ac", True)], log)

    strict = replay(log, [ac], match_window_s=10.0)
    lenient = replay(log, [ac], match_window_s=60.0)

    # Too strict: the step is nobody's, and pairs with its fall into a candidate.
    assert strict.candidates(min_count=1)
    # Wide enough: the A/C claims the step, so nothing is left to discover.
    assert not lenient.candidates(min_count=1)


def test_sync_state_sets_on_off_without_creating_a_transition():
    ac = DeviceSpec("ac", "A/C", (900,), has_state=True)
    diss = Disaggregator([ac])
    diss.sync_state("ac", True)
    assert diss.snapshot()["ac"].is_on
    # No state change happened, so a 900 W step is NOT attributed to the A/C.
    assert diss.on_edge(Edge(10.0, 900.0, 12.0)) is None


def test_spec_lookup_reflects_pin_and_assignment():
    ac = DeviceSpec("ac", "A/C", has_state=True)
    dish = DeviceSpec("dish", "Dishwasher")
    diss = Disaggregator([ac, dish])
    assert diss.is_latent("dish") and not diss.is_latent("ac")

    diss.assign_candidate("dish", 4400)
    assert diss.spec("dish").power_levels_w == (4400,)

    loads, events = _ac_cycles(900, n=4)
    run(aggregate(4000, loads), diss, events)
    diss.pin("ac")
    assert diss.spec("ac").mode is PowerMode.PINNED
    assert diss.spec("ac").power_levels_w[0] == pytest.approx(900, rel=0.05)


def test_log_prune_drops_old_rows():
    log = EdgeLog()
    log.add_edge(Edge(10, 500, 12), None)
    log.add_edge(Edge(5000, 500, 5002), None)
    log.add_state(10, "ac", True)

    assert log.prune(before_ts=1000) == 2
    assert [e.ts for e, _ in log.edges()] == [5000]
    assert log.state_events() == []


def test_log_roundtrips_channel_parts_and_migrates_old_files(tmp_path):
    import sqlite3

    path = tmp_path / "old.db"
    old = sqlite3.connect(path)  # a log written before edges had `parts`
    old.executescript(
        "CREATE TABLE edges (ts REAL, seen_ts REAL, delta_w REAL, device_id TEXT);"
        "INSERT INTO edges VALUES (1, 2, 300, NULL);"
    )
    old.commit()
    old.close()

    log = EdgeLog(path)
    log.add_edge(Edge(10, 5500, 12, (("a", 2750.0), ("b", 2750.0))), "shower")
    (first, _), (second, dev) = log.edges()
    assert first.parts == () and first.delta_w == 300
    assert second.parts == (("a", 2750.0), ("b", 2750.0)) and dev == "shower"


def test_assigning_a_second_load_adds_a_level_instead_of_replacing_the_first():
    # issue #6: a hob told about its 2.2 kW level, then its 450 W and 680 W ones
    diss = Disaggregator([DeviceSpec("hob", "Hob")])
    assert diss.assign_candidate("hob", 2215.0) == (2215.0,)
    assert diss.assign_candidate("hob", 453.0) == (453.0, 2215.0)
    assert diss.assign_candidate("hob", 683.0) == (453.0, 683.0, 2215.0)
    assert diss.spec("hob").power_levels_w == (453.0, 683.0, 2215.0)


def test_assigning_a_level_it_already_has_does_not_add_it_twice():
    diss = Disaggregator([DeviceSpec("hob", "Hob", power_levels_w=(2200.0,))])
    assert diss.assign_candidate("hob", 2260.0) == (2200.0,)


def _hob(*others):
    specs = [DeviceSpec("hob", "Hob", (7350.0,), power_mode=PowerMode.VARIABLE), *others]
    return Disaggregator(specs)


def test_a_variable_appliance_follows_every_step_and_ends_at_zero():
    diss = _hob()
    steps = [(0.0, 356.0), (60.0, 1500.0), (120.0, 2200.0), (300.0, -1200.0), (400.0, -2856.0)]
    levels = []
    for ts, delta in steps:
        assert diss.on_edge(Edge(ts, delta, ts)) == "hob"
        levels.append(diss.snapshot()["hob"].power_w)
    assert levels == pytest.approx([356.0, 1856.0, 4056.0, 2856.0, 0.0])
    assert not diss.snapshot()["hob"].is_on


def test_a_variable_appliance_ignores_steps_it_cannot_draw():
    diss = _hob()
    assert diss.on_edge(Edge(0.0, 9000.0, 0.0)) is None  # more than its maximum
    assert diss.on_edge(Edge(10.0, 40.0, 10.0)) is None  # below its smallest step
    assert diss.on_edge(Edge(20.0, -500.0, 20.0)) is None  # a fall while it is off


def test_an_appliance_with_a_fixed_level_wins_over_a_variable_one():
    kettle = DeviceSpec("kettle", "Kettle", (2000.0,))
    diss = _hob(kettle)
    assert diss.on_edge(Edge(0.0, 2000.0, 0.0)) == "kettle"
