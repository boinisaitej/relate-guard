"""relate-guard: pre-edit change impact and failure triage over a single-file Relate graph.

Every analysis command opens the store read-only and runs a named query from
queries/*.cypher. Add --json to any command for agent-friendly output.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from relate_guard import graph, ingest, risk

# ------------------------------------------------------------------- formatting

_COLOR = sys.stdout.isatty() or bool(os.environ.get("FORCE_COLOR"))
_CODES = {"bold": "1", "dim": "2", "red": "31", "green": "32", "yellow": "33", "blue": "34", "cyan": "36", "magenta": "35"}


def c(text, *styles):
    if not _COLOR:
        return str(text)
    return "".join(f"\033[{_CODES[s]}m" for s in styles) + str(text) + "\033[0m"


def level_color(level):
    return {"HIGH": "red", "MEDIUM": "yellow", "LOW": "green"}.get(level, "dim")


def _ago(days):
    return "today" if days == "" or days == 0 else f"{days}d ago"


def h(title):
    print("\n" + c(title, "bold", "cyan"))


def emit_json(obj):
    print(json.dumps(obj, indent=2, default=str))


# --------------------------------------------------------------------- helpers


def open_db(args):
    store = graph.store_path(args.store)
    if not store.exists():
        sys.exit(f"store not found: {store}. Run `python -m relate_guard seed` first.")
    return graph.connect(store, read_only=True)


def module_paths(db) -> list[str]:
    return [r["p"] for r in graph.rows(db, "MATCH (m:Module) RETURN m.path AS p ORDER BY p")]


def snapshot(db) -> dict:
    r = graph.rows(db, "MATCH (s:Snapshot) RETURN s.repo AS repo, s.as_of AS as_of LIMIT 1")
    return r[0] if r else {"repo": ".", "as_of": None}


def to_module(db, raw: str) -> str | None:
    """Map an absolute path, a cwd-relative path, a repo-relative path or a unique
    suffix ('tax.py') to the Module.path stored in the graph."""
    known = module_paths(db)
    norm = raw.replace("\\", "/")
    if norm in known:
        return norm
    repo = Path(snapshot(db)["repo"])
    repo_abs = repo if repo.is_absolute() else graph.ROOT / repo
    for base in (Path(raw), Path.cwd() / raw):
        try:
            rel = base.resolve().relative_to(repo_abs.resolve()).as_posix()
        except ValueError:
            continue
        if rel in known:
            return rel
    hits = [k for k in known if k.endswith("/" + norm) or k.endswith(norm)]
    if len(hits) == 1:
        return hits[0]
    # A file in another checkout or worktree of the same repo, e.g. a parallel
    # agent's  C:/wt/agent-b/examples/shopfront/shop/pricing/tax.py
    longer = sorted((k for k in known if norm.endswith("/" + k)), key=len, reverse=True)
    return longer[0] if longer else None


def resolve_test(db, raw: str) -> str:
    ids = [r["id"] for r in graph.rows(db, "MATCH (t:Test) RETURN t.id AS id")]
    if raw in ids:
        return raw
    hits = [i for i in ids if i.endswith(raw) or i.endswith("::" + raw)]
    if len(hits) == 1:
        return hits[0]
    sys.exit(f"unknown test {raw!r}. Known tests:\n  " + "\n  ".join(sorted(ids)))


# -------------------------------------------------------------------- commands


def cmd_seed(args):
    repo = Path(args.repo)
    history = Path(args.history) if args.history else repo / "history"
    store = graph.store_path(args.store)
    summary = ingest.seed(store, repo, history, args.git, Path(args.incidents) if args.incidents else None,
                          max_commits=args.max_commits, embedder=args.embedder)
    if args.json:
        return emit_json({"store": str(store), **summary})
    print(c(f"Seeded {store}", "bold", "green") + c(f"  ({store.stat().st_size:,} bytes, single file)", "dim"))
    print("  nodes:         " + ", ".join(f"{k}={v}" for k, v in summary["nodes"].items()))
    print("  relationships: " + ", ".join(f"{k}={v}" for k, v in summary["relationships"].items()))


def cmd_stats(args):
    db = open_db(args)
    labels = graph.rows(db, "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS n ORDER BY label")
    pattern = graph.run_named(db, "schema")
    if args.json:
        return emit_json({"snapshot": snapshot(db), "labels": labels, "patterns": pattern})
    snap = snapshot(db)
    print(c(f"Store {graph.store_path(args.store)}", "bold")
          + c(f"  repo={snap['repo']}  as_of={snap['as_of']}  embedder={ingest.store_embedder(db)}", "dim"))
    h("Nodes")
    for r in labels:
        print(f"  {r['label']:<10} {r['n']:>4}")
    h("Relationship patterns")
    for r in pattern:
        print(f"  ({r['from']})-[:{r['rel']}]->({r['to']})".ljust(46) + f"{r['n']:>4}")


def cmd_blast(args):
    db = open_db(args)
    path = to_module(db, args.path) or sys.exit(f"{args.path!r} is not a module in the graph")
    r = graph.run_named(db, "blast_radius", {"path": path})[0]
    if args.json:
        return emit_json(r)
    print(c(f"Blast radius of {path}", "bold"))
    h(f"Dependent modules ({r['dependent_count']})")
    for d in r["dependents"]:
        print(f"  {'  ' * (d['hops'] - 1)}<- {d['module']}  " + c(f"{d['hops']} hop(s)", "dim"))
    h(f"Endpoints reached ({len(r['endpoints'])})")
    for e in r["endpoints"]:
        print(f"  {c(e['endpoint'], 'magenta'):<28} via " + c(" -> ".join(e["via"]), "dim"))
    h(f"Tests that exercise it ({len(r['tests'])})")
    for t in r["tests"]:
        print(f"  {t}")


def _suspects(db, test, days):
    return (graph.run_named(db, "suspects", {"test": test, "days": days}),
            graph.run_named(db, "ruled_out", {"test": test, "days": days}))


def print_suspects(sus, ruled):
    h("Suspect commits (touch code the failing test actually reaches)")
    if not sus:
        print("  none in the window")
    for i, s in enumerate(sus, 1):
        mark = c(" <- most likely", "red", "bold") if i == 1 else ""
        print(f"  {i}. {c(s['commit'], 'yellow')}  score {s['score']:>5}  {_ago(s['days_ago'])}  {s['author']:<8} {s['message']}{mark}")
        for v in s["via"]:
            inc = c(f"  {v['past_incidents_on_module']} past incident(s) here", "red") if v["past_incidents_on_module"] else ""
            print(c(f"       {v['module']}  ({v['hops']} hops from test: {', '.join(v['functions'])})", "dim") + inc)
    h("Ruled out by the graph (recent, but unreachable from this test)")
    for r in ruled or [{"commit": "-", "days_ago": "", "message": "nothing", "modules": []}]:
        print(c(f"  x {r['commit']}  {_ago(r['days_ago'])}  {r['message']}  [{', '.join(r['modules'])}]", "dim"))


def print_incidents(incs, test_mode=False):
    h("Similar past incidents and how they were fixed")
    if not incs:
        print("  none")
    for i in incs:
        tag = c("  <- this test was written for it", "red", "bold") if test_mode and i.get("guarded_by_this_test") else ""
        print(f"  {c(i['incident'], 'magenta')} [{i['severity']}] {i['title']}{tag}")
        print(f"      root cause: {i['root_cause']}")
        print(f"      fix:        {i['resolution']}")
        print(c(f"      caused by {', '.join(i['caused_by'])}  |  resolved by {', '.join(i['resolved_by'])}", "dim"))


def cmd_suspects(args):
    db = open_db(args)
    test = resolve_test(db, args.test)
    sus, ruled = _suspects(db, test, args.days)
    if args.json:
        return emit_json({"test": test, "suspects": sus, "ruled_out": ruled})
    print(c(f"Failing test: {test}", "bold") + c(f"   (lookback {args.days} days)", "dim"))
    print_suspects(sus, ruled)


def cmd_incidents(args):
    db = open_db(args)
    if args.test:
        test = resolve_test(db, args.test)
        incs = graph.run_named(db, "incidents_for_test", {"test": test})
    else:
        path = to_module(db, args.path) or sys.exit(f"{args.path!r} is not a module in the graph")
        incs = graph.run_named(db, "incidents_for_module", {"path": path})
    if args.json:
        return emit_json(incs)
    print_incidents(incs, test_mode=bool(args.test))


def cmd_triage(args):
    """One-shot briefing for a failing test: suspects, ruled-out commits, past incidents."""
    db = open_db(args)
    test = resolve_test(db, args.test)
    sus, ruled = _suspects(db, test, args.days)
    incs = graph.run_named(db, "incidents_for_test", {"test": test})
    top_mod = max(sus[0]["via"], key=lambda v: v["past_incidents_on_module"])["module"] if sus else None
    blast = graph.run_named(db, "blast_radius", {"path": top_mod})[0] if top_mod else None
    if args.json:
        return emit_json({"test": test, "suspects": sus, "ruled_out": ruled, "incidents": incs,
                          "blast_radius_of_top_suspect": blast})
    print(c(f"TRIAGE  {test}", "bold"))
    print_suspects(sus, ruled)
    print_incidents(incs, test_mode=True)
    if blast:
        h(f"If you fix {top_mod}, also re-run")
        for t in blast["tests"]:
            print(f"  {t}")
        print(c("  endpoints affected: " + ", ".join(e["endpoint"] for e in blast["endpoints"]), "dim"))


def guard_report(db, path, days):
    f = graph.run_named(db, "guard", {"path": path, "days": days})[0]
    return {**f, **risk.score(f), "actions": risk.actions(f)}


def print_guard(rep):
    lvl = rep["level"]
    print(c(f"[{lvl}] ", level_color(lvl), "bold") + c(rep["module"], "bold") + c(f"  risk {rep['score']}/100", level_color(lvl)))
    print(c("  points: " + "  ".join(f"{k}={v}" for k, v in rep["breakdown"].items() if v), "dim"))
    print(f"  dependents {rep['dependents']} | endpoints {len(rep['endpoints'])} | tests reaching {len(rep['tests'])} "
          f"| incidents {len(rep['incidents'])} | recent commits {rep['recent_commits']}")
    for i in rep["incidents"]:
        print(c(f"  ! {i}", "red"))
    for a in rep["actions"]:
        print(f"  - {a}")


def changed_files(repo: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(repo), "diff", "--name-only", "HEAD", "--relative"],
                         capture_output=True, text=True)
    return [p for p in out.stdout.split() if p.endswith(".py")]


def cmd_guard(args):
    db = open_db(args)
    targets = list(args.paths)
    if args.diff:
        repo = Path(snapshot(db)["repo"])
        changed = changed_files(repo if repo.is_absolute() else graph.ROOT / repo)
        if not changed and not targets:
            print("guard --diff: no uncommitted .py changes against HEAD (or no commit yet) in the indexed repo")
        targets += changed
    reports, unknown = [], []
    for t in targets:
        path = to_module(db, t)
        if path:
            reports.append(guard_report(db, path, args.days))
        else:
            unknown.append(t)
    reports.sort(key=lambda r: -r["score"])
    if args.json:
        return emit_json({"reports": reports, "not_in_graph": unknown})
    for r in reports:
        print_guard(r)
        print()
    if unknown:
        print(c("not in graph (no module node): " + ", ".join(unknown), "dim"))
    if args.fail_on and any(r["level"] in args.fail_on.split(",") for r in reports):
        sys.exit(3)


def cmd_hotspots(args):
    db = open_db(args)
    rows = graph.run_named(db, "hotspots", {"days": args.days})
    if args.json:
        return emit_json(rows)
    print(c(f"{'module':<28}{'fan-in':>7}{'endpts':>8}{'incid':>7}{'churn':>7}{'untested':>10}", "bold"))
    for r in rows:
        print(f"{r['module']:<28}{r['direct_dependents']:>7}{r['endpoints']:>8}{r['incidents']:>7}"
              f"{r['recent_commits']:>7}{r['untested_functions']:>10}")


def cmd_query(args):
    """Run a named query from queries/ or raw read-only Cypher."""
    db = open_db(args)
    text = graph.load_query(args.cypher) if (graph.QUERY_DIR / f"{args.cypher}.cypher").exists() else args.cypher
    params = {}
    for p in args.param or []:
        k, _, v = p.partition("=")
        try:
            params[k] = json.loads(v)
        except json.JSONDecodeError:
            params[k] = v
    try:
        emit_json(graph.rows(db, text, params))
    except Exception as exc:  # relate raises ProgrammingError for bad Cypher or a missing $param
        need = graph.query_meta(args.cypher).get("params", "") if text != args.cypher else ""
        hint = f"\n  {args.cypher} needs: {need}  (pass each with -p name=value)" if need else ""
        sys.exit(f"query failed: {exc}{hint}")


def cmd_queries(args):
    for name in graph.list_queries():
        m = graph.query_meta(name)
        print(c(name, "bold"), c(m.get("params", ""), "dim"))
        print("   " + m.get("purpose", ""))


def cmd_similar(args):
    """Hybrid search: vector index over incident text, then graph expansion."""
    from relate_guard.embed import embed_with
    db = open_db(args)
    embedder = ingest.store_embedder(db)
    [vector] = embed_with(embedder, [args.text])
    rows = graph.run_named(db, "similar_incidents", {"vector": vector, "k": args.k, "days": args.days})
    if args.json:
        return emit_json(rows)
    print(c(f'Incidents similar to: "{args.text}"', "bold") + c(f"   (vector index [{embedder}], then graph hops)", "dim"))
    for r in rows:
        print()
        print(f"  {c(r['incident'], 'magenta')}  similarity {r['similarity']}  [{r['severity']}] {r['title']}")
        print(f"      root cause: {r['root_cause']}")
        print(f"      fix:        {r['resolution']}")
        print(c(f"      modules {', '.join(r['modules'])}  |  resolved by {', '.join(r['resolved_by']) or '-'}", "dim"))
        if r["regression_tests"]:
            print(c(f"      guarded by {', '.join(r['regression_tests'])}", "dim"))
        changes = sorted(r["recent_changes_on_affected_modules"],
                         key=lambda ch: int(re.search(r"\((\d+)d ago\)", ch).group(1)) if re.search(r"\((\d+)d ago\)", ch) else 0)
        for ch in changes[:3]:
            print(c(f"      ! changed since on an affected module: {ch}", "red", "bold"))
        if len(changes) > 3:
            print(c(f"        (+{len(changes) - 3} more recent changes on these modules)", "dim"))


def cmd_record_incident(args):
    """Write a new incident into the graph in ONE transaction, then persist it to incidents.json.
    This is how the agent closes the loop: the next triage knows about today's fix."""
    from relate_guard.ingest import write_incidents
    store = graph.store_path(args.store)

    def work(db):
        modules = [to_module(db, m) or m for m in args.module or []]
        tests = [resolve_test(db, t) for t in args.test or []]
        inc = {"id": args.id, "severity": args.severity, "opened": args.opened, "title": args.title,
               "summary": args.summary or args.title, "root_cause": args.root_cause or "",
               "resolution": args.resolution or "", "caused_by": args.caused_by or [],
               "resolved_by": args.resolved_by or [], "affected_modules": modules,
               "impacted_endpoints": args.endpoint or [], "regression_tests": tests}
        if graph.rows(db, "MATCH (i:Incident {id: $id}) RETURN i.id", {"id": args.id}):
            raise SystemExit(f"incident {args.id} already exists")
        missing = write_incidents(db, [inc]).get(args.id)
        if missing:  # raising before commit: closing the connection rolls the whole write back
            db.rollback()
            raise SystemExit("rolled back, these references are not in the graph: " + ", ".join(missing))
        return inc

    inc, bookmark = graph.transact(work, store)
    history = Path(args.history) if args.history else None
    if history is None:
        repo = Path(snapshot(graph.connect(store))["repo"])
        history = (repo if repo.is_absolute() else graph.ROOT / repo) / "history" / "incidents.json"
    if history.exists():
        data = json.loads(history.read_text(encoding="utf-8"))
        data["incidents"].append(inc)
        history.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if args.json:
        return emit_json({"recorded": inc, "bookmark": bookmark, "history": str(history)})
    print(c(f"Recorded {args.id} in {store} (transaction {bookmark})", "green", "bold"))
    print(c(f"  appended to {history} so a re-seed keeps it", "dim"))


def cmd_backtest(args):
    """Replay history: would the guard have flagged the commits that were later reverted?"""
    from relate_guard import backtest
    db = open_db(args)
    res = backtest.run(db, args.days)
    if args.json:
        return emit_json(res)
    if not res["reverted"]:
        sys.exit("no REVERTED incidents in this store: seed one from git history, e.g. --store store/requests.rl")
    g, b = res["guard"], res["baseline_commit_size"]
    print(c(f"BACKTEST  {res['commits']} commits replayed, {res['reverted']} were later reverted", "bold"))
    print(c("  each commit scored with only what was known before it (past incidents, prior churn)", "dim"))
    h("Did the guard see them coming?")
    print(f"  flagged MEDIUM+  : {g['flagged_reverted']:.0%} of reverted commits vs {g['flagged_other']:.0%} of the rest"
          + (f"  ->  {g['lift']}x lift" if g["lift"] else ""))
    print(f"  {'':20}{'AUC':>7}{'top 10%':>10}{'top 20%':>10}")
    print(f"  {'guard score':<20}{g['auc']:>7}{g['recall_top10']:>10.0%}{g['recall_top20']:>10.0%}")
    print(c(f"  {'commit size':<20}{b['auc']:>7}{b['recall_top10']:>10.0%}{b['recall_top20']:>10.0%}   (baseline)", "dim"))
    for name, m in res["by_signal"].items():
        label = name.replace("_", " ") + " only"
        print(c(f"  {label:<20}{m['auc']:>7}{m['recall_top10']:>10.0%}{m['recall_top20']:>10.0%}   (one graph signal)", "dim"))
    print(c("  AUC 0.5 = coin flip. top N% = share of reverted commits caught by reviewing only the riskiest N%.", "dim"))
    h("The reverted commits, as the guard scored them at the time")
    for r in res["reverted_commits"]:
        print(f"  {c(r['level'], level_color(r['level'])):<8} {r['score']:>3}  {r['commit']}  {r['date']}  "
              f"{r['module']}  " + c(f"(incidents known {r['incidents_known']}, churn {r['churn']})", "dim"))
        print(c(f"        {r['message'][:90]}", "dim"))
    h("Caveats")
    for line in res["caveats"]:
        print(f"  - {line}")


def cmd_viz(args):
    from relate_guard import viz
    db = open_db(args)
    if args.kind == "module":
        key = to_module(db, args.key) or sys.exit(f"{args.key!r} is not a module in the graph")
        default = f"demo/blast_radius_{Path(key).stem}.html"
    elif args.kind == "test":
        key = resolve_test(db, args.key)
        default = f"demo/triage_{key.split('::')[-1]}.html"
    else:
        key, default = "live agents", "demo/agents.html"
    out = viz.render(db, args.kind, key, Path(args.out or default))
    print(f"wrote {out}  (open it in a browser)")


def cmd_agents(args):
    """Multi-agent coordination: who is editing what, and where their blast radii collide."""
    from relate_guard import coord
    store = graph.store_path(args.store)
    if args.action == "status":
        db = graph.connect(store, read_only=True)
        sessions = coord.status(db)
        if args.json:
            return emit_json(sessions)
        if not sessions:
            print("no active agent sessions")
            return
        print(c(f"{len(sessions)} active agent session(s) on {store.name}", "bold"))
        for s in sessions:
            print(f"\n  {c(s['agent'], 'cyan', 'bold')}  " + c(f"session {s['session'][:12]}  last seen {s['last_seen'][:19]}", "dim"))
            if s["task"]:
                print(f"    task:   {s['task'][:100]}")
            print(f"    claims: {', '.join(s['claims']) or '-'}")
            for col in s["collisions"]:
                print(c("    " + coord.describe(col, col["my_module"]).replace("\n", "\n    "),
                        "red" if col["kind"] != "SHARED_TESTS" else "yellow"))
        return

    if args.action == "claim":
        if not args.session or not args.paths:
            sys.exit("agents claim needs --session and at least one path")

        def work(db):
            out = []
            for p in args.paths:
                module = to_module(db, p)
                if not module:
                    raise SystemExit(f"{p!r} is not a module in the graph")
                out.append({"module": module, **coord.claim(db, args.session, args.agent or args.session, module, args.task)})
            return out

        out, bookmark = graph.transact(work, store)
        if args.json:
            return emit_json({"bookmark": bookmark, "claims": out})
        for r in out:
            found = r["collisions"]
            mark = c("COLLISION", "red", "bold") if found else c("clear", "green", "bold")
            print(f"{args.agent or args.session} claims {r['module']}: {mark}")
            for col in found:
                print("  " + coord.describe(col, r["module"]).replace("\n", "\n  "))
        if args.fail_on_collision and any(r["collisions"] for r in out):
            sys.exit(4)
    elif args.action == "release":
        session = args.session or sys.exit("agents release needs --session")
        n, _ = graph.transact(lambda db: coord.release(db, session), store)
        print(f"released session {session} ({n} claim(s) kept as history)")
    elif args.action == "clear":
        n, _ = graph.transact(coord.clear, store)
        print(f"removed {n} agent session(s)")


def cmd_hook(args):
    from relate_guard import hook
    hook.main()


def build_parser():
    ap = argparse.ArgumentParser(prog="relate-guard", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--store", help="path to the .rl store (default store/code_impact.rl or $RELATE_GUARD_STORE)")
    ap.add_argument("--json", action="store_true", help="machine-readable output for agents")
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("seed", help="(re)build the graph from code, history and incidents")
    s.add_argument("--repo", default="examples/shopfront")
    s.add_argument("--history", help="dir with commits.json/incidents.json (default <repo>/history)")
    s.add_argument("--git", action="store_true", help="read commits from `git log` instead of commits.json")
    s.add_argument("--incidents", help="incidents.json path")
    s.add_argument("--max-commits", type=int, default=500, help="with --git: how much history to read")
    s.add_argument("--embedder", default="hash", choices=__import__("relate_guard.embed", fromlist=["x"]).EMBEDDERS,
                   help="incident text embeddings: hash (offline, default) or bge-small (neural, needs fastembed)")
    s.set_defaults(fn=cmd_seed)

    sub.add_parser("stats", help="what is in the store").set_defaults(fn=cmd_stats)

    s = sub.add_parser("blast-radius", help="dependents, endpoints and tests reached by a module")
    s.add_argument("path")
    s.set_defaults(fn=cmd_blast)

    for name, fn, hlp in [("suspects", cmd_suspects, "rank recent commits upstream of a failing test"),
                          ("triage", cmd_triage, "full briefing for a failing test")]:
        s = sub.add_parser(name, help=hlp)
        s.add_argument("test", help="test id or unique suffix, e.g. test_order_total_rounds_tax_once")
        s.add_argument("--days", type=int, default=14)
        s.set_defaults(fn=fn)

    s = sub.add_parser("incidents", help="past incidents near a module or behind a test")
    s.add_argument("path", nargs="?")
    s.add_argument("--test")
    s.set_defaults(fn=cmd_incidents)

    s = sub.add_parser("guard", help="pre-edit risk report for files (or --diff)")
    s.add_argument("paths", nargs="*")
    s.add_argument("--diff", action="store_true", help="add uncommitted .py changes in the indexed repo")
    s.add_argument("--days", type=int, default=30)
    s.add_argument("--fail-on", help="exit 3 if any report has one of these levels, e.g. HIGH or HIGH,MEDIUM")
    s.set_defaults(fn=cmd_guard)

    s = sub.add_parser("hotspots", help="rank all modules by change risk")
    s.add_argument("--days", type=int, default=30)
    s.set_defaults(fn=cmd_hotspots)

    s = sub.add_parser("query", help="run a named query or raw Cypher (read-only), JSON out")
    s.add_argument("cypher")
    s.add_argument("--param", "-p", action="append", help="k=v (v parsed as JSON when possible)")
    s.set_defaults(fn=cmd_query)

    s = sub.add_parser("similar", help="past incidents similar to a symptom (vector index + graph expansion)")
    s.add_argument("text")
    s.add_argument("--k", type=int, default=3)
    s.add_argument("--days", type=int, default=14)
    s.set_defaults(fn=cmd_similar)

    s = sub.add_parser("record-incident", help="write a new incident into the graph (one transaction)")
    s.add_argument("--id", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--severity", default="SEV3")
    s.add_argument("--opened", default=__import__("datetime").date.today().isoformat())
    s.add_argument("--summary")
    s.add_argument("--root-cause")
    s.add_argument("--resolution")
    for flag in ("caused-by", "resolved-by", "module", "endpoint", "test"):
        s.add_argument(f"--{flag}", action="append")
    s.add_argument("--history", help="incidents.json to append to (default <repo>/history/incidents.json)")
    s.set_defaults(fn=cmd_record_incident)

    s = sub.add_parser("agents", help="multi-agent coordination: live claims and blast-radius collisions")
    s.add_argument("action", nargs="?", default="status", choices=["status", "claim", "release", "clear"])
    s.add_argument("paths", nargs="*")
    s.add_argument("--session")
    s.add_argument("--agent", help="display name (default: the session id)")
    s.add_argument("--task")
    s.add_argument("--fail-on-collision", action="store_true", help="exit 4 if a claim collides (for CI/scripts)")
    s.set_defaults(fn=cmd_agents)

    s = sub.add_parser("viz", help="interactive HTML graph of a module's blast radius, a test's triage, or live agents")
    s.add_argument("kind", choices=["module", "test", "agents"])
    s.add_argument("key", nargs="?", default="")
    s.add_argument("--out")
    s.set_defaults(fn=cmd_viz)

    s = sub.add_parser("backtest", help="replay history: would the guard have flagged the commits later reverted?")
    s.add_argument("--days", type=int, default=30, help="churn lookback before each commit")
    s.set_defaults(fn=cmd_backtest)

    sub.add_parser("queries", help="list the named queries").set_defaults(fn=cmd_queries)
    sub.add_parser("hook", help="Claude Code PreToolUse hook (reads JSON on stdin)").set_defaults(fn=cmd_hook)
    return ap


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    argv = list(sys.argv[1:] if argv is None else argv)
    # Accept the global flags anywhere on the line (`guard x.py --json`).
    as_json = "--json" in argv
    argv = [a for a in argv if a != "--json"]
    args = build_parser().parse_args(argv)
    args.json = as_json
    args.fn(args)


if __name__ == "__main__":
    main()
