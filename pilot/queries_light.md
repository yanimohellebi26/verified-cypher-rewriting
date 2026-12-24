### Q1
```cypher
MATCH (m:Message)
WHERE m.creationDate < $datetime
WITH m.creationDate.year AS year, m,
     CASE WHEN m:Comment THEN true ELSE false END AS isComment,
     CASE WHEN m.length < 40 THEN 0
          WHEN m.length < 80 THEN 1
          WHEN m.length < 160 THEN 2
          ELSE 3 END AS lengthCategory
WITH year, isComment, lengthCategory, count(m) AS messageCount,
     avg(toFloat(m.length)) AS averageMessageLength,
     sum(m.length) AS sumMessageLength
MATCH (allYear:Message)
WHERE allYear.creationDate < $datetime
  AND allYear.creationDate.year = year
RETURN year, isComment, lengthCategory, messageCount, averageMessageLength,
       sumMessageLength, toFloat(messageCount) / count(allYear) AS percentageOfMessages
ORDER BY year DESC, isComment ASC, lengthCategory ASC
```

### Q2
```cypher
MATCH (tc:TagClass {name: $tagClass})<-[:HAS_TYPE]-(tag:Tag)
OPTIONAL MATCH (m1:Message)-[:HAS_TAG]->(tag)
WHERE m1.creationDate >= datetime($date)
  AND m1.creationDate < datetime($date) + duration({days: 100})
WITH tag, count(DISTINCT m1) AS countWindow1
OPTIONAL MATCH (m2:Message)-[:HAS_TAG]->(tag)
WHERE m2.creationDate >= datetime($date) + duration({days: 100})
  AND m2.creationDate < datetime($date) + duration({days: 200})
WITH tag, countWindow1, count(DISTINCT m2) AS countWindow2
RETURN tag.name AS `tag.name`, countWindow1, countWindow2,
       countWindow2 - countWindow1 AS diff
ORDER BY diff DESC, `tag.name` ASC
LIMIT 100
```

### Q3
```cypher
MATCH (tc:TagClass {name: $tagClass})<-[:HAS_TYPE]-(tag:Tag)
MATCH (forum:Forum)-[:HAS_MODERATOR]->(person:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(:Country {name: $country})
MATCH (forum)-[:CONTAINER_OF]->(post:Post)
MATCH (post)<-[:REPLY_OF*0..]-(message:Message)-[:HAS_TAG]->(tag)
RETURN forum.id AS `forum.id`, forum.title AS `forum.title`,
       forum.creationDate AS `forum.creationDate`, person.id AS `person.id`,
       count(DISTINCT message) AS messageCount
ORDER BY messageCount DESC, `forum.id` ASC
LIMIT 20
```

### Q4
```cypher
MATCH (forum:Forum)-[:HAS_MEMBER]->(member:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(country:Country)
WHERE forum.creationDate > datetime($date)
WITH forum, country, count(DISTINCT member) AS countryMembers
WITH forum, max(countryMembers) AS popularity
ORDER BY popularity DESC, forum.id ASC
LIMIT 100
WITH collect(forum) AS topForums
UNWIND topForums AS forum
MATCH (forum)-[:HAS_MEMBER]->(person:Person)
WITH topForums, collect(DISTINCT person) AS members
UNWIND members AS person
OPTIONAL MATCH (m:Message)-[:HAS_CREATOR]->(person)
WHERE EXISTS {
  MATCH (root:Post)-[:HAS_CREATOR]->(person)
  MATCH (f:Forum)-[:CONTAINER_OF]->(root)
  WHERE f IN topForums
}
RETURN person.id AS `person.id`, person.firstName AS `person.firstName`,
       person.lastName AS `person.lastName`, person.creationDate AS `person.creationDate`,
       count(DISTINCT m) AS messageCount
ORDER BY messageCount DESC, `person.id` ASC
LIMIT 100
```

### Q5
```cypher
MATCH (tag:Tag {name: $tag})
MATCH (m:Message)-[:HAS_TAG]->(tag)
MATCH (m)-[:HAS_CREATOR]->(person:Person)
WITH person, collect(DISTINCT m) AS messages
UNWIND messages AS m
OPTIONAL MATCH (liker:Person)-[:LIKES]->(m)
WITH person, messages, m, count(DISTINCT liker) AS likes
OPTIONAL MATCH (reply:Comment)-[:REPLY_OF]->(m)
WITH person, messages, sum(likes) AS likeCount,
     count(DISTINCT reply) AS replyCount
WITH person, replyCount, likeCount, size(messages) AS messageCount,
     size(messages) + 2 * replyCount + 10 * likeCount AS score
RETURN person.id AS `person.id`, replyCount, likeCount, messageCount, score
ORDER BY score DESC, `person.id` ASC
LIMIT 100
```

### Q6
```cypher
MATCH (tag:Tag {name: $tag})<-[:HAS_TAG]-(m:Message)-[:HAS_CREATOR]->(person1:Person)
MATCH (liker:Person)-[:LIKES]->(m)
WITH DISTINCT person1, liker
OPTIONAL MATCH (popularMessage:Message)-[:HAS_CREATOR]->(liker)
OPTIONAL MATCH (fan:Person)-[:LIKES]->(popularMessage)
WITH person1, liker, count(DISTINCT fan) AS popularityScore
RETURN person1.id AS `person1.id`, sum(popularityScore) AS authorityScore
ORDER BY authorityScore DESC, `person1.id` ASC
LIMIT 100
```

### Q7
```cypher
MATCH (tag:Tag {name: $tag})<-[:HAS_TAG]-(m:Message)
MATCH (reply:Comment)-[:REPLY_OF]->(m)
WHERE NOT EXISTS { MATCH (reply)-[:HAS_TAG]->(tag) }
MATCH (reply)-[:HAS_TAG]->(relatedTag:Tag)
WHERE relatedTag <> tag
RETURN relatedTag.name AS `relatedTag.name`, count(DISTINCT reply) AS count
ORDER BY count DESC, `relatedTag.name` ASC
LIMIT 100
```

### Q8
```cypher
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
```

### Q9
```cypher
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
```

### Q11
```cypher
MATCH (country:Country {name: $country})<-[:IS_PART_OF]-(:City)<-[:IS_LOCATED_IN]-(a:Person)
MATCH (country)<-[:IS_PART_OF]-(:City)<-[:IS_LOCATED_IN]-(b:Person)
MATCH (country)<-[:IS_PART_OF]-(:City)<-[:IS_LOCATED_IN]-(c:Person)
WHERE id(a) < id(b) AND id(b) < id(c)
  AND EXISTS { MATCH (a)-[ab:KNOWS]-(b) WHERE ab.creationDate >= datetime($startDate) AND ab.creationDate <= datetime($endDate) }
  AND EXISTS { MATCH (b)-[bc:KNOWS]-(c) WHERE bc.creationDate >= datetime($startDate) AND bc.creationDate <= datetime($endDate) }
  AND EXISTS { MATCH (c)-[ca:KNOWS]-(a) WHERE ca.creationDate >= datetime($startDate) AND ca.creationDate <= datetime($endDate) }
RETURN count(*) AS count
```

### Q12
```cypher
MATCH (person:Person)
OPTIONAL MATCH (m:Message)-[:HAS_CREATOR]->(person)
WHERE m.creationDate > datetime($startDate)
  AND m.length < $lengthThreshold
  AND m.content <> ''
  AND (
    (m:Post AND m.language IN $languages)
    OR
    (m:Comment AND EXISTS {
      MATCH (m)-[:REPLY_OF*0..]->(root:Post)
      WHERE root.language IN $languages
    })
  )
WITH person, count(DISTINCT m) AS messageCount
RETURN messageCount, count(person) AS personCount
ORDER BY personCount DESC, messageCount DESC
```

### Q13
```cypher
MATCH (zombie:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(:Country {name: $country})
WHERE zombie.creationDate < datetime($endDate)
WITH zombie,
     (datetime($endDate).year - zombie.creationDate.year) * 12
       + datetime($endDate).month - zombie.creationDate.month + 1 AS months
WHERE months > 0
OPTIONAL MATCH (m:Message)-[:HAS_CREATOR]->(zombie)
WHERE m.creationDate >= zombie.creationDate AND m.creationDate < datetime($endDate)
WITH zombie, months, count(DISTINCT m) AS messageCount
WHERE toFloat(messageCount) / months < 1
OPTIONAL MATCH (liker:Person)-[:LIKES]->(m:Message)-[:HAS_CREATOR]->(zombie)
WHERE liker.creationDate < datetime($endDate)
WITH zombie, count(DISTINCT CASE WHEN liker IS NOT NULL THEN liker END) AS zombieLikeCount
OPTIONAL MATCH (allLiker:Person)-[:LIKES]->(liked:Message)-[:HAS_CREATOR]->(zombie)
WHERE allLiker.creationDate < datetime($endDate)
WITH zombie, zombieLikeCount, count(DISTINCT allLiker) AS totalLikeCount
RETURN zombie.id AS `zombie.id`, zombieLikeCount, totalLikeCount,
       CASE WHEN totalLikeCount = 0 THEN 0.0
            ELSE toFloat(zombieLikeCount) / totalLikeCount END AS zombieScore
ORDER BY zombieScore DESC, `zombie.id` ASC
LIMIT 100
```

### Q14
```cypher
MATCH (country1:Country {name: $country1}), (country2:Country {name: $country2})
MATCH (person1:Person)-[:IS_LOCATED_IN]->(city1:City)-[:IS_PART_OF]->(country1)
MATCH (person2:Person)-[:IS_LOCATED_IN]->(:City)-[:IS_PART_OF]->(country2)
WHERE person1 <> person2 AND (person1)-[:KNOWS]-(person2)
WITH DISTINCT person1, person2, city1,
  (CASE WHEN EXISTS {
     MATCH (c:Comment)-[:HAS_CREATOR]->(person1)
     MATCH (c)-[:REPLY_OF]->(m:Message)-[:HAS_CREATOR]->(person2)
   } THEN 4 ELSE 0 END) +
  (CASE WHEN EXISTS {
     MATCH (m:Message)-[:HAS_CREATOR]->(person1)
     MATCH (c:Comment)-[:REPLY_OF]->(m)
     MATCH (c)-[:HAS_CREATOR]->(person2)
   } THEN 1 ELSE 0 END) +
  (CASE WHEN EXISTS {
     MATCH (person1)-[:LIKES]->(m:Message)-[:HAS_CREATOR]->(person2)
   } THEN 10 ELSE 0 END) +
  (CASE WHEN EXISTS {
     MATCH (person2)-[:LIKES]->(m:Message)-[:HAS_CREATOR]->(person1)
   } THEN 1 ELSE 0 END) AS score
WITH city1, person1, person2, score
ORDER BY city1.id, score DESC, person1.id, person2.id
WITH city1, collect({person1: person1, person2: person2, score: score})[0] AS best
RETURN best.person1.id AS `person1.id`, best.person2.id AS `person2.id`,
       city1.name AS `city1.name`, best.score AS score
ORDER BY score DESC, `person1.id` ASC, `person2.id` ASC
LIMIT 100
```

### Q16
```cypher
CALL {
  WITH $tagA AS tagName, datetime($dateA) AS day, $maxKnowsLimit AS maxLimit
  MATCH (tag:Tag {name: tagName})<-[:HAS_TAG]-(m:Message)
  WHERE date(m.creationDate) = date(day)
  MATCH (m)-[:HAS_CREATOR]->(p:Person)
  WITH p, count(DISTINCT m) AS messageCount
  WITH collect({person: p, messageCount: messageCount}) AS cohort, maxLimit
  UNWIND cohort AS entry
  WITH entry, cohort, maxLimit
  WITH entry, count {
    MATCH (entry.person)-[:KNOWS]-(friend:Person)
    WHERE any(other IN cohort WHERE other.person = friend)
  } AS degree, maxLimit, cohort
  WHERE degree <= maxLimit
  RETURN collect({person: entry.person, messageCount: entry.messageCount}) AS keptA
}
CALL {
  WITH $tagB AS tagName, datetime($dateB) AS day, $maxKnowsLimit AS maxLimit
  MATCH (tag:Tag {name: tagName})<-[:HAS_TAG]-(m:Message)
  WHERE date(m.creationDate) = date(day)
  MATCH (m)-[:HAS_CREATOR]->(p:Person)
  WITH p, count(DISTINCT m) AS messageCount
  WITH collect({person: p, messageCount: messageCount}) AS cohort, maxLimit
  UNWIND cohort AS entry
  WITH entry, count {
    MATCH (entry.person)-[:KNOWS]-(friend:Person)
    WHERE any(other IN cohort WHERE other.person = friend)
  } AS degree, maxLimit
  WHERE degree <= maxLimit
  RETURN collect({person: entry.person, messageCount: entry.messageCount}) AS keptB
}
UNWIND keptA AS a
UNWIND keptB AS b
WITH a, b
WHERE a.person = b.person
RETURN a.person.id AS `person.id`, a.messageCount AS messageCountA,
       b.messageCount AS messageCountB
ORDER BY messageCountA + messageCountB DESC, `person.id` ASC
LIMIT 20
```

### Q17
```cypher
MATCH (tag:Tag {name: $tag})<-[:HAS_TAG]-(message1:Message)-[:HAS_CREATOR]->(person1:Person)
MATCH (forum1:Forum)-[:CONTAINER_OF]->(root1:Post)
WHERE message1 = root1 OR EXISTS { MATCH (message1)-[:REPLY_OF*1..]->(root1) }
MATCH (forum1)-[:HAS_MEMBER]->(person2:Person)
MATCH (forum1)-[:HAS_MEMBER]->(person3:Person)
WHERE person2 <> person3 AND person2 <> person1 AND person3 <> person1
MATCH (forum2:Forum)-[:HAS_MEMBER]->(person2)
MATCH (forum2)-[:HAS_MEMBER]->(person3)
WHERE forum2 <> forum1
  AND NOT EXISTS { MATCH (forum2)-[:HAS_MEMBER]->(person1) }
MATCH (message2:Message)-[:HAS_CREATOR]->(person2)
MATCH (message2)-[:HAS_TAG]->(tag)
WHERE message2.creationDate > message1.creationDate + duration({hours: $delta})
MATCH (comment:Comment)-[:REPLY_OF]->(message2)
MATCH (comment)-[:HAS_CREATOR]->(person3)
MATCH (comment)-[:HAS_TAG]->(tag)
RETURN person1.id AS `person1.id`, count(DISTINCT message2) AS messageCount
ORDER BY messageCount DESC, `person1.id` ASC
LIMIT 10
```

### Q18
```cypher
MATCH (tag:Tag {name: $tag})
MATCH (person1:Person)-[:HAS_INTEREST]->(tag)
MATCH (person2:Person)-[:HAS_INTEREST]->(tag)
WHERE person1 <> person2 AND NOT (person1)-[:KNOWS]-(person2)
MATCH (person1)-[:KNOWS]-(mutual:Person)-[:KNOWS]-(person2)
WITH person1, person2, count(DISTINCT mutual) AS mutualFriendCount
RETURN person1.id AS `person1.id`, person2.id AS `person2.id`, mutualFriendCount
ORDER BY mutualFriendCount DESC, `person1.id` ASC, `person2.id` ASC
LIMIT 20
```
