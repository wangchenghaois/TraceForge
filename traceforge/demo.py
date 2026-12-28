"""Transparent fixtures. None of these actions are model evaluations."""
from pathlib import Path
from .pack import load, save
from .session import start, act, replay, export

REFERENCE = {
    "weights": """WITH a AS (
  SELECT capacity, policy, COUNT(*) AS batches, SUM(tokens) AS total_tokens,
         100.0 * SUM(hits) / SUM(tokens) AS weighted_pct,
         AVG(100.0 * hits / tokens) AS macro_pct
  FROM batches GROUP BY capacity, policy
)
SELECT *, macro_pct - weighted_pct AS bias_pp FROM a ORDER BY capacity, policy""",
    "paired": """WITH diffs AS (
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
FROM ranked GROUP BY split, capacity ORDER BY split, capacity""",
    "budget": """WITH parts AS (
  SELECT policy, capacity, split, SUM(hits) AS h, SUM(tokens) AS n,
         100.0 * SUM(hits) / SUM(tokens) AS pct
  FROM batches GROUP BY policy, capacity, split
), limits AS (
  SELECT policy, capacity, MIN(pct) AS floor_pct, 100.0*SUM(h)/SUM(n) AS pooled
  FROM parts GROUP BY policy, capacity
), choices AS (
  SELECT policy, COALESCE(MIN(CASE WHEN floor_pct >= {target} THEN capacity END),0) AS capacity,
         MAX(capacity) AS last_cap,
         COALESCE(MIN(CASE WHEN pooled >= {target} THEN capacity END),0) AS pooled_capacity
  FROM limits GROUP BY policy
)
SELECT c.policy, c.capacity, MIN(p.split) AS worst_split, l.floor_pct AS min_pct,
       c.pooled_capacity
FROM choices c JOIN limits l ON c.policy=l.policy
 AND l.capacity=CASE WHEN c.capacity=0 THEN c.last_cap ELSE c.capacity END
JOIN parts p ON l.policy=p.policy AND l.capacity=p.capacity AND p.pct=l.floor_pct
GROUP BY c.policy, c.capacity, l.floor_pct, c.pooled_capacity ORDER BY c.policy"""
}


def demo(pack, out):
    meta, _ = load(pack)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=False)
    runs, summary = [], []
    for task, template in REFERENCE.items():
        run = out / task
        start(pack, task, run, "reference", "Python reference · SQL v1")
        act(run, "inspect")
        act(run, "query", "SELECT split, count(distinct batch) AS n FROM batches GROUP BY split ORDER BY split")
        result = act(run, "submit", template.format(target=meta["threshold"]))
        if result["status"] != "pass":
            raise ValueError(f"参考解未通过 {task} {result}")
        runs.append(run)
    run = out / "negative"
    start(pack, "budget", run, "calibration", "Negative control · pooled only")
    act(run, "inspect")
    act(run, "submit", REFERENCE["budget"].format(target=meta["threshold"]).replace(
        "floor_pct >=", "pooled >="))
    runs.append(run)
    for run in runs:
        record = replay(run)
        summary.append(dict(run=run.name, task=record["header"]["task"],
                            kind=record["header"]["kind"], calls=len(record["events"]),
                            verdict=record["final"]["status"], tail=record["tail"]))
    save(out / "summary.json", summary)
    export(runs, out / "traces.jsonl")
    return runs, summary
