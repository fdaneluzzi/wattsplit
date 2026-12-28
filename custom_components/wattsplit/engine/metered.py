"""Steps that only exist because a metered appliance reports late.

Metered appliances are subtracted before looking for steps. A plug that reports a
few seconds after the house meter leaves a false step when its appliance
switches, and the opposite one when the plug catches up. So a step is held for a
moment, and dropped if a metered appliance on the same channel moved by the same
amount around that time.
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace

from .models import Edge


class MeteredLag:
    _TOLERANCE = 0.15  # the two meters need not agree exactly
    _TOLERANCE_W = 30.0
    _KEEP_S = 600.0  # slow meters report a step long after it happened

    def __init__(self, hold_s: float = 20.0) -> None:
        self._hold_s = hold_s
        self._history: deque[tuple[float, dict[str, float]]] = deque()
        self._held: deque[Edge] = deque()

    def observe(self, ts: float, metered: dict[str, float]) -> None:
        """What was subtracted from each channel at ``ts``."""
        self._history.append((ts, metered))
        while self._history[0][0] < ts - self._KEEP_S:
            self._history.popleft()

    def hold(self, edge: Edge) -> None:
        self._held.append(edge)

    def release(self, now: float) -> list[Edge]:
        """Held steps that waited long enough, without what a metered appliance explains."""
        out = []
        while self._held and now - self._held[0].ts >= self._hold_s:
            edge = self._held.popleft()
            parts = tuple((c, d) for c, d in edge.parts if not self._explained(edge.ts, c, d))
            if parts:
                # seen_ts is when the engine got it: replay must use the same order
                out.append(replace(edge, delta_w=sum(d for _, d in parts), seen_ts=now, parts=parts))
        return out

    def _explained(self, ts: float, channel: str, delta_w: float) -> bool:
        near = [m.get(channel, 0.0) for t, m in self._history if abs(t - ts) <= self._hold_s]
        if not near:
            return False
        size = abs(delta_w)
        moved = max(near) - min(near)
        return moved >= size / 2 and abs(moved - size) <= max(self._TOLERANCE * size, self._TOLERANCE_W)
