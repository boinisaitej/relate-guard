// name: hotspots
// purpose: Rank every module by how dangerous it is to touch: fan-in, endpoints reached, incident history, churn.
// params: $days
MATCH (m:Module)
RETURN m.path AS module,
       COUNT { (m)<-[:DEPENDS_ON]-(:Module) } AS direct_dependents,
       COUNT { (e:Endpoint) WHERE EXISTS { (e)-[:HANDLED_BY]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(m) } } AS endpoints,
       COUNT { (m)<-[:AFFECTED]-(:Incident) } AS incidents,
       COUNT { (m)-[:TOUCHED_BY]->(c:Commit) WHERE c.days_ago <= $days } AS recent_commits,
       COUNT { (m)-[:DEFINES]->(f:Function) WHERE NOT EXISTS { (f)<-[:CALLS*0..8]-(:Function)<-[:COVERS]-(:Test) } } AS untested_functions
ORDER BY endpoints + incidents * 2 + direct_dependents DESC, module;
