MATCH (tag:Tag {name: $tag})
MATCH (person1:Person)-[:HAS_INTEREST]->(tag)
MATCH (person2:Person)-[:HAS_INTEREST]->(tag)
WHERE person1 <> person2 AND NOT (person1)-[:KNOWS]-(person2)
MATCH (person1)-[:KNOWS]-(mutual:Person)-[:KNOWS]-(person2)
WITH person1, person2, count(DISTINCT mutual) AS mutualFriendCount
RETURN person1.id AS `person1.id`, person2.id AS `person2.id`, mutualFriendCount
ORDER BY mutualFriendCount DESC, `person1.id` ASC, `person2.id` ASC
LIMIT 20
