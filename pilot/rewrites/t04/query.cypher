MATCH (country:Country {name: $country})<-[:IS_PART_OF]-(:City)<-[:IS_LOCATED_IN]-(a:Person)
MATCH (country)<-[:IS_PART_OF]-(:City)<-[:IS_LOCATED_IN]-(b:Person)
MATCH (country)<-[:IS_PART_OF]-(:City)<-[:IS_LOCATED_IN]-(c:Person)
WHERE id(a) < id(b) AND id(b) < id(c)
  AND EXISTS { MATCH (a)-[ab:KNOWS]-(b) WHERE ab.creationDate >= datetime($startDate) AND ab.creationDate <= datetime($endDate) }
  AND EXISTS { MATCH (b)-[bc:KNOWS]-(c) WHERE bc.creationDate >= datetime($startDate) AND bc.creationDate <= datetime($endDate) }
  AND EXISTS { MATCH (c)-[ca:KNOWS]-(a) WHERE ca.creationDate >= datetime($startDate) AND ca.creationDate <= datetime($endDate) }
RETURN count(*) AS count
