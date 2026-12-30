# CCA Known Bug Patterns (A–BK, with cause and fix)

The regression catalog. Most patterns are pinned by tests, but the *rules*
derived from them apply to new code. Read the matching pattern before changing
branch conditions, gates, deferrals/handoffs between flows, regex checks on the
helper JSON, or trigger `enabled:` templates.

---

## Known Bug Patterns (with cause and fix)

### Bug Pattern A: Branch selection blocked by position check

**Symptom:** When cover is already at target position X, the next trigger incorrectly executes a lower-priority branch (e.g. shading instead of lockout).

**Cause:** `effective_state != 'X' or not in_X_position` in branch conditions → when position=X and effective_state=X the condition is `FALSE`, branch is skipped.

**Affected locations (last found):**
- Line ~5729: `resident_leaving` → LOCKOUT branch (fixed)
- Line ~5758: `resident_leaving` → VENT branch (fixed)
- `resident_arriving` with `resident_allow_ventilation` enabled (fixed)

**Fix:** Move position check into the `if:` guard:
```yaml
if: "{{ force_allows_ventilate and (effective_state != 'lock' or not in_open_position) }}"
```

### Bug Pattern B: ~~`resident_flags.allow_shade/allow_ventilate` stale in `resident_leaving`~~ (NOT A BUG)

**Previous assumption:** `resident_flags.allow_shade` reads stale state from `helper_json.res`.

**Actual behavior:** `resident_flags.*` is based on `state_resident` (line ~3083), which reads the **live sensor** via `states(resident_sensor)`. In the `resident_leaving` context the sensor is already `off`, so `state_resident == false` → all `allow_*` flags are `true`. No stale-state problem exists. See Invariant 4.

### Bug Pattern C: Lockout blocked by `resident_allow_ventilation` gate

**Symptom:** When `resident_allow_ventilation` is not configured, lockout protection stops working.

**Cause:** `resident_flags.allow_ventilate` as a top-level condition in the contact handler gates the entire ventilation handler including lockout.

**Fix:** Check `resident_flags.allow_ventilate` only in the tilted sub-branch, not as a global condition of the contact handler.

### Bug Pattern D: Missing `not contact_window_opened` check in tilted branch

**Symptom:** When both `contact_window_opened` and `contact_window_tilted` are active, cover moves to ventilation position (50%) instead of open position (100%).

**Cause:** The tilted branch does not check whether opened is also active. Since opened and tilted branches appear to have the same priority, tilted can match first.

**Fix:** Add to **every** tilted branch:
```yaml
- "{{ not (contact_window_opened != [] and states(contact_window_opened) in ['true', 'on']) }}"
```

### Bug Pattern E: `man: 0` in non-movement blocks

**Symptom:** Manual override is unexpectedly cleared even though no cover drive occurred.

**Cause:** `man: 0` in `update_values` for every block that calls `*helper_update`, even when no drive happens.

**Fix:** Remove `man: 0` from: pending timers, lockout-only blocks, pure state updates.

### Bug Pattern F: Phantom timestamp updates

**Symptom:** `ts.shd` shows incorrect timestamp; shading pending state is unexpectedly reset.

**Cause A:** `ts.shd: "now"` is set in sequences that do not change `shd` from 0→1.
**Cause B:** `pnd` / `ts.due` / `ts.arm` are reset in win-only helper updates.

**Fix:** Guard in `helper_update` — only apply `ts.shd` when `new_shd != current.shd`. Do not reset `pnd`/`ts.due`/`ts.arm` in win-only updates.

### Bug Pattern I: Shading-start retry aborts on fresh day (Issue #416)

**Symptom:** First retry attempt of the day aborts immediately when the start conditions are blocked by additional conditions or manual override; the `shading_start_max_duration` window is effectively zero on a fresh helper.

**Cause:** The duration check used `helper_ts_shade` (= `ts.shd`) as anchor. Pending establishment does not transition `shd`, so the Invariant-8 guard preserves `ts.shd` at its previous value (yesterday's shading-end or `0`). `now() - ts.shd` is therefore much larger than `shading_start_max_duration` → check fails → retry aborts.

**Fix:** Dedicated `ts.arm` field that records the retry-sequence start. Set in "Shading detected" (start) and "Shading end detected" (end), preserved across continues, cleared in all terminal branches of both sequences. Duration checks for both `shading_start_max_duration` and `shading_end_max_duration` now use `helper_ts_pending_arm`. The same field serves both directions because the sequences are mutually exclusive (Invariant 11, structurally enforced by `pnd`).

### Bug Pattern G: `helper_state_window` instead of realtime sensor in `resident_arriving` handler

**Symptom:** When cover was already at open position when the window was opened, `resident_arriving` does not recognize the lockout state → cover incorrectly closes.

**Cause:** `helper_json.win` is only updated when a drive occurs. If the cover was already open, `win` stays `cls` in the helper.

**Fix:** Always use realtime sensors in the `resident_arriving` handler:
```yaml
# Wrong: helper_state_window != 'opn'
# Correct:
- "{{ contact_window_opened != [] and states(contact_window_opened) in ['true', 'on'] }}"
```

### Bug Pattern H: Base state not updated when closing trigger fires with tilted window

**Symptom:** After the closing trigger fires with the window tilted, the cover correctly stays at the ventilation position — but `bas` remains `opn` instead of being updated to `cls`. The next day, `prevent_multiple_times` incorrectly suppresses the closing trigger because `ts.cls` was never set.

**Cause:** The tilted-closing branch ("Window tilted. No lockout. Move to ventilation position instead of closing") omitted `bas: 'cls'` and `ts.cls: 'now'` from its `update_values`. The branch correctly drives to the ventilation position but forgot to record the base state change.

**Rule:** The CLOSE handler always updates the base state (`bas: 'cls'`, `ts.cls: 'now'`), regardless of whether the cover physically moves. The base state reflects the time schedule, not the physical position.

**Fix:** Add to the tilted-closing branch `update_values`:
```yaml
bas: 'cls'
ts:
  cls: 'now'
```

### Bug Pattern J: Contact handler lowers cover to ventilation when base state is open (Issue #460)

**Symptom:** When `bas == 'opn'` (opening time already fired) and the window transitions from fully open to tilted, the cover incorrectly lowers from 100% (open) to 50% (ventilation).

**Cause:** The tilted-drive branch's OR condition at the `helper_state_window == 'opn' and current_above_ventilate` alternative fires unconditionally when the window goes from open → tilted, regardless of whether `base_target == 'opn'`. Per the priority cascade, VENT is a floor — it should NOT lower a cover when `base_target == 'opn'`.

**Root fix:** `effective_state` was changed to derive `win` from **live contact sensors** instead of the stale `h.win` helper field. When sensors are configured, the live sensor value takes priority; when no sensors are configured, it falls back to `h.win`. This means `effective_state` now correctly returns `'opn'` (not `'lock'`) when the window transitions from open → tilted and `bas == 'opn'`. The tilted-drive branch guards with `{{ effective_state != 'opn' }}`, and the no-drive branch catches `{{ effective_state == 'opn' }}`.

### Bug Pattern K: `regex_search('"shd"\s*:\s*1')` matches `ts.shd` timestamp (Issue #467)

**Symptom:** All `t_shading_start_pending_*` triggers are blocked by condition/3 even though `shd == 0` (shading inactive). The automation stops despite valid shading conditions.

**Cause:** The regex `"shd"\s*:\s*1` is intended to check if the top-level `shd` field is `1`, but the helper JSON contains a nested `ts.shd` timestamp (e.g. `"shd":1779701945`) whose value starts with `1`. The regex matches this nested timestamp, making the condition think shading is already active.

**Fix:** Change all 6 occurrences of the regex to `"shd"\s*:\s*1\s*[,}]` — requiring a comma or closing brace after the `1` ensures it matches only the top-level `"shd":1,` and not a multi-digit timestamp value.

### Bug Pattern L: Shading pending arms before time window → execution aborts immediately

**Symptom:** Shading conditions are met shortly before `time_up_early_today` (e.g. 06:55 with window at 07:00). Pending arms successfully, but execution aborts with `"Shading Start aborted: Timeout or invalid"` despite having thousands of seconds of `shading_start_max_duration` remaining.

**Cause:** The outer if (line ~5196) allows pending triggers to bypass `is_shading_allowed_window` (via `trigger.id` match on `t_shading_start_pending`), but requires it for execution triggers. When `ts.due` (= `now + waitingtime`) resolves to a time before the window opens, the execution trigger fires too early, fails the outer if, and the retry also requires `is_shading_allowed_window` → abort.

**Fix:** In the pending arming branch, compute `ts.due` as `max(now + waitingtime, window_start_time)`. When the window is already open, this equals `now + waitingtime` (unchanged). When arming before the window, execution is deferred to the window start. No retry logic changes needed — the execution fires within the window and the normal flow handles it.

### Bug Pattern M: Combined sun-position trigger swallows independent elevation/azimuth end (Issue #483)

**Symptom:** Shading never ends even though the sun elevation drops below the configured end threshold. The trigger fires earlier (when azimuth goes out of range) but the end conditions are not met. When elevation later drops below threshold, no trigger fires.

**Cause:** `t_shading_end_pending_5` combined azimuth and elevation checks in a single template trigger using OR logic. HA template triggers fire on FALSE→TRUE transitions only. When azimuth goes out of range first, the template becomes TRUE and the trigger fires. But `shading_end_conditions_met` is FALSE (user only configured elevation as end condition). When elevation later drops below threshold, the template is already TRUE (from azimuth) → no re-fire → shading end never triggers.

**Fix:** Split `t_shading_end_pending_5` into two independent triggers:
- `t_shading_end_pending_5`: azimuth only (outside configured range)
- `t_shading_end_pending_7`: elevation only (outside configured range)

Each condition gets its own independent FALSE→TRUE transition. Update condition regex `[1-6]` → `[1-7]` and `is_shading_end_immediate_by_sun_position` check to match both trigger IDs.

*(The regex ranges above are historical. Since the `_8` triggers — custom condition sensor — were added, the live global-gate regexes are `^t_shading_start_pending_([1-6]|8)$` and `^t_shading_end_pending_[1-8]$`; start `_7` deliberately bypasses the global shd-gate.)*

### Bug Pattern N: Contact handler destroys active shading pending phase (Issue #484)

**Symptom:** Briefly opening and closing a door/window during a shading-start (or shading-end) pending phase prevents shading from ever executing. The pending timer (`ts.due`) is reset to `0`, and the sun-position trigger doesn't re-fire because the azimuth condition hasn't changed (no FALSE→TRUE transition).

**Cause A:** All "Window closed" sub-branches (`Return to shading`, `Return to open`, `Return to close`) and the "Window opened - Full ventilation (lockout)" branch unconditionally set `pnd: 'non'`, `ts.due: 0`, `ts.arm: 0` in their `update_values`.

**Cause B:** The "was ventilating before" OR condition includes `in_open_position`, which matches whenever the cover happens to be at open position — even when CCA was never in ventilation mode (`win == 'cls'` the entire time). This causes spurious "Window closed" branch matches.

**Fix A:** Remove `pnd`/`ts.due`/`ts.arm` from `update_values` in all contact handler branches. The `helper_update` anchor preserves existing values when keys are omitted.

**Fix B:** Remove `in_open_position` from the "was ventilating before" OR condition in all three "Window closed" branches. The dedicated "No drive, sync" branches already ensure `helper_state_window` is correctly updated when the window opens/tilts.

### Bug Pattern O: Contact "window closed" handler closes on bare resident presence

**Symptom:** With `bas == 'opn'`, no shading, no force, and a resident present, closing the window lowers the cover from open to close — even though `effective_state == 'opn'` and the user never configured privacy-closing.

**Cause:** The "Window closed" return branches used raw `resident_now` as a privacy proxy. "Return to open" required `helper_state_base == 'opn' and not resident_now`, and "Return to close" fired on `helper_state_base == 'cls' or resident_now`. Any resident presence therefore forced a close, diverging from `effective_state`, whose `privacy_active` requires `'resident_closing_enabled' in resident_config` (and whose `allow_open` gate closes only when `resident_allow_opening` is unset).

**Fix:** Introduce `resident_blocks_open` in the post-delay contact-handler variables:
```jinja2
resident_now and (resident_flags.closing_trigger or 'resident_allow_opening' not in resident_config)
```
Use `not resident_blocks_open` in "Return to open" and `resident_blocks_open` in "Return to close". This mirrors `effective_state`'s privacy + allow_open gates exactly, so the contact handler agrees with the cascade.

**Rule:** Contact "window closed" return branches must resolve open-vs-close from the same gates as `effective_state` (privacy + allow_open), never from bare presence.

---

### Bug Pattern Q: Hardware position drift triggers false manual override

**Symptom:** Some minutes after the automation drives the cover (e.g. to the shading position 58 %), the cover reports a tiny position drift on its own (58 % → 59 %, stable ≥ the trigger's `for: 60s`). `t_manual_position` fires *outside* the drive-settle window, the "Manual: …" handler sets `man: 1`. With `ignore_shading_after_manual` active, the shading-end branches (gated by `not (helper_state_manual and override_flags.shading)`) are then blocked → the cover stays in the shading position even after the sun leaves the facade, until `reset_override_timeout` clears the override.

**Cause:** The manual-detection gate in "Checking for manual position changes" only required `trigger.from_state ... != trigger.to_state ...` — **any** position change after the `now > helper_json.t + drive_time + 60` settle window counted as manual. There was no dead-band, so a ±1 % hardware/integration jitter (even one that keeps the cover *within* `position_tolerance` of where CCA put it, i.e. `in_shading_position` still `True`) was treated as a manual intervention. The trigger's own `for: 60s` confirms the drift is stable, so a transient filter does not help.

**Fix:** Replace the `!=` detection with a dead-band against `position_tolerance` for all three position sources (`custom_sensor` → state value, `current_position_attr`, `position_attr`):
```yaml
- "{{ ((trigger.to_state.attributes.current_position | float(0)) - (trigger.from_state.attributes.current_position | float(0))) | abs > position_tolerance }}"
```
A change only counts as manual when its magnitude *exceeds* `position_tolerance`. With `position_tolerance = 0` the old behaviour (react to every change) is restored. The tilt-detection branch is intentionally left unchanged (no tilt tolerance exists).

**Note — not solved by raising `position_tolerance` alone:** before this fix the detection ignored the tolerance entirely (`!=` only). The tolerance governed *which* branch was chosen (`in_shading_position`), not *whether* manual was detected. The dead-band ties the two together.

### Bug Pattern R: Stale shading-start pending leaves cover stuck closed at opening time (Issue #514)

**Symptom:** Brightness briefly exceeds the shading threshold *before* the opening time → shading-start pending arms (`pnd: 'beg'`, `ts.due` deferred to `window_start + 1` per Bug Pattern L). Brightness then falls back below the threshold, still before the opening time. At the opening time the cover stays closed; the trace shows `"Opening skipped: Shading start pending"`. The cover never opens that morning.

**Cause:** The opening handler's "Opening skipped: Shading start pending" branch gated only on `helper_state_pending_start`, so it deferred to `t_shading_start_execution` unconditionally. But the execution trigger only ever drives into the shading position or retries/aborts — it **never opens the cover**. With the conditions no longer met, execution loops in "Continue waiting" (until `shading_start_max_duration` from `ts.arm`) and then aborts — the cover is never opened, because the opening intent was already consumed (skipped) at the opening trigger.

**Fix:** Add `shading_start_warranted` (new variable, defined next to `shading_start_conditions_met`) to the "Opening skipped: Shading start pending" branch conditions. It mirrors the execution gate: `shading_start_conditions_met or (independent-temperature path active)`. When the pending is stale (`shading_start_warranted == false`), the branch is skipped and execution falls through to "Normal opening", which drives the cover open and clears `pnd`/`ts.due`/`ts.arm`. When still warranted, the defer behavior is unchanged. See the design decision "Opening handler preserves shading-start pending **only while still warranted**".

---

### Bug Pattern S: `shading_start_max_duration` budget consumed by pre-window wait (Issue #524)

**Symptom:** Shading-start conditions are met well *before* the opening time (e.g. independent-temperature mode at dawn). The pending arms, `ts.due` is correctly deferred to the window start (Bug Pattern L). Inside the window the start is gated off by an additional condition (`auto_shading_start_condition`) or unstable conditions, so the loop retries. But the retry loop aborts with `"Shading Start aborted: Timeout or invalid (blocked)"` much earlier than the configured `shading_start_max_duration` would suggest — e.g. only ~1 h of in-window retry on a 2 h budget.

**Cause:** The "Shading detected" arming branch set `ts.arm: "now"` at the (pre-window) arming moment, and the max-duration checks compute `now - helper_ts_pending_arm`. When the pending arms an hour before the window opens, that hour is counted against the budget even though no real retry happens during it (the cover only waits for the window). When `ts.due` is deferred directly to the window start, the "waiting for time window" branches (which re-anchor `ts.arm` to `now` on each pre-window retry) never run, so `ts.arm` stays at the early arming time and the budget is silently shortened.

**Fix:** In the "Shading detected" arming branch, anchor `ts.arm` to the start of the shading window when arming early. Compute a `shading_start_arm` variable mirroring `shading_start_due` but without the `+ waitingtime`/`+1`: `max(now, window_start)` where `window_start` is `today_at(time_up_early_today)` (time field) or `calendar_open_start` (calendar), and plain `now` when the window is already open or time control is disabled. The "waiting for time window" retry branches keep `arm: "now"` — they already push the anchor forward to ~window-open by re-arming every `waitingtime` seconds.

**Note:** This is distinct from the underlying *configuration* cause that usually surfaces this symptom: an `auto_shading_start_condition` that stays `false` through the whole window (e.g. "outdoor temp > 14 °C" when it is 13.7 °C) will still abort after the (now correctly-sized) budget. The additional condition is a *gate*, not a trigger — if its entity is not also a shading trigger source, a value that only crosses the threshold later in the day will not re-arm the pending.

---

### Bug Pattern T: Weather forecast not loaded on non-`t_open_1` opening triggers breaks `shading_start_warranted` (Issue #514 follow-up)

**Symptom:** A shading-start pending is armed before the opening time and the shading conditions are *still* met when the opening time fires. The cover should stay in shading (the opening handler defers to the shading execution per Bug Pattern R). Instead the cover opens normally — but only for users on **calendar-controlled opening** (`t_calendar_event_start`) or any non-`t_open_1` opening trigger (`t_open_2/4/5`). The trace shows the "Opening skipped: Shading start pending" branch was *not* selected, "Normal opening" ran, and the pending was cleared.

**Cause:** The forecast-load gate (line ~4207) only ran `weather.get_forecasts` when the trigger matched `^(t_shading_start|t_open_1)`. Other opening triggers were excluded. With the forecast not loaded, `weather_forecast` is undefined, `forecast_temp_raw` and `forecast_weather_condition_raw` fall through to `None`, and `forecast_temp_valid`/`forecast_weather_valid` evaluate to `false` whenever the user has configured those conditions. `shading_start_warranted` therefore evaluates to `false`, the "Opening skipped: Shading start pending" branch (which gates on `shading_start_warranted` per the Bug Pattern R fix) is skipped, and execution falls through to "Normal opening". `independent_temp_valid` is affected too (depends on `forecast_temp_raw`), so the independent-temperature path also breaks under the same conditions.

**Fix:** Widen the regex to `^(t_shading_start|t_open|t_calendar_event_start)` so the weather forecast is loaded on every opening-related trigger. This mirrors the top-level "Check for opening" branch gate (`^(t_open|t_calendar_event)`) plus the existing shading-start triggers, ensuring `shading_start_warranted` is evaluated against fresh forecast data whenever the opening handler may need it. The closing handler discards pending unconditionally and never reads `shading_start_warranted`, so it does not need the forecast.

**Why only this user setup hit it:** The original `t_open_1` covered the most common time-based opening. Bug Pattern R (#514, CCA 2026.06.07) added the `shading_start_warranted` gate without revisiting the forecast-load gate — the moment the user's setup uses a calendar trigger or a late/brightness/sun-elevation opening trigger, the gate's premise (forecast already loaded) silently breaks.

**Second recurrence (#603, CCA 2026.07.13 V6):** the recovery gate's `recovered_pending` is a third consumer of `shading_start_warranted`, and the resumed-run backstop (`automation_resumed`) reaches it through **any** trigger id — `t_close_*`, `t_resident_update`, the contact triggers. None of them match the gate's regex, so the forecast was again not loaded, `recovered_pending` refused a warranted shading, and the helper write cleared `automation_resumed` → the miss was permanent for that day. Fix: the gate matches `automation_resumed` in addition to the trigger ids.

**Third recurrence (CCA 2026.07.13 V6):** the **calendar-load gate** two steps below the forecast gate had the identical shape and was nearly missed by the forecast fix above: its trigger-id allow-list (`^t_open`, `^t_close`, `^t_shading_start`, `^t_shading_end`, `^t_calendar_event`) matched neither `t_recovery` nor a resumed run. For calendar-controlled users the recovery therefore ran without `calendar_open_start`/`calendar_close_start`: the calendar clauses of `is_daytime_phase`/`is_evening_phase` rendered false, `recovered_base` silently fell back to the stale helper (the orphan-audit row "missed calendar opening/closing → repaired by `recovered_base`" was dead code for exactly these users), and `recovered_due`/`recovered_arm` lost the window-start deferral (Bug Pattern L family). Fix: the gate's OR gets `trigger.id == 't_recovery' or automation_resumed`, mirroring the forecast gate. Tests: `test_calendar_events_are_loaded_for_the_recovery`, `test_calendar_events_are_loaded_on_a_resumed_run_claimed_by_any_trigger`.

**Rule (the recurring shape):** whenever a new code path consumes `shading_start_warranted` — or any variable that depends on the forecast **or on the parsed calendar events** — check *which trigger ids can reach it*. A trigger-id allow-list upstream of a value-based consumer breaks silently every time the set of reaching triggers grows. `tests/test_restart_recovery.py::TestRecoveryTriggers::test_forecast_is_loaded_on_a_resumed_run_claimed_by_any_trigger` pins the resumed-run case.

---

### Bug Pattern U: Shading start skipped when cover sits below the shading position (Issue #530)

**Symptom:** Shading conditions are met *before* the opening time, so at opening time the cover is still fully closed (position `0`). The opening handler correctly defers to `t_shading_start_execution` (Bug Pattern R), but the execution then does nothing: no drive, no helper write, `shd` stays `0`, `pnd` stays `'beg'`. The cover hangs closed all morning and the slats never tilt into the shading angle. Trace shows the execution reaching the inner drive `choose` with **all** branches false (`Consider lockout` / `Start Shading` / `Save shading state for the future`), then falling off the end with no `stop`.

**Cause:** The "Start Shading" branch position guard (line ~5437) only allowed driving *downward* to the shading position: `current_above_shading` (and, for tilt covers, `current_above_shading or current_position == shading_position`). With `shading_position` above `close_position` (e.g. `3` vs `0`), a fully-closed cover is **below** the shading position → `current_above_shading` is false and `current_position != shading_position` → the guard fails. "Consider lockout" needs an open window (false here) and "Save shading state for the future" needs `effective_state == 'cls'` — but after the opening trigger set `bas: 'opn'`, `effective_state == 'opn'` (shading not yet active, `shd == 0`). All three branches miss → dead zone.

**Fix:** Add a third alternative to the "Start Shading" position-check OR: drive when the cover is **below** the shading position **and** the base state wants it open (so shading must cap an otherwise-open cover by *raising* it to the shading position):
```yaml
- and:
    - "{{ position_comparisons.current_below_shading }}"
    - "{{ effective_state == 'opn' }}"
```
The `effective_state == 'opn'` gate is essential: when `effective_state == 'cls'` (base closed, e.g. overnight) the cover must stay closed and "Save shading state for the future" stores the intent without driving — do **not** raise the cover at night. This mirrors the opening handler's "Shading detected. Move to shading position" branch, which already drives from any direction via `not in_shading_position`.

---

### Bug Pattern V: "Shade only once per day" never blocks for users who don't touch the cover by hand

**Symptom:** With `prevent_shading_multiple_times` enabled, the cover still shades multiple times a day. After the morning shading ends (sun leaves the facade, cover returns to open), the afternoon shading conditions re-trigger and the cover shades **again**. The repeated shading-end movements also make the cover appear to *open* multiple times (shade → open → shade → open).

**Cause:** The once-per-day guard was

```jinja2
prevent_flags.shading_multiple_times and ((now().day != helper_ts_shade|timestamp_custom('%-d')|int) or helper_ts_man <= helper_ts_shade)
```

The second OR-clause `helper_ts_man <= helper_ts_shade` ("no manual change happened after the last shading") is **always true** when the user never moves the cover by hand, because `ts.man` defaults to `0` and `0 <= ts.shd` holds for any non-zero `ts.shd`. The day-check is therefore short-circuited and the guard never blocks a second shading. The clause was originally added for the opening/closing guards to handle `ts.opn`/`ts.cls` being polluted by non-driving base-state syncs (Issue #311) — but for shading it only disables the feature.

**Fix:** Drop the manual clause for shading and make the guard purely calendar-based, comparing the **full date** (not just day-of-month, which collapsed across months and treated a fresh `ts.shd == 0` as "day 1"):

```jinja2
prevent_flags.shading_multiple_times and now().strftime('%Y-%m-%d') != helper_ts_shade | timestamp_custom('%Y-%m-%d')
```

The `t_shading_start_execution` bypass (third OR-clause) is kept so an already-armed pending can still execute. Manual override is still respected via the separate `not (helper_state_manual and override_flags.shading)` gate.

**`ts.shd` is the only consumer of this guard, and it is not polluted like `ts.opn`/`ts.cls`** — it changes only on a real `shd` 0↔1 transition (Invariant 8). The opening/closing guards **keep the manual clause** because their timestamps *are* polluted by non-driving syncs, so removing the clause there would reintroduce Issue #311. The user-reported "opening multiple times" symptom is a side-effect of the shading loop, not an independent opening bug.

**The date compare in the opening guard was fixed separately.** It used `now().day != helper_ts_open | timestamp_custom('%-d') | int` — a **day-of-month** compare, which collapses across months: a `ts.opn` from exactly one month ago reads as "already opened today" and suppresses the opening. It now compares the full date (`'%Y-%m-%d'`), like the shading guard. This is orthogonal to the manual clause, which stays. The **closing** guard needs no fix — it compares `helper_ts_close < today_at(time_down_early_today)`, which is already date-safe.

**The midnight reset (BRANCH 11) no longer stamps `ts.shd` at all (CCA 2026.07.25).** The original reasoning — "the reset fires at 23:55 the *same* day, so its stamp can never block the next day" — held for the trigger but not for the **write**: the branch sleeps a random 0–60 s, and with `mode: queued` a long run ahead of it (a drive delay can be 10 minutes) delays the write further. A write that slips past midnight stamps the *new* day and the full-date guard then blocks the **whole following day's** shading — the old CHANGELOG #365 failure through the back door. The stamp was never load-bearing: omitting it leaves `ts.shd` at the same-day stamp of the last real `shd` transition, so the guard decides identically on the happy path. Pinned by `tests/test_midnight_reset_missed.py::TestMidnightResetDoesNotStampTsShd`.

---

### Bug Pattern W: Shading-tilt adjustment ignores resident `allow_shade`

**Symptom:** With `resident_allow_shading` **unset** ("Allow sun protection when resident is still present" disabled) and a resident present, the cover still tilts its slats into the shading position. The helper shows `shd=1` and `res=1` but the cover visibly enters shading mode despite the resident block.

**Cause:** When the shading-start conditions are met while a resident is present, the execution handler's "Save shading state for the future" branch (gated by `not resident_flags.allow_shade`) stores the intent — `shd: 1`, `pnd: 'non'`, no drive. This makes `helper_state_is_shaded` true. A subsequent `t_shading_tilt_*` trigger then enters the "Check for shading tilt" branch, which gated on `is_shading_enabled`, `helper_state_is_shaded`, tilt-possible, `auto_shading_tilt_condition`, `force_allows_shade`, window-closed and manual-override — but **not** on `resident_flags.allow_shade`. So `*tilt_move_action` drove the slats into the shading angle while the resident was present.

**Fix:** Add `- "{{ resident_flags.allow_shade }}"` to the "Check for shading tilt" branch conditions, matching every other shading-drive branch (start execution #5459, shading-end #5680, resident-leaving SHADED #6303, force-recovery SHADING #6947, and the inline equivalent in "Window closed - Return to shading" #6123).

**Rule:** Every branch that physically moves the cover (position *or* tilt) into the shading position must gate on `resident_flags.allow_shade`. The shading-tilt adjustment is a shading movement, not an exception.

---

### Bug Pattern X: Closing handler re-drives ventilation on every closing trigger (Issue #538)

**Symptom:** The cover is in the ventilation position because the window is tilted. A subsequent closing trigger — typically the sun-based `t_close_5`, which fires repeatedly through the evening closing window — re-drives the cover to the ventilation position again (`set_cover_position` + `set_cover_tilt_position`) instead of leaving it alone. The user sees the cover "override the ventilation position" and end in an undefined position on every trigger.

**Cause:** The close handler's "Window tilted. No lockout. Move to ventilation position instead of closing" branch (line ~5197) drove **unconditionally** whenever `force_allows_ventilate` was true:

```yaml
- if: "{{ force_allows_ventilate }}"
  then: ...drive position + tilt...
```

The close handler already has an idempotent "Already in close position - only update base state" branch, but had **no** equivalent guard for the ventilation case. The contact handler's ventilation-start branches (line ~6288 / ~6417) already used the correct guard. This was an asymmetry, not a deliberate design.

**Fix:** Mirror the contact handler — gate the drive (and the `man: 0` reset) on `(effective_state != 'vnt' or not in_ventilate_position)` in the `if:`, per Invariant 1 (position check in the drive guard, not the branch conditions). The `*helper_update` still always runs:

```yaml
man: "{{ 0 if force_allows_ventilate and (effective_state != 'vnt' or not in_ventilate_position) else helper_json.man | default(0) | int }}"
if: "{{ force_allows_ventilate and (effective_state != 'vnt' or not in_ventilate_position) }}"
```

This also fixes an incidental Invariant 7 violation (the old `man: 0` fired even when no drive happened).

**Config caveat (not solvable by the blueprint alone):** On tilt/venetian covers the tilt movement changes the reported `current_position`, so the cover may rest at a position several points away from the configured `ventilate_position` (Issue #538: commanded position `6` + tilt `100` → reported position `10`). With a tight `position_tolerance` (e.g. `1`), `in_ventilate_position` stays `false`, so even the new guard keeps re-driving. The user must raise `position_tolerance` (or adjust `ventilate_position`) so the cover's resting position is recognized as "in ventilation position". The blueprint guard removes the *redundant* re-drive only once the cover is recognizable as vented.

---

### Bug Pattern Y: Manual move to the reset position swallowed when no override is active (Issue #546)

**Symptom:** With *"Reset in position"* enabled (`reset_override_config` contains `reset_in_position`, e.g. `reset_override_position = 100`), the user manually moves the cover to the reset position while CCA is in **automatic** mode (`man == 0`). The helper never records a manual change (`man` stays `0`, `ts.man` unchanged). A later event — typically closing a tilted window — then drives the cover to the scheduled/`effective_state` position instead of holding the position the user just set by hand. The user reports "I opened the cover manually but it did not change the helper" and "the cover closes when I close the window".

**Cause:** The manual-detection branch ("Checking for manual position changes") condition

```yaml
- "{{ not (trigger.id == 't_manual_position' and in_reset_override_position) }}"
```

suppressed **every** manual position trigger fired while the cover is within tolerance of the reset position — regardless of `man`. But the matching reset trigger `t_reset_position` (line ~3941) only fires when `helper.man | int == 1`. This asymmetry creates a dead zone: when `man == 0`, a manual move to the reset position is **neither** recorded as a manual change (suppressed by the condition) **nor** cleared by a reset (`t_reset_position` needs `man == 1`). The move is lost, the base state is never synced, and `effective_state` continues to reflect the old schedule.

**Fix:** Gate the suppression on `helper_state_manual`, matching the `t_reset_position` precondition:

```yaml
- "{{ not (trigger.id == 't_manual_position' and in_reset_override_position and helper_state_manual) }}"
```

- `man == 1` + move to reset position → still suppressed. This is the *"reopen to the reset position to resume automatic control"* gesture (the feature's intent, #506): detection stays quiet and `t_reset_position` clears the override after the dwell time. **Unchanged.**
- `man == 0` + move to reset position → now detected as a normal manual change and recorded as `man: 1`. Per Invariant 15 the autonomous base/shading/window state is not derived from the physical position; configured override flags suppress movements while that state continues to advance.

**Rule:** A manual-detection suppression that exists only to mute a *reset gesture* must carry the same precondition as the reset it is muting. Suppressing detection when there is nothing to reset silently discards a real manual change.

**Config note:** Choosing `reset_override_position = 100` (= open) intentionally means "moving the cover fully open resumes automatic control" — so once the override has been cleared the cover follows the schedule again. The fix only ensures the *first* manual move (while `man == 0`) is no longer dropped; it does not turn the open position into a permanent manual hold.

---

### Bug Pattern Z: Tilted-window ventilation never triggers in a schedule-less setup (Issue #553)

**Symptom:** In a **shading-only** setup with no open/close schedule (`auto_options` has neither `auto_up_enabled` nor `auto_down_enabled`, `time_control: time_control_disabled`), a tilted or opened window **never moves a closed cover to the ventilation position**. This worked in v5. The helper shows `bas: 'opn'`, `win: 'tlt'`, and the cover sits at the closed position with no movement. The contact handler's "Window tilted - No drive, sync helper window state" branch (which gates on `effective_state == 'opn'`) catches the event and only syncs `win: 'tlt'` — the drive branch ("Window tilted - Partial ventilation", gated on `effective_state != 'opn'`) is skipped.

**Cause:** `bas` initializes to `'opn'` in every init path (fresh init, v6 parse fallback `default('opn')`, v5 migration unless the v5 state was explicitly `close`) and is **only ever** switched to `'cls'` by the scheduled close handler (`t_close_*`, which needs `auto_down_enabled` + a time/calendar source). Without a schedule, `bas` stays `'opn'` forever → `base_target == 'opn'` → the VENT floor condition (`base_target != 'opn'`) is never true → a closed cover ignores a tilted window. The `2026.05.24` changelog had documented "remove the time schedule (so `bas` never reaches `opn`)" as the way to restore v5 behavior — but removing the schedule does **not** make `bas` non-`opn`, so that workaround never worked.

**Fix:** Gate the BASE=OPN-beats-VENT rule on whether an opening automation actually exists. New `trigger_variables` flag (the `not is_time_control_disabled` clause shipped here was too narrow — see Bug Pattern AL for the current definition):

```yaml
is_opening_scheduled: "{{ is_up_enabled and not is_time_control_disabled }}"
```

In `effective_state`, replace the VENT floor condition:

```jinja2
{% set base_open_scheduled = base_target == 'opn' and is_opening_scheduled %}
{% if w == 'tlt' and allow_vent and not base_open_scheduled %}
  vnt
{% else %}
  {{ base_target }}
{% endif %}
```

This is **surgical** — it only changes the VENT-floor decision. When the window is **not** tilted, `effective_state` still returns `'opn'` for `bas == 'opn'`, so the contact "return to open" branch and every other base=opn consumer are unaffected. Scheduled setups (`is_opening_scheduled == true`) keep the `2026.05.24` BASE=OPN-beats-VENT behavior unchanged.

**Historical constraint:** At the time of #553, shading end still used
`effective_state != 'cls'` as a transition gate, so changing the whole cascade
could make it unreachable. Invariant 15 has since removed that coupling:
shading end always commits `shd: 0` and computes the prospective post-end
target separately. The narrow VENT-floor fix remains the intended #553
behavior, but the old shading-end branch gate must not be reintroduced.

---

### Bug Pattern AA: Global trigger gate makes the #554 end-pending cancel unreachable (Issue #554)

**Symptom:** Shading-end is pending (`pnd == 'end'`). During the end waiting time the shading conditions are met again (sun comes back), so per the documented guarantee — *"Shading ends if one of the conditions is not fulfilled for the entire waiting time"* — the pending end should be canceled. The dedicated cancel branch ("Shading re-detected. Cancel pending shading end", added for #554) exists in the actions, but never runs: no trace is even recorded for the `t_shading_start_pending_*` trigger. If the end conditions happen to be met again at `t_shading_end_execution` time, shading ends regardless of the interruption.

**Cause:** The global trigger gate (conditions block, "GLOBAL CONDITIONS") suppresses `t_shading_start_pending_[1-6]` whenever the helper shows `shd == 1` — its purpose is noise suppression (don't re-run the automation for start triggers while shading is already active). But during an end-pending, `shd` is *always* still `1` (shading stays active until the end executes). The gate therefore stopped the automation before the actions ran, making the #554 cancel branch dead code in exactly the scenario it was written for.

**Fix:** The gate lets `t_shading_start_pending_[1-6]` through when the helper shows an armed end-pending (`"pnd"\s*:\s*"end"` regex — value `"end"` is unique to `pnd`, no other field can hold it):

```jinja2
{% set is_shaded = helper not in invalid_states and helper | regex_search('"shd"\s*:\s*1\s*[,}]') %}
{% set is_end_pending = helper not in invalid_states and helper | regex_search('"pnd"\s*:\s*"end"') %}
{{ not is_shaded or is_end_pending }}
```

Additionally, the "Check for shading start" branch entry OR ("Check the helper status or the target status") gets `helper_state_pending_end` as a third alternative — matching the two escape hatches the earlier #554 fixes already added to the position-check OR and the once-per-day OR — so the cancel is also reachable while the window is open/tilted (an end-pending can arm with the window open; the contact handler holds lockout/vent, but the interruption must still cancel the pending).

**Rule:** A fix in the actions is only real once every gate *upstream* of it (trigger `enabled`, trigger `for`, **global conditions**, branch conditions) provably lets the triggering event through in the exact scenario being fixed. When adding an action branch keyed to a trigger id, always re-check the global trigger gate for that id.

**Deliberate asymmetry (reporter's "FWIW"):** The gate still suppresses `t_shading_end_pending_[1-7]` while shading is inactive (`shd == 0`), even though a shading-**start** pending may be armed. This is intentional: the start side is documented as a *retry loop* ("After the waiting time expires, the automation re-evaluates ALL configured conditions. Only if they are still valid at this point, the cover actually moves") — momentary interruptions during the start wait are tolerated by design, and the execution re-check plus `shading_start_max_duration` budget already handle unmet conditions. Canceling a start-pending on an end trigger would also break the pre-window arming flows (Bug Patterns L/S/R). Do not "harmonize" the end side of the gate. Since CCA 2026.10.04 the **brightness** start trigger (`t_shading_start_pending_2`) holds the waiting time via `for:` (#696 follow-up) — that changes *when its edge arrives*, not the retry-loop design: a pending armed by any other start trigger still re-checks the brightness by sampling, exactly as described here.

**Known residual window of that asymmetry (documented 2026.07.25, accepted):** a shading-**end**
condition whose false→true edge falls into the start-pending window is *consumed*, not deferred.
Between the arming write (`shd` still `0`) and the execution write (`shd: 1`) — potentially the
whole waiting time — every `t_shading_end_pending_*` event is dropped by the gate at trigger
time; once `shd` is `1`, that trigger's template is already true, so it never produces a new
edge. The exposure is smaller than it looks, which is why this is documented rather than fixed:

- When the crossing sensor also feeds a **start** condition (the usual case — hysteresis pairs),
  the execution re-check sees the start condition fail and retries/aborts instead of shading.
- The sun-position end triggers (`t_shading_end_pending_5`/`_7`) are enabled for every setup
  with a sun sensor and produce a **fresh edge** when the sun leaves the azimuth/elevation
  range — so an end swallowed this way ends *late* (at sun exit), not never.
- The 23:55 reset (BRANCH 11) is the backstop for everything else.

The residual loss case is an **end-only** sensor (e.g. forecast temperature configured only as
an end condition) crossing during the pending window in a setup whose other end triggers never
re-fire that day. Do **not** close it by letting end triggers through while a start pending is
armed — that is exactly the "harmonization" the paragraph above forbids (it cancels the retry
loop and breaks the pre-window arming flows L/S/R). If it ever needs fixing, the shape would be
an end-condition re-check at the *start execution* (after `shd: 1` is decided), not a gate change.

---

### Bug Pattern AB: Opening deferred to Shading End although shading is inactive (Issue #565)

**Symptom:** The cover sits at the shading position at opening time while the helper shows `shd: 0` and `pnd: 'non'` (e.g. the user moved it there manually, or positions happen to coincide). The opening trigger fires, the trace ends with `"Open time: In shading position, base state updated (movement via Shading End)"`, and the cover never opens — it stays at the shading position for the rest of the day.

**Cause:** The "Normal opening of the cover" branch guarded only on `not in_shading_position` — the physical position alone — assuming that a cover at the shading position is *shaded* and the Shading End flow will open it later. Execution fell through to the default branch, which only sets `bas: 'opn'` and defers the movement. But with `shd == 0` that handoff is impossible: the global trigger gate suppresses all `t_shading_end_pending_[1-7]` triggers unless the helper contains `"shd":1` — the gate upstream makes the deferral dead code (Bug Pattern AA territory).

**Fix:** Gate the deferral on the helper's actual shading state:

```yaml
- "{{ not in_shading_position or not helper_state_shade }}"
```

With `shd == 1` + in shading position, the default branch still defers to Shading End (whose triggers pass the global gate because `shd == 1` — the handoff works). With `shd == 0`, "Normal opening" fires and drives the cover open. This also covers the stale-pending case (`pnd == 'beg'`, `shd == 0`, cover at shading position, conditions no longer warranted): Bug Pattern R's fall-through now genuinely reaches the drive instead of dead-ending in the default branch.

**Rule:** A deferral to another flow must be gated on the *helper state* that makes that flow reachable, never on the physical position alone. Position says where the cover is; only the helper says *why* — and the "why" decides which flow owns the next movement (same family as the Bug Pattern AA rule: verify the receiving flow's upstream gates actually let it run).

---

### Bug Pattern AC: Force-disable recovery reads window contacts without the ventilation gate (Issue #566)

**Symptom:** Ventilation automation is disabled (`auto_ventilate_enabled` not in `auto_options` — e.g. because a defective tilt sensor permanently reports "tilted"). Shading is active, the cover sits at the shading position. A force function is turned off → the recovery drives the cover to the **ventilation position** although ventilation is disabled and the tilt sensor should be ignored entirely.

**Cause:** When the ventilation automation is disabled, the contact sensors are ignored throughout CCA — the contact triggers carry `enabled: "{{ is_ventilation_enabled and ... }}"`, the contact handler, the closing-lockout branch, the shading-end lockout/ventilation branches and the resident-handler ventilation branches all gate on `is_ventilation_enabled`. The force-disable recovery branches, however, read `states(contact_window_opened)` / `states(contact_window_tilted)` **directly** and bypassed that gate: the "return to VENTILATION (window tilted)" branch drove to the ventilation position, and the negative window checks in "return to CLOSE / SHADING / OPEN (base=opn)" blocked those branches on a (stuck) contact. Only the sibling "return to OPEN (window open — lockout)" branch already checked `is_ventilation_enabled`.

**Fix:** Apply the gate to every direct sensor read in the recovery `choose`:

- "return to VENTILATION (window tilted)": add `- "{{ is_ventilation_enabled }}"` (mirrors the lockout recovery branch).
- "return to CLOSE (base=cls)", "return to SHADING", "return to OPEN (base=opn)": scope the window-contact exclusions, e.g. `not (is_ventilation_enabled and contact_window_tilted != [] and states(contact_window_tilted) in ['true', 'on'])`.

With ventilation disabled, the recovery now falls through to the correct shading/open/close target instead of driving to ventilation or dead-ending in the recovery `default:` (which would clear `frc` without any movement).

**Second recurrence (CCA 2026.07.13 V6) — the restart recovery, and the scoping moved into the cascades.** The restart-recovery gate's `recovered_window` read the contacts unscoped too, and unlike `effective_state` (whose `'vnt'`/`'lock'` consumers all gate in their branches) it **drives directly** on the result: with ventilation disabled and a stuck contact, every restart *and every save of the automation* drove the cover to the ventilation position — or to open via `'lock'`, which additionally overrules a manual override (`recovery_allowed` passes on `recovered_state == 'lock'`). Ironically, `lockout_blocks_shading` three lines below was already scoped. The fix applies the AC rule at the *source*: the live-contact reads inside **both** `effective_state` and `recovered_window` are scoped to `is_ventilation_enabled` (one commit, Invariant 13), so `w` is `'cls'` while ventilation is disabled and contacts are configured. The no-contacts helper fallback (`h.win`) is untouched — a user driving `win` via the helper alone keeps working. Tests: `TestRecoveredWindow::test_ventilation_disabled_means_the_contacts_do_not_exist`, plus three vent-disabled rows in `TestCascadeParity`.

**Third recurrence (CCA 2026.08.02) — prospective shading end and resident leaving.** The consolidated `shading_end_state` cascade and the `leave_target` chain consumed the shared live contact flags without scoping them to `is_ventilation_enabled`. With ventilation disabled, shading end could therefore select `lock`/`vnt`, while resident leaving could stop at `non` instead of reconciling shading/open/close. Both consumers now treat the contacts as nonexistent while ventilation is disabled. Tests: `TestShadingEndProspectiveCascade::test_ventilation_disabled_ignores_window_contacts` and the AC consumer checks in `TestPatternACForceRecoveryVentilationGate`.

**Fourth recurrence (CCA 2026.08.03) — shading follow-up drives and resident arrival.** The shading-tilt and alternate-depth `will_drive` gates still consumed the shared window flags directly, so a stuck contact blocked those follow-up adjustments even with ventilation disabled. The resident-arrival `arrive_target` projection likewise treated an open contact as lockout and suppressed configured privacy closing. All three consumers now scope the shared flags to `is_ventilation_enabled`; the AC regression tests render both enabled and disabled outcomes.

**Rule:** Every direct contact read — raw `states(contact_window_opened/tilted)` or the shared `window_opened_now`/`window_tilted_now` flags — in a branch condition, target projection or drive guard must be scoped to `is_ventilation_enabled`. Since CCA 2026.07.13 V6 the cascade-internal `w` derivations (`effective_state`, `recovered_window`) enforce this at the source. When the ventilation automation is disabled, the window contacts do not exist as far as CCA is concerned — this includes lockout (the trigger gate already treats it that way). Note this is about the feature toggle `auto_ventilate_enabled`, not the resident flag `resident_allow_ventilation` (Invariant 6 remains untouched).

---

### Bug Pattern AD: Calendar title gate on `message` attribute misses concurrent events (Issue #568)

**Symptom:** One calendar carries two events with **different titles but the same start time** (e.g. "Open Cover" and "Open Schlafraume", both Saturday 08:30, driving different CCA instances). Only one automation runs; the other is stopped by the global conditions (trace: "Stopped because a condition failed", runtime ~0.04 s) and its cover never opens.

**Cause:** The global conditions gated `t_calendar_event_*` triggers on `state_attr(calendar_entity, 'message')` matching `calendar_open_title` or `calendar_close_title`. A calendar entity's `message`/`start_time`/`end_time` attributes only ever expose a **single** (current-or-next) event — with two simultaneous events, HA picks one and the other is invisible. The automation whose title matched the hidden event was suppressed. The same attribute-based gate also failed at an event **end** when no upcoming event exists (`message` is `none`).

**Fix:** Remove the title check from the global conditions entirely — a condition context cannot call `calendar.get_events`, and the `message` attribute is structurally unable to represent concurrent events. The precise check lives in the actions instead ("Calendar trigger relevance check", directly before the main `choose:`): after `calendar.get_events` has loaded today's events and the variables block has parsed them per title (`calendar_open_event`/`calendar_close_event` → `calendar_open_start/end`, `calendar_close_start/end`), the step `stop`s calendar-triggered runs when **none** of the automation's own parsed event boundaries caused the state transition:

```jinja2
{% set flip_to = as_timestamp(trigger.to_state.last_changed) %}
{% set flip_from = as_timestamp(trigger.from_state.last_changed) if trigger.from_state is not none else 0 %}
boundary is relevant iff flip_from < boundary <= flip_to + 60
```

The interval `(flip_from, flip_to + 60]` — previous on/off flip to current flip plus tolerance — is used instead of a plain "boundary == now" comparison for two reasons: `mode: queued` can delay execution well past the trigger (so `now()` is unusable), and a lagging calendar integration can flip the entity state after the nominal event boundary (so a tight tolerance around `flip_to` alone could false-negative). The asymmetry is deliberate: a false **pass** merely costs an idempotent no-op run (the opening/closing branches still gate on `is_opening_phase`/`is_closing_phase` etc.), while a false **stop** silently loses an open/close — so the gate is generous.

**Why not `trigger: calendar` platform triggers (which expose `trigger.calendar_event.summary`):** `calendar_entity` defaults to `[]`, and the calendar trigger schema (`cv.entity_id`) rejects a list — the blueprint would fail validation for every user without a calendar. `enabled:` does not skip schema validation. The state triggers (`to: "on"` / `to: "off"`) must stay.

**Known limitation (unchanged):** the state trigger only fires on real `off`↔`on` transitions of the calendar entity. If a matching event starts while another event is already running (overlap, not same-start), the entity stays `on` and **no trigger fires at all** — that is a trigger-level gap this action gate cannot close.

**Rule:** Never gate calendar-trigger relevance on the calendar entity's state attributes — they show one event only. Relevance must be decided against the `calendar.get_events` result (same family as Bug Pattern AA: the gate upstream must provably let the event through in the scenario being handled).

---

### Bug Pattern AE: Shading start ignores the ventilation floor when the window is already tilted

**Symptom:** With a window **tilted** (not fully open) and `shading_position` below `ventilate_position` (e.g. shading 30, vent 50), the cover drops to the **shading position (30)** when shading starts — below the ventilation floor. It should hold the **ventilation position (50)** while the window is tilted and only move to the shading position once the window is closed.

**Cause:** The shading-start execution had no VENT-floor handling. Its only drive branch, "Start Shading", drove straight to `shading_position` regardless of a tilted window. `effective_state` correctly returns `'vnt'` for tilted + shading (VENT prio 4 > SHADING prio 6), and the **contact handler** holds the floor for the reverse order (shade first, then tilt) — but the shading-start path did not. So the bug only manifested in the order **tilt first, then shading starts** (the reverse order was already correct).

**Fix:** New branch "Shading start - hold ventilation floor (window tilted)" placed **before** "Start Shading" in the execution `choose`. It fires when the window is tilted (and not opened — Invariant 5), ventilation is enabled and force/resident-allowed, shading is resident-allowed, and `position_comparisons.shading_below_ventilate` holds. It drives to `ventilate_position` / `ventilate_tilt_position`, sets `shd: 1`, `win: 'tlt'`, clears pending (`pnd: 'non'`, `ts.due: 0`, `ts.arm: 0`), and sets `man: 0` only when it actually drives (`not in_ventilate_position`, Invariant 7). When the window later closes, the contact handler's "Window closed - Return to shading" lowers the cover to the real shading position.

**Scope:** Only the common case `shading_position` below `ventilate_position` is floored (`position_comparisons.shading_below_ventilate`). When `shading_position` is at/above `ventilate_position` the floor does not bind and "Start Shading" drives to the shading position as before — on tilt covers with the **slat angle** floored at `ventilate_tilt_position` since #719 (Bug Pattern BB: `shading_tilt_target`). The `lockout_tilted_shading_start` option still takes precedence (treats a tilted window like a fully-open one → cover stays open during shading). The latent `effective_state == 'vnt'` divergence for the rare `shading_position` *above* `ventilate_position` config is intentionally left untouched (out of scope, not the reported case).

---

### Bug Pattern AF: Unconfigured status helper kills variable rendering before the friendly config check

**Symptom:** With the mandatory `cover_status_helper` not configured, every run of the automation dies at trigger time with `Error rendering variables: TypeError: cannot use 'list' as a dict key (unhashable type: 'list')` (Python ≥ 3.13 wording of "unhashable type"). The actions' "MANDATORY HELPER VALIDATION" block — which exists precisely to log a clear "Cover Status Helper is required but not configured" error and stop — never runs, because the top-level `variables:` block is rendered *before* the actions and aborts the run.

**Cause:** `helper_json` called `states(cover_status_helper)` without a `!= []` guard. The input's `default: []` makes the argument a list, and `hass.states.get([])` fails on the dict lookup. Every other state read in the `variables:` block already carried the `x != [] and states(x)` guard — `helper_json` was the single unguarded one. The same unguarded read existed in trigger templates (`t_shading_start/end_execution`, `t_shading_tilt_*`, `t_reset_timeout`, `t_reset_position`), the global conditions (shading pending gate), and the v5→v6 migration check in the actions.

**Fix:** Guard every reachable `states(cover_status_helper)`: in `helper_json` and the global-conditions gate via `... if cover_status_helper != [] else 'unavailable'` (falls through to the existing invalid-state handling → fresh default JSON), in the migration check via a preceding `{{ cover_status_helper != [] }}` condition, and in the helper-reading triggers via `and cover_status_helper != []` in their `enabled:`. With no helper configured the run now reaches the mandatory validation, logs the friendly error, and stops.

**Rule:** Every `states(x)` / `state_attr(x, ...)` on an input whose `default` is `[]` must be guarded with `x != []` (short-circuit) — in *every* context: `variables:`, trigger `value_template`s, global conditions, and action conditions. This is the same upstream-gate family as Bug Pattern AA: a user-facing validation in the actions is dead code if variable rendering upstream can throw first.

---

### Bug Pattern AG: Opening deferred into shading while the lockout window is open (2026.06.28 V3 regression, forum report)

**Symptom:** The lockout window is **fully open** (or **tilted** with `lockout_tilted_shading_start` enabled) at the scheduled opening time and the shading conditions are met. The cover does not open — it stays at its current position (e.g. still closed after a force function or restart) for the rest of the morning. The trace ends with `"Opening: Shading pending armed"` (or `"Opening skipped: Shading start pending"`), and the later shading execution ends with `"Shading Start skipped: Lockout enabled"`.

**Cause:** The opening handler has two branches that hand the movement over to the shading execution instead of opening: "Opening skipped: Shading start pending" (defer, Bug Pattern R) and "Opening: Shading warranted, arm pending" (#555, new in `2026.06.28 V3`). Neither checked the window contacts. But the shading execution's "Consider lockout protection when shading starts" branch only **stores** the intent (`shd: 1`, `win: 'opn'`) and stops — it never drives the cover. So with the lockout active, the receiving flow can never satisfy the opening obligation: the handoff dead-ends and the cover stays below the open position although `effective_state == 'lock'` demands it. The #555 branch made this common (it fires on every sunny morning with an open window at opening time); the defer branch had the same gap since #514 for a pending armed pre-window.

**Fix:** Both branches gate on the same lockout-window check as the execution's "Consider lockout" branch (scoped to `is_ventilation_enabled` per Bug Pattern AC):

```yaml
- "{{ not (is_ventilation_enabled and ((contact_window_opened != [] and states(contact_window_opened) in ['true', 'on']) or (lockout_tilted_when_shading_starts and contact_window_tilted != [] and states(contact_window_tilted) in ['true', 'on']))) }}"
```

When the lockout applies, execution falls through to "Normal opening", which drives the cover open (a no-op via the `cover_move_action` tolerance guard when the contact handler already opened it) and clears `pnd`/`ts.due`/`ts.arm`. A plain tilted window **without** the `lockout_tilted_shading_start` option still arms/defers — the execution then holds the ventilation floor (Bug Pattern AE) or shades, as designed. Trade-off: the stored-shading-intent handoff (window closes later → "Return to shading") is not established in the lockout case; shading starts when the next shading trigger re-fires. That restores the pre-`2026.06.28 V3` behavior — lockout safety beats remembered shading.

**Rule:** A handoff into another flow must be gated on what the receiving flow can actually *do* in that scenario — the shading execution's lockout branch stops without movement, so it can never fulfill a deferred opening. Same family as Bug Pattern AB (gate deferrals on the receiving flow's reachability) and AA (verify the receiving flow's upstream gates).

---

---

### Bug Pattern AH: Time-control disable path unreachable through the UI (Issue #544)

**Symptom:** Unchecking the *"⏲️ Time Control"* checkbox in `auto_options` has no effect for installations created after the options consolidation (~2026.05). Brightness-/sun-only setups stay gated by the default Early/Late time windows; there is no way to disable time control through the UI.

**Cause:** `is_time_control_disabled` required **both** `'time_control_enabled' not in auto_options` **and** `'time_control_disabled' in time_control` — but the `time_control` selector no longer offered a `disabled` option, so the second clause could never become true for new installs. The state "`time_control_enabled` missing from `auto_options`" is ambiguous by itself: it means either "legacy pre-consolidation install (keep time control)" or "new user deliberately unchecked (wants it off)" — the checkbox alone cannot be made authoritative without silently disabling time control for every legacy install.

**Fix (maintainer decision — deliberate breaking change):** The `time_control_enabled` checkbox in `auto_options` is the single authoritative switch; the legacy `time_control` selector only picks the *source* (time fields vs calendar) and its old `time_control_disabled` value is no longer evaluated:

```yaml
is_time_control_disabled: "{{ 'time_control_enabled' not in auto_options }}"
is_time_field_enabled: "{{ 'time_control_enabled' in auto_options and 'time_control_input' in time_control }}"
is_calendar_enabled: "{{ 'time_control_enabled' in auto_options and 'time_control_calendar' in time_control and calendar_entity != [] }}"
```

Gating `is_time_field_enabled`/`is_calendar_enabled` on the checkbox is essential: the time/calendar triggers carry `enabled: "{{ is_time_field_enabled }}"` / `is_calendar_enabled`, so without the gate the Late trigger would still fire while time control is "disabled". The checkbox stays in the `default:` list (new installs get the Late safety net by default). The `time_control_disabled` option is **not** offered in the dropdown — one switch, one mechanism. Pre-consolidation configs that had chosen `time_control_disabled` remain disabled (checkbox absent), matching their original intent. The config validator (`docs/validator/validator.js`) mirrors the logic and warns about the breaking change.

**Accepted breakage:** Pre-consolidation installs with `time_control_input`/`time_control_calendar` (no `time_control_enabled` stored) silently lose time control after the update until the automation is re-saved with the checkbox enabled — for pure time-schedule users this stops opening/closing entirely. The ambiguity ("value missing = legacy install or deliberate uncheck") cannot be resolved from stored data; the maintainer chose the clean end state over keeping a permanently ambiguous hybrid clause, with prominent CHANGELOG/FAQ communication instead of silent compat.

**Rule:** When one UI input must be authoritative and the stored data cannot distinguish legacy absence from deliberate absence, do not encode the ambiguity into a hybrid AND-clause forever — pick the authoritative input, document the one-time breakage loudly, and make every dependent flag (`is_time_field_enabled`, `is_calendar_enabled`, trigger `enabled:` gates) follow the same single switch.

---

### Bug Pattern AI: Unavailable cover corrupts the helper via the 101 position sentinel

**Symptom:** After a HA restart or an outage of the cover integration, CCA keeps reacting to time/sun/contact triggers while the cover itself is `unavailable`. Symptoms vary: movements are silently skipped (the cover is mistaken for "already open"), runs abort mid-sequence with `HomeAssistantError: Entity cover.x is not available` so the helper is never written, and — the worst case — a helper write derived from the bogus position **overwrites a still-correct state**, e.g. an active shading (`shd: 1`) from before the restart.

**Cause:** The global conditions only validated the **triggering** entity (`trigger.to_state.state not in invalid_states`). The cover was never checked. With the cover unavailable, `state_attr(blind, 'current_position')` is `None` and `current_position` falls back to the `101` sentinel — which is not a neutral value: `|101 − open_position(100)| ≤ position_tolerance(5)` makes `in_open_position` **true**. So the automation reasons about a cover that "is open" and persists conclusions drawn from a phantom position.

**Fix:** A global condition over `critical_entities` — every entity whose invalid state would make the cascade compute a *wrong* target must be usable, not just the trigger source. Use the shared `invalid_states` constant, **not** `!= 'unavailable'`: an `unknown` entity (restart before restore, deleted entity) is just as broken. Paired with the `t_recovery` trigger set + the recovery gate, because a blocked automation silently loses every event of the outage window. See the design decision *"Restart / outage handling: block on state-critical entities, recover via `t_recovery`"* for the entity list, the group semantics, why condition-only sensors are excluded, and why the check is on the **state** and not on the position sentinel.

**Rule:** A guard that stops the automation from acting on bad data must be paired with a way to *catch up* once the data is good again — otherwise the guard converts a corruption bug into a silent-miss bug. Blocking is only half a fix; the recovery path is the other half. And the guard must cover *every* input the cascade reads, not just the one that surfaced the bug: a dropped window contact reads as "closed" and silently disables the lockout exactly like a dropped cover reads as "open".

---

### Bug Pattern AJ: Shading-end tilt-only branch outranks lockout/ventilation and hardcodes the open tilt (Issue #583)

**Symptom:** With *"Stay shaded: Don't open cover when sun shading ends"* (`prevent_opening_after_shading_end`) **and** *"Using the ventilation position when the sun shading is ended"* (`ventilation_after_shading_end`) both enabled, a window **tilted** at shading end leaves the cover at the shading position with slats tilted to 50 — instead of moving to `ventilate_position`/`ventilate_tilt_position`. Independently, the tilt-only slat angle ignored the configured `open_tilt_position` (hardcoded `50`; the input's default is also 50, so only users who changed it noticed).

**Cause A (ordering):** "Only tilt open after shading ends" was placed **before** "Lockout protection when shading ends" and "Ventilation after shading ends" in the shading-end execution `choose:` and carries no window-contact condition — it consumed every execution run on tilt covers with the prevent flag set, swallowing the higher-cascade LOCKOUT (prio 2) and VENT (prio 4) branches (same family as Bug Pattern AA/AB: a correct branch is dead code when an earlier branch consumes its scenario).

**Cause B (hardcoding):** `target_tilt_position: 50` instead of the `open_tilt_position` input, despite the comment "Moving the cover to open tilt position".

**Fix:** Reorder the execution `choose:` to pending → lockout → ventilation → tilt-only → move-cover (cascade order), and use `{{ open_tilt_position | int }}` in the tilt-only branch. With the window closed, or ventilation not configured/enabled, the tilt-only branch still fires as before. Deliberate consequence: with both options enabled and a tilted window, the cover now *rises* from the shading to the ventilation position — VENT is a floor and outranks SHADING; "stay shaded" means "don't open fully", not "stay below the ventilation floor". Tests: `tests/test_shading_end_priority.py`.

**Rule:** Within a `choose:`, branch order must follow the priority cascade. A branch that implements a lower-cascade behavior (shading convenience) must never be placed above lockout/ventilation branches for the same trigger — and any "the remaining cases" branch must actually be reached only by the remaining cases.

**Second recurrence (Issue #608, CCA 2026.07.13 V7) — same swallow, different gate:** after the reorder, the ventilation branch could still be skipped on tilt covers whose shading position **equals** the ventilate position (venetian setups: closed/shading/ventilate all share one cover position, only the slat angle differs — the `tilt_position_tolerance` input documents this setup explicitly). At shading end the cover rests exactly *at* the ventilate position, so `current_below_ventilate` is false and the equality alternative was gated behind `ventilation_flags.if_lower_enabled` — the branch fell through to the tilt-only branch again, which now tilted the slats to `open_tilt_position` (the very value the AJ fix introduced) instead of `ventilate_tilt_position`. The contact handler's tilted branch had a third alternative for exactly this case; the shading-end branch lacked it. Fix: add the same tilt-cover alternative (`is_cover_tilt_enabled_and_possible` AND at/below ventilate position AND `current_tilt_position <= ventilate_tilt_position`) to the shading-end ventilation branch's position OR. **Rule:** when two branches in different handlers implement the same cascade decision (here: "does VENT bind at this position?"), their position ORs must stay alternative-for-alternative identical — a missing alternative in one handler is a dormant swallow bug (same family as the 2026.07.12 V2 bracketing fix between these two branches).

**Third recurrence (Issue #615, CCA 2026.07.25) — the slat-angle guard makes the ventilate state unreachable:** the tilt-cover alternative copied around in the #608 fix carried a guard `current_tilt_position <= ventilate_tilt_position` ("slats not yet beyond the ventilate angle — don't pull them down"). The #615 trace shows the flow that breaks it: shading ends with the window still **closed**, so the tilt-only branch legitimately opens the slats to `open_tilt_position` (100). The user then tilts the window — and the contact handler's tilted branch finds slats *beyond* the ventilate angle, so the drive alternative fails; `in_ventilate_position` also fails (it checks the tilt angle within `tilt_position_tolerance`, #558), so the sync-only branch fails too, and with `effective_state == 'vnt'` **no branch consumes the tilt event at all**: no drive, no `win: 'tlt'` sync. The knock-on is worse than the missing movement — when the window later closes, `was_ventilating` is false (helper `win` still `'cls'`, cover not in ventilate position), so the return branch is skipped as well; the whole ventilation cycle is dead and the slats stay at the open angle. The guard's "already ventilating enough" floor-rationale contradicts the state model: `in_ventilate_position` does *not* accept a more-open slat angle, so the system simultaneously said "not in the ventilate state" and "refuse to drive there". Fix: drop the slat-angle guard from **both** ORs (contact tilted + shading-end ventilation, keeping them alternative-for-alternative identical) — a tilted window on a tilt cover at/below the ventilate position always resolves to the configured ventilate target, from any slat angle. **Rule:** a drive gate must never contradict its own position checker — if `in_X_position` says the cover is not in state X, some branch must be able to drive to X (or deliberately record why not); a gate that blocks the only path to a reachable-by-definition state creates a dead zone where events are swallowed with no helper write.

**Fourth recurrence (Issue #667, CCA 2026.08.21) — exact equality vs. reported resting position:** the tilt-cover alternative accepted the shared-position venetian setup only via `current_position == ventilate_position`. Many motors report the resting position a point or two off the commanded value — the #538 caveat (tilt movement shifts the reported `current_position`) documents exactly this — so a cover commanded to 0 rested at 1 and the equality failed. With the slats at the shading angle, `in_ventilate_position` also failed (tilt outside `tilt_position_tolerance`), so in the contact handler **no branch consumed the tilt event** (same swallow shape as the third recurrence: no drive, no `win: 'tlt'` sync, `effective_state == 'vnt'`); in the shading-end handler the event fell through to the reconciliation branch (wrong action set, no `win` update). Fix: extend the tilt-cover alternative in **both** ORs (alternative-for-alternative identical) with `((current_position - ventilate_position) | abs <= position_tolerance and not in_ventilate_position)`. The `not in_ventilate_position` guard is load-bearing: without it, a cover *near* the position with the slats already within tilt tolerance would newly take the drive branch instead of the sync-only branch — re-dispatching the tilt, clearing `man` and running the ventilate action pipeline. The exact-equality alternative is kept alongside (it is **not** redundant: exact position + slats in tolerance drives today, and must keep doing so). Tests: `tests/test_blueprint_logic.py` (`test_issue_667_*`), `tests/test_shading_end_priority.py`. **Rule:** never compare `current_position` to a target with `==` in any gate — covers do not reliably report the commanded value; use `position_tolerance` (or the `in_X_position` checker), and when widening a drive gate from equality to tolerance, exclude the fully-in-position case so the sync-only branch keeps owning it.

---

### Bug Pattern AK: Pending execution path ends without a helper write → pending stuck until midnight

**Symptom:** A shading start (or end) never executes and never retries. The helper shows `pnd: 'beg'` (or `'end'`) with a `ts.due` in the past, and no further `t_shading_*_execution` run appears in the traces. New pending triggers are blocked (arm branches gate on `not helper_state_pending_*`). The state only clears at the 23:55 midnight reset.

**Cause:** The execution triggers are template triggers on `now() >= ts.due`. For a past `ts.due` the template stays `true` forever — there is no new FALSE→TRUE edge, so the trigger never re-fires. Any execution path that ends **without** a helper write (neither re-arm nor clear) therefore freezes the pending. Two instances found and fixed (CCA 2026.07.01):

- The shading-start drive choose (lockout / start shading / save-for-future) had **no default**. A non-tilt cover resting exactly at the shading position (neither `current_above_shading` nor `current_below_shading`), or a cover held at the ventilation floor (`effective_state == 'vnt'`, third OR-alternative requires `'opn'`), matched no branch → fall-through without helper write.
- "Move cover after shading end" wrapped its whole body in `if not prevent_flags.opening_after_shading_end` with **no else**, followed by `stop:`. With the prevent option set and tilt not possible (the tilt-only branch requires tilt), the sequence stopped without a helper write.

**Fix:** Give every drive choose inside the execution handlers a `default:` that records the state and clears the pending, and give every `if:` that produces a transition an `else:` that clears the pending. Since #717 the leaves no longer carry the helper write themselves: they fall through to the single `*apply_transition` epilogue after the dispatch choose, which runs when `update_values` is defined. The pattern now has two shapes: a path that `stop:`s after producing `update_values` discards the write, and a path that never sets `update_values` skips the epilogue altogether (`TestSingleTransitionEpilogue` pins both). See the "Every execution path must be terminal" rule in Invariant 8.

---

### Bug Pattern AL: The VENT floor gate reads "opening is scheduled" as "opening is *time*-scheduled"

**Symptom:** In a setup that opens the cover by **sun elevation** or **brightness** with time control switched **off** (`auto_up_enabled` + `auto_sun_enabled` / `auto_brightness_enabled`, no `time_control_enabled`), the morning opening drives the cover to the open position as expected — but tilting a window afterwards **pulls it back down** to the ventilation position. With time control enabled the identical situation keeps the cover open. The helper shows `bas: 'opn'`, `win: 'tlt'`, and the trace shows `effective_state == 'vnt'`.

**Cause:** `is_opening_scheduled` — the gate that lets BASE=OPN beat the VENT floor (Bug Pattern Z) — was `is_up_enabled and not is_time_control_disabled`. Its purpose is to tell a **real** `bas: 'opn'` (written by the opening handler) apart from the **init default** (`bas` starts at `'opn'` and only the close handler ever moves it). But `bas` reaches `'opn'` through *any* opening trigger, and time control is only two of the four sources: `t_open_4` (brightness) and `t_open_5` (sun elevation) are gated on their own feature flags alone, and the opening branch explicitly passes them through while time control is off (`is_time_control_disabled` is the first alternative of its scenario OR). So a sun-driven opening set `bas: 'opn'` legitimately, and the gate then classified it as the init default and applied the VENT floor to it.

**Fix:** Mirror the `enabled:` gates of the opening triggers instead of the time control switch:

```yaml
is_opening_scheduled: >-
  {{ is_up_enabled and (
       is_time_field_enabled or
       is_calendar_enabled or
       (is_brightness_enabled and default_brightness_sensor != []) or
       (is_sun_elevation_enabled and default_sun_sensor != [])) }}
```

The sensor-presence clauses are not cosmetic: `t_open_4` / `t_open_5` carry `enabled: "{{ is_brightness_enabled and default_brightness_sensor != [] }}"` (resp. the sun sensor), so a feature flag without its sensor enables no trigger and must not lift the floor. #553 stays fixed by construction — a shading-only setup has no `auto_up_enabled`, and `auto_up_enabled` with *every* source switched off (which has no opening trigger either, so `bas` really is stuck at its default) also still ventilates. `recovered_state` reads the same variable, so the recovery mirror follows automatically (Invariant 13).

**Rule:** A flag that asks "did an automation really write this state?" must be derived from the **triggers that write it**, not from one of the feature switches that happens to enable some of them. Whenever a new source for an existing handler is added, every "does this handler exist?" flag has to be re-derived — the same upstream/downstream mismatch as Bug Pattern AA, just in the variables instead of the gates. `tests/test_opening_schedule_gate.py` pins the flag against the real trigger `enabled:` templates so a fifth opening source cannot silently drift.

---

### Bug Pattern AM: `this` in a trigger template is a pre-enable snapshot — or does not exist (Issue #617)

**Symptom:** The resume trigger (`t_recovery`, the `this.last_changed` template) **never fires** after `automation.turn_on` (or a UI toggle): no run, no trace, no log line — the catch-up only happens when the next regular trigger is claimed by `automation_resumed`, which after an evening re-enable can be hours later. All other triggers work; verifying every clause of the template against recorded states says it *should* have fired.

**Cause:** The trigger design assumed `this` in a trigger template is a snapshot of the **just-enabled** automation, so `this.last_changed` would be the switch-on moment. On current HA it is not, in either of the two paths the trigger was written for:

- **`automation.turn_on` / UI toggle:** HA enables the automation in `_async_enable()`, which is documented in core as *"not expected to write state to the state machine"* — `async_turn_on` writes the `on`-state only **after** the triggers are attached. The `this` snapshot taken at attach therefore still holds the **pre-enable** state: `this.last_changed` is the moment the automation was switched **off**, hours or days earlier. `now() > attached + 60` and `helper.t < attached` are then already true at the arming render → the template is true from the start → a template trigger (which only fires on false → true, and arms only when the setup render is false) can never fire.
- **Reload / UI save:** the entity is re-created, and `async_added_to_hass` attaches the triggers **before** the entity platform writes the first state. `hass.states.get(entity_id)` returns nothing, so `this` is `None` — `this.last_changed | default(0)` silently yields `0`, the `attached > 0` clause makes the template **permanently false**, and `default()` swallows the undefined so nothing is ever logged.

Both failure modes are silent and both kill the single false→true edge. Unit tests could not see it: they fed the template a hand-built fresh `this`, i.e. they pinned the *assumption*.

**Fix:** Never read a **timestamp** from `this` in a trigger template. The only field of the snapshot that cannot go stale is `this.entity_id` — capture it in `trigger_variables` (`automation_entity`) and read the attach moment **live** from the automation's own state, gated on the state actually being `'on'`:

```jinja2
{% set automation_state = states[automation_entity] if automation_entity != '' else none %}
{% set attached = as_timestamp(automation_state.last_changed, 0)
     if automation_state is not none and automation_state.state == 'on' else 0 %}
```

This also repairs the arming by construction: at the attach render the state still reads `'off'` → `attached == 0` → false → armed; the `off → on` write lands as a **tracked state change** (the template reads `states[automation_entity]`) and re-renders the template, which then flips true one minute later. For the reload/save path no template can help (`automation_entity` is `''` — there was no snapshot to take an entity id from), so the `automation_reloaded` **event trigger** covers it: it fires once per reload, *after* the new entities are attached, and the recovery gate claims the run via `automation_resumed`; a run the gate does not claim (someone else's automation was saved) is stopped silently by a pre-dispatch step before the dispatch.

**Rule:** In a **trigger** template context, treat `this` as "entity id only". Its timestamps describe the state *before* the re-attach (or nothing at all) — any `this.<timestamp>` read in a trigger template or in `trigger_variables` reintroduces this bug. Action-scope templates are different: `async_trigger` re-reads `this` from the state machine at run time, so `automation_resumed` / `is_restart_run` may keep using it. `TestResumeTrigger::test_it_does_not_read_the_this_snapshot` and `::test_it_stays_dark_while_the_automation_still_reads_off` pin both halves.

---

### Bug Pattern AN: Stateless-contact gate blocks per "any contact invalid" instead of per contradicted reading (Issue #622)

**Symptom:** A window is tilted for a long ventilation; the cover sits at the ventilation
position, `win: 'tlt'`, `shd: 1`. The shading-end trigger fires but the run stops in the
global conditions (`condition/4`, the stateless-contact gate) — shading never ends, the
evening closing is blocked the same way, and the cover is parked at the ventilation position
until someone moves the window. The trace shows the gate's `entities` list containing only
the *opened* contact: it is `unavailable` (a battery handle that hubs mark unavailable after
hours without an event) while the *tilted* contact is alive and `on`.

**Cause:** The gate (2026.07.13 V6, see recovery.md Tier 2) blocked whenever *any* configured
contact was invalid and the last known `win` was not `'cls'`. But an invalid contact reads as
"off" in every handler, and that reading only lies when the contact was last known **on**.
With `win == 'tlt'` the opened contact was last known *off* — its invalid read agrees with the
last known truth, exactly like the `win == 'cls'` case the gate already let through. The
blanket block turned a routinely-silent battery sensor into a dead automation in the most
common ventilation state.

**Fix:** Block per contact, only when the invalid read contradicts `win`: the opened contact
blocks only while `win == 'opn'`; the tilted contact blocks while `win != 'cls'` (at
`win == 'opn'` its real state is masked by the opened contact, so it stays conservative).
Mirrored verbatim in the resume trigger's `contact_ready` clause (recovery.md).

**Rule:** An availability gate that guards a *fallback reading* must block on the
contradiction between the fallback value and the last known truth, not on mere sensor
invalidity — otherwise the gate is stricter than the risk it guards and parks the system in
states the fallback handles correctly. When judging a contact, derive what its last known
value *was* from the `win` encoding (`opn` ⇔ opened on; `tlt` ⇔ opened off + tilted on;
`cls` ⇔ both off) instead of treating `win != 'cls'` as "everything is unknown".

---
### Bug Pattern AO: The VENT floor gate ignores the resident opening as a `bas='opn'` source (Issue #616)

**Symptom:** In a setup where the **resident sensor does the opening and closing** (`resident_opening_enabled` + `resident_closing_enabled`, `auto_up_enabled`/`auto_down_enabled` checked, no time control, no brightness/sun opening source), the cover **stays at the ventilation position when the resident leaves while a window is tilted** — until the window is closed. Before the VENT-floor rework (≤ 2025.08.20) the identical leave event opened the cover fully. The trace shows the resident-leaving handler taking the "target VENTILATION (window tilted)" leaf because `effective_state == 'vnt'`.

**Cause:** Exactly the Bug Pattern AL rule violated again by the next source: `is_opening_scheduled` mirrored the four *opening-trigger* sources (time fields, calendar, brightness, sun elevation) — but the **resident-leaving handler also writes `bas: 'opn'`** (its `leave_target == 'opn'` case sets `bas='opn'`, `ts.opn`) and opens the cover with no other source configured. In a resident-only setup the flag was therefore `false`, the VENT floor classified the (real) `bas: 'opn'` as the init default, `effective_state` returned `'vnt'` for the tilted window, and the leaving handler's VENT leaf held the ventilation position instead of falling through to the `leave_target` chain that opens.

**Fix:** Add the resident opening as the fifth source of `is_opening_scheduled`, mirroring the gates of the path that writes `bas='opn'` (`t_resident_update` needs a configured sensor; the leave chain requires `resident_flags.opening_trigger`, i.e. `resident_opening_enabled`):

```yaml
is_opening_scheduled: >-
  {{ is_up_enabled and (
       is_time_field_enabled or
       is_calendar_enabled or
       (is_brightness_enabled and default_brightness_sensor != []) or
       (is_sun_elevation_enabled and default_sun_sensor != []) or
       ('resident_opening_enabled' in resident_config and resident_sensor != [])) }}
```

(`resident_config` moved from the `variables:` block into `trigger_variables:` for this — both clauses are static `!input` values, so the limited context is fine, Invariant 10.) With the flag true, the leaving handler's VENT leaf is skipped naturally (`effective_state == 'opn'`), the `leave_target` chain opens the cover, and `recovered_state` follows automatically (Invariant 13). While the resident is **present**, nothing changes: privacy-closing (or a denied `allow_open`) makes `base_target != 'opn'`, so the tilted window still yields the VENT floor — the evening-privacy use of the ventilation position (the issue author's main use case) is preserved, as is the arriving handler's VENT-hold leaf. #553 also stays fixed: a resident sensor with only `resident_closing_enabled` (or no sensor at all) opens nothing and must not lift the floor.

The same source was also missing from the "no trigger source at all" configuration error (config check + online validator, added 2026.07.25): a resident-driven setup **has** a trigger source and must not be flagged.

**Rule:** Bug Pattern AL's rule, restated with its first recurrence: `bas` is written by the opening handler **and** the resident-leaving handler — any future source that writes `bas='opn'` must be added to `is_opening_scheduled` (pinned by `tests/test_opening_schedule_gate.py`) *and* to the scheduling config checks.

---

### Bug Pattern AP: Manual moves swallowed by suppression windows keyed on non-driving activity (Issue #614)

**Symptom:** A manual cover move made shortly after *any* helper write — or while any run of the automation is still executing — is never recorded: `man` stays `0`, `ts.man` unchanged, and the next trigger (shading execution, closing, contact event) drives straight over the position the user set by hand. Because `t_manual_position` carries `for: 60s` and the position then stays stable, the trigger never re-fires — the move is lost for good.

**Cause:** The manual-detection branch had two suppressions that both keyed on the wrong signal:

1. The settle window `now > helper_json.t + drive_time + 60` counted from **every** helper write — but `t` is stamped by pure state syncs too (window/resident updates, shading pending arming, base-only updates). Each such write opened a ~150 s blind window although nothing moved, so there was nothing to suppress.
2. `this.attributes.current == 0` dropped manual events while **any** run was executing. With `mode: queued` and long in-run waits (fixed+random drive delay up to 10 minutes, contact settle delay, midnight-reset sleep) this window was large — and a hygiene-only run does not move the cover either.

**Fix:** Distinguish "last write" from "last drive". The top-level helper
field `d` is stamped by `helper_update` only after `apply_transition` projects
a real position/relevant-tilt delta, passes the live pause/ownership check and
sets `drive_dispatched` for a built-in movement or the explicitly configured
custom-only movement pipeline. The same signal owns the automatic `man: 0` clear
(Invariant 7). The settle window keys off `d` (`helper_ts_drive`); the
`current == 0` condition is removed entirely: under `mode: queued` a manual
event always executes *after* the concurrent run's helper write, so a run that
drove suppresses via the drive-scoped window, and a run that did not drive must
not suppress at all. `t` keeps its stamp-on-every-write semantic.

**Safety direction preserved:** CCA still never fights its own drive — a queued
manual event that fired before a dispatch but executes after it lands inside
the fresh `d` window and is suppressed, which is correct: the automation's
movement physically overrode that position. A blocked or tolerance-no-op plan
does not create such a window.

**Consequence for the helper length:** the compact JSON grows to a worst-case 218 chars, so the minimum-length config check was raised 210 → 225 (recommended length stays 254). `tests/test_manual_detection_drive_window.py` pins the worst-case length against the configured minimum.

**Rule:** A suppression that exists to hide CCA's *own movements* must key off
actual dispatch (`drive_dispatched` / `d`, including the explicitly configured
custom-only movement pipeline), never plan permission
(`drive_plan.run`), write activity (`t`) or run activity
(`this.attributes.current`) — bookkeeping, blocked plans and idle-waiting runs
cannot have caused a position change.

---

### Bug Pattern AQ: A queued run's stale helper snapshot resurrects cleared state — endless shading-end loop (Issue #641)

**Symptom:** After a shading end the automation re-triggers every one to two minutes forever, each cycle moving the cover by ~2 % (the position delta between the open tilt and the shading tilt on that cover). Traces show pairs: a `t_shading_end_execution` run that drives to open and writes a clean helper, and a `t_shading_tilt_*` run that fires on the *same* helper edge, tilts into the shading angle ~70 s later, and then writes `shd: 1, pnd: 'end'` with a `ts.due`/`ts.arm` from long ago back into the helper. That write is a fresh `shd` 0→1 edge with an expired due — both triggers fire again, and the loop sustains itself.

**Cause:** Automation-level `variables:` — including `helper_json` and everything derived from it — are rendered at **trigger** time, but under `mode: queued` a run may only *execute* minutes later (queued behind a driving run; then waiting out its own `tilt_delay`/drive delay). `helper_update` merged `update_values` into that trigger-time snapshot, so every field the branch did not explicitly set was written back from a stale world. Any branch with a small `update_values` could resurrect cleared state this way — the #641 genesis was a **manual-detection** run (writes only `man`/`ts.man`) queued behind the shading-end execution: its write resurrected the just-cleared `pnd: 'end'`, and from then on each cycle's tilt run (triggered by the resurrection's `shd` 0→1 edge, `update_values` only `{man: 0}`) kept the loop alive. The execution templates compare `now() >= ts.due`, so a resurrected past due fires immediately (Bug Pattern AK's trigger mechanics, weaponized).

**Fix (two layers):**

1. **`helper_update` re-reads the helper live at write time.** `current` is the parsed live `states(cover_status_helper)` when it is valid v6 JSON, and only falls back to the `helper_json` snapshot when the live value is invalid or pre-migration. "Omitted keys are preserved" now means preserved from the *live* truth, not from the run's trigger-time view — a delayed run can no longer undo intervening writes. Same design family as the 2026.07.25 "actuation-point checks are live reads" decision (pause/hand-over): the persistence point gets the live re-read the actuation points already had. Explicit keys in `update_values` still win unconditionally, and the `ts.shd` guard now compares against the live `shd`, which is strictly more correct (a redundant `shd` write no longer stamps).
2. **The shading-tilt and alternate-shading-position drive gates check the live `shd` flag** (`states(cover_status_helper) | regex_search('"shd"\s*:\s*1\s*[,}]')`, Pattern-K-guarded, AF-guarded on `cover_status_helper != []`). A queued tilt run that executes after the shading ended consumes its trigger as a no-op instead of tilting into the shading angle. Branch *conditions* keep using the frozen variables (dispatch layer); the live read sits in `will_drive` (decision layer) because the staleness already exists when `will_drive` renders — unlike the pause case, where the flip happens later, during the in-run delay.

**Former residual, eliminated:** normal branches no longer copy a plan-time
`helper_json.man` into `update_values`. `helper_update` preserves the live value
for a non-dispatching run and centrally clears it only for a real dispatch, so
a queued stale write cannot resurrect or erase a newer manual intervention.

**Rule:** A run may act on its trigger-time view, but it must never *persist* that view — every field a branch does not explicitly set has to come from the helper as it is at write time. And any branch whose drive is only meaningful while a helper flag holds (`shd` for the shading-tilt/depth adjustments) must re-check that flag live in `will_drive`: under `mode: queued`, "the trigger fired" only proves the flag held *then*. Tests: `tests/test_helper_update_live_reread.py`.

---

### Bug Pattern AR: Already-open shortcut swallows the shading re-arm at opening time (Issue #651)

**Symptom:** Independent-temperature shading (`shading_temp_comparison_independent`, forecast above `shading_independent_temp`) is supposed to put the cover into the shading position right at the morning opening. It works for every cover — except one the user opened **by hand before the opening time** (cover then rests at the open position, `man: 1`). That cover stays open all morning; shading only starts hours later when a regular shading trigger (temp/brightness crossing, azimuth) happens to re-fire. No `ignore_shading_after_manual` is configured, so the manual override is *not* the blocker.

**Cause:** A chain of three individually-correct behaviors. (1) `t_shading_start_pending_7` fires once, one hour before the earliest opening time, and arms the start pending with `ts.due` deferred to the window start (Bug Patterns L/S). (2) The "Manual: opened" detection branch clears `pnd`/`ts.due`/`ts.arm` (by design — the #555 answer is that the opening handler re-arms). (3) At the opening time, the opening handler's sub-branch order was: "Already in open position - only update base state" **before** "Opening: Shading warranted, arm pending" (#555). The manually-opened cover is at the open position with `bas: 'opn'` (set by the manual detection), so the already-open shortcut consumed the run with a base-only update — the #555 re-arm branch was never reached. `pending_7` never fires again that day, so the miss is permanent for the morning. The #555 scenario (manual open + close) escaped this because the cover ended *below* the open position, so the shortcut did not match.

**Fix:** Move "Opening: Shading warranted, arm pending" **above** "Already in open position" in the opening handler's `choose:`. The arm branch's own conditions (`shading_start_warranted`, window/lockout/once guards, no active shading or pending) already scope it precisely; it is mutually exclusive with the shading-detected and pending-defer branches (`not helper_state_shade` / `not helper_state_pending_start`), so only the already-open overlap changes. When shading is not warranted, the already-open shortcut behaves exactly as before (#495 ts.opn preservation untouched).

**Current prevention:** Invariant 15 now preserves the pending across manual detection, so the exact manual-open chain above no longer destroys it. The branch order remains required for other legitimate no-pending states and as a regression guard for the original handoff.

**Rule:** The Invariant-1 spirit applies to branch *ordering* too: a position-based shortcut ("already there, nothing to do") must never sit in front of a position-independent priority decision (shading handoff). When adding an early-exit sub-branch, check every later sub-branch for a scenario in which the shortcut's position check is true but the later branch still has work to do. Test: `TestIssue651AlreadyOpenMustNotSwallowShadingArm` in `tests/test_documented_bug_patterns.py`.

---

### Bug Pattern AS: Override reset clears the only shading execution edge (Issue #655)

**Symptom:** Sun shading was active, the cover was moved by hand, and the manual override
was later cleared by moving the cover to its configured reset position. The reset is visible
in the logbook, but the cover stays at the reset position instead of returning to shading.
The same gap applies to fixed-time and timeout resets.

**Cause:** Manual detection coupled the physical intervention to the autonomous reducer: it
cleared `shd`, `pnd`, `ts.due` and `ts.arm`, while opening/closing/shading entry gates could
also reject the entire state transition when manual blocked its movement. Force conditions
had similar early gates. The helper therefore described where the user had moved the cover,
not where CCA would currently want it. When the blocker ended, there was no current intent to
apply and no new environmental false → true edge to rebuild it.

**Fix:** Manual detection now writes only `man`/`ts.man`. All scheduled, shading, window and
resident transitions continue updating the helper while movement is suppressed. A matured
shading start commits `shd: 1` without moving; a matured end clears it the same way.
Releasing manual reconciles the current `effective_state` immediately through
`state_targets`. Configured resident transitions, Force enable/switch, Force disable recovery
and Force-Pause resume are ownership-changing events: they may replace an older manual intent,
but still clear `man` only after an actual dispatch. The ventilation condition remains a real
effect gate, including for full-window lockout; when false it blocks the proactive drive but
not the persisted `win: 'opn'`/`lock` intent or the protection against later lowering. A
permitted lockout remains the safety exception that may overrule manual and resident intent.

This replaces #447's destructive implementation while making its protection
explicitly configurable. Physical classification establishes only the override
and no longer rewrites `bas` or clears `shd`/`pnd`. While `man == 1`, the
`ignore_shading_after_manual` option is the single policy decision: selected
means every shading start/end movement is held while the background state keeps
progressing; not selected means shading may take control and an actual dispatch
clears the override. Intent age must not create a second, hidden Manual policy.
Neither a blocked plan nor a tolerance no-op stamps `d`; only dispatched
reconciliation does.

**Rule:** Blockers belong to the effect layer. Never use them to reject or erase a reducer
transition; persist the desired state, suppress only `drive_plan.run`, then reconcile the
current state when the blocker is released (Invariant 15). Tests:
`TestPatternASBlockedEffectsKeepStateCurrent` in
`tests/test_documented_bug_patterns.py` and the paired manual/force parity scenarios.

### Bug Pattern AT: A vent-hold branch demands an *explicit* "opened reads closed" while the rest of the system reads invalid as "off" (Issue #650)

**Symptom:** The window is tilted, the cover rests at the ventilation position. The
"ultimate" evening closing trigger (latest closing time) fires and the cover **closes
completely** — the ventilation is canceled although the tilted contact is alive and `on`.
The trace shows the closing handler falling through to the "Normal closing" default; the
*opened* contact reads `unavailable`/`unknown` at that moment (battery handles/contacts
that hubs mark unavailable after hours without an event, or template helpers built on
such handles — the same device class as Bug Pattern AN / #622; the #650 reporter's
Siegenia handle helper read `unknown`, confirmed by the follow-up run's logbook dump:
`Effective: vnt`, position 0 %, `opn=unknown tlt=on`). The identical hole existed in
"Ventilation after shading ends".

**Cause:** The AN fix (#622) deliberately lets these runs pass the stateless-contact gate
on the premise that *"an invalid contact reads as 'off' in every handler"* — with
`win == 'tlt'` the invalid opened read agrees with the last known truth. But two branches
still contradicted that premise: the closing handler's "Window tilted. No lockout. Move to
ventilation position instead of closing" and the shading-end "Ventilation after shading
ends" gated on `window_opened_clear` (opened must read an **explicit** `off`/`false`), not
on `not window_opened_now`. With the opened contact invalid the vent-hold branch was
skipped and execution fell through to a branch that drives **past** the tilted window —
strictly worse than the reading the guard distrusted: the cascade (`effective_state`,
`recovered_state`, `shading_end_state`, contact handler, resident handlers, force
recovery — all `not window_opened_now`) says `vnt` in exactly this situation.

**Fix:** Both branches gate on `not window_opened_now` (2026.08.13), the now-unused
`window_opened_clear` variable was removed. Invariant 5's canonical form ("opened contact
not *active*") was already the relaxed check.

**Rule:** A guard on a branch must be judged against its **fall-through**, not in
isolation: being extra-conservative about a sensor reading is wrong when the conditions
below the branch drive to a *more* dangerous target on the same reading. And AN's premise
is binding — any handler that interprets a window contact must read an invalid contact as
"off" (`not window_opened_now` / `not window_tilted_now`), so all consumers stay
consistent with the gate that decided to let the run through. Tests:
`TestPatternATVentHoldSurvivesInvalidOpenedContact` in
`tests/test_documented_bug_patterns.py`.

---

### Bug Pattern AU: Manual reset actuates a stale cached base (Issue #655 follow-up)

**Symptom:** A cover is opened manually before or during the daytime. When the Manual
Override timeout expires, the reset closes it again even though the scheduled target is
open. The logbook says `manual override reset, back to: closed`.

**Cause:** Invariant 15 correctly stopped manual detection from deriving `bas` from the
physical position. That exposed a latent reset assumption: the numbered reset branch
projected `effective_state` directly from the cached helper. If a scheduled opening run
had been missed, gated or refused before persisting its base transition, `bas` could still
be yesterday's `cls`; releasing Manual Override then actuated that stale value. The reset
itself is the first reliable reconciliation edge, so merely waiting for another opening
trigger can strand the wrong target for the whole day.

**Fix:** `manual_reset_event` claims every live timeout, fixed-time and position reset in
the pre-dispatch recovery reducer and makes that run catch up independently of the user's
restart/outage recovery opt-in. The reducer re-derives `recovered_base` from the current
schedule with the same once-per-day, environment, calendar and additional-condition gates,
then clears `man`, runs the configured reset action and reconciles `recovered_state`.
Forecast and calendar load gates explicitly include this entry path.

**The inverse is not this bug (#668):** if a user closes a cover manually while the
currently valid automatic target is still `opn`, an explicit timeout reset opens it again.
That is the configured hand-back, not a stale-base failure: the reset has ended Manual
Override and the opening schedule still owns the target. Keeping that manual close requires
a longer timeout or no timed reset. Do not special-case the physical direction of the manual
move; doing so would reintroduce the coupling this fix removes and would break the original
#655 requirement to return to a still-current shading/opening target after reset.

**Rule:** A blocker-release path must not assume its cached background target is current
when the mechanisms that maintain that target can lose or refuse one-shot events. Make the
release an explicit reconciliation edge and route it through the existing schedule-aware
reducer, including every upstream data-load gate that reducer consumes. Tests:
`TestManualOverrideParity::test_live_timeout_reconstructs_a_missed_daytime_opening`,
`TestOverrideExpired::test_a_live_reset_is_claimed_by_the_schedule_aware_reducer`, and the
manual-reset forecast/calendar gate tests in `TestRecoveryTriggers`.
### Bug Pattern AV: `bas` has no writer back to 'opn' when Morning Opening is unchecked — the evening close latches forever (Issue #673)

**Symptom:** A config with **Evening Closing but no Morning Opening** (`auto_down_enabled`
set, `auto_up_enabled` not set — the user opens by hand every morning; time fields or
another schedule source configured). The **mirror config** (Morning Opening set, Evening
Closing unchecked — closing by hand) latches `bas: 'opn'` the same way: after a manual
evening close the next reconciliation **reopens the cover in the middle of the night**. After the first automatic evening close the cover
starts driving **back to the close position in the middle of the day**: after every
manual-override expiry (`t_reset_timeout` etc.), after a sun-shading end, on a recovery
run. The helper shows `bas: 'cls'` around the clock, the status card is stuck on "Night
Mode". With shading active the bug is masked (SHADING outranks BASE=CLS — the cover moves
to the shading position anyway) and reappears the day shading is disabled.

**Cause:** `bas: 'opn'` had exactly two writers — the opening branch and the recovery's
caught-up opening — and **both were gated on `is_up_enabled`** (plus the resident-leaving
handler, which only re-writes an existing `'opn'`). `bas: 'cls'` only needs
`is_down_enabled`. So in this config `bas` was a one-way street: after the first evening
close nothing could ever expire the `'cls'`, and `effective_state` fell through to
BASE=CLS all day. Latent for a long time — it only became visible when the #655/#657
rework (2026.08.02) made blockers-release reconciliation actually *drive*
`effective_state` (the override reset used to write `man: 0` without a movement, and the
position-based reset re-derived `bas` from the physical position; both repair paths were
replaced by cascade reconciliation, which faithfully replayed the stale `'cls'`).

**Fix:** `is_up_enabled` is an **effect gate, not an existence gate** (Invariant 15
applied to the feature switch): the opening-time triggers exist whenever any schedule
source is configured, so the base transition to `'opn'` must persist even with Morning
Opening unchecked — only the opening *movement* stays with the feature.

- Live: `is_up_enabled` removed from the "Check for opening" entry conditions; added to
  the "Normal opening" `will_drive` instead. All other sub-branch drives keep their own
  ownership (shading catch-up → shading gates, full-window reconciliation → lockout
  safety).
- Recovery: the `recovered_base` daytime clause drops `is_up_enabled`; the new
  `caught_up_opening_hold` (`caught_up_opening and recovered_state == 'opn' and not
  is_up_enabled and live_force == 'non'`) withholds exactly the opening-owned drive.
  Overlay targets (`lock`/`vnt`/`shd`/`cls`) and a live force-open keep their authority.
- `is_opening_scheduled` is deliberately **unchanged**: the sync writer never drives, so
  it is not a source of "real open intent" — the VENT floor keeps applying (#553/AL/AO
  preserved). This is the documented exception to the AL/AO rule "every new `bas='opn'`
  writer joins `is_opening_scheduled`": that rule is about writers *whose flip an
  automation will actuate*.
- **Mirror (closing side, 2026.08.23 V2):** `is_down_enabled` moves from the closing
  entry into the two closing-owned drives (normal closing AND the tilted-ventilation
  leaf — C-B is the closing event's own floor, unlike the opening side where `vnt` is
  contact-owned and recovery reconciles it as R3). `recovered_base` flips on the phases
  alone. Crucially, the closing side had an **implicit invariant the opening side never
  had**: `bas == 'cls'` used to imply "a closing automation exists", and four drive
  consumers were built on it ungated. The mirror therefore ships WITH the ownership
  layer: `is_closing_scheduled` (trigger_variables, mirror of the driving t_close
  sources) + `closing_target_owned` (action scope; adds the live resident privacy
  ownership) gate every automatic drive toward the close position — the recovery
  (`closing_ownership_hold`, covering flips, repositions and opted-in manual resets),
  the window-closed return (`is_closing_scheduled or resident_blocks_open or
  in_ventilate_position` — undoing a real ventilation hold stays allowed), the
  partial-ventilation pull-down clause (`current_above_ventilate and effective_state ==
  'cls'`), the shading-end move, the force-disable return and the force-pause resume.
  A live force-close keeps its authority at every consumer. The `vnt` floor of a
  caught-up closing is held via the third clause of `caught_up_closing_hold`.

**Rule:** Every schedule-derived helper field needs a writer for **both** directions of
its transition under every feature-switch combination that leaves any of its triggers
armed — a feature switch may suppress the movement, never the state progress. And the
moment a state value can exist without its owning automation, every drive consumer of
that value needs an explicit ownership gate (`is_opening_scheduled` /
`closing_target_owned`) — an implicit "this value implies the feature" invariant does
not survive new writers. When a
state field can only be entered but not left in some configuration, every consumer of the
cascade inherits the stale value sooner or later. Tests:
`TestIssue673MorningOpeningUnchecked` (paired live/recovery) in
`tests/test_recovery_live_parity.py`, `TestCaughtUpOpeningHold` in
`tests/test_restart_recovery.py`.

---

### Bug Pattern AW: The recovery drives into a shading whose end it just armed (Issue #674)

**Symptom:** An instance take-over (`instance_active` switched on) or a restart catch-up
runs while the helper still says `shd: 1` but the shading **end** conditions already hold
(sun past the end azimuth, brightness dropped, …). The recovery correctly arms the end
pending (`pnd: 'end'`, due after one `shading_waitingtime_end`) — and **simultaneously
drives the cover to the shading position**, because `recovered_state` is `'shd'`. One
waiting period later the shading end moves it back. User-visible as "I turned the
automation's switch on and the cover drove to its *old* position": a fully open cover
dips to the shading depth for a few minutes for no reason.

**Cause:** `recovered_pending` re-evaluates the shading ("re-evaluated, not replayed",
recovery.md) and the shading-end *execution* owns the eventual movement — but nothing
connected the freshly armed end pending to the recovery's own drive gate. The start side
had exactly this link (`defer_to_shading`, #555: don't open first when a start pending
will shade a moment later); the end side did not.

**Fix:** `defer_to_shading_end` (`recovered_pending == 'end' and recovered_state ==
'shd' and live_force == 'non'`) joins `recovery_allowed`: the helper write (shd kept,
end pending armed) still happens, only the movement is withheld and left to the shading
end execution — which then reconciles from wherever the cover actually stands (usually a
no-op via the apply-transition tolerance). A live force-shade keeps its own authority
(its `'shd'` target has an owner). Accepted residual: if the end conditions un-cross
before the due time (a transient dip at exactly the recovery moment), the end aborts and
the cover stays un-shaded while `shd` reads 1 — the same "not warranted *now*" trade the
environment-flip and pending re-evaluation already make (recovery-parity.md R5).

**Rule:** When the recovery arms a pending that will move the cover shortly, its own
drive toward the *same* flow's target must defer to that pending's execution — in both
directions (start: `defer_to_shading`; end: `defer_to_shading_end`). A recovery movement
that the just-armed pending will revert is a replay, not a reconciliation. Tests:
`TestRecoveryDrive` (defer_to_shading_end cases) in `tests/test_restart_recovery.py`.

---

### Bug Pattern AX: Per-step dead-band swallows manual moves on covers that report intermediate positions (forum report)

**Symptom:** A genuine manual movement (e.g. full open by wall switch at 06:24) is never
recorded: `man` stays `0`, `ts.man` unchanged, no helper write at all although
`this.last_triggered` proves the `t_manual_position` run fired (position stable + 60 s
later, 06:25:45). The next automatic event — in the report, the "window closed → return
to background state" contact branch — then drives straight over the hand-set position.
Affects only covers whose integration reports **several position updates during one
travel** (Zigbee/Shelly/KNX-style live feedback); single-report covers are fine.

**Cause:** Bug Pattern Q's drift dead-band compares `trigger.from_state` against
`trigger.to_state` — but with `for: 60` on an attribute trigger, every intermediate
report re-arms the timer with a fresh from/to pair, so at fire time `from_state` is the
**penultimate report of the travel**, not the position before the movement. The measured
"delta" is only the final reporting step (e.g. 97 → 100 = 3), which on granular covers
is ≤ `position_tolerance` — the whole 0 → 100 hand movement classifies as drift. All
other branch-9 entry conditions provably pass (settle window keyed on `d`, Bug Pattern
AP), so the run falls through to the terminal "No operational branch matched" stop with
no helper write — silently, every time; the `for: 60` never re-fires on the stable
position (same loss mode as AP).

**Fix:** The per-step dead-band stays (it is Q's protection), but each cover-attribute
source accepts the event alternatively when `trigger.from_state.state in ['opening',
'closing']` — a from_state captured while the cover was physically travelling proves a
real motor movement, which outside the `d` settle window is by definition not CCA's own
drive and never idle drift (drift reports arrive with the cover idle, state
`open`/`closed`). No schema change, no new suppression.

**Residuals (accepted, documented):**
- A cover that reports granular positions but **never** exposes `opening`/`closing`
  states, and the pathological ordering "state flips back to `open` *before* the final
  position refinement", both keep the blind spot — workaround: `position_tolerance: 0`
  (Q's note) at the cost of drift sensitivity.
- The `custom_sensor` source is unchanged: a sensor has no motion state, and a
  last-changed/last-updated burst heuristic false-positives on periodically recomputing
  template sensors and attribute-chatty entities.
- If `drive_time` underestimates the real travel time, CCA's own drive can already
  escape the `d` settle window today; the movement-state disjunct widens that existing
  exposure from single-report to granular covers. `drive_time` must cover the real
  travel time — pre-existing input contract, not new.

**Rule:** The dead-band measures one *reporting step*, never the *movement* — any
condition that must classify a movement needs a movement-scoped signal (motion state,
`d` window), not a per-event delta. Tests: `tests/test_manual_detection_movement.py`.

---
### Bug Pattern AY: The opening handler hands the opening over to a shading execution the user has gated off (trace report, 2026-09-29)

**Symptom:** On the first warm forecast day after the user switched their seasonal
shading off (`auto_shading_start_condition` = an `input_boolean` that is `off`), no cover
in the house opened in the morning. Helper at 08:37: `bas=opn`, `shd=0`, `pnd=beg`,
`ts.arm` = exactly the opening time, `ts.opn` re-stamped by every later opening trigger,
cover at 0 %. The execution trigger logged `blocked by=auto_shading_start_condition;
elapsed=4860s/7200s` every 300 s, and at `ts.arm + shading_start_max_duration` the retry
routine aborted with a pending clear and **no movement**. No opening trigger fires again
that day, so the cover stayed closed until the evening close.

**Cause:** Two independently correct pieces. (1) `shading_start_warranted` deliberately
includes the independent-temperature path — with forecast 26.9 °C ≥ threshold 26 °C the
shading is "warranted" from dawn on regardless of azimuth (106°, window 245–360°) and
brightness (2 600 lx vs. 45 000 lx). (2) The opening handler's two handoff branches
("Opening: Shading warranted, arm pending" #555 and "Opening skipped: Shading start
pending" #514) gate on `shading_start_warranted`, which claims to "mirror the execution
gate" — but the execution gate is `condition: !input auto_shading_start_condition`
**and** the warranted variable. The user condition can only be evaluated as a YAML
condition, never inside a template variable, so the mirror silently left it out. The
handoff therefore consumed the opening obligation and passed it to a flow whose only
outcomes while the condition is false are retry and abort; the abort path (Bug Pattern S
already documented that a condition false through the whole window ends there) cleared
the pending without reconciling the cover. The handbook names exactly this use for the
condition ("temporarily disable", "only in the summer season").

**Fix (two layers, same commit):**
1. Both handoff branches evaluate the user's condition through the shared
   `*auto_shading_start_condition_check` anchor (definition moved to the arm branch, the
   first consumer in document order; the execution uses the alias). With the condition
   false the run falls through to "Normal opening", which drives the cover open and
   clears `pnd`/`ts.due`/`ts.arm` — the same fall-through #514 uses for a stale pending.
2. Safety net for every other abort (conditions no longer met, recovery-armed pending,
   a condition that flips false mid-window): the abort `default:` of `&shading_start_retry`
   reconciles the open target behind the normal-opening entry **and** drive gates
   (`effective_state == 'opn'`, `not in_open_position`, `is_up_enabled`, `base_gates.opening.*`,
   `resident_flags.allow_open`, `force_allows_open`, `not is_paused`). Invariant 15: a
   pending is a blocker that may hold the opening back; releasing it reconciles the
   current `effective_state`. Any other target (`vnt`, `shd`, `lock`, `cls`) stands down —
   its owning flow positioned the cover.

**Accepted trade:** a user who used the start condition as a *time-of-day* gate
("shade only after 09:00") no longer gets the opening held back for that window — the
cover opens, and the shading needs a later pending trigger. That was never the documented
purpose of the condition, and a cover stuck closed all day is the worse failure. The
recovery's `recovered_pending` still cannot read the user condition (template context);
a restart with the condition off arms a pending that now ends in the reconciling abort
after `shading_start_max_duration` instead of a permanently closed cover.

**Rule:** a variable that claims to mirror a gate containing a user `!input` condition
mirrors it only where the branch **also** evaluates that condition as a YAML condition.
Every handoff that consumes an obligation (open, close, lockout) must be able to prove
the receiving flow can deliver it under the same user conditions — otherwise it must not
consume it (same shape as Bug Pattern AG, where the receiving flow was the lockout-store).
Tests: `tests/test_documented_bug_patterns.py::TestPatternAYShadingGateOffMustNotHoldTheOpening`,
`::TestPatternAYAbortReconcilesTheOpening`.

---

### Bug Pattern AZ: The opening condition gated the whole opening event — a refused `auto_up_condition` latched the evening `cls` all day (Issue #698)

**Symptom:** Morning Opening enabled plus an **Additional Condition For Opening** that is
false on most days (the FAQ's vacation pattern: only open while `input_boolean.vacation_mode`
is `on`). On a normal day the user opens the cover by hand; every later reconciliation that
reads `bas` — a sun-shading end, an opted-in Manual Override reset, a force disable, a
restart catch-up — drives the cover **back to the close position**. The exact #673 (Bug
Pattern AV) failure shape, reached through the condition instead of the feature switch.

**Cause:** `&auto_up_condition_check` sat in the top-level `conditions:` of "Check for
opening" (and, since V6, in the recovery's opening flip), so a refused condition blocked
**every** sub-branch — including "Already in open position - only update base state" and
the shading-pending arming — although the branch's own comment already declared the base
flip as state progress that must not depend on the opening drive, and the FAQ had promised
since 2026.08.22 that "the per-action conditions only suppress that one movement — the
background state tracking stays intact". `bas: 'cls'` therefore had no writer back to
`'opn'` while the condition was false: Invariant 15 (blockers suppress effects, never state
progress) was violated for exactly this blocker.

**Fix:** `auto_up_condition` is an **effect gate on the open target**, the same class as
`is_up_enabled` (AV) — but evaluated *at drive time* wherever the open position is the
destination, because unlike the feature switch it cannot join `is_opening_scheduled` (a
`!input` condition is not expressible in `trigger_variables`, Invariant 10):

- Live opening: the node leaves the entry conditions; "Normal opening" evaluates it once
  (`up_condition_ok`, an `if:` at the top of the sub-branch) and its `will_drive` consumes
  it next to `is_up_enabled`. The shading-detected drive and the full-window lockout
  reconciliation keep their own ownership, exactly as in AV.
- Recovery: the anchored node is evaluated once **before** the flip (`recovered_up_ok`);
  the opening flip carries no `!input` condition any more; `recovery_up_condition_hold`
  (`recovered_state == 'opn' and not recovered_up_ok and live_force == 'non'`) withholds
  every `opn` drive — flip **and** reposition. The V6 real-world report ("blocked all
  morning, a restart flipped `bas` and the cover opened") is covered by the hold, not by
  refusing the flip: a restart at noon with the condition still refused keeps the cover
  where it is, and a live force-open keeps its authority.
- Reconciliations toward `opn` outside the opening branch: the shading-end move gains an
  "opening target allowed" branch in its target-condition `choose`; the window-closed
  return gains `return_condition_ok`; the shading-start abort reconciliation (Bug Pattern AY)
  gains `abort_up_condition_ok`. Manual Override reset, force disable and force pause
  already evaluated the condition through `target_condition_gate`.
- **Closing mirror (same release):** `auto_down_condition` gets the identical treatment —
  out of the "Check for closing cover" entry and the closing flip, evaluated once per path
  (`down_condition_ok` / `recovered_down_ok`), consumed by the two closing-owned drives, the
  vnt clause of `caught_up_closing_hold`, `recovery_down_condition_hold`, the shading-end
  close target, the window-closed close return, both resident chains (`leave_condition_ok`,
  `arrive_condition_ok` — the privacy close is a closing movement, gated like its
  `is_down_enabled` switch) and the partial-ventilation pull-down clause toward an owned
  closing. Two more sites than the opening side, same pattern — see design-decisions.md.

**Accepted consequence** (changelog): with the condition refused and the cover left closed,
the day state reads `'opn'`, so a sun-shading start raises the closed cover to the shading
position (shading-owned, gated by `auto_shading_start_condition`) and the shading end then
leaves it there because the open drive is held. Previously the shading was only stored for
the future. "No movement at all during vacation" is `auto_shading_start_condition` on the
same entity, or Force Close.

**Rule:** A per-action additional condition is the user's veto on *that movement*. It
gates the drive at its point of use — and every reconciliation whose destination is that
movement's target — never the state transition, and never the entry of the branch that
carries the transition. Tests: `TestIssue698OpeningConditionRefused` (paired
live/recovery) and `TestClosedEntryStructure` in `tests/test_recovery_live_parity.py`,
`test_the_opening_condition_is_evaluated_before_the_flip_and_holds_the_drive` in
`tests/test_restart_recovery.py`, the shading-end verdict test in
`tests/test_shading_end_priority.py`.

---

### Bug Pattern BA: Force-pause resume actuates the ownerless 'opn' resting state (Issue #695)

**Symptom:** On an instance without an opening automation (Morning Opening unchecked —
the "opens by hand" setup), toggling the Force Pause on and immediately off again pulls
a closed cover all the way up. Trace: `t_force_pause_disabled` → BRANCH (8a) →
`resume_state = 'opn'` → drive to the open position.

**Cause:** The AV rule half-applied. `effective_state` returns `'opn'` for `bas ==
'opn'` regardless of `is_opening_scheduled` (the flag only gates the VENT floor — #553),
and since #673 the opening-time sync writer flips `bas` to `'opn'` daily even with
Morning Opening unchecked. The #673 mirror added the closing-side ownership gate
(`closing_target_owned`) to every automatic drive toward the close position — but the
opening side got ownership gates only in the recovery reducer (`caught_up_opening_hold`,
`manual_reset_recovery_hold`). The three reconcilers that map `effective_state`/
`recovery_target` onto a drive — force-pause resume (8a), force-disable return (8) and
the BRANCH-10 reset safety net — drove an `'opn'` target with no owning automation.

**Fix:** Mirror of the closing-side clause at all three sites: the `'opn'` target
actuates only when `is_opening_scheduled` or a live force-open owns it
(`helper_state_force == 'opn'` in 8a/10 — `effective_state` maps `frc` first, so the
force keeps its authority; in branch 8 the Last-Wins path already handles a live force).
The force-disable return additionally lets `shading_ended_during_force` through: a
shading end swallowed during the force keeps the shading's own restore-to-open
authority, exactly like the (deliberately ungated) `'opn'` restore of the normal
shading-end branch. State progress is untouched — the branches still run, still write
the helper, only the movement is withheld (Invariant 15).

**Deliberately NOT gated:** the shading-end `'opn'` restore and the window-closed
return-to-open — those drives are owned by the automation that displaced the cover
(shading / ventilation), not by the opening schedule.

**Rule:** AV's rule, opening-side recurrence: the moment a state value can exist without
its owning automation, EVERY drive consumer of that value needs an explicit ownership
gate — auditing only the sites the original issue mentioned leaves the mirror sites to
recur one by one. When adding such a gate, list every consumer of the target value and
classify each as schedule-owned (gate) or displacer-owned (leave). Tests:
`TestOpeningOwnershipGates` in `tests/test_blueprint_logic.py`.

**Follow-up (BB, #713):** the recovery reducer itself was the fourth consumer — its
ownership gates covered the flip and the reset, not the plain re-position to an unchanged
`bas == 'opn'`. `opening_ownership_hold` now guards every recovery drive.

---

### Bug Pattern BB: A condition-only shading sensor's nightly `unavailable → off` runs an outage catch-up every sunrise (Issue #713)

**Symptom:** A 🧩 Custom Condition Sensor built on PV production is `unavailable` all
night and reports `off` once production starts. Every morning, ~30 s after that change,
the covers that are still closed from the evening open — no sun shading was active, and
the configured end waiting time plays no part. Several instances sharing the sensor move
at once. (No trace was available; the report gave the sensor, the timing and the
movement.)

**Cause (two halves):**

1. The custom condition sensor carried a `t_recovery` trigger like the other condition-only
   sources ("every entity CCA reads gets one"). But it is a *pure shading-condition* source:
   it never blocks a run, so nothing was swallowed while it was unavailable — and both of
   its own triggers (`t_shading_start_pending_8`, `t_shading_end_pending_8`) carry the
   `not in invalid_states` guard, so the return edge itself re-evaluates the shading (the
   end edge after `for: shading_waitingtime_end`, #696, and behind the global `shd == 1`
   gate). The recovery run that started 30 s later added only what it always adds:
   `recovered_base` from the schedule, the flip gates, a drive to `recovered_state`. The
   sibling shading sensors (shading brightness, temperature 1/2, forecast-temperature
   sensor) never had the trigger. A sensor that is `unavailable` *by design* every night
   turns "an outage ended" into a daily event — so every live/recovery deviation (the `for:`
   windows, an opening condition that flipped since the opening time, R1–R5) and every
   ownerless target in the helper surfaces every morning, on every instance sharing it.
2. The movement itself was the #553/#695 class through a door #695 did not list: the
   recovery reducer's own plain re-position. `caught_up_opening_hold` is scoped to a *flip*
   (`caught_up_opening and not is_up_enabled`), `manual_reset_recovery_hold` to a *reset*; a
   `t_recovery` reaching an instance with `bas == 'opn'` — the init default of a shading-only
   instance, or the #673 state-only sync after the opening time with Morning Opening
   unchecked (the "opens by hand" setup) — and a cover still closed computed
   `recovered_state == 'opn'` and drove it to the open position.
   `closing_ownership_hold` had covered exactly this on the closing side since the #673
   mirror; `test_only_a_caught_up_opening_is_gated` even pinned the re-position as "today's
   semantics" before BA stated the rule.

**Fix:** (1) No `t_recovery` for the custom condition sensor — the comment in the trigger
list names the class, recovery.md the reason. Its return now does what every other change
of the sensor does: `on` fires the start evaluation, `off` runs the end waiting time, and
nothing else. (2) `opening_ownership_hold` = `recovered_state == 'opn' and not
is_opening_scheduled and live_force == 'non'` in the shared `recovery_apply` body, consumed
by `will_drive` and named in `log_extra` — the mirror of `closing_ownership_hold` for every
recovery drive (flip, re-position, opted-in reset). State progress is untouched: `bas` is
still written, only the movement is withheld (Invariant 15); a live force-open and the
overlay targets (`lock`/`vnt`/`shd`/`cls`) keep their own authority.

**Rule:** (1) A `t_recovery` trigger needs a *reason*: the source can block a run (gate
source), or its outage can strand an event no own trigger replays (calendar, resident,
workday, the forecast weather end `_4`), or its state is persisted and would otherwise go
stale (force entities). A sensor whose own triggers already fire on `unavailable → valid`
gets none — and a condition-only input that users point at arbitrary entities must be
assumed to be `unavailable` for hours *by design*. (2) BA's rule, third recurrence: list
EVERY drive consumer of a value that can exist without its owning automation — "the
recovery reducer has ownership gates" was true for two of its three `'opn'` drive paths.

Tests: `TestRecoveryTriggers::test_a_pure_shading_condition_sensor_has_no_recovery_trigger`,
`TestRecoveryTriggers::test_the_custom_sensor_re_evaluates_on_its_own_return_edge`,
`TestOpeningOwnershipHold` (`tests/test_restart_recovery.py`),
`TestIssue713OwnerlessOpenReposition` (`tests/test_recovery_live_parity.py`),
`TestOpeningOwnershipGates::test_the_recovery_gate_gates_the_unowned_opn`
(`tests/test_blueprint_logic.py`).

---

### Bug Pattern BB: The ventilation floor binds by depth only — venetian setups shade below the ventilation angle while the window is tilted (Issue #719)

**Symptom:** Venetian blind: open 100, closed/shading/ventilation all at cover position
0, told apart by the slat angle only (ventilate tilt 30, shading stages 0/16/24/33 —
the setup the `tilt_position_tolerance` description documents). Window tilted, sun
shading starts at stage 2: the slats go to 24, below the ventilation angle, although the
window is tilted. Same at a stage change: shading started at stage 3 (33), the sun sinks
to stage 2 — the floor would allow 30, the slats either stayed at 33 or (pre-#397) went to
24. The reporter's rule: *while the window is tilted, the ventilation angle is the minimum
for the shading angle; when the window closes, the real shading angle returns.*

**Cause:** Bug Pattern AE implemented "VENT is a floor" by cover **depth** only —
`position_comparisons.shading_below_ventilate`. When shading and ventilation share a cover
position the depth floor is `false` by construction, "Start Shading" fired (tilt cover at
or above the shading depth) and applied `shading_tilt_position` verbatim. Branch 3 (the
tilt-stage re-drive) was blocked while tilted (#397) — correct against going *below* the
angle, but it could not bring slats parked *above* the floor down *to* it either.

**Fix:** One action-scope projection, consumed at exactly the two sites that apply the
shading angle while VENT is in charge:

```yaml
vent_tilt_floor_binds: is_ventilation_enabled and not shading_over_ventilation and
                       window_tilted_now and not window_opened_now and
                       force_allows_ventilate and resident_flags.allow_ventilate and
                       is_cover_tilt_enabled_and_possible and
                       shading_tilt_position < ventilate_tilt_position
shading_tilt_target:   ventilate_tilt_position if vent_tilt_floor_binds else shading_tilt_position
```

- "Start Shading" drives `target_tilt: shading_tilt_target` — tilted first, then shading
  starts: slats stop at the ventilation angle, `shd: 1` as before.
- Branch 3's tilted-window block gains the alternative `or vent_tilt_floor_binds`, with
  `target_tilt: shading_tilt_target`: while tilted the stage re-drive may move the slats
  **to** the floor (33 → 30 when the stage drops to 24), never away from it. A stage at or
  above the floor stays frozen while tilted, exactly as before (#397) — driving to 33 while
  `effective_state == 'vnt'` would widen the documented AE divergence (the cascade's vnt
  target carries the ventilation angle; `in_ventilate_position` is exact, #615).
- `state_targets.shd` keeps the raw stage angle, so the window-closed return
  (`return_target == 'shd'`) restores the real shading angle; `in_shading_position` is
  unchanged (the held cover reads as `vnt`, consistent with the cascade).

**Unchanged by design:** `shading_over_ventilation` keeps letting the shading angle win
(the floor flag carries `not shading_over_ventilation`, like the AE branch); a fully open
window is LOCKOUT (Invariant 5); the AE depth floor still handles a shading depth below the
ventilation depth; branch 3b (alternate depth) stays blocked while tilted; the contact
handler's tilt event still moves a shaded cover to the ventilation angle (that *is* the
ventilation position the user configured — the AE semantics "floor, not target" apply to
the shading angle, not to the ventilation event).

**Rule:** "VENT is a floor" has two axes on tilt covers — depth **and** slat angle. A
floor check that compares positions only is dead on every setup whose states differ by
angle alone (the venetian case the tilt-tolerance input exists for). When adding a
position-relation gate, ask what the same relation means on the tilt axis. Tests:
`tests/test_vent_tilt_floor.py`.

---

### Bug Pattern BC: A top-level variable read a sibling declared further down — the manual-reset catch-up was dead for two months (Issue #727)

**Symptom:** HA logs `Template variable warning: 'override_expired' is undefined when
rendering '{{ (manual_reset_event and override_expired) or …'` on every live Manual
Override reset (`t_reset_fixedtime` / `t_reset_timeout` / `t_reset_position`). Less
visible but worse: since CCA 2026.08.23 every such reset ran **hygiene-only** — `man`
was cleared (that hangs off `override_expired` directly, inside the action scope where
it *is* defined), but the base was never re-derived through the recovery reducer (the
exact Bug Pattern AU shape the `manual_reset_event` term exists to prevent) and the
opted-in `auto_recover_after_manual_reset` drive never happened. The trace dump said so
all along: `Manual override reset reconciliation (hygiene only, no catch-up)`.

**Cause:** HA renders a `variables:` mapping **top to bottom**, each template seeing only
the names rendered before it (plus the trigger variables and the trigger context). 637ee67
added `and override_expired` to `recovery_catch_up`, which was declared ~20 lines *above*
`override_expired`. Jinja's `and` short-circuits, so the warning only appeared when
`manual_reset_event` was true — and then `override_expired` was undefined, i.e. falsy. No
test caught it because every per-variable test passes the names it needs explicitly; none
rendered the block in declaration order.

**Fix:** `recovery_catch_up` is declared after `override_expired` (directly before
`helper_state_is_shaded`); nothing in between depends on it. Tests
(`TestPatternBCVariablesAreDeclaredBeforeUse`): a scan of the whole top-level
`variables:` and `trigger_variables:` mappings for forward references, and a render of
`recovery_catch_up` with `StrictUndefined` and only its predecessors in scope.

**Rule:** Inside one `variables:` mapping a template may only read names declared **above**
it. When you add a dependency to an existing variable, check that the dependency is
declared earlier — if not, move the *consumer* down, never the dependency up (its own
dependencies are already satisfied where it is). The HA warning is the only runtime
symptom; a boolean that reads an undefined name simply renders as `False`.

### Bug Pattern BD: The actuation layer trusted a position the cover no longer held — a Force Close fired during the opening travel found "nothing to do" (Issue #726)

**Symptom:** Force Close bound to a rain sensor. Logbook (local time): 08:12:58 sensor
`dry` (force off), 08:21:55 the scheduled opening starts the travel from 12 %, 08:22:19 the
sensor turns `wet` — 24 s into the travel — 08:22:25 the cover reports `open`. The
`t_force_enabled_close` run writes `frc: cls` but moves nothing: helper says "force
closed", cover stands at 100 % until the user closes it by hand.

**Cause:** `drive_required` compared the plan's target (12) against `current_position`, a
top-level variable rendered at trigger time — while the cover was still travelling and
still *reported* the closed position (many motors publish their position only when they
stop). Target 12 vs. reported 12 → "nothing to do" → no drive, no `d`, state written. The
`cover_move_action` tolerance guard and the tilt-alignment guard carry the same
comparison and would have refused the stage as well. Same class as Bug Pattern AQ (act on
live truth at the actuation point), reaching the drive projection instead of the helper
merge — and with the twist that even a live read is stale while the cover moves.

A second, narrower gap sat next to it: the post-delay re-check in `apply_transition` only
re-read the two *ownership* blockers (force pause, instance hand-over — the 2026.07.13 V6
live-reads decision). A force that flipped during a long random drive delay (up to
10 min) was invisible to it, so the stale plan drove first and the force's own run, queued
behind, hit exactly the stale-position case above. Not the reported timeline, but the
same hole one step earlier.

**Fix:** All in the shared `apply_transition` anchor / the stages it calls, so every leaf
branch gets them:

- The anchor's first `variables:` step sets `cover_in_motion` (`states(blind) in
  ['opening', 'closing']`) and re-reads `current_position` / `current_tilt_position` live
  (templates mirror the top-level ones, pinned by a parity test). `drive_required`, the
  `cover_move_action` tolerance guard and the tilt-alignment guard treat a travelling
  cover as away from every position target (`cover_in_motion | default(false) or …`,
  Invariant 14 guard); the cover logbook's "nothing would move" check follows. Tilt-only
  plans are unaffected. Branch *conditions* (dispatch layer) keep the trigger-time
  snapshot — `in_open_position` & co. are unchanged.
- A second condition next to the post-delay pause/hand-over gate compares the four force
  entities live against the planning snapshot (`(states(x) in ['on','true']) ==
  is_forced_*`, AF-guarded on `x != []`). Any change withholds the drive — the force's own
  run owns the new target; the delayed run still persists its state transition (Invariant
  15, same shape as a pause). An unreadable live state counts as unchanged (a dropout is
  not a switch-off — mirror of `force_helper_unreadable`). The cover logbook line names it:
  `no movement [force switched] · …`.

**Not changed, deliberately:** a later run driving over CCA's own in-flight movement is
not "fighting its own drive" (the manual-detection rule of the 2026.07.25 `d` decision) —
it is a newer decision superseding an older one. A run that wants the same target merely
re-sends the command.

**Rule:** The dispatch layer may decide on the trigger-time view; the actuation layer must
not *act* on it. Every quantity that decides whether and what to drive at the actuation
point — ownership (pause, hand-over), the force picture, the cover's position — is read
live there, and a cover in motion has no usable position at all. A new blocker that can
flip during an in-run wait belongs in the post-delay gate, not only in `will_drive`.
Tests: `tests/test_apply_transition_architecture.py::TestPostDelayLiveForceGate`,
`::TestApplyTransitionReReadsThePositionLive`,
`tests/test_cover_logbook.py::TestMessageRendering::test_a_force_switched_during_the_delay_is_named`,
`::TestNothingWouldHaveMoved::test_a_travelling_cover_is_never_already_there`.

---

### Bug Pattern BE: The drive settle window swallowed the user's counter-move — a cover raised by hand right after CCA closed it stayed unmanaged (KNX field report, 2026-11-17)

**Symptom:** CCA closes a cover (`closing 100 → closed 0`). 17 s after arrival the user
raises it by wall button (`open 1 → opening 2 → open 98`); on a second cover the user
stops CCA's close at 10 % and raises it 12 s later (`opening 10 → open 100`). Neither is
recorded: `man` stays `0`, and the next automatic event (window closed after
ventilation) drives both covers straight back down.

**Cause:** Branch 9's settle window `now > d + drive_time + 60` (Bug Pattern AP) drops
*every* position change within ~150 s of a dispatch as CCA's own feedback. The trigger's
`for: 60` fires the final report ~60 s after the user's action, i.e. still inside the
window, and the stable position never re-fires (same loss mode as AP/AX).

**Fix:** The window gate is `outside window or drive_contradicted`. The action-scope
variable `drive_contradicted` (next to `state_targets`) is true only for
`t_manual_position` when **all** of these hold:

- the built-in cover services are in use (`not prevent_flags.default_cover_actions`) —
  with custom-only actions `d` is stamped, but where the user's action sends the cover
  is unknown;
- the trigger's `to_state` was reported **after** the dispatch write
  (`to_state.last_updated > d`) — keeps the #614 queued ordering: a manual event that
  fired before a dispatch but runs after it stays suppressed;
- **no state write since the drive** (`helper_ts_write <= helper_ts_drive`) — the
  projected target `state_targets[effective_state].target` is then the one the drive went
  to;
- the change is a **counter-move**: `|to − target| − |from − target| > margin`, and
  `from` and `to` are on the same side of the target (`(from − target) · (to − target) ≥ 0`).
  A change that crosses the target is an overshoot of CCA's own drive
  (`closing 31 → open 25` for target 30), not a move against it.

`margin = max(position_tolerance, 2)`: a fixed 2 % floor so `position_tolerance: 0` with
KNX end-position jitter (`closed 0 → open 1`) is never a counter-move. The source-group
dead-band / mid-travel disjuncts (Q, AX) still apply after the gate.

**Deliberate scope:**
- Counter-move only, **no stop rule**. "The cover came to rest short of the target" is
  not distinguishable from CCA's own arrival on an actuator that lands a few percent off
  (`closing 40 → open 33` for target 30, opening that ends at 97). `position_tolerance`
  defaults to 0 and nobody had to set it for the settle window before, so a stop rule
  would put those installations under Manual Override after every drive. Both field
  reports end in a move away from the target and need no stop rule. Do not add one
  without a margin well above end-position accuracy, or an opt-in.
- Position only. Tilt keeps the plain window: CCA's own tilt stages move the slats away
  from the final angle and back (tilt-before-position alignment, `tilt_first` reset), so a
  counter-move rule on tilt would classify CCA's own slat travel as manual.
- Default on: this is a detection bug, no new input. A run that cannot prove the target
  (custom-only actions, any write since `d`, reports before `d`, unknown target) falls
  back to the old suppression.

**Residuals (accepted):**
- A cover that is only stopped, or driven on past the target in CCA's own direction,
  inside the window is still swallowed (no stop rule, see above).
- A counter-move reported before the dispatch write (the write follows the tilt stage /
  after-action) or after an unrelated helper write within the window (e.g. a pending
  re-arm) is still swallowed.
- A live contact/resident change whose handler has not written yet
  (≤ `contact_delay_trigger`) can shift `effective_state` for that run.
- A user before-/after-action that moves the cover itself while the built-in services
  are active (e.g. a script that runs back up to turn the slats) can read as a
  counter-move. The template cannot see what a user action does.

**Rule:** A suppression window may only swallow what it is meant to explain. A change that
contradicts the dispatched movement is evidence against "own feedback" and must not be
suppressed by a time window alone. Tests:
`tests/test_manual_detection_drive_window.py::TestCounterMoveInsideDriveWindow`.

---

### Bug Pattern BF: The recovery cleared a stale deferred shading-start pending without the opening it was holding back (Issue #734)

**Symptom:** After a Manual Override reset with `auto_recover_after_manual_reset`
enabled, the cover stays at the manual position (e.g. 81 %) all day. The reset run
logs `opening deferred to shading` (`will_drive: false`, `defer_to_shading`) and arms
`pnd: 'beg'`. The shading start never validates (indoor temperature stays between
`shading_min_temperatur1` and threshold + hysteresis), so the pending retries every
`shading_waitingtime_start` until its `shading_start_max_duration` budget is spent. A
Home Assistant restart or automation resume before the abort execution fires runs the
recovery as `hygiene only, no catch-up`, clears the now-stale pending
(`pnd beg->non (stale cleared)`) with `will_drive false`. The helper already says
`bas: 'opn'`, so no opening trigger fires again and nothing drives the cover open.

**Cause:** Clearing a stale pending (`pending_is_stale` → `recovered_pending: 'non'`)
is hygiene and deliberately not gated on `recovery_catch_up` (the cleanup must always
run), but `will_drive` was. The pending that the earlier recovery handed the movement
to can no longer deliver its abort reconciliation: `t_shading_start_execution` only
fires on a false→true edge and `ts.due` is already past. So the held-back opening was
silently dropped. Same family as Bug Pattern AY/AZ (the abort reconciles the open
target) and AG/AB (a handoff must be deliverable).

**Fix:** `stale_opening_handoff` (`pending_is_stale and helper_state_pending == 'beg'
and recovered_pending == 'non' and recovered_state == 'opn' and not stale_day and
not lockout_blocks_shading and base_gates.opening.schedule_ok and
base_gates.opening.once_ok`) joins `will_drive` as an alternative to
`recovery_catch_up`: a cleared stale start pending reconciles the held-back open
target behind every normal recovery gate (pause, force, manual override, ownership,
the user's opening condition still apply) even on an otherwise hygiene-only run. The
two `base_gates.opening` terms mirror the live abort's `will_drive`: a hygiene-only
run never re-derives `bas`, so after an outage that also swallowed the closing the
helper still says `opn` and only `schedule_ok` keeps the handoff from opening the
cover in the evening; `once_ok` keeps the once-per-day opening rule. If
the stale pending is re-armed (`recovered_pending == 'beg'`, catch-up on and shading
still warranted) or the target is not `opn`, behaviour is unchanged. The trace line
drops the `hygiene only, no catch-up` tag and notes
`held-back opening reconciled after stale shading pending` in that case.

**Rule:** Deleting a pending must preserve any movement the pending was standing in
for — behind the same gates the pending's own delivery path would have applied. The shading abort has done that since Bug Pattern AY; the recovery's stale-pending
cleanup must too. A dead pending may not be the only record of an already-authorized
drive. Tests: `tests/test_recovery_live_parity.py::TestIssue734StaleDeferredOpening`.

---

### Bug Pattern BG: The recovery gate claimed a live opening/closing trigger and its hygiene-only `stop:` consumed it (Issue #751)

**Symptom:** With the catch-up off (`enable_recovery: never`, or `outage` on a restart
run) a cover stays closed past **Time For Drive Up - Late**. The 08:00 trace shows
`t_open_2` with `is_time_up_late: true` and `base_gates.opening.*` all true, ending in
`Recovery (hygiene only, no catch-up) (automation resumed) (restart): base cls->cls`,
`recovered_base: opn`, `will_drive: false`. The cover only opens when another opening
trigger happens to fire later (sun elevation, 38 minutes late in the report).

**Cause:** `automation_resumed` turns ANY trigger into a recovery run until the first
helper write. The design accepted that the gate's `stop:` consumes that trigger,
reasoning that the claim window is only the ~60 s until the resume prompt fires. In
the field the prompt did not produce a run (all instances were re-created at 07:00:56,
no helper write for 59 minutes), so the claim stayed armed and ate the first regular
trigger of the day - the latching ultimate opening time. Both flip conditions and
`will_drive` were gated on `recovery_catch_up`, so a *live* schedule event was treated
like a replay of the outage and refused.

**Fix:** `live_schedule_claim.{opening,closing}` (top-level, the same id match as the
live opening/closing entries) joins `recovery_catch_up` in the matching flip
condition; `live_schedule_flip` (`not recovery_catch_up and (caught_up_opening or
caught_up_closing)`) joins it in `will_drive`, and - for an opening flip only - in
`recovered_pending`, the mirror of the live O-A handoff. The flip still passes the
shared `base_gates` and every recovery hold. Direction-bound (a claimed closing
trigger never opens), flip-bound (no flip, no reposition: the run stays hygiene-only)
and trigger-bound (`t_recovery` / `t_automation_reloaded` still honour the opt-in).
The trace line reads `(live schedule event)` instead of `(hygiene only, no catch-up)`.
Why the resume prompt was missed in the report is NOT explained by this fix.

**Rule:** A gate that claims a trigger and then stops must either hand it back or do
what the trigger's own branch would have done. "The window is short" is an assumption
about another mechanism's promptness, not a property of the gate. Tests:
`tests/test_recovery_live_parity.py::TestIssue751LiveScheduleClaim`.

---

### Bug Pattern BH: A queued recovery decides on, and writes back, its trigger-time helper (Issue #749)

**Symptom:** The cover is closed, the helper says `bas: 'opn'` with the `ts.cls` of the day
before. Two traces 90 ms apart: the closing run writes `bas: 'cls'`, then a `t_recovery` run
(`hygiene only, no catch-up`, `will_drive: false`) writes `bas: 'opn'` back. The cover had
reported `unavailable` for a second when the closing drive started; the source trigger's
30 s settle ended while that drive was still running, so the recovery waited in the queue
with variables rendered before the closing run's write.

**Cause:** Bug Pattern AQ reaching the one branch its fix could not cover. `helper_update`
re-reads the live helper, but only for keys a branch *omits* - and the recovery sets every
key explicitly, each derived from `helper_state_*` / `helper_ts_*` (trigger-time). The same
snapshot also fed the decisions: a start pending the run ahead had just executed still read
as armed and past due, so `pending_is_stale` cleared it and `stale_opening_handoff` (#734)
drove the freshly shaded cover open on a hygiene-only run; with the catch-up on,
`recovered_pending` armed the consumed pending a second time.

**Fix:** The recovery body starts by parsing the live helper (`recovery_helper`) and
re-assigning its helper inputs from it, before the first decision. `recovery_superseded`
retires `stale_day` and a no longer matching `override_expired`. Details and the list of
inputs that deliberately stay on the snapshot: recovery.md, "The recovery re-reads the
helper before it decides".

**Rule:** AQ's rule has a second half. A branch that writes a field explicitly owns its
freshness: "explicit keys win" only protects the helper when the explicit value was derived
at execution time. A branch that restates the whole helper - the recovery is the only one -
must read the helper where it runs, not where it was triggered. Tests:
`tests/test_recovery_live_parity.py::TestIssue749QueuedRecoveryReadsTheLiveHelper`.

---

### Bug Pattern BI: The ventilation floor was driven as a target — a resident arrival lowered an open cover (Issue #746)

**Symptom:** Cover open (100), window tilted, `auto_ventilate_options: []`, `resident_config`
without `resident_allow_opening` and without `resident_closing_enabled`. The resident sensor
switches on and the cover drops to the ventilation position. With a closed window the same
arrival moves nothing; tilting the window after the arrival moves nothing either.

**Cause:** With a present resident and no opening permission the cascade's `base_target` is
`cls`, so a tilted window yields `effective_state == 'vnt'`. The arrival's ventilation-hold
leaf drove on `state_gates.vnt` alone, which only asks "not there yet", never "from which
side". The contact handler has always split the two directions.

**Fix:** `will_drive` of that leaf permits a downward drive only when the arrival would
otherwise close for privacy (`is_down_enabled`, `resident_flags.closing_trigger` and the
closing condition — the `arrive_target == 'cls'` terms) or with `if_lower_enabled`. Raising
from below and slat corrections within `position_tolerance` stay. The branch is still
consumed and persists `res` (Invariant 1).

**Rule:** VENT is a floor, not a target. `effective_state == 'vnt'` does not entitle a branch
to lower a cover; a downward drive to the ventilation position needs its own owner.
Tests: `tests/test_resident_arrival_vent_floor.py`.

### Bug Pattern BJ: The manual detection judged its settle window with a snapshot from before the queue (Issue #743)

**Symptom:** Random `man: 1` after regular openings/closings on venetian blinds with a long
`tilt_delay`. The manual run's log shows the *old* `bas`, a fraction of a second after the
driving run's helper write.

**Cause:** `t_manual_tilt` / `t_manual_position` fire 60 s after the last change, which
happens *during* CCA's own travel. The driving run is then still parked in `tilt_delay`; the
manual run queues behind it. `helper_ts_drive` is a top-level variable, rendered when the
trigger fires, while `d` is stamped only at the end of the driving run. Pattern AP removed the
`current == 0` suppression because the manual run "executes after the concurrent run's helper
write" — true for the write, not for the snapshot it compared. Skipping a redundant tilt
command does not help: the change that fires the trigger is the travel itself.

**Fix:** `live_helper_stamps` (action scope, next to `drive_contradicted`) parses `d` and `t`
from the helper as stored when the run executes, falling back to the snapshot when the helper
is unreadable. The settle window and all three stamp terms of `drive_contradicted` (Pattern BE)
read `live_helper_ts_drive` / `live_helper_ts_write`. The counter-move term needs it as much
as the window: on the snapshot it compared CCA's own travel with the *previous* target (a
closing looks like a move away from "open") and reported it as manual. With the live stamp the
report that fired the trigger predates the drive write, so `applies` is false. A state write
that landed while the run queued (`t > d`) keeps the suppression, as Pattern BE demands.
The harness hid this race rather than exposing it once it stepped in 20 s (`6587bd5`).

**Rule:** Same family as Pattern AQ, BD and BH: under `mode: queued`, a comparison with something
an earlier run writes needs a live read at the point of use.
Tests: `tests/test_manual_detection_drive_window.py::TestQueuedManualRunReadsTheStampsLive`.

---

### Bug Pattern BK: A position reported from before CCA's own drive confirmed the next target (Issue #740)

**Symptom:** Force Close on, off again 4 s later, `slide_local` cover (polled). CCA sent
`close_cover`; the force-disabled run found the return target "already reached", sent nothing,
and the cover closed and stayed closed while the helper said `frc: non`, `bas: opn`.

**Root Cause:** Pattern BD made the actuation layer distrust the position of a cover that
reports `opening`/`closing`. A polled or laggy integration reports neither for several seconds
after the command: state `open`, position 100, exactly what it reported before the drive.
`drive_required` compared the next target against that number.

**Fix:** `position_unconfirmed` in `apply_transition`: true within `drive_time` after the last
dispatched drive (`d`, read live from the helper — the dispatching run may have ended while
this one queued). It joins `cover_in_motion` in `drive_required` and in the two movement-stage
guards. The cover logbook treats it as movement only when `drive_required` holds, so a suppressed
drive onto the held position stays a non-event.

**Trade-off:** two plans with the same position target inside `drive_time` both dispatch
(measured in the harness: one extra `open_cover` in 17 households — a brightness opening
queued behind the time opening). The command is idempotent for the cover; the before/after
actions run twice. Keyed off `d`, not `t`: a pure state sync does not open the window.

**Rule:** A position is evidence for "already there" only if it can postdate CCA's last
command. Tests: `tests/test_apply_transition_architecture.py::TestPositionUnconfirmedAfterOwnDrive`,
`tests/test_cover_logbook.py::TestNothingWouldHaveMoved::test_an_unconfirmed_position_counts_only_for_a_required_drive`.

---
