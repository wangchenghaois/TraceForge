"""Build a small, immutable workspace out of a KVReplay batch export."""
import csv
import hashlib
import io
import json
import math
import re
from pathlib import Path
from typing import NamedTuple


class Row(NamedTuple):
    batch: str
    capacity: int
    policy: str
    requests: int
    tokens: int
    hits: int
    zero_outputs: int

    @property
    def split(self):
        return self.batch.split("-", 1)[0]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def dump(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))


def save(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2, ensure_ascii=False,
                                     allow_nan=False) + "\n", encoding="utf8", newline="\n")


def parse(raw):
    if len(raw) > 4_000_000:
        raise ValueError("材料超过 4 MB，请仅提供批次汇总表")
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig")), strict=True)
    if next(reader, []) != list(Row._fields):
        raise ValueError("列名或顺序应为 " + ",".join(Row._fields))
    rows, seen, loads = [], set(), {}
    for line, fields in enumerate(reader, 2):
        if len(fields) != 7:
            raise ValueError(f"第 {line} 行列数异常")
        b, c, p, n, t, h, z = fields
        if not re.fullmatch(r"(dev|cal|hold)-[0-9]{1,8}", b) or not re.fullmatch(
                r"[a-z][a-z0-9_]{0,23}", p):
            raise ValueError(f"第 {line} 行批次或策略标识非法")
        if not all(re.fullmatch(r"[0-9]{1,14}", s) for s in (c, n, t, h, z)):
            raise ValueError(f"第 {line} 行计数必须为非负整数")
        row = Row(b, int(c), p, int(n), int(t), int(h), int(z))
        if not (row.capacity > 0 and 0 < row.requests <= row.tokens
                and row.hits <= row.tokens and row.zero_outputs <= row.requests):
            raise ValueError(f"第 {line} 行计数越界")
        key = row[:3]
        if key in seen:
            raise ValueError(f"重复记录 {key}")
        seen.add(key)
        load = row.requests, row.tokens, row.zero_outputs
        if loads.setdefault(b, load) != load:
            raise ValueError(f"批次 {b} 未按同一负载配对")
        rows.append(row)
    policies = {r.policy for r in rows}
    caps = sorted({r.capacity for r in rows})
    if not {"lru", "slru"} <= policies or len(caps) < 2:
        raise ValueError("至少需要 lru、slru 和两档容量")
    if {r.split for r in rows} != {"cal", "dev", "hold"}:
        raise ValueError("需要 dev、cal、hold 三组")
    if len(rows) != len(loads) * len(caps) * len(policies):
        raise ValueError("矩阵不完整，存在未配对的批次、策略或容量")
    if len(caps) * len(policies) > 128 or len(rows) > 40000:
        raise ValueError("超出原型规模上限")
    return sorted(rows)


def build(source, target, origin, rights, threshold=94.0):
    from .tasks import cases
    if not origin.strip() or not rights.strip() or not 0 < threshold <= 100:
        raise ValueError("请注明来源、授权情况和有效百分比阈值")
    raw = Path(source).read_bytes()
    rows = parse(raw)
    target = Path(target)
    manifest = dict(schema="traceforge/1", source=origin, rights=rights,
                    input="batches.csv", sha256=sha(raw), rows=len(rows),
                    threshold=float(threshold), tasks=cases(float(threshold)))
    target.mkdir(exist_ok=False, parents=True)
    (target / "batches.csv").write_bytes(raw)
    save(target / "manifest.json", manifest)
    return manifest


def load(folder):
    from .tasks import cases
    folder = Path(folder)
    meta = json.loads((folder / "manifest.json").read_text(encoding="utf8"))
    raw = (folder / "batches.csv").read_bytes()
    if meta["schema"] != "traceforge/1" or sha(raw) != meta["sha256"]:
        raise ValueError("任务版本或输入指纹不一致")
    rows = parse(raw)
    t = meta["threshold"]
    if not math.isfinite(t) or not 0 < t <= 100 or len(rows) != meta["rows"] or meta["tasks"] != cases(t):
        raise ValueError("任务说明、行数或评分版本不符")
    return meta, rows
