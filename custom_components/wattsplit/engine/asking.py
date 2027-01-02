"""Small decisions the coordinator takes, kept here so tests can reach them.

The coordinator needs Home Assistant to import; this module does not.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any


def is_stale(age_s: float, limit_s: float, *, metered: bool) -> bool:
    """Whether a reading is too old to use.

    A metered appliance never goes stale by silence: many sensors only report when
    the value changes, so for a steady load silence means nothing changed (#40).
    """
    return not metered and age_s > limit_s


def askable(
    candidates: Iterable[Any],
    ignored: Callable[[Any], bool],
    *,
    min_count: int,
    min_level_w: float,
) -> list[Any]:
    """The discovered loads Repairs asks about, biggest first.

    The Next step hint counts these, not every load seen twice (#39).
    """
    return sorted(
        (
            c
            for c in candidates
            if c.coherent  # runs that last wildly different times are several sources
            and c.count >= min_count
            and c.level_w >= min_level_w
            and not ignored(c)
        ),
        key=lambda c: -c.count * c.level_w * c.median_duration_s,
    )
