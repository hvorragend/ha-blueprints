"""What does one blueprint version cost in a real Home Assistant?

    CCA_BP  blueprint spec (see cca.blueprint_file), default worktree
    CCA_N   number of instances, default 20

One row per call: size of the action tree, set-up time and memory per instance, and what a
reload costs - the full reload and the reload of ONE automation by id, which is what the
automation editor triggers on every save. Appended to results/cost.jsonl and printed (-s).

Real clock, no frozen time. Run it on an otherwise idle machine and in its own process
per blueprint (memory deltas of a second set-up in the same process are meaningless).
"""
import gc
import json
import os
import statistics
import time
from unittest.mock import patch

import yaml
from homeassistant.core import EventBus

from cca import RESULTS, blueprint_file, install_cover_services, setup_instances

N = int(os.environ.get("CCA_N", "20"))
BLUEPRINT = os.environ.get("CCA_BP", "worktree")
ROUNDS = 5


def rss_mb() -> float:
    with open("/proc/self/statm") as f:
        return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE") / 1e6


def action_nodes(spec: str) -> int:
    """Nodes of the action tree HA validates: every mapping, list and scalar, with every
    YAML alias expanded into its own copy (that is what the YAML loader hands to HA)."""
    class Loader(yaml.SafeLoader):
        pass
    Loader.add_constructor("!input", lambda loader, node: 0)

    def count(node) -> int:
        if isinstance(node, dict):
            return 1 + sum(count(v) for v in node.values())
        if isinstance(node, list):
            return 1 + sum(count(v) for v in node)
        return 1
    with open(blueprint_file(spec), encoding="utf-8") as f:
        return count(yaml.load(f, Loader=Loader)["actions"])


async def test_cost(hass, tmp_path):
    install_cover_services(hass, [])
    gc.collect()
    rss0, obj0 = rss_mb(), len(gc.get_objects())
    t0 = time.perf_counter()
    config = await setup_instances(hass, tmp_path, BLUEPRINT, n=N)
    setup_s = time.perf_counter() - t0
    assert hass.states.get("automation.cca_0").state == "on"
    gc.collect()
    rss1, obj1 = rss_mb(), len(gc.get_objects())

    marks = {}
    original_fire = EventBus.async_fire

    def fire(self, event_type, *args, **kwargs):
        if event_type == "automation_reloaded":
            marks["event"] = time.perf_counter()
        return original_fire(self, event_type, *args, **kwargs)

    gc_time, gc_start = [0.0], [0.0]

    def on_gc(phase, info):
        if phase == "start":
            gc_start[0] = time.perf_counter()
        else:
            gc_time[0] += time.perf_counter() - gc_start[0]

    async def reload(data: dict) -> tuple[float, float, float]:
        """Seconds until the reloaded event, seconds of the runs it starts, seconds of GC."""
        gc_time[0] = 0.0
        gc.callbacks.append(on_gc)
        start = time.perf_counter()
        await hass.services.async_call("automation", "reload", data, blocking=True)
        await hass.async_block_till_done()
        end = time.perf_counter()
        gc.callbacks.remove(on_gc)
        return marks["event"] - start, end - marks["event"], gc_time[0]

    with patch("homeassistant.config.load_yaml_config_file", autospec=True, return_value={"automation": config}), \
         patch.object(EventBus, "async_fire", fire):
        full = [await reload({}) for _ in range(ROUNDS)][1:]
        by_id = [await reload({"id": "cca0"}) for _ in range(ROUNDS)][1:]

    def median_ms(rounds, index) -> int:
        return round(statistics.median(r[index] for r in rounds) * 1000)

    row = {
        "blueprint": BLUEPRINT, "instances": N,
        "action_nodes_per_instance": action_nodes(BLUEPRINT),
        "setup_s": round(setup_s, 2),
        "objects_per_instance": round((obj1 - obj0) / N),
        "rss_mb_per_instance": round((rss1 - rss0) / N, 2),
        "reload_all_until_event_ms": median_ms(full, 0),
        "reload_all_gc_ms": median_ms(full, 2),
        "reload_all_runs_after_event_ms": median_ms(full, 1),
        "reload_one_by_id_until_event_ms": median_ms(by_id, 0),
    }
    RESULTS.mkdir(exist_ok=True)
    with (RESULTS / "cost.jsonl").open("a") as f:
        f.write(json.dumps(row) + "\n")
    print("\n" + json.dumps(row, indent=2))
