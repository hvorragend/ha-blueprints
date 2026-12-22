"""
Issue #746 / Bug Pattern BE: a resident arrival with a tilted window must treat the
ventilation position as a floor. It may lower the cover onto it only when the arrival
would otherwise close for privacy, or with the lower-from-above option.

All templates are extracted verbatim from the blueprint.
"""
import ast
import pathlib

import jinja2
import pytest
import yaml

BLUEPRINT_PATH = (
    pathlib.Path(__file__).parent.parent
    / "blueprints" / "automation" / "cover_control_automation.yaml"
)
LEAF = "Resident arriving: window tilted → hold ventilation position"


class _Loader(yaml.SafeLoader):
    pass


_Loader.add_constructor("!input", lambda loader, node: loader.construct_scalar(node))
BP = yaml.load(BLUEPRINT_PATH.read_text(encoding="utf-8"), Loader=_Loader)  # noqa: S506


def _find(node, alias):
    if isinstance(node, dict):
        if node.get("alias") == alias:
            return node
        node = list(node.values())
    if isinstance(node, list):
        for item in node:
            found = _find(item, alias)
            if found is not None:
                return found
    return None


SEQUENCE = _find(BP["actions"], LEAF)["sequence"]
GATE = next(s for s in SEQUENCE if "if" in s)
PLAN = next(s for s in SEQUENCE if "variables" in s)["variables"]


def _render(template, **variables):
    text = jinja2.Environment().from_string(str(template)).render(**variables).strip()
    try:
        return ast.literal_eval(text)
    except (ValueError, SyntaxError):
        return text


def _arrive(position, *, if_lower=False, privacy=False, evening_closing=True,
            closing_condition=True, awning=False, at_target=False, gate=True):
    """Returns (will_drive, log_user) for a ventilation position of 25."""
    context = {
        "is_down_enabled": evening_closing,
        "resident_flags": {"closing_trigger": privacy},
        "ventilation_flags": {"if_lower_enabled": if_lower},
        "current_position": position, "ventilate_position": 25, "position_tolerance": 2,
        "in_ventilate_position": at_target,
        "state_gates": {"vnt": gate and not at_target},
        "is_awning": awning,
    }
    above = BP["variables"]["position_comparisons"]["current_above_ventilate"]
    context["position_comparisons"] = {"current_above_ventilate": _render(above, **context)}
    template, user_condition = GATE["if"]
    assert user_condition == {"condition": "auto_down_condition"}
    taken = "then" if _render(template, **context) and closing_condition else "else"
    context["arrive_lowering_ok"] = _render(
        GATE[taken][0]["variables"]["arrive_lowering_ok"], **context)
    context["will_drive"] = _render(PLAN["will_drive"], **context)
    return context["will_drive"], _render(PLAN["log_user"], **context)


def test_an_open_cover_is_not_lowered():
    will_drive, line = _arrive(100)
    assert will_drive is False
    assert line == "the resident is present, the cover stays where it is"


def test_a_cover_below_is_raised():
    will_drive, line = _arrive(0)
    assert will_drive is True
    assert line == "the resident is present, staying at the ventilation position"


def test_the_option_lowers():
    assert _arrive(100, if_lower=True)[0] is True


def test_privacy_closing_stops_at_the_floor():
    assert _arrive(100, privacy=True)[0] is True


@pytest.mark.parametrize("refused", [{"evening_closing": False}, {"closing_condition": False}])
def test_a_refused_privacy_close_does_not_lower(refused):
    assert _arrive(100, privacy=True, **refused)[0] is False


def test_slats_are_corrected_within_the_position_tolerance():
    assert _arrive(26)[0] is True


def test_awning_direction():
    assert _arrive(0, awning=True)[0] is False
    assert _arrive(100, awning=True)[0] is True


def test_already_there():
    will_drive, line = _arrive(25, at_target=True)
    assert will_drive is False
    assert line == "the resident is present, staying at the ventilation position"


def test_the_drive_gate_still_applies():
    assert _arrive(0, gate=False)[0] is False


def test_the_branch_is_consumed_regardless_of_the_position():
    """Invariant 1: the position decides the drive, never the branch."""
    leaf = _find(BP["actions"], LEAF)
    assert "position" not in str([c for c in leaf["conditions"] if isinstance(c, str)
                                  and "resident_config" not in c])
    assert PLAN["update_values"] == {"res": "{{ new_resident_status | int }}"}
