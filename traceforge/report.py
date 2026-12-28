"""Render verified events only. The viewer makes no network requests."""
from pathlib import Path
from .pack import dump
from .session import replay


def render(runs, out):
    data = []
    for run in runs:
        report = replay(run)
        data.append({k: report[k] for k in ("header", "manifest", "events", "tail")})
    if not data:
        raise ValueError("至少需要一次运行")
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf8")
    payload = dump(data).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    with Path(out).open("x", encoding="utf8", newline="\n") as f:
        f.write(template.replace("/*RECORDS*/", payload))
    return {"verified": len(data), "report": str(out)}
