"""A scripted day: every feature switched on, one household event after another."""
import datetime as dt

from sim import World, local

DAY = dt.date(2026, 6, 15)

RICH = {
    "auto_options": ["auto_up_enabled", "auto_down_enabled", "time_control_enabled",
                     "auto_brightness_enabled", "auto_ventilate_enabled", "auto_shading_enabled"],
    "default_brightness_sensor": "sensor.brightness", "brightness_up": 3000, "brightness_down": 2000,
    "contact_window_opened": "binary_sensor.win_open", "contact_window_tilted": "binary_sensor.win_tilt",
    "auto_ventilate_options": ["ventilation_if_lower_enabled"],
    "shading_brightness_sensor": "sensor.brightness",
    "shading_conditions_start_and": ["cond_azimuth", "cond_elevation", "cond_brightness"],
    "shading_conditions_end_or": ["cond_azimuth", "cond_elevation", "cond_brightness"],
    "resident_sensor": "binary_sensor.resident",
    "resident_config": ["resident_closing_enabled", "resident_opening_enabled", "resident_allow_shading",
                        "resident_allow_ventilation"],
    "ignore_after_manual_config": ["ignore_shading_after_manual"],
    "reset_override_config": ["reset_timeout"], "reset_override_timeout": 30,
    "auto_up_force": "input_boolean.force_open", "auto_down_force": "input_boolean.force_close",
    "force_pause": "input_boolean.force_pause",
    "auto_recover_after_force": "auto_recover_enabled",
    "enable_recovery": "always",
    "enable_logbook": True, "enable_logbook_cover": True, "trace_count": 100,
}
RICH_STATES = {"binary_sensor.win_open": "off", "binary_sensor.win_tilt": "off", "binary_sensor.resident": "off",
               "input_boolean.force_open": "off", "input_boolean.force_close": "off",
               "input_boolean.force_pause": "off"}


def toggle(entity_id):
    return lambda world: world.toggle(entity_id)


def hand(position):
    return lambda world: world.move_cover_by_hand(position=position)


def reload_automations(world):
    return world.reload()


RICH_EVENTS = {
    # One minute after the morning opening: a counter-move inside the drive settle window
    "06:02": [hand(40)],
    "07:10": [reload_automations],
    "09:00": [toggle("binary_sensor.win_tilt")], "09:20": [toggle("binary_sensor.win_tilt")],
    "11:00": [toggle("binary_sensor.win_open")], "11:15": [toggle("binary_sensor.win_open")],
    "12:00": [hand(60)],
    "13:30": [toggle("input_boolean.force_open")], "13:45": [toggle("input_boolean.force_open")],
    "14:30": [toggle("input_boolean.force_pause")], "14:50": [toggle("input_boolean.force_pause")],
    "15:30": [toggle("binary_sensor.resident")], "16:30": [toggle("binary_sensor.resident")],
    "17:00": [toggle("binary_sensor.win_tilt")], "17:30": [toggle("binary_sensor.win_open")],
    "17:40": [toggle("binary_sensor.win_open")], "17:50": [toggle("binary_sensor.win_tilt")],
    "18:30": [toggle("input_boolean.force_close")], "18:40": [toggle("input_boolean.force_close")],
    "21:30": [toggle("binary_sensor.win_tilt")], "22:30": [toggle("binary_sensor.win_tilt")],
}


def clouds(now):
    """A cloudy spell in the early afternoon ends the shading for a while."""
    hour = now.hour + now.minute / 60
    return 0.3 if 14.0 <= hour < 15.0 else 1.0


async def rich_day(world: World, blueprint: str, inputs=None, events=None, days: int = 1, tilt: bool = False):
    await world.start(blueprint, inputs or RICH, local(DAY, "04:00"), position=0, states=RICH_STATES, tilt=tilt)
    for offset in range(days):
        day = DAY + dt.timedelta(days=offset)
        await world.run_until(local(day + dt.timedelta(days=1), "04:00"), events or RICH_EVENTS, cloud=clouds)
    result = world.dump()
    await world.stop()
    return result


async def scenario_rich_day(world, blueprint):
    return await rich_day(world, blueprint)
