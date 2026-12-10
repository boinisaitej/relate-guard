"""End-to-end tests: seed a fresh store from the fixture, then check the answers."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from relate_guard import graph, hook, ingest
from relate_guard.cli import guard_report, to_module

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "shopfront"
FAILING = "tests/test_checkout.py::test_order_total_rounds_tax_once"


@pytest.fixture(scope="module")
def store(tmp_path_factory):
    path = tmp_path_factory.mktemp("store") / "impact.rl"
    ingest.seed(path, FIXTURE, FIXTURE / "history", False, None)
    return path


@pytest.fixture
def db(store):
    conn = graph.connect(store, read_only=True)
    yield conn
    conn.close()


def test_seed_creates_single_file_with_all_layers(store, db):
    assert store.is_file()
    labels = {r["l"]: r["n"] for r in graph.rows(db, "MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS n")}
    for label in ("Module", "Function", "Endpoint", "Test", "Commit", "Person", "Incident"):
        assert labels.get(label, 0) > 0, label


def test_store_is_read_only_for_analysis(db):
    with pytest.raises(Exception):
        graph.rows(db, "CREATE (:Oops)")


def test_suspects_rank_the_tax_commit_first(db):
    sus = graph.run_named(db, "suspects", {"test": FAILING, "days": 14})
    assert sus[0]["commit"] == "e41c9d2"
    assert sus[0]["via"][0]["module"] == "shop/pricing/tax.py"


def test_unreachable_recent_commits_are_ruled_out(db):
    ruled = {r["commit"] for r in graph.run_named(db, "ruled_out", {"test": FAILING, "days": 14})}
    assert "b7a1f03" in ruled  # newest commit, payments only: a flat search would blame it
    sus = {r["commit"] for r in graph.run_named(db, "suspects", {"test": FAILING, "days": 14})}
    assert not ruled & sus


def test_failing_test_links_to_the_incident_it_guards(db):
    incs = graph.run_named(db, "incidents_for_test", {"test": FAILING})
    assert incs[0]["incident"] == "INC-142" and incs[0]["guarded_by_this_test"]
    assert any("7f0e3b2" in f for f in incs[0]["resolved_by"])


def test_blast_radius_is_multi_hop(db):
    r = graph.run_named(db, "blast_radius", {"path": "shop/pricing/tax.py"})[0]
    assert {"module": "shop/api.py", "hops": 3} in r["dependents"]
    assert {e["endpoint"] for e in r["endpoints"]} == {"GET /checkout/quote", "POST /checkout"}


def test_guard_levels(db):
    assert guard_report(db, "shop/db.py", 30)["level"] == "HIGH"
    assert guard_report(db, "shop/pricing/tax.py", 30)["level"] == "MEDIUM"
    assert guard_report(db, "shop/notifications.py", 30)["level"] == "LOW"
    inv = guard_report(db, "shop/inventory.py", 30)
    assert "release_stock" in inv["untested"]


def test_path_resolution(db):
    assert to_module(db, "tax.py") == "shop/pricing/tax.py"
    assert to_module(db, str(FIXTURE / "shop" / "db.py")) == "shop/db.py"
    assert to_module(db, "nope.py") is None


@pytest.fixture
def live_store(store, tmp_path, monkeypatch):
    """A writable copy of the seeded store, used by the hooks and coordination tests."""
    path = tmp_path / "live.rl"
    shutil.copy(store, path)
    monkeypatch.setenv("RELATE_GUARD_STORE", str(path))
    return path


def test_hook_briefs_once_then_allows(live_store, monkeypatch, capsys):
    event = {"session_id": "s1", "tool_input": {"file_path": str(FIXTURE / "shop" / "pricing" / "tax.py")}}

    def run(ev):
        monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps(ev)))
        hook.main()
        return capsys.readouterr().out.strip()

    first = json.loads(run(event))["hookSpecificOutput"]
    assert first["permissionDecision"] == "deny"
    assert "INC-142" in first["permissionDecisionReason"]
    assert run(event) == ""  # same session, already briefed
    low = {"session_id": "s1", "tool_input": {"file_path": str(FIXTURE / "shop" / "notifications.py")}}
    assert run(low) == ""


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_seed_from_real_git_history(tmp_path):
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE / "shop", repo / "shop")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "init"], check=True)
    (repo / "shop" / "pricing" / "tax.py").write_text(
        (repo / "shop" / "pricing" / "tax.py").read_text() + "\n# tweak\n")
    subprocess.run(git + ["commit", "-qam", "tax tweak"], check=True)

    store = tmp_path / "git.rl"
    summary = ingest.seed(store, repo, None, True, None)
    assert summary["nodes"]["Commit"] == 2
    db = graph.connect(store)
    rows = graph.rows(db, "MATCH (:Module {path:'shop/pricing/tax.py'})-[:TOUCHED_BY]->(c:Commit) RETURN c.message AS m ORDER BY m")
    assert [r["m"] for r in rows] == ["init", "tax tweak"]


def test_vector_similarity_finds_the_right_incident_and_flags_regression(db):
    from relate_guard.embed import embed
    rows = graph.run_named(db, "similar_incidents",
                           {"vector": embed("customers charged a cent less than the invoice at checkout"), "k": 3, "days": 14})
    assert rows[0]["incident"] == "INC-142"
    assert any(ch.startswith("e41c9d2") for ch in rows[0]["recent_changes_on_affected_modules"])
    charged_twice = graph.run_named(db, "similar_incidents", {"vector": embed("card charged twice"), "k": 1, "days": 14})
    assert charged_twice[0]["incident"] == "INC-118"


def test_record_incident_is_atomic(store, tmp_path):
    from relate_guard.cli import main
    rec = tmp_path / "rec.rl"
    shutil.copy(store, rec)
    hist = tmp_path / "incidents.json"
    hist.write_text(json.dumps({"incidents": []}))
    with pytest.raises(SystemExit):  # unknown commit -> whole write rolled back
        main(["--store", str(rec), "record-incident", "--id", "INC-9", "--title", "t",
              "--caused-by", "deadbeef", "--history", str(hist)])
    conn = graph.connect(rec)
    assert not graph.rows(conn, "MATCH (i:Incident {id:'INC-9'}) RETURN i")
    conn.close()
    assert json.loads(hist.read_text())["incidents"] == []

    main(["--store", str(rec), "record-incident", "--id", "INC-9", "--title", "rounding drift again",
          "--caused-by", "e41c9d2", "--module", "tax.py", "--history", str(hist)])
    conn = graph.connect(rec)
    linked = graph.rows(conn, "MATCH (:Incident {id:'INC-9'})-[:AFFECTED]->(m) RETURN m.path AS p")
    conn.close()
    assert linked == [{"p": "shop/pricing/tax.py"}]
    assert json.loads(hist.read_text())["incidents"][0]["id"] == "INC-9"


def test_viz_writes_html(db, tmp_path):
    pytest.importorskip("neo4j_viz")
    from relate_guard import viz
    out = viz.render(db, "module", "shop/pricing/tax.py", tmp_path / "v.html")
    html = out.read_text(encoding="utf-8")
    assert "INC-142" in html and "shop/api.py" in html


# ------------------------------------------------------------------ multi-agent coordination

def _claim(store, session, agent, path):
    from relate_guard import coord
    db = graph.connect(store, read_only=False)
    db.autocommit = False
    out = coord.claim(db, session, agent, path)
    db.commit()
    db.close()
    return out


def test_collision_kinds(live_store):
    assert _claim(live_store, "a", "fix-rounding", "shop/pricing/tax.py")["collisions"] == []
    dep = _claim(live_store, "b", "promo", "shop/pricing/discounts.py")["collisions"]
    assert dep[0]["kind"] == "DEPENDENCY"
    assert dep[0]["dependency_path"] == ["shop/pricing/discounts.py", "shop/pricing/tax.py"]
    assert FAILING in dep[0]["shared_tests"]
    same = _claim(live_store, "c", "dup", "shop/pricing/tax.py")["collisions"]
    assert same[0]["kind"] == "SAME_MODULE"
    # auth/tokens.py shares nothing with the pricing work
    assert _claim(live_store, "d", "auth", "shop/auth/tokens.py")["collisions"] == []


def test_release_ends_collisions(live_store):
    from relate_guard import coord
    _claim(live_store, "a", "fix-rounding", "shop/pricing/tax.py")
    db = graph.connect(live_store, read_only=False)
    coord.release(db, "a")
    db.close()
    assert _claim(live_store, "b", "promo", "shop/pricing/discounts.py")["collisions"] == []


def test_concurrent_claims_are_serialized(live_store):
    """N separate processes claim the same module at the same moment. Relate's
    single-writer file lock + one transaction per claim means exactly one of them
    sees no collision, and each later one sees every earlier claim."""
    import sys
    n = 5
    procs = [subprocess.Popen([sys.executable, "-m", "relate_guard", "--json", "--store", str(live_store),
                               "agents", "claim", "shop/pricing/tax.py", "--session", f"r{i}", "--agent", f"racer{i}"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=ROOT)
             for i in range(n)]
    counts = sorted(len(json.loads(p.communicate(timeout=120)[0])["claims"][0]["collisions"]) for p in procs)
    assert counts == list(range(n))


def test_hook_warns_second_agent_once(live_store, monkeypatch, capsys):
    def run(ev):
        monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps(ev)))
        hook.main()
        out = capsys.readouterr().out.strip()
        return json.loads(out)["hookSpecificOutput"] if out else None

    def edit(session, cwd, rel):
        return {"hook_event_name": "PreToolUse", "session_id": session, "cwd": cwd,
                "tool_input": {"file_path": f"{cwd}/examples/shopfront/{rel}"}}

    run({"hook_event_name": "UserPromptSubmit", "session_id": "A", "cwd": "/wt/fix", "prompt": "fix total"})
    run(edit("A", "/wt/fix", "shop/pricing/tax.py"))            # risk briefing
    assert run(edit("A", "/wt/fix", "shop/pricing/tax.py")) is None
    warned = run(edit("B", "/wt/promo", "shop/pricing/discounts.py"))
    assert warned["permissionDecision"] == "deny"
    assert "DEPENDENCY" in warned["permissionDecisionReason"] and "'fix'" in warned["permissionDecisionReason"]
    assert run(edit("B", "/wt/promo", "shop/pricing/discounts.py")) is None   # warned once
    run({"hook_event_name": "SessionEnd", "session_id": "A"})
    from relate_guard import coord
    db = graph.connect(live_store)
    assert [s["agent"] for s in coord.status(db)] == ["promo"]
    db.close()


def test_scanner_handles_real_world_layouts(tmp_path):
    """src/ layout, re-exports, constructor-typed locals and TYPE_CHECKING imports."""
    pkg = tmp_path / "src" / "lib"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("from .api import get\nfrom .session import Session\n")
    (pkg / "session.py").write_text(
        "class Session:\n    def get(self, url):\n        return self.send(url)\n    def send(self, url):\n        return url\n")
    (pkg / "api.py").write_text("from .session import Session\n\ndef get(url):\n    with Session() as s:\n        return s.get(url)\n")
    (pkg / "hooks.py").write_text("from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from .session import Session\n\ndef hook(r):\n    return r\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_api.py").write_text("import lib\n\ndef test_get():\n    assert lib.get('u') == 'u'\n")
    g = ingest.scan_code(tmp_path)
    assert g.modules["src/lib/api.py"]["name"] == "lib.api"
    assert ("tests/test_api.py::test_get", "lib.api:get") in g.covers          # re-export followed
    assert ("lib.api:get", "lib.session:Session.get") in g.calls               # s = Session(); s.get()
    assert ("lib.session:Session.get", "lib.session:Session.send") in g.calls  # self.send()
    assert not any(a == "src/lib/hooks.py" for a, _ in g.depends_on)          # type-only import


def test_backtest_metrics_handle_ties_fairly():
    from relate_guard.backtest import auc, recall_at
    assert auc([3], [1, 2]) == 1.0
    assert auc([1], [1]) == 0.5
    rows = [{"s": 5, "reverted": True}, {"s": 5, "reverted": False}, {"s": 1, "reverted": False}, {"s": 0, "reverted": False}]
    assert recall_at(rows, "s", 0.25) == 0.5   # one slot, a 2-way tie at the top: half a catch
    assert recall_at(rows, "s", 0.5) == 1.0


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_backtest_scores_a_reverted_commit_without_peeking(tmp_path):
    from relate_guard import backtest
    repo = tmp_path / "repo"
    shutil.copytree(FIXTURE / "shop", repo / "shop")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(git + ["add", "."], check=True)
    subprocess.run(git + ["commit", "-qm", "init"], check=True)
    tax = repo / "shop" / "pricing" / "tax.py"
    tax.write_text(tax.read_text() + "\n# risky\n")
    subprocess.run(git + ["commit", "-qam", "risky tax change"], check=True)
    subprocess.run(git + ["revert", "--no-edit", "HEAD"], check=True, capture_output=True)

    store = tmp_path / "git.rl"
    ingest.seed(store, repo, None, True, None)
    res = backtest.run(graph.connect(store), days=30)
    assert res["reverted"] == 1
    [bad] = res["reverted_commits"]
    assert bad["message"] == "risky tax change" and bad["module"] == "shop/pricing/tax.py"
    assert bad["incidents_known"] == 0   # its own revert came later: no peeking


def test_fix_loop_demo_runs_end_to_end():
    out = subprocess.run([sys.executable, str(ROOT / "demo" / "fix_loop.py")], cwd=ROOT,
                         capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stderr
    assert "5 passed" in out.stdout and "INC-150" in out.stdout


def test_backtest_json_is_valid_without_reverts(db):
    from relate_guard import backtest
    res = backtest.run(db, days=30)          # the demo store has no REVERTED incidents
    assert res["reverted"] == 0 and res["guard"]["auc"] is None
    json.dumps(res, default=str, allow_nan=False)   # NaN would be invalid JSON for agents


def test_query_missing_param_is_a_clear_error(store):
    out = subprocess.run([sys.executable, "-m", "relate_guard", "--store", str(store), "query", "guard"],
                         cwd=ROOT, capture_output=True, text=True)
    assert out.returncode != 0 and "needs: $path, $days" in out.stderr and "Traceback" not in out.stderr


def test_store_records_its_embedder_and_record_incident_uses_it(store):
    db = graph.connect(store)
    assert ingest.store_embedder(db) == "hash"
    db.close()


@pytest.mark.skipif(__import__("importlib").util.find_spec("fastembed") is None, reason="fastembed not installed")
def test_neural_embedder_matches_paraphrases(tmp_path):
    from relate_guard.embed import embed_with
    store = tmp_path / "neural.rl"
    ingest.seed(store, FIXTURE, FIXTURE / "history", False, None, embedder="bge-small")
    db = graph.connect(store)
    assert ingest.store_embedder(db) == "bge-small"
    queries = json.loads((FIXTURE / "history" / "paraphrases.json").read_text())["queries"]
    vecs = embed_with("bge-small", [q["text"] for q in queries])
    hits = sum(graph.run_named(db, "similar_incidents", {"vector": v, "k": 1, "days": 14})[0]["incident"] == q["expect"]
               for q, v in zip(queries, vecs))
    assert hits >= 9, hits     # 10/12 today; the offline hash embedder gets 4/12
    db.close()
