"""Coordination between parallel coding agents through one shared Relate file.

Every agent session (a Claude Code session, a Cursor agent, a CI job...) is an
`AgentSession` node. Before it edits a module it *claims* it:

    (:AgentSession {id, agent, task, status, started, last_seen})-[:CLAIMS {first_at, last_at, attempts, warned}]->(:Module)

`claim()` runs "check collisions, then claim" in ONE write transaction. A
single-file Relate store admits one writer at a time, so two agents can never
both see "no collision" and both claim: the second one waits for the lock
(see graph.connect) and then sees the first one's claim.

A collision is not a textual conflict (git catches those). It is two agents
editing modules whose blast radii overlap: the same module, a DEPENDS_ON chain
between the two, or tests that both edits can break (queries/collisions.cypher).
"""
from __future__ import annotations

import os
from pathlib import Path

from relate_guard import graph

TTL_MINUTES = int(os.environ.get("RELATE_GUARD_CLAIM_TTL_MIN", "120"))


def agent_name(event: dict) -> str:
    """A readable name: $RELATE_GUARD_AGENT, else the worktree folder, else the session id."""
    if os.environ.get("RELATE_GUARD_AGENT"):
        return os.environ["RELATE_GUARD_AGENT"]
    cwd = event.get("cwd")
    if cwd:
        return Path(cwd).name
    return str(event.get("session_id", "agent"))[:8]


def touch_session(db, session: str, agent: str, task: str | None = None):
    db.execute("""
        MERGE (s:AgentSession {id: $session})
        ON CREATE SET s.started = datetime(), s.agent = $agent, s.task = coalesce($task, '')
        SET s.last_seen = datetime(), s.status = 'active',
            s.task = CASE WHEN $task IS NULL OR $task = '' THEN s.task ELSE $task END""",
               {"session": session, "agent": agent, "task": task})


def collisions(db, session: str, path: str) -> list[dict]:
    return graph.run_named(db, "collisions", {"session": session, "path": path, "ttl_minutes": TTL_MINUTES})


def claim(db, session: str, agent: str, path: str, task: str | None = None) -> dict:
    """Check and claim atomically. Returns {first_claim, collisions, new_collisions}.

    `new_collisions` are those this session has not been warned about yet for this
    module (tracked on the CLAIMS relationship), so an agent is told once, not on
    every keystroke. The caller must run this inside a transaction and commit."""
    touch_session(db, session, agent, task)
    prev = graph.rows(db, """MATCH (:AgentSession {id: $session})-[c:CLAIMS]->(:Module {path: $path})
                              RETURN c.warned AS warned""", {"session": session, "path": path})
    warned = set(prev[0]["warned"] or []) if prev else set()
    found = collisions(db, session, path)
    new = [c for c in found if f"{c['session']}|{c['their_module']}" not in warned]
    warned |= {f"{c['session']}|{c['their_module']}" for c in found}
    db.execute("""
        MATCH (s:AgentSession {id: $session}), (m:Module {path: $path})
        MERGE (s)-[c:CLAIMS]->(m)
        ON CREATE SET c.first_at = datetime(), c.attempts = 0
        SET c.last_at = datetime(), c.attempts = c.attempts + 1, c.warned = $warned""",
               {"session": session, "path": path, "warned": sorted(warned)})
    return {"first_claim": not prev, "collisions": found, "new_collisions": new}


def release(db, session: str) -> int:
    rows = graph.rows(db, """MATCH (s:AgentSession {id: $session}) SET s.status = 'done', s.ended = datetime()
                              WITH s OPTIONAL MATCH (s)-[c:CLAIMS]->() RETURN count(c) AS n""", {"session": session})
    return rows[0]["n"] if rows else 0


def clear(db) -> int:
    rows = graph.rows(db, "MATCH (s:AgentSession) DETACH DELETE s RETURN count(*) AS n")
    return rows[0]["n"] if rows else 0


def status(db) -> list[dict]:
    """Active sessions, their claims, and every live collision between them."""
    sessions = graph.rows(db, """
        MATCH (s:AgentSession {status: 'active'})
        WHERE s.last_seen >= datetime() - duration({minutes: $ttl})
        OPTIONAL MATCH (s)-[c:CLAIMS]->(m:Module)
        WITH s, m, c ORDER BY m.path
        RETURN s.id AS session, s.agent AS agent, s.task AS task, toString(s.last_seen) AS last_seen,
               collect(m.path) AS claims
        ORDER BY agent""", {"ttl": TTL_MINUTES})
    for s in sessions:
        s["collisions"] = [{**c, "my_module": m} for m in s["claims"] for c in collisions(db, s["session"], m)]
    return sessions


def describe(c: dict, my_module: str) -> str:
    who = f"agent '{c['agent']}'" + (f" (task: {c['task'][:80]})" if c.get("task") else "")
    if c["kind"] == "SAME_MODULE":
        what = f"is editing the SAME module {my_module}"
    elif c["kind"] == "DEPENDENCY":
        what = f"is editing {c['their_module']}; dependency chain: {' -> '.join(c['dependency_path'])}"
    else:
        what = f"is editing {c['their_module']}, which shares {len(c['shared_tests'])} test(s) with {my_module}"
    tail = ""
    if c["shared_tests"]:
        tail += f"\n    tests both edits can break: {', '.join(c['shared_tests'][:6])}"
    if c["shared_endpoints"]:
        tail += f"\n    endpoints both edits reach: {', '.join(c['shared_endpoints'])}"
    return f"- [{c['kind']}] {who} {what}{tail}"
