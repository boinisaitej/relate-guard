// name: collisions
// purpose: Another live agent claims a module whose blast radius overlaps the one I am about to edit: same module, a DEPENDS_ON chain between them, or tests both edits can break.
// params: $session (my session id), $path (module I want to edit), $ttl_minutes (claims older than this are stale)
MATCH (mine:Module {path: $path})
MATCH (other:AgentSession)-[claim:CLAIMS]->(theirs:Module)
WHERE other.id <> $session AND other.status = 'active'
  AND other.last_seen >= datetime() - duration({minutes: $ttl_minutes})
CALL {
  WITH mine, theirs
  OPTIONAL MATCH p = shortestPath((mine)-[:DEPENDS_ON*1..8]->(theirs)) WHERE mine <> theirs
  OPTIONAL MATCH q = shortestPath((theirs)-[:DEPENDS_ON*1..8]->(mine)) WHERE mine <> theirs
  RETURN coalesce([n IN nodes(p) | n.path], [n IN nodes(q) | n.path]) AS dependency_path
}
CALL {
  WITH mine, theirs
  OPTIONAL MATCH (t:Test)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(mine)
  WITH theirs, t
  WHERE t IS NOT NULL AND EXISTS { (t)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(theirs) }
  RETURN collect(DISTINCT t.id) AS shared_tests
}
CALL {
  WITH mine, theirs
  OPTIONAL MATCH (e:Endpoint)-[:HANDLED_BY]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(mine)
  WITH theirs, e
  WHERE e IS NOT NULL AND EXISTS { (e)-[:HANDLED_BY]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(theirs) }
  RETURN collect(DISTINCT e.id) AS shared_endpoints
}
WITH other, theirs, mine, claim, dependency_path, shared_tests, shared_endpoints,
     CASE
       WHEN mine = theirs THEN 'SAME_MODULE'
       WHEN dependency_path IS NOT NULL THEN 'DEPENDENCY'
       WHEN size(shared_tests) > 0 THEN 'SHARED_TESTS'
     END AS kind
WHERE kind IS NOT NULL
RETURN other.id AS session, other.agent AS agent, other.task AS task, theirs.path AS their_module,
       kind, dependency_path, shared_tests, shared_endpoints, claim.last_at AS claimed_at
ORDER BY CASE kind WHEN 'SAME_MODULE' THEN 0 WHEN 'DEPENDENCY' THEN 1 ELSE 2 END, their_module;
