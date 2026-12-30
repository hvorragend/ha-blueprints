"""
Paired live-versus-recovery tests: the semantic contract, executed from the YAML.

CONTRACT (references/recovery-parity.md): recovery is a RECONCILIATION from the
currently observable state. Given the same current inputs and persisted helper
state, it must reach the same base-transition decision, the same drive/no-drive
decision and the same helper mutations the live opening/closing path reaches at
that moment. Recovery-only hygiene (win/res/frc re-read, stale-state cleanup) is
declared explicitly in the comparison; everything else must match.

These are NOT hand-written oracles: a small evaluator walks the REAL parsed YAML
of both paths - it evaluates the actual branch conditions in order, injects a
verdict for every `!input` condition it meets (an un-stubbed one raises), renders
the real `variables:` chains (will_drive, drive_plan, update_values) and stops at
the shared apply-transition anchor. The Python below only assembles context and
normalizes outcomes; the decisions come from the blueprint.
"""
import ast
import json
import types

import pytest

from test_restart_recovery import (
    BP, NOW, NOW_TS, RECOVERY,
    _action_var, _branch, _branch_body, _branch_var, _render, _top_var,
    _walk_steps,
)


def _nested_branch(alias_part: str) -> dict:
    """A choose branch anywhere in the action tree (the contact and shading-end
    leaves live one level below the main dispatch)."""
    for step in _walk_steps(BP["actions"]):
        for branch in step.get("choose") or []:
            if isinstance(branch, dict) and alias_part in str(branch.get("alias", "")):
                return branch
    raise AssertionError(f"nested branch {alias_part!r} not found")


# ════════════════════════════════════════════════════════════════════════════
# The YAML evaluator
# ════════════════════════════════════════════════════════════════════════════

def _apply_transition_node():
    """The shared apply-transition anchor, identified by object identity (PyYAML
    resolves every alias to the one anchor object). The live leaves no longer
    carry it - the single epilogue after the dispatch choose does (#717) - but
    the recovery body still aliases it before its own stop."""
    return BP["actions"][0]["variables"]["apply_transition"]


APPLY_TRANSITION = _apply_transition_node()


def _cast(rendered: str):
    text = rendered.strip()
    if text == "True":
        return True
    if text == "False":
        return False
    if text == "None":
        return None
    if text.startswith(("{", "[")):
        try:
            return ast.literal_eval(text)
        except (SyntaxError, ValueError):
            pass
    try:
        return int(text)
    except ValueError:
        try:
            return float(text)
        except ValueError:
            return text


class Runner:
    """Interprets the subset of HA script YAML the open/close/recovery paths use:
    `variables:`, `choose:`, `if:`/`then:`/`else:`, `stop:`. `!input` conditions
    resolve through the injected verdicts."""

    def __init__(self, ctx: dict, entities: dict, verdicts: dict):
        self.ctx = dict(ctx)
        self.entities = entities
        self.verdicts = verdicts

    def render(self, template):
        if isinstance(template, str) and ("{{" in template or "{%" in template):
            return _cast(_render(template, self.entities, **self.ctx))
        if isinstance(template, dict):
            return {k: self.render(v) for k, v in template.items()}
        return template

    def condition(self, cond) -> bool:
        if isinstance(cond, str):
            return self.render(cond) is True
        if "or" in cond:
            return any(self.condition(c) for c in cond["or"])
        if "and" in cond:
            return all(self.condition(c) for c in cond["and"])
        if "not" in cond:
            return not any(self.condition(c) for c in cond["not"])
        if "condition" in cond and isinstance(cond["condition"], str):
            return self.verdicts[cond["condition"]]     # un-stubbed !input -> KeyError
        raise AssertionError(f"unsupported condition shape: {cond!r}")

    def conditions(self, conds) -> bool:
        if conds is None:
            return True
        if not isinstance(conds, list):
            conds = [conds]
        return all(self.condition(c) for c in conds)

    def run(self, steps) -> str | None:
        if not isinstance(steps, list):
            return None
        for step in steps:
            if not isinstance(step, dict):
                continue
            if step is APPLY_TRANSITION:
                continue                                 # outcome is already in ctx
            if "variables" in step:
                for name, tpl in step["variables"].items():
                    self.ctx[name] = self.render(tpl)
            elif "choose" in step:
                for branch in step["choose"] or []:
                    if self.conditions(branch.get("conditions")):
                        if self.run(branch.get("sequence")) == "stop":
                            return "stop"
                        break
                else:
                    if self.run(step.get("default")) == "stop":
                        return "stop"
            elif "if" in step:
                which = "then" if self.conditions(step["if"]) else "else"
                if self.run(step.get(which)) == "stop":
                    return "stop"
            elif "stop" in step:
                return "stop"
        return None


# ════════════════════════════════════════════════════════════════════════════
# Scenario context: primitives in, real projections rendered from the blueprint
# ════════════════════════════════════════════════════════════════════════════

POSITIONS = dict(open_position=100, close_position=0, ventilate_position=50,
                 open_tilt_position=100, close_tilt_position=0,
                 ventilate_tilt_position=60, shading_tilt_position=40,
                 shading_position=20)

SCENARIO_DEFAULTS = dict(
    # environment sensors
    brightness="6780",
    default_sun_sensor=[],
    is_brightness_enabled=True,
    is_sun_elevation_enabled=False,
    use_and_operator=False,
    brightness_down=75, brightness_up=100, brightness_hysteresis=0,
    current_sun_elevation=10.0,
    sun_elevation_down_current=-1.4, sun_elevation_up_current=0.0,
    # schedule phases (default: evening, between early and ultimate-late closing)
    is_time_control_disabled=False, is_time_field_enabled=True,
    is_calendar_enabled=False, calendar_open_start=None,
    is_up_enabled=True, is_down_enabled=True,
    is_opening_phase=False, is_daytime_phase=False,
    is_closing_phase=True, is_evening_phase=True,
    is_time_up_late=False, is_time_down_late=False,
    time_up_early_today="07:00:00", time_down_early_today="17:00:00",
    is_shading_allowed_window=True,
    # window / options
    window="cls",                       # cls | tlt | opn
    is_ventilation_enabled=True,
    lockout_tilted_when_closing=False,
    lockout_tilted_when_shading_starts=False,
    lockout_tilted_when_shading_ends=False,
    # helper state
    helper=dict(bas="opn", shd=0, pnd="non", win="cls", frc="non", res=0, man=0),
    helper_ts_open=0, helper_ts_close=0, helper_ts_man=0,
    helper_ts_pending_due=0, helper_ts_pending_arm=0,
    stale_day=False, override_expired=False,
    # configuration
    override_flags={"opening": False, "closing": False,
                    "ventilation": False, "shading": False},
    prevent_flags={"opening_multiple_times": False, "closing_multiple_times": False,
                   "lowering_when_closing_if_shaded": False,
                   "higher_position_closing": False,
                   "shading_multiple_times": False},
    resident_config=[],
    state_resident=False,
    is_opening_scheduled=True,
    is_closing_scheduled=True,
    shading_over_ventilation=False,
    is_shading_enabled=True,
    ventilation_flags={"start_no_delay": False, "delay_enabled": False,
                       "if_lower_enabled": False, "after_shading_end": False,
                       "keep_open_on_full_to_tilt": False},
    shading_start_warranted=False, shading_end_conditions_met=False,
    shading_waitingtime_start=300, shading_waitingtime_end=600,
    shading_start_max_duration=3600,
    # force / pause / recovery flags
    live_force="non", is_paused=False,
    force_allows_open=True, force_allows_close=True,
    force_allows_shade=True, force_allows_ventilate=True,
    recovery_catch_up=True,
    manual_reset_event=False,
    is_manual_reset_recovery_enabled=False,
    instance_activated=False, automation_resumed=False,
    is_restart_run=False, midnight_reset_missed=False,
    # cover
    current_position=100, current_tilt_position=100,
    position_tolerance=2, tilt_position_tolerance=5,
    is_awning=False, is_cover_tilt_enabled_and_possible=False,
    is_cover_tilt_reposition_enabled=False,
    effective_shading_position=20, effective_lockout_position=100,
    drive_delay_fix=0, drive_delay_random=0,
    drive_time=90,
    **POSITIONS,
)


HELPER_ENTITY = "input_text.cca_status"
INVALID_STATES = ["", "unavailable", "unknown", "none", "None", "null", "query failed", []]
SNAPSHOT_WRITE_TS = int(NOW_TS) - 600   # the helper's `t` when the run was triggered


def _context(s: dict, trigger_id: str) -> tuple[dict, dict]:
    """Primitives plus every real projection both paths consume, rendered from the
    blueprint with the scenario's entity states."""
    entities = {
        "sensor.bri": s["brightness"],
        "sun.sun": "above_horizon",
        "binary_sensor.opened": "on" if s["window"] == "opn" else "off",
        "binary_sensor.tilted": "on" if s["window"] == "tlt" else "off",
    }
    helper = dict(s["helper"])
    helper["ts"] = {"opn": s["helper_ts_open"], "cls": s["helper_ts_close"],
                    "shd": 0, "due": s["helper_ts_pending_due"],
                    "arm": s["helper_ts_pending_arm"], "man": s["helper_ts_man"]}
    helper.update(v=6, t=SNAPSHOT_WRITE_TS, d=0)
    # The stored helper as the recovery re-reads it when it finally executes. Equal to
    # the trigger-time snapshot unless the scenario models a run that wrote in between.
    live = s.get("live_helper")
    entities[HELPER_ENTITY] = live if isinstance(live, str) else json.dumps(live or helper)
    ctx = {k: v for k, v in s.items()
           if k not in ("brightness", "window", "helper", "live_helper")}
    ctx.setdefault("helper_repair", "non")
    ctx.update(
        cover_status_helper=HELPER_ENTITY,
        invalid_states=INVALID_STATES,
        helper_ts_write=helper["t"],
        trigger=types.SimpleNamespace(id=trigger_id),
        default_brightness_sensor="sensor.bri",
        contact_window_opened="binary_sensor.opened",
        contact_window_tilted="binary_sensor.tilted",
        helper_json=helper,
        helper_state_base=helper["bas"],
        helper_state_window=helper["win"],
        helper_state_force=helper["frc"],
        helper_state_manual=helper["man"] == 1,
        helper_state_shade=helper["shd"] == 1,
        helper_state_is_shaded=helper["shd"] == 1 and helper["pnd"] != "beg",
        helper_state_pending=helper["pnd"],
        helper_state_pending_start=helper["pnd"] == "beg",
        helper_state_pending_end=helper["pnd"] == "end",
        now_ts=NOW_TS,
        override_blocks={k: helper["man"] == 1 and v
                         for k, v in s["override_flags"].items()},
        shading_once_guard_ok=True,
        drive_delay_standard=0,
        state_labels=_action_var("state_labels"),
    )
    ctx["manual_allows_event"] = Runner(ctx, entities, {}).render(
        _top_var("manual_allows_event")
    )
    ctx["live_schedule_claim"] = Runner(ctx, entities, {}).render(
        _top_var("live_schedule_claim")
    )
    for name in ("window_opened_now", "window_tilted_now", "window_any_now"):
        ctx[name] = Runner(ctx, entities, {}).render(_action_var(name))
    for name in ("in_open_position", "in_close_position", "in_shading_position",
                 "in_ventilate_position", "in_lockout_position",
                 "position_comparisons", "resident_flags", "effective_state"):
        ctx[name] = Runner(ctx, entities, {}).render(_top_var(name))
    for name in ("lockout_now", "environment_allows_opening",
                 "environment_allows_closing", "base_gates",
                 "closing_position_hold", "closing_target_owned",
                 "state_targets", "state_gates"):
        ctx[name] = Runner(ctx, entities, {}).render(_action_var(name))
    return ctx, entities


DEFAULT_VERDICTS = {"auto_up_condition": True, "auto_down_condition": True,
                    "auto_ventilate_condition": True}


def scenario(**over) -> dict:
    s = dict(SCENARIO_DEFAULTS)
    helper = dict(SCENARIO_DEFAULTS["helper"])
    helper.update(over.pop("helper", {}))
    s.update(over)
    s["helper"] = helper
    return s


# ════════════════════════════════════════════════════════════════════════════
# Outcome extraction and comparison
# ════════════════════════════════════════════════════════════════════════════

def _resolved(ctx: dict, helper: dict, drove: bool = False) -> dict:
    """The persisted decision fields after the run: update_values merged over the
    helper, timestamps normalized ('now' stays 'now')."""
    uv = ctx.get("update_values") or {}
    ts = uv.get("ts") or {}
    helper_ts = helper["ts"]
    return {
        "bas": uv.get("bas", helper["bas"]),
        "shd": int(uv.get("shd", helper["shd"])),
        "pnd": uv.get("pnd", helper["pnd"]),
        "man": int(uv.get("man", 0 if drove else helper["man"])),
        "win": uv.get("win", helper["win"]),
        "ts_opn": ts.get("opn", helper_ts["opn"]),
        "ts_cls": ts.get("cls", helper_ts["cls"]),
        "ts_due": ts.get("due", helper_ts["due"]),
        "ts_arm": ts.get("arm", helper_ts["arm"]),
    }


def _movement(ctx: dict, s: dict) -> dict:
    plan = ctx.get("drive_plan") or {}
    run = bool(plan.get("run"))
    move = plan.get("move", "full")
    target = plan.get("target")
    target_tilt = plan.get("target_tilt")
    position_relevant = move != "tilt" and target is not None
    tilt_relevant = (
        s["is_cover_tilt_enabled_and_possible"] and target_tilt is not None
    )
    position_moves = (
        position_relevant
        and abs(int(target) - s["current_position"]) > s["position_tolerance"]
    )
    tilt_moves = (
        tilt_relevant
        and abs(int(target_tilt) - s["current_tilt_position"])
        > s["tilt_position_tolerance"]
    )
    # Mirrors apply_transition: a full plan moves when either its position or
    # relevant tilt differs; a tilt-only plan deliberately ignores position.
    moves = run and (tilt_moves if move == "tilt" else position_moves or tilt_moves)
    return {"moves": moves,
            "target": int(target) if moves and position_relevant else None,
            "tilt": int(target_tilt) if moves and tilt_relevant else None,
            "action_set": (plan.get("action_set") or "") if moves else ""}


def run_live(s: dict, direction: str, verdicts: dict | None = None) -> dict:
    trigger_id = "t_close_1" if direction == "closing" else "t_open_1"
    alias = "Check for closing" if direction == "closing" else "Check for opening"
    ctx, entities = _context(s, trigger_id)
    runner = Runner(ctx, entities, verdicts or DEFAULT_VERDICTS)
    branch = _branch(alias)
    if not runner.conditions(branch["conditions"]):
        return {"entered": False,
                "final": _resolved({}, ctx["helper_json"]),
                **_movement({}, s)}
    runner.run(branch["sequence"])
    movement = _movement(runner.ctx, s)
    return {"entered": True,
            "final": _resolved(runner.ctx, ctx["helper_json"], movement["moves"]),
            **movement}


def run_recovery(s: dict, verdicts: dict | None = None,
                 trigger_id: str = "t_recovery") -> dict:
    ctx, entities = _context(s, trigger_id)
    runner = Runner(ctx, entities, verdicts or DEFAULT_VERDICTS)
    runner.run(_branch_body(RECOVERY))
    movement = _movement(runner.ctx, s)
    # helper_update merges into the live helper, so that is the base of the outcome
    return {"entered": True,
            "new_base": runner.ctx["new_base"],
            "state": runner.ctx["recovered_state"],
            "superseded": runner.ctx["recovery_superseded"],
            "log_extra": runner.ctx["log_extra"],
            "final": _resolved(runner.ctx,
                               s["live_helper"] if isinstance(s.get("live_helper"), dict)
                               else ctx["helper_json"],
                               movement["moves"]),
            **movement}


HYGIENE_FIELDS = ("win",)   # re-read from the live sensors on every recovery run


def assert_paired(s: dict, direction: str = "closing",
                  verdicts: dict | None = None, hygiene: tuple = HYGIENE_FIELDS):
    """Full-outcome comparison. `hygiene` names the declared recovery-only fields;
    everything else must match the live outcome (or, when live does not run,
    remain unchanged)."""
    live = run_live(s, direction, verdicts)
    recovery = run_recovery(s, verdicts)
    assert recovery["moves"] == live["moves"], (live, recovery)
    if live["moves"]:
        assert recovery["target"] == live["target"]
        assert recovery["tilt"] == live["tilt"]
        assert recovery["action_set"] == live["action_set"]
    for field, value in live["final"].items():
        if field in hygiene:
            continue
        assert recovery["final"][field] == value, (
            f"field {field!r}: live={value!r} recovery={recovery['final'][field]!r}")
    # the hygiene win field must match the live contact-handler outcome: the sensors
    expected_win = s["window"] if s["is_ventilation_enabled"] else s["helper"]["win"]
    assert recovery["final"]["win"] == expected_win
    return live, recovery


# ════════════════════════════════════════════════════════════════════════════
# The exact #656 regression, and its neighbours
# ════════════════════════════════════════════════════════════════════════════
class TestIssue656Regression:
    @pytest.mark.parametrize("brightness", ["6780", "7032"])
    def test_both_paths_reject_the_bright_evening_closing(self, brightness):
        s = scenario(brightness=brightness)
        live, recovery = assert_paired(s)
        assert live["entered"] is False
        assert recovery["new_base"] == "opn"
        assert recovery["moves"] is False

    def test_outage_mode_is_a_catch_up_for_a_mid_day_dropout(self):
        tpl = BP["variables"]["recovery_catch_up"]
        assert _render(tpl, {}, recovery_mode="outage", is_restart_run=False,
                       instance_activated=False,
                       trigger=types.SimpleNamespace(id="t_recovery")).strip() == "True"

    def test_both_paths_accept_once_it_is_dark(self):
        live, recovery = assert_paired(scenario(brightness="40"))
        assert live["entered"] and live["moves"] and live["target"] == 0
        assert recovery["final"]["bas"] == "cls" and recovery["final"]["ts_cls"] == "now"

    def test_both_paths_accept_at_the_ultimate_closing_time(self):
        live, recovery = assert_paired(scenario(is_time_down_late=True))
        assert live["moves"] and recovery["target"] == 0


# ════════════════════════════════════════════════════════════════════════════
# Environment modes
# ════════════════════════════════════════════════════════════════════════════
class TestEnvironmentParity:
    @pytest.mark.parametrize("brightness,closes", [
        ("70", False), ("65", False), ("60", True),
    ])
    def test_hysteresis_boundary(self, brightness, closes):
        live, _ = assert_paired(scenario(brightness=brightness, brightness_hysteresis=10))
        assert live["entered"] is closes

    @pytest.mark.parametrize("and_operator,closes", [(False, True), (True, False)])
    def test_and_or_operator(self, and_operator, closes):
        s = scenario(default_sun_sensor="sun.sun", is_sun_elevation_enabled=True,
                     current_sun_elevation=-3.0, use_and_operator=and_operator)
        live, _ = assert_paired(s)
        assert live["entered"] is closes


# ════════════════════════════════════════════════════════════════════════════
# #745: time control disabled - the environment thresholds are the schedule
# ════════════════════════════════════════════════════════════════════════════
class TestIssue745EnvironmentOnlySchedule:
    """Sun elevation fixed, up 0 deg / down -2 deg, no time windows. HA was down
    while the sun crossed -2 deg; t_close_5 was already true at attach."""

    def _s(self, elevation, **over):
        base = dict(is_time_control_disabled=True, is_time_field_enabled=False,
                    is_opening_phase=False, is_daytime_phase=True,
                    is_closing_phase=False, is_evening_phase=False,
                    is_brightness_enabled=False, is_sun_elevation_enabled=True,
                    default_sun_sensor="sun.sun", current_sun_elevation=elevation,
                    sun_elevation_down_current=-2.0, sun_elevation_up_current=0.0,
                    automation_resumed=True, is_restart_run=True)
        base.update(over)
        return scenario(**base)

    def test_the_restart_after_sunset_matches_the_swallowed_closing(self):
        live, recovery = assert_paired(self._s(-2.41))
        assert live["moves"] and live["target"] == 0
        assert recovery["new_base"] == "cls"
        assert recovery["final"]["bas"] == "cls" and recovery["final"]["ts_cls"] == "now"

    def test_a_reading_inside_the_band_is_not_a_closing(self):
        recovery = run_recovery(self._s(-1.02))
        assert recovery["new_base"] == "opn" and recovery["moves"] is False

    def test_daylight_leaves_the_open_cover_alone(self):
        recovery = run_recovery(self._s(12.0))
        assert recovery["new_base"] == "opn" and recovery["moves"] is False

    def test_the_restart_after_sunrise_matches_the_swallowed_opening(self):
        s = self._s(3.0, helper={"bas": "cls"}, current_position=0)
        live, recovery = assert_paired(s, "opening")
        assert live["moves"] and live["target"] == 100
        assert recovery["new_base"] == "opn"

    def test_a_dark_restart_leaves_the_closed_cover_alone(self):
        recovery = run_recovery(self._s(-20.0, helper={"bas": "cls"}, current_position=0))
        assert recovery["new_base"] == "cls" and recovery["moves"] is False

    def test_an_unavailable_sun_sensor_keeps_the_helper_base(self):
        recovery = run_recovery(self._s(None))
        assert recovery["new_base"] == "opn" and recovery["moves"] is False

    def test_the_closing_follows_the_catch_up_setting(self):
        """Hygiene-only runs (catch-up off, or 'outage' on a restart) still do
        not move the cover - and do not flip the base either."""
        recovery = run_recovery(self._s(-2.41, recovery_catch_up=False))
        assert recovery["new_base"] == "opn" and recovery["moves"] is False


# ════════════════════════════════════════════════════════════════════════════
# Manual override: direction-specific parity for caught-up transitions
# ════════════════════════════════════════════════════════════════════════════
class TestManualOverrideParity:
    def test_override_with_the_closing_ignore_option_advances_state_but_blocks_drive(self):
        s = scenario(brightness="40", helper={"man": 1},
                     override_flags={"opening": False, "closing": True,
                                     "ventilation": False, "shading": False})
        live, recovery = assert_paired(s)
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"
        assert live["final"]["man"] == recovery["final"]["man"] == 1
        assert live["moves"] is recovery["moves"] is False

    def test_override_without_ignore_options_drives_both_and_clears_man(self):
        """Live closes right over an unprotected manual position and clears man -
        the caught-up closing must do exactly the same, not conservatively hold."""
        s = scenario(brightness="40", helper={"man": 1})
        live, recovery = assert_paired(s)
        assert live["entered"] and live["moves"]
        assert live["final"]["man"] == 0 and recovery["final"]["man"] == 0

    def test_opening_override_cases(self):
        morning = dict(brightness="5000", is_opening_phase=True, is_daytime_phase=True,
                       is_closing_phase=False, is_evening_phase=False,
                       helper={"bas": "cls", "man": 1}, current_position=0)
        blocked = scenario(**morning,
                           override_flags={"opening": True, "closing": False,
                                           "ventilation": False, "shading": False})
        live, recovery = assert_paired(blocked, "opening")
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "opn"
        assert live["moves"] is recovery["moves"] is False
        allowed = scenario(**morning)
        live, recovery = assert_paired(allowed, "opening")
        assert live["moves"] and recovery["final"]["man"] == 0

    def test_an_expired_override_is_the_post_repair_reconciliation(self):
        """Recovery-only composition, deliberate: the reset the outage swallowed is
        applied first (man -> 0), then the flip proceeds. A live reset now enters
        this same reducer; only the historical ordering of events swallowed by an
        outage remains unknowable."""
        s = scenario(brightness="40", helper={"man": 1}, override_expired=True,
                     override_flags={"opening": False, "closing": True,
                                     "ventilation": False, "shading": False})
        recovery = run_recovery(s)
        assert recovery["final"]["bas"] == "cls"
        assert recovery["moves"] and recovery["final"]["man"] == 0

    def test_live_timeout_reconstructs_a_missed_daytime_opening(self):
        """#655 follow-up: a manual open must not be closed on timeout merely
        because the helper still carries yesterday's closed base. The explicit
        reset uses the schedule-aware recovery reducer even in `never` mode."""
        trigger = types.SimpleNamespace(id="t_reset_timeout")
        assert _render(
            _top_var("manual_reset_event"), {},
            helper_state_manual=True, trigger=trigger,
        ) == "True"
        assert _render(
            _top_var("recovery_catch_up"), {},
            manual_reset_event=True, override_expired=True, recovery_mode="never",
            trigger=trigger, instance_activated=False, is_restart_run=True,
        ) == "True"

        s = scenario(
            brightness="5000",
            is_opening_phase=False,
            is_daytime_phase=True,
            is_closing_phase=False,
            is_evening_phase=False,
            is_time_up_late=True,
            helper={"bas": "cls", "man": 1},
            current_position=100,
            override_expired=True,
            manual_reset_event=True,
            is_manual_reset_recovery_enabled=True,
        )
        reset = run_recovery(s, trigger_id="t_reset_timeout")
        assert reset["new_base"] == "opn"
        assert reset["state"] == "opn"
        assert reset["final"]["bas"] == "opn"
        assert reset["final"]["man"] == 0
        assert reset["moves"] is False

    def test_live_timeout_hands_back_to_a_still_open_schedule(self):
        """#668 is the intentional inverse of the stale-base bug: a reset ends
        manual ownership. If evening closing is not allowed yet, the still-open
        automatic target may therefore reopen a cover that was closed by hand."""
        s = scenario(
            brightness="5000",
            helper={"bas": "opn", "man": 1},
            current_position=0,
            override_expired=True,
            manual_reset_event=True,
            is_manual_reset_recovery_enabled=True,
            override_flags={"opening": True, "closing": False,
                            "ventilation": False, "shading": True},
            prevent_flags=dict(
                SCENARIO_DEFAULTS["prevent_flags"],
                opening_after_shading_end=True,
            ),
        )
        reset = run_recovery(s, trigger_id="t_reset_timeout")
        assert reset["new_base"] == "opn"
        assert reset["state"] == "opn"
        assert reset["target"] == 100
        assert reset["moves"] is True
        assert reset["final"]["man"] == 0

    def test_live_reset_does_not_drive_by_default(self):
        """auto_recover_after_manual_reset defaults to disabled: a reset clears
        the override and re-derives bas in the background (Invariant 15 state
        progress), but withholds the drive - matching CCA's behavior before the
        reset itself started driving the cover."""
        s = scenario(
            brightness="5000",
            is_opening_phase=False,
            is_daytime_phase=True,
            is_closing_phase=False,
            is_evening_phase=False,
            is_time_up_late=True,
            helper={"bas": "cls", "man": 1},
            current_position=0,
            override_expired=True,
            manual_reset_event=True,
        )
        reset = run_recovery(s, trigger_id="t_reset_timeout")
        assert reset["new_base"] == "opn"
        assert reset["final"]["bas"] == "opn"
        assert reset["final"]["man"] == 0
        assert reset["moves"] is False

    def test_live_reset_catches_up_a_shading_start_the_override_blocked(self):
        """#703: with 'Block automatic sun shading' selected, a matured shading
        start commits shd: 1 while the drive is suppressed (Invariant 15). The
        cover therefore rests at the manual position with the helper marked
        shaded. Return-to-target enabled: the reset is the reconciliation edge
        and drives to the shading position. Default (disabled): the reset only
        clears man - the shading stays recorded, nothing moves, and no new
        shading start will fire because the state already advanced."""
        blocked = dict(
            brightness="5000",
            is_opening_phase=False,
            is_daytime_phase=True,
            is_closing_phase=False,
            is_evening_phase=False,
            is_time_up_late=True,
            helper={"bas": "opn", "shd": 1, "man": 1},
            current_position=100,
            override_expired=True,
            manual_reset_event=True,
            override_flags={"opening": False, "closing": False,
                            "ventilation": False, "shading": True},
        )
        enabled = run_recovery(scenario(**blocked, is_manual_reset_recovery_enabled=True),
                               trigger_id="t_reset_timeout")
        assert enabled["state"] == "shd"
        assert enabled["moves"] is True
        assert enabled["target"] == POSITIONS["shading_position"]
        assert enabled["action_set"] == "shading_start"
        assert enabled["final"]["shd"] == 1
        assert enabled["final"]["man"] == 0

        default = run_recovery(scenario(**blocked), trigger_id="t_reset_timeout")
        assert default["state"] == "shd"
        assert default["moves"] is False
        assert default["final"]["shd"] == 1
        assert default["final"]["man"] == 0

    def test_live_reset_enabled_still_wont_open_without_an_opening_schedule(self):
        """Issue #553 class: even with the new switch enabled, a reset must never
        MOVE a cover for which neither an opening nor a closing automation exists.
        Since the #673 mirror the evening base state syncs to 'cls' even here (the
        schedule phases own the state), so the reset's target is now the night
        'cls' - unowned, therefore held by closing_ownership_hold instead of
        manual_reset_recovery_hold. The user-facing outcome is identical: no
        movement, override cleared."""
        s = scenario(
            brightness="40",
            is_up_enabled=False,
            is_down_enabled=False,
            is_opening_scheduled=False,
            is_closing_scheduled=False,
            helper={"bas": "opn", "man": 1},
            current_position=0,
            override_expired=True,
            manual_reset_event=True,
            is_manual_reset_recovery_enabled=True,
        )
        reset = run_recovery(s, trigger_id="t_reset_timeout")
        assert reset["new_base"] == "cls"
        assert reset["state"] == "cls"
        assert reset["moves"] is False
        assert reset["final"]["man"] == 0
        assert reset["moves"] is False

    def test_recovery_catch_up_requires_override_expired_for_a_manual_reset(self):
        """A manual change inside the reset's own tolerance window has not
        actually expired yet: catch-up (and therefore any drive) must wait
        rather than race the timestamp, even outside 'never' recovery mode."""
        trigger = types.SimpleNamespace(id="t_reset_fixedtime")
        assert _render(
            _top_var("recovery_catch_up"), {},
            manual_reset_event=True, override_expired=False, recovery_mode="never",
            trigger=trigger, instance_activated=False, is_restart_run=True,
        ) == "False"
        assert _render(
            _top_var("recovery_catch_up"), {},
            manual_reset_event=True, override_expired=True, recovery_mode="never",
            trigger=trigger, instance_activated=False, is_restart_run=True,
        ) == "True"

    def test_reset_hold_ignores_the_553_guard_for_a_live_force_target(self):
        """recovered_state == 'opn' can mean the #553 resting default OR a live
        Force-Open target (recovered_state mirrors live_force first). Only the
        former is an ownerless resting state; a Force target has a live owner
        and must not be held back by the opening-schedule guard."""
        template = _branch_var("Recovery after restart", "manual_reset_recovery_hold")
        assert _render(
            template, {},
            manual_reset_event=True, is_manual_reset_recovery_enabled=True,
            recovered_state="opn", is_opening_scheduled=False, live_force="opn",
        ) == "False"
        assert _render(
            template, {},
            manual_reset_event=True, is_manual_reset_recovery_enabled=True,
            recovered_state="opn", is_opening_scheduled=False, live_force="non",
        ) == "True"

    def test_log_user_names_the_withheld_reset_instead_of_implying_a_move(self):
        """When the reset's drive is withheld, the cover-facing logbook line must
        not read as if a movement happened ('back to: open')."""
        template = _branch_var("Recovery after restart", "recovery_verdict")
        assert _branch_var("Recovery after restart", "log_user") == "{{ recovery_verdict }}"
        labels = _action_var("state_labels")
        assert _render(
            template, {},
            manual_reset_event=True, override_expired=True,
            manual_reset_recovery_hold=True,
            recovered_state="opn", instance_activated=False, state_labels=labels,
        ) == "manual override reset, control returned to automation"
        assert _render(
            template, {},
            manual_reset_event=True, override_expired=True,
            manual_reset_recovery_hold=False,
            recovered_state="cls", instance_activated=False, state_labels=labels,
        ) == f"manual override reset, back to: {labels['cls']}"

    def test_log_user_names_the_premature_reset_instead_of_claiming_one(self):
        """A reset trigger firing while the override has not expired by the strict
        rule (a manual change inside the reset's own tolerance window) runs
        hygiene-only and keeps man set: the line must not claim a reset happened."""
        template = _branch_var("Recovery after restart", "recovery_verdict")
        assert _branch_var("Recovery after restart", "log_user") == "{{ recovery_verdict }}"
        labels = _action_var("state_labels")
        assert _render(
            template, {},
            manual_reset_event=True, override_expired=False,
            manual_reset_recovery_hold=False,
            recovered_state="opn", instance_activated=False, state_labels=labels,
        ) == "manual override kept, it has not expired yet"


# ════════════════════════════════════════════════════════════════════════════
# Once-a-day guards
# ════════════════════════════════════════════════════════════════════════════
class TestOncePerDayParity:
    def test_a_second_closing_of_the_day_blocks_both(self):
        closed_at = NOW.replace(hour=18, minute=0).timestamp()
        s = scenario(brightness="40",
                     prevent_flags=dict(SCENARIO_DEFAULTS["prevent_flags"],
                                        closing_multiple_times=True),
                     helper_ts_close=closed_at, helper_ts_man=closed_at + 600)
        live, recovery = assert_paired(s)
        assert live["entered"] is False and recovery["final"]["bas"] == "opn"

    def test_a_second_opening_of_the_day_blocks_both(self):
        s = scenario(brightness="5000", is_opening_phase=True, is_daytime_phase=True,
                     is_closing_phase=False, is_evening_phase=False,
                     helper={"bas": "cls"}, current_position=0,
                     prevent_flags=dict(SCENARIO_DEFAULTS["prevent_flags"],
                                        opening_multiple_times=True),
                     helper_ts_open=NOW_TS - 3600, helper_ts_man=NOW_TS - 600)
        live, recovery = assert_paired(s, "opening")
        assert live["entered"] is False and recovery["final"]["bas"] == "cls"


# ════════════════════════════════════════════════════════════════════════════
# Windows: the ventilation condition, the lockout paths
# ════════════════════════════════════════════════════════════════════════════
class TestWindowParity:
    def test_full_window_lockout_overrules_opening_manual_and_resident(self):
        s = scenario(
            brightness="5000", is_opening_phase=True, is_daytime_phase=True,
            is_closing_phase=False, is_evening_phase=False,
            window="opn", current_position=40, state_resident=True,
            resident_config=[], helper={"bas": "cls", "man": 1},
            override_flags={"opening": True, "closing": False,
                            "ventilation": False, "shading": False},
        )
        live, recovery = assert_paired(s, "opening")
        assert live["moves"] and recovery["moves"]
        assert live["target"] == recovery["target"] == 100

    def test_recovery_lockout_overrules_closing_manual_and_resident(self):
        s = scenario(
            brightness="40", window="opn", current_position=40,
            state_resident=True, resident_config=[], helper={"man": 1},
            override_flags={"opening": False, "closing": True,
                            "ventilation": True, "shading": False},
        )
        recovery = run_recovery(s)
        assert recovery["state"] == "lock"
        assert recovery["moves"] and recovery["target"] == 100

    def test_tilted_window_goes_to_ventilation_in_both_paths(self):
        live, recovery = assert_paired(scenario(
            brightness="40", window="tlt",
            is_cover_tilt_enabled_and_possible=True,
        ))
        assert live["moves"] and live["target"] == 50
        assert recovery["state"] == "vnt" and recovery["tilt"] == 60
        assert recovery["action_set"] == "ventilate"

    def test_refused_ventilation_condition_closes_both_paths(self):
        """THE regression the hand-written oracle hid: with auto_ventilate_condition
        false the live closing falls through its ventilation leaf and closes fully.
        The recovery used to bypass the condition (the cascade cannot evaluate
        !input) and drove to the ventilation position instead. It now evaluates the
        SAME anchored condition node and falls back to the same target."""
        verdicts = dict(DEFAULT_VERDICTS, auto_ventilate_condition=False)
        s = scenario(brightness="40", window="tlt")
        live, recovery = assert_paired(s, verdicts=verdicts)
        assert live["entered"] and live["moves"] and live["target"] == 0
        assert recovery["state"] == "cls"
        assert recovery["target"] == 0 and recovery["action_set"] == "down"

    def test_tilted_lockout_option_holds_both_paths(self):
        s = scenario(brightness="40", window="tlt", lockout_tilted_when_closing=True)
        live, recovery = assert_paired(s)
        assert live["entered"] and live["moves"] is False
        assert recovery["moves"] is False
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"

    def test_tilted_lockout_option_holds_even_with_the_condition_refused(self):
        """C-A sits BEFORE the ventilation leaf and never evaluates the condition -
        the masked cascade ('cls') must not lower the cover onto the tilted window."""
        verdicts = dict(DEFAULT_VERDICTS, auto_ventilate_condition=False)
        s = scenario(brightness="40", window="tlt", lockout_tilted_when_closing=True)
        live, recovery = assert_paired(s, verdicts=verdicts)
        assert live["moves"] is False and recovery["moves"] is False

    def test_open_window_lockout_records_the_closing_in_both_paths(self):
        """Live C-A: status only. The recovery reconciles the position to the lockout
        target - the outcome the (equally swallowed) contact-opened handler
        establishes; at the lockout position the two paths are identical. The win
        marker difference is the declared hygiene field (sensor truth vs. C-A's
        'opn' stamp - here both are 'opn')."""
        s = scenario(brightness="40", window="opn")
        live, recovery = assert_paired(s)
        assert live["entered"] and live["moves"] is False
        assert recovery["state"] == "lock" and recovery["moves"] is False
        assert live["final"]["win"] == recovery["final"]["win"] == "opn"

    def test_open_window_away_from_lockout_position_is_reconciled(self):
        """DOCUMENTED recovery-only step (recovery-parity.md): with the cover away
        from the lockout position, the live closing leaves it (the contact event
        already ran, live) while the recovery catches that swallowed contact-handler
        movement up. Same target the contact handler drives to."""
        s = scenario(brightness="40", window="opn", current_position=40)
        recovery = run_recovery(s)
        assert recovery["state"] == "lock"
        assert recovery["moves"] and recovery["target"] == 100
        contact = _branch("Contact sensor state changed")
        lockout_leaf = next(
            b for step in contact["sequence"] if isinstance(step, dict) and "choose" in step
            for b in step["choose"] if "Full ventilation (lockout)" in str(b.get("alias", "")))
        assert lockout_leaf is not None   # the live handler that owns this movement

    def test_refused_ventilation_condition_does_not_recover_to_lockout(self):
        """The live contact-opened leaf is gated by the user's ventilation
        condition. Recovery must not perform the movement that leaf refused."""
        verdicts = dict(DEFAULT_VERDICTS, auto_ventilate_condition=False)
        s = scenario(brightness="40", window="opn", current_position=40)
        live, recovery = assert_paired(s, verdicts=verdicts)
        assert live["entered"] and live["moves"] is False
        assert recovery["state"] == "lock"
        assert recovery["moves"] is False


# ════════════════════════════════════════════════════════════════════════════
# Shading interplay
# ════════════════════════════════════════════════════════════════════════════
class TestShadingParity:
    def test_closing_shortcut_clears_shading_and_pending(self):
        s = scenario(
            brightness="40", current_position=0, live_force="cls",
            helper={"bas": "opn", "frc": "cls", "shd": 1, "pnd": "beg"},
            helper_ts_pending_due=NOW_TS + 600,
            helper_ts_pending_arm=NOW_TS - 60,
        )
        live = run_live(s, "closing")
        assert live["entered"] and live["moves"] is False
        assert live["final"]["bas"] == "cls"
        assert live["final"]["shd"] == 0
        assert live["final"]["pnd"] == "non"
        assert live["final"]["ts_due"] == live["final"]["ts_arm"] == 0

    def test_refused_ventilation_condition_does_not_remove_the_shading_floor(self):
        """The live shading-start floor has no auto_ventilate_condition gate.
        A global recovery mask must therefore not turn its VENT target into SHD."""
        verdicts = dict(DEFAULT_VERDICTS, auto_ventilate_condition=False)
        s = scenario(brightness="40", window="tlt",
                     helper={"bas": "cls", "shd": 1},
                     current_position=50)
        recovery = run_recovery(s, verdicts)
        assert recovery["new_base"] == "cls"
        assert recovery["state"] == "vnt"
        assert recovery["moves"] is False

    def test_a_caught_up_closing_ends_the_shading_in_both_paths(self):
        s = scenario(brightness="40", helper={"shd": 1},
                     current_position=20)
        live, recovery = assert_paired(s)
        assert live["moves"] and live["target"] == 0
        assert recovery["state"] == "cls"
        assert live["final"]["shd"] == recovery["final"]["shd"] == 0
        assert live["final"]["pnd"] == recovery["final"]["pnd"] == "non"

    def test_a_caught_up_closing_drops_an_armed_pending_like_live_does(self):
        s = scenario(brightness="40", helper={"pnd": "beg"},
                     helper_ts_pending_due=NOW_TS + 600,
                     helper_ts_pending_arm=NOW_TS - 60)
        live, recovery = assert_paired(s)
        assert live["final"]["pnd"] == recovery["final"]["pnd"] == "non"
        assert live["final"]["ts_due"] == recovery["final"]["ts_due"] == 0
        assert live["final"]["ts_arm"] == recovery["final"]["ts_arm"] == 0

    def test_prevent_lowering_when_shaded_holds_both_paths(self):
        s = scenario(brightness="40", helper={"shd": 1}, current_position=20,
                     close_position=30, effective_shading_position=20,
                     prevent_flags=dict(SCENARIO_DEFAULTS["prevent_flags"],
                                        lowering_when_closing_if_shaded=True))
        live, recovery = assert_paired(s)
        assert live["entered"] and live["moves"] is False
        assert recovery["moves"] is False
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"

    def test_prevent_higher_position_closing_holds_both_paths(self):
        s = scenario(brightness="40", current_position=10, close_position=30,
                     prevent_flags=dict(SCENARIO_DEFAULTS["prevent_flags"],
                                        higher_position_closing=True))
        live, recovery = assert_paired(s)
        assert live["moves"] is False and recovery["moves"] is False


# ════════════════════════════════════════════════════════════════════════════
# Opening parity
# ════════════════════════════════════════════════════════════════════════════
class TestOpeningParity:
    def _morning(self, **over):
        base = dict(brightness="40", is_opening_phase=True, is_daytime_phase=True,
                    is_closing_phase=False, is_evening_phase=False,
                    helper={"bas": "cls"}, current_position=0)
        base.update(over)
        return scenario(**base)

    def test_a_dark_morning_blocks_both(self):
        live, recovery = assert_paired(self._morning(), "opening")
        assert live["entered"] is False and recovery["final"]["bas"] == "cls"

    def test_a_bright_morning_opens_both(self):
        live, recovery = assert_paired(self._morning(brightness="5000"), "opening")
        assert live["moves"] and live["target"] == 100
        assert recovery["final"]["bas"] == "opn"
        assert recovery["final"]["ts_opn"] == live["final"]["ts_opn"] == "now"
        assert recovery["action_set"] == "up"

    def test_the_ultimate_opening_time_opens_both(self):
        live, recovery = assert_paired(self._morning(is_time_up_late=True), "opening")
        assert live["moves"] and recovery["moves"]

    def test_an_active_shading_moves_both_paths_to_the_shading_position(self):
        """Live O-C ('Shading detected') and the recovery keep shd and drive to the
        shading position instead of opening."""
        s = self._morning(brightness="5000", helper={"bas": "cls", "shd": 1},
                          current_position=0)
        live, recovery = assert_paired(s, "opening")
        assert live["moves"] and live["target"] == 20
        assert recovery["state"] == "shd" and recovery["target"] == 20
        assert live["final"]["shd"] == recovery["final"]["shd"] == 1

    def test_a_resident_blocked_opening_does_not_become_a_closing_drive(self):
        """Live only records the opening edge; recovery also repairs the
        resident/privacy target whose event may have been swallowed."""
        s = self._morning(brightness="5000", state_resident=True,
                          resident_config=[], current_position=100)
        live = run_live(s, "opening")
        recovery = run_recovery(s)
        assert live["entered"] and live["moves"] is False
        assert recovery["state"] == "cls"
        assert recovery["moves"] and recovery["target"] == 0

    def test_an_open_window_still_uses_the_opening_lockout_target(self):
        """The user ventilation condition blocks lockout actuation in both
        paths, while the background opening and window state still progress."""
        verdicts = dict(DEFAULT_VERDICTS, auto_ventilate_condition=False)
        s = self._morning(brightness="5000", window="opn", current_position=40)
        live, recovery = assert_paired(s, "opening", verdicts)
        assert live["moves"] is False
        assert recovery["state"] == "lock"
        assert recovery["moves"] is False


class TestIssue673MorningOpeningUnchecked:
    """#673: with Evening Closing configured but Morning Opening unchecked, the
    evening 'cls' had no writer that ever expired it - the helper stayed 'cls'
    all day and every reconciliation (override reset, shading end, recovery)
    replayed the stale closed target. The opening-time trigger now syncs the
    base state to 'opn' WITHOUT a movement, in the live branch and the recovery
    flip alike."""

    def _morning(self, **over):
        base = dict(brightness="5000", is_opening_phase=True, is_daytime_phase=True,
                    is_closing_phase=False, is_evening_phase=False,
                    is_up_enabled=False, is_opening_scheduled=False,
                    helper={"bas": "cls"}, current_position=100)
        base.update(over)
        return scenario(**base)

    def test_the_day_start_expires_the_evening_cls_without_a_movement(self):
        live, recovery = assert_paired(self._morning(), "opening")
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "opn"
        assert live["final"]["ts_opn"] == recovery["final"]["ts_opn"] == "now"
        assert live["moves"] is False and recovery["moves"] is False

    def test_a_cover_away_from_the_open_position_still_only_syncs(self):
        """The missing drive is the feature gate, not the position tolerance."""
        live, recovery = assert_paired(self._morning(current_position=50), "opening")
        assert live["final"]["bas"] == recovery["final"]["bas"] == "opn"
        assert live["moves"] is False and recovery["moves"] is False

    def test_a_manual_override_survives_the_state_sync(self):
        s = self._morning(helper={"bas": "cls", "man": 1})
        live, recovery = assert_paired(s, "opening")
        assert live["final"]["man"] == recovery["final"]["man"] == 1
        assert live["final"]["bas"] == recovery["final"]["bas"] == "opn"

    def test_a_dark_morning_still_refuses_the_flip(self):
        """Environment gates keep gating the sync flip. (The cover rests at the
        close position here: a pure reposition to an unchanged base is
        established recovery-only motion and not this scenario's subject.)"""
        s = self._morning(brightness="40", current_position=0)
        live, recovery = assert_paired(s, "opening")
        assert live["entered"] is False
        assert recovery["final"]["bas"] == "cls"
        assert recovery["moves"] is False

    def test_with_the_feature_enabled_the_same_morning_drives(self):
        s = self._morning(is_up_enabled=True, is_opening_scheduled=True,
                          current_position=0)
        live, recovery = assert_paired(s, "opening")
        assert live["moves"] and live["target"] == 100
        assert recovery["moves"] and recovery["target"] == 100

    def test_a_live_force_open_keeps_its_recovery_drive(self):
        """R3-style overlay: the force target's catch-up movement is
        force-owned and must not be held by the unchecked Morning Opening."""
        s = self._morning(current_position=50, live_force="opn",
                          helper={"bas": "cls", "frc": "opn"})
        live = run_live(s, "opening")
        recovery = run_recovery(s)
        assert live["entered"] and live["moves"] is False
        assert recovery["state"] == "opn"
        assert recovery["moves"] and recovery["target"] == 100

    def test_a_tilted_window_reconciles_the_vent_floor_in_recovery_only(self):
        """Deliberate R3 deviation: without an opening automation the VENT floor
        stays in charge (#553); live only records the flip and leaves actuation
        to the contact event, recovery repairs the currently effective overlay."""
        s = self._morning(window="tlt")
        live = run_live(s, "opening")
        recovery = run_recovery(s)
        assert live["entered"] and live["moves"] is False
        assert live["final"]["bas"] == "opn"
        assert recovery["state"] == "vnt"
        assert recovery["moves"] and recovery["target"] == 50


class TestIssue713OwnerlessOpenReposition:
    """#713 (Bug Pattern BB): a t_recovery reaching a shading-only or opens-by-hand
    instance (no opening automation) found bas == 'opn' - the init default, or the
    #673 state-only sync of the opening time - on a cover still closed from the
    evening, and drove it open. Live has no counterpart: nothing ever drives that
    target. opening_ownership_hold mirrors closing_ownership_hold and the #695
    reconcilers: the state stays, the movement is withheld."""

    def _daytime(self, **over):
        base = dict(brightness="5000", is_opening_phase=True, is_daytime_phase=True,
                    is_closing_phase=False, is_evening_phase=False,
                    is_up_enabled=False, is_opening_scheduled=False,
                    helper={"bas": "opn"}, current_position=0)
        base.update(over)
        return scenario(**base)

    def test_the_unowned_open_target_is_state_only(self):
        recovery = run_recovery(self._daytime())
        assert recovery["new_base"] == "opn" and recovery["state"] == "opn"
        assert recovery["moves"] is False
        assert recovery["final"]["bas"] == "opn"
        # ... and live agrees: the opening-time run of the same morning only syncs
        live = run_live(self._daytime(), "opening")
        assert live["entered"] and live["moves"] is False

    def test_the_time_control_disabled_resting_default(self):
        """The #553 class proper: no time axis, bas never left its init value."""
        s = self._daytime(is_time_control_disabled=True, is_time_field_enabled=False,
                          is_opening_phase=False)
        recovery = run_recovery(s)
        assert recovery["state"] == "opn"
        assert recovery["moves"] is False

    def test_an_opening_automation_owns_the_same_reposition(self):
        s = self._daytime(is_up_enabled=True, is_opening_scheduled=True)
        recovery = run_recovery(s)
        assert recovery["moves"] and recovery["target"] == 100
        assert recovery["action_set"] == "up"

    def test_a_live_force_open_keeps_its_authority(self):
        s = self._daytime(live_force="opn", helper={"bas": "opn", "frc": "opn"})
        recovery = run_recovery(s)
        assert recovery["state"] == "opn"
        assert recovery["moves"] and recovery["target"] == 100

    def test_the_vent_floor_keeps_its_authority(self):
        """Without an opening automation the VENT floor is in charge (#553): the
        hold is scoped to the 'opn' target, overlay targets still reconcile."""
        recovery = run_recovery(self._daytime(window="tlt"))
        assert recovery["state"] == "vnt"
        assert recovery["moves"] and recovery["target"] == 50

    def test_the_hygiene_still_runs(self):
        """The hold withholds the movement only: a stale shading is still dropped
        and the helper is still written (Invariant 15)."""
        s = self._daytime(stale_day=True, helper={"bas": "opn", "shd": 1})
        recovery = run_recovery(s)
        assert recovery["state"] == "opn"
        assert recovery["moves"] is False
        assert recovery["final"]["shd"] == 0

    def test_the_manual_reset_is_held_by_the_same_rule(self):
        """The opted-in reset used to be the only re-position with this guard
        (manual_reset_recovery_hold); it keeps its outcome under the shared hold."""
        s = self._daytime(helper={"bas": "opn", "man": 1}, override_expired=True,
                          manual_reset_event=True, is_manual_reset_recovery_enabled=True)
        recovery = run_recovery(s, trigger_id="t_reset_timeout")
        assert recovery["state"] == "opn"
        assert recovery["moves"] is False
        assert recovery["final"]["man"] == 0


class TestIssue673EveningClosingUnchecked:
    """#673 mirror: with an opening automation configured but Evening Closing
    unchecked, the day 'opn' had no writer that ever expired it - after a
    manual evening close every reconciliation replayed the stale open target
    (up to reopening the cover in the middle of the night). The closing-time
    trigger now syncs the base state to 'cls' WITHOUT a movement, and every
    automatic drive toward the close position gates on the ownership rule
    (closing_target_owned), so the unowned night 'cls' never closes a
    deliberately open cover either."""

    def _evening(self, **over):
        base = dict(brightness="40", is_down_enabled=False,
                    is_closing_scheduled=False,
                    helper={"bas": "opn"}, current_position=100)
        base.update(over)
        return scenario(**base)

    def test_the_night_start_expires_the_day_opn_without_a_movement(self):
        live, recovery = assert_paired(self._evening(), "closing")
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"
        assert live["final"]["ts_cls"] == recovery["final"]["ts_cls"] == "now"
        assert live["moves"] is False and recovery["moves"] is False

    def test_with_the_feature_enabled_the_same_evening_drives(self):
        s = self._evening(is_down_enabled=True, is_closing_scheduled=True)
        live, recovery = assert_paired(s, "closing")
        assert live["moves"] and live["target"] == 0
        assert recovery["moves"] and recovery["target"] == 0

    def test_a_bright_evening_still_refuses_the_flip(self):
        s = self._evening(brightness="6780")
        live, recovery = assert_paired(s, "closing")
        assert live["entered"] is False
        assert recovery["final"]["bas"] == "opn"
        assert recovery["moves"] is False

    def test_a_manual_override_survives_the_state_sync(self):
        s = self._evening(helper={"bas": "opn", "man": 1})
        live, recovery = assert_paired(s, "closing")
        assert live["final"]["man"] == recovery["final"]["man"] == 1
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"

    def test_a_tilted_window_holds_the_vent_drive_in_both_paths(self):
        """The closing event's ventilation floor is closing-owned (unlike the
        opening side, where vnt is contact-owned and recovery reconciles it as
        R3): live C-B refuses its drive with the feature unchecked, and the
        recovery's caught_up_closing_hold vnt clause matches that decision."""
        s = self._evening(window="tlt")
        live, recovery = assert_paired(s, "closing")
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"
        assert live["moves"] is False and recovery["moves"] is False
        assert recovery["state"] == "vnt"

    def test_a_live_force_close_keeps_its_recovery_drive(self):
        s = self._evening(live_force="cls", helper={"bas": "opn", "frc": "cls"})
        live = run_live(s, "closing")
        recovery = run_recovery(s)
        assert live["entered"] and live["moves"] is False
        assert recovery["state"] == "cls"
        assert recovery["moves"] and recovery["target"] == 0

    def test_an_unowned_night_cls_never_repositions_the_cover(self):
        """The ownership hold also covers pure repositions: a restart at night
        with the synced (unowned) 'cls' leaves a deliberately open cover alone."""
        s = self._evening(helper={"bas": "cls"})
        recovery = run_recovery(s)
        assert recovery["state"] == "cls"
        assert recovery["moves"] is False

    def test_the_resident_privacy_close_keeps_its_authority(self):
        """closing_target_owned: a present resident with the closing trigger owns
        the close target even with Evening Closing unchecked - recovery still
        reconciles the privacy overlay (R3)."""
        s = self._evening(state_resident=True,
                          resident_config=["resident_closing_enabled"])
        recovery = run_recovery(s)
        assert recovery["state"] == "cls"
        assert recovery["moves"] and recovery["target"] == 0


# ════════════════════════════════════════════════════════════════════════════
# Force and pause
# ════════════════════════════════════════════════════════════════════════════
class TestForceAndPauseParity:
    def test_position_match_but_wrong_tilt_is_a_real_drive_in_both_paths(self):
        s = scenario(
            brightness="40", current_position=0, current_tilt_position=100,
            is_cover_tilt_enabled_and_possible=True,
        )
        live, recovery = assert_paired(s)
        assert live["moves"] and recovery["moves"]
        assert live["target"] == recovery["target"] == 0
        assert live["tilt"] == recovery["tilt"] == 0

    def test_matching_position_and_tilt_is_a_true_noop(self):
        s = scenario(
            brightness="40", current_position=0, current_tilt_position=0,
            is_cover_tilt_enabled_and_possible=True,
        )
        live, recovery = assert_paired(s)
        assert live["moves"] is recovery["moves"] is False

    def test_a_conflicting_force_suppresses_the_drive_in_both_paths(self):
        s = scenario(brightness="40", force_allows_close=False)
        live, recovery = assert_paired(s, hygiene=("win", "man"))
        assert live["entered"] and live["moves"] is False
        assert recovery["moves"] is False
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"

    def test_the_force_pause_suppresses_the_drive_in_both_paths(self):
        s = scenario(brightness="40", is_paused=True)
        live, recovery = assert_paired(s, hygiene=("win", "man"))
        assert live["moves"] is False and recovery["moves"] is False

    def test_an_active_force_wins_in_the_recovery_cascade(self):
        s = scenario(brightness="40", live_force="cls",
                     helper={"frc": "cls", "bas": "cls"})
        recovery = run_recovery(s)
        assert recovery["state"] == "cls"

    def test_a_caught_up_closing_does_not_execute_a_conflicting_force_target(self):
        """Recovery reconciles the current cascade, so a force that became
        active during the outage wins over the simultaneous base flip."""
        s = scenario(brightness="40", current_position=40, live_force="opn",
                     helper={"frc": "opn"}, force_allows_close=False)
        live = run_live(s, "closing")
        recovery = run_recovery(s)
        assert live["entered"] and live["moves"] is False
        assert recovery["state"] == "opn"
        assert recovery["moves"] and recovery["target"] == 100


# ════════════════════════════════════════════════════════════════════════════
# Resident overlay
# ════════════════════════════════════════════════════════════════════════════
class TestResidentParity:
    def test_privacy_closing_targets_close_in_both_cascades(self):
        s = scenario(brightness="40", state_resident=True,
                     resident_config=["resident_closing_enabled"])
        live, recovery = assert_paired(s)
        assert live["moves"] and live["target"] == 0
        assert recovery["state"] == "cls"


# ════════════════════════════════════════════════════════════════════════════
# Structural: the entry-condition shape is CLOSED
# ════════════════════════════════════════════════════════════════════════════
class TestClosedEntryStructure:
    """Whitelist, not blocklist: the live open/close entries and the recovery flip
    conditions must consist of EXACTLY the known terms. Any new inline business
    predicate - '{{ holiday_allows_closing }}' included - fails this test until it
    is routed through the shared projections (references/recovery-parity.md)."""

    def _flip_gate(self):
        from test_restart_recovery import _walk_steps
        return next(s for s in _walk_steps(_branch_body(RECOVERY))
                    if "additional condition" in str(s.get("alias", "")))

    def _flip(self, direction):
        return next(b for b in self._flip_gate()["choose"] if direction in b["alias"])

    # Neither entry carries its feature flag: the base transitions are state
    # progress that must survive an unchecked Morning Opening / Evening
    # Closing (#673); is_up_enabled / is_down_enabled gate only the
    # feature-owned drives inside the branches, and every other automatic
    # drive toward the close position gates on closing_target_owned.
    def test_the_live_opening_entry_is_exactly_the_known_shape(self):
        """#698: the opening entry carries no !input condition either - the
        user's opening condition is an effect gate evaluated inside the branch
        (up_condition_ok), so the state-only sub-branches run regardless."""
        conds = _branch("Check for opening")["conditions"]
        assert conds[0] == "{{ trigger.id is defined }}"
        assert "trigger.id | regex_match" in conds[1]
        assert conds[2:] == [
            "{{ base_gates.opening.once_ok }}",
            "{{ base_gates.opening.schedule_ok }}",
        ]

    def test_the_live_closing_entry_is_exactly_the_known_shape(self):
        """#698 mirror: the closing entry carries no !input condition either -
        the user's closing condition is an effect gate evaluated inside the
        branch (down_condition_ok), so the state-only sub-branches run
        regardless."""
        conds = _branch("Check for closing")["conditions"]
        assert conds[0] == "{{ trigger.id is defined }}"
        assert "trigger.id | regex_match" in conds[1]
        assert conds[2:] == [
            "{{ base_gates.closing.once_ok }}",
            "{{ base_gates.closing.schedule_ok }}",
        ]

    def test_the_closing_drives_are_feature_gated(self):
        """Counterpart of the flagless closing entry: both closing-owned drives
        (the normal closing and the tilted-window ventilation floor of the
        closing event) must keep the is_down_enabled gate (#673 mirror) and
        the user's closing condition (#698 mirror), evaluated once at the top
        of the branch."""
        closing = _branch("Check for closing")
        gate = closing["sequence"][0]
        assert gate["if"] == [{"condition": "auto_down_condition"}]
        assert gate["then"][0]["variables"]["down_condition_ok"] is True
        assert gate["else"][0]["variables"]["down_condition_ok"] is False
        dispatch = next(s for s in closing["sequence"]
                        if isinstance(s, dict) and "choose" in s)
        normal_will_drive = next(s for s in dispatch["default"]
                                 if isinstance(s, dict) and "variables" in s
                                 )["variables"]["will_drive"]
        assert "is_down_enabled and down_condition_ok" in normal_will_drive
        tilted = next(b for b in dispatch["choose"]
                      if "Move to ventilation position" in str(b.get("alias", "")))
        tilted_will_drive = next(s for s in tilted["sequence"]
                                 if isinstance(s, dict) and "variables" in s
                                 )["variables"]["will_drive"]
        assert "is_down_enabled and down_condition_ok" in tilted_will_drive

    def test_the_unowned_cls_drives_are_ownership_gated(self):
        """Every automatic drive that can target the close position outside the
        closing branch consumes the ownership rule (#673 mirror): the recovery
        (closing_ownership_hold), the window-closed return, the shading-end
        move, the force-disable return and the force-pause resume."""
        assert "closing_ownership_hold" in _branch_var(RECOVERY, "will_drive")
        blueprint_text = str(BP["actions"])
        for token in ("closing_target_owned", "is_closing_scheduled"):
            assert token in blueprint_text

    def test_the_normal_opening_drive_is_feature_gated(self):
        """The counterpart of the flagless opening entry: the drive itself must
        keep the is_up_enabled gate, otherwise removing the entry flag would turn
        the state sync back into an opening movement (#673)."""
        opening = _branch("Check for opening")
        dispatch = next(s for s in opening["sequence"]
                        if isinstance(s, dict) and "choose" in s)
        normal = next(b for b in dispatch["choose"]
                      if "Normal opening" in str(b.get("alias", "")))
        inner = next(s for s in normal["sequence"]
                     if isinstance(s, dict) and "choose" in s)
        will_drive = next(s for s in inner["default"]
                          if isinstance(s, dict) and "variables" in s
                          )["variables"]["will_drive"]
        assert "is_up_enabled" in will_drive
        # #698: the user's opening condition is the second effect gate of the
        # same drive, evaluated once at the top of the sub-branch
        assert "up_condition_ok" in will_drive
        gate = normal["sequence"][0]
        assert gate["if"] == [{"condition": "auto_up_condition"}]
        assert gate["then"][0]["variables"]["up_condition_ok"] is True
        assert gate["else"][0]["variables"]["up_condition_ok"] is False

    def test_the_opening_flip_is_exactly_the_known_shape(self):
        """#698: no !input condition on the opening flip - the base state
        advances, recovery_up_condition_hold withholds the drive."""
        conds = self._flip("opening")["conditions"]
        assert conds == [
            "{{ (recovery_catch_up or live_schedule_claim.opening) and recovered_base == 'opn' and helper_state_base != 'opn' }}",
            "{{ base_gates.opening.schedule_ok }}",
            "{{ base_gates.opening.once_ok }}",
        ]

    def test_the_closing_flip_is_exactly_the_known_shape(self):
        """#698 mirror: no !input condition on the closing flip - the base
        state advances, recovery_down_condition_hold withholds the drive."""
        conds = self._flip("closing")["conditions"]
        assert conds == [
            "{{ (recovery_catch_up or live_schedule_claim.closing) and recovered_base == 'cls' and helper_state_base != 'cls' }}",
            "{{ not is_evening_phase or base_gates.closing.schedule_ok }}",
            "{{ base_gates.closing.once_ok }}",
        ]

    def test_the_closing_condition_is_the_same_yaml_node_everywhere(self):
        """#698 mirror: the recovery anchors auto_down_condition before its
        flip; the live closing drives, the shading-end close target, the
        window-closed close return, the resident chains, the partial-ventilation
        pull-down and the reconciliation gate all alias that one node."""
        found = self._input_nodes("auto_down_condition")
        assert len(found) >= 7            # the anchor + at least 6 aliased consumers
        assert all(n is found[0] for n in found)
        recovery_step = next(s for s in _walk_steps(_branch_body(RECOVERY))
                             if "closing condition" in str(s.get("alias", "")))
        assert recovery_step["if"][0] is found[0]
        assert recovery_step["then"][0]["variables"]["recovered_down_ok"] is True
        assert recovery_step["else"][0]["variables"]["recovered_down_ok"] is False

    @staticmethod
    def _input_nodes(input_name):
        def nodes(node):
            if isinstance(node, dict):
                if node.get("condition") == input_name:
                    yield node
                for value in node.values():
                    yield from nodes(value)
            elif isinstance(node, list):
                for item in node:
                    yield from nodes(item)

        return list(nodes(BP["actions"]))

    def test_the_ventilate_condition_is_the_same_yaml_node_everywhere(self):
        """The recovery anchors auto_ventilate_condition; every live consumer must
        alias that node - a fresh `condition: !input auto_ventilate_condition`
        elsewhere would be a second, driftable copy."""
        found = self._input_nodes("auto_ventilate_condition")
        assert len(found) >= 8            # the anchor + at least 7 aliased consumers
        assert all(n is found[0] for n in found)

    def test_the_opening_condition_is_the_same_yaml_node_everywhere(self):
        """#698: the recovery anchors auto_up_condition before its flip; the live
        opening drive, the shading-end open target, the window-closed open
        return and the reconciliation gate all alias that one node."""
        found = self._input_nodes("auto_up_condition")
        assert len(found) >= 5            # the anchor + at least 4 aliased consumers
        assert all(n is found[0] for n in found)
        recovery_step = next(s for s in _walk_steps(_branch_body(RECOVERY))
                             if "opening condition" in str(s.get("alias", "")))
        assert recovery_step["if"][0] is found[0]

    def test_the_open_return_and_shading_end_honour_the_opening_condition(self):
        """#698: every reconciliation toward the open position outside the
        opening branch evaluates the user's opening condition at drive time -
        a refused condition holds the movement, never the state."""
        closed = _nested_branch("Window closed - Return to background state")
        gate = next(s for s in closed["sequence"]
                    if isinstance(s, dict) and "choose" in s)
        opn = next(b for b in gate["choose"] if "opening target" in b["alias"])
        assert opn["conditions"] == ["{{ return_target == 'opn' }}",
                                     {"condition": "auto_up_condition"}]
        assert gate["default"][0]["variables"]["return_condition_ok"] is False
        will_drive = next(s for s in closed["sequence"]
                          if isinstance(s, dict) and "variables" in s
                          )["variables"]["will_drive"]
        assert will_drive.strip().startswith("{{ return_condition_ok and")

        move = _nested_branch("Move cover after shading end - conditions still valid")
        gate = next(s for s in move["sequence"]
                    if isinstance(s, dict) and "choose" in s)
        opn = next(b for b in gate["choose"] if "opening target" in b["alias"])
        assert opn["conditions"] == ["{{ shading_end_state == 'opn' }}",
                                     {"condition": "auto_up_condition"}]
        cls = next(b for b in gate["choose"] if "closing target" in b["alias"])
        assert cls["conditions"] == ["{{ shading_end_state == 'cls' }}",
                                     {"condition": "auto_down_condition"}]
        other = next(b for b in gate["choose"] if "shading target" in b["alias"])
        assert "'opn'" in other["conditions"][0] and "'cls'" in other["conditions"][0]

        # closing mirror at the window-closed return and the resident chains
        closed_gate = next(s for s in closed["sequence"]
                           if isinstance(s, dict) and "choose" in s)
        cls = next(b for b in closed_gate["choose"] if "closing target" in b["alias"])
        assert cls["conditions"] == ["{{ return_target == 'cls' }}",
                                     {"condition": "auto_down_condition"}]
        leave = _nested_branch("Resident leaving (ON")
        leave_gate = next(s for s in _walk_steps(leave["sequence"])
                          if "Leave condition" in str(s.get("choose", [{}])[0].get("alias", "")))
        assert [b["conditions"] for b in leave_gate["choose"]] == [
            ["{{ leave_target == 'opn' }}", {"condition": "auto_up_condition"}],
            ["{{ leave_target == 'cls' }}", {"condition": "auto_down_condition"}],
            ["{{ leave_target not in ['opn', 'cls'] }}"],
        ]
        assert leave_gate["default"][0]["variables"]["leave_condition_ok"] is False
        leave_will_drive = next(s["variables"]["will_drive"] for s in _walk_steps(leave["sequence"])
                                if "will_drive" in s.get("variables", {})
                                and "leave_target" in str(s["variables"]["will_drive"]))
        assert "leave_condition_ok" in leave_will_drive
        arrive = _nested_branch("Resident arriving (OFF")
        arrive_gate = next(s for s in _walk_steps(arrive["sequence"])
                           if "Arrive condition" in str(s.get("choose", [{}])[0].get("alias", "")))
        assert arrive_gate["choose"][0]["conditions"] == [
            "{{ arrive_target == 'cls' }}", {"condition": "auto_down_condition"}]
        assert arrive_gate["default"][0]["variables"]["arrive_condition_ok"] is False
        arrive_will_drive = next(s["variables"]["will_drive"] for s in _walk_steps(arrive["sequence"])
                                 if "will_drive" in s.get("variables", {})
                                 and "arrive_target" in str(s["variables"]["will_drive"]))
        assert "arrive_condition_ok" in arrive_will_drive
        # the partial-ventilation pull-down toward an owned closing
        partial = _nested_branch("Window tilted - Partial ventilation")
        pull_down = next(c for c in partial["conditions"][-1]["or"]
                         if isinstance(c, dict) and "closing_target_owned" in str(c))
        assert pull_down["and"][-1] == {"condition": "auto_down_condition"}

        # the abort of a shading start that held the opening back (Bug Pattern
        # AY) reconciles to open behind the same gates - the user's opening
        # condition included
        abort = next(s for s in _walk_steps(BP["actions"])
                     if "Shading start abort" in str(s.get("alias", "")))
        assert abort["if"] == [{"condition": "auto_up_condition"}]
        assert abort["then"][0]["variables"]["abort_up_condition_ok"] is True
        assert abort["else"][0]["variables"]["abort_up_condition_ok"] is False
        abort_leaf = next(
            s for s in _walk_steps(BP["actions"])
            if "variables" in s
            and "abort_up_condition_ok" in str(s["variables"].get("will_drive", "")))
        assert "is_up_enabled and abort_up_condition_ok" in abort_leaf["variables"]["will_drive"]
        assert abort_leaf["variables"]["drive_plan"]["target"] == "{{ state_targets.opn.target | int }}"


# ════════════════════════════════════════════════════════════════════════════
# #698: the user's opening condition is an effect gate, not a flip gate
# ════════════════════════════════════════════════════════════════════════════
class TestIssue698OpeningConditionRefused:
    """#698: auto_up_condition used to gate the whole 'Check for opening' branch
    and the recovery's opening flip, so with the condition refused (vacation
    mode off, ...) the evening 'cls' had no writer that ever expired it - the
    #673 failure shape with a different cause: a cover opened by hand was closed
    again by the next reconciliation. The condition now withholds exactly the
    drives toward the open position, live and in recovery alike, while the base
    state advances at the opening time."""

    REFUSED = dict(DEFAULT_VERDICTS, auto_up_condition=False)

    def _morning(self, **over):
        base = dict(brightness="5000", is_opening_phase=True, is_daytime_phase=True,
                    is_closing_phase=False, is_evening_phase=False,
                    helper={"bas": "cls"}, current_position=0)
        base.update(over)
        return scenario(**base)

    def test_the_day_start_expires_the_evening_cls_without_a_movement(self):
        live, recovery = assert_paired(self._morning(), "opening", self.REFUSED)
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "opn"
        assert live["final"]["ts_opn"] == recovery["final"]["ts_opn"] == "now"
        assert live["moves"] is False and recovery["moves"] is False
        assert recovery["state"] == "opn"

    def test_with_the_condition_allowed_the_same_morning_drives(self):
        live, recovery = assert_paired(self._morning(), "opening")
        assert live["moves"] and live["target"] == 100
        assert recovery["moves"] and recovery["target"] == 100

    def test_a_hand_opened_cover_is_treated_as_open_for_the_day(self):
        """The issue's case: the cover was opened by hand, the condition is
        refused - the day state must still flip so shading end, override reset
        and recovery no longer replay the stale closed target."""
        live, recovery = assert_paired(self._morning(current_position=100),
                                       "opening", self.REFUSED)
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "opn"
        assert live["moves"] is False and recovery["moves"] is False

    def test_a_manual_override_survives_the_state_sync(self):
        s = self._morning(helper={"bas": "cls", "man": 1})
        live, recovery = assert_paired(s, "opening", self.REFUSED)
        assert live["final"]["man"] == recovery["final"]["man"] == 1
        assert live["final"]["bas"] == recovery["final"]["bas"] == "opn"

    def test_a_dark_morning_still_refuses_the_flip(self):
        s = self._morning(brightness="40")
        live, recovery = assert_paired(s, "opening", self.REFUSED)
        assert live["entered"] is False
        assert recovery["final"]["bas"] == "cls"
        assert recovery["moves"] is False

    def test_a_restart_reposition_never_opens_a_cover_the_condition_keeps_closed(self):
        """The V6 real-world report, second path: the base state is already
        'opn' (synced at the opening time), the cover rests closed, a restart at
        noon with the catch-up on must not open it while the condition refuses -
        and must, once the condition allows again."""
        s = self._morning(helper={"bas": "opn"})
        held = run_recovery(s, self.REFUSED)
        assert held["state"] == "opn"
        assert held["moves"] is False
        allowed = run_recovery(s)
        assert allowed["moves"] and allowed["target"] == 100

    def test_a_live_force_open_keeps_its_recovery_drive(self):
        """R3-style overlay: the force target's catch-up movement is
        force-owned and must not be held by the refused opening condition."""
        s = self._morning(current_position=50, live_force="opn",
                          helper={"bas": "cls", "frc": "opn"})
        live = run_live(s, "opening", self.REFUSED)
        recovery = run_recovery(s, self.REFUSED)
        assert live["entered"] and live["moves"] is False
        assert recovery["state"] == "opn"
        assert recovery["moves"] and recovery["target"] == 100

    def test_a_tilted_window_holds_the_open_target_in_both_paths(self):
        """With an opening automation configured the cascade projects a tilted
        window to 'opn' (base beats the vent floor); the refused condition
        withholds that drive in both paths."""
        s = self._morning(window="tlt")
        live, recovery = assert_paired(s, "opening", self.REFUSED)
        assert live["entered"] and live["moves"] is False
        assert recovery["state"] == "opn"
        assert recovery["moves"] is False

    def test_the_full_window_lockout_keeps_its_own_authority(self):
        """Mirror of #673: the lockout reconciliation is safety, gated by the
        ventilation condition, not by the opening condition."""
        s = self._morning(window="opn", current_position=40)
        live, recovery = assert_paired(s, "opening", self.REFUSED)
        assert live["moves"] and live["target"] == 100
        assert recovery["state"] == "lock"
        assert recovery["moves"] and recovery["target"] == 100


class TestIssue698ClosingConditionRefused:
    """#698 mirror: auto_down_condition used to gate the whole 'Check for
    closing cover' branch and the recovery's closing flip, so with the
    condition refused (party mode, Christmas lights) the day 'opn' had no
    writer that ever expired it - a cover closed by hand at night was reopened
    by the next reconciliation (the #677 shape). The condition now withholds
    exactly the drives toward the close position, live and in recovery alike,
    while the base state advances at the closing time."""

    REFUSED = dict(DEFAULT_VERDICTS, auto_down_condition=False)

    def _evening(self, **over):
        base = dict(brightness="40", helper={"bas": "opn"}, current_position=100)
        base.update(over)
        return scenario(**base)

    def test_the_night_start_expires_the_day_opn_without_a_movement(self):
        live, recovery = assert_paired(self._evening(), "closing", self.REFUSED)
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"
        assert live["final"]["ts_cls"] == recovery["final"]["ts_cls"] == "now"
        assert live["moves"] is False and recovery["moves"] is False
        assert recovery["state"] == "cls"

    def test_with_the_condition_allowed_the_same_evening_drives(self):
        live, recovery = assert_paired(self._evening(), "closing")
        assert live["moves"] and live["target"] == 0
        assert recovery["moves"] and recovery["target"] == 0

    def test_a_hand_closed_cover_is_treated_as_closed_for_the_night(self):
        live, recovery = assert_paired(self._evening(current_position=0),
                                       "closing", self.REFUSED)
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"
        assert live["moves"] is False and recovery["moves"] is False

    def test_a_manual_override_survives_the_state_sync(self):
        s = self._evening(helper={"bas": "opn", "man": 1})
        live, recovery = assert_paired(s, "closing", self.REFUSED)
        assert live["final"]["man"] == recovery["final"]["man"] == 1
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"

    def test_a_bright_evening_still_refuses_the_flip(self):
        s = self._evening(brightness="6780")
        live, recovery = assert_paired(s, "closing", self.REFUSED)
        assert live["entered"] is False
        assert recovery["final"]["bas"] == "opn"
        assert recovery["moves"] is False

    def test_a_restart_reposition_never_closes_a_cover_the_condition_keeps_open(self):
        """The base state is already 'cls' (synced at the closing time), the
        cover rests open: a restart at night with the catch-up on must not close
        it while the condition refuses - and must, once it allows again."""
        s = self._evening(helper={"bas": "cls"})
        held = run_recovery(s, self.REFUSED)
        assert held["state"] == "cls"
        assert held["moves"] is False
        allowed = run_recovery(s)
        assert allowed["moves"] and allowed["target"] == 0

    def test_a_live_force_close_keeps_its_recovery_drive(self):
        s = self._evening(live_force="cls", helper={"bas": "opn", "frc": "cls"})
        live = run_live(s, "closing", self.REFUSED)
        recovery = run_recovery(s, self.REFUSED)
        assert live["entered"] and live["moves"] is False
        assert recovery["state"] == "cls"
        assert recovery["moves"] and recovery["target"] == 0

    def test_a_tilted_window_holds_the_vent_floor_in_both_paths(self):
        """The closing event's ventilation floor is closing-owned (#673 mirror):
        live C-B refuses its drive with the condition refused, and the
        caught_up_closing_hold vnt clause matches that decision."""
        s = self._evening(window="tlt")
        live, recovery = assert_paired(s, "closing", self.REFUSED)
        assert live["entered"] is True
        assert live["final"]["bas"] == recovery["final"]["bas"] == "cls"
        assert live["moves"] is False and recovery["moves"] is False
        assert recovery["state"] == "vnt"

    def test_the_resident_privacy_close_honours_the_condition_too(self):
        """The privacy close is a closing movement: with the condition refused
        the recovery keeps the cover open, the state still says 'cls'."""
        s = self._evening(state_resident=True,
                          resident_config=["resident_closing_enabled"])
        live, recovery = assert_paired(s, "closing", self.REFUSED)
        assert live["moves"] is False and recovery["moves"] is False
        assert recovery["state"] == "cls"

    def test_the_closing_position_hold_is_shared(self):
        closing = _branch("Check for closing")
        nested = next(s["choose"] for s in closing["sequence"]
                      if isinstance(s, dict) and "choose" in s)
        live = next(b for b in nested if "Only status change" in str(b.get("alias", "")))
        assert live["conditions"] == ["{{ closing_position_hold }}"]
        from test_restart_recovery import _branch_var
        assert "closing_position_hold" in _branch_var(RECOVERY, "caught_up_closing_hold")

    def test_the_projections_are_defined_exactly_once(self):
        gates = _action_var("base_gates")
        for direction in ("opening", "closing"):
            assert set(gates[direction]) == {"override_ok", "once_ok", "schedule_ok"}


# ════════════════════════════════════════════════════════════════════════════
# #734: a stale shading-start pending was deferring an opening. The recovery
# clears it (hygiene is never gated on the catch-up opt-in), but clearing it
# must not drop the held-back open drive the way the shading execution's abort
# reconciles it. Without this the cover stayed at the manual position all day
# because `bas` already read 'opn' and no opening trigger fires again.
# ════════════════════════════════════════════════════════════════════════════
class TestIssue734StaleDeferredOpening:
    """Manual-override reset at 81 % with shading start plausible: the reset
    defers its opening to the shade-start pending. The pending only retries,
    and a restart clears it as stale on a hygiene-only run. The open target
    must still be reconciled."""

    MORNING_TS = int(NOW_TS - 8 * 3600)
    MANUAL_TS = int(NOW_TS - 2 * 3600)

    def _day(self, **over):
        base = dict(
            brightness="5000",
            is_opening_phase=False,
            is_daytime_phase=True,
            is_closing_phase=False,
            is_evening_phase=False,
            is_time_up_late=False,
            helper_ts_open=self.MORNING_TS,
            helper_ts_man=self.MANUAL_TS,
            current_position=81,
        )
        base.update(over)
        return scenario(**base)

    def test_the_reset_defers_the_open_drive_to_the_armed_pending(self):
        s = self._day(
            helper={"bas": "opn", "shd": 0, "pnd": "non", "man": 1},
            override_expired=True,
            manual_reset_event=True,
            is_manual_reset_recovery_enabled=True,
            shading_start_warranted=True,
        )
        reset = run_recovery(s, trigger_id="t_reset_timeout")
        assert reset["state"] == "opn"
        assert reset["moves"] is False
        assert reset["final"]["pnd"] == "beg"
        assert reset["final"]["ts_due"] == int(NOW_TS) + s["shading_waitingtime_start"]
        assert reset["final"]["bas"] == "opn"

    def test_clearing_the_stale_pending_reconciles_the_open_target(self):
        s = self._day(
            helper={"bas": "opn", "shd": 0, "pnd": "beg", "man": 0},
            helper_ts_pending_due=int(NOW_TS) - 420,
            helper_ts_pending_arm=int(NOW_TS) - 7300,
            recovery_catch_up=False,
            automation_resumed=True,
            is_restart_run=True,
            shading_start_warranted=False,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["pnd"] == "non"
        assert recovered["final"]["ts_due"] == 0
        assert recovered["state"] == "opn"
        assert recovered["moves"] is True
        assert recovered["target"] == 100
        assert recovered["action_set"] == "up"

    def test_the_cleared_pending_moves_nothing_when_the_cover_is_already_open(self):
        s = self._day(
            helper={"bas": "opn", "shd": 0, "pnd": "beg", "man": 0},
            helper_ts_pending_due=int(NOW_TS) - 420,
            helper_ts_pending_arm=int(NOW_TS) - 7300,
            current_position=100,
            recovery_catch_up=False,
            automation_resumed=True,
            is_restart_run=True,
            shading_start_warranted=False,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["pnd"] == "non"
        assert recovered["moves"] is False

    def test_a_live_manual_override_still_holds_the_cleared_pending(self):
        s = self._day(
            helper={"bas": "opn", "shd": 0, "pnd": "beg", "man": 1},
            helper_ts_pending_due=int(NOW_TS) - 420,
            helper_ts_pending_arm=int(NOW_TS) - 7300,
            recovery_catch_up=False,
            automation_resumed=True,
            is_restart_run=True,
            shading_start_warranted=False,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["pnd"] == "non"
        assert recovered["moves"] is False

    def test_hygiene_only_clears_even_a_still_warranted_start_and_reconciles_open(self):
        # Arming a fresh pending is a catch-up (gated on recovery_catch_up), so a
        # hygiene-only run clears the dead pending without re-arming it - and the
        # released opening is driven open instead of waiting for a trigger that will
        # not fire again (latching start conditions produce no new edge).
        s = self._day(
            helper={"bas": "opn", "shd": 0, "pnd": "beg", "man": 0},
            helper_ts_pending_due=int(NOW_TS) - 420,
            helper_ts_pending_arm=int(NOW_TS) - 7300,
            recovery_catch_up=False,
            automation_resumed=True,
            is_restart_run=True,
            shading_start_warranted=True,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["pnd"] == "non"
        assert recovered["moves"] is True and recovered["target"] == 100

    def test_a_caught_up_recovery_re_arms_a_warranted_start_instead_of_driving(self):
        s = self._day(
            helper={"bas": "opn", "shd": 0, "pnd": "beg", "man": 0},
            helper_ts_pending_due=int(NOW_TS) - 420,
            helper_ts_pending_arm=int(NOW_TS) - 7300,
            recovery_catch_up=True,
            shading_start_warranted=True,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["pnd"] == "beg"
        assert recovered["final"]["ts_due"] == int(NOW_TS) + s["shading_waitingtime_start"]
        assert recovered["moves"] is False

    def _stale_handoff(self, **over):
        base = dict(
            helper={"bas": "opn", "shd": 0, "pnd": "beg", "man": 0},
            helper_ts_pending_due=int(NOW_TS) - 420,
            helper_ts_pending_arm=int(NOW_TS) - 7300,
            recovery_catch_up=False,
            automation_resumed=True,
            is_restart_run=True,
            shading_start_warranted=False,
        )
        base.update(over)
        return self._day(**base)

    def test_no_handoff_after_the_closing_time(self):
        # The outage also swallowed the closing. A hygiene-only run never re-derives
        # bas, so it still reads 'opn' - the handoff must not open the cover at night.
        s = self._stale_handoff(
            current_position=0,
            brightness="10",
            is_daytime_phase=False,
            is_closing_phase=True,
            is_evening_phase=True,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["pnd"] == "non"
        assert recovered["final"]["bas"] == "opn"
        assert recovered["moves"] is False

    def test_no_handoff_when_opening_once_per_day_forbids_it(self):
        # Mirrors the live abort: opened today, moved by hand afterwards.
        s = self._stale_handoff(
            prevent_flags=dict(SCENARIO_DEFAULTS["prevent_flags"],
                               opening_multiple_times=True),
            helper_ts_open=int(NOW_TS) - 3 * 3600,
            helper_ts_man=int(NOW_TS) - 2 * 3600,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["pnd"] == "non"
        assert recovered["moves"] is False


# ════════════════════════════════════════════════════════════════════════════
# Issue #751 - a live opening/closing trigger claimed by the recovery gate.
# With the catch-up off ('never', or 'outage' on a restart) the claimed run was
# hygiene-only and its stop: consumed the trigger: the ultimate opening time
# fired once, into a resumed automation, and the cover stayed closed. A live
# schedule event is not a replay of the outage - its flip and drive run behind
# the shared live gates, whatever the catch-up setting says.
# ════════════════════════════════════════════════════════════════════════════
class TestIssue751LiveScheduleClaim:
    FLIP_FIELDS = ("bas", "shd", "pnd", "man", "ts_opn", "ts_cls", "ts_due", "ts_arm")

    def _late_morning(self, **over):
        base = dict(
            brightness="40",                # environment still refuses
            is_opening_phase=False, is_daytime_phase=True,
            is_closing_phase=False, is_evening_phase=False,
            is_time_up_late=True,
            helper={"bas": "cls"}, current_position=0,
            recovery_catch_up=False, automation_resumed=True, is_restart_run=True,
        )
        base.update(over)
        return scenario(**base)

    def _evening(self, **over):
        base = dict(
            brightness="10", is_time_down_late=True,
            helper={"bas": "opn"}, current_position=100,
            recovery_catch_up=False, automation_resumed=True, is_restart_run=True,
        )
        base.update(over)
        return scenario(**base)

    def _assert_like_live(self, s, direction, trigger_id):
        live = run_live(s, direction)
        claimed = run_recovery(s, trigger_id=trigger_id)
        assert live["entered"] and live["moves"]
        assert claimed["moves"] and claimed["target"] == live["target"]
        assert claimed["action_set"] == live["action_set"]
        for field in self.FLIP_FIELDS:
            assert claimed["final"][field] == live["final"][field], field
        return claimed

    @pytest.mark.parametrize("trigger_id,opening,closing", [
        ("t_open_1", True, False), ("t_open_2", True, False),
        ("t_open_5", True, False), ("t_close_2", False, True),
        ("t_calendar_event_start", True, True),
        ("t_recovery", False, False), ("t_automation_reloaded", False, False),
        ("t_shading_start_pending_1", False, False), ("t_reset_timeout", False, False),
    ])
    def test_the_claim_matches_exactly_the_live_entry_ids(self, trigger_id, opening, closing):
        claim = Runner({"trigger": types.SimpleNamespace(id=trigger_id)}, {}, {}).render(
            _top_var("live_schedule_claim"))
        assert claim == {"opening": opening, "closing": closing}

    def test_the_claimed_ultimate_opening_opens_like_live(self):
        """The exact #751 trace: t_open_2 at the late time, catch-up 'never'."""
        claimed = self._assert_like_live(self._late_morning(), "opening", "t_open_2")
        assert claimed["new_base"] == "opn" and claimed["target"] == 100

    def test_the_claimed_ultimate_closing_closes_like_live(self):
        claimed = self._assert_like_live(self._evening(), "closing", "t_close_2")
        assert claimed["new_base"] == "cls" and claimed["target"] == 0

    def test_a_recovery_prompt_stays_hygiene_only(self):
        """Only a live schedule event earns the flip - the resume prompt itself
        still honours the catch-up setting."""
        for trigger_id in ("t_recovery", "t_automation_reloaded"):
            run = run_recovery(self._late_morning(), trigger_id=trigger_id)
            assert run["new_base"] == "cls" and run["moves"] is False

    def test_the_live_gates_still_refuse_an_early_dark_morning(self):
        s = self._late_morning(is_opening_phase=True, is_time_up_late=False)
        assert run_live(s, "opening")["entered"] is False
        claimed = run_recovery(s, trigger_id="t_open_1")
        assert claimed["new_base"] == "cls" and claimed["moves"] is False

    def test_the_claim_is_direction_bound(self):
        """A claimed closing trigger never opens (and vice versa), even when the
        schedule says the other base."""
        opened = run_recovery(self._late_morning(), trigger_id="t_close_5")
        assert opened["new_base"] == "cls" and opened["moves"] is False
        closed = run_recovery(self._evening(), trigger_id="t_open_5")
        assert closed["new_base"] == "opn" and closed["moves"] is False

    def test_no_flip_means_no_reposition(self):
        """With the base already current the claimed run stays hygiene-only: a
        cover away from its target is not repositioned without the opt-in."""
        s = self._late_morning(helper={"bas": "opn"}, current_position=40)
        claimed = run_recovery(s, trigger_id="t_open_2")
        assert claimed["new_base"] == "opn" and claimed["moves"] is False

    def test_the_manual_ignore_option_keeps_the_flip_state_only(self):
        s = self._late_morning(
            helper={"bas": "cls", "man": 1},
            override_flags=dict(SCENARIO_DEFAULTS["override_flags"], opening=True))
        live = run_live(s, "opening")
        claimed = run_recovery(s, trigger_id="t_open_2")
        assert live["final"]["bas"] == claimed["final"]["bas"] == "opn"
        assert live["moves"] is False and claimed["moves"] is False
        assert claimed["final"]["man"] == 1

    def test_a_warranted_shading_is_armed_instead_of_opening(self):
        """Mirrors the live O-A handoff: the claimed opening defers to the pending."""
        s = self._late_morning(shading_start_warranted=True)
        claimed = run_recovery(s, trigger_id="t_open_2")
        assert claimed["final"]["bas"] == "opn" and claimed["final"]["pnd"] == "beg"
        assert claimed["moves"] is False

    def test_a_claimed_closing_arms_no_shading(self):
        s = self._evening(shading_start_warranted=True)
        claimed = run_recovery(s, trigger_id="t_close_2")
        assert claimed["final"]["bas"] == "cls" and claimed["final"]["pnd"] == "non"
        assert claimed["moves"] and claimed["target"] == 0


class TestIssue749QueuedRecoveryReadsTheLiveHelper:
    """`mode: queued`: helper_json is rendered when a run is TRIGGERED. A recovery
    that waits behind another run must decide and persist on the helper as that
    run left it, not on its own trigger-time snapshot (Bug Pattern BH)."""

    WRITTEN_TS = int(NOW_TS) - 1          # the run ahead wrote one second ago
    OLD_CLOSE_TS = int(NOW_TS) - 70000

    @staticmethod
    def _live(ts=None, **fields) -> dict:
        helper = dict(bas="opn", shd=0, pnd="non", win="cls", frc="non", res=0, man=0)
        helper.update(fields)
        helper["ts"] = dict({"opn": 0, "cls": 0, "shd": 0, "due": 0, "arm": 0, "man": 0},
                            **(ts or {}))
        helper.update(v=6, t=TestIssue749QueuedRecoveryReadsTheLiveHelper.WRITTEN_TS,
                      d=TestIssue749QueuedRecoveryReadsTheLiveHelper.WRITTEN_TS)
        return helper

    @staticmethod
    def _day(**over):
        base = dict(brightness="5000", is_opening_phase=False, is_daytime_phase=True,
                    is_closing_phase=False, is_evening_phase=False,
                    helper_ts_open=int(NOW_TS) - 8 * 3600)
        base.update(over)
        return scenario(**base)

    def test_the_reported_evening_keeps_the_closing_the_run_ahead_wrote(self):
        """#749: the closing run writes bas 'cls'; the hygiene-only recovery queued
        behind it was triggered while the helper still said 'opn'."""
        s = scenario(
            helper={"bas": "opn"}, helper_ts_close=self.OLD_CLOSE_TS,
            live_helper=self._live(bas="cls", ts={"cls": self.WRITTEN_TS}),
            recovery_catch_up=False, current_position=0,
        )
        recovered = run_recovery(s)
        assert recovered["superseded"] is True
        assert recovered["final"]["bas"] == "cls"
        assert recovered["final"]["ts_cls"] == self.WRITTEN_TS
        assert recovered["moves"] is False
        assert "queued behind another run" in recovered["log_extra"]

    def test_a_shading_the_run_ahead_started_is_not_driven_open_again(self):
        """The snapshot still shows the start pending the execution ahead consumed.
        Read as stale it would clear it and hand the 'held-back' opening over (#734)."""
        s = self._day(
            helper={"bas": "opn", "shd": 0, "pnd": "beg"},
            helper_ts_pending_due=int(NOW_TS) - 45,
            helper_ts_pending_arm=int(NOW_TS) - 345,
            live_helper=self._live(shd=1, ts={"opn": int(NOW_TS) - 8 * 3600,
                                              "shd": self.WRITTEN_TS}),
            recovery_catch_up=False, current_position=20,
        )
        recovered = run_recovery(s)
        assert recovered["state"] == "shd"
        assert recovered["moves"] is False
        assert recovered["final"]["shd"] == 1
        assert recovered["final"]["pnd"] == "non"

    def test_a_catch_up_does_not_arm_the_consumed_start_pending_again(self):
        s = self._day(
            helper={"bas": "opn", "shd": 0, "pnd": "beg"},
            helper_ts_pending_due=int(NOW_TS) - 45,
            helper_ts_pending_arm=int(NOW_TS) - 345,
            live_helper=self._live(shd=1, ts={"opn": int(NOW_TS) - 8 * 3600,
                                              "shd": self.WRITTEN_TS}),
            recovery_catch_up=True, shading_start_warranted=True, current_position=20,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["shd"] == 1
        assert recovered["final"]["pnd"] == "non"
        assert recovered["final"]["ts_due"] == 0
        assert recovered["moves"] is False

    def test_a_pending_the_run_ahead_armed_keeps_its_due_time(self):
        due, arm = int(NOW_TS) + 250, int(NOW_TS) - 50
        s = self._day(
            helper={"bas": "opn", "shd": 0, "pnd": "non"},
            live_helper=self._live(pnd="beg", ts={"due": due, "arm": arm}),
            recovery_catch_up=True, shading_start_warranted=True,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["pnd"] == "beg"
        assert recovered["final"]["ts_due"] == due
        assert recovered["final"]["ts_arm"] == arm

    def test_the_stale_day_claim_is_consumed_by_the_write_ahead(self):
        """Today's shading, written by the run ahead, is not yesterday's leftover."""
        s = self._day(
            helper={"bas": "opn", "shd": 1}, stale_day=True,
            live_helper=self._live(shd=1, ts={"opn": self.WRITTEN_TS,
                                              "shd": self.WRITTEN_TS}),
            recovery_catch_up=False, current_position=20,
        )
        recovered = run_recovery(s)
        assert recovered["final"]["shd"] == 1
        assert recovered["final"]["ts_opn"] == self.WRITTEN_TS

    def test_an_unqueued_run_still_cleans_a_stale_day(self):
        s = self._day(helper={"bas": "opn", "shd": 1}, stale_day=True,
                      recovery_catch_up=False)
        recovered = run_recovery(s)
        assert recovered["superseded"] is False
        assert recovered["final"]["shd"] == 0
        assert recovered["final"]["ts_opn"] == 0
        assert "queued behind another run" not in recovered["log_extra"]

    @pytest.mark.parametrize("live_man,live_ts_man,expected_man", [
        (1, 5000, 0),     # the same override, still expired: cleared
        (1, 9000, 1),     # re-stamped by the run ahead: a new intervention, kept
        (0, 5000, 0),     # already cleared by the run ahead
    ])
    def test_only_the_override_that_expired_is_cleared(self, live_man, live_ts_man,
                                                       expected_man):
        s = self._day(
            helper={"bas": "opn", "man": 1}, helper_ts_man=5000, override_expired=True,
            live_helper=self._live(man=live_man, ts={"man": live_ts_man}),
            recovery_catch_up=False,
        )
        assert run_recovery(s)["final"]["man"] == expected_man

    def test_this_runs_own_helper_repair_is_not_a_run_ahead(self):
        s = self._day(helper={"bas": "opn", "shd": 1}, stale_day=True,
                      helper_repair="cleaned",
                      live_helper=self._live(shd=1), recovery_catch_up=False)
        recovered = run_recovery(s)
        assert recovered["superseded"] is False
        assert recovered["final"]["shd"] == 0

    @pytest.mark.parametrize("live", ["unavailable", '{"open":{"a":1,"t":0},"v":5}'])
    def test_an_unreadable_live_helper_falls_back_to_the_snapshot(self, live):
        s = scenario(helper={"bas": "opn"}, helper_ts_close=self.OLD_CLOSE_TS,
                     live_helper=live, recovery_catch_up=False)
        recovered = run_recovery(s)
        assert recovered["superseded"] is False
        assert recovered["final"]["bas"] == "opn"
        assert recovered["final"]["ts_cls"] == self.OLD_CLOSE_TS

    def test_the_re_read_precedes_every_decision_of_the_recovery(self):
        """Structural pin: nothing in the recovery body may read a helper input
        before the re-base step has replaced it."""
        body = _branch_body(RECOVERY)
        aliases = [step.get("alias") for step in body[:3]]
        assert aliases[0] == "Recovery: re-read the status helper"
        assert aliases[2] == "Recovery: re-base the helper inputs on the live helper"
        rebased = set(body[2]["variables"])
        assert {"helper_state_base", "helper_state_shade", "helper_state_pending",
                "helper_ts_open", "helper_ts_close", "helper_ts_pending_due",
                "helper_ts_pending_arm", "helper_state_manual", "stale_day",
                "override_expired"} <= rebased
