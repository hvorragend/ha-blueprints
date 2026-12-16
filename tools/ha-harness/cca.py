"""Blueprint files for the harness and the set-up of N CCA instances in a real Home Assistant."""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess

from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.setup import async_setup_component

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent
BLUEPRINT = "blueprints/automation/cover_control_automation.yaml"
CACHE = HERE / ".cache"
RESULTS = HERE / "results"


def label(spec: str) -> str:
    """A file-name friendly form of a blueprint spec (`origin/main` -> `origin-main`)."""
    return re.sub(r"[^A-Za-z0-9_.]+", "-", re.sub(r"\.ya?ml$", "", spec)).strip("-") or "blueprint"


def blueprint_file(spec: str) -> pathlib.Path:
    """Resolve a blueprint spec to a file.

    `worktree`      the blueprint as it is on disk right now
    a `.yaml` path  that file
    anything else   a git ref (branch, tag, commit) - the blueprint as of that commit
    """
    if spec == "worktree":
        return REPO / BLUEPRINT
    if re.search(r"\.ya?ml$", spec):
        path = pathlib.Path(spec).expanduser().resolve()
        if not path.is_file():
            raise FileNotFoundError(f"blueprint file not found: {spec}")
        return path
    commit = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--verify", f"{spec}^{{commit}}"],
                            check=True, capture_output=True, text=True).stdout.strip()
    target = CACHE / f"{commit}.yaml"
    if not target.exists():
        content = subprocess.run(["git", "-C", str(REPO), "show", f"{commit}:{BLUEPRINT}"],
                                 check=True, capture_output=True).stdout
        CACHE.mkdir(exist_ok=True)
        scratch = CACHE / f"{commit}.{os.getpid()}.tmp"
        scratch.write_bytes(content)
        os.replace(scratch, target)
    return target


def install_blueprint(hass: HomeAssistant, config_dir: pathlib.Path, spec: str) -> None:
    hass.config.config_dir = str(config_dir)
    folder = config_dir / "blueprints" / "automation"
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copy(blueprint_file(spec), folder / "cca.yaml")


def automations(n: int, extra_inputs: dict | None = None) -> list[dict]:
    out = []
    for i in range(n):
        inputs = {"blind": f"cover.c{i}", "cover_status_helper": f"input_text.cca{i}"}
        inputs.update(extra_inputs or {})
        out.append({"id": f"cca{i}", "alias": f"CCA {i}",
                    "use_blueprint": {"path": "cca.yaml", "input": inputs}})
    return out


def install_cover_services(hass: HomeAssistant, calls: list) -> None:
    """A stand-in cover: records every call and moves the entity like a real one."""

    def _apply(entity_id: str, position: int | None = None, tilt: int | None = None) -> None:
        state = hass.states.get(entity_id)
        attrs = dict(state.attributes) if state else {"supported_features": 255}
        if position is not None:
            attrs["current_position"] = position
        if tilt is not None:
            attrs["current_tilt_position"] = tilt
        pos = attrs.get("current_position", 0)
        hass.states.async_set(entity_id, "closed" if pos == 0 else "open", attrs)

    async def handler(call: ServiceCall) -> None:
        ids = call.data.get("entity_id")
        ids = [ids] if isinstance(ids, str) else list(ids or [])
        calls.append((call.service, tuple(ids),
                      {k: v for k, v in call.data.items() if k != "entity_id"}))
        for entity_id in ids:
            if call.service == "open_cover":
                _apply(entity_id, position=100)
            elif call.service == "close_cover":
                _apply(entity_id, position=0)
            elif call.service == "set_cover_position":
                _apply(entity_id, position=int(call.data["position"]))
            elif call.service == "set_cover_tilt_position":
                _apply(entity_id, tilt=int(call.data["tilt_position"]))

    for service in ("open_cover", "close_cover", "set_cover_position", "set_cover_tilt_position"):
        hass.services.async_register("cover", service, handler)


async def setup_instances(hass: HomeAssistant, config_dir: pathlib.Path, spec: str, n: int = 1,
                          extra_inputs: dict | None = None, position: int = 0) -> list[dict]:
    """N instances with nothing but a cover and a status helper each - enough to measure cost."""
    install_blueprint(hass, config_dir, spec)
    for i in range(n):
        hass.states.async_set(f"cover.c{i}", "closed" if position == 0 else "open",
                              {"current_position": position, "supported_features": 15})
    hass.states.async_set("sun.sun", "above_horizon", {"elevation": 30.0, "azimuth": 180.0})
    assert await async_setup_component(
        hass, "input_text", {"input_text": {f"cca{i}": {"max": 255} for i in range(n)}})
    config = automations(n, extra_inputs)
    assert await async_setup_component(hass, "automation", {"automation": config})
    await hass.async_block_till_done()
    return config
