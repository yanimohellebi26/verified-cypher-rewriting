### C1
Why: The first expand already yields every node that carries the tag, so collect them once per tag and replace the per-comment AntiSemiApply/Expand(Into) (22.7k of the 67k db hits) by an in-memory `IN` test on that list; also drop the label tests the schema already guarantees (REPLY_OF only goes Comment->Message, HAS_TAG from a message only ends on a Tag) and read each related tag's name once per tag instead of once per row (count(DISTINCT) keeps the result exact even if two tags share a name).
```cypher
MATCH (tag:Tag {name: $tag})<-[:HAS_TAG]-(tagged)
WITH tag, collect(tagged) AS taggedNodes
UNWIND taggedNodes AS message
MATCH (message)<-[:REPLY_OF]-(comment)
WHERE NOT comment IN taggedNodes
MATCH (comment)-[:HAS_TAG]->(relatedTag)
WITH relatedTag, collect(comment) AS comments
WITH relatedTag.name AS name, comments
UNWIND comments AS comment
RETURN name AS `relatedTag.name`, count(DISTINCT comment) AS count
ORDER BY count DESC, `relatedTag.name` ASC
LIMIT 100
```

### C2
Why: Same collect-once anti-check and schema-implied label removal as C1, but keeps the original single aggregation (no extra collect/unwind pass), so it is the simplest plan: index seek, expand, collect, unwind, expand, in-memory filter, expand, aggregate.
```cypher
MATCH (tag:Tag {name: $tag})<-[:HAS_TAG]-(tagged)
WITH tag, collect(tagged) AS taggedNodes
UNWIND taggedNodes AS message
MATCH (message)<-[:REPLY_OF]-(comment)
WHERE NOT comment IN taggedNodes
MATCH (comment)-[:HAS_TAG]->(relatedTag)
RETURN relatedTag.name, count(DISTINCT comment) AS count
ORDER BY count DESC, relatedTag.name ASC
LIMIT 100
```

### C3
Why: Conservative variant that keeps every label test of the original (no schema assumption) and reads each comment's HAS_TAG relationships only once: a pattern comprehension returns the comment's tags, which serve both the exclusion test (`tag IN tags`) and the related-tag expansion (`UNWIND`), removing the separate Expand(Into) pass over the same relationship chains.
```cypher
MATCH (tag:Tag {name: $tag})<-[:HAS_TAG]-(:Message)<-[:REPLY_OF]-(comment:Comment)
WITH tag, comment, [(comment)-[:HAS_TAG]->(t:Tag) | t] AS tags
WHERE NOT tag IN tags
UNWIND tags AS relatedTag
RETURN relatedTag.name, count(DISTINCT comment) AS count
ORDER BY count DESC, relatedTag.name ASC
LIMIT 100
```
