"""Compare what two blueprint versions did in the same households.

    python compare.py origin/main worktree [--ignore-reload-runs] [-v]

Reads the outputs of test_behaviour.py from results/<CCA_OUT>/. Exit code 1 when a
household differs.

--ignore-reload-runs  leave out the runs of an automation_reloaded event that had nothing
                      to do, in whichever way a version ended them (a stop: before the
                      dispatch, or - since CCA 2026.11.28 - the global trigger gate).
-v                    list every result line that was reached, with its count.
"""
import collections
import json
import os
import sys

from cca import RESULTS, label

args = [a for a in sys.argv[1:] if not a.startswith("-")]
flags = {a for a in sys.argv[1:] if a.startswith("-")}
if len(args) != 2:
    sys.exit(__doc__)
a, b = (label(spec) for spec in args)
folder = RESULTS / os.environ.get("CCA_OUT", "behaviour")
names = sorted({p.name.split("__")[0] for p in folder.glob("*.json")})
if not names:
    sys.exit(f"no outputs in {folder} - run test_behaviour.py first")


def idle_reload(run) -> bool:
    return run[1] == "t_automation_reloaded" and (
        run[3] == "failed_conditions" or (run[4] or "").startswith("Reload event ignored"))


total_runs = 0
outcomes = collections.Counter()
bad = 0
for name in names:
    fa, fb = folder / f"{name}__{a}.json", folder / f"{name}__{b}.json"
    if not (fa.exists() and fb.exists()):
        print(f"{name}: missing output")
        bad += 1
        continue
    ra, rb = json.loads(fa.read_text()), json.loads(fb.read_text())
    ta, tb = ra["transcript"], rb["transcript"]
    runs_a, runs_b = ([r[:5] for r in side["runs"]] for side in (ra, rb))
    if "--ignore-reload-runs" in flags:
        runs_a = [r for r in runs_a if not idle_reload(r)]
        runs_b = [r for r in runs_b if not idle_reload(r)]
    same_t, same_r = ta == tb, runs_a == runs_b
    errors = sum(1 for r in ra["runs"] + rb["runs"] if r[5])
    kinds = collections.Counter(row[1] for row in ta)
    total_runs += len(runs_a)
    outcomes.update(r[4] for r in runs_a)
    print(f"{name:20s} runs {len(runs_a):4d} | cover calls {kinds.get('cover', 0):3d} | "
          f"helper writes {kinds.get('helper', 0):3d} | log lines {kinds.get('log', 0):4d} | "
          f"transcript {'identical' if same_t else 'DIFFERENT'} | runs {'identical' if same_r else 'DIFFERENT'} | "
          f"run errors {errors}")
    if not same_t:
        for i, (x, y) in enumerate(zip(ta, tb)):
            if x != y:
                print(f"   first transcript difference at entry {i}\n      {a}: {str(x)[:300]}\n      {b}: {str(y)[:300]}")
                break
        else:
            print(f"   transcripts differ in length: {len(ta)} / {len(tb)}")
    if not same_r:
        shown = 0
        for i, (x, y) in enumerate(zip(runs_a, runs_b)):
            if x != y and shown < 6:
                print(f"   run {i} differs\n      {a}: {x}\n      {b}: {y}")
                shown += 1
        if len(runs_a) != len(runs_b):
            print(f"   run counts differ: {len(runs_a)} / {len(runs_b)}")
    bad += not (same_t and same_r)

print(f"\nhouseholds {len(names)} | runs compared {total_runs} | distinct result lines {len(outcomes)} | "
      f"differing households {bad}")
if "-v" in flags:
    for line, count in sorted(outcomes.items(), key=lambda kv: -kv[1]):
        print(f"  {count:5d}x {line}")
sys.exit(1 if bad else 0)
