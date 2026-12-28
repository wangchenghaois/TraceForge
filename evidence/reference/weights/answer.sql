WITH a AS (
  SELECT capacity, policy, COUNT(*) AS batches, SUM(tokens) AS total_tokens,
         100.0 * SUM(hits) / SUM(tokens) AS weighted_pct,
         AVG(100.0 * hits / tokens) AS macro_pct
  FROM batches GROUP BY capacity, policy
)
SELECT *, macro_pct - weighted_pct AS bias_pp FROM a ORDER BY capacity, policy