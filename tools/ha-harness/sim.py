"""A household in a real Home Assistant: frozen time, a stand-in cover, and a record of
everything CCA does (cover calls, helper writes, logbook lines, one row per automation run)."""
from __future__ import annotations

import asyncio
import datetime as dt
import math
import os
import random
from unittest.mock import patch

from homeassistant.components.automation import trace as automation_trace
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from cca import install_blueprint

COVER = "cover.c0"
HELPER = "input_text.cca0"
AUTOMATION = "automation.cca_0"
POSITION_SENSOR = "sensor.cover_pos"

# Simulated seconds per step. Must stay well below 60: the blueprint waits 1-2 s after
# a cover command before it writes the helper, and the manual-detection triggers fire
# 60 s after the last position change. With one step per minute both land in the same
# step, the trigger reads the helper from before the write and CCA's own movement is
# recorded as a manual change. Must divide 60.
TICK_SECONDS = 20


def local(day: dt.date, hhmm: str) -> dt.datetime:
    hour, minute = (int(x) for x in hhmm.split(":"))
    return dt.datetime(day.year, day.month, day.day, hour, minute, tzinfo=dt_util.get_default_time_zone())


class World:
    def __init__(self, hass: HomeAssistant, freezer, tmp_path) -> None:
        self.hass, self.freezer, self.tmp_path = hass, freezer, tmp_path
        self.now: dt.datetime | None = None
        self.transcript: list[tuple] = []
        self.cover_calls: list = []
        self.log_calls: list = []
        self.custom_calls: list = []
        self.traces: list = []
        self._seen = {"cover": 0, "log": 0, "custom": 0}
        self._helper = None
        self.config: list[dict] = []
        self._patches: list = []
        self.cover_available = True
        self.brightness_available = True
        self._cover_attrs: dict = {}
        self.invalid = None
        self._saves = 0

    # ── the stand-in cover ─────────────────────────────────────────────────
    def _write_cover(self) -> None:
        if not self.cover_available:
            self.hass.states.async_set(COVER, "unavailable", {})
            return
        position = self._cover_attrs.get("current_position", 0)
        self.hass.states.async_set(COVER, "closed" if position == 0 else "open", dict(self._cover_attrs))
        self.hass.states.async_set(POSITION_SENSOR, str(position), {})

    def _install_cover(self) -> None:
        async def handler(call: ServiceCall) -> None:
            ids = call.data.get("entity_id")
            ids = [ids] if isinstance(ids, str) else list(ids or [])
            self.cover_calls.append((call.service, tuple(ids),
                                     {k: v for k, v in call.data.items() if k != "entity_id"}))
            if not self.cover_available or COVER not in ids:
                return
            if call.service == "open_cover":
                self._cover_attrs["current_position"] = 100
            elif call.service == "close_cover":
                self._cover_attrs["current_position"] = 0
            elif call.service == "set_cover_position":
                self._cover_attrs["current_position"] = int(call.data["position"])
            elif call.service == "set_cover_tilt_position":
                self._cover_attrs["current_tilt_position"] = int(call.data["tilt_position"])
            self._write_cover()

        for service in ("open_cover", "close_cover", "set_cover_position", "set_cover_tilt_position"):
            self.hass.services.async_register("cover", service, handler)

    # ── environment ────────────────────────────────────────────────────────
    def set(self, entity_id: str, state, attrs: dict | None = None) -> None:
        self.hass.states.async_set(entity_id, str(state), attrs or {})

    def toggle(self, entity_id: str) -> None:
        state = self.hass.states.get(entity_id)
        new = "off" if state is not None and state.state == "on" else "on"
        self.set(entity_id, new)
        self.transcript.append((self.stamp(), "event", f"{entity_id} -> {new}"))

    def move_cover_by_hand(self, position: int | None = None, tilt: int | None = None) -> None:
        if not self.cover_available:
            return
        if position is not None:
            self._cover_attrs["current_position"] = position
        if tilt is not None and "current_tilt_position" in self._cover_attrs:
            self._cover_attrs["current_tilt_position"] = tilt
        self._write_cover()
        self.transcript.append((self.stamp(), "hand", (position, tilt)))

    def stamp(self) -> str:
        return self.now.strftime("%d %H:%M")

    def environment(self, cloud: float = 1.0) -> None:
        """Sun, brightness and temperatures as a function of the local time of day."""
        t = self.now.hour + self.now.minute / 60
        elevation = round(60 * math.sin(math.pi * (t - 5) / 16), 1) if 5 <= t <= 21 else -10.0
        azimuth = round(60 + (t - 5) * 15, 1) if 5 <= t <= 21 else 0.0
        self.set("sun.sun", "above_horizon" if elevation > 0 else "below_horizon",
                 {"elevation": elevation, "azimuth": azimuth})
        if self.brightness_available:
            self.set("sensor.brightness", int(max(0.0, elevation) * 1000 * cloud), {"unit_of_measurement": "lx"})
        else:
            self.set("sensor.brightness", "unavailable")
        if self.hass.states.get("sensor.temp_in") is not None:
            self.set("sensor.temp_in", round(22 + 4 * math.sin(math.pi * (t - 8) / 14), 1) if 8 <= t <= 22 else 22.0)
        if self.hass.states.get("sensor.temp_out") is not None:
            self.set("sensor.temp_out", round(16 + 15 * math.sin(math.pi * (t - 6) / 15), 1) if 6 <= t <= 21 else 16.0)

    # ── lifecycle ──────────────────────────────────────────────────────────
    async def start(self, blueprint: str, inputs: dict, start: dt.datetime, position: int = 0,
                    states: dict | None = None, tilt: bool = False, tolerate_invalid: bool = False) -> bool:
        """Create one CCA instance from `blueprint` (a spec, see cca.blueprint_file).
        Returns False when HA rejects the sampled inputs and tolerate_invalid is set."""
        hass = self.hass
        random.seed(20261128)
        self.now = start
        self.freezer.move_to(start)
        install_blueprint(hass, self.tmp_path, blueprint)
        self._install_cover()

        async def log_handler(call: ServiceCall) -> None:
            self.log_calls.append((call.data.get("entity_id"), str(call.data.get("message"))))

        async def mark_handler(call: ServiceCall) -> None:
            self.custom_calls.append(dict(call.data))

        async def syslog_handler(call: ServiceCall) -> None:
            self.log_calls.append(("system_log", str(call.data.get("message"))))

        async def notify_handler(call: ServiceCall) -> None:
            self.log_calls.append(("persistent_notification", str(call.data.get("message"))))

        hass.services.async_register("logbook", "log", log_handler)
        hass.services.async_register("test", "mark", mark_handler)
        hass.services.async_register("system_log", "write", syslog_handler)
        if not hass.services.has_service("persistent_notification", "create"):
            hass.services.async_register("persistent_notification", "create", notify_handler)

        original_store = automation_trace.async_store_trace

        def store(hass_, trace, stored_traces):
            self.traces.append(trace)
            return original_store(hass_, trace, stored_traces)

        self._patches.append(patch.object(automation_trace, "async_store_trace", store))
        if os.environ.get("CCA_RNG") == "stateless":
            # Jinja's random filter picks via random.choice. A stateless pick removes the
            # dependency on HOW MANY random numbers a blueprint structure draws per run.
            def pick(seq):
                seq = seq if hasattr(seq, "__getitem__") else list(seq)
                return seq[len(seq) // 2]
            self._patches.append(patch("random.choice", pick))
        for p in self._patches:
            p.start()

        self._cover_attrs = {"current_position": position, "supported_features": 255 if tilt else 15}
        if tilt:
            self._cover_attrs["current_tilt_position"] = 0
        self._write_cover()
        self.environment()
        for entity_id, state in (states or {}).items():
            self.set(entity_id, state)
        self.environment()
        assert await async_setup_component(hass, "input_text", {"input_text": {"cca0": {"max": 255}}})
        full_inputs = {"blind": COVER, "cover_status_helper": HELPER}
        full_inputs.update(inputs)
        self.config = [{"id": "cca0", "alias": "CCA 0",
                        "use_blueprint": {"path": "cca.yaml", "input": full_inputs}}]
        assert await async_setup_component(hass, "automation", {"automation": self.config})
        await self.settle()
        state = hass.states.get(AUTOMATION)
        if state is None or state.state != "on":
            self.invalid = str(state)
            if tolerate_invalid:
                for p in self._patches:
                    p.stop()
                return False
            raise AssertionError(self.invalid)
        self._record()
        return True

    async def settle(self) -> None:
        """Run the loop until nothing is runnable any more. Runs that sit in a delay
        or a for: timer stay parked (the stock block-till-done helper would wait for
        them forever under frozen time)."""
        loop = self.hass.loop
        idle = 0
        for _ in range(20000):
            await asyncio.sleep(0)
            idle = idle + 1 if not loop._ready else 0
            if idle >= 3:
                return
        raise AssertionError("event loop did not settle")

    async def stop(self) -> None:
        await self.hass.services.async_call(
            "automation", "turn_off", {"entity_id": AUTOMATION, "stop_actions": True}, blocking=True)
        await self.settle()
        for p in self._patches:
            p.stop()

    async def reload(self) -> None:
        """automation.reload as the household sees it. CCA_RELOAD picks which one:

        unset    another automation was saved: this one is unchanged, HA keeps it running
        save     this automation was edited in YAML: HA creates it anew
        save_id  this automation was saved in the UI: HA reloads it by id
        """
        mode = os.environ.get("CCA_RELOAD", "")
        data = {}
        if mode in ("save", "save_id"):
            self._saves += 1
            self.config = [dict(self.config[0], description=f"saved {self._saves}")]
            if mode == "save_id":
                data = {"id": self.config[0]["id"]}
        self.transcript.append((self.stamp(), "event", f"automation.reload {mode}".strip()))
        with patch("homeassistant.config.load_yaml_config_file", autospec=True,
                   return_value={"automation": self.config}):
            await self.hass.services.async_call("automation", "reload", data, blocking=True)
            await self.settle()

    async def apply(self, event: tuple) -> None:
        kind = event[0]
        if kind == "toggle":
            self.toggle(event[1])
        elif kind == "hand":
            self.move_cover_by_hand(position=event[1])
        elif kind == "hand_tilt":
            self.move_cover_by_hand(tilt=event[1])
        elif kind == "reload":
            await self.reload()
        elif kind == "automation":
            self.transcript.append((self.stamp(), "event", f"automation.{event[1]}"))
            await self.hass.services.async_call("automation", event[1], {"entity_id": AUTOMATION}, blocking=True)
        elif kind == "cover_available":
            self.cover_available = event[1]
            self.transcript.append((self.stamp(), "event", f"cover available={event[1]}"))
            self._write_cover()
        elif kind == "brightness_available":
            self.brightness_available = event[1]
            self.transcript.append((self.stamp(), "event", f"brightness available={event[1]}"))
        elif kind == "manual_trigger":
            self.transcript.append((self.stamp(), "event", "automation.trigger"))
            await self.hass.services.async_call("automation", "trigger",
                                                {"entity_id": AUTOMATION, "skip_condition": True}, blocking=False)
        else:
            raise AssertionError(event)

    # ── time ───────────────────────────────────────────────────────────────
    async def tick(self, seconds: int = TICK_SECONDS) -> None:
        self.now += dt.timedelta(seconds=seconds)
        self.freezer.move_to(self.now)
        async_fire_time_changed(self.hass)
        await self.settle()
        self._record()

    async def next_minute(self) -> None:
        for _ in range(60 // TICK_SECONDS):
            await self.tick()

    async def run_until(self, until: dt.datetime, events: dict | None = None, cloud=None) -> None:
        events = events or {}
        while self.now < until:
            key = self.now.strftime("%H:%M")
            if self.now.minute % 5 == 0:
                self.environment(cloud(self.now) if cloud else 1.0)
            for action in events.get(key, []):
                result = action(self)
                if hasattr(result, "__await__"):
                    await result
            await self.settle()
            await self.next_minute()

    async def run_minutes(self, total: int, timeline: dict, clouds: list, cloud_minutes: int = 30) -> None:
        for minute in range(total):
            if minute % 5 == 0:
                self.environment(clouds[(minute // cloud_minutes) % len(clouds)])
            for event in timeline.get(minute, []):
                await self.apply(event)
            await self.settle()
            await self.next_minute()

    # ── recording ──────────────────────────────────────────────────────────
    def _record(self) -> None:
        for kind, calls in (("cover", self.cover_calls), ("log", self.log_calls), ("custom", self.custom_calls)):
            for call in calls[self._seen[kind]:]:
                self.transcript.append((self.stamp(), kind, call))
            self._seen[kind] = len(calls)
        helper = self.hass.states.get(HELPER).state
        if helper != self._helper:
            self._helper = helper
            self.transcript.append((self.stamp(), "helper", helper))

    def runs(self) -> list[tuple]:
        """One row per automation run: start, trigger id, state, script_execution, the
        result line (a stop: message, else the leaf's run_result) and an error, if any."""
        rows = []
        for trace in self.traces:
            data = trace.as_extended_dict()
            steps = data.get("trace") or {}
            trigger_id = None
            run_result = None
            ordered = sorted(((el.get("timestamp"), path, el) for path, els in steps.items() for el in els),
                             key=lambda item: (str(item[0]), item[1]))
            for _, _, el in ordered:
                changed = el.get("changed_variables") or {}
                if trigger_id is None and isinstance(changed.get("trigger"), dict):
                    trigger_id = changed["trigger"].get("id")
                if "run_result" in changed:
                    run_result = changed["run_result"]
            stop = None
            last = steps.get(data.get("last_step") or "", [])
            if last and isinstance(last[0].get("result"), dict):
                stop = last[0]["result"].get("stop")
            start = data["timestamp"]["start"]
            if isinstance(start, str):
                start = dt_util.parse_datetime(start)
            rows.append((dt_util.as_local(start).strftime("%d %H:%M"), trigger_id, data.get("state"),
                         data.get("script_execution"), stop if stop is not None else run_result,
                         str(data.get("error")) if data.get("error") else None))
        return rows

    def dump(self) -> dict:
        return {"transcript": [list(row) for row in self.transcript], "runs": [list(row) for row in self.runs()]}
