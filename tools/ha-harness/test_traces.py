"""Write the traces of one simulated household as files, in the layout of Home Assistant's
"Download trace" button - real input for docs/trace-analyzer and docs/trace-compare.

    CCA_BP    blueprint spec (see cca.blueprint_file), default worktree
    CCA_SEED  a random household (fuzz.py); unset: the scripted day (scenarios.py)

Output: results/traces/<blueprint>[_seedN]/NNN.json, one file per automation run.
"""
import json
import os

from homeassistant.helpers.json import ExtendedJSONEncoder

from cca import RESULTS, label
from scenarios import rich_day
from sim import World

BLUEPRINT = os.environ.get("CCA_BP", "worktree")
SEED = int(os.environ.get("CCA_SEED", "0"))
OUT = RESULTS / "traces" / (label(BLUEPRINT) + (f"_seed{SEED}" if SEED else ""))


async def test_dump_traces(hass, freezer, tmp_path):
    OUT.mkdir(parents=True, exist_ok=True)
    world = World(hass, freezer, tmp_path)
    original_dump = world.dump

    def dump():
        for index, trace in enumerate(world.traces):
            data = {"trace": trace.as_extended_dict(), "logbookEntries": []}
            (OUT / f"{index:03d}.json").write_text(json.dumps(data, cls=ExtendedJSONEncoder))
        return original_dump()

    world.dump = dump
    if SEED:
        import fuzz
        await fuzz.run(world, BLUEPRINT, SEED)
    else:
        await rich_day(world, BLUEPRINT)
    assert world.traces, "the household produced no automation run"
    print(f"\n{len(world.traces)} traces written to {OUT}")
