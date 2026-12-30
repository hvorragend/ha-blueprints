# Recovery ↔ Live Parity: the semantic contract and the decision matrix

Read this before touching: the live opening/closing branch entry conditions, the
recovery's caught-up base flip, `base_gates`, `closing_position_hold`,
`caught_up_closing_hold`, `caught_up_opening_hold`, `closing_ownership_hold`,
`opening_ownership_hold`, `is_closing_scheduled` / `closing_target_owned`,
`is_opening_scheduled`, `transition_manual_allows`,
`manual_holds_reposition`, `recovered_vent_ok` /
`recovered_cascade_window` — or before adding ANY new gate to the live opening
or closing branch (the checklist at the end tells you where it must also land).

---

## The semantic contract

**Recovery is a reconciliation from the currently observable state — not a
historical replay of the outage.**

> Given the same current inputs (sensors, schedule phases, positions, `!input`
> condition verdicts) and the same persisted helper state, recovery makes the
> same reducer decision as live and reconciles the currently effective target.
> A live event may leave an already-active overlay to its owning trigger;
> recovery deliberately repairs that overlay when the cover is away from it
> (R3).

Perfect historical replay is impossible and is **not** claimed: transient sensor
states that crossed and un-crossed during the outage, `for:` durations and the
ordering of events inside the outage are unknowable. Where that matters, the
recovery evaluates the *present*; the short list of remaining deviations (R1–R5
below) is exactly that class, each with the reason and the test that asserts it
**as** a deviation.

**Two separable concepts, and every recovery step belongs to exactly one:**

1. **State hygiene / repair** — no live counterpart by design, can never move
   the cover by itself: clearing an override after a reset or missed reset (`override_expired`),
   dropping a stale-day shading (`stale_day`), clearing a dead pending
   (`pending_is_stale`), re-reading `win`/`res`/`frc` from the live entities.
2. **Current-state reconciliation** — the *shared* live decision model: the
   `base_gates` projections decide the base flip, the anchored `!input`
   condition nodes carry the user conditions, the cascade (`recovered_state`,
   parity-locked to `effective_state`) decides the target, `state_targets`
   supplies the drive parameters, and the transition/effect gates decide
   whether reconciliation may actuate.

---

## One source of truth: the shared projections and anchored nodes

Business predicates live in named action-level projections consumed by **both**
paths; `!input` conditions (not expressible in Jinja) are **anchored YAML
nodes** defined at the recovery (first occurrence in document order) and aliased
by every live consumer. Never copy either kind inline.

| Shared element | Live consumer(s) | Recovery consumer |
|---|---|---|
| `base_gates.{opening,closing}.{override_ok,once_ok,schedule_ok}` | "Check for opening"/"Check for closing" entries | the flip conditions (compositions below) |
| `closing_position_hold` | "Only status change if cover is shaded…" | part of `caught_up_closing_hold` |
| `&auto_down_condition_check` | closing drive gate (`down_condition_ok`, both closing-owned drives), shading-end close target, window-closed close return, resident chains, partial-ventilation pull-down, `target_condition_gate` (alias) | evaluated once before the flip into `recovered_down_ok` → `recovery_down_condition_hold` + the vnt clause of `caught_up_closing_hold` (anchor); the closing flip carries no `!input` condition (#698 mirror) |
| `&auto_up_condition_check` | normal-opening drive gate (`up_condition_ok`), shading-end open target, window-closed open return, `target_condition_gate` (alias) | evaluated once before the flip into `recovered_up_ok` → `recovery_up_condition_hold` (anchor); the opening flip carries no `!input` condition (#698) |
| `&auto_ventilate_condition_check` | live ventilation/lockout leaves (closing C-B, opening lockout, shading-end vent, contact full/tilt, resident lockout/tilt paths, force-disable vent) | captures `recovered_vent_ok` for the caught-up closing fallback and the lockout drive hold |
| `environment_allows_opening/closing` | inside `schedule_ok` | same instance |
| `state_targets` / `state_labels` | every drive branch | recovery drive |
| `effective_state` ↔ `recovered_state` | the cascade | the same cascade on `new_base` / `live_force`; only a caught-up closing may project a refused tilted VENT leaf to `cls` (Invariant 13 + branch composition) |
| `lockout_now.closing` shape (opened, or tilted+option) | closing C-A | the tilted clause of `caught_up_closing_hold` |

**Recovery-only composition on top of the shared elements** (each deliberate,
each pinned): `or override_expired` on the override gates (R1), the closing
night clause `not is_evening_phase or …` (previous evening's ultimate closing —
no environment gate in the normal flow at night either), and the flip-direction
condition (`(recovery_catch_up or live_schedule_claim.<direction>) and
recovered_base == … and helper base != …`). The `live_schedule_claim` term (#751,
Bug Pattern BG) is the claimed live opening/closing trigger itself: its flip is the
live event, so it runs without the catch-up opt-in — `live_schedule_flip` then lets
that run drive and, for an opening, arm the shading pending (the O-A mirror).
`TestIssue751LiveScheduleClaim` pairs it against the live entry.

**Why the flip may consume `schedule_ok` verbatim:** `recovered_base == 'opn'`
implies `is_daytime_phase` and (phases are disjoint) `not is_evening_phase` —
under those implications the projection reduces to the direction's
late-or-environment gate. `TestEnvironmentGatesTheCaughtUpBaseFlip` pins the
reduction. With `is_time_control_disabled` the projection is constantly true
(live relies on the environment trigger itself), so `recovered_base` carries the
environment verdict there: it only leaves the helper base when exactly one of
`environment_allows_closing` / `environment_allows_opening` holds (#745,
`TestIssue745EnvironmentOnlySchedule`).

**The ventilation condition.** The cascade cannot evaluate `!input`, so the
recovery evaluates the anchored node **once, before the flip** (a `choose:`
whose two branches only record `recovered_vent_ok`; the flip choose and the one
reconciliation body follow as sibling steps, relying on HA 2025.4's global
script variables — the former `&recovery_flip` / `&recovery_apply` aliases
expanded the drive anchors six times, #717). One auditable condition node,
one reconciliation body.
The verdict is branch-specific, not a cascade property:

- only a **caught-up closing** may map a tilted `recovered_window` to `'cls'`
  for target selection, matching C-B falling through to C-E;
- a refused condition holds every recovery `lock` or `vnt` drive. The window
  truth and effective target still persist; the condition is an effect gate,
  including for full-window safety lockout;
- every other cascade calculation keeps the real window state. In particular,
  the shading-start ventilation floor has no such live condition and must not
  be removed by recovery.

`recovered_window` itself always remains sensor truth for lockout logic, holds
and persisted `win`.

**Drift protection is closed, not token-based:**
`TestClosedEntryStructure` asserts the live entries and the flip conditions are
**exactly** the known term lists — any new inline condition (a hypothetical
`{{ holiday_allows_closing }}` included) fails until routed through the shared
projections — and asserts node *identity* (`is`) for every anchored `!input`
condition, including all 8 tree positions of the ventilate node.

---

## The paired execution suite (`tests/test_recovery_live_parity.py`)

Not a hand-written oracle: a small evaluator interprets the **parsed YAML** of
both paths — real branch conditions in order, injected verdicts for every
`!input` condition (an un-stubbed one raises), real `variables:` chains
(`will_drive`, `drive_plan`, `update_values`), stopping at the shared
apply-transition anchor (identified by object identity). Every paired scenario
compares: transition accepted/rejected, resulting `bas`, drive/no-drive (through
the shared actuation tolerance), target position **and tilt**, `action_set`, and
the persisted `shd`/`pnd`/`man`/`ts.opn`/`ts.cls`/`ts.due`/`ts.arm`. `win` is
the declared hygiene field (checked against the live sensor state). Scenario
axes: the exact #656 case, hysteresis boundaries, AND/OR environment modes,
ultimate-late, once-per-day, manual override (all four configurations), open /
tilted windows, ventilation condition true/false, tilted-lockout option,
shading active/pending, prevent options, force, pause, resident privacy.

---

## The decision/effect matrix

### Closing: live "Check for closing" vs. recovery caught-up closing

| Gate / situation | Live | Recovery | Status |
|---|---|---|---|
| `is_down_enabled` (Evening Closing unchecked) | NOT an entry condition — the base flip is state progress (#673 mirror); the normal-closing and tilted-ventilation `will_drive` carry the feature gate, every other close drive gates on `closing_target_owned` | `recovered_base` flips on the phases alone; `closing_ownership_hold` (all recovery drives) and the vnt clause of `caught_up_closing_hold` withhold exactly the closing-owned drives | shared (state-only sync in both paths) |
| `auto_down_condition` refused | NOT an entry condition (#698 mirror) — the branch enters, the base flips, the state-only sub-branches run; the normal closing and the tilted-ventilation leaf evaluate the node into `down_condition_ok` and withhold their drives | the node is evaluated before the flip (`recovered_down_ok`); `recovery_down_condition_hold` withholds every `recovered_state == 'cls'` drive, the vnt clause of `caught_up_closing_hold` the closing-owned floor; `live_force == 'non'` keeps a force-close's authority | shared (state-only sync in both paths) |
| override / once / schedule | `base_gates.closing.*` | same (+`override_expired`, night clause) | shared |
| window fully open, condition allowed | C-A: status only; cover normally reached lockout through the contact handler | `lock` → same target; no movement at the target | shared **system** outcome (see R3 for the away-from-target case) |
| window fully open, condition refused | C-A: status only; the live contact-opened leaf also refuses its drive | `lock`, but `recovery_vent_condition_hold` suppresses the drive | shared drive decision |
| window tilted + lockout option | C-A (via `lockout_now.closing`): status only, regardless of the vent condition | `caught_up_closing_hold` tilted clause: status only | shared outcome (R4 for the `win` stamp) |
| window tilted, condition allowed | C-B: drive to ventilate | `vnt` → same `state_targets.vnt` | shared |
| window tilted, condition refused | C-B skipped → C-E closes fully | masked cascade → `cls` → same close | **shared** (was the worst deviation; fixed) |
| already at close position | C-C: closes the reducer (`bas`, `shd`, `pnd`, `ts.cls/due/arm`) without movement | same mutation; terminal position+tilt projection suppresses actions and drive metadata | shared |
| `closing_position_hold` | C-D: status only | hold: status only | shared projection |
| normal closing | C-E: drive, `man: 0` on drive | same target/action_set, `man: 0` on movement | shared |
| mutations | `bas/shd/pnd/ts.cls/ts.due/ts.arm` in every sub-branch | flip-scoped `recovered_shade: false`, `caught_up_closing` clears pnd/due/arm, `ts.cls: 'now'` | shared |

### Opening: live "Check for opening" vs. recovery caught-up opening

| Situation | Live | Recovery | Status |
|---|---|---|---|
| entry gates | `base_gates.opening.*` only (no anchored condition since #698) | same + compositions | shared |
| `is_up_enabled` (Morning Opening unchecked) | NOT an entry condition — the base flip is state progress (#673); only the "Normal opening" `will_drive` carries the feature gate | `recovered_base` flips on `is_daytime_phase` alone; `caught_up_opening_hold` withholds exactly the `recovered_state == 'opn'` drive (`live_force == 'non'`), overlay targets and force-open keep their authority | shared (state-only sync in both paths) |
| no opening automation owns the open target (`is_opening_scheduled` false: Morning Opening unchecked, or no opening source) | nothing ever drives toward the open position — the day `'opn'` is a pure status | `opening_ownership_hold` (every recovery drive — flip, plain re-position, opted-in reset; #713) withholds the `'opn'` movement, a live force-open keeps its authority; the mirror of `closing_ownership_hold` | shared (no movement in either path) |
| `auto_up_condition` refused | NOT an entry condition (#698) — the branch enters, the base flips, the state-only sub-branches run; "Normal opening" evaluates the node into `up_condition_ok` and withholds its drive. Shading-detected and lockout drives keep their own ownership | the node is evaluated before the flip (`recovered_up_ok`); `recovery_up_condition_hold` withholds **every** `recovered_state == 'opn'` drive — flip and reposition (a restart at noon must not open the cover the condition kept closed); `live_force == 'non'` keeps a force-open's authority | shared (state-only sync in both paths); the reposition hold is a drive-time evaluation with no live event to compare, same class as `recovery_vent_condition_hold` |
| manual override, ignore option active | base transition persists, drive is suppressed and `man` remains | flip persists the same transition; drive gate consumes `override_ok` | shared |
| manual override, no ignore option | O-E permits a drive; central dispatch clears `man` only if position/tilt differs and ownership is still live | same | shared |
| shading warranted (O-A) / pending (O-D) | arm/defer | `recovered_pending` re-evaluates; `defer_to_shading` | re-evaluation semantic (R5) |
| shading active (O-C) | drive to shading position, `shd` kept, **no `ts.opn` stamp** | opening flip keeps `recovered_shade` → `shd` target; `ts.opn` stamp suppressed when `recovered_state == 'shd'` | shared (the stamp omission was found by the paired suite) |
| normal opening (O-E) | `allow_open` + force gate; permitted lockout uses opening action set | current cascade + target-specific gates; lock keeps the `up` action set | shared reducer; see R3 for overlay reconciliation |
| cascade produces a non-opening overlay target (`cls`/`vnt`, or force `shd`) | opening persists `bas`; the overlay's owning live event normally positioned the cover | recovery repairs the current overlay target when away from it | deliberate reconciliation deviation R3 |

### Recovery-only hygiene (deliberately no live counterpart, never moves the cover)

`stale_day` cleanup, `pending_is_stale` cleanup, `override_expired` repair
(`man: 0` + the user's reset action; an explicit live reset enters this reducer
and re-derives the scheduled base before reconciliation, while a recovery may
discover a reset moment that was missed entirely, #655),
`win`/`res`/`frc` re-read and persistence.

---

## Remaining deviations (each asserted AS a deviation by a test)

| # | Deviation | Why it stays, and what the live reference says | Test |
|---|---|---|---|
| R1 | `… or override_expired` lets the recovery drive after the override's reset moment fell into the outage | Whether the swallowed movement fell before or after the expiry is unknowable. An explicit live reset and a recovered missed reset both enter the same reducer, re-derive the current scheduled base, repair the override and reconcile the resulting target. | `TestManualOverrideParity::test_an_expired_override_is_the_post_repair_reconciliation`, `test_live_timeout_reconstructs_a_missed_daytime_opening` |
| R2 | `manual_holds_reposition`: a recovery run **without** a base transition does not drive over `man == 1` | There is no live event to compare — nothing happened; a pure re-position is recovery-only motion, and driving over a recorded intervention without a caught-up event would *fight* the user. Caught-up transitions apply their direction-specific manual option; lockout remains the safety exception. | `TestRecoveryDrive::test_a_manual_override_holds_a_pure_reposition` / `TestManualOverrideParity` / `TestForceAndPauseParity` |
| R3 | A caught-up base flip reconciles the **current effective overlay target**, even when the corresponding live opening/closing leaf would only persist `bas` and leave actuation to the overlay's owning event | Recovery cannot assume that the owner event (window, resident, force) ran during the outage. Deterministically driving the present cascade repairs the same system target without guessing branch ownership. Examples: full-window lockout away from its target, a resident-blocked opening whose target remains `cls`, and an active force target. The missed event's Manual option remains authoritative (opening for a caught-up opening, closing for a caught-up closing); the projected target does not silently add another Manual option. Force/Pause and target-specific additional conditions still apply. | `TestWindowParity::test_open_window_away_from_lockout_position_is_reconciled`, `TestOpeningParity::test_a_resident_blocked_opening_does_not_become_a_closing_drive`, `TestForceAndPauseParity::test_a_caught_up_closing_does_not_execute_a_conflicting_force_target` |
| R4 | `win` is persisted as the live sensor reading; C-A's `'opn'` stamp for a tilted window with the lockout option is not replicated | The helper's `win` is the Tier-2 fallback truth for the next outage; the contact handler — the normal owner of persisted window state — writes sensor truth, and the next contact event re-syncs live to it anyway. The no-movement outcome is identical (the hold). Narrow scope: tilted + option + caught-up closing only. | `TestWindowParity::test_tilted_lockout_option_holds_both_paths` (outcome parity; `win` declared hygiene) |
| R5 | Shading and transient environment crossings are **re-evaluated, not replayed**; with `is_time_control_disabled` a reading **inside the threshold band** (or contradicting sensors) has no base flip | `recovered_pending` arms from current conditions and the execution flow (whose entry gates evaluate the shading conditions/overrides) moves; a crossing that un-crossed is not warranted *now*; inside the band of a pure-environment schedule the last crossing decides and only the helper remembers it. A reading beyond one threshold is unambiguous and IS caught up (#745) — the former "no base flip at all" stranded a closing swallowed by a restart at sunset. | `TestRecoveredPending`, `TestEnvironmentGatesTheCaughtUpBaseFlip`, `TestRecoveredBase`, `TestIssue745EnvironmentOnlySchedule` |

Former deviations now **eliminated**: the caught-up closing's
`auto_ventilate_condition` bypass (evaluated via the anchored node + scoped
fallback), the any-`man` drive block for live-authorized caught-up targets,
the missing tilted-lockout hold, the branch-ownership holds that could leave an
out-of-position current target unreconciled, and the `ts.opn` stamp on an
opening that lands in shading.

---

## The checklist for a new live gate

1. Put the predicate into `base_gates.<direction>` (or a new named projection);
   a `!input` condition becomes an anchored node defined at the recovery and
   aliased live. Decide first whether it gates the *transition* or the *drive*
   (both direction conditions since #698: evaluated once per path into a flag,
   consumed by every drive toward that target) — Invariant 15 says a blocker on
   a movement is the latter.
2. Decide its recovery composition: verbatim, composed with a repair term, or a
   genuine R-row (then: rationale + a test that asserts the deviation).
3. `TestClosedEntryStructure` WILL fail on any inline addition — extend its
   expected shape deliberately, in the same commit as the paired scenario that
   proves the recovery side.
4. A new no-movement outcome of the closing branch belongs in
   `closing_position_hold` (shared) or `caught_up_closing_hold` (composition),
   never in a third place.
