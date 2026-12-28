WITH rates AS (
  SELECT capacity,policy,tokens,hits,100.0*hits/tokens AS pct
  FROM batches
)
SELECT capacity,policy,COUNT(*) AS batches,SUM(tokens) AS total_tokens,
       100.0*SUM(hits)/SUM(tokens) AS weighted_pct,
       AVG(pct) AS macro_pct,AVG(pct)-100.0*SUM(hits)/SUM(tokens) AS bias_pp
FROM rates GROUP BY capacity,policy ORDER BY ABS(bias_pp) DESC,capacity,policy