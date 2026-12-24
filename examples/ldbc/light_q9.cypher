MATCH (person:Person)
OPTIONAL MATCH (root:Post)-[:HAS_CREATOR]->(person)
WHERE root.creationDate >= datetime($startDate) AND root.creationDate <= datetime($endDate)
WITH person, collect(DISTINCT root) AS roots
UNWIND CASE WHEN size(roots) = 0 THEN [null] ELSE roots END AS root
OPTIONAL MATCH (descendant:Message)
WHERE root IS NOT NULL AND (
  descendant = root OR EXISTS {
    MATCH (descendant)-[:REPLY_OF*1..]->(root)
  }
) AND descendant.creationDate >= datetime($startDate)
  AND descendant.creationDate <= datetime($endDate)
RETURN person.id AS `person.id`, person.firstName AS `person.firstName`,
       person.lastName AS `person.lastName`, size(roots) AS threadCount,
       count(DISTINCT descendant) AS messageCount
ORDER BY messageCount DESC, `person.id` ASC
LIMIT 100
