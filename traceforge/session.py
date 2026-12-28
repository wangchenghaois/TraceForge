"""Each run owns its inputs and actions. Replay rebuilds the database per step."""
import json
import platform
import sqlite3
from pathlib import Path

from . import __version__
from .engine import grade, query, SQL_LIMIT
from .pack import dump, load, save, sha, Row

LIMIT = 12
ATTEMPTS = 3
KINDS = ("reference", "agent", "calibration", "human")


def environment():
    return dict(python=platform.python_version(), sqlite=sqlite3.sqlite_version,
                traceforge=__version__, system=platform.system(), arch=platform.machine())


def start(pack, task, run, kind, actor):
    pack, run = Path(pack), Path(run)
    meta, rows = load(pack)
    if kind not in KINDS or not actor.strip() or task not in meta["tasks"]:
        raise ValueError("请选择任务并填写轨迹来源和执行者")
    header = dict(task=task, kind=kind, actor=actor, environment=environment(),
                  manifest_sha256=sha(dump(meta).encode()), max_calls=LIMIT,
                  max_submits=ATTEMPTS)
    run.mkdir(parents=True, exist_ok=False)
    (run / "batches.csv").write_bytes((pack / "batches.csv").read_bytes())
    save(run / "manifest.json", meta)
    save(run / "header.json", header)
    (run / "events.jsonl").touch(exist_ok=False)
    return dict(header=header, task=meta["tasks"][task], source=meta["source"],
                rows=len(rows), tools=["inspect", "query", "submit"])


def read(run):
    run = Path(run)
    meta, rows = load(run)
    head = json.loads((run / "header.json").read_text(encoding="utf8"))
    if (sha(dump(meta).encode()) != head["manifest_sha256"]
            or head["task"] not in meta["tasks"] or head["kind"] not in KINDS
            or head["max_calls"] != LIMIT or head["max_submits"] != ATTEMPTS
            or head["environment"]["traceforge"] != __version__):
        raise ValueError("任务、工具版本或调用预算已改变")
    events = [json.loads(line) for line in
              (run / "events.jsonl").read_text(encoding="utf8").splitlines()]
    return head, meta, rows, events


def perform(head, meta, rows, action):
    tool, sql = action["tool"], action["sql"]
    if not isinstance(sql, str) or len(sql.encode()) > SQL_LIMIT:
        raise ValueError("操作输入过长")
    if tool == "inspect" and not sql:
        return dict(columns=[*Row._fields, "split"], table="batches",
                    rows=len(rows), example=rows[0]._asdict() | {"split": rows[0].split},
                    policies=sorted({r.policy for r in rows}),
                    capacities=sorted({r.capacity for r in rows}),
                    threshold=meta["threshold"], task=meta["tasks"][head["task"]])
    if tool == "query":
        try:
            data = query(rows, sql)
            return dict(count=len(data), preview=data[:16], truncated=len(data) > 16)
        except (sqlite3.Error, ValueError, OverflowError) as e:
            return dict(error=str(e))
    if tool == "submit":
        return grade(head["task"], rows, sql, meta["threshold"])
    raise ValueError("操作无效，支持 inspect、query 和 submit")


def prior(head, events):
    return events[-1]["sha256"] if events else sha(dump(head).encode())


def event(head, meta, rows, previous, action):
    submissions = [x for x in previous if x["action"]["tool"] == "submit"]
    if len(previous) >= LIMIT or len(submissions) >= ATTEMPTS or (
            submissions and submissions[-1]["result"]["status"] == "pass"):
        raise ValueError("任务已通过或预算耗尽，请重置到新目录")
    result = perform(head, meta, rows, action)
    body = dict(step=len(previous)+1, previous=prior(head, previous),
                action=action, result=result)
    return body | {"sha256": sha(dump(body).encode())}


def replay(run, required=True):
    run = Path(run)
    head, meta, rows, events = read(run)
    verified, final = [], None
    for item in events:
        rebuilt = event(head, meta, rows, verified, item["action"])
        if dump(rebuilt) != dump(item):
            raise ValueError(f"回放不一致，首次分歧在第 {len(verified)+1} 步")
        verified.append(rebuilt)
        if item["action"]["tool"] == "submit":
            final = rebuilt
    if not final and required:
        raise ValueError("没有可核验的提交")
    if final:
        if (run / "answer.sql").read_bytes() != final["action"]["sql"].encode():
            raise ValueError("answer.sql 与轨迹不一致")
        if dump(json.loads((run / "score.json").read_text(encoding="utf8"))) != dump(final["result"]):
            raise ValueError("score.json 与复算不一致")
    elif (run / "answer.sql").exists() or (run / "score.json").exists():
        raise ValueError("存在未记录的产物")
    return dict(header=head, manifest=meta, events=verified,
                final=final["result"] if final else None, tail=prior(head, verified),
                replay_environment=environment())


def act(run, tool, sql=""):
    run = Path(run)
    replay(run, required=False)
    head, meta, rows, events = read(run)
    item = event(head, meta, rows, events, dict(tool=tool, sql=sql))
    if tool == "submit":
        (run / "answer.sql").write_bytes(sql.encode())
        save(run / "score.json", item["result"])
    with (run / "events.jsonl").open("a", encoding="utf8", newline="\n") as f:
        f.write(dump(item) + "\n")
    return item["result"]


def compact(result):
    if "status" not in result:
        return result
    return {k: (v if k not in ("actual", "control") else {
        "status": v["status"], "error": v.get("error"),
        "issues": [item for item in v["checks"] if item["good"] < item["total"]]})
        for k, v in result.items()}


def export(runs, path):
    records = []
    for run in runs:
        report = replay(run)
        record = dict(header=report["header"], task=report["manifest"]["tasks"][report["header"]["task"]],
                      source=report["manifest"]["source"], rights=report["manifest"]["rights"],
                      input_sha256=report["manifest"]["sha256"], events=report["events"],
                      verdict=report["final"]["status"], tail=report["tail"])
        records.append(dump(record))
    with Path(path).open("x", encoding="utf8", newline="\n") as out:
        out.write("\n".join(records) + "\n")
    return len(records)
