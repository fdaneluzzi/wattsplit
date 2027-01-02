# Changelog

## Unreleased

- Fix (#5, #44): a *variable power* appliance (an induction hob) with an on/off entity no longer takes a step away from an appliance whose declared level fits it better (a kettle running while the hood is on), and its power is capped at what the home draws minus the other running inferred appliances, so a missed fall can no longer leave it above the whole house.
- A *variable power* appliance that pulses its full power on and off (an induction hob on a low setting) now reads as one steady use: after three short pulses in a row it shows the average power over the session and stays on until it has been quiet for three minutes. The energy is the same, and the on/off sensor no longer flickers every few seconds.

## 0.9.2 - 2027-01-02

- Fix: on Home Assistant 2027.1 the Energy dashboard import found no grid, solar, battery or devices, and adding the estimates to the Energy dashboard was dropped without an error. 2027.1 keeps the dashboard settings as `sources` and `devices`; both the new and the old form are read and written now, including the automatic "Keep appliances in the Energy dashboard" sync (thanks @Rustam751, #45).

## 0.9.1 - 2026-12-31

- Fix (#40): a metered appliance whose power sensor stays silent is no longer dropped after 15 minutes. Many sensors only report when the value changes, so a steady load (a heat pump, a network rack) was moved to untracked and came back as a false discovered load. Its last reading is now kept while the state is numeric, and dropped only when it is `unavailable` or `unknown`. The grid, house and generation sensors keep the 15-minute limit.
- Fix (#39): the **Next step** hint counted every load seen twice, so it could send you to an empty Settings > Repairs. It now counts only the loads Repairs really asks about.

- New option **Keep appliances in the Energy dashboard** (on for new setups, off for existing ones until ticked in the options): the estimated energy of every appliance that has no energy counter or power sensor of its own (a pool pump, a shower...) is added to the Energy dashboard as an individual device when the appliance is created, and taken out again when the appliance, or the integration, is removed, so no broken entry is left behind. Only what WattSplit added is ever removed; a device you added or removed by hand is left alone, and appliances that already have a counter are not added, so nothing is counted twice. It replaces the one-time "Add estimates to the Energy dashboard" checkbox, which stays for now.

## 0.9.0 - 2026-12-30

- **Listening mode** to identify an appliance without registering anything first: press **Start listening**, switch the appliance on, wait a few minutes, switch it off and press **Finished listening** (also the actions `wattsplit.start_listening` and `wattsplit.finish_listening`, the latter with an optional name). WattSplit takes the power the appliance spent most of its time at and asks "what was it?" in Settings > Repairs, where you name it, give it to an appliance that is waiting, or throw it away. The **Next step** sensor says that it is listening and what to do next. It builds on the assisted identification of 0.6.0, which needed an appliance registered beforehand and Developer tools.

- The Status checks are listed warnings first, so the **Next step** sensor shows the most important thing to do instead of a hint.

## 0.8.1 - 2026-12-30

- Fix: adding appliances one right after the other could log a `KeyError` while the entry was loading, because a new appliance was not yet known to the engine. It is now skipped and set up by the reload it triggers.
- The things to do no longer hide in the Status sensor's attributes: a new **Next step** sensor shows the first one as text on the device page, and a **Settings > Repairs** item, "WattSplit: what to do next", lists all of them and goes away by itself when nothing is left.

## 0.8.0 - 2026-12-29

- New diagnostic **Status** sensor (`ok`, `attention` or `setup`) that checks the whole setup in plain words (Portuguese, German and English) and lists what to do next in its `next_steps` attribute: no appliances yet, a slow generation sensor next to a fast meter, a house sensor that disagrees with grid + generation, load sensors adding up to more than the house, a large unexplained share, discovered loads waiting in Repairs, appliances still learning. `docs/dashboard-card.yaml` is a ready-made dashboard card that shows it.

## 0.7.0 - 2026-12-29

- The **Variable** power mode now also works for an appliance with an on/off entity (a dishwasher that reports "running" for the whole programme but heats only part of it, a heat pump with a slow ramp). The entity decides when a run starts and ends; while it is on, unexplained steps move the power between 0 and the declared maximum. Slow ramps that produce no clear step are not followed yet (issue #26).
- New optional **Phases of the appliance** field (shown when several phases or circuits are measured): a step only matches the appliance when most of its power is on those phases, which tells apart appliances of similar power on different phases. It is filled in when you assign a discovered load that sits on a single phase. Empty keeps today's behaviour (issue #25).
- New optional **Report delay of the entity (s)** for an appliance with an on/off entity and a declared power: for an entity that reports late (one derived from the loads, or polled in the cloud). When the entity changes, WattSplit looks back that long for the one unexplained step of the right sign and size and takes it as the change, so the step is no longer offered as an unknown load and the run starts at the step. With more than one fitting step it takes none. Without the setting nothing changes (issue #27).
## 0.6.1 - 2026-12-29

- Fix: WattSplit stayed on "Failed to set up" after Home Assistant started when appliances with a very chatty energy counter were imported (issue #22). The history copied from the recorder at the first start was written row by row, one commit each, and held up startup. It is now written in one transaction, in the background, and counter readings are thinned to one a minute (plus the ones right after an on/off change), both there and in the live log.
- The Energy dashboard import links an appliance's power sensor, when the device has exactly one, instead of the on/off entity and counter: it is metered, so it is not estimated.
- Fix: with several phases or circuits, metered appliances were subtracted from the untracked power but not from the signal searched for loads, so an appliance with its own power sensor was reported as a discovered load. The search now uses the house sensor, or the sum of the phases, and subtracts them too (issue #21).
- An appliance with a power sensor has a new optional **Phase / circuit** field, shown when several are measured. Once every one of them has its phase, each phase is searched on its own again, which finds smaller loads.
- Fix: a solar inverter that goes offline at night, or stops reporting because its value no longer changes, made every WattSplit entity unavailable. It now counts as 0 W while the sun is down or if its last reading was next to nothing. In daylight a missing inverter still makes the values unavailable instead of wrong.
- German translation.
- The help text of the load sensors now says that individual metered plugs belong under appliances, not there.

## 0.6.0 - 2026-12-16

- Assisted identification (issue #10): two new actions on an appliance without an entity, `wattsplit.start_identification` ("I am turning it on now") and `wattsplit.finish_identification` ("I turned it off"). WattSplit watches the steps in between and gives the appliance the power it spent most of its time at, as if you had answered a Repairs item. It refuses and says why when nothing changed, power did not come back to where it started, or the run was too short to be a level. Suggested by rizsher.

- Nested meters: a metered appliance can now name a **parent appliance** (another appliance with a power sensor that feeds it, such as a metered plug behind which a power strip has metered outlets, or a metered subpanel). The parent's reading already includes its children, so only what is left of it is subtracted from the house signal in addition to the children's own readings; before, the same watts were subtracted twice. Requested on issue #8.
- Repairs: with more than one measurement channel (for example one sensor per phase), each discovered load now says which phase or circuit it shows up on, with the share of its power on each ("Phase / circuit: Deye L2 (80%), Deye L3 (20%)"). The `Discovered loads` sensor has the same breakdown under `channels`. Suggested by Yoshieka on issue #4.
- Discovered loads: a load that switches its full power on and off with a short period (an induction hob on a low setting, 1 s on / 1 s off) is now one run per use, not dozens of runs of a few seconds: three or more short pulses that follow each other within 3 minutes become a single run from the first rise to the last fall. First step of issue #5.
- New power mode `variable` for appliances without an on/off entity and without fixed power levels (an induction hob, a multi-stage heater, a dryer's cooling phase): you declare the most the appliance can draw, and it follows every step between a rise that starts it and the fall back to zero that ends it. An appliance with a fixed level that fits a step still takes it first (issue #5).

## 0.5.4 - 2026-12-15

- Fix: ignoring a discovered load in Settings > Repairs did not stick. The item was deleted when it left the inbox and created again a minute later, no longer ignored. An ignored item is now left in the registry (issue #12).
- Fix: an appliance with no entity could stay "on" for hours when the home was busy but the busy part was metered. The coherence check now takes the power of appliances with their own meter off the whole home before comparing it with what the running inferred appliances claim, and with metered appliances present it expects the run to fit in what is left with less slack (issue #14).
- Fix: a Home Connect (Bosch, Siemens, Neff) appliance linked through its operation-state sensor never turned on, because that sensor says `run`, not `running` (issue #7). `run` now means on, and `inactive` and `delayedstart` mean off; such a sensor is also picked over the appliance's power switch.

## 0.5.3 - 2026-11-16

- Fix: answering a discovered load with "one of my appliances" replaced the appliance's power levels with the new one instead of adding it, so every answer undid the previous one (issue #6). The levels are now merged; a level the appliance already covers is not added twice.

- Discovered loads: the inbox now pairs a rise with a fall only when they share the same phases, preferring the rise whose phases look most like the fall's (a rise and a fall that share almost no phase are different loads), and a group whose runs overlap in time is no longer offered as one load: one appliance cannot be on twice at once. On one house this removed a third of the pairs found by size alone. The `Discovered loads` sensor shows `overlapping_runs_share` per load.

- Repairs: a new answer, "Skip for now: I do not know what it is. Ask me again the next time it runs". A skipped load leaves the inbox and comes back, with its new run listed, the next time it runs (or after 60 days). Home Assistant's own "Ignore" on the item still hides a load for good, and ignored or skipped loads no longer take one of the three inbox slots from a load nobody has answered yet.

## 0.5.2 - 2026-11-12

- Run limit of an appliance with no entity: until it has finished five runs it is capped at 2 hours (it used to have no limit), and afterwards the limit follows the median and third quartile of its own runs (at least 15 minutes, eight times the median) instead of the 90th percentile, so a stuck run among the first few cannot raise it for good. Three similar runs that end by a down-step past the limit teach it a real long cycle. Suggested by Squixx on issue #3.

## 0.5.1 - 2026-11-12

- Fix: an appliance with no entity could stay "on" for hours after a missed down-step (issue #3), inflating its energy and zeroing the untracked power. Now a rise of the appliance's own size while it is "on" starts a new run, an inferred run is closed when the whole-home power is far below what the running inferred appliances claim, and a run far longer than any it has finished is closed. A closing step also goes to an open run over a weaker claim by an appliance with an entity.
- The Repairs question for a discovered load now lists its latest runs (date, start-end, length, power), and the `Discovered loads` sensor exposes, per load, runs by hour of day, runs by length and the latest runs (issue #2).
- New `Base load` sensor: what the home draws when nothing is going on (low percentile of the last 24 h of per-minute whole-home power). It is the part of "untracked" no appliance will explain.
- The diagnostic `Accuracy check` is renamed `Estimate error`: its value is a mean difference in percent (lower is better) and it now says how many appliances it compared.
- Fix: the discovery inbox paired a rise with the oldest matching fall, inventing runs of hours when a fall was lost; it now pairs each fall with the most recent rise.

## 0.5.0 - first public beta

- Estimates per-appliance power, energy and on/off from a whole-home signal: grid, per-phase, load, solar and battery sensors, any number of each, any update rate.
- Appliances with an on/off entity learn their power from the house signal and from their own energy counter; appliances with no entity are detected from recurring steps.
- Settings > Repairs asks "what is this?" for recurring unexplained loads (part of an appliance, one of yours without a sensor, or a new appliance).
- Import appliances from the Energy dashboard; optionally add the estimates back to it.
- Learns from the recorder's last 10 days at first start; learning survives restarts through a local edge log.
- English interface with a Brazilian Portuguese translation.
