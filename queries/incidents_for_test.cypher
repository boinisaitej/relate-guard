// name: incidents_for_test
// purpose: Past incidents related to a failing test: incidents it was written to guard, plus incidents on any module it reaches.
// params: $test
MATCH (t:Test {id: $test})
OPTIONAL MATCH (t)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(:Module)<-[:AFFECTED]-(up:Incident)
WITH t, collect(DISTINCT up) AS upstream
OPTIONAL MATCH (t)<-[:REGRESSION_TEST]-(guarded:Incident)
WITH t, upstream, collect(DISTINCT guarded) AS guarded
UNWIND upstream + guarded AS i
WITH DISTINCT t, i, i IN guarded AS guarded_by_this_test
OPTIONAL MATCH (i)-[:CAUSED_BY]->(cause:Commit)
OPTIONAL MATCH (i)-[:RESOLVED_BY]->(fix:Commit)
OPTIONAL MATCH (i)-[:AFFECTED]->(m:Module)
RETURN i.id AS incident, i.severity AS severity, i.title AS title, guarded_by_this_test,
       i.root_cause AS root_cause, i.resolution AS resolution,
       collect(DISTINCT m.path) AS modules,
       collect(DISTINCT cause.short + ' ' + cause.message) AS caused_by,
       collect(DISTINCT fix.short + ' ' + fix.message) AS resolved_by
ORDER BY guarded_by_this_test DESC, severity, incident;
