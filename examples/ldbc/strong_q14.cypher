MATCH (:Country {name: $country1})<-[:IS_PART_OF]-(city1:City)
CALL {
  WITH city1
  MATCH (city1)<-[:IS_LOCATED_IN]-(person1:Person)-[:KNOWS]-(person2:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(:Country {name: $country2})
  WITH person1, person2,
       CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Comment)-[:REPLY_OF]->(:Message)-[:HAS_CREATOR]->(person2) } THEN 4 ELSE 0 END +
       CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Message)<-[:REPLY_OF]-(:Comment)-[:HAS_CREATOR]->(person2) } THEN 1 ELSE 0 END +
       CASE WHEN EXISTS { (person1)-[:LIKES]->(:Message)-[:HAS_CREATOR]->(person2) } THEN 10 ELSE 0 END +
       CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Message)<-[:LIKES]-(person2) } THEN 1 ELSE 0 END AS score
  RETURN person1, person2, score
  ORDER BY score DESC, person1.id ASC, person2.id ASC
  LIMIT 1
}
RETURN person1.id, person2.id, city1.name, score
ORDER BY score DESC, person1.id ASC, person2.id ASC
LIMIT 100
