WITH pairs_by_batch AS (
 SELECT batch,capacity,split,MAX(tokens) AS n,
        SUM(CASE WHEN policy='slru' THEN hits ELSE -hits END) AS d
 FROM batches WHERE policy IN ('lru','slru') GROUP BY batch,capacity,split
), summary AS (
 SELECT split,capacity,COUNT(*) AS pairs,SUM(d>0) AS wins,SUM(d=0) AS ties,
        100.0*SUM(d)/SUM(n) AS delta_pp,MIN(d) AS worst
 FROM pairs_by_batch GROUP BY split,capacity
)
SELECT s.split,s.capacity,s.pairs,s.wins,s.ties,s.delta_pp,MIN(b.batch) AS worst_batch
FROM summary s JOIN pairs_by_batch b USING (split,capacity)
WHERE b.d=s.worst GROUP BY s.split,s.capacity ORDER BY s.split,s.capacity