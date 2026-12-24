MATCH (tag:Tag)-[:HAS_TYPE]->(:TagClass {name: $tagClass})
OPTIONAL MATCH (tag)<-[:HAS_TAG]-(message:Message)
WHERE message.creationDate >= $date
  AND message.creationDate < $date + duration({days: 200})
WITH tag,
     sum(CASE WHEN message.creationDate < $date + duration({days: 100}) THEN 1 ELSE 0 END) AS countWindow1,
     sum(CASE WHEN message.creationDate >= $date + duration({days: 100}) THEN 1 ELSE 0 END) AS countWindow2
RETURN tag.name, countWindow1, countWindow2, abs(countWindow1 - countWindow2) AS diff
ORDER BY diff DESC, tag.name ASC
LIMIT 100
