MATCH (tag:Tag {name: $tag})<-[:HAS_TAG]-(:Message)<-[:REPLY_OF]-(comment:Comment)
WHERE NOT EXISTS { (comment)-[:HAS_TAG]->(tag) }
MATCH (comment)-[:HAS_TAG]->(relatedTag:Tag)
RETURN relatedTag.name, count(DISTINCT comment) AS count
ORDER BY count DESC, relatedTag.name ASC
LIMIT 100
