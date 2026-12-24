Author: main assistant (the sub-agent's answer was blocked by a content filter). Written from query.cypher and plan.txt only;
the reference implementation of this question was not read.

### C1
Why: The plan computes the four EXISTS sub-scores (298M db hits) for all 11,659 friend pairs of each city and only afterwards checks that person2 lives in $country2; a DISTINCT barrier forces the cheap country filter before the expensive score. Duplicated pairs cannot change the per-city top-1 row, so DISTINCT is safe.
```cypher
MATCH (:Country {name: $country1})<-[:IS_PART_OF]-(city1:City)
CALL {
  WITH city1
  MATCH (city1)<-[:IS_LOCATED_IN]-(person1:Person)-[:KNOWS]-(person2:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(:Country {name: $country2})
  WITH DISTINCT person1, person2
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
```

### C2
Why: Same barrier, without the per-city subquery: find all qualifying pairs in one pass from $country2's side as well, score each pair once, and keep the first pair per city in sorted order.
```cypher
MATCH (:Country {name: $country1})<-[:IS_PART_OF]-(city1:City)<-[:IS_LOCATED_IN]-(person1:Person)-[:KNOWS]-(person2:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(:Country {name: $country2})
WITH DISTINCT city1, person1, person2
WITH city1, person1, person2,
     CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Comment)-[:REPLY_OF]->(:Message)-[:HAS_CREATOR]->(person2) } THEN 4 ELSE 0 END +
     CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Message)<-[:REPLY_OF]-(:Comment)-[:HAS_CREATOR]->(person2) } THEN 1 ELSE 0 END +
     CASE WHEN EXISTS { (person1)-[:LIKES]->(:Message)-[:HAS_CREATOR]->(person2) } THEN 10 ELSE 0 END +
     CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Message)<-[:LIKES]-(person2) } THEN 1 ELSE 0 END AS score
ORDER BY score DESC, person1.id ASC, person2.id ASC
WITH city1, collect([person1.id, person2.id, score])[0] AS top
RETURN top[0] AS `person1.id`, top[1] AS `person2.id`, city1.name AS `city1.name`, top[2] AS score
ORDER BY score DESC, `person1.id` ASC, `person2.id` ASC
LIMIT 100
```

### C3
Why: As C1, and each sub-score starts from the endpoint that is cheaper to enumerate: replies and likes are reached from the smaller side by anchoring both persons and letting the planner expand into the bound node; the comment-reply test is written from person2's messages when person1 authored the comment.
```cypher
MATCH (:Country {name: $country1})<-[:IS_PART_OF]-(city1:City)
CALL {
  WITH city1
  MATCH (city1)<-[:IS_LOCATED_IN]-(person1:Person)-[:KNOWS]-(person2:Person)
  WHERE EXISTS { (person2)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(:Country {name: $country2}) }
  WITH DISTINCT person1, person2
  WITH person1, person2,
       CASE WHEN EXISTS { (person2)<-[:HAS_CREATOR]-(:Message)<-[:REPLY_OF]-(:Comment)-[:HAS_CREATOR]->(person1) } THEN 4 ELSE 0 END +
       CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Message)<-[:REPLY_OF]-(:Comment)-[:HAS_CREATOR]->(person2) } THEN 1 ELSE 0 END +
       CASE WHEN EXISTS { (person1)-[:LIKES]->(:Message)-[:HAS_CREATOR]->(person2) } THEN 10 ELSE 0 END +
       CASE WHEN EXISTS { (person2)-[:LIKES]->(:Message)-[:HAS_CREATOR]->(person1) } THEN 1 ELSE 0 END AS score
  RETURN person1, person2, score
  ORDER BY score DESC, person1.id ASC, person2.id ASC
  LIMIT 1
}
RETURN person1.id, person2.id, city1.name, score
ORDER BY score DESC, person1.id ASC, person2.id ASC
LIMIT 100
```
