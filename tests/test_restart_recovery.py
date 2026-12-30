"""
Tests for restart/outage handling: the availability gates and the recovery branch.

Two halves that only work together:

  1. The GATE (global conditions) stops a run while a state-critical entity has no
     usable state, so no wrong status can be persisted.
  2. The RECOVERY (t_recovery -> the recovery gate) replays what the outage swallowed:
     time/calendar triggers of that period never fire again, and template/numeric
     triggers only fire on a false->true transition, which is consumed while the
     run is blocked.

The dangerous part of a gate is what it ORPHANS. Three cases needed an exception
and each has a test here:

  * contact triggers    -> gate exemption   (else the gate blocks the very event
                           that would clear `win`, deadlocking itself)
  * helper `unknown`    -> gate blocks on `unavailable` only (else the init/repair
                           step is unreachable and the automation is dead forever)
  * override reset      -> re-evaluated in the recovery gate (`override_expired`), because
                           t_reset_timeout/t_reset_position latch and never re-fire

All templates are extracted verbatim from the blueprint, so these tests exercise
the real logic rather than a copy of it.
"""
import datetime
import json
import pathlib
import re
import types

import jinja2
import pytest
import yaml


BLUEPRINT_PATH = (
    pathlib.Path(__file__).parent.parent
    / "blueprints"
    / "automation"
    / "cover_control_automation.yaml"
)

INVALID_STATES = ["", "unavailable", "unknown", "none", "None", "null", "query failed", []]

# Fixed clock so timestamp arithmetic is deterministic
NOW = datetime.datetime(2026, 7, 12, 21, 0, 0)
NOW_TS = NOW.timestamp()


def _load_blueprint() -> dict:
    class _Loader(yaml.SafeLoader):
        pass

    _Loader.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))
    with open(BLUEPRINT_PATH, encoding="utf-8") as f:
        return yaml.load(f, Loader=_Loader)  # noqa: S506


BP = _load_blueprint()


class _States:
    """HA's `states` is both callable (`states(x)`) and subscriptable (`states[x].last_changed`)."""

    def __init__(self, entity_states: dict, last_changed: dict):
        self._states = entity_states
        self._last_changed = last_changed

    def __call__(self, entity_id):
        if isinstance(entity_id, list):  # unconfigured input -> []
            return "unknown"
        return self._states.get(entity_id, "unknown")

    def __getitem__(self, entity_id):
        # HA returns None for an entity that is not in the state machine - disabled in the UI
        # or deleted. states() still reports 'unknown' for it, so this subscript is the ONLY
        # way to tell "gone for good" from "temporarily unavailable".
        if isinstance(entity_id, list) or entity_id not in self._states:
            return None
        return types.SimpleNamespace(
            state=self(entity_id),
            last_changed=self._last_changed.get(entity_id, NOW),
        )


def _env(entity_states: dict | None = None, last_changed: dict | None = None,
         strict: bool = True) -> jinja2.Environment:
    """Jinja env with the HA globals/filters the blueprint templates use.

    strict=True makes an unset variable an error instead of an empty string. Without it
    a mutation that swaps a variable for one the test does not pass would render '' and
    look like a behaviour change - a false kill. Only the branch-dispatch test, which
    renders gates in isolation, opts out.
    """

    def today_at(value="00:00:00"):
        hh, mm, ss = (list(map(int, str(value).split(":"))) + [0, 0])[:3]
        return NOW.replace(hour=hh, minute=mm, second=ss, microsecond=0)

    def timestamp_custom(ts, fmt="%Y-%m-%d", local=True):
        return datetime.datetime.fromtimestamp(float(ts)).strftime(fmt)

    env = jinja2.Environment(undefined=jinja2.StrictUndefined if strict else jinja2.Undefined)
    env.globals["states"] = _States(entity_states or {}, last_changed or {})
    env.globals["now"] = lambda: NOW
    env.globals["today_at"] = today_at
    env.globals["as_timestamp"] = lambda value, default=None: (
        value.timestamp() if isinstance(value, datetime.datetime) else float(value)
    )
    env.filters["timestamp_custom"] = timestamp_custom
    env.filters["as_timestamp"] = env.globals["as_timestamp"]
    env.filters["from_json"] = lambda v, default=None: json.loads(v)
    env.filters["regex_match"] = lambda v, p, ignorecase=False: re.match(p, str(v)) is not None
    env.filters["regex_search"] = lambda v, p, ignorecase=False: re.search(p, str(v)) is not None
    env.tests["match"] = lambda v, p, ignorecase=False: re.match(p, str(v)) is not None
    return env


# The hand-over switch of the multi-instance setup is unconfigured by default (input default:
# []), which is the state every test that predates it assumes. Supplying it here keeps those
# tests strict about every OTHER variable. test_instance_active.py passes them explicitly.
_HANDOVER_OFF = {"instance_active": [], "instance_activated": False,
                 "instance_active_value": "",
                 "instance_active_on_states": ["on", "true"],
                 "midnight_reset_missed": False,
                 "manual_reset_event": False,
                 "manual_reset_recovery_hold": False,
                 # manual schedule adoption (#671) off unless a test opts in
                 "adopt_flags": {"opening": False, "closing": False},
                 # #673 mirror baseline: an owned closing target, no hold
                 "closing_ownership_hold": False,
                 "closing_target_owned": True,
                 # #713 baseline: an owned opening target, no hold
                 "opening_ownership_hold": False}


def _render(template_str: str, entity_states: dict | None = None, last_changed: dict | None = None,
            strict: bool = True, **variables) -> str:
    env = _env(entity_states, last_changed, strict)
    return env.from_string(template_str).render(**{**_HANDOVER_OFF, **variables}).strip()


def _render_bool(template_str: str, entity_states: dict | None = None, last_changed: dict | None = None,
                 strict: bool = True, **variables) -> bool:
    """Render and parse like HA does (literal_eval); a bare 'false' would be TRUTHY."""
    out = _render(template_str, entity_states, last_changed, strict, **variables)
    if out == "True":
        return True
    if out == "False":
        return False
    return bool(out)  # non-empty string is truthy - exactly the HA trap


def _condition(match: str) -> str:
    """Return the global condition whose value_template contains `match`."""
    for cond in BP["conditions"]:
        if isinstance(cond, dict) and match in str(cond.get("value_template", "")):
            return cond["value_template"]
    raise AssertionError(f"no global condition containing {match!r}")


def _top_level_branches() -> list[dict]:
    for step in BP["actions"]:
        if isinstance(step, dict) and "choose" in step and len(step["choose"]) > 5:
            return step["choose"]
    raise AssertionError("top-level choose not found")


def _branch(alias_prefix: str) -> dict:
    """A dispatch branch of the main choose, or a pre-dispatch step (the recovery gate,
    which is deliberately NOT one of the numbered branches - it runs before the dispatch)."""
    for b in _top_level_branches():
        if b.get("alias", "").startswith(alias_prefix):
            return b
    for step in BP["actions"]:
        if isinstance(step, dict) and str(step.get("alias", "")).startswith(alias_prefix):
            return step
    raise AssertionError(f"branch {alias_prefix!r} not found")


def _branch_body(alias_prefix: str) -> list:
    """The steps a branch runs: `sequence:` in a choose branch, `then:` in an if-step."""
    b = _branch(alias_prefix)
    return b.get("sequence") or b.get("then")


def _branch_gate(alias_prefix: str) -> list:
    """The entry conditions: `conditions:` in a choose branch, `if:` in an if-step."""
    b = _branch(alias_prefix)
    return b.get("conditions") or b.get("if")


def _walk_steps(seq: list):
    """Every step of a sequence, including the ones nested in choose/if/sequence blocks.

    The recovery gate keeps its shared body in a YAML anchor behind a choose (the flip
    direction decides which !input condition applies), so its variables live one level
    down in the parsed YAML tree.
    """
    for step in seq or []:
        if not isinstance(step, dict):
            continue
        yield step
        for key in ("sequence", "then", "else", "default"):
            nested = step.get(key)
            if isinstance(nested, list):
                yield from _walk_steps(nested)
        for branch in step.get("choose") or []:
            if isinstance(branch, dict):
                yield from _walk_steps(branch.get("sequence") or [])


def _branch_var(alias_prefix: str, name: str) -> str:
    """Pull one variable template out of a branch's body."""
    for step in _walk_steps(_branch_body(alias_prefix)):
        if name in step.get("variables", {}):
            return step["variables"][name]
    raise AssertionError(f"variable {name!r} not found in branch {alias_prefix!r}")


def _action_var(name: str):
    """Pull one variable out of the action-level `variables:` steps (the shared
    projections the refactor introduced: state_targets, shading_once_guard_ok, ...)."""
    for step in BP["actions"]:
        if isinstance(step, dict) and name in step.get("variables", {}):
            return step["variables"][name]
    raise AssertionError(f"action-level variable {name!r} not found")


def _top_var(name: str) -> str:
    return BP["variables"][name]


def _state_targets(**variables) -> dict:
    """Render the real state_targets map from the blueprint, so tests that build a
    drive_plan exercise the same projection the automation uses (incl. the
    alternate shading position)."""
    return {
        state: {key: _render(tpl, {}, **variables) for key, tpl in params.items()}
        for state, params in _action_var("state_targets").items()
    }


def _shading_once_guard_ok(**variables) -> bool:
    return _render_bool(_action_var("shading_once_guard_ok"), {}, **variables)


RECOVERY = "Recovery after restart or outage"


def _recovery_update_values() -> dict:
    return _branch_var(RECOVERY, "update_values")


# ════════════════════════════════════════════════════════════════════════════
# GATE: state-critical entities
# ════════════════════════════════════════════════════════════════════════════
class TestCriticalEntitiesGate:
    def test_helper_is_not_critical_so_it_stays_repairable(self):
        """An `unknown` helper must NOT be blocked - the init step must be reachable."""
        assert "cover_status_helper" not in BP["trigger_variables"]["critical_entities"]

    def test_cover_and_position_sensor_are_critical(self):
        tpl = BP["trigger_variables"]["critical_entities"]
        assert "blind" in tpl
        assert "custom_position_sensor" in tpl

    def test_list_contains_cover(self):
        out = _render(
            BP["trigger_variables"]["critical_entities"],
            blind="cover.x",
            cover_status_helper="input_text.h",
            position_source="current_position_attr",
            custom_position_sensor=[],
        )
        assert "cover.x" in out and "input_text.h" not in out

    def test_position_sensor_only_when_it_is_the_source(self):
        args = dict(blind="cover.x", cover_status_helper="input_text.h", custom_position_sensor="sensor.pos")
        assert "sensor.pos" in _render(
            BP["trigger_variables"]["critical_entities"], position_source="custom_sensor", **args
        )
        assert "sensor.pos" not in _render(
            BP["trigger_variables"]["critical_entities"], position_source="current_position_attr", **args
        )

    @pytest.mark.parametrize("cover_state,ready", [
        ("open", True), ("closed", True), ("opening", True),
        ("unavailable", False), ("unknown", False),
    ])
    def test_gate_blocks_unusable_cover(self, cover_state, ready):
        gate = _condition("critical_entities")
        assert _render_bool(
            gate,
            {"cover.x": cover_state},
            critical_entities=["cover.x"],
            invalid_states=INVALID_STATES,
        ) is ready


# ════════════════════════════════════════════════════════════════════════════
# Disabled or deleted entity - NOT an outage
#
# HA drops a disabled entity out of the state machine entirely. states() reports 'unknown'
# for it, exactly like a dropout - but it never comes back: no unavailable -> valid flank,
# so no t_recovery, no repair, and none of the Tier-2 fallbacks are ever corrected. Every
# mechanism CCA has for an outage is therefore the WRONG one here. states[x] is none is the
# only way to tell the two apart, and this is where that distinction is made.
# ════════════════════════════════════════════════════════════════════════════
class TestDisabledEntity:
    GONE = {}                       # not in the state machine at all
    DOWN = {"cover.x": "unavailable"}   # exists, but has no usable state

    def test_the_gate_still_blocks_an_unavailable_cover(self):
        assert _render_bool(_condition("critical_entities"), self.DOWN,
                            critical_entities=["cover.x"], invalid_states=INVALID_STATES) is False

    def test_the_gate_lets_a_disabled_cover_through_to_the_diagnostics(self):
        """A blocking condition cannot log. If the gate swallowed a disabled cover too, every
        run of the automation would be dropped for good and nothing would ever say why - the
        Bug Pattern AF shape (an upstream gate orphaning the downstream validation). It is let
        through and stopped by the mandatory entity validation, which names the entity."""
        assert _render_bool(_condition("critical_entities"), self.GONE,
                            critical_entities=["cover.x"], invalid_states=INVALID_STATES) is True

    def _validation(self) -> dict:
        return _branch("Configured entity is disabled or deleted")

    def _missing(self, name, entities, states):
        step = next(s for s in BP["actions"]
                    if isinstance(s, dict) and name in s.get("variables", {}))
        return _render(step["variables"][name], states,
                       configured_entities=entities, critical_entities=entities)

    def test_a_disabled_entity_is_named_in_the_diagnostics(self):
        out = self._missing("missing_entities", ["cover.x", "binary_sensor.win"],
                            {"binary_sensor.win": "off"})
        assert "cover.x" in out and "binary_sensor.win" not in out

    def test_an_unavailable_entity_is_not_reported_as_disabled(self):
        """It is coming back - that is what the gate and the recovery are for."""
        assert self._missing("missing_entities", ["cover.x"], self.DOWN) == "[]"

    def test_a_disabled_critical_entity_stops_the_run(self):
        step = self._validation()
        stop = next(s for s in step["then"] if "if" in s)
        assert "missing_critical" in str(stop["if"])
        assert any("stop" in s for s in stop["then"])

    def test_a_disabled_condition_only_entity_only_warns(self):
        """A dead weather sensor must not kill the automation - it can only ever stop a
        shading from starting (Tier 3). It is still reported, because it is a config error."""
        log = next(s for s in self._validation()["then"] if s.get("action") == "system_log.write")
        assert _render(log["data"]["level"], {}, missing_critical=[],
                       missing_entities=["sensor.weather"]) == "warning"
        assert _render(log["data"]["level"], {}, missing_critical=["cover.x"],
                       missing_entities=["cover.x"]) == "error"

    def _message(self, **over) -> str:
        log = next(s for s in self._validation()["then"] if s.get("action") == "system_log.write")
        args = dict(friendly_name="Bedroom", missing_entities=["binary_sensor.win"],
                    missing_critical=[], missing_contacts=["binary_sensor.win"],
                    helper_state_window="opn")
        args.update(over)
        return _render(log["data"]["message"], {}, **args)

    def test_a_gone_contact_says_the_cover_is_parked_and_why(self):
        """The one place where the user's reading ('the sensor is simply out of the automation
        for a while') collides with safety: CCA cannot ignore the contact, because that lowers
        the cover onto a window it can no longer see. So the message has to name the trade and
        the way out, or the user just sees a cover that stopped following its schedule."""
        msg = self._message(helper_state_window="opn")
        assert "STAYS WHERE IT IS" in msg
        assert "remove it from the automation settings" in msg

    def test_a_gone_contact_on_a_closed_window_says_the_lockout_is_dead(self):
        """The opposite corner, and the more dangerous one to leave unsaid: with the last known
        window state 'closed' CCA keeps running normally - so nothing looks broken, while the
        lockout for that window can never fire again."""
        msg = self._message(helper_state_window="cls")
        assert "DEAD" in msg and "STAYS WHERE IT IS" not in msg

    def test_a_gone_critical_entity_says_every_run_stops(self):
        msg = self._message(missing_entities=["cover.x"], missing_critical=["cover.x"],
                            missing_contacts=[])
        assert "every run of this automation stops" in msg

    # --- the force fallback must not freeze on an entity that is gone ---
    def _unreadable(self, states, **over):
        args = dict(helper_state_force="opn", auto_up_force="input_boolean.f",
                    auto_down_force=[], auto_shading_start_force=[], auto_ventilate_force=[])
        args.update(over)
        return _render_bool(_top_var("force_helper_unreadable"), states,
                            invalid_states=INVALID_STATES, **args)

    def test_an_unavailable_force_switch_keeps_the_recorded_force(self):
        """Tier 2, unchanged: a dropout must not read as 'turned off'."""
        assert self._unreadable({"input_boolean.f": "unavailable"}) is True

    def test_a_disabled_force_switch_releases_the_recorded_force(self):
        """The fallback exists to survive a dropout. A disabled switch never returns, so
        keeping the force recorded freezes the whole cascade in it forever - there is no
        trigger left that could ever clear frc. It must resolve to 'no force' instead."""
        assert self._unreadable({}) is False


# ════════════════════════════════════════════════════════════════════════════
# GATE: status helper - must stay repairable
# ════════════════════════════════════════════════════════════════════════════
class TestHelperGate:
    GATE = staticmethod(lambda: _condition("cover_status_helper == [] or states(cover_status_helper)"))

    @pytest.mark.parametrize("helper_state,passes", [
        ("unavailable", False),          # entity not loaded, stored value intact -> block
        ("unknown", True),               # no value left -> must pass so init can repair
        ("", True),                      # empty -> repairable
        ("garbage", True),               # corrupt -> repairable
        ('{"bas":"opn","v":6}', True),   # healthy
    ])
    def test_only_unavailable_blocks(self, helper_state, passes):
        assert _render_bool(
            self.GATE(),
            {"input_text.h": helper_state},
            cover_status_helper="input_text.h",
        ) is passes

    def test_unconfigured_helper_passes_so_validation_can_report_it(self):
        assert _render_bool(self.GATE(), {}, cover_status_helper=[]) is True

    def test_init_repair_step_exists(self):
        """The step the gate must not orphan."""
        text = BLUEPRINT_PATH.read_text(encoding="utf-8")
        assert "Initialise empty helper with JSON default values" in text


# ════════════════════════════════════════════════════════════════════════════
# GATE: window contacts - last-known fallback + deadlock exemption
# ════════════════════════════════════════════════════════════════════════════
class TestContactGate:
    GATE = staticmethod(lambda: _condition("last_window_closed"))

    def _run(self, *, contact_state, win, trigger_id="t_close_1", vent=True, tilted_state="off"):
        helper = '{"bas":"opn","shd":0,"pnd":"non","win":"%s","frc":"non","res":0,"man":0,"v":6}' % win
        return _render_bool(
            self.GATE(),
            {"input_text.h": helper, "binary_sensor.opened": contact_state, "binary_sensor.tilted": tilted_state},
            cover_status_helper="input_text.h",
            contact_window_opened="binary_sensor.opened",
            contact_window_tilted="binary_sensor.tilted",
            is_ventilation_enabled=vent,
            invalid_states=INVALID_STATES,
            trigger=types.SimpleNamespace(id=trigger_id),
        )

    def test_stateless_contact_passes_when_window_was_closed(self):
        """Battery sensor after a hub restart: 'reads as closed' matches the truth."""
        assert self._run(contact_state="unavailable", win="cls") is True

    def test_stateless_opened_contact_blocks_when_window_was_open(self):
        """Acting would treat the window as closed and drop the lockout."""
        assert self._run(contact_state="unavailable", win="opn") is False

    def test_stateless_opened_contact_passes_while_window_is_tilted(self):
        """Issue #622: win == 'tlt' means the opened contact was last known OFF, so its
        invalid read ('off') agrees with the last known truth - exactly the same reasoning
        that lets win == 'cls' pass. The live tilted sensor keeps the VENT floor up; a
        blanket block here parked the cover at the ventilation position forever (shading
        never ended, closing never ran) whenever the opened contact went stateless during
        a long ventilation."""
        assert self._run(contact_state="unavailable", win="tlt", tilted_state="on") is True

    @pytest.mark.parametrize("win", ["opn", "tlt"])
    def test_stateless_tilted_contact_blocks_when_window_was_not_closed(self, win):
        """The tilted contact's invalid read contradicts win == 'tlt' directly, and at
        win == 'opn' its real state is masked - closing could land on a tilted window."""
        assert self._run(contact_state="off", tilted_state="unavailable", win=win) is False

    @pytest.mark.parametrize("trigger_id", ["t_contact_opened_changed", "t_contact_tilted_changed"])
    def test_contact_triggers_are_exempt(self, trigger_id):
        """DEADLOCK GUARD: without this, the event that would clear `win` is the one
        the gate blocks - so `win` stays 'opn' forever and CCA never runs again."""
        assert self._run(contact_state="unavailable", win="opn", trigger_id=trigger_id) is True

    @pytest.mark.parametrize("trigger_id", ["t_manual_position", "t_manual_tilt"])
    def test_manual_triggers_are_exempt(self, trigger_id):
        """A manual move during a contact outage must still be recorded (`man: 1`) -
        the handler only writes the helper, it never drives the cover. Without the
        exemption the recovery would later overrule the user's manual intervention."""
        assert self._run(contact_state="unavailable", win="opn", trigger_id=trigger_id) is True

    def test_healthy_contact_always_passes(self):
        assert self._run(contact_state="on", win="opn") is True

    def test_ventilation_disabled_ignores_contacts(self):
        assert self._run(contact_state="unavailable", win="opn", vent=False) is True


# ════════════════════════════════════════════════════════════════════════════
# state_resident: last-known fallback + the boolean render trap
# ════════════════════════════════════════════════════════════════════════════
class TestResidentFallback:
    TPL = staticmethod(lambda: BP["variables"]["state_resident"])

    def test_no_sensor_renders_real_false_not_the_string_false(self):
        """A bare `false` inside {% if %} renders the STRING 'false', which HA's
        literal_eval cannot parse - and a non-empty string is TRUTHY. That would
        report 'resident present' for every user without a sensor, flipping
        allow_open to false and closing the cover instead of opening it."""
        out = _render(self.TPL(), {}, resident_sensor=[], helper_json={}, invalid_states=INVALID_STATES)
        assert out == "False", f"must render the literal False, got {out!r}"

    @pytest.mark.parametrize("sensor_state,res,expected", [
        ("on", 0, True),
        ("off", 1, False),
        ("unavailable", 1, True),   # fallback: last known presence
        ("unavailable", 0, False),
        ("unknown", 1, True),
    ])
    def test_fallback_to_helper_while_sensor_is_unusable(self, sensor_state, res, expected):
        assert _render_bool(
            self.TPL(),
            {"binary_sensor.res": sensor_state},
            resident_sensor="binary_sensor.res",
            helper_json={"res": res},
            invalid_states=INVALID_STATES,
        ) is expected


# ════════════════════════════════════════════════════════════════════════════
# override_expired: the latching reset triggers
# ════════════════════════════════════════════════════════════════════════════
class TestOverrideExpired:
    TPL = staticmethod(lambda: BP["variables"]["override_expired"])

    def _run(self, **over):
        base = dict(
            helper_state_manual=True,
            is_reset_disabled=False,
            is_reset_timeout=True,
            is_reset_fixed_time=False,
            is_reset_position=False,
            in_reset_override_position=False,
            helper_ts_man=NOW_TS - 3600,   # override set 1 h ago
            reset_override_timeout=30,     # minutes
            reset_override_time="03:00:00",
        )
        base.update(over)
        return _render_bool(self.TPL(), {}, **base)

    def test_timeout_elapsed_during_outage_is_detected(self):
        """t_reset_timeout latches (`man==1 and now>=ts.man+timeout` stays true), so a
        restart swallows it and it never fires again -> the override would be eternal."""
        assert self._run() is True

    def test_timeout_not_yet_elapsed(self):
        assert self._run(reset_override_timeout=120) is False

    def test_no_manual_override_nothing_to_expire(self):
        assert self._run(helper_state_manual=False) is False

    def test_reset_disabled_never_expires(self):
        assert self._run(is_reset_disabled=True) is False

    def test_reset_in_position(self):
        assert self._run(
            is_reset_timeout=False, is_reset_position=True, in_reset_override_position=True
        ) is True
        assert self._run(
            is_reset_timeout=False, is_reset_position=True, in_reset_override_position=False
        ) is False

    def test_fixed_time_only_clears_overrides_older_than_todays_reset(self):
        # reset at 03:00, override set 1 h ago (20:00) -> must NOT clear until tomorrow
        assert self._run(is_reset_timeout=False, is_reset_fixed_time=True) is False
        # override set before today's 03:00 -> clear
        assert self._run(
            is_reset_timeout=False,
            is_reset_fixed_time=True,
            helper_ts_man=NOW.replace(hour=1).timestamp(),
        ) is True

    def test_the_manual_gate_blocks_the_drive_not_the_helper_hygiene(self):
        """The gate lives in the drive path (manual_holds_reposition -> recovery_allowed),
        NOT in the branch conditions. If it gated the branch, a manual override would also
        block the stale-day cleanup - so a shading from three days ago would survive the
        recovery whenever man == 1."""
        assert not any("helper_state_manual" in str(c) for c in _branch_gate(RECOVERY))
        allowed = _branch_var(RECOVERY, "recovery_allowed")
        assert "manual_holds_reposition" in allowed
        hold = _branch_var(RECOVERY, "manual_holds_reposition")
        assert "helper_state_manual" in hold and "override_expired" in hold

    def test_recovery_clears_man_when_expired(self):
        for step in _walk_steps(_branch_body(RECOVERY)):
            if "override_expired" in str(step.get("if", "")):
                assert "dict(update_values, man=0)" in str(step.get("then", ""))
                return
        raise AssertionError("recovery branch does not write man")

    def test_a_live_reset_is_claimed_by_the_schedule_aware_reducer(self):
        """The numbered reset branch only knows the cached effective state. A reset
        must enter recovery first so it can reconstruct a base transition that was
        missed or refused while the manual override was active."""
        assert any("manual_reset_event" in str(c) for c in _branch_gate(RECOVERY))

    @pytest.mark.parametrize("tid", [
        "t_reset_timeout", "t_reset_fixedtime", "t_reset_position",
    ])
    def test_every_live_reset_is_a_reconciliation_event(self, tid):
        assert _render_bool(
            _top_var("manual_reset_event"), {},
            helper_state_manual=True, trigger=types.SimpleNamespace(id=tid),
        ) is True


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: base state re-derived from the schedule
# ════════════════════════════════════════════════════════════════════════════
class TestRecoveredBase:
    TPL = staticmethod(lambda: _branch_var(RECOVERY, "recovered_base"))

    def _run(self, **over):
        base = dict(
            is_time_control_disabled=False,
            is_brightness_enabled=False,
            is_sun_elevation_enabled=False,
            environment_allows_opening=True,
            environment_allows_closing=True,
            is_down_enabled=True,
            is_up_enabled=True,
            is_evening_phase=False,
            is_daytime_phase=False,
            is_time_field_enabled=True,
            is_calendar_enabled=False,
            time_up_early_today="07:00:00",
            calendar_open_start=None,
            now_ts=NOW_TS,
            helper_state_base="opn",
        )
        base.update(over)
        return _render(self.TPL(), {}, **base)

    def test_missed_closing_is_caught_up(self):
        """The 22:00 closing during a restart never fires again - nothing else moves bas."""
        assert self._run(is_evening_phase=True, helper_state_base="opn") == "cls"

    def test_missed_opening_is_caught_up(self):
        assert self._run(is_daytime_phase=True, helper_state_base="cls") == "opn"

    # The clock in these tests stands at 21:00, so an opening time later than that
    # puts "now" into the night before today's opening.
    def test_night_before_the_opening_time_catches_up_the_closing(self):
        """Both phases compare against TODAY's times, so between midnight and the opening
        time they are both false - but the night is the previous evening continued. A
        closing the outage swallowed (bas still 'opn', e.g. shading was active) would
        otherwise drive the cover OPEN on a 2 am restart."""
        assert self._run(time_up_early_today="22:00:00", helper_state_base="opn") == "cls"

    def test_night_without_a_closing_feature_still_flips(self):
        """#673 mirror: the night clause is state progress and no longer gated on
        is_down_enabled - the closing-owned drives are withheld separately via
        closing_ownership_hold / caught_up_closing_hold."""
        assert self._run(time_up_early_today="22:00:00", is_down_enabled=False,
                         helper_state_base="opn") == "cls"

    def test_calendar_night_before_the_open_event_closes(self):
        assert self._run(is_time_field_enabled=False, is_calendar_enabled=True,
                         calendar_open_start=NOW_TS + 3600, helper_state_base="opn") == "cls"

    def test_calendar_night_without_loaded_events_keeps_the_helper_base(self):
        """With calendar_open_start none (events not loaded / no event today) the night
        clause must not guess."""
        assert self._run(is_time_field_enabled=False, is_calendar_enabled=True,
                         calendar_open_start=None, helper_state_base="opn") == "opn"

    def test_the_gap_between_phases_keeps_the_helper_base(self):
        """After the opening time with both phases false (e.g. phase templates degraded)
        the helper base is the only truth left."""
        assert self._run(helper_state_base="cls") == "cls"

    def test_time_control_disabled_without_environment_keeps_the_helper_base(self):
        """No time axis and no brightness/sun feature: nothing to re-derive from
        (both environment projections render 'true' then)."""
        assert self._run(is_time_control_disabled=True, is_evening_phase=True, helper_state_base="opn") == "opn"

    # --- #745: without time control the environment thresholds ARE the schedule ---
    def _env(self, opening, closing, base, **over):
        return self._run(is_time_control_disabled=True, is_sun_elevation_enabled=True,
                         environment_allows_opening=opening,
                         environment_allows_closing=closing,
                         helper_state_base=base, **over)

    def test_time_control_disabled_catches_up_a_swallowed_environment_closing(self):
        """#745: HA was down while the sun crossed sun_elevation_down. The closing
        trigger's template is already true at attach and never fires; the reading
        below the closing threshold is unambiguous."""
        assert self._env(opening=False, closing=True, base="opn") == "cls"

    def test_time_control_disabled_catches_up_a_swallowed_environment_opening(self):
        assert self._env(opening=True, closing=False, base="cls") == "opn"

    @pytest.mark.parametrize("base", ["opn", "cls"])
    def test_a_reading_inside_the_band_keeps_the_helper_base(self, base):
        """Between the closing and the opening threshold the last crossing decides -
        and only the helper remembers it (R5)."""
        assert self._env(opening=False, closing=False, base=base) == base

    @pytest.mark.parametrize("base", ["opn", "cls"])
    def test_contradicting_sensors_keep_the_helper_base(self, base):
        """OR operator with brightness saying 'open' and the sun saying 'close' (or a
        feature enabled without its sensor): no unambiguous verdict, no guess."""
        assert self._env(opening=True, closing=True, base=base) == base

    def test_brightness_alone_counts_as_an_environment_schedule(self):
        assert self._run(is_time_control_disabled=True, is_brightness_enabled=True,
                         environment_allows_opening=False, environment_allows_closing=True,
                         helper_state_base="opn") == "cls"

    def test_the_evening_flip_no_longer_needs_the_closing_feature(self):
        """#673 mirror: the schedule (not the feature switch) owns the base state;
        an unchecked Evening Closing suppresses only the closing-owned drives."""
        assert self._run(is_down_enabled=False, is_evening_phase=True, helper_state_base="opn") == "cls"


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: the environment conditions gate a caught-up base flip (#649)
# ════════════════════════════════════════════════════════════════════════════
class TestEnvironmentGatesTheCaughtUpBaseFlip:
    """A scheduled movement the environment conditions have not yet allowed was never
    swallowed - its environment trigger is still armed and fires on the real crossing,
    and the ultimate late trigger is the backstop. The recovery used to flip the base
    state from the schedule alone, so with the catch-up enabled a save/reload between
    time_down_early and the sun actually reaching sun_elevation_down closed the cover
    hours early (#649). Outside the ultimate windows the flip needs the same environment
    approval the normal opening/closing branches require; the night clause stays
    unconditional - the normal flow has no environment gate at night either."""

    def _gate(self) -> dict:
        return next(s for s in _walk_steps(_branch_body(RECOVERY))
                    if "additional condition" in str(s.get("alias", "")))

    def _schedule_condition(self, alias_part: str) -> str:
        branch = next(b for b in self._gate()["choose"] if alias_part in b["alias"])
        return next(c for c in branch["conditions"]
                    if isinstance(c, str) and "schedule_ok" in c)

    def test_both_flip_branches_consume_the_shared_schedule_gate(self):
        """The flip does not carry its own environment formula - it references the
        SAME base_gates projection the live branch entry consumes."""
        assert "base_gates.opening.schedule_ok" in self._schedule_condition("opening")
        assert "base_gates.closing.schedule_ok" in self._schedule_condition("closing")

    # --- closing flip: render the REAL projection under the flip context
    # (recovered_base == 'cls' via the evening branch implies is_evening_phase) ---
    def _closing(self, **over):
        base = dict(is_time_control_disabled=False, is_time_down_late=False,
                    is_closing_phase=True, is_evening_phase=True,
                    environment_allows_closing=False)
        base.update(over)
        sched = _render_bool(_action_var("base_gates")["closing"]["schedule_ok"], {}, **base)
        return _render_bool(self._schedule_condition("closing"), {},
                            is_evening_phase=base["is_evening_phase"],
                            base_gates={"closing": {"schedule_ok": sched}})

    def test_early_evening_without_the_environment_refuses_the_flip(self):
        """The #649 report: elevation 8 deg at 20:00 with sun_elevation_down -1.4, a UI
        save with the catch-up on always - the cover must stay open."""
        assert self._closing() is False

    def test_the_environment_allows_the_caught_up_closing(self):
        assert self._closing(environment_allows_closing=True) is True

    def test_the_ultimate_closing_time_needs_no_environment(self):
        """After time_down_late the normal flow closes unconditionally - and the late
        trigger cannot re-fire (its template is already true at attach), so the flip
        is the only repair for a swallowed ultimate closing."""
        assert self._closing(is_time_down_late=True) is True

    def test_the_night_clause_stays_unconditional(self):
        """Between midnight and the opening time recovered_base is 'cls' via the night
        clause (is_evening_phase false); refusing that flip would strand a swallowed
        closing until morning. The night disjunct is recovery-only composition ON TOP
        of the shared projection - the normal flow has no environment gate at night
        either (yesterday's ultimate closing carried past midnight)."""
        assert self._closing(is_evening_phase=False, is_closing_phase=False) is True

    # --- opening flip: recovered_base == 'opn' implies daytime and not evening ---
    def _opening(self, **over):
        base = dict(is_time_control_disabled=False, is_time_up_late=False,
                    is_opening_phase=False, is_daytime_phase=True,
                    is_evening_phase=False, environment_allows_opening=False)
        base.update(over)
        sched = _render_bool(_action_var("base_gates")["opening"]["schedule_ok"], {}, **base)
        return _render_bool(self._schedule_condition("opening"), {},
                            base_gates={"opening": {"schedule_ok": sched}})

    def test_early_morning_without_the_environment_refuses_the_flip(self):
        assert self._opening() is False

    def test_the_environment_allows_the_caught_up_opening(self):
        assert self._opening(environment_allows_opening=True) is True

    def test_the_ultimate_opening_time_needs_no_environment(self):
        assert self._opening(is_time_up_late=True) is True

    def test_the_flip_condition_itself_is_untouched(self):
        """The gates are separate condition strings; the FIRST string condition still
        carries the opt-in and the flip direction, which the direction-gate tests
        read via next()."""
        for branch in self._gate()["choose"]:
            first = next(c for c in branch["conditions"] if isinstance(c, str))
            assert "recovery_catch_up" in first
            assert "base_gates" not in first


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: the flip also passes the override and once-a-day gates (#656)
# ════════════════════════════════════════════════════════════════════════════
class TestLiveGatesTheCaughtUpBaseFlip:
    """The #649 class, continued (#656 audit): the live opening/closing branches also
    consume the once-a-day guard. Manual override is deliberately a drive-only gate:
    the base transition is persisted while movement is suppressed."""

    def _gate(self) -> dict:
        return next(s for s in _walk_steps(_branch_body(RECOVERY))
                    if "additional condition" in str(s.get("alias", "")))

    def _branch(self, alias_part: str) -> dict:
        return next(b for b in self._gate()["choose"] if alias_part in b["alias"])

    # --- the manual override gate ---
    def test_override_never_refuses_the_state_flip(self):
        for direction in ("opening", "closing"):
            assert "override_ok" not in str(self._branch(direction)["conditions"])

    def test_override_is_consumed_by_the_drive_gate(self):
        gate = _branch_var(RECOVERY, "transition_manual_allows")
        assert gate.strip().startswith("{{") and "{%" not in gate
        assert "base_gates.opening.override_ok" in gate
        assert "base_gates.closing.override_ok" in gate
        assert "override_expired" in gate

    @pytest.mark.parametrize(
        "caught_opening,caught_closing,opening_ok,closing_ok,expected",
        [
            (True, False, False, True, False),
            (True, False, True, False, True),
            (False, True, True, False, False),
            (False, True, False, True, True),
            (False, False, False, False, True),
        ],
    )
    def test_transition_manual_gate_keeps_its_boolean_semantics(
        self, caught_opening, caught_closing, opening_ok, closing_ok, expected
    ):
        gate = _branch_var(RECOVERY, "transition_manual_allows")
        assert _render_bool(
            gate,
            {},
            override_expired=False,
            recovered_state="opn",
            live_force="non",
            caught_up_opening=caught_opening,
            caught_up_closing=caught_closing,
            base_gates={
                "opening": {"override_ok": opening_ok},
                "closing": {"override_ok": closing_ok},
            },
        ) is expected

    # --- the once-a-day guard (the shared projection, rendered directly) ---
    def _once(self, direction: str, **variables) -> bool:
        once_condition = next(c for c in self._branch(direction)["conditions"]
                              if isinstance(c, str) and "once_ok" in c)
        assert f"base_gates.{direction}.once_ok" in once_condition
        return _render_bool(_action_var("base_gates")[direction]["once_ok"], {},
                            **variables)

    def test_without_the_prevent_option_the_guard_passes(self):
        assert self._once("opening",
                          prevent_flags={"opening_multiple_times": False}) is True
        assert self._once("closing",
                          prevent_flags={"closing_multiple_times": False}) is True

    def test_a_second_opening_on_the_same_day_is_refused(self):
        """ts.opn is from today and a manual event came after it - the live opening
        branch refuses a re-open, so the flip must not replay one either."""
        assert self._once("opening",
                          prevent_flags={"opening_multiple_times": True},
                          helper_ts_open=NOW_TS - 3600,
                          helper_ts_man=NOW_TS - 600) is False

    def test_the_first_opening_of_the_day_is_allowed(self):
        yesterday = (NOW - datetime.timedelta(days=1)).timestamp()
        assert self._once("opening",
                          prevent_flags={"opening_multiple_times": True},
                          helper_ts_open=yesterday,
                          helper_ts_man=yesterday) is True

    def test_a_second_closing_on_the_same_day_is_refused(self):
        """ts.cls is from within today's closing window and a manual event came after
        it - mirrors the live closing branch's guard."""
        closed_at = NOW.replace(hour=18, minute=0).timestamp()
        assert self._once("closing",
                          prevent_flags={"closing_multiple_times": True},
                          time_down_early_today="17:00:00",
                          helper_ts_close=closed_at,
                          helper_ts_man=closed_at + 600) is False

    def test_the_first_closing_of_the_day_is_allowed(self):
        yesterday = (NOW - datetime.timedelta(days=1)).timestamp()
        assert self._once("closing",
                          prevent_flags={"closing_multiple_times": True},
                          time_down_early_today="17:00:00",
                          helper_ts_close=yesterday,
                          helper_ts_man=yesterday) is True


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: a caught-up closing clears the shading like the live branch
# ════════════════════════════════════════════════════════════════════════════
class TestCaughtUpClosingClearsTheShading:
    """Every sub-branch of the live closing writes shd: 0 and pnd: 'non'. Without the
    mirror, a caught-up closing with an active shading left recovered_state at 'shd'
    (the cascade puts shading above base-close) and the recovery drove the cover to
    the shading position for the night instead of the closing it was catching up."""

    def _gate(self) -> dict:
        return next(s for s in _walk_steps(_branch_body(RECOVERY))
                    if "additional condition" in str(s.get("alias", "")))

    def _flip_vars(self, alias_part: str) -> dict:
        branch = next(b for b in self._gate()["choose"] if alias_part in b["alias"])
        return branch["sequence"][0]["variables"]

    def test_the_closing_flip_clears_the_shading(self):
        assert self._flip_vars("closing")["recovered_shade"] is False

    def test_the_opening_flip_keeps_the_shading(self):
        """An opening with an active shading is the live 'Shading detected - move to
        shading position' sub-branch: shd survives the opening, so it survives here."""
        assert "recovered_shade" not in self._flip_vars("opening")

    def test_caught_up_closing_is_derived_from_the_flip(self):
        tpl = _branch_var(RECOVERY, "caught_up_closing")
        assert _render_bool(tpl, {}, new_base="cls", helper_state_base="opn") is True
        assert _render_bool(tpl, {}, new_base="cls", helper_state_base="cls") is False
        assert _render_bool(tpl, {}, new_base="opn", helper_state_base="cls") is False

    def test_a_caught_up_closing_drops_a_preserved_pending(self):
        """The live closing writes pnd: 'non' unconditionally; a still-armed pending
        must not survive the caught-up closing and store a shading later."""
        tpl = _branch_var(RECOVERY, "new_pending")
        assert _render(tpl, {}, recovered_pending="non", pending_is_stale=False,
                       caught_up_closing=True, helper_state_pending="beg") == "non"
        assert _render(tpl, {}, recovered_pending="non", pending_is_stale=False,
                       caught_up_closing=False, helper_state_pending="beg") == "beg"


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: the live closing's no-movement outcomes hold for the catch-up
# ════════════════════════════════════════════════════════════════════════════
class TestCaughtUpClosingHold:
    """The live closing ends without a movement in three cases: the shared
    closing_position_hold rules ('prevent lowering when shaded' / 'prevent higher
    position closing') and the tilted-window lockout option
    (lockout_tilted_when_closing, via lockout_now.closing). A caught-up closing is
    that branch replayed, so the same outcomes hold - the drive is withheld, the
    helper hygiene still runs. Scoped to caught_up_closing: a recovery that merely
    re-positions to an unchanged base state mirrors the return/leave chains, which
    drive without these rules."""

    HOLD = staticmethod(lambda: _branch_var(RECOVERY, "caught_up_closing_hold"))
    POSITION_HOLD = staticmethod(lambda: _action_var("closing_position_hold"))

    def _position_hold(self, **over):
        base = dict(
            prevent_flags={"lowering_when_closing_if_shaded": False,
                           "higher_position_closing": False},
            helper_state_is_shaded=False,
            in_shading_position=False,
            position_comparisons={"shading_above_close": True,
                                  "current_below_close": False},
            current_position=100,
            close_position=0,
        )
        base.update(over)
        return _render_bool(self.POSITION_HOLD(), {}, **base)

    def _hold(self, position_hold=False, **over):
        base = dict(caught_up_closing=True, recovered_state="cls",
                    closing_position_hold=position_hold,
                    is_ventilation_enabled=True, recovered_window="cls",
                    lockout_tilted_when_closing=False,
                    is_down_enabled=True, recovered_down_ok=True, live_force="non")
        base.update(over)
        return _render_bool(self.HOLD(), {}, **base)

    def test_a_refused_closing_condition_holds_the_vnt_floor(self):
        """#698 mirror of the is_down_enabled clause: the vnt floor of a
        caught-up closing is closing-owned, so the refused closing condition
        withholds it like the live tilted-ventilation will_drive does."""
        assert self._hold(recovered_state="vnt", recovered_window="tlt",
                          recovered_down_ok=False) is True
        assert self._hold(recovered_state="vnt", recovered_window="tlt",
                          recovered_down_ok=False, live_force="cls") is False
        assert self._hold(recovered_state="vnt", recovered_window="tlt") is False

    # --- the shared position rules (one source of truth with the live branch) ---
    def test_without_the_options_nothing_holds(self):
        assert self._position_hold() is False

    def test_lowering_when_shaded_holds(self):
        assert self._position_hold(
            prevent_flags={"lowering_when_closing_if_shaded": True,
                           "higher_position_closing": False},
            helper_state_is_shaded=True,
            position_comparisons={"shading_above_close": False,
                                  "current_below_close": False}) is True

    def test_a_shading_position_above_close_still_closes(self):
        """Closing from a HIGHER shading position is a real lowering and stays allowed."""
        assert self._position_hold(
            prevent_flags={"lowering_when_closing_if_shaded": True,
                           "higher_position_closing": False},
            helper_state_is_shaded=True,
            position_comparisons={"shading_above_close": True,
                                  "current_below_close": False}) is False

    def test_higher_position_closing_holds_the_raise(self):
        assert self._position_hold(
            prevent_flags={"lowering_when_closing_if_shaded": False,
                           "higher_position_closing": True},
            current_position=10, close_position=20,
            position_comparisons={"shading_above_close": True,
                                  "current_below_close": True}) is True

    def test_the_live_branch_consumes_the_same_projection(self):
        """The 'Only status change if cover is shaded and lowering blocked' branch
        must reference closing_position_hold, not restate the rules."""
        closing = _branch("Check for closing")
        nested = next(s["choose"] for s in closing["sequence"]
                      if isinstance(s, dict) and "choose" in s)
        branch = next(b for b in nested
                      if "Only status change" in str(b.get("alias", "")))
        assert branch["conditions"] == ["{{ closing_position_hold }}"]

    # --- the recovery-side composition ---
    def test_the_position_hold_withholds_the_caught_up_drive(self):
        assert self._hold(position_hold=True) is True
        assert self._hold(position_hold=False) is False

    def test_the_tilted_lockout_option_withholds_the_caught_up_drive(self):
        """The live C-A branch (via lockout_now.closing) holds a tilted window with the
        option set REGARDLESS of the ventilation condition, so the clause tests the
        window and the option - not the cascade outcome (which the refused ventilation
        condition may have masked to 'cls')."""
        assert self._hold(recovered_window="tlt",
                          lockout_tilted_when_closing=True) is True
        assert self._hold(recovered_window="tlt", recovered_state="vnt",
                          lockout_tilted_when_closing=True) is True
        assert self._hold(recovered_window="tlt", recovered_state="vnt",
                          lockout_tilted_when_closing=False) is False
        assert self._hold(recovered_window="tlt", lockout_tilted_when_closing=True,
                          is_ventilation_enabled=False) is False

    def test_only_a_caught_up_closing_is_gated(self):
        """A plain re-position to an unchanged bas == 'cls' mirrors the return/leave
        chains (state_gates.cls carries no prevent options either)."""
        assert self._hold(caught_up_closing=False, position_hold=True) is False
        assert self._hold(caught_up_closing=False, recovered_window="tlt",
                          lockout_tilted_when_closing=True) is False

    def test_the_drive_gate_consumes_it(self):
        will_drive = _branch_var(RECOVERY, "will_drive")
        assert "caught_up_closing_hold" in will_drive
        assert "caught_up_opening_hold" in will_drive
        assert "closing_ownership_hold" in will_drive
        assert "opening_ownership_hold" in will_drive
        assert "transition_manual_allows" in will_drive
        assert "recovery_vent_condition_hold" in will_drive
        assert "recovery_up_condition_hold" in will_drive
        assert "recovery_down_condition_hold" in will_drive
        assert _render_bool(will_drive, {}, recovery_catch_up=True, is_paused=False,
                            recovery_allowed=True, caught_up_closing_hold=False,
                            caught_up_opening_hold=False,
                            closing_ownership_hold=True,
                            transition_manual_allows=True,
                            recovery_vent_condition_hold=False,
                            recovery_up_condition_hold=False,
                            recovery_down_condition_hold=False,
                            recovered_state="cls", caught_up_closing=True,
                            manual_allows_event={"vnt": True},
                            override_expired=False) is False
        assert _render_bool(will_drive, {}, recovery_catch_up=True, is_paused=False,
                            recovery_allowed=True, caught_up_closing_hold=True,
                            caught_up_opening_hold=False,
                            transition_manual_allows=True,
                            recovery_vent_condition_hold=False,
                            recovery_up_condition_hold=False,
                            recovery_down_condition_hold=False,
                            recovered_state="cls", caught_up_closing=True,
                            manual_allows_event={"vnt": True},
                            override_expired=False) is False
        assert _render_bool(will_drive, {}, recovery_catch_up=True, is_paused=False,
                            recovery_allowed=True, caught_up_closing_hold=False,
                            caught_up_opening_hold=False,
                            transition_manual_allows=True,
                            recovery_vent_condition_hold=False,
                            recovery_up_condition_hold=False,
                            recovery_down_condition_hold=False,
                            recovered_state="cls", caught_up_closing=True,
                            manual_allows_event={"vnt": True},
                            override_expired=False) is True
        assert _render_bool(will_drive, {}, recovery_catch_up=True, is_paused=False,
                            recovery_allowed=True, caught_up_closing_hold=False,
                            caught_up_opening_hold=True,
                            transition_manual_allows=True,
                            recovery_vent_condition_hold=False,
                            recovery_up_condition_hold=False,
                            recovery_down_condition_hold=False,
                            recovered_state="opn", caught_up_closing=False,
                            manual_allows_event={"vnt": True},
                            override_expired=False) is False
        assert _render_bool(will_drive, {}, recovery_catch_up=True, is_paused=False,
                            recovery_allowed=True, caught_up_closing_hold=False,
                            caught_up_opening_hold=False,
                            transition_manual_allows=True,
                            recovery_vent_condition_hold=False,
                            recovery_up_condition_hold=True,
                            recovery_down_condition_hold=False,
                            recovered_state="opn", caught_up_closing=False,
                            manual_allows_event={"vnt": True},
                            override_expired=False) is False


class TestCaughtUpOpeningHold:
    """The live normal-opening will_drive is feature-gated on is_up_enabled (#673):
    with Morning Opening unchecked the base flip persists as state-only. The
    caught-up opening mirrors exactly that - and ONLY that: overlay targets
    (lock/vnt/shd/cls) and a live force-open keep their own drive authority."""

    HOLD = staticmethod(lambda: _branch_var(RECOVERY, "caught_up_opening_hold"))

    def _hold(self, **over):
        base = dict(caught_up_opening=True, recovered_state="opn",
                    is_up_enabled=False, live_force="non")
        base.update(over)
        return _render_bool(self.HOLD(), {}, **base)

    def test_a_caught_up_opening_without_the_feature_is_state_only(self):
        assert self._hold() is True

    def test_the_enabled_feature_drives(self):
        assert self._hold(is_up_enabled=True) is False

    def test_overlay_targets_keep_their_own_authority(self):
        for state in ("lock", "vnt", "shd", "cls"):
            assert self._hold(recovered_state=state) is False

    def test_a_live_force_open_still_drives(self):
        assert self._hold(live_force="opn") is False

    def test_only_a_caught_up_opening_is_gated(self):
        """The flip hold is flip-scoped by design. A plain re-position to an
        unchanged bas == 'opn' is governed by opening_ownership_hold instead
        (#713): held while no opening automation owns the target, driven when
        one does - the Morning Opening checkbox alone is not the criterion."""
        assert self._hold(caught_up_opening=False) is False


class TestOpeningOwnershipHold:
    """#713 (Bug Pattern BB), the recovery-gate recurrence of #695: an 'opn' that
    only exists as the bas init default or the #673 state-only schedule sync has
    no owning automation. caught_up_opening_hold covered the flip and
    manual_reset_recovery_hold the opted-in reset - but a plain re-position to an
    unchanged bas == 'opn' (any t_recovery reaching a closed cover of a
    shading-only or opens-by-hand instance after the opening time) drove the
    cover open. Mirror of closing_ownership_hold: every recovery drive toward the
    open position needs is_opening_scheduled, or a live force-open that owns it."""

    HOLD = staticmethod(lambda: _branch_var(RECOVERY, "opening_ownership_hold"))

    def _hold(self, **over):
        base = dict(recovered_state="opn", is_opening_scheduled=False, live_force="non")
        base.update(over)
        return _render_bool(self.HOLD(), {}, **base)

    def test_an_unowned_open_target_is_held(self):
        assert self._hold() is True

    def test_an_opening_automation_owns_the_target(self):
        assert self._hold(is_opening_scheduled=True) is False

    def test_a_live_force_open_keeps_its_authority(self):
        """recovered_state mirrors live_force first: an 'opn' from an active
        Force-Open target has a live owner and is not the #553 resting default."""
        assert self._hold(live_force="opn") is False

    def test_other_targets_are_not_its_business(self):
        for state in ("lock", "vnt", "shd", "cls"):
            assert self._hold(recovered_state=state) is False, state

    def test_it_is_not_scoped_to_a_flip(self):
        """Unlike caught_up_opening_hold: the re-position IS the case it exists for."""
        assert "caught_up_opening" not in self.HOLD()

    def test_it_mirrors_the_closing_side(self):
        closing = _branch_var(RECOVERY, "closing_ownership_hold")
        assert "recovered_state == 'cls' and not closing_target_owned" in closing
        assert "recovered_state == 'opn' and not is_opening_scheduled" in self.HOLD()
        for hold in (closing, self.HOLD()):
            assert "live_force == 'non'" in hold

    def test_the_drive_gate_consumes_it(self):
        will_drive = _branch_var(RECOVERY, "will_drive")
        assert "not opening_ownership_hold" in will_drive
        base = dict(recovery_catch_up=True, is_paused=False, recovery_allowed=True,
                    caught_up_closing_hold=False, caught_up_opening_hold=False,
                    transition_manual_allows=True, recovery_vent_condition_hold=False,
                    recovery_up_condition_hold=False, recovery_down_condition_hold=False)
        assert _render_bool(will_drive, {}, **base, opening_ownership_hold=False) is True
        assert _render_bool(will_drive, {}, **base, opening_ownership_hold=True) is False

    def test_the_diagnostic_line_names_the_hold(self):
        log_extra = _branch_var(RECOVERY, "log_extra")
        held = _render(log_extra, {}, **_recovery_log_context(opening_ownership_hold=True))
        assert held.endswith("state opn, target 100, drive withheld (no opening automation configured)")
        free = _render(log_extra, {}, **_recovery_log_context())
        assert free.endswith("state opn, target 100")
        assert "withheld" not in free


def _recovery_log_context(**over) -> dict:
    """Every variable the recovery's diagnostic dump reads, in the quiet case."""
    ctx = dict(
        manual_reset_event=False, recovery_catch_up=True, instance_activated=False,
        automation_resumed=False, is_restart_run=False, stale_day=False,
        midnight_reset_missed=False, override_expired=False, defer_to_shading=False,
        defer_to_shading_end=False, caught_up_closing_hold=False,
        caught_up_opening_hold=False, transition_manual_allows=True,
        recovery_vent_condition_hold=False, recovery_up_condition_hold=False,
        recovery_down_condition_hold=False, is_manual_reset_recovery_enabled=False,
        opening_ownership_hold=False, closing_ownership_hold=False,
        helper_state_base="opn", new_base="opn", recovered_base="opn",
        helper_state_force="non", live_force="non", helper_state_shade=False,
        recovered_shade=False, helper_state_pending="non", new_pending="non",
        pending_is_stale=False, recovered_state="opn", target_position=100,
        live_schedule_claim={"opening": False, "closing": False},
    )
    ctx.update(over)
    return ctx


class TestRecoveryDiagnosticLine:
    """log_extra is the support artifact of every recovery run: one run classification,
    the four state transitions, then one plain note per hold that withheld the drive.
    Rendered, not pattern-matched, so the template structure can change freely."""

    def _line(self, **over) -> str:
        return _render(_branch_var(RECOVERY, "log_extra"), {}, **_recovery_log_context(**over))

    def test_the_quiet_run_reads_as_one_line(self):
        assert self._line() == (
            "Recovery: base opn->opn, frc non->non, shd 0->0, pnd non->non, "
            "state opn, target 100")

    def test_the_run_classification_tags_stack(self):
        line = self._line(recovery_catch_up=False, is_restart_run=True, stale_day=True)
        assert line.startswith("Recovery (hygiene only, no catch-up) (restart) (new day): ")

    def test_a_manual_reset_is_named_as_such(self):
        line = self._line(manual_reset_event=True, override_expired=True,
                          is_manual_reset_recovery_enabled=True)
        assert line.startswith("Manual override reset reconciliation: ")
        assert line.endswith("state opn, target 100, expired manual override cleared")

    def test_every_hold_contributes_exactly_one_note(self):
        line = self._line(caught_up_closing_hold=True, transition_manual_allows=False,
                          recovery_up_condition_hold=True, closing_ownership_hold=True)
        assert line.endswith(
            "target 100, drive withheld (closing hold), drive withheld (manual override), "
            "drive withheld (opening condition), drive withheld (no closing automation configured)")

    def test_a_refused_flip_and_a_stale_pending_are_annotated(self):
        line = self._line(helper_state_base="cls", new_base="cls", recovered_base="opn",
                          helper_state_pending="beg", pending_is_stale=True)
        assert "base cls->cls (schedule says opn, a live opening/closing gate refused the flip)," in line
        assert "pnd beg->non (stale cleared)," in line


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: recovered_state must stay in sync with effective_state
# ════════════════════════════════════════════════════════════════════════════
class TestCascadeParity:
    """recovered_state mirrors effective_state, but on the re-derived base state and
    the live force. Fed identical inputs, both MUST agree - this is the guard for the
    documented sync obligation between the two cascades."""

    CASES = [
        # (bas, shd, frc, opened, tilted, resident, cfg, is_opening_scheduled, vent_enabled)
        ("opn", 0, "non", "off", "off", "off", [], True, True),
        ("cls", 0, "non", "off", "off", "off", [], True, True),
        ("opn", 1, "non", "off", "off", "off", [], True, True),
        ("cls", 1, "non", "off", "off", "off", [], True, True),
        ("opn", 0, "non", "on", "off", "off", [], True, True),          # lockout
        ("cls", 0, "non", "on", "off", "off", [], True, True),          # lockout
        ("cls", 0, "non", "on", "on", "off", [], True, True),           # Invariant 5: opened beats tilted
        ("cls", 1, "non", "on", "on", "off", [], True, True),
        ("opn", 0, "non", "off", "on", "off", [], True, True),          # base=opn beats vent
        ("opn", 0, "non", "off", "on", "off", [], False, True),         # no schedule -> vent (#553)
        ("cls", 0, "non", "off", "on", "off", [], True, True),          # vent floor
        ("cls", 1, "non", "off", "on", "off", [], True, True),          # vent floor over shading
        ("opn", 0, "cls", "off", "off", "off", [], True, True),         # force wins
        ("opn", 0, "shd", "on", "off", "off", [], True, True),          # force beats lockout
        ("opn", 0, "non", "off", "off", "on", ["resident_closing_enabled"], True, True),   # privacy
        ("opn", 1, "non", "off", "off", "on", ["resident_allow_shading"], True, True),
        ("opn", 0, "non", "off", "off", "on", [], True, True),          # present, opening not allowed
        ("cls", 1, "non", "off", "off", "on", [], True, True),
        # Ventilation disabled: the contacts do not exist (#566, Bug Pattern AC) -
        # a stuck contact must produce neither lockout nor the vent floor
        ("cls", 0, "non", "on", "off", "off", [], True, False),
        ("cls", 1, "non", "off", "on", "off", [], True, False),
        ("opn", 0, "non", "on", "on", "off", [], True, False),
    ]

    # Every case is run with the shading-over-ventilation option off and on: the
    # option changes the outcome, but never the agreement between the two cascades.
    @pytest.mark.parametrize("sov", [False, True], ids=["vent-floor", "shading-first"])
    @pytest.mark.parametrize("bas,shd,frc,opened,tilted,resident,cfg,sched,vent", CASES)
    def test_both_cascades_agree(self, bas, shd, frc, opened, tilted, resident, cfg, sched,
                                 vent, sov):
        entities = {
            "binary_sensor.opened": opened,
            "binary_sensor.tilted": tilted,
            "binary_sensor.res": resident,
        }
        helper = {"bas": bas, "shd": shd, "frc": frc, "win": "cls", "res": 0, "man": 0, "pnd": "non"}
        present = resident == "on"
        shared = dict(
            contact_window_opened="binary_sensor.opened",
            contact_window_tilted="binary_sensor.tilted",
            state_resident=present,
            is_opening_scheduled=sched,
            is_ventilation_enabled=vent,
            shading_over_ventilation=sov,
        )

        effective = _render(
            BP["variables"]["effective_state"], entities,
            helper_json=helper, resident_config=cfg, **shared,
        )
        recovered = _render(
            _branch_var(RECOVERY, "recovered_state"), entities,
            live_force=frc,
            # new_base is recovered_base after the additional opening/closing condition has
            # had its say; with no flip to catch up the two are the same value.
            new_base=bas,
            # the cascade consumes the masked window; with the ventilation condition
            # allowed (the parity default) the mask is the identity
            recovered_cascade_window=_render(_branch_var(RECOVERY, "recovered_window"), entities,
                                             helper_state_window=helper["win"], **shared),
            recovered_shade=(shd == 1),
            resident_flags={
                "closing_trigger": "resident_closing_enabled" in cfg,
                "allow_open": ("resident_allow_opening" in cfg) or not present,
                "allow_shade": ("resident_allow_shading" in cfg) or not present,
                "allow_ventilate": ("resident_allow_ventilation" in cfg) or not present,
            },
            **shared,
        )
        assert recovered == effective, (
            f"cascades diverged for bas={bas} shd={shd} frc={frc} "
            f"opened={opened} tilted={tilted} resident={resident}: "
            f"effective_state={effective!r} vs recovered_state={recovered!r}"
        )

    def test_recovered_state_uses_live_force_not_the_stale_helper(self):
        """A force switched off during the outage leaves frc stale in the helper."""
        tpl = _branch_var(RECOVERY, "recovered_state")
        assert "live_force" in tpl and "helper_state_force" not in tpl


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: recovered_state on inputs that DIVERGE from the helper
#
# The parity test above feeds both cascades the same base/force, so by construction
# it can never see whether recovered_state accidentally reads the stale helper. That
# is the whole point of the recovery, so it needs its own table.
# ════════════════════════════════════════════════════════════════════════════
class TestRecoveredStateUsesRecoveredInputs:
    def _run(self, *, recovered_base, live_force, helper_bas, helper_frc,
             window="cls", shade=False, present=False, cfg=(), sched=True):
        return _render(
            _branch_var(RECOVERY, "recovered_state"), {},
            # The base the direction gate settled on (recovered_base once the additional
            # opening/closing condition allowed the flip) - never the helper's stale one.
            new_base=recovered_base,
            live_force=live_force,
            recovered_cascade_window=window,
            helper_state_base=helper_bas,      # the stale values - must NOT be used
            helper_state_force=helper_frc,
            recovered_shade=shade,
            state_resident=present,
            is_opening_scheduled=sched,
            resident_flags={
                "closing_trigger": "resident_closing_enabled" in cfg,
                "allow_open": ("resident_allow_opening" in cfg) or not present,
                "allow_shade": ("resident_allow_shading" in cfg) or not present,
                "allow_ventilate": ("resident_allow_ventilation" in cfg) or not present,
            },
        )

    def test_missed_closing_drives_close_although_the_helper_still_says_open(self):
        """The 22:00 closing fell into the outage. bas is still 'opn' in the helper."""
        assert self._run(recovered_base="cls", helper_bas="opn",
                         live_force="non", helper_frc="non") == "cls"

    def test_missed_opening_drives_open_although_the_helper_still_says_closed(self):
        assert self._run(recovered_base="opn", helper_bas="cls",
                         live_force="non", helper_frc="non") == "opn"

    def test_force_switched_off_during_the_outage_is_not_resurrected(self):
        """frc is stale in the helper; the live switch is the truth."""
        assert self._run(recovered_base="opn", helper_bas="opn",
                         live_force="non", helper_frc="cls") == "opn"

    def test_force_switched_on_during_the_outage_wins(self):
        assert self._run(recovered_base="opn", helper_bas="opn",
                         live_force="cls", helper_frc="non") == "cls"


# ════════════════════════════════════════════════════════════════════════════
# live_force: a force entity is a switch/binary_sensor and can drop out too
# ════════════════════════════════════════════════════════════════════════════
class TestLiveForceFallback:
    TPL = staticmethod(lambda: BP["variables"]["live_force"])
    UNREADABLE = staticmethod(lambda: BP["variables"]["force_helper_unreadable"])

    FORCES = dict(
        auto_up_force="switch.up",
        auto_down_force="switch.down",
        auto_shading_start_force="switch.shade",
        auto_ventilate_force="switch.vent",
    )

    def _flags(self, entities):
        return dict(
            is_forced_open=entities.get("switch.up") in ("on", "true"),
            is_forced_close=entities.get("switch.down") in ("on", "true"),
            is_forced_shade=entities.get("switch.shade") in ("on", "true"),
            is_forced_vent=entities.get("switch.vent") in ("on", "true"),
        )

    def _run(self, entities, helper_frc, last_changed=None):
        unreadable = _render_bool(
            self.UNREADABLE(), entities,
            helper_state_force=helper_frc, invalid_states=INVALID_STATES, **self.FORCES,
        )
        return _render(
            self.TPL(), entities, last_changed,
            helper_state_force=helper_frc,
            force_helper_unreadable=unreadable,
            **self._flags(entities), **self.FORCES,
        )

    def test_all_switches_readable_and_off_means_no_force(self):
        entities = {"switch.up": "off", "switch.down": "off", "switch.shade": "off", "switch.vent": "off"}
        assert self._run(entities, helper_frc="non") == "non"

    def test_a_force_turned_off_during_the_outage_is_cleared(self):
        """The switch is readable and off - so we KNOW the force ended."""
        entities = {"switch.up": "off", "switch.down": "off", "switch.shade": "off", "switch.vent": "off"}
        assert self._run(entities, helper_frc="cls") == "non"

    @pytest.mark.parametrize("frc,entity", [
        ("opn", "switch.up"), ("cls", "switch.down"),
        ("shd", "switch.shade"), ("vnt", "switch.vent"),
    ])
    @pytest.mark.parametrize("bad", ["unavailable", "unknown"])
    def test_unreadable_switch_keeps_the_last_known_force(self, frc, entity, bad):
        """Without this, an unreadable switch reads as 'not on' -> the force is silently
        cancelled and the cover drives to the scheduled target. Its own triggers use
        from: 'on'/'off', so `unavailable -> on` never re-establishes it."""
        entities = {e: "off" for e in self.FORCES.values()}
        entities[entity] = bad
        assert self._run(entities, helper_frc=frc) == frc

    def test_an_unrelated_unreadable_switch_does_not_keep_the_force(self):
        """The helper's own force switch IS readable and off -> the force really ended."""
        entities = {e: "off" for e in self.FORCES.values()}
        entities["switch.up"] = "unavailable"
        assert self._run(entities, helper_frc="cls") == "non"

    def test_a_live_force_beats_the_fallback(self):
        entities = {e: "off" for e in self.FORCES.values()}
        entities["switch.up"] = "unavailable"   # helper's force, unreadable
        entities["switch.vent"] = "on"          # but this one is genuinely on
        assert self._run(entities, helper_frc="opn") == "vnt"

    def test_last_activated_wins(self):
        entities = {e: "off" for e in self.FORCES.values()}
        entities["switch.down"] = "on"
        entities["switch.shade"] = "on"
        older = NOW - datetime.timedelta(hours=2)
        assert self._run(entities, "non", {"switch.down": older, "switch.shade": NOW}) == "shd"
        assert self._run(entities, "non", {"switch.down": NOW, "switch.shade": older}) == "cls"

    @pytest.mark.parametrize("entity_input", [
        "auto_up_force", "auto_down_force", "auto_shading_start_force",
        "auto_ventilate_force", "force_pause",
    ])
    def test_force_entities_report_back(self, entity_input):
        """t_force_enabled_*/t_force_disabled_* use from: 'on'/'off', so a transition out
        of an unusable state does not fire them. Only t_recovery re-syncs the force."""
        recovery = [t for t in BP["triggers"] if t.get("id") == "t_recovery"]
        assert any(t.get("entity_id") == entity_input for t in recovery), entity_input


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: recovered_window
# ════════════════════════════════════════════════════════════════════════════
class TestRecoveredWindow:
    TPL = staticmethod(lambda: _branch_var(RECOVERY, "recovered_window"))

    def _run(self, opened, tilted, helper_win="cls", configured=True, vent=True):
        entities = {"binary_sensor.opened": opened, "binary_sensor.tilted": tilted}
        return _render(
            self.TPL(), entities,
            contact_window_opened="binary_sensor.opened" if configured else [],
            contact_window_tilted="binary_sensor.tilted" if configured else [],
            helper_state_window=helper_win,
            is_ventilation_enabled=vent,
        )

    @pytest.mark.parametrize("opened,tilted,expected", [
        ("off", "off", "cls"),
        ("on", "off", "opn"),
        ("off", "on", "tlt"),
        ("on", "on", "opn"),   # Invariant 5: opened ALWAYS beats tilted
    ])
    def test_contact_precedence(self, opened, tilted, expected):
        assert self._run(opened, tilted) == expected

    @pytest.mark.parametrize("opened,tilted", [("on", "off"), ("off", "on")])
    def test_ventilation_disabled_means_the_contacts_do_not_exist(self, opened, tilted):
        """#566 / Bug Pattern AC, recovery edition: with the ventilation automation off,
        a (possibly stuck) contact must not drive the restart recovery into the
        lockout/ventilation position - or overrule a manual override via 'lock'."""
        assert self._run(opened, tilted, vent=False) == "cls"

    @pytest.mark.parametrize("helper_win", ["cls", "tlt", "opn"])
    def test_no_contacts_configured_keeps_the_helper_window(self, helper_win):
        """Without contacts there is nothing to read - inventing 'cls' would drop the
        window state of a user who drives ventilation from the helper alone."""
        assert self._run("off", "off", helper_win=helper_win, configured=False) == helper_win


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: the shading pending - re-evaluated, not replayed
# ════════════════════════════════════════════════════════════════════════════
class TestRecoveredPending:
    STALE = staticmethod(lambda: _branch_var(RECOVERY, "pending_is_stale"))
    TPL = staticmethod(lambda: _branch_var(RECOVERY, "recovered_pending"))
    NEW = staticmethod(lambda: _branch_var(RECOVERY, "new_pending"))

    def _stale(self, pending, due, stale_day=False):
        return _render_bool(self.STALE(), {}, helper_state_pending=pending,
                            helper_ts_pending_due=due, stale_day=stale_day)

    def _run(self, **over):
        base = dict(
            recovery_catch_up=True,
            caught_up_opening=False,
            is_shading_enabled=True,
            helper_state_pending="non",
            pending_is_stale=False,
            recovered_shade=False,
            shading_start_warranted=True,
            shading_end_conditions_met=False,
            prevent_flags={"shading_multiple_times": False},
            helper_ts_shade=0,
        )
        base.update(over)
        # The once-per-day guard is the shared action-level projection; render the real
        # one from the blueprint so this still exercises prevent_flags / helper_ts_shade.
        base["shading_once_guard_ok"] = _shading_once_guard_ok(
            prevent_flags=base["prevent_flags"], helper_ts_shade=base["helper_ts_shade"])
        return _render(self.TPL(), {}, **base)

    def _new(self, recovered, stale, current, caught_up_closing=False):
        return _render(self.NEW(), {}, recovered_pending=recovered,
                       pending_is_stale=stale, helper_state_pending=current,
                       caught_up_closing=caught_up_closing)

    # --- pending_is_stale ---
    def test_a_due_time_in_the_past_is_stale(self):
        """Its execution trigger fired during the outage and was blocked - and it only
        fires on false->true, so it can never fire again. The pending is dead."""
        assert self._stale("beg", NOW_TS - 60) is True

    def test_a_due_time_in_the_future_is_not_stale(self):
        assert self._stale("beg", NOW_TS + 600) is False

    def test_no_pending_is_never_stale(self):
        assert self._stale("non", 0) is False

    def test_a_pending_from_an_earlier_day_is_stale_even_with_a_future_due_time(self):
        assert self._stale("beg", NOW_TS + 600, stale_day=True) is True

    # --- recovered_pending ---
    def test_shading_due_now_arms_a_start(self):
        assert self._run() == "beg"

    def test_shading_over_arms_an_end(self):
        assert self._run(recovered_shade=True, shading_start_warranted=False,
                         shading_end_conditions_met=True) == "end"

    def test_nothing_to_do(self):
        assert self._run(shading_start_warranted=False) == "non"

    def test_shading_disabled_never_arms(self):
        assert self._run(is_shading_enabled=False) == "non"

    def test_an_armed_pending_that_is_still_alive_is_left_alone(self):
        """Re-arming would push ts.due forward on every recovering source and could
        starve the pending forever."""
        assert self._run(helper_state_pending="beg") == "non"
        assert self._new(recovered="non", stale=False, current="beg") == "beg"

    def test_a_stale_pending_is_re_evaluated_from_scratch(self):
        assert self._run(helper_state_pending="beg", pending_is_stale=True) == "beg"

    def test_a_stale_pending_with_no_conditions_left_is_cleared(self):
        assert self._run(helper_state_pending="beg", pending_is_stale=True,
                         shading_start_warranted=False) == "non"
        assert self._new(recovered="non", stale=True, current="beg") == "non"

    def test_once_per_day_guard_blocks_a_second_shading(self):
        assert self._run(prevent_flags={"shading_multiple_times": True},
                         helper_ts_shade=NOW_TS - 3600) == "non"

    def test_once_per_day_guard_allows_shading_on_a_new_day(self):
        yesterday = (NOW - datetime.timedelta(days=1)).timestamp()
        assert self._run(prevent_flags={"shading_multiple_times": True},
                         helper_ts_shade=yesterday) == "beg"

    # --- the opt-in only gates the arming, never the clean-up ---
    def test_without_the_opt_in_no_pending_is_armed(self):
        """Arming would drive the cover later, so it needs the opt-in."""
        assert self._run(recovery_catch_up=False) == "non"
        assert self._run(recovery_catch_up=False, recovered_shade=True,
                         shading_start_warranted=False,
                         shading_end_conditions_met=True) == "non"

    def test_without_the_opt_in_a_dead_pending_is_still_cleared(self):
        """Hygiene: a pending whose due time has passed can never execute again (its
        trigger only fires on false->true). Leaving it armed would block every new
        pending until the 23:55 reset - and clearing it moves nothing."""
        assert self._new(recovered="non", stale=True, current="beg") == "non"


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: recovered_due / recovered_arm mirror the arming branches
# ════════════════════════════════════════════════════════════════════════════
class TestRecoveredDueAndArm:
    DUE = staticmethod(lambda: _branch_var(RECOVERY, "recovered_due"))
    ARM = staticmethod(lambda: _branch_var(RECOVERY, "recovered_arm"))

    WINDOW_START = NOW.replace(hour=23, minute=0, second=0)  # opening still ahead

    def _run(self, tpl, **over):
        base = dict(
            recovered_pending="beg",
            pending_is_stale=False,
            is_time_control_disabled=False,
            is_shading_allowed_window=True,
            is_time_field_enabled=True,
            is_calendar_enabled=False,
            calendar_open_start=None,
            time_up_early_today="23:00:00",
            shading_waitingtime_start=300,
            shading_waitingtime_end=600,
            helper_ts_pending_due=1234,
            helper_ts_pending_arm=1000,
            caught_up_closing=False,
        )
        base.update(over)
        return int(_render(tpl, {}, **base))

    def test_inside_the_window_due_is_now_plus_the_waiting_time(self):
        assert self._run(self.DUE()) == int(NOW_TS) + 300

    def test_before_the_window_due_is_deferred_to_the_window_start(self):
        """Bug Pattern L: an execution that fires before the window aborts immediately."""
        due = self._run(self.DUE(), is_shading_allowed_window=False)
        assert due == int(self.WINDOW_START.timestamp()) + 1

    def test_before_the_window_arm_is_anchored_to_the_window_start(self):
        """Bug Pattern S: anchoring at the (early) arming moment silently eats the
        shading_start_max_duration budget with a wait that is not a retry."""
        arm = self._run(self.ARM(), is_shading_allowed_window=False)
        assert arm == int(self.WINDOW_START.timestamp())

    def test_inside_the_window_arm_is_now(self):
        assert self._run(self.ARM()) == int(NOW_TS)

    def test_calendar_window_start_is_honoured(self):
        cal_start = self.WINDOW_START.timestamp()
        assert self._run(self.DUE(), is_shading_allowed_window=False, is_time_field_enabled=False,
                         is_calendar_enabled=True, calendar_open_start=cal_start) == int(cal_start) + 1

    def test_end_pending_uses_the_end_waiting_time(self):
        assert self._run(self.DUE(), recovered_pending="end") == int(NOW_TS) + 600
        assert self._run(self.ARM(), recovered_pending="end") == int(NOW_TS)

    def test_a_stale_pending_clears_due_and_arm(self):
        assert self._run(self.DUE(), recovered_pending="non", pending_is_stale=True) == 0
        assert self._run(self.ARM(), recovered_pending="non", pending_is_stale=True) == 0

    def test_a_live_pending_keeps_its_due_and_arm(self):
        """Invariant 8: ts.arm is the retry anchor and must survive untouched."""
        assert self._run(self.DUE(), recovered_pending="non") == 1234
        assert self._run(self.ARM(), recovered_pending="non") == 1000

    def test_a_caught_up_closing_clears_due_and_arm(self):
        """The live closing branch zeroes ts.due/ts.arm with pnd - a pending the
        caught-up closing dropped must not leave its timestamps behind (Invariant 8)."""
        assert self._run(self.DUE(), recovered_pending="non", caught_up_closing=True) == 0
        assert self._run(self.ARM(), recovered_pending="non", caught_up_closing=True) == 0


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: the drive - defer, lockout, target, force gate
# ════════════════════════════════════════════════════════════════════════════
class TestRecoveryDrive:
    LOCKOUT = staticmethod(lambda: _branch_var(RECOVERY, "lockout_blocks_shading"))
    DEFER = staticmethod(lambda: _branch_var(RECOVERY, "defer_to_shading"))
    DEFER_END = staticmethod(lambda: _branch_var(RECOVERY, "defer_to_shading_end"))
    TARGET = staticmethod(lambda: _branch_var(RECOVERY, "target_position"))
    TILT = staticmethod(lambda: _branch_var(RECOVERY, "target_tilt_position"))
    ALLOWED = staticmethod(lambda: _branch_var(RECOVERY, "recovery_allowed"))

    def _lockout(self, window, vent=True, tilted_option=False):
        return _render_bool(self.LOCKOUT(), {}, recovered_window=window,
                            is_ventilation_enabled=vent,
                            lockout_tilted_when_shading_starts=tilted_option)

    def _defer(self, pending, state, lockout):
        return _render_bool(self.DEFER(), {}, recovered_pending=pending,
                            recovered_state=state, lockout_blocks_shading=lockout)

    # --- lockout_blocks_shading ---
    def test_an_open_window_blocks_shading(self):
        assert self._lockout("opn") is True

    def test_a_tilted_window_blocks_shading_only_with_the_option(self):
        assert self._lockout("tlt") is False
        assert self._lockout("tlt", tilted_option=True) is True

    def test_ventilation_disabled_means_the_contacts_do_not_exist(self):
        """Bug Pattern AC: every direct contact read must be scoped to is_ventilation_enabled."""
        assert self._lockout("opn", vent=False) is False

    # --- defer_to_shading ---
    def test_opening_is_deferred_to_the_shading_execution(self):
        """#555: driving open first and shading a second later would be a double move."""
        assert self._defer("beg", "opn", lockout=False) is True

    def test_no_defer_while_the_lockout_window_is_open(self):
        """Bug Pattern AG: the shading execution only STORES the intent under lockout -
        it never opens the cover. Deferring there dead-ends and the cover stays put."""
        assert self._defer("beg", "opn", lockout=True) is False

    def test_no_defer_without_a_start_pending(self):
        assert self._defer("non", "opn", lockout=False) is False
        assert self._defer("end", "opn", lockout=False) is False

    def test_no_defer_when_the_target_is_not_open(self):
        assert self._defer("beg", "cls", lockout=False) is False

    # --- defer_to_shading_end ---
    def _defer_end(self, pending, state, live_force="non"):
        return _render_bool(self.DEFER_END(), {}, recovered_pending=pending,
                            recovered_state=state, live_force=live_force)

    def test_a_shading_drive_is_deferred_to_the_armed_end_pending(self):
        """#674: the end conditions already hold, so the armed end pending will move
        the cover after one waiting period - driving into the shading position first
        (e.g. on an instance take-over with the cover standing open) is a movement
        that is immediately reverted."""
        assert self._defer_end("end", "shd") is True

    def test_a_live_force_shade_keeps_its_own_authority(self):
        """recovered_state == 'shd' from a live force-shade owns its target - the
        end pending must not withhold that drive."""
        assert self._defer_end("end", "shd", live_force="shd") is False

    def test_no_end_defer_without_an_end_pending(self):
        assert self._defer_end("non", "shd") is False
        assert self._defer_end("beg", "shd") is False

    def test_no_end_defer_when_the_target_is_not_shading(self):
        """Overlay targets (lockout, the vent floor) and base targets keep their
        drives - only the about-to-end shading target itself is withheld."""
        assert self._defer_end("end", "lock") is False
        assert self._defer_end("end", "vnt") is False
        assert self._defer_end("end", "cls") is False
        assert self._defer_end("end", "opn") is False

    # --- targets ---
    POSITIONS = dict(open_position=100, close_position=0, ventilate_position=50, shading_position=30,
                     open_tilt_position=100, close_tilt_position=0,
                     ventilate_tilt_position=60, shading_tilt_position=40)

    def _targets(self, state, effective_shading_position=30, effective_lockout_position=100):
        """Drive parameters via the real state_targets projection from the blueprint."""
        targets = _state_targets(effective_shading_position=effective_shading_position,
                                 effective_lockout_position=effective_lockout_position,
                                 **self.POSITIONS)
        return (int(_render(self.TARGET(), {}, recovered_state=state, state_targets=targets)),
                int(_render(self.TILT(), {}, recovered_state=state, state_targets=targets)))

    @pytest.mark.parametrize("state,pos,tilt", [
        ("lock", 100, 100), ("opn", 100, 100), ("vnt", 50, 60),
        ("shd", 30, 40), ("cls", 0, 0),
    ])
    def test_target_per_state(self, state, pos, tilt):
        assert self._targets(state) == (pos, tilt)

    def test_the_shading_target_honours_the_alternate_shading_position(self):
        """#580: every other shading drive uses effective_shading_position. If the recovery
        used the plain shading_position, a restart while the alternate position is active
        would drag the cover back to the normal one on every reconciliation."""
        assert self._targets("shd", effective_shading_position=70) == (70, 40)

    def test_the_lock_target_honours_the_full_ventilation_position(self):
        """The lockout target is the optional Full Ventilation Position (fallback: open).
        A restart while the window is fully open must catch up to THAT position - with
        the plain open_position a split config (open 0 %, lockout 100 %) would pull the
        cover down onto the open window."""
        assert self._targets("lock", effective_lockout_position=60) == (60, 100)

    def test_the_recovery_drives_through_the_shared_projection(self):
        """Guard against re-hardcoding the position chain: the target must come from
        state_targets, not from a local if/else over the position inputs."""
        assert "state_targets" in self.TARGET()
        assert "state_targets" in self.TILT()

    # --- the user's drive actions on a caught-up movement ---
    def _action_set(self, state, will_drive=True, caught_up_opening=False):
        plan = _branch_var(RECOVERY, "drive_plan")
        targets = _state_targets(effective_shading_position=30,
                                 effective_lockout_position=100, **self.POSITIONS)
        return _render(plan["action_set"], {}, recovered_state=state,
                       state_targets=targets, will_drive=will_drive,
                       caught_up_opening=caught_up_opening)

    @pytest.mark.parametrize("state,action_set", [
        ("opn", "up"), ("cls", "down"), ("vnt", "ventilate"),
        ("shd", "shading_start"), ("lock", "ventilate"),
    ])
    def test_a_caught_up_movement_runs_the_users_drive_actions(self, state, action_set):
        """A closing the outage swallowed and the recovery catches up IS a closing - it
        must run auto_down_action, exactly like the scheduled handler would have."""
        assert self._action_set(state) == action_set

    @pytest.mark.parametrize("state", ["opn", "cls", "vnt", "shd", "lock"])
    def test_the_plan_keeps_its_action_set_until_the_shared_movement_check(self, state):
        """The shared apply anchor, not recovery's former position-only helper,
        decides whether position or tilt differs before actions are invoked."""
        assert self._action_set(state)

    @pytest.mark.parametrize("state", ["opn", "cls", "vnt", "shd", "lock"])
    def test_a_hygiene_only_run_runs_no_drive_actions(self, state):
        """Without the opt-in the gate cleans the helper and stops. It never drives, so
        the user's before/after actions must not fire either."""
        assert self._action_set(state, will_drive=False) == ""

    def test_a_caught_up_opening_uses_the_opening_actions_at_lockout(self):
        assert self._action_set("lock", caught_up_opening=True) == "up"

    # --- recovery_allowed ---
    def _allowed(self, state, **over):
        base = dict(force_allows_open=True, force_allows_close=True,
                    force_allows_shade=True, force_allows_ventilate=True,
                    defer_to_shading=False, defer_to_shading_end=False,
                    manual_holds_reposition=False)
        base.update(over)
        return _render_bool(self.ALLOWED(), {}, recovered_state=state, **base)

    @pytest.mark.parametrize("state,blocking", [
        ("lock", "force_allows_ventilate"), ("vnt", "force_allows_ventilate"),
        ("opn", "force_allows_open"), ("shd", "force_allows_shade"),
        ("cls", "force_allows_close"),
    ])
    def test_a_conflicting_force_blocks_the_drive(self, state, blocking):
        assert self._allowed(state) is True
        assert self._allowed(state, **{blocking: False}) is False

    def test_deferring_to_shading_means_no_drive_here(self):
        assert self._allowed("opn", defer_to_shading=True) is False

    def test_deferring_to_the_shading_end_means_no_drive_here(self):
        assert self._allowed("shd", defer_to_shading_end=True) is False

    # --- the manual policy: conservative for re-positioning, live parity for transitions ---
    MANUAL = staticmethod(lambda: _branch_var(RECOVERY, "manual_holds_reposition"))

    def _manual_hold(self, **over):
        base = dict(helper_state_manual=True, override_expired=False,
                    caught_up_closing=False, caught_up_opening=False,
                    recovered_state="cls")
        base.update(over)
        return _render_bool(self.MANUAL(), {}, **base)

    def test_a_manual_override_holds_a_pure_reposition(self):
        """A recovery run with no base transition has no live event to replay - the
        recorded intervention wins (named recovery-only policy, recovery-parity.md)."""
        assert self._manual_hold() is True
        assert self._allowed("cls", manual_holds_reposition=True) is False

    def test_a_caught_up_transition_follows_the_live_override_gate(self):
        """The flip already passed base_gates.*.override_ok, so the drive proceeds
        exactly like the live handler (which drives - and clears man - when no
        ignore_*_after_manual option is configured)."""
        assert self._manual_hold(caught_up_closing=True) is False
        assert self._manual_hold(caught_up_opening=True) is False

    def test_an_expired_manual_override_does_not_hold(self):
        assert self._manual_hold(override_expired=True) is False

    def test_lockout_overrules_a_manual_override(self):
        """Invariant 6: lockout is a safety feature and beats manual intent."""
        assert self._manual_hold(recovered_state="lock") is False

    def test_no_manual_override_nothing_holds(self):
        assert self._manual_hold(helper_state_manual=False) is False

    def test_the_position_only_recovery_shortcut_is_gone(self):
        with pytest.raises(AssertionError):
            _branch_var(RECOVERY, "recovery_in_position")


# ════════════════════════════════════════════════════════════════════════════
# Recovery gate: what actually lands in the helper
# ════════════════════════════════════════════════════════════════════════════
class TestRecoveryPersists:
    """A recovery that computes the right thing and then writes the stale one is
    worthless - and every field here is read back as a fallback on the next outage."""

    def _render_field(self, field, **variables):
        return _render(_recovery_update_values()[field], {}, **variables)

    def test_the_re_derived_base_is_written(self):
        assert self._render_field("bas", new_base="cls") == "cls"

    def test_the_re_read_window_is_written(self):
        assert self._render_field("win", recovered_window="tlt") == "tlt"

    def test_the_live_force_is_written(self):
        assert self._render_field("frc", live_force="vnt") == "vnt"

    @pytest.mark.parametrize("present,expected", [(True, "1"), (False, "0")])
    def test_the_re_read_resident_is_written(self, present, expected):
        """res is the fallback state_resident reads on the NEXT sensor dropout. Leaving
        it stale after a presence change during the outage poisons that fallback."""
        assert self._render_field("res", state_resident=present) == expected

    def test_the_recovered_pending_is_written(self):
        assert self._render_field("pnd", new_pending="beg") == "beg"

    def test_base_timestamps_are_stamped_only_on_a_real_change(self):
        args = dict(helper_ts_open=111, helper_ts_close=222, stale_day=False)
        ts = _recovery_update_values()["ts"]
        assert _render(ts["cls"], {}, new_base="cls", helper_state_base="opn", **args) == "now"
        assert _render(ts["cls"], {}, new_base="cls", helper_state_base="cls", **args) == "222"
        assert _render(ts["opn"], {}, caught_up_opening=True, recovered_state="opn", **args) == "now"
        assert _render(ts["opn"], {}, caught_up_opening=False, recovered_state="opn", **args) == "111"

    def test_ts_opn_is_not_stamped_when_the_opening_lands_in_shading(self):
        """Live parity: the opening branch's 'Shading detected' leaf (O-C) records
        bas: 'opn' WITHOUT stamping ts.opn - the shading, not the opening, happened.
        The caught-up opening mirrors that omission (test_recovery_live_parity.py
        pins the paired outcome)."""
        ts = _recovery_update_values()["ts"]
        assert _render(ts["opn"], {}, caught_up_opening=True, recovered_state="shd",
                       helper_ts_open=111, stale_day=False) == "111"

    def test_recovery_does_not_copy_a_snapshot_manual_value(self):
        assert "man" not in _recovery_update_values()

    def test_an_expired_override_is_an_explicit_transition(self):
        assert any(
            "override_expired" in str(s.get("if", ""))
            and "dict(update_values, man=0)" in str(s.get("then", ""))
            for s in _walk_steps(_branch_body(RECOVERY))
        )

    def test_the_users_override_reset_action_runs_for_a_swallowed_reset(self):
        """BRANCH 10 runs it on every reset. A reset caught up by the recovery must not
        silently skip the notification/scene the user wired to it."""
        assert any(
            "override_expired" in str(s.get("if", ""))
            and "auto_override_reset_action" in str(s.get("then", ""))
            for s in _walk_steps(_branch_body(RECOVERY))
        ), "override_reset_action is not run when the recovery clears an expired override"


# ════════════════════════════════════════════════════════════════════════════
# The automation was switched off and on again
#
# This is NOT a restart. No entity became unavailable, and `homeassistant: start` does
# not fire. Nothing reports it - yet every latching trigger (shading execution, override
# reset) is already true when the triggers are re-attached, so it can never fire again.
# ════════════════════════════════════════════════════════════════════════════
class TestAutomationResumed:
    TPL = staticmethod(lambda: BP["variables"]["automation_resumed"])

    def _run(self, *, helper_written, attached):
        return _render_bool(self.TPL(), {}, helper_ts_write=helper_written,
                            this={"last_changed": attached})

    def test_a_helper_older_than_the_switch_on_means_resumed(self):
        """`this` is a snapshot taken when the triggers were attached, so last_changed is
        the moment the automation was switched on."""
        assert self._run(helper_written=NOW_TS - 86400 * 3, attached=NOW - datetime.timedelta(minutes=5)) is True

    def test_a_helper_written_after_the_switch_on_means_business_as_usual(self):
        """Self-clearing: once the recovery has written the helper, this must go false -
        otherwise EVERY subsequent trigger would be swallowed by the recovery."""
        assert self._run(helper_written=NOW_TS, attached=NOW - datetime.timedelta(minutes=5)) is False

    def test_a_fresh_helper_is_not_a_resume(self):
        """t == 0 means CCA never wrote it - there is nothing to recover, and the init
        step owns that case."""
        assert self._run(helper_written=0, attached=NOW - datetime.timedelta(minutes=5)) is False

    def test_no_this_available_degrades_to_not_resumed(self):
        assert _render_bool(self.TPL(), {}, helper_ts_write=NOW_TS - 3600, this=None) is False


class TestResumeTrigger:
    """The trigger that makes the resume noticeable at all - without polling.

    Since #617 it reads the attach moment LIVE from the automation's own state instead
    of trusting `this`: on automation.turn_on HA attaches the triggers BEFORE it writes
    the on-state, so the `this` snapshot still holds the pre-enable state - last_changed
    is the moment the automation was switched OFF, the template was true from the start,
    and the single false -> true edge could never happen. On a reload/save the snapshot
    does not even exist yet. Only `this.entity_id` is trustworthy (an entity id cannot
    go stale), and it is captured in trigger_variables as `automation_entity`."""

    AUTOMATION = "automation.cca_test"

    def _tpl(self) -> str:
        for t in BP["triggers"]:
            if t.get("id") == "t_recovery" and "automation_entity" in str(t.get("value_template", "")):
                return t["value_template"]
        raise AssertionError("resume trigger not found")

    def _run(self, *, helper_t, attached, now_offset_s, helper_win="cls",
             automation_state="on", automation_entity=None,
             cover_state="open", opened_state="off", tilted_state="off",
             position_source="current_position_attr", custom_sensor_state=None,
             vent=True):
        helper = ('{"bas":"opn","shd":0,"pnd":"non","win":"%s","frc":"non","res":0,"man":0,"v":6,"t":%d}'
                  % (helper_win, helper_t))
        entities = {
            "input_text.h": helper,
            self.AUTOMATION: automation_state,
            "cover.blind": cover_state,
            "binary_sensor.opened": opened_state,
            "binary_sensor.tilted": tilted_state,
            "sensor.pos": custom_sensor_state if custom_sensor_state is not None else "unknown",
        }
        env = _env(entities, last_changed={self.AUTOMATION: attached})
        env.globals["now"] = lambda: attached + datetime.timedelta(seconds=now_offset_s)
        env.filters["from_json"] = lambda v, default=None: __import__("json").loads(v)
        out = env.from_string(self._tpl()).render(
            cover_status_helper="input_text.h",
            invalid_states=INVALID_STATES,
            automation_entity=self.AUTOMATION if automation_entity is None else automation_entity,
            blind="cover.blind",
            position_source=position_source,
            custom_position_sensor="sensor.pos" if custom_sensor_state is not None else [],
            contact_window_opened="binary_sensor.opened",
            contact_window_tilted="binary_sensor.tilted",
            is_ventilation_enabled=vent,
        ).strip()
        return out == "True"

    ATTACHED = NOW - datetime.timedelta(days=3)
    STALE_T = int((NOW - datetime.timedelta(days=4)).timestamp())

    def test_it_is_false_at_attach_time_which_is_what_arms_it(self):
        """THE WHOLE POINT. A template trigger only fires on false -> true. At attach time
        the helper is ALREADY stale, so without the 60 s offset the template would be true
        from the start, the trigger would never arm, and it would never fire."""
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=0) is False
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=59) is False

    def test_it_fires_a_minute_after_the_automation_came_back(self):
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61) is True

    def test_it_does_not_read_the_this_snapshot(self):
        """#617: `this` in a trigger template is a snapshot from BEFORE the re-enable
        (stale timestamps) - or None on a reload. Any `this.` read inside the template
        reintroduces the dead trigger; only trigger_variables may touch it (entity id)."""
        assert "this." not in self._tpl()

    def test_it_stays_dark_while_the_automation_still_reads_off(self):
        """The turn_on sequence: attach happens first, the on-write follows. At the attach
        render the state machine still holds 'off' with last_changed = the switch-OFF
        moment, hours old - trusting it would make the template true from the start
        (the #617 failure). Reading 0 instead keeps the attach render false, which arms
        the trigger; the on-write then lands as a tracked state change."""
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED - datetime.timedelta(hours=6),
                         now_offset_s=6 * 3600, automation_state="off") is False

    def test_no_entity_id_degrades_to_never_true(self):
        """A reload/save re-creates the automation before its first state write: no `this`
        snapshot at attach, so automation_entity is ''. The template must stay false (not
        error) - the automation_reloaded event trigger owns that path."""
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=3600,
                         automation_entity="") is False
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=3600,
                         automation_entity="automation.gone") is False

    def test_it_stays_quiet_when_the_helper_is_current(self):
        """No polling: an automation that was never off never fires this trigger."""
        fresh = int((NOW - datetime.timedelta(days=2)).timestamp())  # written after attach
        assert self._run(helper_t=fresh, attached=self.ATTACHED, now_offset_s=3600) is False

    def test_a_fresh_helper_does_not_fire_it(self):
        assert self._run(helper_t=0, attached=self.ATTACHED, now_offset_s=3600) is False

    # The readiness clauses. This trigger has exactly ONE false->true edge; if it fires
    # into a run the availability gates block, the edge is consumed, the template stays
    # true, and it never fires again. automation_resumed then claims the first regular
    # trigger - which with the opt-in OFF is a hygiene-only stop that eats the event
    # (e.g. the 07:00 opening while the cover took minutes to come back after a restart).
    def test_it_waits_for_the_cover_to_be_usable(self):
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61,
                         cover_state="unavailable") is False
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61,
                         cover_state="open") is True

    def test_it_waits_for_the_custom_position_sensor_when_it_is_the_source(self):
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61,
                         position_source="custom_sensor", custom_sensor_state="unavailable") is False
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61,
                         position_source="custom_sensor", custom_sensor_state="42") is True

    def test_it_waits_for_a_missing_contact_only_while_the_window_was_open(self):
        """Mirrors the Tier-2 contact gate exactly: a stateless contact only blocks while
        its invalid read contradicts the last known window state (#622)."""
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61,
                         helper_win="opn", opened_state="unavailable") is False
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61,
                         helper_win="cls", opened_state="unavailable") is True
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61,
                         helper_win="tlt", opened_state="unavailable", tilted_state="on") is True
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61,
                         helper_win="tlt", tilted_state="unavailable") is False
        assert self._run(helper_t=self.STALE_T, attached=self.ATTACHED, now_offset_s=61,
                         helper_win="opn", opened_state="unavailable", vent=False) is True

    def test_it_is_a_recovery_trigger(self):
        assert any(t.get("value_template") == self._tpl() and t["id"] == "t_recovery"
                   for t in BP["triggers"])


class TestReloadEventTrigger:
    """The resume prompt for the path the template trigger cannot see (#617).

    A reload/save re-creates the automation entity BEFORE its first state write, so at
    trigger attach there is no `this` snapshot and no entity id - the resume template
    stays dark forever for that path. The automation_reloaded event fires once per
    reload, after the new entities are attached; the recovery gate claims the run via
    automation_resumed. The event reaches EVERY automation, so an unclaimed run (someone
    else's automation was saved) is stopped silently before the dispatch."""

    SILENCER = "Reload event without a resume"

    def _trigger(self) -> dict:
        return next(t for t in BP["triggers"] if t.get("id") == "t_automation_reloaded")

    def test_it_listens_to_the_reload_event(self):
        t = self._trigger()
        assert t["trigger"] == "event"
        assert t["event_type"] == "automation_reloaded"

    def test_it_is_not_gated_on_the_opt_in(self):
        """Same rule as the resume trigger: the run it starts only cleans the helper
        (will_drive gates the movement), so it prevents wrong movements rather than
        causing one - not what the opt-in guards against."""
        assert "is_recovery_enabled" not in self._trigger().get("enabled", "")
        assert "cover_status_helper" in self._trigger()["enabled"]

    def test_a_resumed_run_is_claimed_by_the_recovery_gate(self):
        gate = next(c for c in _branch_gate(RECOVERY) if "automation_resumed" in str(c))
        assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id="t_automation_reloaded"),
                            automation_resumed=True) is True

    def test_an_unclaimed_run_is_stopped_before_the_dispatch(self):
        """The silencer sits BETWEEN the recovery gate and the dispatch: a claimed run
        never reaches it (the gate ends in stop:), an unclaimed one must not fall into
        the dispatch - no branch knows the id, and the config-check default would run
        on every save of any automation in the household."""
        steps = BP["actions"]
        gate = next(i for i, s in enumerate(steps)
                    if isinstance(s, dict) and str(s.get("alias", "")).startswith(RECOVERY))
        silencer = next(i for i, s in enumerate(steps)
                        if isinstance(s, dict) and str(s.get("alias", "")).startswith(self.SILENCER))
        choose = next(i for i, s in enumerate(steps)
                      if isinstance(s, dict) and isinstance(s.get("choose"), list)
                      and len(s["choose"]) > 5)
        assert gate < silencer < choose
        step = steps[silencer]
        assert any("stop" in s for s in step["then"])
        cond = step["if"][0]
        assert _render_bool(cond, {}, trigger=types.SimpleNamespace(id="t_automation_reloaded")) is True
        for tid in ["t_open_1", "t_recovery", "t_manual_position"]:
            assert _render_bool(cond, {}, trigger=types.SimpleNamespace(id=tid)) is False, tid

    def test_the_silencer_is_known_to_the_trace_tools(self):
        """recovery.md: a new pre-dispatch step that can stop: a run needs a
        PRE_DISPATCH_DEFINITIONS entry, or its traces read as 'No branch executed'."""
        import pathlib
        root = pathlib.Path(__file__).resolve().parent.parent
        for tool in ["docs/trace-analyzer/index.html", "docs/trace-compare/index.html"]:
            html = (root / tool).read_text(encoding="utf-8")
            assert self.SILENCER in html, tool


class TestResumedRunClaimsEveryTrigger:
    def test_the_recovery_gate_runs_before_the_dispatch(self):
        """On a resumed run the recovery accepts ANY trigger id. If a dispatch branch could
        run first, it would act on the untrusted helper before the recovery could fix it.
        The gate is a pre-dispatch step, not a numbered branch - so it cannot be reordered
        into the choose by accident, and it leaves the branch indices alone."""
        steps = BP["actions"]
        gate = next(i for i, s in enumerate(steps)
                    if isinstance(s, dict) and str(s.get("alias", "")).startswith(RECOVERY))
        choose = next(i for i, s in enumerate(steps)
                      if isinstance(s, dict) and isinstance(s.get("choose"), list)
                      and len(s["choose"]) > 5)
        assert gate < choose
        assert "if" in steps[gate] and "then" in steps[gate]
        assert not any(b.get("alias", "").startswith(RECOVERY) for b in _top_level_branches()), \
            "the recovery must not also live inside the dispatch choose"

    def test_any_trigger_is_claimed_while_resumed(self):
        gate = next(c for c in _branch_gate(RECOVERY) if "automation_resumed" in str(c))
        for tid in ["t_open_1", "t_close_5", "t_contact_opened_changed",
                    "t_shading_start_pending_1", "t_reset_timeout", "t_automation_reloaded"]:
            assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id=tid),
                                automation_resumed=True) is True, tid

    @pytest.mark.parametrize("tid", ["t_manual_position", "t_manual_tilt"])
    def test_the_manual_triggers_are_exempt_from_the_claim(self, tid):
        """The one exception to the claim, and it mirrors the contact gate's exemption:
        the manual handler never drives, it only RECORDS the intervention (man: 1, ts.man).
        If the recovery claimed the run, man: 1 would never be written, the recovery would
        read the stale man: 0 as "no override" and drive the cover back to the cascade target
        - fighting the move the user just made."""
        gate = next(c for c in _branch_gate(RECOVERY) if "automation_resumed" in str(c))
        assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id=tid),
                            automation_resumed=True) is False
        # ... but an explicit t_recovery run is still a recovery, whatever else is going on
        assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id="t_recovery"),
                            automation_resumed=True) is True

    def test_the_manual_handler_is_reachable_on_a_resumed_run(self):
        """The other half of the exemption: with the recovery not claiming it, the manual
        branch must actually be the one that runs - it is what writes man: 1."""
        manual = next(b for b in _top_level_branches()
                      if "manual position changes" in b.get("alias", ""))
        gate = [c for c in manual["conditions"] if "trigger.id in" in str(c)]
        assert gate and _render_bool(gate[0], {}, trigger=types.SimpleNamespace(id="t_manual_position"))

    def test_normal_runs_are_not_claimed(self):
        gate = next(c for c in _branch_gate(RECOVERY) if "automation_resumed" in str(c))
        for tid in ["t_open_1", "t_close_5", "t_manual_position"]:
            assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id=tid),
                                automation_resumed=False) is False, tid
        assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id="t_recovery"),
                            automation_resumed=False) is True


# ════════════════════════════════════════════════════════════════════════════
# The date changed while the automation was off
# ════════════════════════════════════════════════════════════════════════════
class TestStaleDay:
    """The 23:55 midnight reset clears shd/pnd every night. If the automation was off, it
    never ran - so a shading from three days ago still reads as active, and the first
    trigger after switching on would drive the cover into the shading position."""

    STALE = staticmethod(lambda: BP["variables"]["stale_day"])
    SHADE = staticmethod(lambda: _branch_var(RECOVERY, "recovered_shade"))

    def test_a_write_from_an_earlier_day_is_a_stale_day(self):
        assert _render_bool(self.STALE(), {}, helper_ts_write=NOW_TS - 86400 * 3) is True

    def test_a_write_from_today_is_not(self):
        assert _render_bool(self.STALE(), {}, helper_ts_write=NOW_TS - 3600) is False

    def test_a_month_old_write_on_the_same_day_of_month_is_still_stale(self):
        """A day-of-month compare would collapse here and read as 'today'."""
        month_ago = NOW.replace(month=NOW.month - 1).timestamp()
        assert _render_bool(self.STALE(), {}, helper_ts_write=month_ago) is True

    def test_a_fresh_helper_is_not_a_stale_day(self):
        assert _render_bool(self.STALE(), {}, helper_ts_write=0) is False

    def test_shading_from_an_earlier_day_is_dropped(self):
        assert _render_bool(self.SHADE(), {}, helper_state_shade=True, stale_day=True) is False

    def test_shading_from_today_survives(self):
        assert _render_bool(self.SHADE(), {}, helper_state_shade=True, stale_day=False) is True

    def test_the_cleared_shading_is_persisted(self):
        uv = _recovery_update_values()
        assert _render(uv["shd"], {}, recovered_shade=False) == "0"
        assert _render(uv["shd"], {}, recovered_shade=True) == "1"

    def test_ts_shd_is_NOT_stamped_when_the_shading_is_cleared(self):
        """The midnight reset may stamp ts.shd because it runs at 23:55 on the SAME day.
        This branch runs on the new day - stamping it with today would make the
        once-per-day guard block today's shading (Bug Pattern V)."""
        assert "shd" not in _recovery_update_values()["ts"]

    @pytest.mark.parametrize("field,helper_ts", [("opn", "helper_ts_open"), ("cls", "helper_ts_close")])
    def test_base_timestamps_from_an_earlier_day_are_zeroed(self, field, helper_ts):
        """They gate the 'only open/close once a day' guards. A timestamp from days ago
        must not be able to suppress today's opening or closing."""
        ts = _recovery_update_values()["ts"][field]
        args = {"new_base": field, "helper_state_base": field,
                "caught_up_opening": False, "recovered_state": field,
                "helper_ts_open": 111, "helper_ts_close": 222}
        assert _render(ts, {}, stale_day=True, **args) == "0"
        assert _render(ts, {}, stale_day=False, **args) == ("111" if field == "opn" else "222")


class TestOpeningGuardIsDateSafe:
    """The 'only open once a day' guard compared the DAY OF MONTH, so a ts.opn from exactly
    one month ago read as 'already opened today' and suppressed the opening."""

    def _guard(self) -> str:
        return _action_var("base_gates")["opening"]["once_ok"]

    def _run(self, ts_open):
        # ts_man above ts_open, so the manual clause (Issue #311) cannot mask the date check
        return _render_bool(self._guard(), {}, prevent_flags={"opening_multiple_times": True},
                            helper_ts_open=ts_open, helper_ts_man=NOW_TS)

    def test_opened_today_blocks(self):
        assert self._run(NOW_TS - 3600) is False

    def test_opened_yesterday_allows(self):
        assert self._run(NOW_TS - 86400) is True

    def test_opened_exactly_one_month_ago_allows(self):
        assert self._run(NOW.replace(month=NOW.month - 1).timestamp()) is True

    def test_a_never_opened_helper_allows(self):
        assert self._run(0) is True


# ════════════════════════════════════════════════════════════════════════════
# Contact handler: resident_now has the same fallback as state_resident
# ════════════════════════════════════════════════════════════════════════════
class TestContactHandlerResidentFallback:
    def _tpl(self) -> str:
        text = BLUEPRINT_PATH.read_text(encoding="utf-8")
        block = re.search(r"resident_now: >-\n(.*?)\n\s+# ", text, re.S)
        assert block, "resident_now not found"
        return block.group(1)

    @pytest.mark.parametrize("sensor_state,res,expected", [
        ("on", 0, True),
        ("off", 1, False),
        ("unavailable", 1, True),   # fallback: last known presence
        ("unavailable", 0, False),
    ])
    def test_fallback_matches_state_resident(self, sensor_state, res, expected):
        """The contact handler re-reads presence after its delay. Without the same
        fallback, a dropped sensor reads as 'away' and the privacy close is lost."""
        assert _render_bool(
            self._tpl(),
            {"binary_sensor.res": sensor_state},
            resident_sensor="binary_sensor.res",
            helper_json={"res": res},
            invalid_states=INVALID_STATES,
        ) is expected


# ════════════════════════════════════════════════════════════════════════════
# Triggers + wiring
# ════════════════════════════════════════════════════════════════════════════
class TestRecoveryTriggers:
    def _recovery(self) -> list[dict]:
        return [t for t in BP["triggers"] if t.get("id") == "t_recovery"]

    def test_homeassistant_start_is_a_recovery_trigger(self):
        """Covers sources that restore straight to a value (no unavailable phase)."""
        assert any(t["trigger"] == "homeassistant" and t.get("event") == "start" for t in self._recovery())

    @pytest.mark.parametrize("entity_input", [
        "blind", "cover_status_helper", "custom_position_sensor",
        "contact_window_opened", "contact_window_tilted", "resident_sensor",
        "default_brightness_sensor", "default_sun_sensor", "shading_forecast_sensor",
        "calendar_entity", "workday_sensor",
    ])
    def test_every_source_reports_back(self, entity_input):
        """Condition-only sources (brightness, sun, forecast, calendar, workday) never
        block a run, but their return is what makes a missed shading re-evaluable."""
        assert any(t.get("entity_id") == entity_input for t in self._recovery()), entity_input

    def test_recovery_triggers_fire_on_recovery_only(self):
        for t in self._recovery():
            if t["trigger"] != "state":
                continue
            assert t["from"] == ["unavailable", "unknown"]
            assert t["not_to"] == ["unavailable", "unknown"]
            assert t["for"] == {"seconds": 30}

    def test_queue_survives_one_run_per_recovering_source(self):
        assert BP["max"] >= len(self._recovery())

    def _forecast_gate(self) -> list[str]:
        """The conditions of the `weather.get_forecasts` step in the actions."""
        for step in BP["actions"]:
            if not isinstance(step, dict) or "if" not in step:
                continue
            if any(str(a.get("action")) == "weather.get_forecasts"
                   for a in step.get("then", []) if isinstance(a, dict)):
                return [c for c in step["if"] if isinstance(c, str)]
        raise AssertionError("no weather.get_forecasts step found")

    def test_forecast_is_loaded_for_the_recovery(self):
        """Without it shading_start_warranted is false whenever a forecast condition
        is configured, and the recovery would never re-arm shading (Bug Pattern T)."""
        gate = next(c for c in self._forecast_gate() if "regex_match" in c)
        assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id="t_recovery"),
                            automation_resumed=False) is True

    def test_forecast_is_loaded_for_a_live_manual_reset(self):
        """A reset runs the recovery reducer, including recovered shading."""
        gate = next(c for c in self._forecast_gate() if "regex_match" in c)
        assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id="t_reset_timeout"),
                            manual_reset_event=True, automation_resumed=False) is True

    @pytest.mark.parametrize("tid", ["t_close_1", "t_resident_update", "t_contact_tilted_changed"])
    def test_forecast_is_loaded_on_a_resumed_run_claimed_by_any_trigger(self, tid):
        """The resumed-run backstop turns ANY trigger into a recovery, and that run evaluates
        shading_start_warranted for recovered_pending. Gating the forecast load on trigger ids
        alone left it unloaded there: forecast_temp_valid / forecast_weather_valid render false
        whenever the user configured those conditions, so the recovery refuses a shading the
        conditions actually warrant - and the helper write clears automation_resumed, so the
        miss is permanent for that day (the shading triggers latched during the off-period).
        Bug Pattern T, one trigger-id set further out."""
        gate = next(c for c in self._forecast_gate() if "regex_match" in c)
        assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id=tid),
                            automation_resumed=False) is False, "premise: not an opening trigger"
        assert _render_bool(gate, {}, trigger=types.SimpleNamespace(id=tid),
                            automation_resumed=True) is True

    def _calendar_gate_or(self) -> list[str]:
        """The trigger-id OR of the `calendar.get_events` step in the actions."""
        for step in BP["actions"]:
            if not isinstance(step, dict) or "if" not in step:
                continue
            if any(str(a.get("action")) == "calendar.get_events"
                   for a in step.get("then", []) if isinstance(a, dict)):
                or_cond = next(c for c in step["if"] if isinstance(c, dict) and "or" in c)
                return [c for c in or_cond["or"] if isinstance(c, str)]
        raise AssertionError("no calendar.get_events step found")

    def _calendar_gate_passes(self, tid: str, resumed: bool,
                              manual_reset_event: bool = False) -> bool:
        return any(_render_bool(c, {}, trigger=types.SimpleNamespace(id=tid),
                                automation_resumed=resumed,
                                manual_reset_event=manual_reset_event)
                   for c in self._calendar_gate_or())

    def test_calendar_events_are_loaded_for_the_recovery(self):
        """Same shape as the forecast gate, one step further down (Bug Pattern T, again):
        recovered_base re-derives the base state from is_daytime_phase/is_evening_phase,
        whose calendar clauses need calendar_open_start/calendar_close_start - and those
        parse from the calendar.get_events result. Without the load they are none, the
        phases render false, recovered_base falls back to the stale helper, and the
        orphan-audit row 'missed calendar opening/closing -> repaired by recovered_base'
        is silently dead for every calendar-controlled user. recovered_due/arm lose the
        window-start deferral (Bug Pattern L) the same way."""
        assert self._calendar_gate_passes("t_recovery", resumed=False) is True

    def test_calendar_events_are_loaded_for_a_live_manual_reset(self):
        """The reset's recovered base may depend on a calendar opening/closing."""
        assert self._calendar_gate_passes(
            "t_reset_timeout", resumed=False, manual_reset_event=True
        ) is True

    @pytest.mark.parametrize("tid", ["t_resident_update", "t_contact_tilted_changed"])
    def test_calendar_events_are_loaded_on_a_resumed_run_claimed_by_any_trigger(self, tid):
        assert self._calendar_gate_passes(tid, resumed=False) is False, "premise: not a calendar-gate id"
        assert self._calendar_gate_passes(tid, resumed=True) is True

    def _resume_trigger(self) -> dict:
        return next(t for t in self._recovery()
                    if t["trigger"] == "template" and "automation_entity" in t["value_template"])

    FORCE_ENTITIES = ["auto_up_force", "auto_down_force",
                      "auto_shading_start_force", "auto_ventilate_force"]

    # The sources of the availability gates. While one of them is unusable the gate blocks
    # EVERY run, so the outage eats the latching triggers and strands the state the blocked
    # runs would have written. Their return is the only moment CCA can notice that, and the
    # repair prevents a wrong movement instead of causing one - so it is not opt-in.
    GATE_SOURCES = ["blind", "cover_status_helper", "custom_position_sensor",
                    "contact_window_opened", "contact_window_tilted"]

    # Never blocks a run: their outage strands nothing, their return is pure catch-up.
    CATCH_UP_ONLY = ["resident_sensor", "default_brightness_sensor", "default_sun_sensor",
                     "shading_forecast_sensor", "calendar_entity",
                     "workday_sensor", "workday_sensor_tomorrow", "force_pause"]

    # Pure shading-condition sensors: never block a run, and their own start/end
    # triggers carry the invalid-state guard, so the return edge IS the re-evaluation.
    SHADING_CONDITION_ONLY = ["shading_brightness_sensor", "shading_temperatur_sensor1",
                              "shading_temperatur_sensor2", "shading_forecast_temp_sensor",
                              "shading_custom_sensor"]

    def _ungated(self) -> list[dict]:
        return [self._resume_trigger()] + [
            t for t in self._recovery()
            if t.get("entity_id") in self.FORCE_ENTITIES + self.GATE_SOURCES]

    def test_recovery_is_opt_in_and_defaults_to_never(self):
        """Users must explicitly opt in to cover movements. A source recovery trigger that
        exists only to CATCH UP is gated at the trigger (no run, no trace, no drive while
        disabled - same rationale as the #550 trigger-level filtering)."""
        for entity_input in self.CATCH_UP_ONLY:
            t = next(t for t in self._recovery() if t.get("entity_id") == entity_input)
            assert "is_recovery_enabled" in t.get("enabled", ""), entity_input
        section = BP["blueprint"]["input"]["feature_section"]["input"]
        assert section["enable_recovery"]["default"] == "never"

    @pytest.mark.parametrize("entity_input", SHADING_CONDITION_ONLY)
    def test_a_pure_shading_condition_sensor_has_no_recovery_trigger(self, entity_input):
        """#713 (Bug Pattern BB): a template / PV-based custom condition sensor is
        unavailable every night BY DESIGN. Its t_recovery turned every sunrise into an
        outage catch-up - a full base re-derivation with a drive - although the sensor
        never blocks a run (nothing was swallowed) and both of its own shading triggers
        already fire on the very same return edge, with the end waiting time. The
        sibling shading sensors never had one; the custom sensor now matches them."""
        assert not any(t.get("entity_id") == entity_input for t in self._recovery()), entity_input

    def _trigger(self, trigger_id: str) -> dict:
        return next(t for t in BP["triggers"] if t.get("id") == trigger_id)

    def test_the_custom_sensor_re_evaluates_on_its_own_return_edge(self):
        """The precondition for dropping its recovery trigger: both _8 templates read
        false while the sensor is unavailable and true once it is back in the matching
        state - a false -> true edge HA fires on. The end edge additionally holds the
        configured waiting time (#696), which the recovery run used to skip."""
        start = self._trigger("t_shading_start_pending_8")
        end = self._trigger("t_shading_end_pending_8")
        for t in (start, end):
            assert "states(shading_custom_sensor) not in invalid_states" in t["value_template"]
        ctx = dict(shading_custom_sensor="binary_sensor.pv_shade", invalid_states=INVALID_STATES)
        for state, fires_start, fires_end in (("unavailable", False, False),
                                               ("unknown", False, False),
                                               ("on", True, False),
                                               ("off", False, True)):
            entities = {"binary_sensor.pv_shade": state}
            assert _render_bool(start["value_template"], entities, **ctx) is fires_start, state
            assert _render_bool(end["value_template"], entities, **ctx) is fires_end, state
        assert end["for"] == {"seconds": "shading_waitingtime_end"}
        assert "for" not in start

    def test_a_restart_is_only_caught_up_in_the_always_mode(self):
        """The whole point of the three-way split: a Home Assistant restart and a Zigbee
        gateway that dropped out over the closing time are different events. homeassistant:
        start fires only for the first one, so it belongs to 'always' alone."""
        t = next(t for t in self._recovery() if t["trigger"] == "homeassistant")
        assert t["enabled"] == "{{ recovery_mode == 'always' }}"

    @pytest.mark.parametrize("entity_input", GATE_SOURCES)
    def test_the_gate_sources_are_not_gated_on_the_opt_in(self, entity_input):
        """Third application of the cause-vs-prevent rule (after the resume trigger and the
        force entities). These are the entities the availability gates block on. While one of
        them is unusable EVERY run is dropped - including the latching ones, which never fire
        again: a shading execution that came due, an override reset that elapsed. And the frc /
        win / res a blocked run would have written stays stale, which makes the cascade produce
        wrong movements on every later trigger. Nothing else reports any of this: no restart
        happened, so neither homeassistant: start nor the resume trigger fires. Gating these
        away left the automation permanently broken by a gateway hiccup - with the catch-up
        off the run they start is hygiene-only (will_drive false)."""
        t = next(t for t in self._recovery() if t.get("entity_id") == entity_input)
        assert "is_recovery_enabled" not in t.get("enabled", "")
        if entity_input != "blind":  # the cover is mandatory, so it carries no enabled: at all
            assert entity_input in t["enabled"], "still gated on the input being configured"

    def test_the_resume_trigger_is_deliberately_not_gated(self):
        """The first exception, and the reason for the cause-vs-prevent rule. A resumed
        automation holds a helper that may be days old; acting on it drives the cover WRONGLY
        (a shading from an earlier day still reads as active, an override reset that came due
        while the automation was off can never fire again). The run it starts only cleans the
        helper and stops - will_drive gates the movement - so it prevents a wrong movement
        rather than causing one, which is not what the opt-in guards against."""
        assert "is_recovery_enabled" not in self._resume_trigger().get("enabled", "")

    @pytest.mark.parametrize("entity_input", FORCE_ENTITIES)
    def test_the_force_entity_triggers_are_not_gated_either(self, entity_input):
        """Same rule, second application. frc is a PERSISTED field that effective_state reads,
        so a stale frc does not merely miss an event - it holds the whole cascade in the force
        state and produces wrong movements on every later trigger. The force's own trigger uses
        from: "on", so unavailable -> off never fires it, and live_force deliberately keeps
        reading the recorded force as active while its entity is unreadable. Without this
        trigger the force would stay recorded indefinitely with the opt-in off."""
        t = next(t for t in self._recovery() if t.get("entity_id") == entity_input)
        assert "is_recovery_enabled" not in t.get("enabled", "")
        assert entity_input in t["enabled"], "still gated on the input being configured"

    def test_the_force_pause_trigger_stays_gated(self):
        """The counter-example that keeps the rule honest: is_paused is read live from the
        entity and nothing about the pause is persisted, so its return leaves no stale claim
        to correct. All a recovery run could do is drive the cover back into the force position
        the pause suspended - a catch-up, which is what the opt-in buys."""
        t = next(t for t in self._recovery() if t.get("entity_id") == "force_pause")
        assert "is_recovery_enabled" in t.get("enabled", "")

    def test_the_opt_in_gates_the_drive_not_the_hygiene(self):
        """The switch buys exactly one thing: permission to MOVE the cover."""
        assert "recovery_catch_up" in _branch_var(RECOVERY, "will_drive")
        assert _branch_var(RECOVERY, "drive_plan")["run"] == "{{ will_drive }}"
        # ... and the helper clean-up must not depend on it (Invariant 7 keeps man tied
        # to the actual drive, so it may reference will_drive).
        uv = _recovery_update_values()
        for key in ("win", "res", "frc", "shd", "pnd"):
            assert "recovery_catch_up" not in str(uv[key]), key
            assert "will_drive" not in str(uv[key]), key

    def _direction_gate(self) -> dict:
        return next(s for s in _walk_steps(_branch_body(RECOVERY))
                    if "additional condition" in str(s.get("alias", "")))

    def test_catching_up_the_base_state_needs_the_opt_in(self):
        """Writing bas: 'cls' for a closing the outage swallowed is a deferred movement:
        a later branch would drive the cover into it. So the WRITE is a catch-up, even
        though this run does not drive - and with the catch-up off the flip branches are
        not selected and the default keeps the helper's base state."""
        gate = self._direction_gate()
        for branch in gate["choose"]:
            flip = next(c for c in branch["conditions"] if isinstance(c, str))
            assert "recovery_catch_up" in flip, branch["alias"]
        assert gate["default"][0]["variables"]["new_base"] == "{{ helper_state_base }}"
        assert _recovery_update_values()["bas"] == "{{ new_base }}"

    def test_the_additional_condition_gates_a_caught_up_base_flip(self):
        """The recovery used to re-derive the base state from the schedule ALONE, so a
        scheduled movement the user's additional condition had deliberately suppressed was
        replayed as if it had merely been missed (real report: opening blocked all morning by
        an additional condition, a restart flipped bas to opn and the cover opened). The flip
        direction decides which condition applies, so it has to be a choose; the shared
        anchor keeps the downstream reconciliation structurally identical.

        Since #698 (and its closing mirror) both direction conditions are effect
        gates like is_up_enabled / is_down_enabled: neither flip carries a !input
        condition any more - the base state advances, and recovery_up_condition_hold /
        recovery_down_condition_hold withhold the drive toward the open / close
        position (the report's movement stays suppressed, only the state
        progresses). The choose stays: the flip direction decides which base and
        which recovered_shade the shared body reconciles."""
        branches = self._direction_gate()["choose"]
        opening = next(b for b in branches if "opening" in b["alias"])
        closing = next(b for b in branches if "closing" in b["alias"])
        for branch in (opening, closing):
            assert not any(isinstance(c, dict) and "condition" in c
                           for c in branch["conditions"]), branch["alias"]
        assert "'opn'" in next(c for c in opening["conditions"] if isinstance(c, str))
        assert "'cls'" in next(c for c in closing["conditions"] if isinstance(c, str))
        # Both flip branches and the default only decide new_base (and the
        # closing flip's recovered_shade); the ONE shared body runs right after
        # the choose (#717: script variables are global since HA 2025.4, so the
        # reconciliation no longer has to be aliased into every branch). Refusing
        # a flip therefore never costs the hygiene - it only keeps the base state.
        gate = self._direction_gate()
        for seq in [b["sequence"] for b in branches] + [gate["default"]]:
            assert all("variables" in step for step in seq), seq
            assert all("new_base" in step["variables"] for step in seq), seq
        body = _branch_body(RECOVERY)
        reconcile = body[body.index(gate) + 1]
        assert reconcile.get("alias") == "Recovery: reconcile the cascade and drive"
        assert "recovered_state" in str(reconcile)
        assert "input_text.set_value" in str(reconcile)

    def test_the_opening_condition_is_evaluated_before_the_flip_and_holds_the_drive(self):
        """#698: the opening condition is evaluated once, before the flip, into
        recovered_up_ok; the hold withholds exactly the opn drive (flip AND
        reposition - a restart at noon must not open a cover the condition kept
        closed all morning), and a live force-open keeps its own authority."""
        step = next(s for s in _walk_steps(_branch_body(RECOVERY))
                    if "opening condition" in str(s.get("alias", "")))
        assert step["if"] == [{"condition": "auto_up_condition"}]
        assert step["then"][0]["variables"]["recovered_up_ok"] is True
        assert step["else"][0]["variables"]["recovered_up_ok"] is False
        hold = _branch_var(RECOVERY, "recovery_up_condition_hold")
        assert _render_bool(hold, {}, recovered_state="opn", recovered_up_ok=False,
                            live_force="non") is True
        assert _render_bool(hold, {}, recovered_state="opn", recovered_up_ok=True,
                            live_force="non") is False
        assert _render_bool(hold, {}, recovered_state="opn", recovered_up_ok=False,
                            live_force="opn") is False
        for state in ("lock", "vnt", "shd", "cls"):
            assert _render_bool(hold, {}, recovered_state=state, recovered_up_ok=False,
                                live_force="non") is False
        # the hold is a drive gate, never a write gate
        assert "recovered_up_ok" not in str(_recovery_update_values())
        assert "recovery_up_condition_hold" not in str(_recovery_update_values())

    def test_the_closing_condition_is_evaluated_before_the_flip_and_holds_the_drive(self):
        """#698 mirror: same shape for the closing condition - recovered_down_ok
        before the flip, recovery_down_condition_hold on exactly the cls drive,
        a live force-close keeps its authority."""
        step = next(s for s in _walk_steps(_branch_body(RECOVERY))
                    if "closing condition" in str(s.get("alias", "")))
        assert step["if"] == [{"condition": "auto_down_condition"}]
        assert step["then"][0]["variables"]["recovered_down_ok"] is True
        assert step["else"][0]["variables"]["recovered_down_ok"] is False
        hold = _branch_var(RECOVERY, "recovery_down_condition_hold")
        assert _render_bool(hold, {}, recovered_state="cls", recovered_down_ok=False,
                            live_force="non") is True
        assert _render_bool(hold, {}, recovered_state="cls", recovered_down_ok=True,
                            live_force="non") is False
        assert _render_bool(hold, {}, recovered_state="cls", recovered_down_ok=False,
                            live_force="cls") is False
        for state in ("lock", "vnt", "shd", "opn"):
            assert _render_bool(hold, {}, recovered_state=state, recovered_down_ok=False,
                                live_force="non") is False
        assert "recovered_down_ok" not in str(_recovery_update_values())
        assert "recovery_down_condition_hold" not in str(_recovery_update_values())

    def test_recovery_flag_is_a_static_trigger_variable(self):
        """`enabled:` is evaluated in the limited trigger context (Invariant 10) - the flags
        must not call states(); recovery_mode maps the legacy boolean onto the three modes."""
        for flag in ("recovery_mode", "is_recovery_enabled"):
            assert flag in BP["trigger_variables"]
            assert "states(" not in str(BP["trigger_variables"][flag])

    @pytest.mark.parametrize("stored,expected", [
        ("never", "never"), ("outage", "outage"), ("always", "always"),
        (False, "never"), (True, "always"),   # legacy boolean configs
    ])
    def test_the_legacy_boolean_maps_onto_the_two_ends(self, stored, expected):
        assert _render(BP["trigger_variables"]["recovery_mode"], {},
                       recovery_config=stored) == expected

    @pytest.mark.parametrize("mode,restart,expected", [
        ("never", False, False),
        ("never", True, False),
        ("outage", False, True),     # a source dropped out mid-runtime: catch it up
        ("outage", True, False),     # ... but a restart / reload / save is not that event
        ("always", True, True),
    ])
    def test_the_outage_mode_catches_up_an_outage_but_not_a_restart(self, mode, restart, expected):
        assert _render_bool(_top_var("recovery_catch_up"), {},
                            recovery_mode=mode, is_restart_run=restart) is expected

    # --- is_restart_run: HA's start-up ORDER must not matter ---
    def _restart_run(self, *, attached_ago, resumed=False, from_state=None) -> bool:
        trigger = types.SimpleNamespace()
        if from_state is not None:
            state, changed_ago = from_state
            trigger.from_state = types.SimpleNamespace(
                state=state, last_changed=NOW - datetime.timedelta(seconds=changed_ago))
        return _render_bool(
            _top_var("is_restart_run"), {},
            this=types.SimpleNamespace(last_changed=NOW - datetime.timedelta(seconds=attached_ago)),
            automation_resumed=resumed, trigger=trigger, invalid_states=INVALID_STATES)

    def test_a_resumed_automation_is_always_a_restart_run(self):
        """The primary signal, and the reason the start-up order is irrelevant: the
        availability gates block every run while a critical source is missing, so NOTHING can
        write the helper - automation_resumed therefore stays armed for the whole start-up,
        no matter when the integrations load or when homeassistant: start fires."""
        assert self._restart_run(attached_ago=6 * 3600, resumed=True) is True

    def test_the_settle_window_covers_the_tail_after_the_first_write(self):
        """Once the first passing run has written the helper, automation_resumed is clear -
        so a source still returning right after that needs the window."""
        assert self._restart_run(attached_ago=30) is True
        assert self._restart_run(attached_ago=3 * 3600) is False

    def test_a_slow_integration_after_a_restart_is_still_a_restart(self):
        """THE case the plain settle window got wrong: a Zigbee gateway that only answers 40
        minutes after the restart. On a restart every entity is created unavailable during
        boot, so the outage this run ends BEGAN at the attach - however long the device then
        took. Without this clause the return would read as a mid-runtime outage and the
        'outage' mode would move the cover after a restart, which is exactly what it promises
        not to do."""
        assert self._restart_run(attached_ago=40 * 60,
                                 from_state=("unavailable", 40 * 60 - 5)) is True

    def test_a_mid_runtime_dropout_is_an_outage_however_it_ends(self):
        """The counter-case: the automation attached this morning, the gateway died at 20:00.
        The outage began long after the attach, so it is not part of any restart."""
        assert self._restart_run(attached_ago=12 * 3600,
                                 from_state=("unavailable", 10 * 60)) is False

    def test_an_ordinary_state_trigger_does_not_look_like_a_restart(self):
        """The from_state clause is scoped to a transition OUT of an invalid state - the shape
        of the t_recovery source triggers. Unscoped, a contact that had been 'off' since
        yesterday would carry a last_changed older than the attach and read as a restart."""
        assert self._restart_run(attached_ago=3 * 3600,
                                 from_state=("off", 20 * 3600)) is False


# ════════════════════════════════════════════════════════════════════════════
# Invariant 13: the top-level choose is a trigger.id dispatcher
# ════════════════════════════════════════════════════════════════════════════
class TestBranchDispatch:
    """Branch order only matters where two branches accept the SAME trigger id. That
    is true for exactly three ids, all deliberate fallbacks (earlier branch wins):

      t_open_1               -> Opening, falling back to Shading start
      t_calendar_event_start -> Opening, falling back to Closing (phase decides)
      t_calendar_event_end   -> ditto

    Everywhere else exactly one branch matches, so its position in the choose is
    irrelevant. Freezing that set here means an accidentally widened gate regex
    fails the suite instead of silently letting an earlier branch swallow a trigger.
    """

    EXPECTED_OVERLAPS = {"t_open_1", "t_calendar_event_start", "t_calendar_event_end"}

    def _matching_branches(self, trigger_id: str) -> list[str]:
        trigger = types.SimpleNamespace(id=trigger_id)
        hits = []
        # The two pre-dispatch consumers count as branches here: the recovery gate
        # (claims t_recovery) and the reload silencer (consumes t_automation_reloaded).
        for b in [_branch(RECOVERY), _branch(TestReloadEventTrigger.SILENCER)] + _top_level_branches():
            entry = b.get("conditions") or b.get("if") or []
            gates = [c for c in entry if isinstance(c, str) and "trigger.id" in c]
            if gates and all(_render_bool(g, {}, strict=False, trigger=trigger) for g in gates):
                hits.append(b.get("alias", "?"))
        return hits

    def _trigger_ids(self) -> set[str]:
        return {t["id"] for t in BP["triggers"] if t.get("id")}

    def test_every_trigger_reaches_exactly_one_branch_except_the_known_fallbacks(self):
        overlaps, orphans = set(), set()
        for tid in self._trigger_ids():
            hits = self._matching_branches(tid)
            if len(hits) > 1:
                overlaps.add(tid)
            elif not hits:
                orphans.add(tid)
        assert not orphans, f"triggers that reach no branch: {orphans}"
        assert overlaps == self.EXPECTED_OVERLAPS, (
            f"branch dispatch changed: {overlaps ^ self.EXPECTED_OVERLAPS}. A new overlap "
            f"means an earlier branch now swallows a trigger - order became load-bearing."
        )

    def test_recovery_is_reached_by_exactly_one_branch(self):
        """t_recovery is claimed by the pre-dispatch gate and by no dispatch branch."""
        hits = self._matching_branches("t_recovery")
        assert len(hits) == 1, hits
        assert hits[0].startswith(RECOVERY)

    def test_known_fallbacks_keep_their_order(self):
        """t_open_1 must hit Opening BEFORE Shading start; a calendar event must hit
        Opening before Closing. Reordering the branches would invert the fallback."""
        aliases = [b.get("alias", "") for b in _top_level_branches()]
        order = {a: i for i, a in enumerate(aliases)}
        assert order["Check for opening"] < order["Check for shading start"]
        assert order["Check for opening"] < order["Check for closing cover"]
