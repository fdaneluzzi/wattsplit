"""Keep the counter log small: a reading every minute, more around on/off changes.

A smart plug that reports every second would otherwise fill the log (and the memory
used to replay it) with millions of near-identical rows. What the estimate needs from
an energy counter is the energy between two on/off changes, so readings are kept at
a steady pace, and every reading just after a change is kept.
"""

from __future__ import annotations


class CounterThinner:
    def __init__(self, gap_s: float, after_change_s: float) -> None:
        self._gap = gap_s
        self._after = after_change_s
        self._last_kept: dict[str, float] = {}
        self._last_change: dict[str, float] = {}

    def note_change(self, device_id: str, ts: float) -> None:
        """An on/off change of this appliance, in time order with the readings."""
        self._last_change[device_id] = ts

    def keep(self, device_id: str, ts: float) -> bool:
        """Whether a reading (in time order) is worth logging."""
        last = self._last_kept.get(device_id)
        change = self._last_change.get(device_id)
        wanted = (
            last is None
            or ts - last >= self._gap
            or (change is not None and 0 <= ts - change <= self._after)
        )
        if wanted:
            self._last_kept[device_id] = ts
        return wanted
