import csv
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from traceforge.demo import REFERENCE, demo
from traceforge.engine import grade, query
from traceforge.pack import build, load, parse, Row
from traceforge.report import render
from traceforge.session import act, export, replay, start
from traceforge.tasks import expected, variation

BASE = Path(__file__).resolve().parent
MAIN = BASE / "packs/main"
ALT = BASE / "packs/alternate"


def csv_bytes(rows):
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(Row._fields)
    writer.writerows(rows)
    return buf.getvalue().encode()


class Inputs(unittest.TestCase):
    def setUp(self):
        self.meta, self.rows = load(MAIN)

    def test_real_shape(self):
        self.assertEqual(len(self.rows), 816)
        self.assertEqual(len({r.batch for r in self.rows}), 51)
        self.assertNotEqual(self.meta["sha256"], load(ALT)[0]["sha256"])

    def test_corrupt_rows(self):
        r = self.rows[0]
        for bad in (r._replace(batch="unknown"), r._replace(policy="<x>"),
                    r._replace(hits=r.tokens + 1), r._replace(tokens=0),
                    r._replace(requests=r.requests+1), r._replace(zero_outputs=-1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(csv_bytes([bad] + self.rows[1:]))

    def test_missing_duplicate_or_unpaired(self):
        for rows in (self.rows[1:], self.rows + self.rows[:1],
                     [r for r in self.rows if r.split != "hold"]):
            with self.assertRaises(ValueError):
                parse(csv_bytes(rows))

    def test_invalid_threshold_or_source(self):
        with tempfile.TemporaryDirectory() as d:
            for threshold in (float("nan"), 0, 101):
                with self.assertRaises(ValueError):
                    build(MAIN/"batches.csv", Path(d)/"pack", "src", "local", threshold)
            with self.assertRaises(ValueError):
                build(MAIN/"batches.csv", Path(d)/"pack", " ", "local")

    def test_reordered_input(self):
        self.assertEqual(parse(csv_bytes(list(reversed(self.rows)))), self.rows)


class Scoring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load(MAIN)[1]

    def test_reference_and_alternate_sql(self):
        for source in (MAIN, ALT):
            meta, rows = load(source)
            for task in REFERENCE:
                sql = (BASE/"evidence/codex"/task/"answer.sql").read_text(encoding="utf8")
                for code in (sql, REFERENCE[task].format(target=94)):
                    with self.subTest(task=task, source=source):
                        g = grade(task, rows, code, meta["threshold"])
                        self.assertEqual(g["status"], "pass", str(g["actual"]["checks"]))

    def test_constant_answers_detected(self):
        vals = expected("budget", self.rows, 94)
        sql = " UNION ALL ".join(
            "SELECT " + ", ".join(f"{v!r} AS {k}" for k, v in row.items())
            for row in vals)
        g = grade("budget", self.rows, sql, 94)
        self.assertEqual(g["actual"]["status"], "pass")
        self.assertEqual(g["status"], "partial")
        self.assertNotEqual(g["control"]["status"], "pass")

    def test_rounded_output(self):
        sql = REFERENCE["weights"].replace("AVG(100.0 * hits / tokens)",
                                            "ROUND(AVG(100.0 * hits / tokens), 2)")
        self.assertEqual(grade("weights", self.rows, sql, 94)["status"], "partial")

    def test_duplicate_output(self):
        sql = REFERENCE["weights"].split("ORDER BY")[0] + (
            "UNION ALL SELECT *,macro_pct-weighted_pct FROM a")
        g = grade("weights", self.rows, sql, 94)
        self.assertEqual(g["actual"]["checks"][1]["good"], 0)

    def test_altered_names_and_capacity_constraints(self):
        rows = variation(self.rows)
        self.assertIn(0, [r["capacity"] for r in expected("budget",rows,94)])
        for t in (1, 71, 94, 99.9, 100):
            result = grade("budget",rows,REFERENCE["budget"].format(target=t), t)
            self.assertEqual(result["status"], "pass")

    def test_subgroup_changes_choice(self):
        result = expected("budget", self.rows, 94)
        lru = next(r for r in result if r["policy"] == "lru")
        self.assertEqual((lru["capacity"], lru["pooled_capacity"]), (2097152, 1048576))
        self.assertEqual(sum(r["capacity"] != r["pooled_capacity"] for r in result), 3)

    def test_counterexample_weighted(self):
        w = expected("weights", self.rows, 94)
        lru = next(r for r in w if r["capacity"] == 262144 and r["policy"] == "lru")
        self.assertAlmostEqual(lru["bias_pp"], -2.1741012925)
        self.assertEqual(lru["total_tokens"], 6891228864)

    def test_wrong_query(self):
        g = grade("paired", self.rows, "SELECT bogus FROM batches", 94)
        self.assertEqual(g["status"], "failed")
        self.assertEqual(g["score"], 0)

    def test_read_only_limits(self):
        for sql in ("DELETE FROM batches", "PRAGMA user_version", "SELECT random()",
                    "SELECT 1; SELECT 2", "SELECT * FROM batches", "SELECT 1 AS x, 2 AS x",
                    "SELECT 1e999", "SELECT 1" + " " * 6100,
                    "SELECT COUNT(*) FROM batches a, batches b, batches c"):
            with self.subTest(sql=sql[:50]), self.assertRaises((ValueError, sqlite3.Error)):
                query(self.rows, sql)


class Recording(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory()
        self.addCleanup(self.scratch.cleanup)
        self.tmp = Path(self.scratch.name)
        self.run = self.tmp/"run"
        start(MAIN, "weights", self.run, "human", "offline unit test")

    def test_isolated_reset(self):
        act(self.run, "inspect")
        start(self.run, "weights", self.tmp/"new", "human", "test")
        self.assertEqual((self.tmp/"new/events.jsonl").stat().st_size, 0)
        self.assertEqual((self.run/"batches.csv").read_bytes(), (self.tmp/"new/batches.csv").read_bytes())
        with self.assertRaises(FileExistsError):
            start(MAIN, "weights", self.run, "human", "test")
        with self.assertRaises(ValueError):
            replay(self.run)

    def test_retry_and_stop(self):
        act(self.run, "submit", "SELECT missing FROM batches")
        act(self.run, "submit", REFERENCE["weights"])
        self.assertEqual(replay(self.run)["final"]["status"], "pass")
        with self.assertRaises(ValueError):
            act(self.run, "inspect")
        self.assertEqual(export([self.run],self.tmp/"out.jsonl"), 1)
        j = json.loads((self.tmp/"out.jsonl").read_text(encoding="utf8"))
        self.assertEqual(j["events"][0]["result"]["status"], "failed")

    def test_budget(self):
        for _ in range(12):
            act(self.run, "query", "SELECT 1")
        with self.assertRaises(ValueError):
            act(self.run, "inspect")

    def test_submission_limit(self):
        for _ in range(3):
            act(self.run,"submit","SELECT 0 AS invalid")
        with self.assertRaises(ValueError):
            act(self.run, "submit", REFERENCE["weights"])

    def test_tampering(self):
        act(self.run, "inspect")
        act(self.run, "submit", REFERENCE["weights"])
        for name in ("batches.csv", "answer.sql", "events.jsonl", "score.json", "manifest.json", "header.json"):
            path = self.run/name
            before = path.read_bytes()
            path.write_bytes(before+b"x")
            with self.subTest(name=name), self.assertRaises(ValueError):
                replay(self.run)
            path.write_bytes(before)
        events = self.run/"events.jsonl"
        events.write_bytes(events.read_bytes().replace(b'"rows":816', b'"rows":800'))
        with self.assertRaisesRegex(ValueError, "第 1 步"):
            replay(self.run)

    def test_html_safe_and_exclusive(self):
        act(self.run,"query","SELECT '</script><em>test</em>' AS note")
        act(self.run,"submit",REFERENCE["weights"])
        doc = self.tmp/"test.html"
        render([self.run], doc)
        self.assertNotIn("</script><em>", doc.read_text(encoding="utf8"))
        with self.assertRaises(FileExistsError):
            render([self.run], doc)

    def test_swap_and_demo(self):
        pack = self.tmp/"alternate"
        build(ALT/"batches.csv", pack, "test fixture", "local")
        _, summary = demo(pack, self.tmp/"ref")
        self.assertEqual([x["verdict"] for x in summary], ["pass"]*3+["partial"])

    def test_archived_traces(self):
        archive = list((BASE/"evidence").glob("*/*/header.json"))
        self.assertGreaterEqual(len(archive), 11)
        for file in archive:
            with self.subTest(file=file):
                replay(file.parent)


if __name__ == "__main__":
    unittest.main()
