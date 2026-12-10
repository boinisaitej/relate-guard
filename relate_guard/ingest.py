"""Build the change-impact graph and write it to a single-file Relate store.

Three sources feed the graph:

* source code  -> Module, Function, Endpoint, Test nodes (parsed with ``ast``)
* git history  -> Commit and Person nodes (``git log`` or a JSON export)
* incidents    -> Incident nodes linked to the commits that caused and fixed them

The seed is repeatable: it deletes the store file and rebuilds it from scratch.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from relate_guard.embed import dim, embed_with, incident_text
from relate_guard.graph import connect

SKIP_DIRS = {".git", ".venv", "venv", "node_modules", "__pycache__", "build", "dist", ".tox", "store"}
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}
ROUTE_SPEC = re.compile(r"^(GET|POST|PUT|PATCH|DELETE)\s+(/\S*)$")


# --------------------------------------------------------------------------- code


@dataclass
class CodeGraph:
    modules: dict = field(default_factory=dict)      # path -> props
    functions: dict = field(default_factory=dict)    # id -> props
    endpoints: dict = field(default_factory=dict)    # id -> props
    tests: dict = field(default_factory=dict)        # id -> props
    depends_on: set = field(default_factory=set)     # (module path, module path)
    calls: set = field(default_factory=set)          # (function id, function id)
    handled_by: set = field(default_factory=set)     # (endpoint id, function id)
    covers: set = field(default_factory=set)         # (test id, function id)


def _is_test_file(rel: Path) -> bool:
    return rel.name.startswith("test_") or rel.name.endswith("_test.py") or "tests" in rel.parts or "test" in rel.parts


def _module_name(repo: Path, rel: Path) -> str:
    """Dotted import name. The package root is the highest ancestor that still has
    an __init__.py, so `src/requests/models.py` is `requests.models`."""
    parts = list(rel.with_suffix("").parts)
    dirs = rel.parent.parts
    start = len(dirs)
    while start > 0 and (repo.joinpath(*dirs[:start]) / "__init__.py").exists():
        start -= 1
    parts = parts[start:]
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve_relative(modname: str, is_pkg: bool, level: int, target: str | None) -> str:
    base = modname.split(".")
    if not is_pkg:
        base = base[:-1]
    if level > 1:
        base = base[: len(base) - (level - 1)]
    return ".".join(base + ([target] if target else []))


def _route_from_decorator(dec: ast.expr):
    """Recognise @route("POST /x"), @app.get("/x") and @app.route("/x", methods=[...])."""
    if not isinstance(dec, ast.Call) or not dec.args:
        return None
    first = dec.args[0]
    if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
        return None
    m = ROUTE_SPEC.match(first.value.strip())
    if m:
        return m.group(1), m.group(2)
    attr = dec.func.attr if isinstance(dec.func, ast.Attribute) else None
    if attr in HTTP_METHODS and first.value.startswith("/"):
        return attr.upper(), first.value
    if attr == "route" and first.value.startswith("/"):
        method = "GET"
        for kw in dec.keywords:
            if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)) and kw.value.elts:
                el = kw.value.elts[0]
                if isinstance(el, ast.Constant):
                    method = str(el.value).upper()
        return method, first.value
    return None


def _iter_defs(tree: ast.Module):
    """Yield (qualname, node) for top-level functions and class methods."""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node.name, node
        elif isinstance(node, ast.ClassDef):
            for sub in node.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    yield f"{node.name}.{sub.name}", sub


def _imports(tree, name, is_pkg, by_name):
    """-> (module aliases, symbol aliases, imported module names) for one file.
    Imports under `if TYPE_CHECKING:` never run, so they resolve names but are not DEPENDS_ON."""
    mod_alias, sym_alias, imported = {}, {}, set()
    type_only = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.unparse(node.test):
            type_only |= {id(n) for stmt in node.body for n in ast.walk(stmt)}
    real = imported
    for node in ast.walk(tree):
        imported = set() if id(node) in type_only else real
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name in by_name:
                    imported.add(a.name)
                    # `import pkg.mod as m` binds m; plain `import pkg.mod` is reached as pkg.mod.f(),
                    # which we resolve only for single-segment names (`import requests`).
                    mod_alias[a.asname or a.name] = a.name
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = _resolve_relative(name, is_pkg, node.level, node.module)
            for a in node.names:
                local = a.asname or a.name
                full = f"{base}.{a.name}" if base else a.name
                if full in by_name:  # `from pkg import module`
                    imported.add(full)
                    mod_alias[local] = full
                elif base in by_name:  # `from module import symbol`
                    imported.add(base)
                    sym_alias[local] = f"{base}:{a.name}"
    return mod_alias, sym_alias, real


def scan_code(repo: Path) -> CodeGraph:
    files = []
    for path in sorted(repo.rglob("*.py")):
        rel = path.relative_to(repo)
        if any(p in SKIP_DIRS or p.startswith(".") for p in rel.parts[:-1]):
            continue
        if rel.name == "conftest.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (SyntaxError, UnicodeDecodeError):
            continue  # templates, py2 leftovers: skip rather than fail the seed
        files.append((rel, _module_name(repo, rel), tree))

    by_name = {name: rel.as_posix() for rel, name, _ in files if not _is_test_file(rel) and name}

    g = CodeGraph()
    known_funcs = set()
    for rel, name, tree in files:
        if _is_test_file(rel) or not name:
            continue
        defs = list(_iter_defs(tree))
        if rel.name == "__init__.py" and not defs and not any(isinstance(n, (ast.Import, ast.ImportFrom)) for n in tree.body):
            continue  # empty package marker, no signal
        src = (repo / rel).read_text(encoding="utf-8")
        g.modules[rel.as_posix()] = {
            "path": rel.as_posix(), "name": name, "loc": src.count("\n") + 1,
            "doc": (ast.get_docstring(tree) or "").split("\n")[0],
        }
        for qual, node in defs:
            fid = f"{name}:{qual}"
            known_funcs.add(fid)
            g.functions[fid] = {"id": fid, "name": qual, "module": rel.as_posix(), "lineno": node.lineno}

    classes = {fid.rsplit(".", 1)[0] for fid in known_funcs if "." in fid.split(":", 1)[1]}
    aliases = {name: _imports(tree, name, rel.name == "__init__.py", by_name) for rel, name, tree in files}

    def canonical(target, depth=0):
        """Follow re-exports: `requests:get` -> `requests.api:get` (via `from .api import get`)."""
        if target is None or target in known_funcs or depth > 4:
            return target
        mod, _, sym = target.partition(":")
        head, _, rest = sym.partition(".")
        re_export = aliases.get(mod, ({}, {}, set()))[1].get(head)
        if re_export:
            return canonical(re_export + ("." + rest if rest else ""), depth + 1)
        return target

    # Second pass: dependencies, calls, routes, tests.
    for rel, name, tree in files:
        is_test = _is_test_file(rel)
        mod_alias, sym_alias, imported_modules = aliases[name]

        if not is_test and rel.as_posix() in g.modules:
            for dep in imported_modules:
                if dep != name:
                    g.depends_on.add((rel.as_posix(), by_name[dep]))

        def resolve(call: ast.Call, cls: str | None, var_types: dict):
            f = call.func
            if isinstance(f, ast.Name):
                local = f"{name}:{f.id}"
                if local in known_funcs or local in classes:
                    return local
                return canonical(sym_alias.get(f.id))
            if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                owner = f.value.id
                if owner in ("self", "cls") and cls:
                    return f"{name}:{cls}.{f.attr}"
                if owner in var_types:  # s = Session(); s.get()  ->  Session.get
                    return canonical(f"{var_types[owner]}.{f.attr}")
                if owner in mod_alias:
                    return canonical(f"{mod_alias[owner]}:{f.attr}")
                if owner in sym_alias:  # Class.method via imported class
                    return canonical(f"{sym_alias[owner]}.{f.attr}")
                if f"{name}:{owner}.{f.attr}" in known_funcs:  # local Class.method
                    return f"{name}:{owner}.{f.attr}"
            return None

        def infer_types(fn, cls):
            """Local variables bound to a constructor call: `s = Session()`, `with Session() as s`."""
            types = {}
            for n in ast.walk(fn):
                pairs = []
                if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                    pairs.append((n.targets[0].id, n.value))
                elif isinstance(n, (ast.With, ast.AsyncWith)):
                    pairs += [(i.optional_vars.id, i.context_expr) for i in n.items
                              if isinstance(i.optional_vars, ast.Name)]
                for var, value in pairs:
                    if isinstance(value, ast.Call):
                        t = resolve(value, cls, {})
                        if t in classes:
                            types[var] = t
            return types

        for qual, node in _iter_defs(tree):
            cls = qual.split(".")[0] if "." in qual else None
            var_types = infer_types(node, cls)
            targets = set()
            for c in ast.walk(node):
                if isinstance(c, ast.Call):
                    t = resolve(c, cls, var_types)
                    if t in classes:  # constructor call -> __init__
                        t = f"{t}.__init__"
                    if t in known_funcs:
                        targets.add(t)
            if is_test:
                if qual.split(".")[-1].startswith("test"):
                    tid = f"{rel.as_posix()}::{qual.replace('.', '::')}"
                    g.tests[tid] = {"id": tid, "name": qual, "file": rel.as_posix(), "lineno": node.lineno}
                    g.covers.update((tid, t) for t in targets)
                continue
            fid = f"{name}:{qual}"
            if fid not in known_funcs:
                continue
            g.calls.update((fid, t) for t in targets if t != fid)
            for dec in node.decorator_list:
                r = _route_from_decorator(dec)
                if r:
                    eid = f"{r[0]} {r[1]}"
                    g.endpoints[eid] = {"id": eid, "method": r[0], "route": r[1], "module": rel.as_posix()}
                    g.handled_by.add((eid, fid))
    return g


# ------------------------------------------------------------------------ history


def _parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def load_history_json(path: Path):
    data = json.loads(path.read_text(encoding="utf-8"))
    return _parse_ts(data["as_of"]), data["commits"]


def load_history_git(repo: Path, max_commits: int = 500):
    """Read commits straight from `git log --numstat` for any real repository."""
    out = subprocess.run(
        ["git", "-C", str(repo), "log", f"-n{max_commits}", "--no-merges", "--numstat",
         "--format=@@@%H%x1f%an%x1f%at%x1f%s", "--", "."],  # %at: unix time, immune to bogus TZ offsets
        capture_output=True, text=True, check=True, encoding="utf-8",
    ).stdout
    prefix = subprocess.run(["git", "-C", str(repo), "rev-parse", "--show-prefix"],
                            capture_output=True, text=True, check=True).stdout.strip()
    commits = []
    for block in out.split("@@@")[1:]:
        lines = block.strip("\n").split("\n")
        sha, author, epoch, msg = lines[0].split("\x1f", 3)
        date = datetime.fromtimestamp(int(epoch), timezone.utc).isoformat()
        files = {}
        for ln in lines[1:]:
            parts = ln.split("\t")
            if len(parts) == 3:
                add, dele, p = parts
                if prefix and p.startswith(prefix):
                    p = p[len(prefix):]
                files[p] = [int(add) if add.isdigit() else 0, int(dele) if dele.isdigit() else 0]
        commits.append({"sha": sha, "author": author, "date": date, "message": msg, "files": files})
    return datetime.now(timezone.utc), commits


def load_incidents(path: Path):
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))["incidents"]


_REVERTS = re.compile(r"This reverts commit ([0-9a-f]{7,40})")
_REGRESSION = re.compile(r"\bregress(ion|ed|ions)?\b", re.I)
_ISSUE = re.compile(r"(?:#|gh-)(\d{2,6})\b", re.I)
_RS, _US = "\x1e", "\x1f"  # git log record / field separators


def _web_base(repo: Path) -> str | None:
    out = subprocess.run(["git", "-C", str(repo), "remote", "get-url", "origin"], capture_output=True, text=True)
    url = out.stdout.strip()
    m = re.match(r"(?:https://|git@)github\.com[/:](.+?)(?:\.git)?$", url)
    return f"https://github.com/{m.group(1)}" if m else None


def incidents_from_git(repo: Path, commits: list[dict], code: "CodeGraph", max_commits: int = 500) -> list[dict]:
    """Real incidents with no hand-written data, mined from the history itself:

    * a revert  -> the reverted commit CAUSED it, the revert RESOLVED it
    * a commit whose message says it fixes a regression -> it RESOLVED one; the
      tests in test files it touched become the REGRESSION_TEST links
    Each incident keeps a link to the real commit / issue on GitHub."""
    out = subprocess.run(["git", "-C", str(repo), "log", f"-n{max_commits}", "--no-merges",
                          "--format=%H%x1f%s%x1f%b%x1e"], capture_output=True, text=True, check=True,
                         encoding="utf-8").stdout
    by_sha = {c["sha"]: c for c in commits}
    web = _web_base(repo)
    found = []

    def modules_of(c):
        return [p for p in c["files"] if p in code.modules]

    def tests_of(c):
        """The test functions this commit added or changed, read from its own diff
        (`+    def test_x` lines), not every test in a touched file."""
        test_files = [p for p in c["files"] if any(t["file"] == p for t in code.tests.values())]
        if not test_files:
            return []
        diff = subprocess.run(["git", "-C", str(repo), "show", "-U0", "--format=", c["sha"], "--", *test_files],
                              capture_output=True, text=True, encoding="utf-8", errors="replace").stdout
        names = set(re.findall(r"^\+\s*(?:async\s+)?def (test\w*)", diff, re.M))
        names |= set(re.findall(r"^@@ .*? def (test\w*)", diff, re.M))  # hunk inside an existing test
        return sorted(t for t, props in code.tests.items()
                      if props["file"] in test_files and props["name"].split(".")[-1] in names)[:8]

    for rec in out.split(_RS):
        parts = rec.strip().split(_US)
        if len(parts) < 3:
            continue
        sha, subject, body = parts[0], parts[1], parts[2]
        fix = by_sha.get(sha)
        if not fix:
            continue
        issues = sorted(set(_ISSUE.findall(subject + " " + body)))[:3]
        refs = ([f"{web}/commit/{sha}"] + [f"{web}/issues/{n}" for n in issues]) if web else []
        reverted = _REVERTS.search(body)
        if reverted:
            cause = next((c for k, c in by_sha.items() if k.startswith(reverted.group(1))), None)
            if not cause or not modules_of(cause):
                continue
            found.append({"id": f"REVERT-{cause['sha'][:7]}", "severity": "REVERTED", "opened": fix["date"][:10],
                          "title": f"Reverted: {cause['message']}", "summary": subject,
                          "root_cause": f"Commit {cause['sha'][:7]} ({cause['message']}) had to be reverted.",
                          "resolution": f"{sha[:7]} {subject}", "caused_by": [cause["sha"]], "resolved_by": [sha],
                          "affected_modules": modules_of(cause), "impacted_endpoints": [],
                          "regression_tests": tests_of(fix), "refs": refs})
        elif _REGRESSION.search(subject) and modules_of(fix):
            first_line = body.strip().splitlines()[0] if body.strip() else subject
            found.append({"id": f"REG-{sha[:7]}", "severity": "REGRESSION", "opened": fix["date"][:10],
                          "title": subject, "summary": first_line[:300],
                          "root_cause": "Regression fixed by this commit (see the linked commit and issue).",
                          "resolution": f"{sha[:7]} {subject}", "caused_by": [], "resolved_by": [sha],
                          "affected_modules": modules_of(fix), "impacted_endpoints": [],
                          "regression_tests": tests_of(fix), "refs": refs})
    return found


# ---------------------------------------------------------------------- writing


VECTOR_INDEX = ("CREATE VECTOR INDEX incident_embedding IF NOT EXISTS FOR (i:Incident) ON (i.embedding) "
                "OPTIONS {indexConfig: {`vector.dimensions`: %d, `vector.similarity_function`: 'cosine'}}")

SCHEMA = [
    "CREATE CONSTRAINT module_path IF NOT EXISTS FOR (n:Module) REQUIRE n.path IS UNIQUE",
    "CREATE CONSTRAINT function_id IF NOT EXISTS FOR (n:Function) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT endpoint_id IF NOT EXISTS FOR (n:Endpoint) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT test_id IF NOT EXISTS FOR (n:Test) REQUIRE n.id IS UNIQUE",
    "CREATE CONSTRAINT commit_sha IF NOT EXISTS FOR (n:Commit) REQUIRE n.sha IS UNIQUE",
    "CREATE CONSTRAINT person_name IF NOT EXISTS FOR (n:Person) REQUIRE n.name IS UNIQUE",
    "CREATE CONSTRAINT incident_id IF NOT EXISTS FOR (n:Incident) REQUIRE n.id IS UNIQUE",
]

INCIDENT_LINKS = [
    ("caused_by", "MATCH (x:Commit) WHERE x.sha STARTS WITH r.b", "CAUSED_BY"),
    ("resolved_by", "MATCH (x:Commit) WHERE x.sha STARTS WITH r.b", "RESOLVED_BY"),
    ("affected_modules", "MATCH (x:Module {path: r.b})", "AFFECTED"),
    ("impacted_endpoints", "MATCH (x:Endpoint {id: r.b})", "IMPACTED"),
    ("regression_tests", "MATCH (x:Test {id: r.b})", "REGRESSION_TEST"),
]


def store_embedder(db) -> str:
    """The embedder the store was seeded with (stores from before this was recorded used 'hash')."""
    r = [dict(x) for x in db.execute("MATCH (s:Snapshot) RETURN s.embedder AS e LIMIT 1")]
    return (r[0]["e"] if r else None) or "hash"


def write_incidents(db, incidents, embedder: str | None = None) -> dict:
    """Create Incident nodes (with embeddings) and their links. Returns, per incident,
    the references that matched nothing, so callers can reject bad input."""
    embedder = embedder or store_embedder(db)
    DIM = dim(embedder)
    vecs = embed_with(embedder, [incident_text(i) for i in incidents]) if incidents else []
    rows = [{**{k: i.get(k, "") for k in ("id", "severity", "opened", "title", "summary", "root_cause", "resolution")},
             "refs": i.get("refs", []), "vec": v} for i, v in zip(incidents, vecs)]
    db.execute(f"""UNWIND $rows AS r
                  CREATE (i:Incident {{id: r.id, severity: r.severity, opened: r.opened, title: r.title,
                                       summary: r.summary, root_cause: r.root_cause, resolution: r.resolution,
                                       refs: r.refs}})
                  SET i.embedding = vector(r.vec, {DIM}, FLOAT32)""", {"rows": rows})
    missing = {}
    for key, match, rel in INCIDENT_LINKS:
        refs = [{"a": i["id"], "b": v} for i in incidents for v in i.get(key, [])]
        made = [dict(r) for r in db.execute(
            f"UNWIND $rows AS r MATCH (i:Incident {{id: r.a}}) {match} CREATE (i)-[:{rel}]->(x) RETURN DISTINCT r.a AS a, r.b AS b",
            {"rows": refs})]
        for ref in refs:
            if {"a": ref["a"], "b": ref["b"]} not in made:
                missing.setdefault(ref["a"], []).append(f"{key}={ref['b']}")
    return missing


def _pairs(edges):
    return [{"a": a, "b": b} for a, b in sorted(edges)]


def write_graph(store: Path, repo: Path, code: CodeGraph, as_of: datetime, commits, incidents,
                embedder: str = "hash") -> dict:
    store.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", ".wal", "-shm"):
        p = Path(str(store) + suffix)
        if p.exists():
            p.unlink()

    db = connect(store, read_only=False)
    run = db.execute
    for stmt in SCHEMA + [VECTOR_INDEX % dim(embedder)]:
        run(stmt)
    # All data goes in as ONE transaction: a failed seed leaves no half-built graph.
    db.autocommit = False

    run("UNWIND $rows AS r CREATE (m:Module) SET m = r", {"rows": list(code.modules.values())})
    run("UNWIND $rows AS r CREATE (f:Function) SET f = r", {"rows": list(code.functions.values())})
    run("UNWIND $rows AS r CREATE (e:Endpoint) SET e = r", {"rows": list(code.endpoints.values())})
    run("UNWIND $rows AS r CREATE (t:Test) SET t = r", {"rows": list(code.tests.values())})

    run("MATCH (m:Module), (f:Function) WHERE f.module = m.path CREATE (m)-[:DEFINES]->(f)")
    run("MATCH (m:Module), (e:Endpoint) WHERE e.module = m.path CREATE (m)-[:EXPOSES]->(e)")
    run("UNWIND $rows AS r MATCH (a:Module {path: r.a}), (b:Module {path: r.b}) CREATE (a)-[:DEPENDS_ON]->(b)",
        {"rows": _pairs(code.depends_on)})
    run("UNWIND $rows AS r MATCH (a:Function {id: r.a}), (b:Function {id: r.b}) CREATE (a)-[:CALLS]->(b)",
        {"rows": _pairs(code.calls)})
    run("UNWIND $rows AS r MATCH (e:Endpoint {id: r.a}), (f:Function {id: r.b}) CREATE (e)-[:HANDLED_BY]->(f)",
        {"rows": _pairs(code.handled_by)})
    run("UNWIND $rows AS r MATCH (t:Test {id: r.a}), (f:Function {id: r.b}) CREATE (t)-[:COVERS]->(f)",
        {"rows": _pairs(code.covers)})

    commit_rows, touch_rows = [], []
    for c in commits:
        ts = _parse_ts(c["date"])
        commit_rows.append({
            "sha": c["sha"], "short": c["sha"][:7], "author": c["author"], "message": c["message"],
            "ts": ts.isoformat(), "days_ago": max(0, (as_of - ts).days),
        })
        for path, (added, deleted) in c["files"].items():
            touch_rows.append({"sha": c["sha"], "path": path, "added": added, "deleted": deleted})
    run("""UNWIND $rows AS r
           CREATE (c:Commit {sha: r.sha, short: r.short, message: r.message, days_ago: r.days_ago,
                             ts: datetime(r.ts)})
           MERGE (p:Person {name: r.author})
           CREATE (c)-[:AUTHORED_BY]->(p)""", {"rows": commit_rows})
    run("""UNWIND $rows AS r
           MATCH (m:Module {path: r.path}), (c:Commit {sha: r.sha})
           CREATE (m)-[:TOUCHED_BY {added: r.added, deleted: r.deleted}]->(c)""", {"rows": touch_rows})

    write_incidents(db, incidents, embedder)

    run("CREATE (:Snapshot {repo: $repo, as_of: datetime($as_of), source: 'relate-guard seed', embedder: $emb})",
        {"repo": repo.as_posix(), "as_of": as_of.isoformat(), "emb": embedder})

    db.commit()
    db.autocommit = True
    counts = {r["label"]: r["n"] for r in db.execute(
        "MATCH (n) UNWIND labels(n) AS label RETURN label, count(*) AS n ORDER BY label")}
    rels = {r["type"]: r["n"] for r in db.execute(
        "MATCH ()-[r]->() RETURN type(r) AS type, count(*) AS n ORDER BY type")}
    db.close()
    return {"nodes": counts, "relationships": rels}


_RENAME = re.compile(r"\{([^{}]*) => ([^{}]*)\}")


def _follow_moves(commits, current: set):
    """Map each historical path in the history onto today's file, so a module that
    moved (requests/ -> src/requests/) keeps its whole history. Handles git's
    `{old => new}` rename notation, then falls back to a unique suffix match."""
    by_suffix = {}
    for path in current:
        parts = path.split("/")
        for i in range(len(parts)):
            by_suffix.setdefault("/".join(parts[i:]), set()).add(path)
    for c in commits:
        files = {}
        for path, stat in c["files"].items():
            path = _RENAME.sub(lambda m: m.group(2), path).replace("//", "/").strip("/")
            if path not in current:
                hits = by_suffix.get(path) or by_suffix.get("/".join(path.split("/")[1:])) or set()
                if len(hits) == 1:
                    path = next(iter(hits))
            prev = files.get(path, [0, 0])
            files[path] = [prev[0] + stat[0], prev[1] + stat[1]]
        c["files"] = files


def seed(store: Path, repo: Path, history: Path | None, use_git: bool, incidents_path: Path | None,
         max_commits: int = 500, embedder: str = "hash") -> dict:
    code = scan_code(repo)
    if use_git:
        as_of, commits = load_history_git(repo, max_commits)
    else:
        as_of, commits = load_history_json(history / "commits.json")
    _follow_moves(commits, set(code.modules) | {t["file"] for t in code.tests.values()})
    incidents = load_incidents(incidents_path or (history / "incidents.json" if history else Path("-")))
    if use_git:
        incidents += incidents_from_git(repo, commits, code, max_commits)
    return write_graph(store, repo, code, as_of, commits, incidents, embedder)
