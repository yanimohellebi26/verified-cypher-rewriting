Author: main assistant (the sub-agent's answer was blocked by a content filter). NOT blind: the assistant had already seen
another formulation of this question (the strong generator's) and the candidates written for t06.

### C1
Why: A friend's contribution is non-zero only when the friend is itself one of the tag's persons, and then it equals that person's score; compute every score once from the tag side and push it to the KNOWS neighbours, instead of re-reading all messages of every friend.
```cypher
MATCH (tag:Tag {name: $tag})
CALL {
  WITH tag
  MATCH (p:Person)-[:HAS_INTEREST]->(tag)
  RETURN p AS candidate, 100 AS points
  UNION ALL
  WITH tag
  MATCH (m:Message)-[:HAS_TAG]->(tag)
  WHERE m.creationDate > datetime($startDate) AND m.creationDate < datetime($endDate)
  MATCH (m)-[:HAS_CREATOR]->(p:Person)
  RETURN p AS candidate, 1 AS points
}
WITH candidate, sum(points) AS candidateScore
CALL {
  WITH candidate, candidateScore
  RETURN candidate AS person, candidateScore AS ownScore, 0 AS friendPart, 1 AS member
  UNION ALL
  WITH candidate, candidateScore
  MATCH (candidate)-[:KNOWS]-(friend:Person)
  RETURN friend AS person, 0 AS ownScore, candidateScore AS friendPart, 0 AS member
}
WITH person, sum(ownScore) AS score, sum(friendPart) AS friendsScore, sum(member) AS members
WHERE members > 0
RETURN person.id AS `person.id`, score, friendsScore
ORDER BY score + friendsScore DESC, `person.id` ASC
LIMIT 100
```

### C2
Why: Keeps the original's first half unchanged (candidate set, interest flag, authored count) and replaces only the per-friend recomputation by a lookup in the collected candidate scores.
```cypher
MATCH (tag:Tag {name: $tag})
CALL {
  WITH tag
  MATCH (p:Person)-[:HAS_INTEREST]->(tag)
  RETURN p AS person
  UNION
  WITH tag
  MATCH (m:Message)-[:HAS_TAG]->(tag)
  WHERE m.creationDate > datetime($startDate) AND m.creationDate < datetime($endDate)
  MATCH (m)-[:HAS_CREATOR]->(p:Person)
  RETURN p AS person
}
WITH DISTINCT person, tag,
     EXISTS { MATCH (person)-[:HAS_INTEREST]->(tag) } AS interested
OPTIONAL MATCH (m:Message)-[:HAS_TAG]->(tag)
WHERE m.creationDate > datetime($startDate) AND m.creationDate < datetime($endDate)
  AND EXISTS { MATCH (m)-[:HAS_CREATOR]->(person) }
WITH person, interested, count(DISTINCT m) AS authoredCount
WITH person, CASE WHEN interested THEN 100 ELSE 0 END + authoredCount AS score
WITH collect(person) AS persons, collect(score) AS scores
UNWIND range(0, size(persons) - 1) AS i
WITH persons, scores, persons[i] AS person, scores[i] AS score
OPTIONAL MATCH (person)-[:KNOWS]-(friend:Person)
WHERE friend IN persons
WITH person, score, sum(CASE WHEN friend IS NULL THEN 0 ELSE head([j IN range(0, size(persons) - 1) WHERE persons[j] = friend | scores[j]]) END) AS friendsScore
RETURN person.id AS `person.id`, score, friendsScore
ORDER BY score + friendsScore DESC, `person.id` ASC
LIMIT 100
```
