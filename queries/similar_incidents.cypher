// name: similar_incidents
// purpose: Hybrid search. A vector index ranks past incidents by symptom text, then graph hops add cause, fix, guarding tests, and recent commits on the affected modules (a known incident regressing?).
// params: $vector (embedding of the symptom; the CLI computes it with relate_guard/embed.py), $k, $days
MATCH (i:Incident)
SEARCH i IN (VECTOR INDEX incident_embedding FOR $vector LIMIT $k) SCORE AS score
WITH i, score
OPTIONAL MATCH (i)-[:CAUSED_BY]->(cause:Commit)
OPTIONAL MATCH (i)-[:RESOLVED_BY]->(fix:Commit)
OPTIONAL MATCH (i)-[:REGRESSION_TEST]->(t:Test)
OPTIONAL MATCH (i)-[:AFFECTED]->(m:Module)
OPTIONAL MATCH (m)-[:TOUCHED_BY]->(recent:Commit)
  WHERE recent.days_ago <= $days AND NOT (i)-[:RESOLVED_BY|CAUSED_BY]->(recent)
RETURN i.id AS incident, round(score, 3) AS similarity, i.severity AS severity, i.title AS title,
       i.root_cause AS root_cause, i.resolution AS resolution,
       collect(DISTINCT m.path) AS modules,
       collect(DISTINCT cause.short + ' ' + cause.message) AS caused_by,
       collect(DISTINCT fix.short + ' ' + fix.message) AS resolved_by,
       collect(DISTINCT t.id) AS regression_tests,
       collect(DISTINCT recent.short + ' (' + toString(recent.days_ago) + 'd ago) ' + recent.message) AS recent_changes_on_affected_modules
ORDER BY similarity DESC;
