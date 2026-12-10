---
name: relate-guard
description: Change-impact, failure triage and multi-agent coordination over the project's Relate graph (store/code_impact.rl). Use BEFORE editing a module (blast radius, risk, tests, other agents working nearby), WHEN a test fails (which recent commits reach it, which are ruled out, how similar incidents were fixed), and when several agents work in parallel.
---

# relate-guard

The repository ships a single-file Relate graph, `store/code_impact.rl`, that connects
`Module`, `Function`, `Endpoint`, `Test`, `Commit`, `Person` and `Incident` nodes.
Query it instead of grepping: grep finds text, the graph finds multi-hop consequences.

Run commands from the repo root with the venv python (`.venv/Scripts/python.exe` on
Windows, `.venv/bin/python` elsewhere). Add `--json` for structured output.

## A test is failing

```
python -m relate_guard triage <test id or name> --json
```

Read, in order: `suspects` (commits that touch code the test reaches, ranked),
`ruled_out` (recent commits that provably cannot reach the test: do not chase them),
`incidents` (how the same symptom was fixed before; `guarded_by_this_test: true` means
the test is a regression test for that incident). Inspect the top suspect with
`git show <sha>` if git history exists, otherwise read the module it names.

## You have a symptom (error text, bug report), not a test

```
python -m relate_guard similar "<symptom text>" --json
```

A vector index over incident text finds the closest past incidents, and graph hops add
their fix, the tests guarding them, and `recent_changes_on_affected_modules`. A
recent change listed there means a known incident may be regressing: start with that commit.

## Before editing a module

```
python -m relate_guard guard <path> --json
python -m relate_guard blast-radius <path> --json
```

If the level is MEDIUM or HIGH: run every test in `tests` before and after the
change, read every incident in `incidents`, and keep public signatures used by the
listed dependents. The PreToolUse hook (`.claude/settings.json`) enforces this: the
first edit to a risky module in a session is denied with this briefing; re-issue the
edit once you have accounted for it.

## After the fix: record it

```
python -m relate_guard record-incident --id INC-<n> --severity SEV2 --title "..."   --root-cause "..." --resolution "..." --caused-by <sha> --module <path> --test <test id>
```

This writes in one transaction: unknown references roll everything back. It also appends
to the fixture's `history/incidents.json` so a re-seed keeps it. Only record an incident
when the user asks or agrees, because it changes the committed store.

## Working alongside other agents

The hooks claim every module you edit as an `AgentSession -CLAIMS-> Module` in the shared
graph. If another live agent claims a module whose blast radius overlaps yours, your first
edit is denied with the collision: `SAME_MODULE`, `DEPENDENCY` (a DEPENDS_ON chain between
the two modules) or `SHARED_TESTS`. Then:

```
python -m relate_guard agents --json        # every live session, its task, claims and collisions
```

Keep the signatures the other agent depends on stable, run the shared tests listed in the
collision, and mention the overlap in your summary. Do not silently edit the other agent's module.

## Exploring

```
python -m relate_guard queries                 # named queries in queries/*.cypher
python -m relate_guard query hotspots -p days=30
python -m relate_guard query "MATCH (i:Incident)-[:CAUSED_BY]->(c:Commit) RETURN i.id, c.message"
```

`python -m relate_guard viz test <test>` / `viz module <path>` write interactive HTML graphs.

All analysis opens the store read-only. Only `seed` writes, and it rebuilds the
file from scratch: `python -m relate_guard seed` (fixture) or
`python -m relate_guard seed --repo <path> --git` (any Python repo with git history).

The general Relate skill (`relate skill install --agent claude-code`) covers Cypher
syntax and the `relate` CLI; every file in `queries/` runs unchanged with
`relate -d store/code_impact.rl --read-only`.
