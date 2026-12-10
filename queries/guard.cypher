// name: guard
// purpose: Risk features for a pre-edit guardrail on one module. The score is computed from these in relate_guard/risk.py.
// params: $path, $days
MATCH (target:Module {path: $path})
CALL { WITH target OPTIONAL MATCH (target)<-[:DEPENDS_ON*1..8]-(d:Module) RETURN count(DISTINCT d) AS dependents }
CALL {
  WITH target
  OPTIONAL MATCH (e:Endpoint)-[:HANDLED_BY]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(target)
  RETURN collect(DISTINCT e.id) AS endpoints
}
CALL {
  WITH target
  OPTIONAL MATCH (t:Test)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(target)
  RETURN collect(DISTINCT t.id) AS tests
}
CALL {
  WITH target
  OPTIONAL MATCH (target)-[:DEFINES]->(f:Function)
  RETURN count(f) AS functions,
         collect(CASE WHEN NOT EXISTS { (f)<-[:CALLS*0..8]-(:Function)<-[:COVERS]-(:Test) } THEN f.name END) AS untested
}
CALL {
  WITH target
  OPTIONAL MATCH (target)<-[:AFFECTED]-(i:Incident)
  RETURN collect(DISTINCT i.id + ' (' + i.severity + ') ' + i.title) AS incidents
}
CALL {
  WITH target
  OPTIONAL MATCH (target)-[:TOUCHED_BY]->(c:Commit)
  WHERE c.days_ago <= $days
  RETURN count(DISTINCT c) AS recent_commits
}
CALL {
  WITH target
  OPTIONAL MATCH (target)-[:TOUCHED_BY]->(:Commit)-[:AUTHORED_BY]->(p:Person)
  WITH p, count(*) AS n ORDER BY n DESC, p.name
  RETURN collect(p.name)[0..3] AS experts
}
RETURN target.path AS module, dependents, endpoints, tests, functions, untested, incidents, recent_commits, experts;
