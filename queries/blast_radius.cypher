// name: blast_radius
// purpose: Before editing a module: who depends on it, which endpoints and tests reach it, and through which call chain.
// params: $path (module path, e.g. 'shop/pricing/tax.py')
MATCH (target:Module {path: $path})
CALL {
  WITH target
  OPTIONAL MATCH dep = (target)<-[:DEPENDS_ON*1..8]-(d:Module)
  WITH d, min(length(dep)) AS hops
  ORDER BY hops, d.path
  RETURN collect(CASE WHEN d IS NULL THEN null ELSE {module: d.path, hops: hops} END) AS dependents
}
CALL {
  WITH target
  OPTIONAL MATCH chain = (e:Endpoint)-[:HANDLED_BY]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(target)
  WITH e, chain ORDER BY length(chain)
  WITH e, head(collect([n IN nodes(chain) WHERE n:Function | n.name])) AS via
  ORDER BY e.id
  RETURN collect(CASE WHEN e IS NULL THEN null ELSE {endpoint: e.id, via: via} END) AS endpoints
}
CALL {
  WITH target
  OPTIONAL MATCH (t:Test)-[:COVERS]->(:Function)-[:CALLS*0..8]->(:Function)<-[:DEFINES]-(target)
  WITH DISTINCT t ORDER BY t.id
  RETURN collect(t.id) AS tests
}
RETURN target.path AS module, size(dependents) AS dependent_count, dependents, endpoints, tests;
