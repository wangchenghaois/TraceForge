WITH parts AS (
  SELECT policy, capacity, split, SUM(hits) AS h, SUM(tokens) AS n,
         100.0 * SUM(hits) / SUM(tokens) AS pct
  FROM batches GROUP BY policy, capacity, split
), limits AS (
  SELECT policy, capacity, MIN(pct) AS floor_pct, 100.0*SUM(h)/SUM(n) AS pooled
  FROM parts GROUP BY policy, capacity
), choices AS (
  SELECT policy, COALESCE(MIN(CASE WHEN floor_pct >= 94.0 THEN capacity END),0) AS capacity,
         MAX(capacity) AS last_cap,
         COALESCE(MIN(CASE WHEN pooled >= 94.0 THEN capacity END),0) AS pooled_capacity
  FROM limits GROUP BY policy
)
SELECT c.policy, c.capacity, MIN(p.split) AS worst_split, l.floor_pct AS min_pct,
       c.pooled_capacity
FROM choices c JOIN limits l ON c.policy=l.policy
 AND l.capacity=CASE WHEN c.capacity=0 THEN c.last_cap ELSE c.capacity END
JOIN parts p ON l.policy=p.policy AND l.capacity=p.capacity AND p.pct=l.floor_pct
GROUP BY c.policy, c.capacity, l.floor_pct, c.pooled_capacity ORDER BY c.policy