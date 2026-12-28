"""Task contracts, independent Python answers and material variations."""
from collections import defaultdict
from fractions import Fraction

from .pack import Row

CONTRACT = (
    "输入是 batches 表，每行是一批冷启动仿真记录。split 由 batch 的首个连字符前缀得到。"
    "命中率以百分数计，按 100 × 总 hits / 总 tokens 计算。"
    "请提交一条只读 SQLite 查询，输出下列全部列，列、行顺序不限。"
    "所有整数精确匹配，百分数及百分点的绝对容差均为 0.000001。"
    "同一 SQL 还会在变更批次和命中量的校准表上运行。"
)


def cases(threshold):
    def spec(title, goal, keys, cols):
        return dict(title=title, goal=goal, keys=keys.split(), columns=cols.split(),
                    contract=CONTRACT, deliverable="answer.sql", rubric="recompute/1")
    return {
        "weights": spec("批均值偏差审计",
            "逐容量、逐策略合并全部批次。报告批次数、总输入 token、加权命中率、"
            "各批命中率的算术均值和偏差（算术均值减加权值，单位为百分点）。",
            "capacity policy",
            "capacity policy batches total_tokens weighted_pct macro_pct bias_pp"),
        "paired": spec("同批次策略对照",
            "在每个 split 和容量内按 batch 配对 SLRU 与 LRU。报告批次数、"
            "SLRU 严格胜出的批次数、平局数、总体命中率差（SLRU 减 LRU，百分点）"
            "及损失最大的批次（按 SLRU 命中量减 LRU 命中量升序，平局按 batch 字典序取首项）。",
            "split capacity", "split capacity pairs wins ties delta_pp worst_batch"),
        "budget": spec("分组容量决策",
            f"每种策略选出使 dev、cal、hold 三组各自命中率均不低于 {threshold:g}% 的最小容量。"
            "若无解，capacity 填 0，并在已测最大容量上报告瓶颈。"
            "输出该档最低的分组命中率及其分组名，并列按分组名字典序取首项。"
            "另报只检查总体命中率时选出的最小容量，无解填 0。",
            "policy", "policy capacity worst_split min_pct pooled_capacity"),
    }


def groups(rows, *fields):
    out = defaultdict(list)
    for row in rows:
        out[tuple(getattr(row, f) for f in fields)].append(row)
    return out


def rate(rows):
    return Fraction(100 * sum(r.hits for r in rows), sum(r.tokens for r in rows))


def expected(task, rows, threshold):
    """No SQL, no recorded submissions and no cached golden numbers."""
    out = []
    if task == "weights":
        for (cap, p), batch in groups(rows, "capacity", "policy").items():
            macro = sum(rate([r]) for r in batch) / len(batch)
            weighted = rate(batch)
            out.append(dict(capacity=cap, policy=p, batches=len(batch),
                            total_tokens=sum(r.tokens for r in batch),
                            weighted_pct=float(weighted), macro_pct=float(macro),
                            bias_pp=float(macro - weighted)))
    elif task == "paired":
        for (split, cap), batch in groups(rows, "split", "capacity").items():
            lru = {r.batch: r for r in batch if r.policy == "lru"}
            slru = {r.batch: r for r in batch if r.policy == "slru"}
            diffs = {b: slru[b].hits - r.hits for b, r in lru.items()}
            out.append(dict(split=split, capacity=cap, pairs=len(diffs),
                            wins=sum(d > 0 for d in diffs.values()),
                            ties=sum(d == 0 for d in diffs.values()),
                            delta_pp=float(rate(slru.values()) - rate(lru.values())),
                            worst_batch=min(diffs, key=lambda b: (diffs[b], b))))
    elif task == "budget":
        target = Fraction(str(threshold))
        for (p,), batch in groups(rows, "policy").items():
            floors, pooled = {}, {}
            for (cap,), cell in groups(batch, "capacity").items():
                pooled[cap] = rate(cell)
                floors[cap] = min((rate(part), name)
                                  for (name,), part in groups(cell, "split").items())
            cap = min((c for c, (x, _) in floors.items() if x >= target), default=0)
            val, split = floors[cap or max(floors)]
            out.append(dict(policy=p, capacity=cap, worst_split=split,
                            min_pct=float(val), pooled_capacity=min(
                                (c for c, x in pooled.items() if x >= target), default=0)))
    else:
        raise ValueError("未知任务")
    return sorted(out, key=lambda r: tuple(r[k] for k in cases(threshold)[task]["keys"]))


def variation(rows):
    """Deterministic artificial negative-control data, never a held-out benchmark."""
    ids = {b: i for i, b in enumerate(sorted({r.batch for r in rows}))}
    caps = sorted({r.capacity for r in rows})
    policies = sorted({r.policy for r in rows})
    out = []
    for r in rows:
        i = ids[r.batch]
        j = caps.index(r.capacity)
        k = policies.index(r.policy)
        n = 100000 + 733 * i
        # Flat cells exercise ties, the last policy exercises the no-solution case.
        pct = 71 if k == len(policies)-1 else (
            100 if j == len(caps)-1 else 83 + ((i + k * (i % 3)) % 14))
        out.append(Row(f"{r.split}-{50000 + i}", r.capacity + 7, r.policy,
                       100 + i, n, pct * n // 100, 0))
    return out
