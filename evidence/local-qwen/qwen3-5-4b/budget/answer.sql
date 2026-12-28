WITH split_stats AS (
  SELECT policy, split, SUM(hits) AS total_hits, SUM(tokens) AS total_tokens
  FROM batches
  GROUP BY policy, split
),
pooled_stats AS (
  SELECT policy, capacity, SUM(hits) AS pooled_hits, SUM(tokens) AS pooled_tokens
  FROM batches
  GROUP BY policy, capacity
)
SELECT b.policy,
       MIN(b.capacity) AS capacity,
       (SELECT MIN(s.total_hits * 100.0 / s.total_tokens)
        FROM split_stats s
        WHERE s.policy = b.policy
          AND s.total_hits * 100.0 / s.total_tokens >= 94.0
        ORDER BY s.split ASC LIMIT 1) AS worst_split,
       (SELECT MIN(s.total_hits * 100.0 / s.total_tokens)
        FROM split_stats s
        WHERE s.policy = b.policy
          AND s.total_hits * 100.0 / s.total_tokens >= 94.0
        ORDER BY s.split ASC LIMIT 1) AS min_pct,
       (SELECT MIN(ps.capacity)
        FROM pooled_stats ps
        WHERE ps.policy = b.policy
          AND ps.pooled_hits * 100.0 / ps.pooled_tokens >= 94.0
        ORDER BY ps.capacity ASC LIMIT 1) AS pooled_capacity
FROM batches b
GROUP BY b.policy
HAVING MIN(b.capacity) > 0