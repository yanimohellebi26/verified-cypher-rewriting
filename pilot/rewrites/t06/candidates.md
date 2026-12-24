### C1
Why: A friend's friendScore is non-zero only if the friend is itself one of the tag's persons, and it then equals that person's score, so compute each (tag, person) score once from the tag side (100 per HAS_INTEREST match, 1 per in-window message path, no pattern comprehension) and obtain friendsScore by pushing each person's score to its KNOWS neighbours and summing per node in one in-memory aggregation, instead of scanning all messages of every friend (3M messages, 6.3M db hits).
```cypher
MATCH (tag:Tag {name: $tag})
OPTIONAL MATCH (tag)<-[:HAS_INTEREST]-(interested:Person)
WITH tag, collect(interested) AS interestedPersons
OPTIONAL MATCH (tag)<-[:HAS_TAG]-(message:Message)-[:HAS_CREATOR]->(creator:Person)
         WHERE $startDate < message.creationDate
           AND message.creationDate < $endDate
WITH tag, interestedPersons, collect(creator) AS creators
UNWIND [p IN interestedPersons | {member: p, weight: 100}]
     + [p IN creators | {member: p, weight: 1}] AS hit
WITH tag, hit.member AS candidate, sum(hit.weight) AS candidateScore
OPTIONAL MATCH (candidate)-[:KNOWS]-(friend)
WITH tag, candidate, candidateScore, collect(friend) AS friends
UNWIND [{member: candidate, ownScore: candidateScore, friendPart: 0, isMember: 1}]
     + [f IN friends | {member: f, ownScore: 0, friendPart: candidateScore, isMember: 0}] AS entry
WITH
  tag,
  entry.member AS person,
  sum(entry.ownScore) AS score,
  sum(entry.friendPart) AS tagFriendsScore,
  sum(entry.isMember) AS memberRows
WHERE memberRows > 0
RETURN
  person.id,
  score,
  sum(tagFriendsScore) AS friendsScore
ORDER BY
  score + friendsScore DESC,
  person.id ASC
LIMIT 100
```

### C2
Why: Same idea as C1 (score every person of the tag once from the tag side, then route each score to the KNOWS neighbours and sum per node), but written with CALL subqueries and UNION ALL so that all variables stay typed nodes and no lists or maps are built.
```cypher
MATCH (tag:Tag {name: $tag})
CALL {
  WITH tag
  MATCH (tag)<-[:HAS_INTEREST]-(candidate:Person)
  RETURN candidate, 100 AS weight
  UNION ALL
  WITH tag
  MATCH (tag)<-[:HAS_TAG]-(message:Message)-[:HAS_CREATOR]->(candidate:Person)
  WHERE $startDate < message.creationDate
    AND message.creationDate < $endDate
  RETURN candidate, 1 AS weight
}
WITH tag, candidate, sum(weight) AS candidateScore
CALL {
  WITH candidate, candidateScore
  RETURN candidate AS person, candidateScore AS ownScore, 0 AS friendPart, 1 AS isMember
  UNION ALL
  WITH candidate, candidateScore
  MATCH (candidate)-[:KNOWS]-(friend)
  RETURN friend AS person, 0 AS ownScore, candidateScore AS friendPart, 0 AS isMember
}
WITH
  tag,
  person,
  sum(ownScore) AS score,
  sum(friendPart) AS tagFriendsScore,
  sum(isMember) AS memberRows
WHERE memberRows > 0
RETURN
  person.id,
  score,
  sum(tagFriendsScore) AS friendsScore
ORDER BY
  score + friendsScore DESC,
  person.id ASC
LIMIT 100
```

### C3
Why: Keeps the original pipeline and row flow but replaces the four pattern comprehensions by counting occurrences of the person or friend in the two lists already collected from the tag side (occurrences in interestedPersons = HAS_INTEREST matches, occurrences in creators = in-window message paths), so scoring reads nothing from the store, and friends that appear in neither list (score 0) are dropped during the KNOWS expansion.
```cypher
MATCH (tag:Tag {name: $tag})
OPTIONAL MATCH (tag)<-[:HAS_INTEREST]-(person:Person)
WITH tag, collect(person) AS interestedPersons
OPTIONAL MATCH (tag)<-[:HAS_TAG]-(message:Message)-[:HAS_CREATOR]->(person:Person)
         WHERE $startDate < message.creationDate
           AND message.creationDate < $endDate
WITH tag, interestedPersons, collect(person) AS creators
UNWIND interestedPersons + creators AS person
WITH DISTINCT tag, interestedPersons, creators, person
WITH
  interestedPersons,
  creators,
  person,
  100 * size([p IN interestedPersons WHERE p = person]) + size([p IN creators WHERE p = person])
  AS score
OPTIONAL MATCH (person)-[:KNOWS]-(friend)
         WHERE friend IN interestedPersons OR friend IN creators
WITH
  person,
  score,
  100 * size([p IN interestedPersons WHERE p = friend]) + size([p IN creators WHERE p = friend])
  AS friendScore
RETURN
  person.id,
  score,
  sum(friendScore) AS friendsScore
ORDER BY
  score + friendsScore DESC,
  person.id ASC
LIMIT 100
```
