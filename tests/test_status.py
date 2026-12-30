from engine.status import ApplianceInfo, StatusInput, build_status


def app(name="Ar", metered=False, confidence=0.9, checkable=True):
    return ApplianceInfo(name, metered, confidence, checkable)


def base(**kw):
    data = dict(
        appliances=(app(),),
        periods_s={"grid": 15, "inv": 15},
        grid=("grid",),
        generation=("inv",),
        house_w=3000.0,
        untracked_w=300.0,
    )
    data.update(kw)
    return StatusInput(**data)


def ids(status):
    return [c.id for c in status.checks]


def test_a_healthy_setup_says_so():
    status = build_status(base())
    assert status.state == "ok" and ids(status) == ["all_good"]
    assert status.as_attributes()["next_steps"] == []


def test_no_appliances_is_setup():
    status = build_status(base(appliances=()))
    assert status.state == "setup" and "no_appliances" in ids(status)


def test_slow_cloud_inverter_next_to_a_fast_meter_is_flagged():
    status = build_status(base(periods_s={"grid": 15, "inv": 61}))
    assert status.state == "attention" and "slow_generation" in ids(status)


def test_house_sensor_that_disagrees_with_grid_plus_generation_is_flagged():
    status = build_status(base(house_entity="house", house_w=4300.0, composed_w=6900.0))
    assert "house_mismatch" in ids(status)
    close = build_status(base(house_entity="house", house_w=3000.0, composed_w=3100.0))
    assert "house_mismatch" not in ids(close)


def test_untracked_share_and_candidates_become_next_steps():
    status = build_status(base(untracked_w=2772.0, house_w=4125.0, candidates=69))
    assert {"untracked_high", "candidates"} <= set(ids(status))
    assert len(status.as_attributes()["next_steps"]) == 2
    assert status.summary["untracked_share_pct"] == 67


def test_still_learning_lists_unmetered_appliances_only():
    status = build_status(base(appliances=(app("Ar", confidence=0.3), app("Plug", True, 0.1))))
    (check,) = [c for c in status.checks if c.id == "low_confidence"]
    assert "Ar" in check.message and "Plug" not in check.message


def test_portuguese_and_fallback_language():
    pt = build_status(base(appliances=()), "pt-BR")
    assert "Adicionar aparelho" in pt.checks[0].message
    assert "Add appliance" in build_status(base(appliances=()), "fr").checks[0].message


def test_listening_comes_first_with_instructions():
    status = build_status(base(appliances=(), listening_for_s=240.0))
    assert status.checks[0].id == "listening"
    assert "4 min" in status.checks[0].message
    assert "Finished listening" in status.checks[0].message
    assert "Terminei de ouvir" in build_status(base(listening_for_s=60.0), "pt-BR").checks[0].message

def test_warnings_come_before_hints_in_the_list_of_next_steps():
    status = build_status(base(untracked_w=2000.0, house_w=3000.0, loads_w=6000.0))
    levels = [c.level for c in status.checks]
    assert levels == sorted(levels, key=lambda lv: {"warning": 0, "info": 1}[lv])
    assert status.checks[0].id == "untracked_high"
