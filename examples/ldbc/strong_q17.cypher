MATCH (tag:Tag {name: $tag})<-[:HAS_TAG]-(comment:Comment)-[:REPLY_OF]->(message2:Message)-[:HAS_TAG]->(tag)
MATCH (message2)-[:HAS_CREATOR]->(person2:Person)
MATCH (comment)-[:HAS_CREATOR]->(person3:Person)
WHERE person2 <> person3
MATCH (message2)-[:REPLY_OF*0..]->(:Post)<-[:CONTAINER_OF]-(forum2:Forum)
MATCH (person2)<-[:HAS_MEMBER]-(forum1:Forum)-[:HAS_MEMBER]->(person3)
WHERE forum1 <> forum2
WITH tag, forum1, collect(DISTINCT [forum2, message2]) AS discussions
CALL {
  WITH tag, forum1
  MATCH (forum1)-[:CONTAINER_OF]->(:Post)<-[:REPLY_OF*0..]-(message1:Message)-[:HAS_TAG]->(tag)
  MATCH (message1)-[:HAS_CREATOR]->(person1:Person)
  RETURN person1, min(message1.creationDate) AS firstDate
}
UNWIND discussions AS discussion
WITH person1, firstDate, discussion[0] AS forum2, discussion[1] AS message2
WHERE message2.creationDate > firstDate + duration({hours: $delta})
  AND NOT EXISTS { (forum2)-[:HAS_MEMBER]->(person1) }
WITH person1, count(DISTINCT message2) AS messageCount
RETURN person1.id, messageCount
ORDER BY messageCount DESC, person1.id ASC
LIMIT 10
