// name: suspects
// purpose: A test is failing. Which recent commits touched code it actually reaches (multi-hop through CALLS)? Ranked.
// params: $test (test id, e.g. 'tests/test_checkout.py::test_order_total_rounds_tax_once'), $days (lookback window)
MATCH (t:Test {id: $test})-[:COVERS]->(entry:Function)
MATCH call = (entry)-[:CALLS*0..8]->(f:Function)<-[:DEFINES]-(m:Module)
// length(call) = CALLS hops + the DEFINES edge = hops from the test itself (test -> entry counts as 1)
WITH m, min(length(call)) AS hops, collect(DISTINCT f.name) AS reached
MATCH (m)-[touch:TOUCHED_BY]->(c:Commit)-[:AUTHORED_BY]->(p:Person)
WHERE c.days_ago <= $days
WITH c, p, m, hops, reached, touch, COUNT { (m)<-[:AFFECTED]-(:Incident) } AS module_incidents
WITH c, p,
     collect({module: m.path, hops: hops, functions: reached, churn: touch.added + touch.deleted,
              past_incidents_on_module: module_incidents}) AS via,
     min(hops) AS min_hops, max(module_incidents) AS incident_hits
RETURN c.short AS commit, c.message AS message, p.name AS author, c.days_ago AS days_ago,
       min_hops AS hops, via,
       round(100.0 / (1 + c.days_ago) + 30.0 / min_hops + 15.0 * incident_hits) AS score
ORDER BY score DESC, days_ago ASC;
