// name: schema
// purpose: What is in the store: every (label)-[TYPE]->(label) pattern with its count.
// params: (none)
MATCH (a)-[r]->(b)
RETURN labels(a)[0] AS from, type(r) AS rel, labels(b)[0] AS to, count(*) AS n
ORDER BY from, rel, to;
