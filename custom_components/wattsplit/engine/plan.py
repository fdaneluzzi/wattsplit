"""Which measurements the engine searches for steps in, and which it only weighs.

A home can have several solar systems, several inverters, several utility or
sub-meters, per-phase sensors, a battery... The engine does not care what the
hardware is. It cares about a sensor's *role*, which decides how its readings
are read and used:

``grid``
    Net power at the utility connection, import positive, export negative.
    The sign is flipped with ``invert_grid`` for meters that report it the
    other way. Searched for steps.
``load``
    Power consumed on a circuit, a phase, or the whole house, however it is
    supplied. Searched for steps.
``generation``
    Anything that produces power for the house (solar inverters, a generator),
    positive when producing. *Evidence only*: a cloud steps it like a load
    would, so it is never searched for loads.
``battery``
    Positive when discharging into the house, negative when charging.
    Evidence only.

``house`` is an optional ready-made whole-home consumption sensor.

Everything here is plain Python so it is tested without Home Assistant.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

TOTAL = "total"  # the detection channels added up, when steps are searched in their sum


@dataclass(frozen=True, slots=True)
class Sources:
    grid: tuple[str, ...] = ()
    load: tuple[str, ...] = ()
    generation: tuple[str, ...] = ()
    battery: tuple[str, ...] = ()
    house: str | None = None
    invert_grid: bool = False

    @property
    def usable(self) -> bool:
        """At least one source that says how much the house consumes."""
        return bool(self.house or self.load or self.grid)

    @property
    def everything(self) -> tuple[str, ...]:
        singles = (self.house,) if self.house else ()
        return (*singles, *self.grid, *self.load, *self.generation, *self.battery)


@dataclass(frozen=True, slots=True)
class Plan:
    kind: str  # "load" | "house" | "grid" | "composed"
    detect: tuple[str, ...]  # channel names searched for steps
    members: tuple[tuple[str, tuple[str, ...]], ...]  # channel -> sensors it is made of
    evidence: tuple[str, ...]  # sensors judged per appliance, never searched

    def sensors_of(self, channel: str) -> tuple[str, ...]:
        return dict(self.members)[channel]


Reader = Callable[[str], float | None]


def choose_plan(
    sources: Sources,
    period_of: Callable[[str], float | None],
    evidence: list[str] | None = None,
) -> Plan:
    """Decide what to search for steps in.

    Steps are best seen in the fastest, least delayed signal that contains
    them, and generation sensors are not part of it. Priority:

    1. ``load`` sensors, each its own channel (a quiet circuit shows small
       appliances that vanish in a total).
    2. a ready-made ``house`` total.
    3. the ``grid`` meter(s). When generation / battery sensors report about
       as fast as the slowest grid meter, they are added in so the channel is
       true consumption; otherwise (a cloud inverter at 60 s next to a 15 s
       meter) detection stays on the grid alone and generation becomes
       evidence.

    ``evidence`` overrides which sensors are used as evidence; by default only
    generation and battery sensors that are not already inside the detection
    signal.
    """
    extras = (*sources.generation, *sources.battery)

    if sources.load:
        kind, detect = "load", sources.load
        members = tuple((c, (c,)) for c in detect)
        default_evidence: tuple[str, ...] = ()
    elif sources.house:
        kind, detect = "house", ("house",)
        members = (("house", (sources.house,)),)
        default_evidence = ()
    else:
        grid_periods = [period_of(g) for g in sources.grid]
        slowest_grid = max((p for p in grid_periods if p), default=None)
        composed = bool(extras) and slowest_grid is not None
        if composed:
            for sensor in extras:
                p = period_of(sensor)
                composed = composed and p is not None and p <= 1.5 * slowest_grid
        if composed:
            kind, detect = "composed", ("composed",)
            members = (("composed", (*sources.grid, *extras)),)
            default_evidence = ()
        else:
            kind = "grid"
            detect = sources.grid if len(sources.grid) > 1 else ("grid",)
            members = (
                tuple((g, (g,)) for g in sources.grid)
                if len(sources.grid) > 1
                else (("grid", sources.grid),)
            )
            default_evidence = extras

    chosen = default_evidence if evidence is None else tuple(evidence)
    inside = {s for _, sensors in members for s in sensors}
    return Plan(kind, tuple(detect), members, tuple(e for e in chosen if e not in inside))


def consumption_w(sources: Sources, read: Reader) -> float | None:
    """Whole-house consumption, or None if a needed sensor is unavailable.

    A ready-made ``house`` sensor wins; else the ``load`` sensors are added up;
    else consumption is rebuilt as grid + generation + battery discharge.
    """
    if sources.house:
        return read(sources.house)
    if sources.load:
        values = [read(e) for e in sources.load]
        return None if any(v is None for v in values) else sum(values)
    parts: list[float] = []
    for sensor in sources.grid:
        value = read(sensor)
        if value is None:
            return None
        parts.append(-value if sources.invert_grid else value)
    for sensor in (*sources.generation, *sources.battery):
        value = read(sensor)
        if value is None:
            return None
        parts.append(value)
    return sum(parts)


def channel_values(plan: Plan, sources: Sources, read: Reader) -> dict[str, float]:
    """Readings for the plan's detection channels; unavailable ones are absent."""
    out: dict[str, float] = {}
    for channel, sensors in plan.members:
        values = [read(s) for s in sensors]
        if any(v is None for v in values):
            continue
        if plan.kind == "load":
            out[channel] = values[0]
        elif plan.kind == "house":
            out[channel] = values[0]
        else:  # grid (net, sign-corrected) or composed (+ generation, battery)
            signed = [
                -v if (s in sources.grid and sources.invert_grid) else v
                for s, v in zip(sensors, values)
            ]
            out[channel] = sum(signed)
    return out


def metered_total(values: dict[str, float], parents: dict[str, str]) -> float:
    """Total of the metered appliances' readings, each watt counted once.

    ``parents`` maps an appliance to the metered appliance that feeds it. A parent's
    reading already contains its children, so only what is left of it after the
    children are taken off is added; a parent that reads less than its children
    (a slower sensor) contributes nothing, and the children's sum stands.
    """
    inside: dict[str, float] = {}
    for device_id, value in values.items():
        parent = parents.get(device_id)
        if parent in values:
            inside[parent] = inside.get(parent, 0.0) + value
    return sum(max(0.0, value - inside.get(device_id, 0.0)) for device_id, value in values.items())


def metered_phases(
    devices: list[str], parents: dict[str, str], phase_of: dict[str, str]
) -> dict[str, str]:
    """The phase or circuit of each metered appliance, where the user told it.

    An appliance behind another metered one is on the phase of the outermost of
    them that names one.
    """
    out: dict[str, str] = {}
    for device_id in devices:
        seen: set[str] = set()
        current: str | None = device_id
        while current is not None and current not in seen:
            seen.add(current)
            if current in phase_of:
                out[device_id] = phase_of[current]
            current = parents.get(current)
    return out


def metered_by_channel(
    values: dict[str, float],
    parents: dict[str, str],
    phases: dict[str, str],
    channels: tuple[str, ...],
) -> dict[str, float]:
    """What to take off each detection channel for the metered appliances.

    With a single channel every metered appliance is inside it. With several, an
    appliance is taken off the one in ``phases``, and off none if that is unknown.
    """
    if len(channels) == 1:
        return {channels[0]: metered_total(values, parents)}
    return {
        c: metered_total({d: v for d, v in values.items() if phases.get(d) == c}, parents)
        for c in channels
    }
