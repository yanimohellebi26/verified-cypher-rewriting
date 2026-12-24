MATCH (:Country {name: $country})<-[:IS_PART_OF]-(:City)<-[:IS_LOCATED_IN]-(p:Person)
WITH collect(p) AS persons
UNWIND persons AS a
MATCH (a)-[ab:KNOWS]-(b:Person)
WHERE id(a) < id(b)
  AND ab.creationDate >= datetime($startDate) AND ab.creationDate <= datetime($endDate)
  AND b IN persons
WITH DISTINCT persons, a, b
MATCH (b)-[bc:KNOWS]-(c:Person)
WHERE id(b) < id(c)
  AND bc.creationDate >= datetime($startDate) AND bc.creationDate <= datetime($endDate)
  AND c IN persons
WITH DISTINCT a, b, c
WHERE EXISTS { MATCH (c)-[ca:KNOWS]-(a) WHERE ca.creationDate >= datetime($startDate) AND ca.creationDate <= datetime($endDate) }
RETURN count(*) AS count
