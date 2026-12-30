"""
Structural tests for the apply_transition architecture (CCA 2026.07.03).

Every leaf branch of the action tree computes exactly two things —
`update_values` (the state transition) and optionally `drive_plan` (the
actuation plan) — and then calls the shared *apply_transition anchor, which
performs: optional delay -> optional drive -> unconditional helper persist.

These tests turn the architectural invariants into enforceable structure:

  1. Invariant 2 / Bug Pattern AK: a step that sets update_values or
     drive_plan must be followed by a persisting step (the resolved
     apply_transition anchor) in its own sequence or in the shared tail of
     an ancestor sequence (classification-style handlers like Manual/Reset
     set update_values inside a choose and persist once after it).
  2. No branch may bypass apply_transition: the raw *helper_update alias is
     only allowed inside the apply_transition anchor itself and in the
     v5 -> v6 migration persist; raw *drive_with_actions / *tilt_move_action
     aliases are only allowed inside anchor definitions.
"""
import pathlib

import pytest

import yaml


BLUEPRINT_PATH = (
    pathlib.Path(__file__).parent.parent
    / "blueprints"
    / "automation"
    / "cover_control_automation.yaml"
)


def _load_blueprint_yaml() -> dict:
    class _Loader(yaml.SafeLoader):
        pass

    _Loader.add_constructor(
        "!input",
        lambda loader, node: loader.construct_scalar(node),
    )
    with open(BLUEPRINT_PATH, encoding="utf-8") as f:
        return yaml.load(f, Loader=_Loader)  # noqa: S506


def _persists_helper(step) -> bool:
    """True when the step (with YAML aliases resolved) writes the helper."""
    return "input_text.set_value" in str(step)


def _collect_violations(actions: list) -> list[str]:
    """
    Walk every sequence in the action tree. For each step that defines
    update_values or drive_plan, require a helper-persisting step later in
    the same sequence or later in an ancestor sequence (shared-tail pattern).
    """
    violations: list[str] = []

    def has_persist_in_tail(ancestors: list[tuple[list, int]]) -> bool:
        for seq, idx in ancestors:
            for later in seq[idx + 1 :]:
                if _persists_helper(later):
                    return True
        return False

    def walk_step(step, ancestors):
        if not isinstance(step, dict):
            return
        variables = step.get("variables")
        if isinstance(variables, dict) and (
            "update_values" in variables or "drive_plan" in variables
        ):
            if not has_persist_in_tail(ancestors):
                keys = [k for k in ("update_values", "drive_plan") if k in variables]
                violations.append(
                    f"step defining {keys} is not followed by a helper persist "
                    f"(apply_transition) in its sequence or an ancestor tail"
                )
        # Recurse into every nested sequence-bearing structure.
        for key in ("sequence", "then", "else", "default"):
            nested = step.get(key)
            if isinstance(nested, list):
                walk_sequence(nested, ancestors)
        for branch in step.get("choose") or []:
            if isinstance(branch, dict) and isinstance(branch.get("sequence"), list):
                walk_sequence(branch["sequence"], ancestors)

    def walk_sequence(seq: list, ancestors):
        for idx, step in enumerate(seq):
            walk_step(step, ancestors + [(seq, idx)])

    walk_sequence(actions, [])
    return violations


class TestEveryTransitionIsPersisted:
    """Invariant 2 / Bug Pattern AK, enforced structurally."""

    def test_every_update_values_step_reaches_a_persist(self):
        blueprint = _load_blueprint_yaml()
        actions = blueprint.get("actions") or blueprint.get("action")
        assert actions, "action tree missing"
        # Skip the anchor-definition variables step (actions[0]): its bodies
        # are definitions, not executions.
        violations = _collect_violations(actions[1:])
        assert violations == [], "\n".join(violations)


class TestNoBypassOfApplyTransition:
    """All persists and drives must flow through the shared anchors."""

    def test_raw_helper_update_alias_only_in_anchor_and_migration(self):
        text = BLUEPRINT_PATH.read_text(encoding="utf-8")
        # 1x inside the apply_transition anchor, 1x v5->v6 migration persist.
        assert text.count("- *helper_update") == 2, (
            "leaf branches must persist via *apply_transition, not raw "
            "*helper_update"
        )

    def test_raw_drive_aliases_only_inside_anchors(self):
        text = BLUEPRINT_PATH.read_text(encoding="utf-8")
        # *drive_with_actions: 1x inside apply_transition.
        assert text.count("- *drive_with_actions") == 1, (
            "leaf branches must drive via *apply_transition, not raw "
            "*drive_with_actions"
        )
        # *tilt_move_action: 1x inside drive_with_actions (after the cover
        # move), 1x inside apply_transition (move: tilt).
        assert text.count("- *tilt_move_action") == 2, (
            "leaf branches must tilt via *apply_transition (move: tilt), not "
            "raw *tilt_move_action"
        )

    def test_apply_transition_is_expanded_exactly_twice(self):
        """#717: every YAML alias is expanded into a full copy of the anchor body
        before Home Assistant validates the action tree, and the shared transition
        anchor is by far the largest body. One expansion per leaf (64 copies from
        56 aliases - an alias inside a reused sequence multiplies) made the schema
        validation of a single CCA automation take seconds on small hardware. The
        leaves therefore only compute the transition and fall through to ONE
        epilogue after the dispatch choose; the recovery gate (pre-dispatch, ends
        in stop:) keeps the only other expansion."""
        text = BLUEPRINT_PATH.read_text(encoding="utf-8")
        assert text.count("- *apply_transition") == 2, (
            "apply_transition must be expanded exactly twice: once in the recovery "
            "gate and once as the transition epilogue after the dispatch choose - "
            "a leaf branch must not alias it (the epilogue persists for every leaf)"
        )

        # What Home Assistant receives is the loaded tree, so count there as well:
        # the YAML loader hands out the anchor as one shared object per alias.
        actions = _load_blueprint_yaml()["actions"]
        anchor = actions[0]["variables"]["apply_transition"]

        def copies(node) -> int:
            if node is anchor:
                return 1
            if isinstance(node, dict):
                return sum(copies(v) for v in node.values())
            if isinstance(node, list):
                return sum(copies(v) for v in node)
            return 0

        assert copies(actions[1:]) == 2, (
            "the executable action tree contains more copies of the apply_transition "
            "body than the two aliases suggest - one of them sits inside a sequence "
            "that is itself reused"
        )


def _dispatch_choose(actions: list) -> tuple[int, dict]:
    for idx, step in enumerate(actions):
        if isinstance(step, dict) and isinstance(step.get("choose"), list) and len(step["choose"]) > 5:
            return idx, step
    raise AssertionError("main dispatch choose not found")


def _fall_out(seq: list, states: set, trail: tuple, stops: list) -> set:
    """Walk EVERY path through a sequence. A state is 'update_values is defined on
    this path'. Returns the states that fall out of the sequence; every stop: met
    on the way is recorded as (trail, message, defined) and ends its path."""
    for step in seq:
        if not states:
            return states
        if not isinstance(step, dict):
            continue
        if "stop" in step:
            stops.extend((trail, str(step["stop"]), defined) for defined in states)
            return set()
        variables = step.get("variables")
        if isinstance(variables, dict) and "update_values" in variables:
            states = {True}
            continue
        if isinstance(step.get("choose"), list):
            out = set()
            for branch in step["choose"]:
                label = str(branch.get("alias", "?"))
                out |= _fall_out(branch.get("sequence") or [], set(states), trail + (label,), stops)
            if isinstance(step.get("default"), list):
                out |= _fall_out(step["default"], set(states), trail + ("default",), stops)
            else:
                out |= states                       # no default: the choose is skipped
            states = out
        elif "if" in step:
            out = _fall_out(step.get("then") or [], set(states), trail + ("then",), stops)
            if "else" in step:
                out |= _fall_out(step["else"], set(states), trail + ("else",), stops)
            else:
                out |= states
            states = out
        elif isinstance(step.get("repeat"), dict):
            states = states | _fall_out(step["repeat"].get("sequence") or [], set(states),
                                        trail + ("repeat",), stops)
        elif isinstance(step.get("sequence"), list):
            states = _fall_out(step["sequence"], states, trail + ("sequence",), stops)
    return states


class TestSingleTransitionEpilogue:
    """#717: the dispatch leaves fall through to one shared *apply_transition
    after the choose. The epilogue runs exactly for the paths that used to end in
    a per-leaf *apply_transition: it is gated on `update_values is defined`, and
    these tests pin that 'a leaf produced a transition' and 'update_values is
    defined at the epilogue' are the same thing on every path."""

    # Dispatch branches with a path that deliberately writes nothing and ends
    # without a stop: nothing matched inside the handler. They were silent before
    # the epilogue existed and stay silent (the helper's t stamp feeds stale_day).
    SILENT_FALL_THROUGH = {
        "Check for shading start",
        "Check for shading end",
        "Contact sensor state changed",
        "Force function triggered",
    }

    def test_the_epilogue_is_the_last_step_and_gated_on_a_transition(self):
        blueprint = _load_blueprint_yaml()
        actions = blueprint["actions"]
        idx, _ = _dispatch_choose(actions)
        assert idx == len(actions) - 2, "exactly one step may follow the dispatch choose"
        epilogue = actions[idx + 1]
        assert epilogue["if"] == "{{ update_values is defined }}", (
            "the epilogue must only run for a leaf that produced a transition - an "
            "unconditional persist turns every silent path into a helper write"
        )
        assert epilogue["then"][0] is actions[0]["variables"]["apply_transition"], (
            "the epilogue's first step must be the *apply_transition alias"
        )

    def test_the_user_actions_run_after_the_persist(self):
        """The manual action and the override reset action used to follow the
        per-leaf *apply_transition; the leaf now requests them through post_action
        and the epilogue runs them after the anchor."""
        blueprint = _load_blueprint_yaml()
        actions = blueprint["actions"]
        idx, dispatch = _dispatch_choose(actions)
        post = actions[idx + 1]["then"][1]
        assert "post_action" in str(post["if"])
        inputs = [branch["sequence"][0]["default"] for branch in post["then"][0]["choose"]]
        assert inputs == ["auto_manual_action", "auto_override_reset_action"]
        requested = {s["variables"]["post_action"] for s in _walk(dispatch)
                     if isinstance(s, dict) and isinstance(s.get("variables"), dict)
                     and "post_action" in s["variables"]}
        assert requested == {"manual", "override_reset"}
        assert "auto_manual_action" not in str(dispatch), "the manual action must not run inside a leaf"

    def test_no_leaf_stops_after_producing_a_transition(self):
        blueprint = _load_blueprint_yaml()
        _, dispatch = _dispatch_choose(blueprint["actions"])
        stops: list = []
        for branch in dispatch["choose"]:
            _fall_out(branch.get("sequence") or [], {False}, (branch["alias"],), stops)
        _fall_out(dispatch.get("default") or [], {False}, ("default",), stops)
        lost = [(trail, message) for trail, message, defined in stops if defined]
        assert lost == [], (
            "a stop: after update_values discards the transition - set run_result "
            f"instead and fall through to the epilogue: {lost}"
        )

    def test_the_exits_without_a_transition_are_the_known_three(self):
        """The stops that remain inside the dispatch are the paths that
        deliberately leave the helper untouched. Adding one is a design decision
        (recovery.md: a new gate that can end a run needs the orphan audit)."""
        blueprint = _load_blueprint_yaml()
        _, dispatch = _dispatch_choose(blueprint["actions"])
        stops = [str(s["stop"]) for s in _walk(dispatch) if isinstance(s, dict) and "stop" in s]
        assert len(stops) == 3, stops
        assert any(s.startswith("Shading start skipped: Pending trigger fired") for s in stops)
        assert any(s.startswith("Disabled force (") for s in stops)
        assert any(s.startswith("No operational branch matched") for s in stops)

    def test_only_the_declared_branches_can_end_without_a_transition(self):
        """Invariant 2 after #717: a branch that can fall out of the dispatch
        without update_values skips the epilogue - no helper write, no drive. That
        is only legitimate for the handlers listed above. A new leaf that forgets
        update_values would be silently dropped; this test names it."""
        blueprint = _load_blueprint_yaml()
        _, dispatch = _dispatch_choose(blueprint["actions"])
        silent = set()
        for branch in dispatch["choose"]:
            out = _fall_out(branch.get("sequence") or [], {False}, (branch["alias"],), [])
            if False in out:
                silent.add(branch["alias"])
        assert silent == self.SILENT_FALL_THROUGH, (
            "branches that can end without a transition changed: "
            f"new {sorted(silent - self.SILENT_FALL_THROUGH)}, "
            f"gone {sorted(self.SILENT_FALL_THROUGH - silent)}"
        )

    def test_nothing_before_the_dispatch_leaves_update_values_defined(self):
        """The gate reads `update_values is defined` as 'a dispatch leaf produced a
        transition'. A pre-dispatch step that defines it and lets the run continue
        (the helper repair used to set `update_values: {}`) would make every silent
        path write the helper. The recovery defines it too, but always stops."""
        blueprint = _load_blueprint_yaml()
        actions = blueprint["actions"]
        idx, _ = _dispatch_choose(actions)
        leaking = []
        for position, step in enumerate(actions[1:idx], start=1):
            if True in _fall_out([step], {False}, (), []):
                leaking.append((position, step.get("alias")))
        assert leaking == [], f"pre-dispatch steps that leave update_values defined: {leaking}"

    def test_every_leaf_names_its_result(self):
        """run_result replaces the former per-leaf stop: message - the trace
        tools read it from the trace's changed_variables, so a leaf without one
        shows up as an anonymous 'entered' run."""
        blueprint = _load_blueprint_yaml()
        _, dispatch = _dispatch_choose(blueprint["actions"])
        # Keyed by object identity: an aliased sub-tree (*shading_start_retry)
        # is one definition expanded twice, not a duplicate message.
        results = {id(s): s["variables"]["run_result"] for s in _walk(dispatch)
                   if isinstance(s, dict) and isinstance(s.get("variables"), dict)
                   and "run_result" in s["variables"]}
        assert len(results) >= 45, len(results)
        messages = list(results.values())
        assert len(messages) == len(set(messages)), "run_result messages must be unique"


def _walk(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item)


class TestApplyTransitionAnchorShape:
    """The anchor itself: delay/drive only with a plan, persist always."""

    def test_anchor_persists_unconditionally(self):
        blueprint = _load_blueprint_yaml()
        anchors = blueprint["actions"][0]["variables"]
        anchor = anchors.get("apply_transition")
        assert anchor is not None, "apply_transition anchor missing"
        seq = anchor["sequence"]
        # Last step must be the unconditional helper persist.
        assert _persists_helper(seq[-1]), (
            "apply_transition must end with the helper persist"
        )
        # The drive must be gated on the combined permission-and-movement
        # projection, which itself includes drive_plan.run.
        drive_step = next(s for s in seq if isinstance(s, dict) and "if" in s)
        assert drive_step["if"] == "{{ drive_required | default(false) }}"
        projection = seq[0]["variables"]["drive_required"]
        assert "plan.run" in projection
        assert "position_required" in projection and "tilt_required" in projection

    def test_anchor_guards_are_prerender_safe(self):
        # Invariant 14: every drive_plan reference inside the anchor body must
        # be default-guarded because the anchor is pre-rendered on every run.
        blueprint = _load_blueprint_yaml()
        anchor = blueprint["actions"][0]["variables"]["apply_transition"]
        flat = str(anchor)
        assert "drive_plan | default({})" in flat, (
            "anchor body must guard drive_plan with | default({}) "
            "(Invariant 14: anchor bodies are pre-rendered)"
        )
        assert "{{ drive_required | default(false) }}" in flat
        # No unguarded direct attribute access on drive_plan.
        import re

        unguarded = re.findall(r"(?<!\()drive_plan\.\w+", flat)
        assert unguarded == [], f"unguarded drive_plan references: {unguarded}"

    def test_drive_projection_prerenders_without_action_local_targets(self):
        """Invariant 14: the anchor definition is rendered before the nested
        target_position variables execute, so the projection must derive its
        targets directly from the guarded drive_plan."""
        import jinja2

        blueprint = _load_blueprint_yaml()
        projection = blueprint["actions"][0]["variables"]["apply_transition"][
            "sequence"
        ][0]["variables"]["drive_required"]
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        context = {
            "current_position": 0,
            "current_tilt_position": 0,
            "position_tolerance": 0,
            "tilt_position_tolerance": 0,
            "is_cover_tilt_enabled_and_possible": False,
        }

        assert env.from_string(projection).render(**context).strip() == "False"
        assert env.from_string(projection).render(
            drive_plan={"run": True, "target": 87}, **context
        ).strip() == "True"


class TestForcePauseIsPartOfEveryDriveGate:
    """The force pause suspends every movement. The move actions themselves are
    reached only through the terminal ownership checks, while Invariant 7 ties
    the man reset and d to the final dispatch signal. Every plan gate must still
    know the pause so already-paused runs never enter the actuation sequence."""

    def _walk_drive_gates(self):
        """Yield (context, will_drive_template, drive_plan) for every leaf branch,
        tracking whether an enclosing if already checks is_paused."""
        blueprint = _load_blueprint_yaml()
        found = []

        def walk(node, pause_guarded):
            if isinstance(node, dict):
                guard = pause_guarded or (
                    "is_paused" in str(node.get("if", "")) or
                    "is_paused" in str(node.get("conditions", ""))
                )
                variables = node.get("variables")
                if isinstance(variables, dict) and (
                    "will_drive" in variables or "drive_plan" in variables
                ):
                    found.append((variables.get("will_drive"),
                                  variables.get("drive_plan"), guard))
                for key, value in node.items():
                    if key in ("then", "else", "sequence", "default"):
                        walk(value, guard)
                    elif key not in ("if", "conditions"):
                        walk(value, pause_guarded)
            elif isinstance(node, list):
                for item in node:
                    walk(item, pause_guarded)

        walk(blueprint["actions"], False)
        return found

    def test_every_drive_gate_respects_the_force_pause(self):
        gates = self._walk_drive_gates()
        assert len(gates) >= 25, "expected to find the leaf-branch drive gates"
        violations = []
        for will_drive, drive_plan, guarded in gates:
            gate = str(will_drive) if will_drive is not None else ""
            plan = str(drive_plan) if drive_plan is not None else ""
            if will_drive is not None:
                # A will_drive definition must carry the pause itself (state_gates do).
                if "is_paused" not in gate and "state_gates" not in gate:
                    violations.append(gate[:120])
                continue
            # A drive_plan without its own will_drive step: either it references a
            # will_drive defined in an earlier step of the same branch (checked above,
            # e.g. the recovery gate), carries the pause itself, sits under an
            # is_paused-checking if (run: true), or does not drive at all.
            if ("will_drive" in plan or "is_paused" in plan or guarded
                    or "run" not in plan):
                continue
            violations.append(plan[:120])
        assert violations == [], violations

    def test_state_gates_block_while_paused(self):
        import jinja2

        blueprint = _load_blueprint_yaml()
        gates = None
        for step in blueprint["actions"]:
            if isinstance(step, dict) and "state_gates" in step.get("variables", {}):
                gates = step["variables"]["state_gates"]
        assert gates is not None
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        permissive = dict(
            force_allows_ventilate=True, force_allows_open=True,
            force_allows_shade=True, force_allows_close=True,
            effective_state="none_of_them",
            live_force="non",
            manual_allows_event={"opn": True, "vnt": True, "shd": True, "cls": True},
            in_lockout_position=False,
            in_open_position=False, in_ventilate_position=False,
            in_shading_position=False, in_close_position=False,
        )
        for state, tpl in gates.items():
            context = dict(permissive)
            if state == "lock":
                context["effective_state"] = "lock"
            assert env.from_string(tpl).render(is_paused=False, **context).strip() == "True", state
            assert env.from_string(tpl).render(is_paused=True, **context).strip() == "False", state

    def test_the_users_drive_actions_stay_quiet_while_paused(self):
        """The shared apply anchor checks ownership before invoking the grouped
        drive actions; the group checks again after its before-action, and the
        movement stages retain their own live checks after internal waits."""
        blueprint = _load_blueprint_yaml()
        anchors = blueprint["actions"][0]["variables"]
        for name in ("apply_transition", "drive_with_actions",
                     "cover_move_action", "tilt_move_action"):
            assert "states(force_pause)" in _actuation_gate(anchors[name]), name


def _actuation_gate(anchor: dict) -> str:
    """The live pause/hand-over condition template of a move/drive anchor."""
    def walk(node):
        if isinstance(node, str):
            return node if "force_pause" in node else None
        if isinstance(node, dict):
            for key in ("value_template", "if", "conditions"):
                value = node.get(key)
                if isinstance(value, str) and "force_pause" in value:
                    return str(value)
            for value in node.values():
                found = walk(value)
                if found is not None:
                    return found
        elif isinstance(node, list):
            for item in node:
                found = walk(item)
                if found is not None:
                    return found
        return None

    found = walk(anchor.get("sequence", []))
    if found is not None:
        return found
    raise AssertionError("anchor has no live pause/hand-over gate")


class TestActuationPointLiveGates:
    """A force pause enabled - or a hand-over to another instance - DURING a
    pre-drive delay must still stop the movement. The branch-level drive gates
    (will_drive, state_gates) are computed before the delay and are stale by
    the time the cover actually moves, and with several instances the outgoing
    one may sit in a delay while the incoming one already repositions the
    cover. apply_transition checks before invoking any user action. For a full
    drive, drive_with_actions checks again after the user's before-action; the
    cover and tilt stages re-check after intervening waits and mark dispatch
    only as their services begin. Raw tilt-only drives enter the same tilt-stage
    check. Same shape as the global instance gate: a GONE
    entity (states[x] is none) passes, so the entity validation stays the one
    place that reports it (Bug Pattern AF family)."""

    ANCHORS = ["apply_transition", "drive_with_actions",
               "cover_move_action", "tilt_move_action"]

    def _anchor(self, name: str) -> dict:
        blueprint = _load_blueprint_yaml()
        return blueprint["actions"][0]["variables"][name]

    def test_every_actuation_anchor_re_reads_pause_and_instance_live(self):
        for name in self.ANCHORS:
            gate = _actuation_gate(self._anchor(name))
            assert "states(force_pause)" in gate, name
            assert "instance_active_on_states" in gate, name
            assert "states[instance_active] is none" in gate, name
            # Bug Pattern AF: both reads are short-circuit guarded on the input.
            assert "force_pause != []" in gate, name
            assert "instance_active == []" in gate, name

    def _render(self, gate: str, *, pause_state=None, instance_state=None,
                pause_configured=True, instance_configured=True,
                on_states=("on", "true")):
        import jinja2

        class _States:
            """Stub for both call (states(x) -> state string) and item access
            (states[x] -> state object or None) used by the gate template."""

            def __init__(self, mapping):
                self._m = mapping

            def __call__(self, entity):
                value = self._m.get(entity)
                return "unknown" if value is None else value

            def __getitem__(self, entity):
                return self._m.get(entity)

        mapping = {}
        if pause_state is not None:
            mapping["input_boolean.pause"] = pause_state
        if instance_state is not None:
            mapping["input_boolean.instance"] = instance_state
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        rendered = env.from_string(gate).render(
            states=_States(mapping),
            force_pause="input_boolean.pause" if pause_configured else [],
            instance_active="input_boolean.instance" if instance_configured else [],
            instance_active_on_states=list(on_states),
            prevent_flags={"default_cover_actions": False},
            is_cover_tilt_enabled_and_possible=True,
        )
        return rendered.strip()

    def test_the_live_gate_blocks_a_pause_enabled_mid_delay(self):
        for name in self.ANCHORS:
            gate = _actuation_gate(self._anchor(name))
            assert self._render(gate, pause_state="off", instance_state="on") == "True", name
            assert self._render(gate, pause_state="on", instance_state="on") == "False", name

    def test_the_live_gate_blocks_the_outgoing_instance_after_a_hand_over(self):
        for name in self.ANCHORS:
            gate = _actuation_gate(self._anchor(name))
            assert self._render(gate, pause_state="off", instance_state="off") == "False", name

    def test_the_live_gate_matches_the_value_matched_variant(self):
        for name in self.ANCHORS:
            gate = _actuation_gate(self._anchor(name))
            assert self._render(gate, pause_state="off", instance_state="Summer",
                                on_states=("Summer",)) == "True"
            assert self._render(gate, pause_state="off", instance_state="Winter",
                                on_states=("Summer",)) == "False"

    def test_unconfigured_and_gone_entities_do_not_block(self):
        for name in self.ANCHORS:
            gate = _actuation_gate(self._anchor(name))
            # Neither input configured -> the gate is transparent.
            assert self._render(gate, pause_configured=False,
                                instance_configured=False) == "True"
            # Entity deleted mid-run (states[x] is none) -> mirror of the global
            # instance gate: let it through, the entity validation names it.
            assert self._render(gate, pause_state="off", instance_state=None) == "True"

    def test_each_movement_stage_claims_dispatch_after_its_live_gate(self):
        for name in ["cover_move_action", "tilt_move_action"]:
            sequence = self._anchor(name)["sequence"]
            gate_index = next(
                i for i, step in enumerate(sequence)
                if isinstance(step, dict) and "states(force_pause)" in str(step)
            )
            dispatch_index = next(
                i for i, step in enumerate(sequence)
                if step.get("variables", {}).get("drive_dispatched") is True
            )
            service_index = next(
                i for i, step in enumerate(sequence)
                if "repeat" in step
            )
            assert gate_index < dispatch_index < service_index, name

    def test_full_drive_rechecks_after_before_action_before_any_stage(self):
        sequence = self._anchor("drive_with_actions")["sequence"]
        gate_index = next(
            i for i, step in enumerate(sequence)
            if isinstance(step, dict) and "states(force_pause)" in str(step)
        )
        first_move_index = next(
            i for i, step in enumerate(sequence)
            if "cover_move_action" in str(step) or "Preliminary tilt alignment" in str(step)
        )
        assert gate_index > 0  # the target-specific before-action choose is first
        assert gate_index < first_move_index
        assert not any(
            step.get("variables", {}).get("drive_dispatched") is True
            for step in sequence[gate_index + 1:first_move_index]
        )

    def test_after_action_requires_dispatch(self):
        sequence = self._anchor("drive_with_actions")["sequence"]
        after = sequence[-1]
        assert after.get("if") == "{{ drive_dispatched | default(false) }}"
        assert "auto_up_action" in str(after)

    def test_custom_actions_only_claims_dispatch_before_the_after_action(self):
        sequence = self._anchor("drive_with_actions")["sequence"]
        custom_index = next(
            i for i, step in enumerate(sequence)
            if step.get("alias") == "Custom actions only: claim the user action as dispatch"
        )
        custom = sequence[custom_index]
        assert custom["if"] == "{{ prevent_flags.default_cover_actions }}"
        assert custom["then"] == [{"variables": {"drive_dispatched": True}}]
        assert custom_index == len(sequence) - 2
        assert sequence[-1].get("if") == "{{ drive_dispatched | default(false) }}"


def _force_gate(anchor: dict) -> str:
    """The live force re-check that sits next to the pause gate after the
    pre-drive delay (Bug Pattern BD / #726)."""
    def walk(node):
        if isinstance(node, str):
            return node if "is_forced_close" in node else None
        if isinstance(node, dict):
            for value in node.values():
                found = walk(value)
                if found is not None:
                    return found
        elif isinstance(node, list):
            for item in node:
                found = walk(item)
                if found is not None:
                    return found
        return None

    found = walk(anchor.get("sequence", []))
    if found is not None:
        return found
    raise AssertionError("anchor has no live force gate")


class TestPostDelayLiveForceGate:
    """Bug Pattern BD (#726): the pre-drive delay can last minutes. A force
    entity that flips meanwhile fires its own run, queued behind this one -
    the plan made before the flip must not drive first (the opening drove to
    100% after a 114 s delay although Force Close had turned on during it).
    apply_transition therefore compares the four force entities live against
    the planning snapshot after the delay; a changed force withholds the
    drive, the state write still happens (Invariant 15)."""

    FORCES = {
        "auto_up_force": ("input_boolean.f_open", "is_forced_open"),
        "auto_down_force": ("input_boolean.f_close", "is_forced_close"),
        "auto_shading_start_force": ("input_boolean.f_shade", "is_forced_shade"),
        "auto_ventilate_force": ("input_boolean.f_vent", "is_forced_vent"),
    }

    def _anchor(self) -> dict:
        return _load_blueprint_yaml()["actions"][0]["variables"]["apply_transition"]

    def test_the_force_gate_is_a_sibling_of_the_pause_gate_after_the_delay(self):
        seq = self._anchor()["sequence"]
        drive_step = next(s for s in seq if isinstance(s, dict) and "if" in s)
        then = drive_step["then"]
        delay_index = next(i for i, s in enumerate(then) if "delay" in str(s))
        gate_step = next(s for s in then if isinstance(s, dict) and "is_forced_close" in str(s.get("if", "")))
        gate_index = then.index(gate_step)
        assert delay_index < gate_index
        conditions = gate_step["if"]
        assert isinstance(conditions, list) and len(conditions) == 2
        assert "states(force_pause)" in conditions[0]
        gate = conditions[1]
        for input_name, (_, planned) in self.FORCES.items():
            assert f"{input_name} == []" in gate, input_name  # Bug Pattern AF
            assert f"states({input_name}) in invalid_states" in gate, input_name
            assert planned in gate, planned

    def _render(self, *, planned: dict, live: dict, configured=None) -> str:
        import jinja2

        configured = set(self.FORCES) if configured is None else set(configured)

        def states(entity):
            value = live.get(entity)
            return "unknown" if value is None else value

        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        context = {
            "states": states,
            "invalid_states": ["", "unavailable", "unknown", "none", "None", "null", "query failed", []],
        }
        for input_name, (entity, planned_name) in self.FORCES.items():
            context[input_name] = entity if input_name in configured else []
            context[planned_name] = planned.get(planned_name, False)
        return env.from_string(_force_gate(self._anchor())).render(**context).strip()

    def test_an_unchanged_force_picture_lets_the_drive_through(self):
        assert self._render(planned={}, live={}) == "True"
        assert self._render(
            planned={"is_forced_close": True}, live={"input_boolean.f_close": "on"}
        ) == "True"

    def test_a_force_enabled_during_the_delay_withholds_the_drive(self):
        # The #726 shape: Force Close (rain) turned on during the opening's delay.
        assert self._render(
            planned={}, live={"input_boolean.f_close": "on"}
        ) == "False"
        for entity in ("input_boolean.f_open", "input_boolean.f_shade", "input_boolean.f_vent"):
            assert self._render(planned={}, live={entity: "on"}) == "False", entity

    def test_a_force_disabled_during_the_delay_withholds_the_drive(self):
        # Its force-disable run (queued behind) owns the recovery.
        assert self._render(
            planned={"is_forced_open": True}, live={"input_boolean.f_open": "off"}
        ) == "False"

    def test_an_unreadable_force_entity_counts_as_unchanged(self):
        # A dropout is not a switch-off (mirror of force_helper_unreadable).
        assert self._render(
            planned={"is_forced_close": True}, live={"input_boolean.f_close": "unavailable"}
        ) == "True"
        assert self._render(planned={}, live={"input_boolean.f_close": "unknown"}) == "True"

    def test_unconfigured_force_inputs_are_transparent(self):
        assert self._render(planned={}, live={}, configured=[]) == "True"
        # Only the configured entity is compared.
        assert self._render(
            planned={}, live={"input_boolean.f_open": "on"}, configured=["auto_down_force"]
        ) == "True"


class TestApplyTransitionReReadsThePositionLive:
    """Bug Pattern BD (#726): the drive projection compared the target against
    a position the cover no longer holds. In the report the Force Close run
    fired 24 s after the opening had started its travel; the cover still
    reported the closed position (12 %), the projection found "nothing to do"
    and wrote frc: cls while the cover ended at 100 %. The actuation layer now
    re-reads position and tilt live at anchor entry (a run executing after
    another one moved the cover) and treats a travelling cover as away from
    every target. Branch conditions keep the snapshot (dispatch layer)."""

    def _anchor(self) -> dict:
        return _load_blueprint_yaml()["actions"][0]["variables"]["apply_transition"]

    @staticmethod
    def _top_var(name: str) -> str:
        return _load_blueprint_yaml()["variables"][name]

    @staticmethod
    def _norm(template: str) -> str:
        return " ".join(str(template).split())

    def test_the_live_re_read_precedes_the_drive_projection(self):
        variables = self._anchor()["sequence"][0]["variables"]
        keys = list(variables)
        assert keys.index("current_position") < keys.index("drive_required")
        assert keys.index("current_tilt_position") < keys.index("drive_required")
        assert keys.index("cover_in_motion") < keys.index("drive_required")
        assert variables["cover_in_motion"] == "{{ states(blind) in ['opening', 'closing'] }}"

    def _projection(self, **context) -> str:
        import jinja2

        variables = self._anchor()["sequence"][0]["variables"]
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        base = dict(
            drive_plan={"run": True, "action_set": "down", "target": 12, "target_tilt": 101},
            current_position=12,
            current_tilt_position=101,
            position_tolerance=2,
            tilt_position_tolerance=5,
            is_cover_tilt_enabled_and_possible=False,
        )
        base.update(context)
        return env.from_string(variables["drive_required"]).render(**base).strip()

    def test_a_travelling_cover_is_away_from_every_target(self):
        # The #726 timeline: Force Close fires while the opening travel is
        # under way and the cover still reports the closed position.
        assert self._projection(cover_in_motion=False) == "False"
        assert self._projection(cover_in_motion=True) == "True"
        # Pre-render safety (Invariant 14): the flag is default-guarded.
        assert self._projection() == "False"

    def test_a_tilt_only_plan_ignores_the_motion_flag(self):
        assert self._projection(
            drive_plan={"run": True, "move": "tilt", "target_tilt": 50},
            current_tilt_position=50, is_cover_tilt_enabled_and_possible=True,
            cover_in_motion=True,
        ) == "False"

    def test_the_movement_stages_follow_the_motion_flag(self):
        """cover_move_action and the tilt alignment carry the same tolerance
        guard; a travelling cover must pass it too, or the projection would
        plan a drive the stage then refuses."""
        import jinja2

        blueprint = _load_blueprint_yaml()
        anchors = blueprint["actions"][0]["variables"]
        move_guard = anchors["cover_move_action"]["sequence"][1]["value_template"]
        align = next(
            step for step in anchors["drive_with_actions"]["sequence"]
            if isinstance(step, dict) and step.get("alias") == "Preliminary tilt alignment (tilt before position mode)"
        )
        align_guard = align["if"][1]
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        for guard in (move_guard, align_guard):
            assert guard.startswith("{{ cover_in_motion | default(false) or position_unconfirmed | default(false) or not (")
            at_target = dict(target_position=12, current_position=12, position_tolerance=2)
            assert env.from_string(guard).render(**at_target).strip() == "False"
            assert env.from_string(guard).render(cover_in_motion=True, **at_target).strip() == "True"
            assert env.from_string(guard).render(position_unconfirmed=True, **at_target).strip() == "True"

    def test_the_live_re_read_mirrors_the_top_level_templates(self):
        variables = self._anchor()["sequence"][0]["variables"]
        for name in ("current_position", "current_tilt_position"):
            assert self._norm(variables[name]) == self._norm(self._top_var(name)), name

    def test_a_queued_force_close_still_drives_a_cover_opened_meanwhile(self):
        import jinja2

        variables = self._anchor()["sequence"][0]["variables"]
        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        live_position = env.from_string(variables["current_position"]).render(
            position_source="current_position_attr",
            blind="cover.living_room",
            custom_position_sensor=[],
            state_attr=lambda entity, attr: {"current_position": 100}[attr],
            states=lambda entity: "unknown",
        ).strip()
        assert live_position == "100"  # the snapshot said 12
        drive_required = env.from_string(variables["drive_required"]).render(
            drive_plan={"run": True, "action_set": "down", "target": 12, "target_tilt": 101},
            current_position=int(live_position),
            current_tilt_position=101,
            position_tolerance=2,
            tilt_position_tolerance=5,
            is_cover_tilt_enabled_and_possible=False,
        ).strip()
        assert drive_required == "True"


class TestPositionUnconfirmedAfterOwnDrive:
    """Bug Pattern BK (#740): Force Close on and off within seconds on a
    polled cover. The return run found "open, 100 %" - the report from before
    the close command - and sent nothing. Within drive_time after CCA's last
    dispatched drive the reported position confirms no target."""

    NOW = 1_800_000_000
    HELPER = "input_text.cca_status"

    def _variables(self) -> dict:
        return _load_blueprint_yaml()["actions"][0]["variables"]["apply_transition"]["sequence"][0]["variables"]

    def _unconfirmed(self, helper_state, drive_time=120, helper=HELPER) -> bool:
        import datetime
        import json

        import jinja2

        def from_json(value, default=None):
            try:
                return json.loads(value)
            except (TypeError, ValueError):
                return default

        def to_int(value, default=0):
            try:
                return int(value)
            except (TypeError, ValueError):
                return default

        def to_float(value, default=0):
            try:
                return float(value)
            except (TypeError, ValueError):
                return default

        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        env.filters.update(from_json=from_json, int=to_int, float=to_float)
        env.globals.update(
            states=lambda entity: helper_state if entity == self.HELPER else "unknown",
            now=lambda: datetime.datetime.fromtimestamp(self.NOW),
            as_timestamp=lambda value: value.timestamp(),
        )
        rendered = env.from_string(self._variables()["position_unconfirmed"]).render(
            cover_status_helper=helper, drive_time=drive_time,
            invalid_states=["unavailable", "unknown", "none", ""],
        ).strip()
        assert rendered in ("True", "False"), rendered
        return rendered == "True"

    def _helper(self, **fields) -> str:
        import json
        return json.dumps({"bas": "opn", "frc": "cls", "v": 6, "t": self.NOW, "d": 0, **fields})

    def test_it_precedes_the_projection(self):
        keys = list(self._variables())
        assert keys.index("position_unconfirmed") < keys.index("drive_required")

    def test_right_after_an_own_drive_the_position_is_unconfirmed(self):
        assert self._unconfirmed(self._helper(d=self.NOW - 4))

    def test_after_the_drive_time_the_position_counts_again(self):
        assert not self._unconfirmed(self._helper(d=self.NOW - 121))
        assert self._unconfirmed(self._helper(d=self.NOW - 119))

    def test_a_pure_state_write_opens_no_window(self):
        assert not self._unconfirmed(self._helper(t=self.NOW - 1, d=self.NOW - 3600))

    def test_no_drive_yet(self):
        assert not self._unconfirmed(self._helper(d=0))

    def test_a_drive_time_of_zero_switches_it_off(self):
        assert not self._unconfirmed(self._helper(d=self.NOW), drive_time=0)

    @pytest.mark.parametrize("state", ["unavailable", "unknown", "", "not json", "7"])
    def test_an_unreadable_helper_confirms_the_position(self, state):
        assert not self._unconfirmed(state)

    def test_without_a_helper(self):
        assert not self._unconfirmed("unknown", helper=[])

    def test_the_projection_drives_onto_a_position_it_cannot_confirm(self):
        import jinja2

        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        context = dict(
            drive_plan={"run": True, "action_set": "up", "target": 100, "target_tilt": 101},
            current_position=100, current_tilt_position=101, position_tolerance=3,
            tilt_position_tolerance=5, is_cover_tilt_enabled_and_possible=False,
        )
        template = env.from_string(self._variables()["drive_required"])
        assert template.render(**context).strip() == "False"
        assert template.render(position_unconfirmed=True, **context).strip() == "True"
        context["drive_plan"] = dict(context["drive_plan"], run=False)
        assert template.render(position_unconfirmed=True, **context).strip() == "False"

    def test_a_tilt_only_plan_ignores_it(self):
        import jinja2

        env = jinja2.Environment(undefined=jinja2.StrictUndefined)
        assert env.from_string(self._variables()["drive_required"]).render(
            drive_plan={"run": True, "move": "tilt", "target_tilt": 50},
            current_position=100, current_tilt_position=50, position_tolerance=3,
            tilt_position_tolerance=5, is_cover_tilt_enabled_and_possible=True,
            position_unconfirmed=True,
        ).strip() == "False"
