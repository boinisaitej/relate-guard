# relate-guard

**Air-traffic control for coding agents: one local Relate file that lets every agent see what its change will hit, what already went wrong there, and which other agent is working in the same blast radius.**

Coding agents now work fast and in parallel, and they still misdiagnose failures and break each other's work. Text search and git conflicts cannot see multi-hop consequences. relate-guard keeps code, tests, commits, past incidents and **live agent sessions** in one single-file Relate graph, so every coding agent can:

1. **Prove** which recent changes can, and *cannot*, explain a failing test.
2. **Detect a returning incident:** a change touching code where a past incident happened.
3. **Be stopped before a risky edit**, with the blast radius it is about to cause.
4. **Coordinate with other agents:** two agents editing *different* files whose blast radii overlap are warned before they collide, using transactional claims in the shared graph.

![Triage subgraph for the failing test, rendered from the store with relate.viz](docs/triage-graph.png)

*The triage subgraph of a failing test: the call chain (purple), modules (orange), suspect commits (blue), and INC-142 linked to the test that was written for it. Interactive versions: [`demo/triage_test_order_total_rounds_tax_once.html`](demo/triage_test_order_total_rounds_tax_once.html) and [`demo/blast_radius_tax.html`](demo/blast_radius_tax.html) (download and open locally).*

## Demo video

[`demo/relate-guard-demo.mp4`](demo/relate-guard-demo.mp4). Every frame is rendered from real output of the commands, run against the committed stores. To regenerate it: `pip install -r demo/requirements.txt && python demo/make_video.py`.

## Use case

| Who | Pain | What the graph answers |
|---|---|---|
| A coding agent fixing a failing test | It blames the newest commit, which often is not the cause | Which recent commits **reach** the test (`Test -COVERS-> Function -CALLS*-> … <-DEFINES- Module -TOUCHED_BY-> Commit`), and which are **ruled out** because no path exists |
| A coding agent about to edit | It cannot see that the file sits under 2 endpoints, 5 tests and a SEV2 postmortem | The blast radius, past incidents, tests to run and reviewers, delivered **inside the agent loop** by a hook |
| Several agents in parallel worktrees | Git only flags edits to the *same lines*; `tax.py` and `discounts.py` merge cleanly and still break checkout | `DEPENDS_ON` chains and shared tests between the modules that live agents have claimed |
| The on-call engineer | "Didn't we fix this before?" | A vector index over incident text, then graph hops to the fix, the regression test, and anything that changed there since |

### What is new compared with existing tools

| Existing | What it does | What relate-guard adds |
|---|---|---|
| Sentry "suspect commits" | Ranks commits behind production errors | Also *rules commits out* through graph reachability, and works for tests before production |
| `git bisect` | Finds the bad commit by re-running tests | No re-runs: the answer comes from paths |
| CodeScene, git-history graphs | Hotspots, coupled files | Incidents, reverts and regression tests in the same graph as the call graph |
| Worktree conflict detectors | Flag overlapping symbols across worktrees | Blast-radius overlap (dependency chains and shared tests), claimed transactionally inside the agent's own hook |
| Test-impact tools (Nx/Bazel "affected", pytest-testmon) | Pick which tests to run | Plus incident history, reviewers, and a guardrail that runs before the edit |

## How it uses Relate

- **Mode: single file.** `store/code_impact.rl` (demo codebase, 112 KB) and `store/requests.rl` (the real [psf/requests](https://github.com/psf/requests) history, 3.4 MB), opened in-process through the `relate-db` Python package.
- **Why this mode:**
  - **It is shared state between agents.** Parallel Claude Code sessions in separate git worktrees point `RELATE_GUARD_STORE` at the same `.rl` file. Relate's single-writer lock plus one transaction per claim serializes them: `python demo/race.py` starts 8 agent processes at the same moment, and exactly one claims cleanly while each later one sees every earlier claim (8 consecutive Relate commits, one per agent).
  - **It is a build artifact of the repo.** One file is committed, diffed in CI and cloned with the code, so judges get it with `git clone` and nothing to start.
  - **It is embedded.** The hook opens the store, runs the risk and collision queries, writes the claim, commits and closes, in under a second, with no server, port or daemon.
  - **It is safe for agents.** Analysis commands open the file with `read_only=True`, so Relate rejects writes. Writes go through `graph.transact()`, which runs one unit of work as one transaction. Under lock contention the *whole* unit is retried, never half of it. `seed` loads the graph in one transaction. `record-incident` rolls back if any reference is unknown.
- **What the graph models:**

```mermaid
graph LR
  Module -- DEPENDS_ON --> Module
  Module -- DEFINES --> Function
  Function -- CALLS --> Function
  Module -- EXPOSES --> Endpoint
  Endpoint -- HANDLED_BY --> Function
  Test -- COVERS --> Function
  Module -- TOUCHED_BY --> Commit
  Commit -- AUTHORED_BY --> Person
  Incident -- CAUSED_BY --> Commit
  Incident -- RESOLVED_BY --> Commit
  Incident -- AFFECTED --> Module
  Incident -- IMPACTED --> Endpoint
  Incident -- REGRESSION_TEST --> Test
  AgentSession -- CLAIMS --> Module
```

| Store | Nodes | Relationships | Source |
|---|---|---|---|
| `store/code_impact.rl` | 90 (16 modules, 32 functions, 6 endpoints, 11 tests, 15 commits, 4 incidents) | 213 | `examples/shopfront`, a small app with one planted regression and a scripted history |
| `store/requests.rl` | 6,103 (22 modules, 237 functions, 347 tests, 4,696 commits, 776 people, **24 real incidents**) | 8,237 | The real psf/requests repository, at pinned commit `76dfda3d` |

| Input | Becomes |
|---|---|
| Python source, parsed with `ast`: imports (except `if TYPE_CHECKING:`), calls through `self`, through locals typed by constructors (`with Session() as s`) and through package re-exports, `@route`/`@app.get` decorators, `test_*` | `Module`, `Function`, `Endpoint`, `Test`, `DEPENDS_ON`, `CALLS`, `HANDLED_BY`, `COVERS` |
| `git log --numstat`, following file moves (`requests/` → `src/requests/`) | `Commit`, `Person`, `TOUCHED_BY {added, deleted}` |
| **Incidents mined from git:** every revert (the reverted commit `CAUSED_BY`, the revert `RESOLVED_BY`), and every "fix regression" commit, whose diff names its `REGRESSION_TEST`s | `Incident {refs: GitHub links}` |
| Postmortems (`history/incidents.json`) and `record-incident` | `Incident` |
| Claude Code hooks (`UserPromptSubmit`, `PreToolUse`, `SessionEnd`) | `AgentSession -CLAIMS-> Module` |

Relate features used:
- **Graph queries:** variable-length and `shortestPath` traversals, `CALL {}` subqueries, `COUNT {}` / `EXISTS {}`, `UNWIND` batch writes, `MERGE`, uniqueness constraints, `datetime()` / `duration()`.
- **Vector search:** a **vector index** queried with `SEARCH … VECTOR INDEX … SCORE AS` and combined with graph expansion in the same query ([`similar_incidents.cypher`](queries/similar_incidents.cypher)).
- **Storage and access:** read-only connections, explicit transactions with rollback and commit bookmarks, and multi-process write serialization.
- **Visualization:** `relate.viz` with neo4j-viz.

Embeddings come from a deterministic hashed n-gram embedder ([`relate_guard/embed.py`](relate_guard/embed.py)): offline, with no model download, and the same vectors on every machine.

## Setup and run

Prerequisites: Python 3.10+ and git.

```bash
git clone <this repo> && cd <repo>
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt      # relate-db (the embedded Relate engine) + neo4j-viz

python -m relate_guard stats         # the committed store, ready to query
```

### Tour on the demo codebase

```bash
python -m pytest examples/shopfront -q                          # 1 failed: 7.20 != 7.21

python -m relate_guard triage test_order_total_rounds_tax_once  # suspects, ruled-out commits, incidents
python -m relate_guard blast-radius shop/pricing/tax.py         # dependents, endpoint call chains, tests
python -m relate_guard guard shop/db.py inventory.py notifications.py   # HIGH / MEDIUM / LOW
python -m relate_guard similar "checkout total is one cent lower than the invoice"
python -m relate_guard hotspots
python -m relate_guard viz test test_order_total_rounds_tax_once      # interactive HTML
```

The tour shows these results on the demo codebase:
- `triage` ranks `e41c9d2` (tax rounding, 2 days old) first.
- `triage` **rules out** `b7a1f03`, the newest commit, because no path connects payments code to the failing test.
- `triage` shows that the failing test was written for INC-142 and how INC-142 was fixed.
- `similar` adds that INC-142's module was changed again 2 days ago.

The whole loop in one command, on a scratch copy (the committed demo stays broken on purpose):

```bash
python demo/fix_loop.py            # test fails -> triage -> guard -> fix -> 5 tests pass -> INC-150 recorded -> found by symptom
python demo/fix_loop.py --claude   # same, but Claude Code writes the fix from the graph's briefing
```

### Multi-agent coordination

```bash
python demo/race.py                  # 8 concurrent agent processes -> exactly 1 clean claim

# Simulate three agents (any tool can claim, not only Claude Code):
python -m relate_guard agents claim shop/pricing/tax.py      --session a --agent fix-rounding --task "Fix the one-cent bug"
python -m relate_guard agents claim shop/pricing/discounts.py --session b --agent promo-codes  --task "BLACKFRIDAY30"
#   -> COLLISION [DEPENDENCY] discounts.py -> tax.py, 4 tests both edits can break
python -m relate_guard agents claim shop/auth/tokens.py      --session c --agent auth          # -> clear
python -m relate_guard agents                                 # live sessions, claims, collisions
python -m relate_guard viz agents                             # who claims what, and why it collides
python -m relate_guard agents clear                           # remove sessions before committing the store
```

`agents claim --fail-on-collision` exits 4, so it can gate a CI job or a script.

### On a real repository (psf/requests)

```bash
python -m relate_guard --store store/requests.rl hotspots
python -m relate_guard --store store/requests.rl guard src/requests/sessions.py
#   [MEDIUM] 5 real reverts on this module, 166 tests reach it, reviewers from real history
python -m relate_guard --store store/requests.rl similar "proxy url without a scheme breaks requests" --days 365
#   REVERT-840540b  Reverted: Proxy urls should have explicit schemes.  (+ GitHub links)

python -m relate_guard --store store/requests.rl backtest
#   replays 1,982 real commits; would the guard have flagged the 22 that were later reverted?

sh scripts/index_requests.sh                                  # rebuild it: clone at 76dfda3d, mine, seed
python -m relate_guard --store store/myrepo.rl seed --repo ../myrepo --git --max-commits 5000   # your repo
```

Add `--json` to any command for agent-friendly output. `guard --fail-on HIGH` exits 3.

### Matching symptoms by meaning, not words

`similar` uses an offline hashed n-gram embedder by default, so the committed stores rebuild identically on any machine.
For symptom reports in users' own words, seed with a small neural model instead (BAAI/bge-small-en-v1.5, 384 dims,
ONNX on CPU through `fastembed`, no PyTorch, about 70 MB downloaded once into `.cache/`):

```bash
pip install fastembed
python -m relate_guard --store store/neural.rl seed --embedder bge-small
python -m relate_guard --store store/neural.rl similar "customer paid a penny less than the bill said"
python demo/eval_similarity.py      # 12 symptoms that share no key words with their incident
```

| Embedder | Paraphrased symptoms matched (top 1) |
|---|---|
| hash (default, offline) | 4 / 12 (random guessing: about 3) |
| **bge-small** | **10 / 12** |

The store records its embedder (`Snapshot.embedder`, shown by `stats`), and `similar` and `record-incident` always use
the one the store was built with, so vectors of different models never mix in one index.

### Does the score work? A backtest on real history

`backtest` replays every commit in `store/requests.rl` that touched library code. It scores each one with only
what was known **before** that commit: incidents opened earlier and churn in the previous 30 days. Then it checks
the 22 commits that the project later reverted.

| Ranking by | AUC | Reverts caught in the riskiest 10% | in the riskiest 20% |
|---|---|---|---|
| **guard score** | **0.69** | **17%** | **38%** |
| past incidents only (one graph signal) | 0.70 | 25% | 32% |
| commit size (baseline) | 0.59 | 9% | 23% |
| random | 0.50 | 10% | 20% |

Reviewing the riskiest fifth of commits catches about twice as many of the later reverts as reviewing at random.
Most of the signal comes from the incident history in the graph. The MEDIUM threshold is not selective on this
repository: 89% of its commits touch a core module and reach MEDIUM or above, so rank by score rather than by level.
With 22 positives these numbers are indicative, not statistically significant, and results hold at 7- and 90-day windows
(AUC 0.71 and 0.68).

### With Claude Code

Open this folder in Claude Code with the venv active. Four pieces are already wired:

1. **`.claude/settings.json` hooks:**
   - `UserPromptSubmit` registers the session and its task.
   - `PreToolUse` on `Edit|Write|MultiEdit` claims the module and checks for collisions and risk, all in one transaction. The **first** edit to a MEDIUM/HIGH-risk module, or an edit that creates a **new** collision with another live agent, is denied once with a briefing built from the graph. Claude reads it, adapts and re-issues the edit, which is then allowed.
   - `SessionEnd` releases the claims.
2. **`.claude/skills/relate-guard/SKILL.md`** teaches Claude when to use `triage`, `guard`, `similar`, `agents` and `record-incident`.
3. **`CLAUDE.md`** points the agent at the graph.
4. **Parallel agents:** run each in its own worktree with `RELATE_GUARD_STORE=/abs/path/to/store/code_impact.rl` (one shared file) and `RELATE_GUARD_AGENT=<name>`.

Try two sessions: *"A test in examples/shopfront is failing. Find out why and fix it."* and *"Add a BLACKFRIDAY30 promo code."*

Hook settings: `RELATE_GUARD_HOOK_MODE=ask` asks the human instead of denying, and `off` disables the hook.

Optionally, expose the store to Claude Code as a read-only MCP server with the Relate CLI. This is untested here; the project itself runs through the Python package:

```bash
claude mcp add relate -- relate serve --mcp stdio --database store/code_impact.rl --read-only
```

## Where the data lives

| Path | What |
|---|---|
| `store/code_impact.rl` | **Persistent Relate store** for the demo codebase (single file, committed) |
| `store/requests.rl` | **Persistent Relate store** for the real psf/requests history (single file, committed) |
| `queries/*.cypher` | Named, documented queries, the single source of truth for the CLI (`python -m relate_guard queries`) |
| `relate_guard/ingest.py` | Repeatable seed: AST scan, git history and moves, incidents mined from reverts and regression fixes |
| `relate_guard/coord.py`, `queries/collisions.cypher` | Multi-agent claims and blast-radius collisions |
| `relate_guard/hook.py`, `scripts/guard-hook.sh` | Claude Code hooks |
| `relate_guard/graph.py` | Connections, lock-aware retries, `transact()` |
| `relate_guard/embed.py`, `queries/similar_incidents.cypher` | Offline embeddings and hybrid vector + graph incident search |
| `relate_guard/risk.py` | The transparent 0–100 risk score |
| `relate_guard/viz.py`, `demo/*.html`, `docs/` | Graph views |
| `examples/shopfront/` | Demo codebase, its history and postmortems |
| `demo/race.py`, `demo/fix_loop.py`, `demo/make_video.py` | Concurrency demo, end-to-end fix loop, video renderer |
| `relate_guard/backtest.py` | Point-in-time replay of the risk score against real reverts |
| `relate_guard/embed.py`, `demo/eval_similarity.py` | Offline and neural incident embedders, and the paraphrase benchmark |
| `tests/test_relate_guard.py` | 25 end-to-end tests: answers, transactions, concurrent claims, hooks, real-world scanner cases, git mining, backtest, fix loop, error messages, embedders (the neural one is skipped without `fastembed`) |

## How the scores work

`guard.cypher` gathers the features, and `relate_guard/risk.py` turns them into points:

| Feature | Points |
|---|---|
| Transitive dependent modules | 3 each, max 15 |
| Endpoints whose call chain reaches the module | 6 each, max 24 |
| Past incidents on the module | 12 each, max 24 |
| Commits in the lookback window | 3 each, max 9 |
| Share of functions no test reaches | up to 18 |
| No test reaches the module at all | +10 |

The levels are **HIGH** (50 or more), **MEDIUM** (25 or more) and **LOW**. Suspects are ranked by `100/(1+days_ago) + 30/hops + 15·incidents_on_module`.

Collisions are typed:
- **`SAME_MODULE`:** both agents claim the same module.
- **`DEPENDENCY`:** a `DEPENDS_ON` chain runs between the two modules.
- **`SHARED_TESTS`:** the two edits can break the same tests.

## Limitations

- **The call graph is static.** It covers Python imports, direct calls, `self` calls, constructor-typed locals and re-exports. Dynamic dispatch is not resolved, so "functions no test reaches" means no *statically resolved* path.
- **The default incident similarity is lexical** (hashed n-grams, offline and reproducible). It gets 4 of 12 paraphrased symptoms right; seed with `--embedder bge-small` for meaning-based matching (10 of 12). Both committed stores use the default.
- **Git-mined incidents are reverts and commits labelled as regression fixes.** A regression test is linked only when the fix commit's diff adds or changes that test.
- **The backtest takes code structure from today's snapshot.** Incidents and churn are point-in-time; dependents and test reach are not.
- **The demo codebase's history is scripted, so its answers are deterministic.** `store/requests.rl` is the real-history counterpart.
