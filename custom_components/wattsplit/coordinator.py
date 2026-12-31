"""Samples the inputs on a timer and drives the engine."""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, field, replace
from datetime import timedelta
from types import MappingProxyType
from typing import Any

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.event import (
    EventStateChangedData,
    async_track_state_change_event,
)
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CANDIDATES_EVERY_S,
    CONF_CYCLE_LEVELS,
    CONF_ENERGY_ENTITY,
    CONF_EVIDENCE,
    CONF_MATCH_CHANNELS,
    CONF_MIN_STEP,
    CONF_PARENT,
    CONF_PHASE,
    CONF_POWER_ENTITY,
    CONF_POWER_LEVELS,
    CONF_POWER_MODE,
    CONF_SAMPLE_INTERVAL,
    CONF_STATE_ENTITY,
    COUNTER_LOG_AFTER_CHANGE_S,
    COUNTER_LOG_GAP_S,
    DEBOUNCE_S,
    DEFAULT_MIN_STEP_W,
    DEFAULT_SAMPLE_INTERVAL_S,
    DOMAIN,
    HISTORY_DAYS,
    ISSUE_MIN_COUNT,
    ISSUE_MIN_LEVEL_W,
    LISTEN_ID,
    LOG_RETENTION_DAYS,
    MAX_CAPTURE_STEPS,
    MAX_ENERGY_STEP_S,
    MAX_ISSUES,
    NOISE_K,
    RETIME_CHANGE,
    SETUP_ISSUE_ID,
    STALE_AFTER_S,
    SUBENTRY_APPLIANCE,
)
from .engine import (
    TOTAL,
    BaseLoad,
    Candidate,
    CaptureError,
    CounterThinner,
    Disaggregator,
    EdgeLog,
    Estimate,
    GlitchFilter,
    IdleGeneration,
    MultiChannelDetector,
    Plan,
    PowerMode,
    RateTracker,
    Snoozes,
    StateDebouncer,
    Timing,
    Validator,
    analyse_capture,
    channel_values,
    choose_plan,
    consumption_w,
    metered_by_channel,
    metered_phases,
    metered_total,
    replay,
    timing_for,
)
from .engine.clock import format_duration
from .engine.status import ApplianceInfo, Status, StatusInput, build_status
from .helpers import (
    energy_wh,
    format_levels,
    is_on,
    parse_levels,
    power_w,
    sources_from_entry,
    spec_from_subentry,
)

_LOGGER = logging.getLogger(__name__)

# Label of the phase / circuit line in Repairs, by language; English otherwise.
_CHANNEL_LABELS = {"de": "Phase / Stromkreis", "pt": "Fase / circuito"}

type WattSplitConfigEntry = ConfigEntry[WattSplitCoordinator]


@dataclass
class WattSplitData:
    available: bool
    house_w: float | None = None
    measured_w: float = 0.0
    untracked_w: float = 0.0
    dt_s: float = 0.0
    estimates: dict[str, Estimate] = field(default_factory=dict)
    candidates: list[Candidate] = field(default_factory=list)
    detection: dict[str, Any] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)
    cross_checks: dict[str, Any] = field(default_factory=dict)
    base_w: float | None = None
    status: Status | None = None


class WattSplitCoordinator(DataUpdateCoordinator[WattSplitData]):
    config_entry: WattSplitConfigEntry

    def __init__(self, hass: HomeAssistant, entry: WattSplitConfigEntry) -> None:
        interval = float(
            entry.options.get(CONF_SAMPLE_INTERVAL, DEFAULT_SAMPLE_INTERVAL_S)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=interval),
        )
        self._interval = interval
        self._min_step = float(entry.options.get(CONF_MIN_STEP, DEFAULT_MIN_STEP_W))
        self.sources = sources_from_entry(entry)
        self._evidence_option = entry.options.get(CONF_EVIDENCE)
        self.specs = {
            sub.subentry_id: spec_from_subentry(sub)
            for sub in entry.subentries.values()
        }
        self._state_entities: dict[str, list[str]] = {}  # entity_id -> device ids
        self._measured: dict[str, str] = {}  # device id -> power entity
        self._parent: dict[str, str] = {}  # metered device id -> metered device that includes it
        phase_of: dict[str, str] = {}  # metered device id -> phase / circuit sensor it is on
        for sub in entry.subentries.values():
            if state_entity := sub.data.get(CONF_STATE_ENTITY):
                if not sub.data.get(CONF_POWER_ENTITY):
                    self._state_entities.setdefault(state_entity, []).append(
                        sub.subentry_id
                    )
            if power_entity := sub.data.get(CONF_POWER_ENTITY):
                self._measured[sub.subentry_id] = power_entity
                if parent := sub.data.get(CONF_PARENT):
                    self._parent[sub.subentry_id] = parent
                if phase := sub.data.get(CONF_PHASE):
                    phase_of[sub.subentry_id] = phase
        self._phase = metered_phases(list(self._measured), self._parent, phase_of)

        # An appliance with both an on/off entity and a power sensor is ground
        # truth: the engine is scored on it as if the power sensor did not exist.
        self._validators: dict[str, Validator] = {}
        self._validator_entities: dict[str, list[str]] = {}
        for sub in entry.subentries.values():
            state_entity = sub.data.get(CONF_STATE_ENTITY)
            if state_entity and sub.data.get(CONF_POWER_ENTITY):
                self._validators[sub.subentry_id] = Validator(sub.subentry_id, sub.title)
                self._validator_entities.setdefault(state_entity, []).append(
                    sub.subentry_id
                )

        # An appliance's own cumulative energy counter is a clean, interference-free
        # measurement, so it is used as a starting point and a cross-check.
        self._counter_entities: dict[str, list[str]] = {}
        self._counter_of: dict[str, str] = {}
        for sub in entry.subentries.values():
            counter = sub.data.get(CONF_ENERGY_ENTITY)
            if (
                counter
                and sub.data.get(CONF_STATE_ENTITY)
                and not sub.data.get(CONF_POWER_ENTITY)
            ):
                self._counter_entities.setdefault(counter, []).append(sub.subentry_id)
                self._counter_of[sub.subentry_id] = counter

        # How often each input really reports, measured from last_reported.
        self._rates: dict[str, RateTracker] = {}
        self._reported_at: dict[str, float] = {}
        self._house_filter = GlitchFilter()
        self._house_good: float | None = None
        self._idle_generation = IdleGeneration()

        self._plan: Plan | None = None
        # assisted identification: (device id, start ts, steps seen since) or None
        self._capture: tuple[str, float, list[tuple[float, float]]] | None = None
        self._chan_timing: dict[str, Timing] = {}
        self.detector = MultiChannelDetector(["total"], dt_s=interval)
        self.evidence_detector: MultiChannelDetector | None = None
        self.diss = Disaggregator(list(self.specs.values()))
        self.log: EdgeLog | None = None
        self._last_ts: float | None = None
        self._candidates: list[Candidate] = []
        self._candidates_dirty = True
        self._candidates_at = 0.0
        self._asked = 0  # loads Repairs really asks about, what the Next step counts
        self._unsub_states: Any = None
        self._debouncer = StateDebouncer(DEBOUNCE_S)
        self._issue_ids: set[str] = set()
        self._setup_issue: tuple[str, ...] | None = None  # steps shown in Repairs
        self._base = BaseLoad()
        self._thinner = CounterThinner(COUNTER_LOG_GAP_S, COUNTER_LOG_AFTER_CHANGE_S)
        self._snoozes = Snoozes()
        self._snooze_store: Store[dict[str, Any]] = Store(
            hass, 1, f"{DOMAIN}.{entry.entry_id}.snoozed"
        )

    async def async_setup(self) -> None:
        """Open the log and rebuild learned state by replaying it."""
        path = self.hass.config.path(
            ".storage", f"{DOMAIN}_{self.config_entry.entry_id}.db"
        )
        self.log = await self.hass.async_add_executor_job(EdgeLog, path)
        cutoff = time.time() - LOG_RETENTION_DAYS * 86400
        await self.hass.async_add_executor_job(self.log.prune, cutoff)
        stored = await self._snooze_store.async_load()
        self._snoozes = Snoozes.from_list((stored or {}).get("snoozed"))
        # Reading and copying the recorder's history can take a while on a busy
        # system, so it never holds up Home Assistant's startup (issue #22).
        self.config_entry.async_create_background_task(
            self.hass, self._async_bootstrap_in_background(), f"{DOMAIN}_bootstrap_history"
        )
        # Edges seen on generation / battery sensors never enter the discovery
        # inbox (a cloud steps an inverter like a load would).
        restricted = frozenset(
            (
                *self.sources.generation,
                *self.sources.battery,
                *(self._evidence_option or ()),
            )
        )
        specs = list(self.specs.values())
        self.diss = await self.hass.async_add_executor_job(
            lambda: replay(self.log, specs, restricted_channels=restricted)
        )
        self.diss.go_live()
        for entity_id, device_ids in self._state_entities.items():
            on = is_on(self.hass.states.get(entity_id))
            if on is not None:
                for device_id in device_ids:
                    self.diss.sync_state(device_id, on, time.time())
                self._debouncer.sync(entity_id, on)
        for entity_id, device_ids in self._validator_entities.items():
            on = is_on(self.hass.states.get(entity_id))
            if on is not None:
                for device_id in device_ids:
                    self._validators[device_id].sync_state(on)
                self._debouncer.sync(entity_id, on)
        await self._async_baseline_counters()
        watched = list(
            {*self._state_entities, *self._validator_entities, *self._counter_entities}
        )
        if watched:
            self._unsub_states = async_track_state_change_event(
                self.hass, watched, self._async_on_state_event
            )

    async def async_shutdown(self) -> None:
        await super().async_shutdown()
        for issue_id in self._issue_ids:
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        self._issue_ids = set()
        ir.async_delete_issue(self.hass, DOMAIN, SETUP_ISSUE_ID)
        self._setup_issue = None
        if self._unsub_states:
            self._unsub_states()
            self._unsub_states = None
        if self.log is not None:
            await self.hass.async_add_executor_job(self.log.close)
            self.log = None

    # -- inputs ---------------------------------------------------------------------

    def _tracked_entities(self) -> list[str]:
        return list(
            dict.fromkeys(
                [
                    *self.sources.everything,
                    *(self._evidence_option or ()),
                    *self._measured.values(),
                ]
            )
        )

    def _observe_rates(self) -> None:
        for entity_id in self._tracked_entities():
            state = self.hass.states.get(entity_id)
            if state is None or state.last_reported is None:
                continue
            reported = state.last_reported.timestamp()
            if self._reported_at.get(entity_id) != reported:
                self._reported_at[entity_id] = reported
                self._rates.setdefault(entity_id, RateTracker()).observe(reported)

    def _period(self, entity_id: str) -> float | None:
        tracker = self._rates.get(entity_id)
        return tracker.period_s if tracker else None

    def _read(self, entity_id: str, now: float, *, ignore_age: bool = False) -> float | None:
        """A power reading in W, or None if missing, non-numeric or stale.

        ``ignore_age`` is for a metered appliance: many sensors only report when the
        value changes, so for a steady load silence means nothing changed (issue #40).
        Such a reading is dropped only when the state is missing or not numeric.
        """
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        if not ignore_age and now - self._reported_at.get(entity_id, now) > STALE_AFTER_S:
            return None
        return power_w(state)

    def _read_measured(self, now: float) -> dict[str, float]:
        """What each metered appliance reads; ``metered_total`` counts each watt once.

        A metered appliance can sit inside another one (a metered plug feeding a
        power strip with metered outlets, issue #8). The parent's reading already
        contains its children, so only what is left of it, after the children are
        taken off, is added to the children's own readings (the sum is the parent's
        reading, or the children's when they add up to more).
        """
        values: dict[str, float] = {}
        for device_id, entity_id in self._measured.items():
            value = self._read(entity_id, now, ignore_age=True)
            if value is not None and value > 0:
                values[device_id] = value
        return values

    # -- timing ---------------------------------------------------------------------

    def _channel_timing(self, plan: Plan) -> dict[str, Timing]:
        """Windows for every channel, from that channel's own reporting rate."""
        wanted = {c: list(plan.sensors_of(c)) for c in plan.detect}
        if self._search_total(plan):
            wanted[TOTAL] = (
                [self.sources.house]
                if self.sources.house
                else [s for c in plan.detect for s in plan.sensors_of(c)]
            )
        wanted.update({e: [e] for e in plan.evidence})
        out = {}
        for channel, sensors in wanted.items():
            periods = [p for s in sensors if (p := self._period(s)) is not None]
            out[channel] = timing_for(max(periods) if periods else None, self._interval)
        return out

    def _search_total(self, plan: Plan) -> bool:
        """Whether steps are searched in the whole-home total, not in each channel.

        Only the user knows which phase a metered appliance is on. Until every one
        has its phase, the total is the only signal they can all be subtracted from;
        in a single phase their own steps would look like unknown loads.
        """
        return len(plan.detect) > 1 and any(
            self._phase.get(d) not in plan.detect for d in self._measured
        )

    def _retime(self, plan: Plan) -> None:
        """(Re)build the detectors when the plan or the measured rates change."""
        new = self._channel_timing(plan)
        old_plan, old = self._plan, self._chan_timing
        searched = (TOTAL,) if self._search_total(plan) else plan.detect

        def moved(names: tuple[str, ...]) -> bool:
            return any(
                c in old
                and abs(new[c].settle_s - old[c].settle_s)
                > RETIME_CHANGE * old[c].settle_s
                for c in names
            )

        for channel, tm in new.items():
            before = old.get(channel)
            if (
                before is None
                or abs(tm.window_s - before.window_s) > RETIME_CHANGE * before.window_s
            ):
                self.diss.set_timing(
                    tm.window_s, tm.window_s, tm.skip_s, tm.min_window_s, channel=channel
                )
                for validator in self._validators.values():
                    validator.set_timing(
                        tm.window_s, tm.window_s, tm.skip_s, tm.min_window_s, channel=channel
                    )

        rebuild_main = (
            old_plan is None or plan.detect != old_plan.detect or moved(searched)
        )
        rebuild_evidence = (
            old_plan is None
            or plan.evidence != old_plan.evidence
            or moved(plan.evidence)
        )
        if rebuild_main:
            self.detector = self._build_detector(searched, new)
        if rebuild_evidence:
            self.evidence_detector = (
                self._build_detector(plan.evidence, new) if plan.evidence else None
            )
        if rebuild_main or rebuild_evidence:
            _LOGGER.debug("Detecting on %s, evidence %s", plan.detect, plan.evidence)
        self._plan, self._chan_timing = plan, {**old, **new}

    def _build_detector(
        self, channels: tuple[str, ...], timing: dict[str, Timing]
    ) -> MultiChannelDetector:
        return MultiChannelDetector(
            list(channels),
            merge_s=max(timing[c].merge_s for c in channels) if len(channels) > 1 else 0.0,
            per_channel={
                c: {"settle_s": timing[c].settle_s, "ref_s": timing[c].ref_s}
                for c in channels
            },
            dt_s=self._interval,
            min_step_w=self._min_step,
            noise_k=NOISE_K,
        )

    # -- state events ------------------------------------------------------------------

    @callback
    def _async_on_state_event(self, event: Event[EventStateChangedData]) -> None:
        entity_id = event.data["entity_id"]
        if entity_id in self._counter_entities:
            self._on_counter_event(entity_id, event)
            return
        now_on = is_on(event.data["new_state"])
        was_on = is_on(event.data["old_state"])
        if now_on is None:
            return
        ts = event.time_fired.timestamp()
        if was_on is None:  # first reading, or back from unavailable: not a switch
            self._debouncer.sync(entity_id, now_on)
            self._sync_devices(entity_id, now_on)
        elif was_on != now_on:
            # Believed only once it has held for DEBOUNCE_S (see StateDebouncer);
            # polled from the tick. An attribute-only change needs nothing.
            self._debouncer.submit(entity_id, ts, now_on)

    def _sync_devices(self, entity_id: str, on: bool) -> None:
        for device_id in self._state_entities.get(entity_id, []):
            self.diss.sync_state(device_id, on)
        for device_id in self._validator_entities.get(entity_id, []):
            self._validators[device_id].sync_state(on)

    def _apply_state(self, entity_id: str, ts: float, on: bool) -> None:
        """A state change that held: tell the engine, the validators and the log."""
        for device_id in self._state_entities.get(entity_id, []):
            self.diss.on_state(device_id, on, ts)
            self._thinner.note_change(device_id, ts)
            if self.log is not None:
                self.config_entry.async_create_background_task(
                    self.hass,
                    self._async_log_state(ts, device_id, on),
                    f"{DOMAIN}_log_state",
                )
        for device_id in self._validator_entities.get(entity_id, []):
            self._validators[device_id].on_state(on, ts)

    def _on_counter_event(self, entity_id: str, event: Event[EventStateChangedData]) -> None:
        wh = energy_wh(event.data["new_state"])
        if wh is None:
            return
        ts = event.time_fired.timestamp()
        for device_id in self._counter_entities[entity_id]:
            self.diss.on_counter(device_id, ts, wh)
            if self.log is not None and self._thinner.keep(device_id, ts):
                self.config_entry.async_create_background_task(
                    self.hass,
                    self._async_log_counter(ts, device_id, wh),
                    f"{DOMAIN}_log_counter",
                )

    async def _async_log_counter(self, ts: float, device_id: str, wh: float) -> None:
        if self.log is not None:
            await self.hass.async_add_executor_job(self.log.add_counter, ts, device_id, wh)

    async def _async_bootstrap_in_background(self) -> None:
        try:
            copied = await self._async_bootstrap_history()
        except Exception:  # noqa: BLE001 - history is a bonus, it must never stop WattSplit
            _LOGGER.warning("Could not learn from the recorder history", exc_info=True)
            return
        if copied:
            # Replay the log again, now that it holds the history. Appliances that
            # got rows are known from now on, so this happens once.
            self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)

    async def _async_bootstrap_history(self) -> int:
        """Start from the recorder's history instead of from nothing.

        For every appliance with an energy counter that the log has never seen,
        copy the last ``HISTORY_DAYS`` of its state changes and counter readings
        into the log, so the very first replay already has an estimate.
        """
        if self.log is None or not self._counter_of or "recorder" not in self.hass.config.components:
            return 0
        log = self.log
        known = {device for _, device, _ in await self.hass.async_add_executor_job(log.counters)}
        wanted = {
            d: (self._state_entity_of(d), counter)
            for d, counter in self._counter_of.items()
            if d not in known
        }
        if not wanted:
            return 0
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.history import get_significant_states

        end = dt_util.utcnow()
        start = end - timedelta(days=HISTORY_DAYS)
        entity_ids = sorted({e for pair in wanted.values() for e in pair if e})
        try:
            history = await get_instance(self.hass).async_add_executor_job(
                get_significant_states, self.hass, start, end, entity_ids,
                None, True, False, False, False,
            )
        except Exception:  # noqa: BLE001 - history is a bonus, never fatal
            _LOGGER.debug("Could not read the recorder history", exc_info=True)
            return 0

        rows_state: list[tuple[float, str, bool]] = []
        rows_counter: list[tuple[float, str, float]] = []
        for device_id, (state_entity, counter_entity) in wanted.items():
            previous = None
            for state in history.get(state_entity, []):
                on = is_on(state)
                if on is None or on == previous:
                    continue
                previous = on
                rows_state.append((state.last_updated.timestamp(), device_id, on))
            for state in history.get(counter_entity, []):
                wh = energy_wh(state)
                if wh is not None:
                    rows_counter.append((state.last_updated.timestamp(), device_id, wh))

        # One reading a minute, plus the ones right after an on/off change, in
        # a single transaction: a plug that reports every second holds hundreds of
        # thousands of rows in ten days (issue #22).
        thinner = CounterThinner(COUNTER_LOG_GAP_S, COUNTER_LOG_AFTER_CHANGE_S)
        timeline = sorted(
            [(ts, 0, d, on) for ts, d, on in rows_state]
            + [(ts, 1, d, wh) for ts, d, wh in rows_counter]
        )
        kept_state: list[tuple[float, str, bool]] = []
        kept_counter: list[tuple[float, str, float]] = []
        for ts, kind, device_id, value in timeline:
            if kind == 0:
                thinner.note_change(device_id, ts)
                kept_state.append((ts, device_id, value))
            elif thinner.keep(device_id, ts):
                kept_counter.append((ts, device_id, value))

        def write() -> None:
            log.add_states(kept_state)
            log.add_counters(kept_counter)

        await self.hass.async_add_executor_job(write)
        return len(kept_state) + len(kept_counter)
        _LOGGER.debug(
            "Bootstrapped %d state changes and %d counter readings from history",
            len(rows_state), len(rows_counter),
        )

    def _state_entity_of(self, device_id: str) -> str | None:
        subentry = self.config_entry.subentries.get(device_id)
        return subentry.data.get(CONF_STATE_ENTITY) if subentry else None

    async def _async_baseline_counters(self) -> None:
        """Put each counter's current reading on the timeline, once."""
        for counter_entity, device_ids in self._counter_entities.items():
            state = self.hass.states.get(counter_entity)
            wh = energy_wh(state)
            if wh is None:
                continue
            ts = state.last_updated.timestamp()
            for device_id in device_ids:
                self.diss.on_counter(device_id, ts, wh)  # ignored if already known
                if self.log is not None:
                    later = await self.hass.async_add_executor_job(self.log.counters, ts)
                    if not any(d == device_id for _, d, _ in later):
                        await self.hass.async_add_executor_job(
                            self.log.add_counter, ts, device_id, wh
                        )

    async def _async_log_state(self, ts: float, device_id: str, on: bool) -> None:
        if self.log is not None:
            await self.hass.async_add_executor_job(self.log.add_state, ts, device_id, on)

    # -- the tick ---------------------------------------------------------------------

    async def _async_update_data(self) -> WattSplitData:
        now = time.time()
        dt = min(now - self._last_ts, MAX_ENERGY_STEP_S) if self._last_ts else 0.0
        self._last_ts = now
        src = self.sources

        self._observe_rates()
        for entity_id, ts, on in self._debouncer.poll(now):
            self._apply_state(entity_id, ts, on)
        plan = choose_plan(src, self._period, self._evidence_option)
        self._retime(plan)

        # A derived house sensor may read exactly 0 W when one of its inputs
        # drops out. Detection ignores that reading; the display keeps the last
        # good value instead of flashing to zero.
        house_raw = self._read(src.house, now) if src.house else None
        house_clean = self._house_filter.filter(now, house_raw) if src.house else None
        if house_clean is not None:
            self._house_good = house_clean

        generation = {
            sensor: self._idle_generation.read(
                sensor, self._read(sensor, now), self.hass.states.is_state("sun.sun", "below_horizon")
            )
            for sensor in src.generation
        }

        def read(sensor: str) -> float | None:
            return generation[sensor] if sensor in generation else self._read(sensor, now)

        def detect_read(sensor: str) -> float | None:
            return house_clean if sensor == src.house else read(sensor)

        def show_read(sensor: str) -> float | None:
            if sensor == src.house:
                return None if house_raw is None else self._house_good
            return read(sensor)

        house = consumption_w(src, show_read)
        self._base.add(now, house)
        readings = channel_values(plan, src, detect_read)
        metered = self._read_measured(now)
        measured = metered_total(metered, self._parent)
        unsubtracted = readings
        inside = metered_by_channel(metered, self._parent, self._phase, plan.detect)
        readings = {c: v - inside[c] for c, v in readings.items()}
        if house is None or not readings:
            self.detector.reset()
            return WattSplitData(available=False, dt_s=dt)

        evidence = {e: v for e in plan.evidence if (v := self._read(e, now)) is not None}
        for toggle in self.diss.on_sample(now, {**readings, **evidence}):
            if self.log is not None:
                await self.hass.async_add_executor_job(self.log.add_toggle, toggle)
        if self._validators:
            # The shadow engine must still see the metered appliances' consumption.
            for device_id, validator in self._validators.items():
                truth = self._read(self._measured[device_id], now, ignore_age=True)
                validator.on_sample(now, {**unsubtracted, **evidence}, truth)

        steps = readings
        if self._search_total(plan):  # what the untracked power is made of
            total = house_clean  # the channels may be only some circuits of the house
            if not src.house and len(unsubtracted) == len(plan.detect):
                total = sum(unsubtracted.values())
            steps = {TOTAL: total - measured} if total is not None else {}
        edge = self.detector.update(now, steps)
        if edge is not None and self._capture is not None and len(self._capture[2]) < MAX_CAPTURE_STEPS:
            self._capture[2].append((edge.ts, edge.delta_w))
        if edge is not None:
            device_id = self.diss.on_edge(edge)
            if device_id is None:
                self._candidates_dirty = True
            if self.log is not None:
                await self.hass.async_add_executor_job(self.log.add_edge, edge, device_id)
        if self.evidence_detector is not None and evidence:
            ev_edge = self.evidence_detector.update(now, evidence)
            if ev_edge is not None:
                device_id = self.diss.on_edge(ev_edge, discover=False)
                if self.log is not None:
                    await self.hass.async_add_executor_job(
                        self.log.add_edge, ev_edge, device_id
                    )

        for device_id in self.diss.check_coherence(now, house, measured):
            _LOGGER.debug(
                "Closed the run of %s: %.0f W of the house is unmetered, less than the run claims",
                self.config_entry.subentries[device_id].title
                if device_id in self.config_entry.subentries
                else device_id,
                max(0.0, house - measured),
            )

        if self._candidates_dirty and now - self._candidates_at >= CANDIDATES_EVERY_S:
            # Not on every unexplained step: the association behind it is not free.
            self._candidates = self.diss.candidates()
            self._candidates_dirty = False
            self._candidates_at = now
            self._sync_issues()

        estimates = self.diss.snapshot()
        tracked = measured + sum(e.power_w for e in estimates.values())
        untracked = max(0.0, house - tracked)
        status = self._status(src, house, untracked, estimates, show_read)
        self._sync_setup_issue(status)
        return WattSplitData(
            available=True,
            house_w=house,
            measured_w=measured,
            untracked_w=untracked,
            dt_s=dt,
            estimates=estimates,
            candidates=self._candidates,
            detection=self._describe_detection(plan),
            validation=self._validation_report(),
            cross_checks=self._cross_checks(),
            base_w=self._base.value(),
            status=status,
        )

    def _sync_setup_issue(self, status: Status) -> None:
        """One Repairs item that lists what to do next, while there is something to do."""
        steps = tuple(c.message for c in status.checks if c.level != "ok")
        shown = steps if status.state != "ok" else None
        if shown == self._setup_issue:
            return
        self._setup_issue = shown
        if shown is None:
            ir.async_delete_issue(self.hass, DOMAIN, SETUP_ISSUE_ID)
            return
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            SETUP_ISSUE_ID,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="setup_steps",
            translation_placeholders={"steps": "\n".join(f"- {step}" for step in shown)},
        )

    def _status(self, src, house, untracked, estimates, read) -> Status:
        """The plain-language health check (see engine.status)."""
        subentries = self.config_entry.subentries
        appliances = []
        for device_id, spec in self.specs.items():
            sub = subentries.get(device_id)
            appliances.append(
                (device_id, sub.title if sub else device_id, spec.has_power, sub)
            )
        infos = tuple(
            ApplianceInfo(
                name=name,
                metered=metered,
                confidence=(est.confidence if (est := estimates.get(device_id)) else None),
                checkable=metered or bool(sub and sub.data.get(CONF_ENERGY_ENTITY)),
            )
            for device_id, name, metered, sub in appliances
        )
        composed = None
        if src.grid and (src.house or src.load):
            composed = consumption_w(replace(src, house=None, load=()), read)
        loads = None
        if src.load:
            values = [read(e) for e in src.load]
            loads = None if any(v is None for v in values) else sum(values)
        return build_status(
            StatusInput(
                appliances=infos,
                periods_s={e: self._period(e) for e in src.everything},
                grid=src.grid,
                generation=src.generation,
                house_entity=src.house,
                house_w=house,
                composed_w=composed,
                loads_w=loads,
                untracked_w=untracked,
                candidates=self._asked,
                base_ready=self._base.value() is not None,
                listening_for_s=self.listening_for_s,
            ),
            self.hass.config.language,
        )

    def occurrence_lines(self, candidate: Candidate) -> str:
        """The latest runs of a discovered load, one markdown line each, local time."""
        lines = []
        for start, duration, level in candidate.recent:
            begin = dt_util.as_local(dt_util.utc_from_timestamp(start))
            end = dt_util.as_local(dt_util.utc_from_timestamp(start + duration))
            lines.append(
                f"- {begin:%Y-%m-%d %H:%M}\u2013{end:%H:%M} "
                f"({format_duration(duration)}, {level:.0f} W)"
            )
        return "\n".join(lines)

    def channel_line(self, candidate: Candidate) -> str:
        """Which phase / circuit a discovered load shows up on, as a line to prepend.

        Empty with a single detection channel (nothing to tell apart) or when the
        steps have no per-channel breakdown.
        """
        plan = self._plan
        if plan is None or len(plan.detect) < 2 or not candidate.channels:
            return ""
        if any(channel == TOTAL for channel, _ in candidate.channels):
            return ""  # found in the sum: the phase is not known
        parts = []
        for channel, share in candidate.channels:
            state = self.hass.states.get(channel)
            name = (state.name if state else None) or channel
            parts.append(f"{name} ({share * 100:.0f}%)" if len(candidate.channels) > 1 else name)
        language = self.hass.config.language.split("-")[0]
        label = _CHANNEL_LABELS.get(language, "Phase / circuit")
        return f"{label}: {', '.join(parts)}\n\n"

    def _cross_checks(self) -> dict[str, Any]:
        """Whole-house channels versus the appliance's own energy counter."""
        subentries = self.config_entry.subentries
        return {
            subentries[device_id].title: check
            for device_id, check in self.diss.cross_checks().items()
            if device_id in subentries
        }

    def _validation_report(self) -> dict[str, Any]:
        """Per metered appliance: what the engine would have said without the sensor."""
        subentries = self.config_entry.subentries
        return {
            subentries[device_id].title: validator.report()
            for device_id, validator in self._validators.items()
            if device_id in subentries
        }

    def _describe_detection(self, plan: Plan) -> dict[str, Any]:
        thresholds = dict(self.detector.thresholds())
        if self.evidence_detector is not None:
            thresholds.update(self.evidence_detector.thresholds())
        return {
            "mode": plan.kind,
            "detecting_on": [TOTAL] if self._search_total(plan) else list(plan.detect),
            "evidence_only": list(plan.evidence),
            "update_period_s": {
                e: round(p) for e in self._tracked_entities() if (p := self._period(e))
            },
            "min_step_w": {c: round(t) for c, t in thresholds.items()},
            "shortest_run_s": {
                c: round(tm.shortest_run_s) for c, tm in self._chan_timing.items()
            },
        }

    # -- actions (called from entity services) ---------------------------------------------

    def _persist(self, device_id: str, **changes: Any) -> None:
        entry = self.config_entry
        subentry = entry.subentries[device_id]
        self.hass.config_entries.async_update_subentry(
            entry, subentry, data={**subentry.data, **changes}
        )  # the entry's update listener reloads and replays

    def pin(self, device_id: str) -> None:
        spec = self.specs.get(device_id)
        if spec is None or spec.has_power or spec.is_latent:
            raise ServiceValidationError(
                "Only appliances with an on/off entity and no power sensor can be pinned"
            )
        self.diss.pin(device_id)
        spec = self.diss.spec(device_id)
        if not spec.power_levels_w:
            raise ServiceValidationError("Nothing learned yet; nothing to pin")
        self._persist(
            device_id,
            **{
                CONF_POWER_MODE: PowerMode.PINNED.value,
                CONF_POWER_LEVELS: format_levels(spec.power_levels_w),
            },
        )

    def assign_candidate(self, device_id: str, level_w: float) -> None:
        if not self.diss.is_latent(device_id):
            raise ServiceValidationError(
                "Candidates can only be assigned to latent appliances"
            )
        subentry = self.config_entry.subentries[device_id]
        prefill: dict[str, Any] = {}
        if not subentry.data.get(CONF_MATCH_CHANNELS) and (
            channel := self._single_channel_of(level_w)
        ):
            prefill[CONF_MATCH_CHANNELS] = [channel]  # issue #25: it can be told by phase
        levels = self.diss.assign_candidate(device_id, level_w)
        self._persist(
            device_id,
            **{
                CONF_POWER_MODE: PowerMode.KNOWN.value,
                CONF_POWER_LEVELS: format_levels(tuple(round(level) for level in levels)),
                **prefill,
            },
        )

    def _single_channel_of(self, level_w: float) -> str | None:
        """The one phase / circuit almost all of a discovered load's power is on, if any."""
        found = [c for c in self.diss.candidates() if abs(c.level_w - level_w) <= 0.1 * level_w]
        if not found:
            return None
        nearest = min(found, key=lambda c: abs(c.level_w - level_w))
        if nearest.channels and nearest.channels[0][1] >= 0.8 and nearest.channels[0][0] != TOTAL:
            return nearest.channels[0][0]
        return None

    # -- diagnostics ------------------------------------------------------------------------

    # -- discovered loads: Repairs ---------------------------------------------------------

    @staticmethod
    def _issue_id(candidate: Candidate) -> str:
        # level and typical run length, so a pump's 6-minute cycles and a heater's
        # 2-hour runs at the same power are different items
        bucket = int(math.log(max(candidate.median_duration_s / 60.0, 0.5) / 0.5, 4))
        return f"candidate_{int(round(candidate.level_w / 100.0)) * 100}_{bucket}"

    def snooze_candidate(self, level_w: float, duration_s: float) -> None:
        """The user does not know what this load is: ask again when it next runs."""
        self._snoozes.add(level_w, duration_s, time.time())
        self._snoozes.changed = False
        self._save_snoozes()
        self._sync_issues()

    def _save_snoozes(self) -> None:
        self._snooze_store.async_delay_save(
            lambda: {"snoozed": self._snoozes.as_list()}, 1.0
        )

    def _sync_issues(self) -> None:
        """Ask the user about the biggest recurring unexplained loads.

        Each becomes a fixable item in Settings > Repairs. A load the user dismisses
        stays dismissed (the registry keeps that across re-creation); one that is
        assigned leaves the engine's inbox and so disappears here.
        """
        titles = {sid: sub.title for sid, sub in self.config_entry.subentries.items()}
        registry = ir.async_get(self.hass)

        def ignored(candidate: Candidate) -> bool:
            entry = registry.async_get_issue(DOMAIN, self._issue_id(candidate))
            return entry is not None and entry.dismissed_version is not None

        # A skipped load waits for its next run; an ignored one is never asked again.
        # Neither may take one of the few slots from a load nobody has answered yet.
        visible = self._snoozes.visible(self._candidates, time.time())
        if self._snoozes.changed:
            self._snoozes.changed = False
            self._save_snoozes()
        ranked = sorted(
            (
                c
                for c in visible
                if c.coherent  # runs that last wildly different times are several sources
                and c.count >= ISSUE_MIN_COUNT
                and c.level_w >= ISSUE_MIN_LEVEL_W
                and not ignored(c)
            ),
            key=lambda c: -c.count * c.level_w * c.median_duration_s,
        )
        # The hint counts what Repairs asks about, not every load seen twice (#39).
        self._asked = len(ranked)
        ranked = ranked[:MAX_ISSUES]
        wanted = {self._issue_id(c): c for c in ranked}
        for issue_id in self._issue_ids - set(wanted):
            # Deleting an ignored item would drop its dismissal from the registry,
            # and it would come back as new (issue #12). Leave it where it is.
            entry = registry.async_get_issue(DOMAIN, issue_id)
            if entry is not None and entry.dismissed_version is not None:
                continue
            ir.async_delete_issue(self.hass, DOMAIN, issue_id)
        for issue_id, c in wanted.items():
            likely = titles.get(c.likely_device) if c.likely_device else None
            recent = self.occurrence_lines(c)
            channels = self.channel_line(c)
            key = "discovered_load" + ("" if c.concentrated else "_spread") + ("_likely" if likely else "")
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                issue_id,
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key=key,
                translation_placeholders={
                    "level": f"{c.level_w:.0f}",
                    "count": str(c.count),
                    "days": str(c.days),
                    "hours": str(len(c.hours)),
                    "minutes": f"{c.median_duration_s / 60:.0f}",
                    "hour": f"{c.typical_hour:02d}",
                    "likely": likely or "",
                    "share": f"{c.share_on * 100:.0f}",
                    "recent": recent,
                    "channels": channels,
                },
                data={
                    "level_w": round(c.level_w),
                    "likely_device": c.likely_device or "",
                    "count": c.count,
                    "days": c.days,
                    "hours": len(c.hours),
                    "minutes": round(c.median_duration_s / 60),
                    "duration_s": round(c.median_duration_s),
                    "hour": c.typical_hour,
                    "likely": likely or "",
                    "share": round(c.share_on * 100),
                    "recent": recent,
                    "channels": channels,
                },
            )
        self._issue_ids = set(wanted) | {
            i
            for i in self._issue_ids - set(wanted)
            if (e := registry.async_get_issue(DOMAIN, i)) is not None
            and e.dismissed_version is not None
        }

    def latent_options(self) -> list[dict[str, str]]:
        """Appliances without an entity, as choices for a discovered load."""
        return [
            {"value": sid, "label": sub.title}
            for sid, sub in self.config_entry.subentries.items()
            if self.specs.get(sid) is not None
            and self.specs[sid].is_latent
            and not self.specs[sid].is_variable  # it follows every step; levels would turn it into a fixed one
        ]

    # -- assisted identification ("I am turning it on now") --------------------------

    def start_capture(self, device_id: str) -> None:
        """Start watching the house: what changes until ``finish_capture`` is this appliance."""
        spec = self.specs.get(device_id)
        if spec is None or not spec.is_latent or spec.is_variable:
            raise ServiceValidationError(
                "Assisted identification is for appliances without an entity and with fixed power"
            )
        running = self._capture
        if running is not None and running[0] != device_id and time.time() - running[1] < 7200:
            raise ServiceValidationError("Another identification is already running")
        # starting again for the same appliance (or after two hours) begins afresh
        self._capture = (device_id, time.time(), [])

    def cancel_capture(self) -> None:
        self._capture = None

    # -- listening: identify an appliance that is not registered yet --------------------------

    @property
    def listening_for_s(self) -> float | None:
        """How long WattSplit has been listening for a new appliance, if it is."""
        if self._capture is None or self._capture[0] != LISTEN_ID:
            return None
        return time.time() - self._capture[1]

    def start_listening(self) -> None:
        """The user is about to switch an appliance on: record every step until it ends."""
        running = self._capture
        if running is not None and running[0] != LISTEN_ID and time.time() - running[1] < 7200:
            raise ServiceValidationError("Another identification is already running")
        self._capture = (LISTEN_ID, time.time(), [])

    def finish_listening(self, name: str | None = None) -> float:
        """The appliance was switched on and off. With a name it is registered right away;
        without one WattSplit asks what it is in Settings > Repairs."""
        if self.listening_for_s is None:
            raise ServiceValidationError("WattSplit is not listening")
        _, started, steps = self._capture  # type: ignore[misc]
        self._capture = None
        ended = time.time()
        try:
            result = analyse_capture(steps, started, ended)
        except CaptureError as err:
            raise ServiceValidationError(f"Could not identify it: {err}. Try again.") from err
        level_w = float(round(result.level_w))
        if name and name.strip():
            self.create_appliance(name.strip(), level_w)
        else:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                f"identified_{int(ended)}",
                is_fixable=True,
                severity=ir.IssueSeverity.WARNING,
                translation_key="identified_load",
                translation_placeholders={
                    "level": f"{level_w:.0f}",
                    "minutes": f"{result.on_s / 60:.0f}",
                },
                data={"level_w": level_w, "duration_s": result.on_s},
            )
        return level_w

    def finish_capture(self, device_id: str) -> float:
        """Stop watching, give the appliance the power it drew, and return that power."""
        if self._capture is None or self._capture[0] != device_id:
            raise ServiceValidationError("No identification is running for this appliance")
        _, started, steps = self._capture
        self._capture = None
        try:
            result = analyse_capture(steps, started, time.time())
        except CaptureError as err:
            raise ServiceValidationError(f"Could not identify it: {err}. Try again.") from err
        self.assign_candidate(device_id, round(result.level_w))
        return result.level_w

    def confirm_cycle_level(self, device_id: str, level_w: float) -> None:
        """The user says: steps of this size are this device's own, while it runs."""
        if device_id not in self.specs or self.specs[device_id].is_latent:
            raise ServiceValidationError("Only appliances with an on/off entity cycle")
        self.diss.add_cycle_level(device_id, level_w)
        subentry = self.config_entry.subentries[device_id]
        known = parse_levels(subentry.data[CONF_CYCLE_LEVELS]) if subentry.data.get(CONF_CYCLE_LEVELS) else ()
        merged = sorted({*known, round(level_w)})
        self._persist(device_id, **{CONF_CYCLE_LEVELS: format_levels(tuple(merged))})

    def create_appliance(self, title: str, level_w: float) -> None:
        """The user says: this load is a new appliance, with this name."""
        subentry = ConfigSubentry(
            data=MappingProxyType(
                {
                    CONF_POWER_MODE: PowerMode.KNOWN.value,
                    CONF_POWER_LEVELS: format_levels((level_w,)),
                }
            ),
            subentry_type=SUBENTRY_APPLIANCE,
            title=title,
            unique_id=None,
        )
        self.diss.discovery.consume(level_w)
        self.hass.config_entries.async_add_subentry(self.config_entry, subentry)

    def diagnostics(self) -> dict[str, Any]:
        """Everything needed to understand what the engine sees and believes."""
        plan = self._plan
        return {
            "sources": {
                "grid": list(self.sources.grid),
                "load": list(self.sources.load),
                "generation": list(self.sources.generation),
                "battery": list(self.sources.battery),
                "house": self.sources.house,
                "invert_grid": self.sources.invert_grid,
            },
            "plan": None
            if plan is None
            else {
                "kind": plan.kind,
                "detect": list(plan.detect),
                "members": {c: list(s) for c, s in plan.members},
                "evidence": list(plan.evidence),
            },
            "metered_phase": dict(self._phase),
            "update_period_s": {e: self._period(e) for e in self._tracked_entities()},
            "timing": {
                c: {
                    "settle_s": tm.settle_s,
                    "window_s": tm.window_s,
                    "skip_s": tm.skip_s,
                    "min_window_s": tm.min_window_s,
                    "shortest_run_s": tm.shortest_run_s,
                }
                for c, tm in self._chan_timing.items()
            },
            "engine": self.diss.describe(),
            "validation": self._validation_report(),
            "cross_checks": self._cross_checks(),
        }
