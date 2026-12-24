### C1
Why: The labels on the far ends are implied by the relationship types (LIKES always starts at a Person, REPLY_OF at a Comment, HAS_CREATOR goes from a Message to a Person), so dropping them lets the planner turn both COUNT subqueries into getDegree lookups instead of two Apply/Expand/Filter/Aggregation branches per message, and removes four label filters; estimated about 4,100 db hits instead of 11,843 on the example binding (not run).
```cypher
MATCH (:Tag {name: $tag})<-[:HAS_TAG]-(message)-[:HAS_CREATOR]->(person)
WITH person, message,
     COUNT { (message)<-[:LIKES]-() } AS likes,
     COUNT { (message)<-[:REPLY_OF]-() } AS replies
WITH person,
     count(message) AS messageCount,
     sum(likes) AS likeCount,
     sum(replies) AS replyCount
RETURN person.id, replyCount, likeCount, messageCount,
       messageCount + 2 * replyCount + 10 * likeCount AS score
ORDER BY score DESC, person.id ASC
LIMIT 100
```

### C2
Why: Same degree-lookup rewrite as C1 but keeps the :Message check, so a Forum that carries the tag is discarded by one label check instead of a walk over all its relationships looking for HAS_CREATOR; it costs one extra db hit per tagged node (about 264 on the example binding, where no forum carries the tag) and is the safer choice for tags carried by many forums.
```cypher
MATCH (:Tag {name: $tag})<-[:HAS_TAG]-(message:Message)-[:HAS_CREATOR]->(person)
WITH person, message,
     COUNT { (message)<-[:LIKES]-() } AS likes,
     COUNT { (message)<-[:REPLY_OF]-() } AS replies
WITH person,
     count(message) AS messageCount,
     sum(likes) AS likeCount,
     sum(replies) AS replyCount
RETURN person.id, replyCount, likeCount, messageCount,
       messageCount + 2 * replyCount + 10 * likeCount AS score
ORDER BY score DESC, person.id ASC
LIMIT 100
```
