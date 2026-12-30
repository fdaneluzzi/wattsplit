"""A plain-language health check of the whole setup.

Pure Python. It looks at what the user configured and what the engine sees now,
and says what is fine, what looks wrong and what to do next, so nobody has to
read entity attributes or logs to know whether WattSplit is set up well.

It decides what to say, not how: each check is an id and its values. The words are
in ``translations/*.json`` (``common.status_<id>``) and are put in by the caller.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

# A generation sensor this many times slower than the grid meter is "slow".
SLOW_FACTOR = 2.0
# Disagreement between house and grid + generation that is worth a warning.
MISMATCH_MIN_W = 300.0
MISMATCH_SHARE = 0.15
UNTRACKED_MIN_W = 500.0
UNTRACKED_SHARE = 0.5
LOW_CONFIDENCE = 0.5


@dataclass(frozen=True, slots=True)
class ApplianceInfo:
    name: str
    metered: bool  # has its own power sensor
    confidence: float | None  # None: no estimate yet
    checkable: bool = False  # has a power sensor or an energy counter to compare with


@dataclass(frozen=True, slots=True)
class StatusInput:
    appliances: tuple[ApplianceInfo, ...]
    periods_s: dict[str, float | None]  # sensor -> real update period
    grid: tuple[str, ...] = ()
    generation: tuple[str, ...] = ()
    house_entity: str | None = None
    house_w: float | None = None
    composed_w: float | None = None  # grid + generation (+ battery), if all readable
    loads_w: float | None = None  # sum of the load sensors, if any
    untracked_w: float | None = None
    candidates: int = 0
    base_ready: bool = True
    listening_for_s: float | None = None


@dataclass(slots=True)
class Check:
    id: str
    level: str  # "ok" | "info" | "warning"
    data: dict[str, float | str] = field(default_factory=dict)


@dataclass(slots=True)
class Status:
    state: str  # "ok" | "attention" | "setup"
    checks: list[Check]
    summary: dict[str, int | float | None]

    def as_attributes(self, say: Callable[[Check], str]) -> dict:
        """``say`` puts a check into words, in the user's language."""
        messages = [(c, say(c)) for c in self.checks]
        return {
            "summary": self.summary,
            "next_steps": [message for c, message in messages if c.level != "ok"],
            "checks": [
                {"id": c.id, "level": c.level, "message": message, **c.data}
                for c, message in messages
            ],
        }


def build_status(data: StatusInput) -> Status:
    checks: list[Check] = []

    def add(id_: str, level: str, **values) -> None:
        checks.append(
            Check(
                id_,
                level,
                {k: round(v, 1) if isinstance(v, float) else v for k, v in values.items()},
            )
        )

    if data.listening_for_s is not None:
        add("listening", "info", minutes=data.listening_for_s / 60)

    if not data.appliances:
        add("no_appliances", "warning")

    fast_periods = [p for g in data.grid if (p := data.periods_s.get(g))]
    if fast_periods:
        fast = max(fast_periods)  # the slowest grid meter sets the pace
        for sensor in data.generation:
            slow = data.periods_s.get(sensor)
            if slow and slow > SLOW_FACTOR * fast:
                add("slow_generation", "warning", sensor=sensor, slow=slow, fast=fast)

    if data.house_entity and data.house_w is not None and data.composed_w is not None:
        diff = abs(data.house_w - data.composed_w)
        if diff > max(MISMATCH_MIN_W, MISMATCH_SHARE * max(data.house_w, data.composed_w)):
            add(
                "house_mismatch",
                "warning",
                house=data.house_w,
                composed=data.composed_w,
                diff=diff,
            )

    if (
        data.loads_w is not None
        and data.house_w is not None
        and data.loads_w > 1.15 * data.house_w + MISMATCH_MIN_W
    ):
        add("loads_above_house", "info", loads=data.loads_w, house=data.house_w)

    if (
        data.untracked_w is not None
        and data.house_w
        and data.untracked_w > UNTRACKED_MIN_W
        and data.untracked_w / data.house_w > UNTRACKED_SHARE
    ):
        add(
            "untracked_high",
            "warning" if data.appliances else "info",
            share=100 * data.untracked_w / data.house_w,
            untracked=data.untracked_w,
        )

    if data.candidates:
        add("candidates", "info", count=data.candidates)

    learning = [
        a.name
        for a in data.appliances
        if not a.metered and a.confidence is not None and a.confidence < LOW_CONFIDENCE
    ]
    if learning:
        add("low_confidence", "info", names=", ".join(learning))

    if not data.base_ready:
        add("base_load_pending", "info")

    if data.appliances and not any(a.checkable for a in data.appliances):
        add("no_check", "info")

    if not any(c.level != "ok" for c in checks):
        add("all_good", "ok")

    # What to do first: warnings, then hints (the order they were found in within each).
    checks.sort(
        key=lambda c: (c.id != "listening", {"warning": 0, "info": 1}.get(c.level, 2))
    )

    state = "ok"
    if not data.appliances:
        state = "setup"
    elif any(c.level == "warning" for c in checks):
        state = "attention"

    summary = {
        "appliances": len(data.appliances),
        "metered": sum(a.metered for a in data.appliances),
        "estimated": sum(not a.metered for a in data.appliances),
        "still_learning": len(learning),
        "discovered_loads": data.candidates,
        "untracked_share_pct": (
            round(100 * data.untracked_w / data.house_w)
            if data.untracked_w is not None and data.house_w
            else None
        ),
    }
    return Status(state, checks, summary)
