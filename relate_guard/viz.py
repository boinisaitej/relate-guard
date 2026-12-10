"""Interactive HTML views of a blast radius or a triage subgraph (relate.viz + neo4j-viz).

    pip install neo4j-viz
    python -m relate_guard viz module shop/pricing/tax.py   -> demo/blast_radius_tax.html
    python -m relate_guard viz test test_order_total_rounds_tax_once
"""
from __future__ import annotations

from pathlib import Path

from relate_guard import graph

CAPTIONS = {"AgentSession": "agent", "Module": "path", "Function": "name", "Endpoint": "id", "Test": "name", "Commit": "short",
            "Incident": "id", "Person": "name"}

MODULE_VIEW = [
    "MATCH p = (:Module {path: $key})<-[:DEPENDS_ON*1..8]-(:Module) RETURN p",
    "MATCH p = (:Endpoint)-[:HANDLED_BY]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(:Module {path: $key}) RETURN p",
    "MATCH p = (:Test)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(:Module {path: $key}) RETURN p",
    "MATCH p = (:Incident)-[:AFFECTED]->(:Module {path: $key}) RETURN p",
    "MATCH p = (:Module {path: $key})-[:TOUCHED_BY]->(c:Commit)-[:AUTHORED_BY]->(:Person) WHERE c.days_ago <= 30 RETURN p",
]
TEST_VIEW = [
    "MATCH p = (:Test {id: $key})-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(m:Module) RETURN p",
    """MATCH (:Test {id: $key})-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(m:Module)
       MATCH p = (m)-[:TOUCHED_BY]->(c:Commit) WHERE c.days_ago <= 14 RETURN DISTINCT p""",
    "MATCH p = (:Test {id: $key})<-[:REGRESSION_TEST]-(:Incident)-[:CAUSED_BY|RESOLVED_BY]->(:Commit) RETURN p",
    "MATCH p = (:Test {id: $key})<-[:REGRESSION_TEST]-(:Incident)-[:AFFECTED]->(:Module) RETURN p",
]

AGENTS_VIEW = [
    "MATCH p = (s:AgentSession {status: 'active'})-[:CLAIMS]->(:Module) RETURN p",
    """MATCH (s1:AgentSession {status: 'active'})-[:CLAIMS]->(m1:Module), (s2:AgentSession {status: 'active'})-[:CLAIMS]->(m2:Module)
       WHERE s1 <> s2 AND m1 <> m2
       MATCH p = shortestPath((m1)-[:DEPENDS_ON*1..8]->(m2)) RETURN p""",
    """MATCH (s1:AgentSession {status: 'active'})-[:CLAIMS]->(m1:Module), (s2:AgentSession {status: 'active'})-[:CLAIMS]->(m2:Module)
       WHERE s1 <> s2
       MATCH (t:Test)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(m1)
       WHERE EXISTS { (t)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(m2) }
       WITH DISTINCT t, m1
       MATCH p = (t)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(m1) RETURN p""",
]

VIEWS = {"module": MODULE_VIEW, "test": TEST_VIEW, "agents": AGENTS_VIEW}


def render(db, kind: str, key: str, out: Path) -> Path:
    from relate.viz import to_visualization_graph

    rows = []
    for q in VIEWS[kind]:
        rows += [dict(r) for r in db.execute(q, {"key": key})]
    vg = to_visualization_graph(rows, node_caption=CAPTIONS)
    for node in vg.nodes:
        node.properties.pop("embedding", None)  # 256 floats per incident: not useful in the view
        labels = node.properties.get("labels") or []
        label = labels[0] if labels else None
        node.size = 30 if label in ("Module", "Incident", "Test") and str(key) in str(node.caption) else 18
    html = vg.render(height="900px", theme="dark")
    out.parent.mkdir(parents=True, exist_ok=True)
    title = f"relate-guard · {kind} · {key}"
    out.write_text(f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{title}</title></head>"
                   f"<body style='background:#0d1117;color:#e6edf3;font-family:system-ui;margin:16px'>"
                   f"<h2 style='margin:4px 0'>{title}</h2><p style='margin:0 0 8px;color:#8b949e'>Generated from store/code_impact.rl with relate.viz + neo4j-viz. Colours by label (legend bottom-left); drag, zoom, click a node for its properties.</p>"
                   f"{html.data}</body></html>", encoding="utf-8")
    return out
