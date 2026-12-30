# CCA Design Decisions (intentional deviations)

Every entry here looks like an inconsistency but is deliberate. Read this before
"harmonizing", unifying, or cleaning up anything that seems asymmetric —
especially resident/manual-override gates, pending preserve/discard asymmetries,
and invalid-sensor-state handling. Restart/outage handling has its own file:
`recovery.md`.

---

## Design Decisions (intentional deviations from the general patterns)

### Resident transitions replace earlier manual intent

The resident sensor handler always persists `res` and deliberately does **not**
consume `manual_allows_event` / `override_flags.*` for its target movement.
Presence transitions are configured ownership-changing events: when the
resident leaves or arrives, the cover follows the newly applicable
resident-derived target even while `man == 1`.

This does not weaken the state/effect split. Pause, Force and additional
conditions can still suppress the drive while `res` advances. An already
reached target is a no-op. Only an actual dispatched resident movement clears
`man`; a state-only resident update preserves it.

`manual_allows_event` is deliberately named for the **event policy**, not the
destination state. A shading event can move to the ventilation floor and still
uses `.shd`; a contact event can restore shading and still uses `.vnt`.

The `ignore_*_after_manual` options govern their owning scheduled,
environmental and contact-ventilation event classes, not resident transitions.
This is intentional. Do not "harmonize" the resident handler by routing it
through the ordinary Manual gates.

### Opening handler preserves shading-start pending **only while still warranted**; closing handler discards it

When the opening trigger fires while a shading-start pending is active (`pnd == 'beg'`) **and shading is still warranted**, the opening handler **preserves** `pnd`, `ts.due`, and `ts.arm` and defers to the `t_shading_start_execution` trigger (which fires 1 second later at `ts.due = window_start + 1`). "Still warranted" is the variable `shading_start_warranted` = `shading_start_conditions_met or (independent-temperature path active)` — it mirrors the execution gate exactly.

When the closing trigger fires while a shading-start pending is active, the closing branches **discard** `pnd`/`ts.due`/`ts.arm` by setting them to `non`/`0`/`0`.

**Rationale:** At closing time, a shading-start intent from earlier in the day is no longer relevant — the cover is about to close regardless. Driving it to the shading position only to immediately close it would be wrong. At opening time, the intent is still valid **provided the conditions are still met** — the execution trigger should handle the drive.

**Stale-pending guard (Issue #514):** A pending can be armed before the opening time (brightness briefly exceeds the threshold) and then go stale when the conditions fall back below the threshold *before* the opening time. The `t_shading_start_execution` trigger only ever drives into the shading position or retries/aborts — it **never opens the cover**. So if the opening handler deferred unconditionally, a stale pending would leave the cover stuck closed all morning. The "Opening skipped: Shading start pending" branch therefore gates on `shading_start_warranted`; when the pending is stale the branch is skipped, execution falls through to "Normal opening", which drives the cover open and clears `pnd`/`ts.due`/`ts.arm`.

This asymmetry is intentional. Do not "harmonize" the closing handler to preserve pending — it must discard it. Do not remove the `shading_start_warranted` gate from the opening "skip" branch — that reintroduces #514.

**User condition (Bug Pattern AY):** "mirrors the execution gate" is only true together with the user's `auto_shading_start_condition`, which a template variable cannot evaluate. Both handoff branches (defer and the #555 arm) therefore also carry the shared `*auto_shading_start_condition_check` YAML condition; with the condition false the opening is not handed over at all and falls through to "Normal opening". The abort `default:` of the shared retry routine additionally reconciles an `opn` target behind the normal-opening gates, so no abort reason can leave a held-back opening closed. Do not gate the handoff on the warranted variable alone again, and do not turn the abort back into a pure pending clear.

**Branch order (#651):** The re-arm branch "Opening: Shading warranted, arm pending" (#555) sits **before** the "Already in open position" shortcut. Invariant 15 now preserves pending through manual detection, but other legitimate no-pending states still need this handoff; with the shortcut first, an already-open cover can consume the run before warranted shading is armed (Bug Pattern AR). Do not move the shortcut back in front of the arm branch.

### Midnight reset (BRANCH 11) sets `man: 0` without driving

The "Reset shading status that is no longer required" branch writes `man: 0` even though it does not drive the cover. This is an intentional exception to Invariant 7.

**Rationale:** Midnight is the natural reset point for the daily automation cycle. Clearing `man` here ensures stale manual overrides do not block the next day's automation. In practice the branch only fires when shading was active (or pending) at midnight — and in those scenarios the user typically did not override manually, so `man` is already `0`. The explicit reset is a defensive safeguard and is documented as a deliberate exception.

### The force pause is part of every drive gate (CCA 2026.07.13 V6)

`is_paused` used to be checked only inside `cover_move_action` / `tilt_move_action` — the *movement* was suppressed, but everything keyed to the *drive decision* still ran: the user's before/after actions in `drive_with_actions` fired ("cover is opening" notifications with no movement), and the `man:` reset followed `will_drive` (Invariant 7), so a paused run cleared a manual override although nothing moved.

The pause is therefore part of **every** drive gate: all five `state_gates`, every branch-local `will_drive`, and the inline `run:`/`if:` gates of the force handlers and the shading-end drive.

Semantics: a paused run **records** its state transition (helper write, `bas`/`shd`/`win`/`frc` all updated — that is what makes the pause-resume instant) but does not drive, does not run drive actions, and does not touch `man`. When the pause ends, `t_force_pause_disabled` (or, after an outage of the pause entity, its `t_recovery` trigger) drives the cover to `effective_state` — that handler's own `will_drive` is `not is_paused`, guarding the queued-run race where the pause was re-enabled before the resume run executed.

**The actuation-point checks are live reads.** `apply_transition` first re-reads
the cover's position and tilt live and notes whether the cover is travelling — a run
that executes after another one moved the cover must not project from its trigger-time
snapshot, and a cover in motion reports a position nothing can be decided on, so it
counts as away from every position target (Bug Pattern BD / #726). The same holds within
`drive_time` after CCA's own last dispatched drive (`position_unconfirmed`, Bug Pattern BK /
#740): a polled cover still reports the position from before that drive. It then projects
whether position or relevant tilt differs outside tolerance. After any pre-drive delay it reads
`states(force_pause)` and `instance_active` directly, before any user action runs,
and compares the four force entities against the planning snapshot: a force that
switched during the delay withholds the drive (its own run, queued behind, owns the
new target), an unreadable one counts as unchanged. A full drive then runs the selected before-action and re-reads
both ownership gates once more in `drive_with_actions`. This closes the remaining
race when a user before-action itself waits. The cover and tilt movement anchors
re-read again before their respective service stages because tilt alignment and
cover movement can introduce further waits. The first stage that passes sets
`drive_dispatched`; a later ownership loss can stop the remaining stages without
denying that a partial movement already occurred. Raw tilt-only plans use the
same tilt-stage check. A pause enabled, or a hand-over performed, before any
stage therefore stops movement, the after-action, the drive timestamp and the
automatic manual clear together.

When **default cover actions are disabled**, the user after-action is the
configured movement implementation rather than an optional notification.
CCA cannot inspect whether that sequence calls a cover service, so after the
same projection and live ownership checks, entering the custom-only pipeline
counts as `drive_dispatched`. This preserves the documented custom-actions-only
contract and keeps `d` / the automatic manual clear aligned with that contract.

Enforced by `tests/test_apply_transition_architecture.py::TestForcePauseIsPartOfEveryDriveGate` — a new branch whose drive gate ignores the pause fails structurally. The live actuation gates are pinned by `TestActuationPointLiveGates`, the post-delay force comparison by `TestPostDelayLiveForceGate` and the live position re-read by `TestApplyTransitionReReadsThePositionLive` in the same file.

### Triggers from/to an invalid sensor state are deliberately ignored

The contact handler ("Contact sensor state changed") gates on **both** the previous and the new trigger state being valid:

```yaml
- "{{ trigger.from_state.state not in invalid_states }}"
- "{{ trigger.to_state.state not in invalid_states }}"
```

(`invalid_states` = `''`, `unavailable`, `unknown`, `none`, `None`, `null`, `query failed`, `[]`.) The global condition additionally rejects any trigger whose `to_state` is invalid.

**Rationale:** A state transition that touches an invalid state is not a real, trustworthy physical event — it is a sensor dropout (connectivity loss, battery, restart) or a recovery from one. Acting on such transitions would move covers based on noise. CCA therefore ignores transitions **into** an invalid state (`on → unavailable`) **and out of** one (`unavailable → off`).

**Known consequence (Issue #505):** If a window contact sensor goes `on → unavailable` (instead of cleanly `on → off`) while CCA holds the cover in the lockout/open position (status `lock`), and the sensor later recovers `unavailable → off`, the recovery transition is ignored. `win` stays `opn` in the helper and a remembered shading (`shd=1`) is not applied until another trigger updates the window state — the cover can stay stuck in `lock`.

**This is intentional, not a bug.** The root cause is an unstable contact sensor reporting `unavailable`. The fix belongs at the sensor (battery / radio range), not in the blueprint. Do **not** remove the `from_state` guard to "process recovery transitions" — that would make CCA act on sensor dropouts. Do not "harmonize" this away.

### Attribute-only re-triggers on contact/resident sensors are ignored (Issue #550)

The contact (`t_contact_tilted_changed`, `t_contact_opened_changed`) and resident (`t_resident_update`) triggers are plain `trigger: state`. By default a HA state trigger with only an `entity_id` fires on **every** change of the state object — including **attribute-only** changes where the actual `on`/`off` value is unchanged (internal `match_all` mode).

The fix is applied **at the trigger**, not in a global condition: each of the three triggers carries `not_to`. Setting *any* of `from`/`to`/`not_from`/`not_to` flips HA out of `match_all`, so the trigger only fires on real state-value transitions and silently drops attribute-only changes:

```yaml
- trigger: state
  entity_id: !input contact_window_tilted
  not_to:
    - "unavailable"
    - "unknown"
  ...
```

**Why the trigger, not a global condition:** A global `condition` still lets the automation *start* — HA records a (stopped) trace for every triggered run. Filtering at the trigger means the automation never runs at all → no trace, no queue entry, no logbook noise. `not_to`/`not_from` require HA ≥ 2023.4; the blueprint's `min_version` (2025.4.0, required by the transition architecture's outer-scope variable updates) covers this.

**Rationale:** A user binding a "noisy" entity to one of these inputs — classically a HA **Threshold helper** built on `sun.elevation`, whose `sensor_value` attribute updates on every elevation step — would otherwise re-fire the whole automation every few minutes although the entity's real state changes only twice a day. There was never any functional harm (`mode: queued`, every branch idempotent), only trace/logbook noise.

**Why `not_to` (not `to`):** Contact/resident sensors can report `on`/`off` *or* `true`/`false`, so an allow-list (`to: [...]`) would be fragile. `not_to: [unavailable, unknown]` only excludes the dropout sentinels, keeps every real transition, and aligns with the existing `invalid_states` handling (the `to_state` invalid-state guard in the global conditions and the contact handler). The `from`-side recovery guard (#505) stays in the action conditions — `not_to` does not touch it.

**Scope:** Only contact + resident. The manual triggers (`t_manual_position`, `t_manual_tilt`) deliberately react to attribute changes (`current_position` / `current_tilt_position`) and must **not** get `not_to`.

---

### Tilt is part of status detection, but the last applied tilt is NOT persisted (#558)

The position checkers (`in_open/close/shading/ventilate_position`) compare the
current tilt against the target tilt within `tilt_position_tolerance` (an
absolute dead-band, analogous to `position_tolerance`). This lets states that
share the same cover position be told apart by their tilt angle (e.g.
`closed`/`shading`/`ventilate` all at position `0`). The same dead-band gates
manual tilt-change detection so small tilt jitter is not read as manual.

`in_shading_position` compares against the **dynamically computed**
`shading_tilt_position`. When the sun crosses a tilt-stage threshold, the target
briefly differs from the physically applied tilt until the `t_shading_tilt_*`
trigger re-drives — so the checker can read "not in shading position" for that
short window. This volatility is **intentionally not** stabilized by persisting
the last applied tilt in the helper (a `tp` field was considered and rejected):
the status helper holds *logical* state, not the last *physical* tilt. A
stateless fix (accepting any configured shading stage) is also rejected — it
would reintroduce the #558 ambiguity (e.g. a closed cover at tilt `0` matching a
shading stage configured to `0`). The volatility does not occur at all with a
single (non-staged) shading tilt.

Do not re-add a `tp`/last-tilt helper field to "fix" this.

---

### Alternate shading position resolves live via `effective_shading_position` (#580)

An optional second shading depth (`shading_position_alt`) is active while the
gating entity (`shading_position_alt_entity`, `binary_sensor`/`input_boolean`)
is `on`. The single source of truth is the `effective_shading_position`
variable (full `variables:` block — it calls `states()`, so it must not move
into `trigger_variables:`, Invariant 10). **Every** shading consumer reads it:
`in_shading_position`, all shading-related `position_comparisons`, and every
drive site (`target_position`). Never reference the raw `shading_position`
input in a consumer — that silently breaks the alt depth.

The mid-shading depth switch is handled by `t_shading_position_alt` + the
"Check for alternate shading position" branch (3b), modeled on "Check for
shading tilt": the reducer branch remains reachable while `shd == 1`; force,
resident, window and manual belong to its `will_drive` effect gate. It
re-applies the shading **tilt** after the position move (a position drive
physically disturbs the slat angle on tilt covers). The central transition
anchor clears `man` only after a real dispatch (Invariants 1+7).
A depth change is **not** a shading start: `shd`, `ts.shd`, and the pending
keys stay untouched, so `prevent_shading_multiple_times` is unaffected. No
helper field stores the active depth (same rationale as #558 — the helper
holds logical state; the brief `in_shading_position` volatility after a switch
is accepted and healed by the re-drive trigger).

### Independent shading hold gates `shading_end_conditions_met` live (#605)

The option `shading_independent_holds_end` (in `shading_config`) keeps an
active shading from ending while the independent temperature threshold is
still exceeded. The single source of truth is `independent_shading_holds`,
and it is consumed at exactly **one** choke point: `and not
independent_shading_holds` inside `shading_end_conditions_met`. That covers
every end path consistently — the end-pending arming, the execution re-check
and retry/abort, the #554 start-side cancel branch (`not
shading_end_conditions_met` → an armed end-pending is canceled while the hold
is active), the recovery's end-arm, and `shading_ended_during_force` in the
force-disable recovery (a stored shading is restored, not dropped, while the
hold is active). Do not gate individual end branches instead.

Deliberate semantics:

- **Live-evaluated, not "how was the shading started".** The helper does not
  record the start path (same rationale as #558 — logical state only). A
  shading started via the normal AND/OR conditions also holds on a hot day.
  On cool days (`independent_shading_holds` false) nothing changes.
- **Only the independent mode, by request:** the pre-existing "stay shaded"
  behavior option applies to *every* shading end; #605 explicitly asked for a
  hold that is scoped to hot days detected by the independent temperature
  comparison. Requires `shading_temp_comparison_independent`; the validator
  warns when the hold is selected without it.
- **Hysteresis on the LOW side** (`shading_independent_temp -
  shading_forecast_temp_hysteresis`), opposite to `independent_temp_valid`'s
  start check (`+ hysteresis`), so the hold does not flap at the threshold.
- **Latching end triggers are accepted:** an end trigger suppressed by the
  hold never re-fires when the temperature later drops (no new FALSE→TRUE
  edge). The shading then ends via the scheduled close (which writes
  `shd: 0`), the 23:55 reset, or any later end trigger that fires on a fresh
  edge. This is the requested "shade the whole day" behavior — do not add a
  re-fire trigger without revisiting the orphan audit.
- **The forecast-load gate includes `t_shading_end`** (Bug Pattern T family):
  without it, `forecast_temp_raw` is `None` on end triggers and the hold's
  forecast branch could never apply. This also fixed forecast-based *end*
  conditions, which previously evaluated without data on end triggers.

---

### Manual schedule adoption advances `bas` at detection time — opt-in, state only (#671, CCA 2026.08.23)

`manual_schedule_adoption` (override section, default `[]`, one checkbox per direction) makes a
manual move that the detection classifies as "opened"/"closed" count as the scheduled event —
**when it lands inside the matching schedule window** (`is_opening_phase` / `is_closing_phase`,
so it works for time fields and calendar mode alike, and is inert with time control disabled).
The branch then writes `bas` and stamps `ts.opn`/`ts.cls` next to the normal `man: 1`/`ts.man`.
Guarded on `helper_state_base != <target>` so a redundant adoption does not re-stamp the
once-per-day timestamps.

This looks like it violates two documented rules; it deliberately doesn't:

- **Invariant 15's "manual detection never derives the autonomous state from the physical
  position"** — the general rule stands and is the default. The opt-in is an explicit user
  statement that, inside the window, the hand movement *is* the scheduled event. Everything
  else about the rule is preserved: no drive, no `shd`/`pnd`/`win`/`frc`/`res` writes, the
  Manual Override itself is recorded unchanged.
- **Bug Pattern AU's "do not special-case the physical direction of the manual move"** — that
  warning is about the *reset's* reconciliation path (coupling the release drive to the manual
  direction would break the #655 return-to-target contract). Adoption happens at *detection*
  time, through the ordinary reducer write; the reset path is untouched and keeps re-deriving
  the base through the recovery reducer. The two compose: an adopted `bas` simply *is* the
  schedule-correct value by the time any reset fires, so the reducer's flip branches see
  `helper base == recovered_base` and pass through.

Deliberate scope decisions:

- **Environment conditions are not consulted.** The point of the feature (issue #671) is that
  the user's hand movement is the authority inside the window — including on days where the
  brightness/sun condition never fires at all. Requiring `environment_allows_opening` would
  re-create exactly the gap the feature closes.
- **The adoption writer does not join `is_opening_scheduled`** — same exception as the #673
  sync writer (Bug Pattern AV): that flag mirrors writers whose flip an automation will
  *actuate*; this writer never drives.
- **A closing adoption does not emulate the full closing write** (no `shd: 0` / `pnd` clear,
  unlike the live closing branches and the caught-up closing flip). Manual detection stays
  barred from pending/shading (Invariants 8/15); with `shd` still 1 the cascade keeps SHADING
  above BASE=CLS, and the ordinary shading-end flow clears it and then lands on the adopted
  `'cls'`. Self-healing, no fight.
- **The classification gates (`is_up_enabled` / `is_down_enabled`) stay in force** — with
  Morning Opening unchecked the "opened" class is never assigned, so nothing is adopted; the
  #673 sync writer already advances `bas` at the trigger time in that configuration.
- **The calendar load gate includes `t_manual_position` when adoption is configured** (Bug
  Pattern T family): `is_opening_phase`/`is_closing_phase` read the calendar windows, and
  without the load a calendar-mode adoption would silently never apply. Scoped to
  `adopt_flags.opening or adopt_flags.closing` so the default configuration keeps the
  performance gate; `t_manual_tilt` is deliberately excluded — the tilted classification
  consumes it before the opened/closed branches.

### A Manual Override reset's drive gate is opt-in (default off), asymmetric to `recovery_mode` (#553/#668/#677, CCA 2026.08.22)

`auto_recover_after_manual_reset` gates only whether a live reset (timeout/fixed-time/position)
*drives* the cover; the state correction (`man` clearing) always happens once `override_expired`
(Invariant 7's documented exception), via `manual_reset_event` opening `recovery_catch_up`. This
looks like it duplicates `recovery_mode` (never/outage/always) and invites "just reuse that
setting" — do not. `recovery_mode` governs restart/outage catch-up specifically; an explicit live
reset is a different event class the same way `manual_reset_event` is already documented as
separate from it in `recovery.md`. Coupling the reset's drive to `recovery_mode` would resurface
exactly the naming confusion this decision exists to avoid (a restart-scoped setting silently
deciding an unrelated interaction), without even fixing the reported bug: BRANCH 10's pre-#669
code already drove to `effective_state` on every reset, unconditionally, with no `recovery_mode`
involved at all — the reported "cover opens/closes for no reason after reset" complaints were
never about staleness, they were about driving into a resting cascade value nothing scheduled.

**`recovery_catch_up` for a manual reset additionally requires `override_expired`** (CCA
2026.08.23 review finding): a manual change that falls inside the reset's own tolerance window
has not actually expired by the strict rule yet, so schedule re-derivation and any drive must
wait for a later run rather than race the timestamp. `man` clearing is unaffected by this — it
is gated on `override_expired` directly, not on `recovery_catch_up`, so it still fires the moment
the override genuinely expires. **BRANCH 10 (the numbered "Reset manual detection" branch) now
also requires `helper_state_manual`** (same finding): without it, a reset trigger firing with
`man == 0` (nothing active to reset — e.g. right after the 23:55 midnight reset had already
cleared it) fell through past `manual_reset_event`'s pre-dispatch claim and drove unconditionally,
bypassing the opt-in through the back door. With the gate added, BRANCH 10 is unreachable dead
code (every run it could match was already claimed and stopped upstream); it is kept as a
structural safety net rather than removed in the same change.

**The remaining, load-bearing asymmetry:** even with the opt-in on, a reset must still never
drive to `'opn'` when `not is_opening_scheduled and live_force == 'non'` — the Issue #553
resting-state class (a schedule-less instance's permanent `bas` init default, which requires no
write at all: `bas` starts at `'opn'`). `manual_reset_recovery_hold` checks this unconditionally
inside the opt-in branch; it is not itself a separate setting. Since CCA 2026.10.12 V2 (#713, Bug
Pattern BB) `opening_ownership_hold` applies the same rule to *every* recovery drive — flip,
plain re-position and opted-in reset alike, the exact mirror of `closing_ownership_hold` — so the
reset clause is now one instance of the general rule and stays for its own log line. The `live_force == 'non'` term
(CCA 2026.08.23 review finding) matters because `recovered_state` mirrors `live_force` first
(architecture.md): an `'opn'` produced by an active Force-Open target has a live owner and is
not the ownerless #553 default, so the guard must not hold it back — without this term, an
enabled reset could silently withhold a legitimate Force-Open drive. There is deliberately
**no** equivalent guard for `'cls'`, but the reasoning is narrower than "it can't happen" — be
precise about what it does and doesn't cover:

- `bas` can only ever become `'cls'` through a real write: an actual closing schedule firing,
  or live `privacy_active`. Unlike `'opn'`, there is no zero-write, permanently-wrong default —
  the #553 class genuinely cannot occur for `'cls'`.
- It *can* still go stale a different way: a schedule that fires once, gets disabled later
  (e.g. the user turns off closing entirely after using it), while `bas` stays parked at the
  last value it wrote. A reset with the opt-in on would then drive to a `'cls'` that is no
  longer backed by any live automation — the same surprise-movement complaint #553/#668/#677
  were about, just reached via a config change instead of an unconfigured default. This is
  documented as a known residual risk in the `auto_recover_after_manual_reset` input
  description rather than silently ignored.
- Closing this residual gap with a symmetric `is_closing_scheduled` gate was tried once and
  reverted for unrelated, real regressions (see the #677 discussion history) — that attempt
  introduced a `bas: 'cls'` write path, not this reset's read-only reconciliation, but it shows
  the two legitimate `'cls'` sources (schedule *and* `privacy_active`) make a correct live gate
  meaningfully harder to get right than the single-source `is_opening_scheduled` case. Do not
  re-attempt it casually "for consistency" — if you do, both sources must be covered and the
  #677 regression must not reappear.


### Both direction conditions are effect gates, evaluated at every drive toward their target (#698, CCA 2026.09.29 V2)

Since #698 neither `auto_up_condition` nor `auto_down_condition` sits in the opening/closing
entry or in the recovery's flip: the base transitions are state progress (Invariant 15), and
each condition withholds the drives toward *its* position at their point of use (Bug Pattern
AZ). The closing side was first left asymmetric and then mirrored in the same release — the
argument "the #673 ownership layer would execute the refused closing" only holds while the
consumers are not gated, and gating them is exactly the #698 pattern. What a future change
must keep in mind:

- **The ownership layer and the condition compose, they do not replace each other.**
  `closing_target_owned` / `is_closing_scheduled` (configuration ownership, `trigger_variables`
  flags) and `down_condition_ok` (runtime veto, a `!input` node evaluated at drive time) are
  orthogonal; every automatic `cls` drive needs both. A `!input` can never join the ownership
  flags (Invariant 10), which is why the condition is evaluated per site — six sites on the
  closing side, four on the opening side (`TestClosedEntryStructure` pins every one).
- **The resident privacy close is gated by the closing condition** although its *ownership*
  is live state (`closing_target_owned`'s second source). Reason: `arrive_target` already
  gates on `is_down_enabled`, so the maintainer treats the privacy close as a closing
  movement — the condition follows the feature switch. Party mode therefore also stops the
  privacy close of a resident coming home; a user who wants privacy closing regardless of
  the condition has Force Close.
- **Accepted residue, symmetric to the opening side:** with a refused closing condition the
  night state reads `'cls'`; with *"Lower cover to ventilation position when window tilts
  and cover is above"* enabled, a tilted window lowers the open cover to the ventilation
  position (ventilation-owned, same as the #673 mirror) and the window-closed return then
  holds it there because the `cls` return is refused. Without that option nothing moves on a
  refused-closing night. Documented in the changelog.

### The sensor-based shading-end triggers hold the waiting time themselves via `for:` (#696, CCA 2026.09.29 V3)

**Problem.** `shading_waitingtime_end` promises that shading ends only if an end condition is
not fulfilled *for the entire waiting time*. The implementation *sampled* the end conditions:
once when `t_shading_end_pending_*` armed the pending and once when `t_shading_end_execution`
fired (then again on every retry of the max-duration loop). The #554 cancel branch sits in the
*start* handler and needs `shading_start_conditions_met` — brightness above the *start* value
— so brightness bouncing between the end and the start value (changeable weather) never
canceled anything, and on a day with broken clouds the shading ended as soon as one sample
landed on a cloud.

**Decision.** The six sensor-based end triggers (1 temp1, 2 temp2, 3 brightness, 4 weather,
6 forecast-temp sensor, 8 custom sensor) carry `for: seconds: !input shading_waitingtime_end`
— the same pattern `t_open_4` uses with `brightness_time_duration`. A template trigger's `for:`
timer is canceled when the template falls back to false and restarted on the next false→true
edge (verified against `homeassistant/components/template/trigger.py`), so the trigger fires
only after the condition held for the whole waiting time without interruption. The arm branch
("Shading end detected") therefore sets `local_waitingtime_end = 0` for these triggers:
`ts.due = now`, the execution trigger fires on the arm write and re-checks
`shading_end_conditions_met` live — the drive logic, the retry loop, the #395 stale clear and
the recovery stay untouched. `pnd: 'end'` is still written (Invariants 2/8: every path goes
through the helper; the execution path owns the drive).

**The sun-position triggers (5 azimuth, 7 elevation) deliberately keep the pending wait.** The
sun never comes back into a range it just left, so `for:` would buy nothing there — and
`shading_end_immediate_by_sun_position` (20 s) lives in the arm branch, which stays the single
place that decides the sun wait. Do not "harmonize" by adding `for:` to 5/7.

**Why not mirrored cancel triggers.** A first version added eight `t_shading_end_cancel_*`
triggers (inverse thresholds), a gate clause and a cancel branch. It was exact even for AND
groups mixing sun and sensors, but tripled the surface for one behavior. With `for:` the AND
case is still exact when the last condition to fail is a sensor (its trigger fires after the
full wait and the arm requires all others to be invalid at that moment); only an AND group
whose *last* failing member is the sun position samples the sensor members at the end of the
sun wait. The #554 cancel branch ("Shading re-detected. Cancel pending shading end", Bug Pattern AA) is unchanged but now only matters for a sun-armed pending — a sensor-armed pending executes on its arm write.

**The price.** A `for:` timer lives in HA's memory: a restart, a reload or a UI save during a
running sensor wait discards it, and the trigger only re-fires after the value recovers and
fails again (the edge is consumed — orphan-audit row `t_shading_*_pending_*`). A pending
armed in the helper survived a restart. The recovery still arms an end pending with the full
wait when the end conditions hold at start-up (`recovered_pending`, opt-in), and the
sun-position end or the closing time resolve the rest. Also new: a sensor reporting
`unavailable` for a moment restarts the wait (the template goes false).

**Support cost, known from the 2024 `for:` era (CHANGELOG_OLD 2024.05.28): an interrupted wait leaves no trace.** A `for:` timer that is reset never fires, so the automation records nothing — "why did the shading not end?" is answered by the sensor's history, not by a trace. The 2024 problem itself (combined AND templates whose members reset each other's `for:`) does not return: every end trigger here references exactly one entity, and the AND/OR combination happens in the action after the last member's wait.

Pinned by `tests/test_shading_end_wait_in_trigger.py`.

### The brightness shading-start trigger holds the waiting time via `for:` too — only that one (#696 follow-up, CCA 2026.10.12 V2)

**Decision.** `t_shading_start_pending_2` carries `for: seconds: !input shading_waitingtime_start`; the
arm branch ("Shading detected") sets `shading_start_wait = 0` for that trigger so `shading_start_due`
does not wait a second time (the pre-window deferral via `max()` with the window start stays — Bug
Patterns L/S). Timing-neutral for the user: edge + pending wait before, trigger wait + immediate
execution now. The reporter asked for the brightness trigger only, and that is also the only start
source that flickers: temperatures, the forecast and the weather move slowly, the sun position has no
edge back. Do not extend `for:` to start triggers 3/4/6/8 "for symmetry" with the end side.

**What this does not promise.** The start side stays a retry loop (Bug Pattern AA, "deliberate
asymmetry"): a pending armed by the sun position (1), the 1-hour pre-opening check (7), the
`t_open_1` hand-over or the temperature/forecast/custom triggers re-checks the brightness by sampling
at execution and on every retry. The `for:` only guarantees "brightness stable for the whole wait" when
the brightness is the **last** start condition to become valid — in the common "azimuth + brightness"
setup usually the case, because the sun reaches the azimuth range before the cloud gap. Documented
in the changelog in those words.

**Side effects checked.** The #554 cancel of a sun-armed end pending now arrives one start wait later
on the brightness path; harmless, the end execution decides by live re-check anyway (a sensor-armed
end pending executes on its arm write and cannot be canceled at all). The global gate for start
triggers (`not is_shaded or is_end_pending`) is evaluated when the trigger fires, after the wait —
unchanged. The recovery's `recovered_due` for `beg` keeps the full wait in the helper. Same costs as
the end side: in-memory timer (restart/reload/save discards it), no trace for an interrupted wait,
`unavailable` restarts it.

Pinned by `tests/test_shading_start_wait_in_trigger.py`; the end-side file pins that the other start
triggers stay without `for:`.

### The transition epilogue is gated — the silent paths stay silent (#717, CCA 2026.12.22)

**The decision.** The shared `*apply_transition` epilogue after the dispatch `choose:` runs only
when `update_values` is defined. Four handlers have a path on which nothing inside matched —
shading start, shading end, the contact handler, the force handler's unknown-kind guard. They set
no `update_values`, skip the epilogue and write nothing. That looks like a hole in Invariant 2
("always update the helper") and invites making the persist unconditional. Do not.

**Why.** The first version of the epilogue (the October branch for #717) was unconditional: every
run that fell out of the dispatch wrote the helper with an empty `update_values` — only the `t`
stamp changed, plus one automation-logbook line with `update={}`. `t` is not cosmetic:

- `stale_day` compares it with today's date, and `midnight_reset_missed`, the `ts.opn` / `ts.cls`
  zeroing and `recovered_shade` hang off `stale_day`. A write on a silent path moves a later
  recovery from "the helper is from yesterday" to "the helper is from today".
- `automation_resumed` and `instance_activated` compare it with a `last_changed`.

Run in a real Home Assistant against the per-leaf structure, the unconditional epilogue produced a
different helper/logbook transcript in 5 of 9 simulated households (contact changes that match no
sub-branch are everyday events). With the gate, the port to 2026.12.22 was compared against
2026.10.23 on 91 households (60 random, 30 shading stress, one scripted day; 8,769 runs, 47 distinct
result lines): every cover call, helper write, logbook line and run result identical. The same
households with every reload turned into a save of the simulated instance itself (124 reload
events that end in a recovery run) behaved identically as well. Two of their runs were stopped by
the save while they waited in the drive delay; those two traces differ, because the leaf sets
`run_result` before the transition is applied (architecture.md, "The transition epilogue").

**What keeps it honest.** "A leaf forgot `update_values`" and "a silent path" look the same to the
gate, so the set of branches that can fall out of the dispatch without a transition is pinned by
name (`TestSingleTransitionEpilogue::test_only_the_declared_branches_can_end_without_a_transition`).
A new handler that legitimately needs a silent path has to be added there on purpose; a new leaf
that needs a write sets `update_values: {}`.
