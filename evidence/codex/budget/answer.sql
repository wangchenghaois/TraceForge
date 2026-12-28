WITH projected AS (
  SELECT policy,capacity,split,
         100.0*SUM(hits)/SUM(tokens) AS pct,
         100.0*SUM(SUM(hits)) OVER cell/SUM(SUM(tokens)) OVER cell AS pooled
  FROM batches GROUP BY policy,capacity,split
  WINDOW cell AS (PARTITION BY policy,capacity)
), floors AS (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY policy,capacity ORDER BY pct,split) AS priority
  FROM projected
), chosen AS (
  SELECT *, MAX(capacity) OVER w AS top_cap,
         MIN(CASE WHEN pct>=94 THEN capacity END) OVER w AS constrained,
         MIN(CASE WHEN pooled>=94 THEN capacity END) OVER w AS ungrouped
  FROM floors WHERE priority=1 WINDOW w AS (PARTITION BY policy)
)
SELECT policy,COALESCE(constrained,0) AS capacity,split AS worst_split,
       pct AS min_pct,COALESCE(ungrouped,0) AS pooled_capacity
FROM chosen WHERE capacity=COALESCE(constrained,top_cap)
ORDER BY policy