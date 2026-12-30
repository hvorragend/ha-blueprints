# CCA in a real Home Assistant

The tests in `tests/` render single templates and walk the YAML tree. They cannot tell
whether a *restructured* blueprint still behaves the same, and they cannot tell what the
blueprint costs Home Assistant. This harness can. It starts a real Home Assistant core
(`pytest-homeassistant-custom-component`), creates CCA instances from a blueprint file and

1. **compares two blueprint versions** on simulated households: every cover call, every
   helper write (timestamps included), every logbook line and the result of every
   automation run must be identical,
2. **measures cost**: size of the action tree, set-up time and memory per instance, the
   time `automation.reload` blocks the event loop,
3. **dumps real traces** in the layout of the "Download trace" button, as input for
   `docs/trace-analyzer` and `docs/trace-compare`.

It is not part of `pytest tests/` (`pyproject.toml` limits collection to `tests/`) and
needs its own environment.

Use it before merging anything that changes the *shape* of the blueprint rather than a
single decision: moving steps between anchors, the transition epilogue, the dispatch
`choose:`, global conditions, trigger definitions. The first version of the #717
restructuring passed every static test and still wrote the helper on paths that used to
be silent - 5 of 9 simulated households differed.

## Set-up

Python 3.14 is required by the pinned Home Assistant release.

```bash
cd tools/ha-harness
uv venv --python 3.14 .venv
uv pip install --python .venv/bin/python -r requirements.txt
uv pip install --python .venv/bin/python -r requirements.txt \
  -c .venv/lib/python3.14/site-packages/homeassistant/package_constraints.txt
```

The second install is not optional. `requirements.txt` pins only the plugin, so the first
one resolves Home Assistant's own dependencies to their newest releases. The second
brings them back to the versions that Home Assistant release was built against; the
constraints file ships inside the `homeassistant` package and only exists after the first
install. Without it every test fails during set-up - seen with `habluetooth` 10, where a
fixture of the plugin patches a function that no longer exists
(`AttributeError: ... 'habluetooth.util' ... does not have the attribute 'recover_adapter'`).

A newer Home Assistant needs the plugin release that was built for it. Check that the two
fit before bumping the pin: the plugin patches core internals and breaks on a mismatch.

## Blueprint specs

Every command takes blueprint *specs*:

| Spec | Meaning |
|---|---|
| `worktree` | the blueprint file as it is on disk |
| `origin/main`, `HEAD~1`, a tag, a commit | the blueprint as of that commit (cached in `.cache/`) |
| `some/file.yaml` | that file |

## Compare two versions

```bash
CCA_BPS=origin/main,worktree CCA_SEEDS=$(seq -s, 1 60),$(seq -s, 1001 1030) CCA_RNG=stateless \
  .venv/bin/python -m pytest test_behaviour.py -n 4
.venv/bin/python compare.py origin/main worktree
```

`compare.py` prints one line per household and exits with 1 when one differs; `-v` lists
every result line that was reached and how often. About 12 minutes for the 91 households
above on four cores.

- `scenarios.py` is one scripted day with every feature switched on. It contains a hand
  move one minute after the morning opening: the random households practically never
  move the cover right after a CCA drive, so without it no comparison reaches the
  counter-move detection inside the drive settle window (Bug Pattern BE).
- `fuzz.py` builds random households from a seed: the inputs are sampled from the input
  selectors of the first blueprint in `CCA_BPS` (both versions get the same inputs), the
  timeline mixes sensor toggles, manual movements, reloads, the automation being switched
  off and on, unavailable covers and sensors, and manual triggers. Seeds from 1000 on are
  a shading stress profile with fast sun/cloud changes and short waiting times.
- `CCA_RNG=stateless` replaces `random.choice` (behind Jinja's `random` filter) with a
  fixed pick. Without it the comparison is only valid while both versions draw the same
  *number* of random values per run - a structure change usually breaks that, and the
  drive delays then differ for no real reason.
- `CCA_RELOAD` decides what a reload in the timeline is. Unset: another automation was
  saved, the simulated one is unchanged and Home Assistant keeps it running. `save_id`:
  the simulated instance itself is saved in the UI and created anew. `save`: the same
  through a YAML edit. Run the comparison once without and once with `save_id` whenever
  the change touches the reload event or the recovery gate.
- `--ignore-reload-runs` leaves out the runs of a reload event that had nothing to do,
  however a version ended them. Needed to compare a version from before CCA 2026.12.22
  (the run ends at a `stop:`) with a later one (the global trigger gate drops it).

A difference is not automatically a bug in the new version - but it is never noise.
Explain every one before merging.

## Measure cost

```bash
CCA_BP=origin/main CCA_N=20 .venv/bin/python -m pytest test_cost.py -s
CCA_BP=worktree    CCA_N=20 .venv/bin/python -m pytest test_cost.py -s
```

One row per call, appended to `results/cost.jsonl`. Real clock: run it on an idle machine,
one process per blueprint. The absolute numbers depend on the machine; the ratio between
two versions carries over. Reference from the #717 work (x86 container, 20 instances,
Home Assistant 2026.10.4):

| | 2026.10.23 | 2026.12.22 |
|---|---|---|
| Action nodes per instance | 27,402 | 4,096 |
| RAM per instance | 12.4 MB | 2.5 MB |
| Set-up of 20 instances | 6.7 s | 1.5 s |
| Reload of all, until the reloaded event | 6.8 s | 0.9 s |
| of which garbage collection | 3.8 s | 0.4 s |
| Runs started by the reloaded event | 0.7 s | 0.2 s |
| Reload of one automation by id | 6.8 s | 0.9 s |

What the reload rows mean: Home Assistant validates the config of *every* automation on
every reload, in one stretch without yielding to the event loop - also when only one
automation is reloaded by id, which is what the automation editor does on every save.

## Dump traces

```bash
CCA_BP=worktree .venv/bin/python -m pytest test_traces.py -s            # the scripted day
CCA_BP=worktree CCA_SEED=7 .venv/bin/python -m pytest test_traces.py -s # a random household
```

Writes `results/traces/<blueprint>/NNN.json`. Load them into the trace tools after any
change to the step layout: both tools resolve branches and outcomes from trace paths.

## How it works

- Time is frozen and advances in steps of 20 seconds (`TICK_SECONDS` in `sim.py`); events
  and the environment are still set once per simulated minute. The step must stay well
  below a minute. The blueprint waits 1-2 s after a cover command before it writes the
  helper, and the manual-detection triggers fire 60 s after the last position change.
  Home Assistant renders an automation's variables when the trigger fires, not when a
  queued run starts - with one step per minute both landed in the same step, the trigger
  read the helper from before the write, and CCA's own movement was recorded as a manual
  change (20 of 21 detections in the scripted day). Outputs recorded with the one-minute
  step are not comparable with later ones. `World.settle()` runs the event loop
  until nothing is runnable; the stock `hass.async_block_till_done()` would wait forever
  for a run parked in a `delay:`.
- The cover is a stand-in service that records every call and moves the entity like a
  real one, including the `unavailable` state.
- A run is recorded through the trace Home Assistant stores for it: trigger id, state,
  `script_execution`, and the result line (the `stop:` message, else the leaf's
  `run_result`).

## Limits

One cover per instance, no Home Assistant restart, no calendar, no weather forecast
service. Result lines the households have never reached: the calendar stop, the three
configuration-error stops, the stale-pending cleanups of the shading end. The harness
complements the static tests, it does not replace a single one of them.

`async_fire_time_changed` patches two functions per due timer, so CPU time per simulated
minute is dominated by the harness. Never read it as an absolute; `test_cost.py` runs on
the real clock for that reason.
