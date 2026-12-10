// name: incidents_for_module
// purpose: Past incidents on this module or its graph neighbours (2 DEPENDS_ON hops, either direction), with cause and fix.
// params: $path
MATCH (target:Module {path: $path})
MATCH (target)-[:DEPENDS_ON*0..2]-(m:Module)<-[:AFFECTED]-(i:Incident)
WITH i, collect(DISTINCT m.path) AS via_modules
OPTIONAL MATCH (i)-[:CAUSED_BY]->(cause:Commit)
OPTIONAL MATCH (i)-[:RESOLVED_BY]->(fix:Commit)
OPTIONAL MATCH (i)-[:REGRESSION_TEST]->(rt:Test)
RETURN i.id AS incident, i.severity AS severity, i.title AS title, i.root_cause AS root_cause,
       i.resolution AS resolution, via_modules,
       collect(DISTINCT cause.short + ' ' + cause.message) AS caused_by,
       collect(DISTINCT fix.short + ' ' + fix.message) AS resolved_by,
       collect(DISTINCT rt.id) AS regression_tests
ORDER BY severity, incident;
