"""Backtest the guard on real history: would it have flagged the commits that later had to be reverted?

For every commit that touched indexed code, score each module it touched as of the moment
*before* that commit, then keep the commit's riskiest module:

* incidents   only those opened before the commit (no peeking at its own revert)
* churn       commits on the module in the `days` before it
* structure   dependents, endpoints, tests, untested share: from today's code (the graph keeps
              one snapshot of the code, so this part is not point-in-time; see `caveats`)

A commit is a positive when an Incident with severity REVERTED points at it via CAUSED_BY.
The score is the same `risk.score` the guard and the hook use, unchanged.
"""
from __future__ import annotations

import bisect
from datetime import datetime, timedelta

from relate_guard import graph, risk

STATIC = """
MATCH (m:Module) RETURN m.path AS path
"""
TOUCHES = """
MATCH (m:Module)-[t:TOUCHED_BY]->(c:Commit)
RETURN c.sha AS sha, c.short AS short, c.message AS message, toString(c.ts) AS ts,
       m.path AS path, coalesce(t.added, 0) + coalesce(t.deleted, 0) AS lines
"""
INCIDENTS = """
MATCH (i:Incident)-[:AFFECTED]->(m:Module)
OPTIONAL MATCH (i)-[:CAUSED_BY]->(c:Commit)
RETURN i.id AS id, i.severity AS severity, i.opened AS opened, m.path AS path, collect(c.sha) AS caused_by
"""


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(str(s).replace("Z", "+00:00").replace("T", " "))


def auc(pos: list[float], neg: list[float]) -> float:
    """Probability that a random positive outscores a random negative (ties count half)."""
    if not pos or not neg:
        return float("nan")
    neg_sorted = sorted(neg)
    total = 0.0
    for p in pos:
        lo, hi = bisect.bisect_left(neg_sorted, p), bisect.bisect_right(neg_sorted, p)
        total += lo + 0.5 * (hi - lo)
    return total / (len(pos) * len(neg))


def recall_at(scored: list[dict], key: str, share: float) -> float:
    """Share of positives caught when a reviewer looks only at the top `share` of commits by `key`.
    Commits tied at the cut-off are taken in random order, so the tied group counts pro rata."""
    positives = sum(r["reverted"] for r in scored)
    if not positives:
        return float("nan")
    budget = max(1, round(len(scored) * share))
    caught = 0.0
    for value in sorted({r[key] for r in scored}, reverse=True):
        group = [r for r in scored if r[key] == value]
        take = min(budget, len(group))
        caught += sum(r["reverted"] for r in group) * take / len(group)
        budget -= take
        if budget == 0:
            break
    return caught / positives


def run(db, days: int = 30) -> dict:
    static = {}
    for r in graph.rows(db, STATIC):
        f = graph.run_named(db, "guard", {"path": r["path"], "days": 0})[0]
        static[r["path"]] = {**f, "incidents": 0, "recent_commits": 0}

    commits, history = {}, {}
    for r in graph.rows(db, TOUCHES):
        c = commits.setdefault(r["sha"], {"sha": r["sha"], "short": r["short"], "message": r["message"],
                                          "ts": _ts(r["ts"]), "modules": [], "lines": 0})
        c["modules"].append(r["path"])
        c["lines"] += r["lines"]
        history.setdefault(r["path"], []).append(_ts(r["ts"]))
    for times in history.values():
        times.sort()

    incidents, reverted = {}, set()
    for r in graph.rows(db, INCIDENTS):
        incidents.setdefault(r["path"], []).append((str(r["opened"])[:10], set(r["caused_by"])))
        if r["severity"] == "REVERTED":
            reverted |= set(r["caused_by"])

    scored = []
    for c in commits.values():
        day, best = c["ts"].date().isoformat(), None
        for path in c["modules"]:
            times = history[path]
            churn = bisect.bisect_left(times, c["ts"]) - bisect.bisect_left(times, c["ts"] - timedelta(days=days))
            known = sum(1 for opened, causes in incidents.get(path, []) if opened < day and c["sha"] not in causes)
            s = risk.score({**static[path], "incidents": known, "recent_commits": churn})
            if best is None or s["score"] > best["score"]:
                best = {**s, "module": path, "incidents_known": known, "churn": churn}
        scored.append({"commit": c["short"], "message": c["message"], "date": day, "lines": c["lines"],
                       "score": best["score"], "level": best["level"], "module": best["module"],
                       "incidents_known": best["incidents_known"], "churn": best["churn"],
                       "reverted": c["sha"] in reverted})

    pos = [r for r in scored if r["reverted"]]
    neg = [r for r in scored if not r["reverted"]]

    def flagged(rows):
        return sum(r["level"] in ("MEDIUM", "HIGH") for r in rows) / len(rows) if rows else float("nan")

    def num(x, digits=3):  # NaN is not valid JSON: report "no data" as null
        return None if x != x else round(x, digits)

    def metrics(key):
        return {"auc": num(auc([r[key] for r in pos], [r[key] for r in neg])),
                "recall_top10": num(recall_at(scored, key, 0.10)),
                "recall_top20": num(recall_at(scored, key, 0.20))}

    flag_pos, flag_neg = flagged(pos), flagged(neg)
    return {
        "commits": len(scored), "reverted": len(pos), "days": days,
        "guard": {**metrics("score"), "flagged_reverted": num(flag_pos), "flagged_other": num(flag_neg),
                  "lift": num(flag_pos / flag_neg, 2) if pos and flag_neg else None},
        "baseline_commit_size": metrics("lines"),
        "by_signal": {"past_incidents": metrics("incidents_known"), "prior_churn": metrics("churn")},
        "reverted_commits": sorted(pos, key=lambda r: -r["score"]),
        "caveats": ["Structure (dependents, tests, untested share) comes from today's code, not the code at each commit.",
                    f"Only {len(pos)} positives: treat the numbers as indicative, not significant."],
    }
