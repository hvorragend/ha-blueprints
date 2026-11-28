"""
The trace tools must agree with the blueprint about which branch is which.

A Home Assistant trace only records the POSITIONAL index of the branch that ran
("action/N/choose/M"), never its name. The tools therefore resolve M against the
branch aliases: from the trace's own `config` section when it is present, and
against the hardcoded BRANCH_ORDER fallback when it is not (a truncated trace has
no config - see repairTruncatedJson).

That fallback is the part that rots. It has silently drifted out of sync with the
blueprint every time a branch was inserted into the choose:, and the failure mode is
the worst kind - the tool does not error, it confidently names the wrong branch. A
user reports "the cover closed although the window was open", the analyzer says
"Resident Update", and the branch that actually ran was the contact handler.

These tests make that drift a red suite instead of a support dead end.
"""
import json
import pathlib
import re

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
BLUEPRINT = ROOT / "blueprints" / "automation" / "cover_control_automation.yaml"
TOOLS = {
    "trace-analyzer": ROOT / "docs" / "trace-analyzer" / "index.html",
    "trace-compare": ROOT / "docs" / "trace-compare" / "index.html",
}


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_constructor("!input", lambda loader, node: ["__input__"])


def _blueprint_branch_aliases() -> list[str]:
    """The aliases of the main dispatch choose, in execution order."""
    with open(BLUEPRINT, encoding="utf-8") as f:
        bp = yaml.load(f, Loader=_Loader)
    for step in bp["actions"]:
        if isinstance(step, dict) and isinstance(step.get("choose"), list) and len(step["choose"]) > 5:
            return [b["alias"] for b in step["choose"]]
    raise AssertionError("main dispatch choose not found in the blueprint")


def _js_array(html: str, name: str) -> list[str]:
    """Pull a `const <name> = [ ... ];` string array out of the tool's JS."""
    m = re.search(rf"const\s+{name}\s*=\s*\[(.*?)\];", html, re.S)
    assert m, f"{name} not found"
    return re.findall(r"'((?:[^'\\]|\\.)*)'", m.group(1))


def _js_object_keys(html: str, name: str) -> list[str]:
    """Pull the quoted keys of a `const <name> = { ... };` object out of the JS."""
    m = re.search(rf"const\s+{name}\s*=\s*\{{(.*?)\n        \}};", html, re.S)
    assert m, f"{name} not found"
    return re.findall(r"^\s{12}'((?:[^'\\]|\\.)*)'\s*:", m.group(1), re.M)


@pytest.mark.parametrize("tool", TOOLS)
class TestBranchMap:
    def test_fallback_order_matches_the_blueprint(self, tool):
        """BRANCH_ORDER is what a truncated trace (no config) is resolved against.
        If it drifts, every trace from the insertion point on is mislabelled."""
        html = TOOLS[tool].read_text(encoding="utf-8")
        assert _js_array(html, "BRANCH_ORDER") == _blueprint_branch_aliases()

    def test_every_branch_has_a_definition(self, tool):
        """A branch with no entry falls back to 'Branch N' / 'Unknown branch'."""
        html = TOOLS[tool].read_text(encoding="utf-8")
        defined = set(_js_object_keys(html, "BRANCH_DEFINITIONS"))
        missing = [a for a in _blueprint_branch_aliases() if a not in defined]
        assert not missing, f"{tool}: no BRANCH_DEFINITIONS entry for {missing}"

    def test_no_stale_definitions(self, tool):
        """A leftover entry for a branch that no longer exists is dead weight and a
        sign the map was edited without looking at the blueprint."""
        html = TOOLS[tool].read_text(encoding="utf-8")
        aliases = set(_blueprint_branch_aliases())
        stale = [k for k in _js_object_keys(html, "BRANCH_DEFINITIONS") if k not in aliases]
        assert not stale, f"{tool}: BRANCH_DEFINITIONS has entries for unknown branches {stale}"

    def test_the_index_is_not_used_as_the_primary_key(self, tool):
        """Guard against a revert to `BRANCH_DEFINITIONS[branchNum]`: the whole point is
        that the index is only the fallback, the alias is the key."""
        html = TOOLS[tool].read_text(encoding="utf-8")
        assert not re.search(r"BRANCH_DEFINITIONS\[\s*(branchNum|num|i)\s*\]", html), (
            f"{tool}: BRANCH_DEFINITIONS is indexed by position again - that is the bug "
            "this map was restructured to prevent"
        )


def _has_stop(node) -> bool:
    if isinstance(node, dict):
        return "stop" in node or any(_has_stop(v) for v in node.values())
    if isinstance(node, list):
        return any(_has_stop(v) for v in node)
    return False


def _pre_dispatch_stop_steps() -> list[dict]:
    """Top-level action steps before the main dispatch that can stop: a run."""
    with open(BLUEPRINT, encoding="utf-8") as f:
        bp = yaml.load(f, Loader=_Loader)
    steps = []
    for step in bp["actions"]:
        if isinstance(step, dict) and isinstance(step.get("choose"), list) and len(step["choose"]) > 5:
            return steps
        if isinstance(step, dict) and _has_stop(step):
            steps.append(step)
    raise AssertionError("main dispatch choose not found in the blueprint")


class TestPreDispatchMap:
    """A run that ends before the dispatch choose carries no choose/M - the tools can
    only name it through the step's own alias (PRE_DISPATCH_DEFINITIONS). recovery.md:
    a new pre-dispatch step that can stop: a run needs an entry there, or its traces
    become anonymous ('No branch executed')."""

    def test_every_stop_capable_step_has_an_alias(self):
        unnamed = [i for i, s in enumerate(_pre_dispatch_stop_steps()) if not s.get("alias")]
        assert not unnamed, (
            f"pre-dispatch stop steps without an alias (positions {unnamed}): "
            "the trace tools cannot name a run that ends there"
        )

    @pytest.mark.parametrize("tool", TOOLS)
    def test_every_stop_capable_step_has_a_definition(self, tool):
        html = TOOLS[tool].read_text(encoding="utf-8")
        defined = set(_js_object_keys(html, "PRE_DISPATCH_DEFINITIONS"))
        missing = [s["alias"] for s in _pre_dispatch_stop_steps()
                   if s.get("alias") and s["alias"] not in defined]
        assert not missing, f"{tool}: no PRE_DISPATCH_DEFINITIONS entry for {missing}"

    @pytest.mark.parametrize("tool", TOOLS)
    def test_no_stale_pre_dispatch_definitions(self, tool):
        html = TOOLS[tool].read_text(encoding="utf-8")
        aliases = {s.get("alias") for s in _pre_dispatch_stop_steps()}
        stale = [k for k in _js_object_keys(html, "PRE_DISPATCH_DEFINITIONS") if k not in aliases]
        assert not stale, (
            f"{tool}: PRE_DISPATCH_DEFINITIONS has entries for unknown pre-dispatch steps {stale}"
        )


class TestConfigResolution:
    """The tools must prefer the aliases carried in the trace's own config, so a trace
    from a different blueprint version still resolves correctly."""

    @pytest.mark.parametrize("tool", TOOLS)
    def test_the_resolver_reads_the_trace_config(self, tool):
        html = TOOLS[tool].read_text(encoding="utf-8")
        assert "branchAliasesFromConfig" in html
        assert re.search(r"(setBranchAliases|resolveBranch)\([^;]*\bconfig\b", html), (
            f"{tool}: the resolver never looks at the trace's config section"
        )

    @pytest.mark.parametrize("tool", TOOLS)
    def test_the_config_is_read_where_the_download_puts_it(self, tool):
        """HA's "Download trace" writes { trace: { ..., trace: {steps}, config }, logbookEntries }:
        the config sits one level below the root. Read at the root only, every lookup by
        alias silently falls back to BRANCH_ORDER - and a run that ended before the dispatch
        (recovery, calendar relevance) has no name at all."""
        html = TOOLS[tool].read_text(encoding="utf-8")
        assert re.search(r"trace\.trace\s*&&\s*trace\.trace\.config|tInfo\.config", html), (
            f"{tool}: the config is not read from trace.trace.config"
        )

    def test_the_blueprint_aliases_are_unique(self):
        """Alias-keyed resolution only works while the aliases are unique - which the
        Code Quality gate in CLAUDE.md requires anyway ('unique alias per branch')."""
        aliases = _blueprint_branch_aliases()
        dupes = [a for a in set(aliases) if aliases.count(a) > 1]
        assert not dupes, f"duplicate branch aliases: {dupes}"


def _blueprint_doc() -> dict:
    with open(BLUEPRINT, encoding="utf-8") as f:
        return yaml.load(f, Loader=_Loader)


def _js_string_const(html: str, name: str) -> str:
    m = re.search(rf"const\s+{name}\s*=\s*'((?:[^'\\]|\\.)*)';", html)
    assert m, f"{name} not found"
    return m.group(1)


@pytest.mark.parametrize("tool", TOOLS)
class TestEpilogueTraces:
    """Since CCA 2026.11.28 (#717) a leaf no longer ends in its own apply_transition copy
    and a stop: - it sets run_result and falls through to the one transition epilogue after
    the dispatch choose. A trace of a normal run therefore ends in the epilogue
    ("action/N+1/then/1/if/condition/0"), not in "action/N/choose/M/...". Every heuristic
    that read the branch or the outcome off last_step broke on that; these pin the fixes."""

    def test_the_branch_is_resolved_from_the_trace_entries(self, tool):
        html = TOOLS[tool].read_text(encoding="utf-8")
        assert "function resolveDispatch(" in html
        body = html.split("function resolveDispatch(", 1)[1].split("\n        }\n", 1)[0]
        assert "choose/(\\\\d+)/sequence" in body, (
            f"{tool}: the executed branch must come from the trace entries of its sequence - "
            "last_step points at the shared epilogue"
        )
        assert "result.choice" in body, f"{tool}: the choose step's recorded choice is the fallback"

    def test_a_global_condition_is_only_the_top_level_path(self, tool):
        """The epilogue's own if-condition contains the word "condition" too. A substring
        test on last_step turns every normal run into "Stopped at global condition"."""
        html = TOOLS[tool].read_text(encoding="utf-8")
        loose = re.findall(r"lastStep\.includes\('condition'\)|last_step\.includes\('condition'\)", html)
        assert not loose, f"{tool}: last_step is matched against 'condition' as a substring"
        assert re.search(r"/\^condition\\//", html), (
            f"{tool}: a failed global condition must be recognised by the anchored path ^condition/"
        )

    def test_the_run_result_replaces_the_stop_message(self, tool):
        html = TOOLS[tool].read_text(encoding="utf-8")
        assert re.search(r"changed_variables", html) and "vars.run_result" in html, (
            f"{tool}: the leaf's result line is the run_result variable now, not a stop: message"
        )

    def test_the_blueprint_leaves_name_their_result(self, tool):
        """The other half of the contract: the variable the tools read is the one the
        blueprint writes."""
        text = BLUEPRINT.read_text(encoding="utf-8")
        assert len(re.findall(r"^\s+run_result:", text, re.M)) > 40


@pytest.mark.parametrize("tool", TOOLS)
class TestDroppedReloadEvent:
    """HA fires automation_reloaded at every automation on every save of any automation.
    The global trigger gate drops the run of an instance that has nothing to catch up
    (#717) - one such trace per instance per save. The tools must name it instead of
    reporting a failed condition, and must not mistake any other gate for it."""

    def test_the_name_is_a_real_pre_dispatch_step(self, tool):
        html = TOOLS[tool].read_text(encoding="utf-8")
        name = _js_string_const(html, "RELOAD_IGNORED")
        assert name in [s.get("alias") for s in _pre_dispatch_stop_steps()]
        assert name in _js_object_keys(html, "PRE_DISPATCH_DEFINITIONS")

    def test_the_detection_keys_on_the_trigger_and_on_the_gate_itself(self, tool):
        html = TOOLS[tool].read_text(encoding="utf-8")
        body = html.split("function isDroppedReloadEvent(", 1)[1].split("\n        }\n", 1)[0]
        assert "triggerId !== 't_automation_reloaded'" in body
        assert re.search(r"/\^condition\\/\(\\d\+\)/", body), "only a failed GLOBAL condition qualifies"
        assert "value_template" in body and "includes('t_automation_reloaded')" in body, (
            f"{tool}: the same event stopped by another global condition (availability, "
            "instance not active) was not 'ignored' - only the trigger gate's own condition counts"
        )

    def test_the_blueprint_gate_is_recognisable(self, tool):
        """What the tools look for must be what the blueprint contains: exactly one global
        condition mentions the reload trigger."""
        conditions = _blueprint_doc()["conditions"]
        hits = [i for i, c in enumerate(conditions)
                if "t_automation_reloaded" in str(c.get("value_template", ""))]
        assert hits == [len(conditions) - 1], hits
