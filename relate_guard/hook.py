"""Claude Code hooks: pre-edit guardrail + multi-agent coordination, backed by the Relate graph.

Wired in .claude/settings.json:

* UserPromptSubmit -> register this agent session and its task in the graph
* PreToolUse (Edit|Write|MultiEdit) -> in ONE transaction:
    - claim the module for this session (so other agents can see it)
    - find collisions with other live agents (queries/collisions.cypher)
    - on the first edit of a MEDIUM/HIGH risk module, or when a NEW collision
      appears, deny the edit ONCE with a briefing. Claude reads it, adapts and
      re-issues the edit, which is then allowed. Acknowledgements live on the
      CLAIMS relationship in the graph, so they survive across worktrees.
* SessionEnd -> release the session's claims

RELATE_GUARD_HOOK_MODE=brief-once (default) | ask (ask the human instead) | off
RELATE_GUARD_AGENT=<name>  how this agent is shown to the others (default: worktree folder)
RELATE_GUARD_STORE=<path>  point all parallel agents at the SAME store file
The hook never raises: any internal error allows the edit.
"""
from __future__ import annotations

import json
import os
import sys

from relate_guard import coord, graph


def _risk_briefing(rep: dict) -> str:
    lines = [
        f"relate-guard: {rep['module']} is {rep['level']} risk ({rep['score']}/100) according to the change-impact graph.",
        f"- {rep['dependents']} module(s) depend on it; endpoints reached: {', '.join(rep['endpoints']) or 'none'}",
    ]
    lines += [f"- past incident: {i}" for i in rep["incidents"]]
    lines.append(f"- {len(rep['tests'])} test(s) reach it: {', '.join(rep['tests'][:8])}")
    lines += [f"- {a}" for a in rep["actions"]]
    return "\n".join(lines)


def _collision_briefing(module: str, found: list[dict]) -> str:
    lines = [f"relate-guard: other agents are working inside the blast radius of {module}:"]
    lines += [coord.describe(c, module) for c in found]
    lines.append("Coordinate before editing: keep shared signatures stable, run the shared tests, or pick "
                 "another task. `python -m relate_guard agents` shows every live claim.")
    return "\n".join(lines)


def on_pre_tool_use(event: dict):
    tool_input = event.get("tool_input") or {}
    file_path = tool_input.get("file_path") or tool_input.get("path")
    if not file_path or not file_path.endswith(".py") or not graph.store_path().exists():
        return None

    from relate_guard.cli import guard_report, to_module
    def work(db):  # check-then-claim is one atomic transaction (retried whole under contention)
        module = to_module(db, file_path)
        if not module:
            return None
        result = coord.claim(db, event.get("session_id", "nosession"), coord.agent_name(event), module)
        return module, result, guard_report(db, module, 30)

    done, _ = graph.transact(work)
    if not done:
        return None
    module, result, rep = done

    reasons = []
    if result["first_claim"] and rep["level"] != "LOW":
        reasons.append(_risk_briefing(rep))
    if result["new_collisions"]:
        reasons.append(_collision_briefing(module, result["new_collisions"]))
    if not reasons:
        return None
    reasons.append("Re-issue the same edit to proceed once you have accounted for this (it will be allowed).")
    decision = "ask" if os.environ.get("RELATE_GUARD_HOOK_MODE") == "ask" else "deny"
    return {"hookEventName": "PreToolUse", "permissionDecision": decision,
            "permissionDecisionReason": "\n\n".join(reasons)}


def on_prompt(event: dict):
    if not graph.store_path().exists():
        return None
    graph.transact(lambda db: coord.touch_session(db, event.get("session_id", "nosession"), coord.agent_name(event),
                                                  (event.get("prompt") or "")[:200]))
    return None


def on_session_end(event: dict):
    if not graph.store_path().exists():
        return None
    graph.transact(lambda db: coord.release(db, event.get("session_id", "nosession")))
    return None


HANDLERS = {"PreToolUse": on_pre_tool_use, "UserPromptSubmit": on_prompt, "SessionEnd": on_session_end}


def main():
    try:
        event = json.loads(sys.stdin.read() or "{}")
        if os.environ.get("RELATE_GUARD_HOOK_MODE") == "off":
            return
        handler = HANDLERS.get(event.get("hook_event_name", "PreToolUse"))
        out = handler(event) if handler else None
    except Exception as exc:  # never block the agent because of the guard itself
        print(f"relate-guard hook error (edit allowed): {exc}", file=sys.stderr)
        return
    if out:
        print(json.dumps({"hookSpecificOutput": out}))


if __name__ == "__main__":
    main()
