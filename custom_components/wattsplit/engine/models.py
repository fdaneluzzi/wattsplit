"""Plain data types shared by the WattSplit engine. No Home Assistant imports."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class PowerMode(StrEnum):
    """How much the engine may trust or change a device's declared power."""

    KNOWN = "known"  # declared levels are used as-is; nothing is learned
    PRIOR = "prior"  # declared level is a hint, refined from observations
    LEARN = "learn"  # nothing declared; learn it (state) or discover it (latent)
    PINNED = "pinned"  # a learned value the user froze; never touched again
    # no fixed levels: the declared power is only the most it can draw, and the
    # appliance follows every step while it runs (an induction hob, a multi-stage heater)
    VARIABLE = "variable"


@dataclass(frozen=True, slots=True)
class Edge:
    """A settled step in the measured power.

    ``ts`` is when the new level started; ``seen_ts`` is when the detector
    could first report it. Replay orders edges by ``seen_ts`` so it sees
    exactly what the live engine saw.

    ``delta_w`` is the total step. With several measurement channels it is the
    sum of the significant per-channel steps, listed in ``parts``.
    """

    ts: float
    delta_w: float
    seen_ts: float | None = None
    parts: tuple[tuple[str, float], ...] = ()


@dataclass(frozen=True, slots=True)
class Toggle:
    """What the measured channels did around one state change of a device.

    ``before`` and ``after`` are per-channel mean power (W) in a window before
    the change and a window after it (skipping the start-up transient). The
    difference is the device's contribution on that channel.
    """

    device_id: str
    ts: float
    is_on: bool
    before: tuple[tuple[str, float], ...]
    after: tuple[tuple[str, float], ...]
    seen_ts: float


@dataclass(frozen=True, slots=True)
class DeviceSpec:
    """What the user (or HA) tells us about a device.

    The combination of flags decides how the engine treats it:

    - ``has_power``: a real power sensor exists. Its reading is subtracted from
      the aggregate and never estimated.
    - ``has_state``: an entity reports on/off. Power is *learned* from the
      change in the measured channels around each state change.
    - neither: a latent device. On/off *and* power are inferred from steps in
      the aggregate that match ``power_levels_w``. With no levels declared the
      device waits for a discovered candidate to be assigned to it.

    ``power_levels_w`` holds nameplate or known power levels (e.g. a shower
    with winter/summer settings: ``(3200, 5500)``). ``power_mode`` defaults to
    what the declared levels imply; see :attr:`mode`.
    """

    device_id: str
    name: str
    power_levels_w: tuple[float, ...] = ()
    tolerance: float = 0.15
    has_state: bool = False
    has_power: bool = False
    power_mode: PowerMode | None = None
    # Power levels at which this device's compressor/heater cycles while it is on,
    # confirmed by the user. Steps of this size are its own while it runs.
    cycle_levels_w: tuple[float, ...] = ()
    # How long after the power changes the on/off entity reports it (an entity
    # derived from the loads, or polled in the cloud). 0 = at once.
    state_delay_s: float = 0.0
    # Channels (phases) the appliance is on. A step only matches it when most of
    # its power is on them; empty = no restriction.
    match_channels: tuple[str, ...] = ()

    @property
    def is_variable(self) -> bool:
        return self.power_mode is PowerMode.VARIABLE and bool(self.power_levels_w)

    @property
    def max_power_w(self) -> float:
        """The most a ``variable`` appliance can draw (its declared power)."""
        return max(self.power_levels_w, default=0.0)

    @property
    def min_step_w(self) -> float:
        """The smallest step that can start or change a ``variable`` appliance."""
        return max(0.03 * self.max_power_w, 100.0)

    @property
    def is_latent(self) -> bool:
        return not self.has_state and not self.has_power

    @property
    def mode(self) -> PowerMode:
        if self.power_mode is not None:
            return self.power_mode
        if not self.power_levels_w:
            return PowerMode.LEARN
        return PowerMode.PRIOR if self.has_state else PowerMode.KNOWN


@dataclass(frozen=True, slots=True)
class Estimate:
    """Current engine output for one device."""

    device_id: str
    is_on: bool
    power_w: float
    confidence: float  # 0..1
    # "declared" | "learned_from_state" | "inferred_from_edges" | "awaiting_discovery"
    source: str
    # per-channel contribution the estimate is made of, e.g. (("phase_b", 176.0),)
    channels: tuple[tuple[str, float], ...] = ()
