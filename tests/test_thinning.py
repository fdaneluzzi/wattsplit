from engine import CounterThinner, EdgeLog


def test_keeps_one_reading_a_minute():
    t = CounterThinner(60.0, 120.0)
    kept = [ts for ts in range(0, 600) if t.keep("a", float(ts))]
    assert kept == list(range(0, 600, 60))


def test_keeps_everything_just_after_a_change():
    t = CounterThinner(60.0, 120.0)
    assert t.keep("a", 0.0)
    t.note_change("a", 10.0)
    kept = [ts for ts in range(1, 200) if t.keep("a", float(ts))]
    assert all(ts in kept for ts in range(10, 131))
    assert 150 not in kept


def test_devices_are_independent():
    t = CounterThinner(60.0, 120.0)
    assert t.keep("a", 0.0) and t.keep("b", 1.0)
    assert not t.keep("a", 1.0)


def test_batch_writes_land_in_the_log():
    log = EdgeLog()
    log.add_counters([(1.0, "a", 1.0), (2.0, "a", 2.0)])
    log.add_states([(1.5, "a", True)])
    assert len(log.counters()) == 2
    assert log.state_events() == [(1.5, "a", True)]
