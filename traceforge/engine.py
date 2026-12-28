"""Read-only SQLite tools and an independent, field-level verifier."""
from contextlib import closing
import math
import sqlite3

from .tasks import cases, expected, variation

SQL_LIMIT = 6000
ACTIONS = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ}
FUNCTIONS = set("abs avg cast coalesce count dense_rank first_value ifnull lag lead "
                "lower max min nullif rank round row_number substr sum total upper".split())


def allow(action, name, func, db, source):
    if action in ACTIONS or (action == sqlite3.SQLITE_FUNCTION and func in FUNCTIONS):
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def query(rows, sql):
    if not isinstance(sql, str) or not sql.strip() or len(sql.encode()) > SQL_LIMIT:
        raise ValueError("SQL 不能为空或超过 6000 字节")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("""CREATE TABLE batches(batch TEXT, capacity INTEGER, policy TEXT,
                   requests INTEGER, tokens INTEGER, hits INTEGER, zero_outputs INTEGER, split TEXT)""")
        db.executemany("INSERT INTO batches VALUES(?,?,?,?,?,?,?,?)", [(*r, r.split) for r in rows])
        db.execute("PRAGMA query_only=ON")
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8192)
        db.setlimit(sqlite3.SQLITE_LIMIT_COLUMN, 24)
        db.setlimit(sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 50)
        db.setlimit(sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 8)
        db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 0)
        db.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
        db.set_authorizer(allow)
        budget = iter(range(5000))
        db.set_progress_handler(lambda: next(budget, None) is None, 1000)
        cur = db.execute(sql)
        if not cur.description:
            raise ValueError("请提交 SELECT 查询")
        cols = [col[0] for col in cur.description]
        if len(cols) != len(set(cols)) or any(len(c) > 100 for c in cols):
            raise ValueError("列名重复或太长")
        result = []
        for record in cur:
            if len(result) >= 256:
                raise ValueError("结果超过 256 行，请分组或限制行数")
            for value in record:
                if (isinstance(value, bytes) or isinstance(value, str) and len(value) > 200
                        or isinstance(value, float) and not math.isfinite(value)):
                    raise ValueError("结果含不支持的类型或过长文本")
            result.append(dict(zip(cols, record)))
        return result


def matches(value, target):
    if isinstance(target, float):
        return isinstance(value, (int, float)) and abs(value - target) <= 1e-6
    return value == target


def check(task, rows, sql, threshold):
    contract = cases(threshold)[task]
    keys = contract["keys"]
    fields = [c for c in contract["columns"] if c not in keys]
    gold = expected(task, rows, threshold)
    try:
        got = query(rows, sql)
    except (sqlite3.Error, ValueError, OverflowError) as e:
        return dict(status="failed", error=str(e), checks=[], rows=[])
    def key(r):
        return tuple(r.get(k) for k in keys)
    table = {key(r): r for r in got}
    checks = []

    def record(name, good, count, sample=None):
        checks.append(dict(field=name, good=good, total=count, example=sample))
    record("columns", int(bool(got) and set(got[0]) == set(contract["columns"])), 1)
    record("unique_keys", int(len(got) == len(table) == len(gold)
                              and set(table) == {key(row) for row in gold}), 1)
    for field in fields:
        misses = []
        for row in gold:
            value = table.get(key(row), {}).get(field)
            if not matches(value, row[field]):
                misses.append(dict(key=list(key(row)), got=value, expected=row[field]))
        record(field, len(gold)-len(misses), len(gold), misses[0] if misses else None)
    total = sum(c["good"] == c["total"] for c in checks)
    status = "pass" if total == len(checks) else ("partial" if total else "failed")
    return dict(status=status, checks=checks, rows=got)


def grade(task, rows, sql, threshold):
    actual = check(task, rows, sql, threshold)
    probe = check(task, variation(rows), sql, threshold)
    checks = actual["checks"] + probe["checks"]
    passed = sum(item["good"] == item["total"] for item in checks)
    maximum = 2 * (2 + len(cases(threshold)[task]["columns"]) - len(cases(threshold)[task]["keys"]))
    status = "pass" if passed == maximum else ("partial" if passed else "failed")
    return dict(status=status, score=passed, maximum=maximum, actual=actual, control=probe)
