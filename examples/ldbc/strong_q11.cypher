MATCH (country:Country {name: $country})
MATCH (a:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(country)
MATCH (a)-[k1:KNOWS]-(b:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(country)
WHERE a.id < b.id
  AND k1.creationDate >= $startDate AND k1.creationDate <= $endDate
MATCH (b)-[k2:KNOWS]-(c:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(country)
WHERE b.id < c.id
  AND k2.creationDate >= $startDate AND k2.creationDate <= $endDate
MATCH (a)-[k3:KNOWS]-(c)
WHERE k3.creationDate >= $startDate AND k3.creationDate <= $endDate
WITH DISTINCT a, b, c
RETURN count(*) AS count
