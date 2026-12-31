from engine.energy_sync import plan_energy_sync


def dev(entity, name="x"):
    return {"stat_consumption": entity, "name": name}


def test_a_new_appliance_is_added_and_remembered():
    devices, managed = plan_energy_sync([dev("sensor.ar")], {"sensor.pump": "Pump"}, set())
    assert [d["stat_consumption"] for d in devices] == ["sensor.ar", "sensor.pump"]
    assert managed == {"sensor.pump"}


def test_a_removed_appliance_leaves_no_broken_entry_but_the_users_own_stay():
    start = [dev("sensor.ar"), dev("sensor.pump")]
    devices, managed = plan_energy_sync(start, {}, {"sensor.pump"})
    assert [d["stat_consumption"] for d in devices] == ["sensor.ar"]
    assert managed == set()


def test_one_the_user_removed_by_hand_is_not_added_again():
    devices, managed = plan_energy_sync([], {"sensor.pump": "Pump"}, {"sensor.pump"})
    assert devices == [] and managed == {"sensor.pump"}


def test_what_is_already_there_is_not_taken_over():
    start = [dev("sensor.pump")]
    devices, managed = plan_energy_sync(start, {"sensor.pump": "Pump"}, set())
    assert devices == start and managed == set()
    devices, managed = plan_energy_sync(start, {}, set())
    assert devices == start  # never removed: WattSplit did not add it
