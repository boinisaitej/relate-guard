// name: ruled_out
// purpose: Recent commits that a flat "what changed lately?" search would blame, but which the graph proves cannot reach the failing test.
// params: $test, $days
MATCH (t:Test {id: $test})
MATCH (c:Commit)<-[:TOUCHED_BY]-(m:Module)
WHERE c.days_ago <= $days
  AND NOT EXISTS { (t)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(m) }
RETURN c.short AS commit, c.message AS message, c.days_ago AS days_ago, collect(m.path) AS modules
ORDER BY days_ago;
