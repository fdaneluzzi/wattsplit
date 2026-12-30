"""Assisted identification: read one appliance's power from a short, guided run.

The user says "I am turning it on now" and, later, "I turned it off". Everything
the engine saw between the two is the appliance (the house is assumed quiet). This
module turns those steps into the power the appliance drew while it was on.
"""

from __future__ import annotations

from dataclasses import dataclass

MIN_LEVEL_W = 50.0
MIN_ON_S = 20.0  # a plateau shorter than this is not a power level
SAME_LEVEL = 0.15  # plateaus within 15 % of each other are one level
MAX_RESIDUAL = 0.25  # at the end the house must be back within 25 % of the level


class CaptureError(ValueError):
    """The capture cannot tell what the appliance draws.

    ``reason`` says why; its words are ``exceptions.capture_<reason>`` in
    translations/*.json.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class CaptureResult:
    level_w: float  # the power it spent most of its time at
    peak_w: float  # the highest power seen
    on_s: float  # how long it was at that level


def analyse_capture(
    steps: list[tuple[float, float]], start_ts: float, end_ts: float
) -> CaptureResult:
    """``steps`` are ``(ts, delta_w)`` seen between ``start_ts`` and ``end_ts``."""
    if not steps:
        raise CaptureError("no_change", "no change in power was seen")
    ordered = sorted(steps)
    plateaus: list[tuple[float, float]] = []  # (level_w, seconds)
    level, since = 0.0, start_ts
    peak = 0.0
    for ts, delta in ordered:
        if ts > since:
            plateaus.append((level, ts - since))
        level += delta
        since = max(since, ts)
        peak = max(peak, level)
    if end_ts > since:
        plateaus.append((level, end_ts - since))
    if peak < MIN_LEVEL_W:
        raise CaptureError("no_rise", "power did not rise")

    clusters: list[list[tuple[float, float]]] = []
    for lvl, secs in sorted(p for p in plateaus if p[0] >= MIN_LEVEL_W):
        if clusters and lvl - clusters[-1][-1][0] <= SAME_LEVEL * lvl:
            clusters[-1].append((lvl, secs))
        else:
            clusters.append([(lvl, secs)])
    if not clusters:
        raise CaptureError("no_rise", "power did not rise")
    best = max(clusters, key=lambda c: sum(s for _, s in c))
    total = sum(s for _, s in best)
    if total < MIN_ON_S:
        raise CaptureError("too_short", "it was on for too short a time")
    level_w = sum(lvl * s for lvl, s in best) / total
    if abs(level) > MAX_RESIDUAL * level_w:
        raise CaptureError(
            "not_back",
            "power did not return to where it started (something else switched meanwhile)",
        )
    return CaptureResult(level_w, peak, total)
