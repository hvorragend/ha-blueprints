"""Run every household on every blueprint version. compare.py then checks the outputs
against each other: cover calls, helper writes, logbook lines and run results must match.

    CCA_BPS       comma separated blueprint specs (see cca.blueprint_file), default origin/main,worktree
    CCA_SEEDS     comma separated seeds of random households (fuzz.py), default 1-12
    CCA_SCENARIO  run only this scripted scenario (scenarios.py)
    CCA_OUT       output folder below results/, default behaviour
    CCA_RNG       stateless: random delays become deterministic (see README)
    CCA_RELOAD    save | save_id: a reload is a save of the simulated instance itself
"""
import json
import os

import pytest

import scenarios
from cca import RESULTS, label
from sim import World

OUT = RESULTS / os.environ.get("CCA_OUT", "behaviour")
BLUEPRINTS = os.environ.get("CCA_BPS", "origin/main,worktree").split(",")
SCENARIOS = [name for name in dir(scenarios) if name.startswith("scenario_")]
ONLY = os.environ.get("CCA_SCENARIO")
SEEDS = [int(x) for x in os.environ.get("CCA_SEEDS", ",".join(str(n) for n in range(1, 13))).split(",") if x]


def _write(name: str, blueprint: str, result: dict) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{name}__{label(blueprint)}.json").write_text(json.dumps(result))


@pytest.mark.parametrize("blueprint", BLUEPRINTS)
@pytest.mark.parametrize("scenario", [s for s in SCENARIOS if not ONLY or s == ONLY])
async def test_scenario(hass, freezer, tmp_path, scenario, blueprint):
    world = World(hass, freezer, tmp_path)
    _write(scenario, blueprint, await getattr(scenarios, scenario)(world, blueprint))


@pytest.mark.parametrize("blueprint", BLUEPRINTS)
@pytest.mark.parametrize("seed", [] if ONLY else SEEDS)
async def test_household(hass, freezer, tmp_path, seed, blueprint):
    import fuzz
    world = World(hass, freezer, tmp_path)
    _write(f"household_{seed:04d}", blueprint, await fuzz.run(world, blueprint, seed))
