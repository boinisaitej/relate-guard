"""Eight agents claim the same module at the same moment, as eight separate processes.

Relate's single-writer file lock + one transaction per claim serializes them:
exactly one claims cleanly, every later one sees all earlier claims.
Runs on a scratch copy of the store; the committed store is not touched.

    python demo/race.py [N]
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
N = int(sys.argv[1]) if len(sys.argv) > 1 else 8

with tempfile.TemporaryDirectory() as tmp:
    store = Path(tmp) / "race.rl"
    shutil.copy(ROOT / "store" / "code_impact.rl", store)
    procs = [subprocess.Popen([sys.executable, "-m", "relate_guard", "--json", "--store", str(store), "agents", "claim",
                               "shop/pricing/tax.py", "--session", f"agent-{i}", "--agent", f"agent-{i}"],
                              cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              env={**os.environ, "RELATE_GUARD_LOCK_WAIT_S": "120"})
             for i in range(1, N + 1)]
    print(f"{N} agents started at the same moment, all claiming shop/pricing/tax.py ...\n")
    results = []
    for i, p in enumerate(procs, 1):
        stdout, stderr = p.communicate(timeout=300)
        if p.returncode != 0:
            sys.exit(f"agent-{i} failed: {stderr.strip().splitlines()[-1] if stderr.strip() else p.returncode}")
        out = json.loads(stdout)
        results.append((out["bookmark"], f"agent-{i}", len(out["claims"][0]["collisions"])))
    for bookmark, agent, seen in sorted(results, key=lambda r: int(r[0].split(":")[1])):
        verdict = "clear: first claim" if seen == 0 else f"COLLISION: sees {seen} earlier claim(s)"
        print(f"  commit {bookmark:<11} {agent:<9} {verdict}")
    clean = sum(1 for r in results if r[2] == 0)
    print(f"\nclean claims: {clean} of {N}  ->  {'serialized, no lost update' if clean == 1 else 'RACE!'}")
