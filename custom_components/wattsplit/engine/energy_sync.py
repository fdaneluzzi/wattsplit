"""What to add to and remove from the Energy dashboard's device list."""

from __future__ import annotations


def plan_energy_sync(
    devices: list[dict], wanted: dict[str, str], managed: set[str]
) -> tuple[list[dict], set[str]]:
    """Return the new device list and the new set of entities WattSplit manages.

    ``wanted`` maps the estimated-energy entity of each appliance that belongs in
    the dashboard to its name; ``managed`` is what WattSplit added earlier. Only
    managed entries are ever removed, and one the user took out by hand is not
    added again.
    """
    present = {d["stat_consumption"] for d in devices}
    gone = managed - set(wanted)
    updated = [d for d in devices if d["stat_consumption"] not in gone]
    added = [e for e in wanted if e not in present and e not in managed]
    updated.extend({"stat_consumption": e, "name": wanted[e]} for e in added)
    return updated, (managed & set(wanted)) | set(added)
