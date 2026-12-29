"""Solar inverters that go offline, or stop reporting, when there is no sun.

Many inverters are powered by their panels: at night they are unavailable, not at
0 W. A missing reading then means "producing nothing". In daylight it may mean a
lost connection, and calling that 0 W would understate the house, so it stays
missing unless the last thing the inverter said was that it produced next to
nothing (dusk, dawn, snow on the panels).
"""

from __future__ import annotations


class IdleGeneration:
    IDLE_W = 50.0

    def __init__(self) -> None:
        self._last: dict[str, float] = {}

    def read(self, sensor: str, value: float | None, sun_down: bool) -> float | None:
        """The reading to use for a generation sensor: its own, 0 W, or None."""
        if value is not None:
            self._last[sensor] = value
            return value
        last = self._last.get(sensor)
        if sun_down or (last is not None and last <= self.IDLE_W):
            return 0.0
        return None
