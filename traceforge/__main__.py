"""Command-line entry point. All filesystem paths are local."""
import argparse
import csv
import json
from pathlib import Path
import sqlite3
import sys
from . import __version__
from .pack import build
from .session import start, act, replay, compact, export, KINDS
from .demo import demo


def parse():
    parser = argparse.ArgumentParser(prog="python -m traceforge", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(required=True, dest="command")
    create = sub.add_parser("build", help="从批次表生成固定任务包")
    create.add_argument("csv")
    create.add_argument("target")
    create.add_argument("--origin", required=True)
    create.add_argument("--rights", required=True)
    create.add_argument("--threshold", type=float, default=94)
    init = sub.add_parser("start", help="重置到一个新目录，保留以前的所有运行")
    init.add_argument("pack")
    init.add_argument("task", choices=("weights", "paired", "budget"))
    init.add_argument("run")
    init.add_argument("--kind", choices=KINDS, required=True)
    init.add_argument("--actor", required=True)
    for name in ("inspect", "query", "submit", "replay"):
        tool = sub.add_parser(name)
        tool.add_argument("run")
        if name in ("query", "submit"):
            src = tool.add_mutually_exclusive_group(required=True)
            src.add_argument("--sql")
            src.add_argument("--file", type=Path)
    for name in ("report", "export"):
        multi = sub.add_parser(name)
        multi.add_argument("out", type=Path)
        multi.add_argument("runs", nargs="+")
    sample = sub.add_parser("demo", help="生成参考示范、错例、JSONL 和离线报告")
    sample.add_argument("out", type=Path)
    sample.add_argument("--pack", default="packs/main")
    return parser.parse_args()


def main():
    args = parse()
    name = args.command
    if name == "build":
        return build(args.csv, args.target, args.origin, args.rights, args.threshold)
    if name == "start":
        return start(args.pack, args.task, args.run, args.kind, args.actor)
    if name == "inspect":
        return act(args.run, "inspect")
    if name in ("query", "submit"):
        sql = args.file.read_text(encoding="utf-8-sig") if args.file else args.sql
        return compact(act(args.run, name, sql))
    if name == "replay":
        report = replay(args.run)
        return dict(consistent=True, steps=len(report["events"]),
                    tail=report["tail"], verdict=compact(report["final"]))
    if name == "export":
        return dict(records=export(args.runs, args.out))
    from .report import render
    if name == "report":
        return render(args.runs, args.out)
    if name == "demo":
        runs, summary = demo(args.pack, args.out)
        render(runs, args.out / "report.html")
        return summary


def cli():
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2, allow_nan=False))
    except (OSError, ValueError, KeyError, TypeError, csv.Error, sqlite3.Error, OverflowError) as error:
        print(f"TraceForge: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(cli())
