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
OPTIONAL MATCH (m:Message)-[:HAS_CREATOR]->(person)
WHERE m.creationDate > datetime($startDate) AND m.creationDate < datetime($endDate)
  AND EXISTS { MATCH (m)-[:HAS_TAG]->(tag) }
WITH person, interested, count(DISTINCT m) AS authoredCount
WITH person, CASE WHEN interested THEN 100 ELSE 0 END + authoredCount AS score
OPTIONAL MATCH (person)-[:KNOWS]-(friend:Person)
WITH person, score, sum(
  CASE WHEN friend IS NULL THEN 0 ELSE
    CASE WHEN EXISTS { MATCH (friend)-[:HAS_INTEREST]->(:Tag {name: $tag}) } THEN 100 ELSE 0 END +
    COUNT { MATCH (fm:Message)-[:HAS_CREATOR]->(friend)
            WHERE fm.creationDate > datetime($startDate) AND fm.creationDate < datetime($endDate)
              AND (fm)-[:HAS_TAG]->(:Tag {name: $tag}) }
  END) AS friendsScore
RETURN person.id AS `person.id`, score, friendsScore
ORDER BY score + friendsScore DESC, `person.id` ASC
LIMIT 100
