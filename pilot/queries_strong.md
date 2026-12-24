### Q1
```cypher
MATCH (message:Message)
WHERE message.creationDate < $datetime
WITH count(message) AS totalMessageCount
MATCH (message:Message)
WHERE message.creationDate < $datetime
  AND message.content IS NOT NULL
WITH totalMessageCount,
     message.creationDate.year AS year,
     message:Comment AS isComment,
     CASE
       WHEN message.length < 40 THEN 0
       WHEN message.length < 80 THEN 1
       WHEN message.length < 160 THEN 2
       ELSE 3
     END AS lengthCategory,
     count(message) AS messageCount,
     sum(message.length) AS sumMessageLength
RETURN year,
       isComment,
       lengthCategory,
       messageCount,
       sumMessageLength / toFloat(messageCount) AS averageMessageLength,
       sumMessageLength,
       messageCount / toFloat(totalMessageCount) AS percentageOfMessages
ORDER BY year DESC, isComment ASC, lengthCategory ASC
```

### Q2
```cypher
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
```

### Q3
```cypher
MATCH (:Country {name: $country})<-[:IS_PART_OF]-(:City)<-[:IS_LOCATED_IN]-(person:Person)<-[:HAS_MODERATOR]-(forum:Forum)
MATCH (forum)-[:CONTAINER_OF]->(:Post)<-[:REPLY_OF*0..]-(message:Message)
WHERE EXISTS { (message)-[:HAS_TAG]->(:Tag)-[:HAS_TYPE]->(:TagClass {name: $tagClass}) }
WITH forum, person, count(DISTINCT message) AS messageCount
RETURN forum.id, forum.title, forum.creationDate, person.id, messageCount
ORDER BY messageCount DESC, forum.id ASC
LIMIT 20
```

### Q4
```cypher
MATCH (forum:Forum)-[:HAS_MEMBER]->(:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(country:Country)
WHERE forum.creationDate > $date
WITH forum, country, count(*) AS numberOfMembers
WITH forum, max(numberOfMembers) AS maxNumberOfMembers
ORDER BY maxNumberOfMembers DESC, forum.id ASC
LIMIT 100
WITH collect(forum) AS topForums
CALL {
  WITH topForums
  UNWIND topForums AS topForum
  MATCH (topForum)-[:HAS_MEMBER]->(person:Person)
  RETURN person, 1 AS memberships, 0 AS messages
  UNION ALL
  WITH topForums
  UNWIND topForums AS topForum
  MATCH (topForum)-[:CONTAINER_OF]->(:Post)<-[:REPLY_OF*0..]-(message:Message)-[:HAS_CREATOR]->(person:Person)
  RETURN person, 0 AS memberships, count(message) AS messages
}
WITH person, sum(memberships) AS membershipCount, sum(messages) AS messageCount
WHERE membershipCount > 0
RETURN person.id, person.firstName, person.lastName, person.creationDate, messageCount
ORDER BY messageCount DESC, person.id ASC
LIMIT 100
```

### Q5
```cypher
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
```

### Q6
```cypher
MATCH (:Tag {name: $tag})<-[:HAS_TAG]-(message1:Message)-[:HAS_CREATOR]->(person1:Person)
OPTIONAL MATCH (message1)<-[:LIKES]-(person2:Person)
WITH DISTINCT person1, person2
WITH person2, collect(person1) AS creators
CALL {
  WITH person2
  OPTIONAL MATCH (person2)<-[:HAS_CREATOR]-(:Message)<-[like:LIKES]-(:Person)
  RETURN count(like) AS popularityScore
}
UNWIND creators AS person1
WITH person1, sum(popularityScore) AS authorityScore
RETURN person1.id, authorityScore
ORDER BY authorityScore DESC, person1.id ASC
LIMIT 100
```

### Q7
```cypher
MATCH (tag:Tag {name: $tag})<-[:HAS_TAG]-(:Message)<-[:REPLY_OF]-(comment:Comment)
WHERE NOT EXISTS { (comment)-[:HAS_TAG]->(tag) }
MATCH (comment)-[:HAS_TAG]->(relatedTag:Tag)
RETURN relatedTag.name, count(DISTINCT comment) AS count
ORDER BY count DESC, relatedTag.name ASC
LIMIT 100
```

### Q8
```cypher
MATCH (tag:Tag {name: $tag})
CALL {
  WITH tag
  MATCH (tag)<-[:HAS_INTEREST]-(candidate:Person)
  RETURN candidate, 100 AS points
  UNION ALL
  WITH tag
  MATCH (tag)<-[:HAS_TAG]-(message:Message)-[:HAS_CREATOR]->(candidate:Person)
  WHERE message.creationDate > $startDate AND message.creationDate < $endDate
  RETURN candidate, 1 AS points
}
WITH candidate, sum(points) AS candidateScore
CALL {
  WITH candidate, candidateScore
  RETURN candidate AS person, candidateScore AS ownScore, 0 AS friendScore
  UNION ALL
  WITH candidate, candidateScore
  MATCH (candidate)-[:KNOWS]-(friend:Person)
  RETURN friend AS person, 0 AS ownScore, candidateScore AS friendScore
}
WITH person, sum(ownScore) AS score, sum(friendScore) AS friendsScore
WHERE score > 0
RETURN person.id, score, friendsScore
ORDER BY score + friendsScore DESC, person.id ASC
LIMIT 100
```

### Q9
```cypher
MATCH (person:Person)<-[:HAS_CREATOR]-(post:Post)
WHERE post.creationDate >= $startDate AND post.creationDate <= $endDate
MATCH (post)<-[:REPLY_OF*0..]-(message:Message)
WHERE message.creationDate >= $startDate AND message.creationDate <= $endDate
WITH person, count(DISTINCT post) AS threadCount, count(DISTINCT message) AS messageCount
RETURN person.id, person.firstName, person.lastName, threadCount, messageCount
ORDER BY messageCount DESC, person.id ASC
LIMIT 100
```

### Q11
```cypher
MATCH (country:Country {name: $country})
MATCH (a:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(country)
MATCH (a)-[k1:KNOWS]-(b:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(country)
WHERE a.id < b.id
  AND k1.creationDate >= $startDate AND k1.creationDate <= $endDate
MATCH (b)-[k2:KNOWS]-(c:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(country)
WHERE b.id < c.id
  AND k2.creationDate >= $startDate AND k2.creationDate <= $endDate
MATCH (a)-[k3:KNOWS]-(c)
WHERE k3.creationDate >= $startDate AND k3.creationDate <= $endDate
WITH DISTINCT a, b, c
RETURN count(*) AS count
```

### Q12
```cypher
MATCH (person:Person)
OPTIONAL MATCH (person)<-[:HAS_CREATOR]-(message:Message)-[:REPLY_OF*0..]->(post:Post)
WHERE message.content IS NOT NULL
  AND message.length < $lengthThreshold
  AND message.creationDate > $startDate
  AND post.language IN $languages
WITH person, count(message) AS messageCount
RETURN messageCount, count(person) AS personCount
ORDER BY personCount DESC, messageCount DESC
```

### Q13
```cypher
MATCH (:Country {name: $country})<-[:IS_PART_OF]-(:City)<-[:IS_LOCATED_IN]-(zombie:Person)
WHERE zombie.creationDate < $endDate
WITH zombie,
     12 * ($endDate.year - zombie.creationDate.year) + ($endDate.month - zombie.creationDate.month) + 1 AS months,
     COUNT { (zombie)<-[:HAS_CREATOR]-(message:Message) WHERE message.creationDate < $endDate } AS messageCount
WHERE messageCount < months
WITH collect(zombie) AS zombies
UNWIND zombies AS zombie
OPTIONAL MATCH (zombie)<-[:HAS_CREATOR]-(:Message)<-[:LIKES]-(liker:Person)
WHERE liker.creationDate < $endDate
WITH zombie,
     count(liker) AS totalLikeCount,
     sum(CASE WHEN liker IN zombies THEN 1 ELSE 0 END) AS zombieLikeCount
RETURN zombie.id,
       zombieLikeCount,
       totalLikeCount,
       CASE WHEN totalLikeCount = 0 THEN 0.0 ELSE toFloat(zombieLikeCount) / totalLikeCount END AS zombieScore
ORDER BY zombieScore DESC, zombie.id ASC
LIMIT 100
```

### Q14
```cypher
MATCH (:Country {name: $country1})<-[:IS_PART_OF]-(city1:City)
CALL {
  WITH city1
  MATCH (city1)<-[:IS_LOCATED_IN]-(person1:Person)-[:KNOWS]-(person2:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(:Country {name: $country2})
  WITH person1, person2,
       CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Comment)-[:REPLY_OF]->(:Message)-[:HAS_CREATOR]->(person2) } THEN 4 ELSE 0 END +
       CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Message)<-[:REPLY_OF]-(:Comment)-[:HAS_CREATOR]->(person2) } THEN 1 ELSE 0 END +
       CASE WHEN EXISTS { (person1)-[:LIKES]->(:Message)-[:HAS_CREATOR]->(person2) } THEN 10 ELSE 0 END +
       CASE WHEN EXISTS { (person1)<-[:HAS_CREATOR]-(:Message)<-[:LIKES]-(person2) } THEN 1 ELSE 0 END AS score
  RETURN person1, person2, score
  ORDER BY score DESC, person1.id ASC, person2.id ASC
  LIMIT 1
}
RETURN person1.id, person2.id, city1.name, score
ORDER BY score DESC, person1.id ASC, person2.id ASC
LIMIT 100
```

### Q16
```cypher
UNWIND [
  {letter: 'A', tag: $tagA, day: $dateA},
  {letter: 'B', tag: $tagB, day: $dateB}
] AS param
MATCH (:Tag {name: param.tag})<-[:HAS_TAG]-(message:Message)-[:HAS_CREATOR]->(person:Person)
WHERE message.creationDate >= param.day
  AND message.creationDate < param.day + duration({days: 1})
WITH param.letter AS letter, person, count(DISTINCT message) AS messageCount
WITH letter, collect(person) AS persons, collect(messageCount) AS messageCounts
UNWIND range(0, size(persons) - 1) AS i
WITH letter, persons, persons[i] AS person, messageCounts[i] AS messageCount
WHERE COUNT { (person)-[:KNOWS]-(friend:Person) WHERE friend IN persons } <= $maxKnowsLimit
WITH person,
     sum(CASE WHEN letter = 'A' THEN messageCount ELSE 0 END) AS messageCountA,
     sum(CASE WHEN letter = 'B' THEN messageCount ELSE 0 END) AS messageCountB
WHERE messageCountA > 0 AND messageCountB > 0
RETURN person.id, messageCountA, messageCountB
ORDER BY messageCountA + messageCountB DESC, person.id ASC
LIMIT 20
```

### Q17
```cypher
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
```

### Q18
```cypher
MATCH (tag:Tag {name: $tag})<-[:HAS_INTEREST]-(person1:Person)-[:KNOWS]-(mutualFriend:Person)-[:KNOWS]-(person2:Person)-[:HAS_INTEREST]->(tag)
WHERE person1 <> person2
  AND NOT EXISTS { (person1)-[:KNOWS]-(person2) }
WITH person1, person2, count(DISTINCT mutualFriend) AS mutualFriendCount
RETURN person1.id, person2.id, mutualFriendCount
ORDER BY mutualFriendCount DESC, person1.id ASC, person2.id ASC
LIMIT 20
```
