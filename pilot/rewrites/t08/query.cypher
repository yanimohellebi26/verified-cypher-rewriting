MATCH (:Tag {name: $tag})<-[:HAS_TAG]-(message:Message)-[:HAS_CREATOR]->(person:Person)
WITH person, message,
     COUNT { (message)<-[:LIKES]-(:Person) } AS likes,
     COUNT { (message)<-[:REPLY_OF]-(:Comment) } AS replies
WITH person,
     count(message) AS messageCount,
     sum(likes) AS likeCount,
     sum(replies) AS replyCount
RETURN person.id, replyCount, likeCount, messageCount,
       messageCount + 2 * replyCount + 10 * likeCount AS score
ORDER BY score DESC, person.id ASC
LIMIT 100
