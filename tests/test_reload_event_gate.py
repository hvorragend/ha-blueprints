"""
The reload event must not cost a full run on every instance (#717).

Home Assistant fires `automation_reloaded` at EVERY automation whenever ANY
automation is saved or reloaded. Until CCA 2026.11.28 each instance answered with
a complete run - the top-level variables, the anchor definitions, every
pre-dispatch step - that ended in "Reload event ignored". With 20 instances that
was roughly 8 s of event-loop time on a Home Assistant Green after every save of
anything.

The global trigger gate now drops such a run before the actions. Three things
have to hold, and these tests pin each of them:

  1. A run the recovery gate would claim still passes - same claim terms, so the
     prompt catch-up of a saved, activated or reset-missed instance is untouched.
  2. A helper that is not a current v6 status passes as well: its init, the
     v5 migration and the friendly "helper not configured" stop live in the
     pre-dispatch steps (recovery.md: a gate needs a repair path).
  3. Every other reload event is dropped.

Point 2 was found by running both structures in a real Home Assistant: a gate
keyed on the top-level `helper_ts_write` skipped the very first reload event of a
new instance, because `helper_json` reports `t = now` for a helper that was never
written - the init and the recovery it prompts arrived an hour late.
"""
import itertools
import types

import pytest

from test_restart_recovery import (
    BP, INVALID_STATES, RECOVERY, _branch_gate, _condition, _render_bool, _top_level_branches,
)

HELPER = "input_text.cca_helper"
CURRENT = ('{"bas":"opn","shd":0,"pnd":"non","win":"cls","frc":"non","res":0,"man":0,'
           '"ts":{"opn":0,"cls":0,"shd":0,"due":0,"arm":0,"man":0},"v":6,"t":1781521500,"d":0}')
NO_CLAIM = dict(automation_resumed=False, instance_activated=False,
                midnight_reset_missed=False, manual_reset_event=False)


def _gate() -> str:
    return _condition("t_automation_reloaded")


def _passes(helper_state, trigger_id="t_automation_reloaded", helper_entity=HELPER, **claims) -> bool:
    return _render_bool(
        _gate(), {HELPER: helper_state},
        trigger=types.SimpleNamespace(id=trigger_id),
        cover_status_helper=helper_entity, invalid_states=INVALID_STATES,
        **{**NO_CLAIM, **claims},
    )


class TestUnclaimedReloadEventsAreDropped:
    def test_a_current_helper_without_a_claim_is_dropped(self):
        assert _passes(CURRENT) is False

    def test_it_is_an_arm_of_the_one_trigger_gate(self):
        """Not a condition of its own: the global conditions are addressed by
        position in traces (condition/N), and the gate already owns the other
        'this trigger has nothing to do right now' decisions."""
        gate = _gate()
        assert "t_shading_start_pending" in gate and "t_shading_end_pending" in gate
        assert sum("t_automation_reloaded" in str(c.get("value_template", ""))
                   for c in BP["conditions"] if isinstance(c, dict)) == 1

    @pytest.mark.parametrize("trigger_id", ["t_open_1", "t_recovery", "t_manual_position",
                                            "t_instance_activated", "t_reset_timeout"])
    def test_no_other_trigger_is_touched(self, trigger_id):
        assert _passes(CURRENT, trigger_id=trigger_id) is True


class TestClaimedRunsPass:
    @pytest.mark.parametrize("claim", ["automation_resumed", "instance_activated",
                                       "midnight_reset_missed", "manual_reset_event"])
    def test_each_claim_lets_the_event_through(self, claim):
        assert _passes(CURRENT, **{claim: True}) is True

    def test_the_gate_agrees_with_the_recovery_gate_on_every_claim_combination(self):
        """The arm repeats the recovery gate's claim terms. If one side gains a
        term the other lacks, a claimed reload run is dropped (catch-up waits for
        the next regular trigger) or an unclaimed one runs for nothing."""
        claim = next(c for c in _branch_gate(RECOVERY) if "automation_resumed" in str(c))
        trigger = types.SimpleNamespace(id="t_automation_reloaded")
        for values in itertools.product([False, True], repeat=4):
            flags = dict(zip(NO_CLAIM, values))
            claimed = _render_bool(claim, {}, trigger=trigger, **flags)
            assert _passes(CURRENT, **flags) is claimed, flags


class TestAHelperThatStillNeedsWorkPasses:
    @pytest.mark.parametrize("state", ["unknown", "", "none", "not json at all",
                                       '{"open":{"a":1,"t":0},"v":5,"t":0}'])
    def test_an_uninitialised_or_old_helper_reaches_the_init_step(self, state):
        assert _passes(state) is True

    def test_an_unconfigured_helper_reaches_the_friendly_stop(self):
        """Bug Pattern AF family: an upstream gate must not orphan the downstream
        diagnostics. (The trigger itself is disabled then - this is the backstop.)"""
        assert _passes("unknown", helper_entity=[]) is True

    def test_a_current_helper_with_leftovers_waits_for_the_next_regular_run(self):
        """Deliberately NOT exempted: a v6 helper that only carries keys of an older
        v6 layout (helper_repair == 'cleaned'). The exemption exists for a helper no
        run has ever written - there the reload event is the first prompt the instance
        gets. The cleanup has no such urgency: the repair step sits before the dispatch
        of EVERY run, and between this event and the next regular trigger nothing reads
        the helper. Recognising the case here would mean parsing the helper JSON in a
        global condition for every instance on every save."""
        leftovers = CURRENT.replace('"ts":{', '"ts":{"beg":0,"end":0,')
        assert leftovers != CURRENT
        assert _passes(leftovers) is False

    def test_the_decision_reads_the_raw_helper_not_the_snapshot(self):
        """helper_json / helper_ts_write describe a never-written helper as written
        just now - a gate built on them drops the first reload event of a new
        instance and delays its init (see the module docstring)."""
        arm = _gate().split("t_automation_reloaded", 1)[1].split("{% else %}", 1)[0]
        assert "states(cover_status_helper)" in arm
        assert "helper_ts_write" not in arm and "helper_json" not in arm
        assert "cover_status_helper != []" in arm, "Bug Pattern AF guard"

    def test_the_version_match_is_bounded(self):
        """Bug Pattern K: an unbounded numeric match also matches a longer number."""
        arm = _gate().split("t_automation_reloaded", 1)[1].split("{% else %}", 1)[0]
        assert "'\"v\"\\s*:\\s*6\\s*[,}]'" in arm
        assert _passes(CURRENT.replace('"v":6,', '"v":60,')) is True
        assert _passes('{"bas":"opn","shd":0,"v":6}') is False


class TestTheRunThatPassesStillEndsBeforeTheDispatch:
    def test_the_pre_dispatch_stop_remains_for_the_init_path(self):
        """A reload event that passed because the helper had to be initialised is
        not claimed afterwards (the snapshot is from trigger time) and no dispatch
        branch knows its trigger id - it must still end in the pre-dispatch stop."""
        step = next(s for s in BP["actions"] if isinstance(s, dict)
                    and str(s.get("alias", "")).startswith("Reload event without a resume"))
        assert "t_automation_reloaded" in str(step["if"])
        assert any("stop" in s for s in step["then"])
        assert not any("t_automation_reloaded" in str(b.get("conditions", ""))
                       for b in _top_level_branches())
