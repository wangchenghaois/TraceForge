WITH diffs AS (
  SELECT a.split, a.capacity, a.batch, a.tokens, a.hits - b.hits AS d
  FROM batches a JOIN batches b USING (batch, capacity)
  WHERE a.policy = 'slru' AND b.policy = 'lru'
), ranked AS (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY split, capacity ORDER BY d, batch) AS rn
  FROM diffs
)
SELECT split, capacity, COUNT(*) AS pairs, SUM(d>0) AS wins, SUM(d=0) AS ties,
       100.0 * SUM(d) / SUM(tokens) AS delta_pp,
       MAX(CASE WHEN rn=1 THEN batch END) AS worst_batch
FROM ranked GROUP BY split, capacity ORDER BY split, capacity