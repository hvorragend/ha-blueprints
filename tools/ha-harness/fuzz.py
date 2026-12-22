"""Seeded random households: blueprint inputs sampled from the input selectors of the
blueprint, plus a random timeline of household events. The same seed always yields the same
household, so two blueprint versions can be run on it and compared line by line."""
from __future__ import annotations

import datetime as dt
import functools
import os
import random

import yaml

from cca import blueprint_file
from sim import World, local

DAY = dt.date(2026, 6, 15)

ENTITY_INPUTS = {
    "default_brightness_sensor": ("sensor.brightness", 0.75),
    "shading_brightness_sensor": ("sensor.brightness", 0.8),
    "contact_window_opened": ("binary_sensor.win_open", 0.8),
    "contact_window_tilted": ("binary_sensor.win_tilt", 0.8),
    "resident_sensor": ("binary_sensor.resident", 0.6),
    "force_pause": ("input_boolean.force_pause", 0.5),
    "auto_up_force": ("input_boolean.force_open", 0.5),
    "auto_down_force": ("input_boolean.force_close", 0.5),
    "auto_ventilate_force": ("input_boolean.force_vent", 0.4),
    "auto_shading_start_force": ("input_boolean.force_shade", 0.4),
    "workday_sensor": ("binary_sensor.workday", 0.3),
    "workday_sensor_tomorrow": ("binary_sensor.workday_tomorrow", 0.2),
    "shading_temperatur_sensor1": ("sensor.temp_in", 0.35),
    "shading_temperatur_sensor2": ("sensor.temp_out", 0.35),
    "shading_custom_sensor": ("binary_sensor.shade_wanted", 0.25),
    "shading_position_alt_entity": ("input_boolean.alt_shade", 0.25),
    "instance_active": ("input_boolean.instance_active", 0.2),
    "sun_elevation_up_sensor": ("sensor.elev_up", 1.0),
    "sun_elevation_down_sensor": ("sensor.elev_down", 1.0),
    "shading_forecast_temp_sensor": ("sensor.forecast_temp", 0.3),
}
INITIAL = {
    "binary_sensor.win_open": "off", "binary_sensor.win_tilt": "off", "binary_sensor.resident": "off",
    "input_boolean.force_pause": "off", "input_boolean.force_open": "off", "input_boolean.force_close": "off",
    "input_boolean.force_vent": "off", "input_boolean.force_shade": "off",
    "binary_sensor.workday": "on", "binary_sensor.workday_tomorrow": "on",
    "sensor.temp_in": "24.5", "sensor.temp_out": "27.0", "binary_sensor.shade_wanted": "on",
    "input_boolean.alt_shade": "off", "input_boolean.instance_active": "on",
    "sensor.elev_up": "6", "sensor.elev_down": "4", "sensor.forecast_temp": "28",
}
TOGGLES = ["binary_sensor.win_open", "binary_sensor.win_tilt", "binary_sensor.resident",
           "input_boolean.force_pause", "input_boolean.force_open", "input_boolean.force_close",
           "input_boolean.force_vent", "input_boolean.force_shade", "binary_sensor.shade_wanted",
           "input_boolean.alt_shade"]
NUMBER_CHOICES = {
    "brightness_up": [3000], "brightness_down": [2000], "brightness_hysteresis": [0, 0, 200],
    "reset_override_timeout": [5, 30, 120], "shading_waitingtime_start": [0, 120, 300],
    "shading_start_max_duration": [0, 600, 7200], "shading_waitingtime_end": [0, 120, 300],
    "shading_end_max_duration": [0, 600, 7200], "drive_delay_fix": [0, 0, 10], "drive_delay_random": [0, 5],
    "position_tolerance": [0, 0, 5], "tilt_position_tolerance": [0, 0, 5], "tilt_delay": [0, 2],
    "drive_time": [90, 20], "sun_elevation_up": [5], "sun_elevation_down": [3],
    "shading_min_temperatur1": [18, 26], "shading_min_temperatur2": [18, 30], "shading_independent_temp": [25, 27],
    "reset_override_position": [100, 0], "reset_override_position_dwell": [0, 5], "contact_delay_trigger": [2, 0],
    "contact_delay_status": [3, 0], "shading_forecast_temp": [None, 26],
    "lockout_position": [None, None, 80], "shading_position_alt": [None, 40],
}
CONDITION_INPUTS = ["auto_global_condition", "auto_up_condition", "auto_down_condition", "auto_ventilate_condition",
                    "auto_ventilate_end_condition", "auto_shading_start_condition", "auto_shading_tilt_condition",
                    "auto_shading_end_condition"]
ACTION_INPUTS = ["auto_up_action_before", "auto_up_action", "auto_down_action_before", "auto_down_action",
                 "auto_ventilate_action_before", "auto_ventilate_action", "auto_shading_start_action_before",
                 "auto_shading_start_action", "auto_shading_end_action_before", "auto_shading_end_action",
                 "auto_manual_action", "auto_override_reset_action"]


@functools.cache
def selectors() -> dict:
    """The input selectors the households are sampled from. Both sides of a comparison must
    get the same inputs, so this is ONE blueprint: CCA_SELECTORS, else the first of CCA_BPS."""
    spec = os.environ.get("CCA_SELECTORS") or os.environ.get("CCA_BPS", "worktree").split(",")[0]

    class Loader(yaml.SafeLoader):
        pass
    Loader.add_constructor("!input", lambda loader, node: None)
    with open(blueprint_file(spec), encoding="utf-8") as f:
        blueprint = yaml.load(f, Loader=Loader)
    found = {}

    def walk(inputs):
        for key, value in inputs.items():
            if isinstance(value, dict) and "input" in value and "selector" not in value:
                walk(value["input"])
            elif isinstance(value, dict):
                found[key] = value
    walk(blueprint["blueprint"]["input"])
    return found


def make(seed: int) -> dict:
    rng = random.Random(seed)
    inputs: dict = {"trace_count": 100, "enable_logbook": True, "enable_logbook_cover": rng.random() < 0.7,
                    "check_config": rng.random() < 0.3}
    for name, spec in selectors().items():
        select = (spec.get("selector") or {}).get("select")
        if not select or name in inputs:
            continue
        options = [o["value"] if isinstance(o, dict) else o for o in select.get("options", [])]
        if name == "auto_options":
            inputs[name] = ["auto_up_enabled", "auto_down_enabled"] + [
                o for o, p in (("time_control_enabled", 0.8), ("auto_brightness_enabled", 0.6),
                               ("auto_sun_enabled", 0.4), ("auto_ventilate_enabled", 0.85),
                               ("auto_shading_enabled", 0.85)) if rng.random() < p]
            if rng.random() < 0.1:
                inputs[name].remove(rng.choice(["auto_up_enabled", "auto_down_enabled"]))
        elif name == "time_control":
            inputs[name] = "time_control_input"
        elif name == "position_source":
            inputs[name] = "custom_sensor" if rng.random() < 0.15 else "current_position_attr"
        elif name in ("shading_weather_conditions", "check_config_debuglevel", "shading_forecast_type"):
            continue
        elif name in ("shading_conditions_start_and", "shading_conditions_start_or",
                      "shading_conditions_end_and", "shading_conditions_end_or"):
            usable = ["cond_azimuth", "cond_elevation", "cond_brightness", "cond_temp1", "cond_temp2",
                      "cond_forecast_temp", "cond_custom"]
            base_p = 0.6 if name.endswith(("start_and", "end_or")) else 0.12
            inputs[name] = [o for o in usable if rng.random() < base_p]
        elif select.get("multiple"):
            inputs[name] = [o for o in options if rng.random() < 0.3]
        elif rng.random() < 0.5:
            inputs[name] = rng.choice(options)
    states = {}
    for name, (entity_id, probability) in ENTITY_INPUTS.items():
        if rng.random() < probability:
            inputs[name] = entity_id
            if entity_id in INITIAL:
                states[entity_id] = INITIAL[entity_id]
    if inputs.get("position_source") == "custom_sensor":
        inputs["custom_position_sensor"] = "sensor.cover_pos"
    for name, choices in NUMBER_CHOICES.items():
        value = rng.choice(choices)
        if value is not None and name in selectors():
            inputs[name] = value
    if rng.random() < 0.25:
        inputs["time_up_late"] = inputs["time_up_early"] = "07:00:00"
    if rng.random() < 0.25:
        inputs["time_down_early"] = "20:00:00"
    if rng.random() < 0.3:
        inputs["shading_end_immediate_by_sun_position"] = True
    for name in CONDITION_INPUTS:
        if rng.random() < 0.25:
            entity_id = f"input_boolean.allow_{name}"
            inputs[name] = [{"condition": "state", "entity_id": entity_id, "state": "on"}]
            states[entity_id] = "on"
    for name in ACTION_INPUTS:
        if rng.random() < 0.3:
            inputs[name] = [{"action": "test.mark", "data": {"what": name}}]
    tilt = inputs.get("cover_tilt_config") == "cover_tilt_enabled"

    toggles = [e for e in TOGGLES if e in states] + [e for e in states if e.startswith("input_boolean.allow_")]
    days = rng.choice([1, 1, 2])
    timeline: dict[int, list] = {}

    def at(minute: int, event: tuple) -> None:
        timeline.setdefault(minute, []).append(event)

    total = days * 1440
    for _ in range(rng.randint(18, 45) * days):
        minute = rng.randrange(5, total - 5)
        kind = rng.choices(["toggle", "hand", "tilt", "reload", "offon", "cover_gone", "sensor_gone", "trigger",
                            "instance"], weights=[55, 10, 4 if tilt else 0, 4, 5, 4, 3, 3,
                                                  3 if "input_boolean.instance_active" in states else 0])[0]
        if kind == "toggle" and toggles:
            entity_id = rng.choice(toggles)
            at(minute, ("toggle", entity_id))
            if rng.random() < 0.8:
                at(min(total - 2, minute + rng.choice([1, 2, 5, 10, 20, 45, 120])), ("toggle", entity_id))
        elif kind == "hand":
            at(minute, ("hand", rng.choice([0, 100, 25, 30, 50, 77])))
        elif kind == "tilt":
            at(minute, ("hand_tilt", rng.choice([0, 20, 50, 100])))
        elif kind == "reload":
            at(minute, ("reload",))
        elif kind == "offon":
            at(minute, ("automation", "turn_off"))
            at(min(total - 2, minute + rng.choice([3, 30, 120, 400])), ("automation", "turn_on"))
        elif kind == "cover_gone":
            at(minute, ("cover_available", False))
            at(min(total - 2, minute + rng.choice([2, 15, 60])), ("cover_available", True))
        elif kind == "sensor_gone" and "sensor.brightness" in inputs.values():
            at(minute, ("brightness_available", False))
            at(min(total - 2, minute + rng.choice([2, 15, 60])), ("brightness_available", True))
        elif kind == "trigger":
            at(minute, ("manual_trigger",))
        elif kind == "instance":
            at(minute, ("toggle", "input_boolean.instance_active"))
            at(min(total - 2, minute + rng.choice([10, 60, 300])), ("toggle", "input_boolean.instance_active"))
    clouds = [rng.choice([1.0, 1.0, 1.0, 0.6, 0.3, 0.05]) for _ in range(24 * days * 2)]
    cloud_minutes = 30
    if seed >= 1000:
        # Seeds from 1000 on are a shading stress profile: sun and clouds alternate every
        # few minutes, short waiting times and budgets, windows opening in between.
        inputs["auto_options"] = sorted(set(inputs["auto_options"]) | {"auto_shading_enabled", "auto_ventilate_enabled",
                                                                       "time_control_enabled"})
        inputs["shading_brightness_sensor"] = "sensor.brightness"
        inputs["shading_conditions_start_and"] = ["cond_azimuth", "cond_elevation", "cond_brightness"]
        inputs["shading_conditions_start_or"] = []
        inputs["shading_conditions_end_and"] = []
        inputs["shading_conditions_end_or"] = rng.choice([["cond_brightness"], ["cond_azimuth", "cond_elevation", "cond_brightness"]])
        inputs["shading_waitingtime_start"] = rng.choice([120, 300])
        inputs["shading_start_max_duration"] = rng.choice([600, 1800])
        inputs["shading_waitingtime_end"] = rng.choice([120, 300])
        inputs["shading_end_max_duration"] = rng.choice([600, 1800])
        for name, entity_id in (("contact_window_opened", "binary_sensor.win_open"),
                                ("contact_window_tilted", "binary_sensor.win_tilt")):
            inputs[name] = entity_id
            states[entity_id] = "off"
        for extra in range(rng.randint(8, 16)):
            minute = rng.randrange(8 * 60 - 240, 16 * 60 - 240)
            entity_id = rng.choice(["binary_sensor.win_open", "binary_sensor.win_tilt"])
            at(minute, ("toggle", entity_id))
            at(min(total - 2, minute + rng.choice([3, 8, 20, 40])), ("toggle", entity_id))
        level = 1.0
        clouds = []
        for _ in range(288 * days):
            if rng.random() < 0.3:
                level = 0.2 if level == 1.0 else 1.0
            clouds.append(level)
        cloud_minutes = 5
    return {"inputs": inputs, "states": states, "tilt": tilt, "days": days, "timeline": timeline,
            "clouds": clouds, "cloud_minutes": cloud_minutes, "position": rng.choice([0, 0, 100, 30])}


async def run(world: World, blueprint: str, seed: int) -> dict:
    spec = make(seed)
    ok = await world.start(blueprint, spec["inputs"], local(DAY, "04:00"), position=spec["position"],
                           states=spec["states"], tilt=spec["tilt"], tolerate_invalid=True)
    if not ok:
        return {"transcript": [["-", "invalid", world.invalid]], "runs": []}
    world.brightness_available = True
    await world.run_minutes(spec["days"] * 1440, spec["timeline"], spec["clouds"], spec["cloud_minutes"])
    result = world.dump()
    await world.stop()
    return result
