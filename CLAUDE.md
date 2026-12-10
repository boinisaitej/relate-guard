# Agent notes

- The change-impact graph lives in `store/code_impact.rl` (Relate, single-file mode). Use the
  `relate-guard` skill: `python -m relate_guard triage <test>` when a test fails,
  `python -m relate_guard guard <file>` before editing.
- `examples/shopfront` is the demo codebase. One test fails on purpose
  (`test_order_total_rounds_tax_once`); triage it with the graph before reading code.
- Symptom text instead of a test: `python -m relate_guard similar "<text>"`. After a fix, offer to
  `record-incident` so the graph remembers it.
- After changing anything under `examples/shopfront`, re-run `python -m relate_guard seed` and commit the store.
- Tool tests: `python -m pytest` (configured to run `tests/` only).
- Parallel agents: give each its own worktree, the same `RELATE_GUARD_STORE` (absolute path to one
  shared `.rl` file) and a `RELATE_GUARD_AGENT` name. `python -m relate_guard agents` shows live claims.
- The hooks write `AgentSession` nodes into the store. Run `python -m relate_guard agents clear` (or
  `seed`) before committing `store/code_impact.rl`.
- `store/requests.rl` is the same tool on the real psf/requests history (`--store store/requests.rl`).
