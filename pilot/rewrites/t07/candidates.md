Author: main assistant (the sub-agent's answer was blocked by a content filter). NOT blind: the assistant had seen another
formulation of this question (the strong generator's). The original never finished (120 s), so its own result is unknown:
candidates can only be compared with the reference result.

### C1
Why: The plan pairs every (person, root) row with every message of the date range (index range seek, about 4e7 estimated rows) and tests reachability with a variable-length Expand(Into); expand the reply tree downwards from each root instead. A null root gives a null descendant, as in the original.
```cypher
MATCH (person:Person)
OPTIONAL MATCH (root:Post)-[:HAS_CREATOR]->(person)
WHERE root.creationDate >= datetime($startDate) AND root.creationDate <= datetime($endDate)
WITH person, collect(DISTINCT root) AS roots
UNWIND CASE WHEN size(roots) = 0 THEN [null] ELSE roots END AS root
OPTIONAL MATCH (root)<-[:REPLY_OF*0..]-(descendant:Message)
WHERE descendant.creationDate >= datetime($startDate)
  AND descendant.creationDate <= datetime($endDate)
RETURN person.id AS `person.id`, person.firstName AS `person.firstName`,
       person.lastName AS `person.lastName`, size(roots) AS threadCount,
       count(DISTINCT descendant) AS messageCount
ORDER BY messageCount DESC, `person.id` ASC
LIMIT 100
```

### C2
Why: Start from the posts of the date range (index on Post.creationDate) instead of scanning every person's posts, and add the persons without such a post as zero rows so that the result keeps every person.
```cypher
CALL {
  MATCH (root:Post)-[:HAS_CREATOR]->(person:Person)
  WHERE root.creationDate >= datetime($startDate) AND root.creationDate <= datetime($endDate)
  OPTIONAL MATCH (root)<-[:REPLY_OF*0..]-(descendant:Message)
  WHERE descendant.creationDate >= datetime($startDate)
    AND descendant.creationDate <= datetime($endDate)
  RETURN person, count(DISTINCT root) AS threadCount, count(DISTINCT descendant) AS messageCount
  UNION ALL
  MATCH (person:Person)
  WHERE NOT EXISTS {
    MATCH (r:Post)-[:HAS_CREATOR]->(person)
    WHERE r.creationDate >= datetime($startDate) AND r.creationDate <= datetime($endDate)
  }
  RETURN person, 0 AS threadCount, 0 AS messageCount
}
RETURN person.id AS `person.id`, person.firstName AS `person.firstName`,
       person.lastName AS `person.lastName`, threadCount, messageCount
ORDER BY messageCount DESC, `person.id` ASC
LIMIT 100
```
