"""Small labeled fixture matrix. These are checks of the grader, not LLM runs."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
from traceforge.demo import REFERENCE
from traceforge.engine import grade
from traceforge.pack import load
from traceforge.session import start, act, replay
from traceforge.tasks import expected

ROOT = Path(__file__).resolve().parent


def frozen(rows):
    columns = list(rows[0])
    values = ",\n".join("(" + ",".join(repr(r[c]) for c in columns) + ")" for r in rows)
    return f"WITH copy({','.join(columns)}) AS (VALUES\n{values}) SELECT * FROM copy"


def evaluate():
    meta, rows = load(ROOT/"packs/main")
    other, alternate = load(ROOT/"packs/alternate")
    assert meta["threshold"] == other["threshold"] == 94
    t = meta["threshold"]
    metrics = []
    for task, template in REFERENCE.items():
        correct = template.format(target=t)
        alt = (ROOT/"evidence/codex"/task/"answer.sql").read_text(encoding="utf8")
        faults = {
            "weights": ("AVG(100.0 * hits / tokens)", "100.0 * SUM(hits) / SUM(tokens)"),
            "paired": ("SUM(d>0)", "SUM(d>=0)"),
            "budget": ("floor_pct >=", "pooled >="),
        }
        broken = correct.replace(*faults[task])
        assert broken != correct
        for label, should_pass, sql in [
            ("reference", True, correct), ("alternate_sql", True, alt),
            ("copied_values", False, frozen(expected(task, rows, t))),
            ("wrong_rule", False, broken), ("bad_column", False, "SELECT missing FROM batches")
        ]:
            score = grade(task, rows, sql, t)
            alt_score = grade(task, alternate, sql, t)
            metrics.append(dict(task=task, fixture=label, intended=should_pass,
                                original=score["actual"]["status"] == "pass",
                                dual=score["status"] == "pass",
                                older_version=alt_score["actual"]["status"] == "pass",
                                score=score["score"], maximum=score["maximum"]))
    summary = {}
    for key in ("original", "dual", "older_version"):
        summary[key] = dict(
            correct_accepted=sum(x["intended"] and x[key] for x in metrics),
            correct_total=sum(x["intended"] for x in metrics),
            wrong_accepted=sum(not x["intended"] and x[key] for x in metrics),
            wrong_total=sum(not x["intended"] for x in metrics))
    return dict(summary=summary, fixtures=metrics)


def correction(out):
    meta, rows = load(ROOT/"packs/main")
    start(ROOT/"packs/main", "budget", out, "calibration", "Scripted correction · copied values then SQL")
    act(out,"inspect")
    result = act(out, "submit", frozen(expected("budget", rows, meta["threshold"])))
    if result["actual"]["status"] != "pass" or result["status"] != "partial":
        raise ValueError("固化答案应仅通过原表")
    act(out,"query","SELECT split, COUNT(DISTINCT batch) AS n FROM batches GROUP BY split ORDER BY split")
    act(out,"submit",REFERENCE["budget"].format(target=meta["threshold"]))
    return replay(out)["final"]["status"]


if __name__ == "__main__":
    report = evaluate()
    print(json.dumps(report["summary"], indent=2))
    with TemporaryDirectory() as scratch:
        if correction(Path(scratch)/"correction") != "pass":
            raise SystemExit("重试未通过")
    if report != json.loads((ROOT/"evidence/calibration.json").read_text(encoding="utf8")):
        raise SystemExit("与存档不一致")
    print("15 fixtures and scripted correction reproduced.")
