"""The whole loop, end to end: a test fails -> the graph triages it -> the fix -> the graph remembers.

    python demo/fix_loop.py            # scripted fix (deterministic, for recordings)
    python demo/fix_loop.py --claude   # Claude Code makes the fix from the graph's briefing

Runs on a scratch copy of examples/shopfront and of store/code_impact.rl:
the committed demo (and its deliberately failing test) is not touched.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
try:
    import pytest as _pytest  # noqa: F401  (the demo runs the shopfront tests with this interpreter)
    import relate as _relate  # noqa: F401
except ImportError as exc:
    sys.exit(f"missing {exc.name}: run with the project venv, e.g. .venv/Scripts/python demo/fix_loop.py "
             "(pip install -r requirements.txt)")
TEST = "tests/test_checkout.py::test_order_total_rounds_tax_once"
USE_CLAUDE = "--claude" in sys.argv

BUGGY = "    return sum((round_money(i.unit_price * i.qty * RATE) for i in items), Decimal(\"0\"))"
FIXED = ("    subtotal = sum((i.unit_price * i.qty for i in items), Decimal(\"0\"))\n"
         "    return round_money(subtotal * RATE)")


def step(n, title):
    print(f"\n\033[1;36m[{n}] {title}\033[0m" if sys.stdout.isatty() else f"\n[{n}] {title}")


def guard_cli(store, *args):
    out = subprocess.run([sys.executable, "-m", "relate_guard", "--json", "--store", str(store), *args],
                         cwd=ROOT, capture_output=True, text=True, check=True)
    return json.loads(out.stdout)


def pytest(repo, *tests):
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *tests],
                       cwd=repo, capture_output=True, text=True)
    return r.returncode == 0, r.stdout.strip().splitlines()[-1]


with tempfile.TemporaryDirectory() as tmp:
    repo, store = Path(tmp) / "shopfront", Path(tmp) / "code_impact.rl"
    shutil.copytree(ROOT / "examples" / "shopfront", repo, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copy(ROOT / "store" / "code_impact.rl", store)

    step(1, "A test fails")
    ok, summary = pytest(repo, TEST)
    print(f"  {TEST}\n  -> {summary}")
    assert not ok, "expected the demo test to fail before the fix"

    step(2, "Triage with the graph (no code read yet)")
    tri = guard_cli(store, "triage", TEST)
    top = tri["suspects"][0]
    print(f"  prime suspect : {top['commit']}  {top['message']}")
    for r in tri["ruled_out"]:
        print(f"  ruled out     : {r['commit']}  {r['message']}  (code the test never reaches)")
    known = next(i for i in tri["incidents"] if i.get("guarded_by_this_test"))
    print(f"  seen before   : {known['incident']} {known['title']}")
    print(f"     root cause : {known['root_cause']}")
    print(f"     known fix  : {known['resolution']}")

    step(3, "Guard before editing")
    rep = guard_cli(store, "guard", "shop/pricing/tax.py")["reports"][0]
    print(f"  shop/pricing/tax.py is {rep['level']} risk ({rep['score']}/100); "
          f"{len(rep['tests'])} tests reach it; review: {', '.join(rep['experts'])}")

    step(4, "Fix" + (" (Claude Code, from the briefing)" if USE_CLAUDE else " (the change the known fix prescribes)"))
    tax = repo / "shop" / "pricing" / "tax.py"
    if USE_CLAUDE:
        claude = shutil.which("claude")
        if not claude:
            sys.exit("claude CLI not found on PATH; run without --claude for the scripted fix")
        brief = (f"The test {TEST} fails. A change-impact graph triaged it:\n"
                 f"- prime suspect commit {top['commit']}: {top['message']} (touches shop/pricing/tax.py)\n"
                 f"- the same symptom happened before as {known['incident']}: {known['root_cause']} "
                 f"Fix then: {known['resolution']}\n"
                 "Edit shop/pricing/tax.py now to fix it. Keep the public function signatures. Do not edit tests.\n"
                 "You can only Read and Edit files here: you cannot run shell commands or tests, so do not try "
                 "and do not ask. This demo runs the tests the graph selected right after you finish.")
        # The briefing goes in on stdin: on Windows `claude` is an npm .cmd shim, and a multi-line
        # argument is cut at its first newline there, dropping every flag after it.
        r = subprocess.run([claude, "-p", "--allowedTools", "Read,Edit", "--permission-mode", "acceptEdits",
                            "--output-format", "json"],
                           input=brief, cwd=repo, capture_output=True, text=True, encoding="utf-8", timeout=600)
        try:
            out = json.loads(r.stdout)
        except json.JSONDecodeError:
            sys.exit(f"claude did not return a result (exit {r.returncode}): {(r.stderr or r.stdout).strip()[-300:]}")
        print("  " + " ".join(str(out.get("result", "")).split())[:300])
        denied = [d["tool_name"] for d in out.get("permission_denials", [])]
        print(f"  (cost ${out.get('total_cost_usd', 0):.2f}" + (f"; refused tools: {', '.join(denied)}" if denied else "") + ")")
    else:
        src = tax.read_text(encoding="utf-8")
        assert BUGGY in src, "tax.py no longer has the known bug"
        tax.write_text(src.replace(BUGGY, FIXED), encoding="utf-8")
        print("  compute_tax: round once on the order subtotal instead of per line item")

    step(5, "Re-run every test the graph says reaches the module")
    ok, summary = pytest(repo, *rep["tests"])
    print(f"  {len(rep['tests'])} tests -> {summary}")
    if not ok:
        sys.exit("fix did not hold; stopping before recording anything")

    step(6, "Record the incident so the graph remembers")
    rec = guard_cli(store, "record-incident", "--id", "INC-150", "--severity", "SEV2",
                    "--title", "Checkout total one cent short again after per-line tax rounding",
                    "--root-cause", "Commit e41c9d2 reintroduced per-line tax rounding (regression of INC-142).",
                    "--resolution", "Round tax once on the order subtotal in compute_tax.",
                    "--caused-by", top["commit"], "--module", "shop/pricing/tax.py", "--test", TEST,
                    "--history", str(repo / "history" / "incidents.json"))
    print(f"  {rec['recorded']['id']} written in one transaction ({rec['bookmark']})")

    step(7, "Next time, a vague symptom finds it")
    query = "order total a cent short, tax rounding"
    hits = guard_cli(store, "similar", query, "--k", "3")
    print(f'  "{query}"')
    for h in hits:
        print(f"  -> {h['incident']}  similarity {h['similarity']}  {h['title']}")
    incs = guard_cli(store, "incidents", "--test", TEST)
    print(f"  the test now guards {sum(1 for i in incs if i.get('guarded_by_this_test'))} incidents: "
          + ", ".join(i["incident"] for i in incs if i.get("guarded_by_this_test")))

print("\nscratch copy discarded; examples/shopfront and store/code_impact.rl are unchanged")
