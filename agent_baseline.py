"""Run a small, reproducible local-model baseline through TraceForge's tools.

This is a real tool-calling loop against an Ollama server. It is not a
hand-written solution and it does not read the expected answers. The model
receives only the task contract and the results of its own inspect/query/submit
calls. Each run is stored as a normal TraceForge run (kind=agent).

Usage:
    python agent_baseline.py --out evidence/local-qwen
"""
import argparse
import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from traceforge.pack import load
from traceforge.session import act, compact, read, replay, start

OLLAMA = "http://127.0.0.1:11434/api/chat"
MODELS = ["qwen2.5-coder:1.5b", "qwen3.5:4b"]
TASKS = ["weights", "paired", "budget"]
MAX_MODEL_TURNS = 20
MAX_OUTPUT_TOKENS = 512

SYSTEM = """你是一个使用工具完成数据分析任务的 Agent。每次回复只输出一个 JSON 对象，不要 Markdown 代码块，不要额外解释。
可用工具：
1. {"tool":"inspect"} 查看表结构、容量、策略和示例行。
2. {"tool":"query","sql":"SELECT ..."} 执行一条只读 SQLite 查询，用于探索数据。
3. {"tool":"submit","sql":"SELECT ..."} 提交最终查询。评分器会在原表和一份改动了批次与命中量的对照表上分别运行；硬编码数字会失败。
数据库表 batches 的列：batch TEXT, capacity INTEGER, policy TEXT, requests INTEGER, tokens INTEGER, hits INTEGER, zero_outputs INTEGER, split TEXT。split 是 batch 第一个连字符前的部分。
请先理解任务，必要时 inspect 或 query，再 submit。最多 12 次工具调用、3 次 submit。只允许 SELECT 和常见 SQLite 聚合/窗口函数，结果最多 256 行。必须严格按任务要求的列名输出。"""


def chat(model, messages):
    body = json.dumps({
        "model": model, "messages": messages, "stream": False, "think": False,
        "options": {"temperature": 0, "seed": 42, "num_ctx": 8192,
                    "num_predict": MAX_OUTPUT_TOKENS},
    }).encode("utf8")
    request = urllib.request.Request(OLLAMA, data=body,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=180) as response:
        data = json.load(response)
    return data["message"]["content"], data.get("prompt_eval_count"), data.get("eval_count")


def parse_action(content):
    candidates = [content.strip()]
    candidates += re.findall(r"```(?:json)?\s*(.*?)```", content, flags=re.S | re.I)
    start_at = content.find("{")
    end_at = content.rfind("}")
    if 0 <= start_at < end_at:
        candidates.append(content[start_at:end_at + 1])
    for text in candidates:
        try:
            value = json.loads(text)
        except (json.JSONDecodeError, TypeError):
            continue
        if isinstance(value, dict) and isinstance(value.get("tool"), str):
            return value
    return None


def tool_result_view(tool, result):
    if tool == "inspect":
        view = {k: v for k, v in result.items() if k != "task"}
    elif tool == "query":
        view = dict(result)
        if "preview" in view:
            view["preview"] = view["preview"][:12]
    else:
        view = compact(result)
    text = json.dumps(view, ensure_ascii=False)
    return text if len(text) <= 3500 else text[:3500] + "…(截断)"


def actor_name(model):
    return (f"Ollama {model} / local / temperature 0 seed 42 / "
            "tool loop, no human help / max 12 calls, 3 submits")


def run_one(pack, task, run, model):
    meta, _ = load(pack)
    info = meta["tasks"][task]
    start(pack, task, run, kind="agent", actor=actor_name(model))
    prompt = (f"任务：{info['title']}\n目标：{info['goal']}\n"
              f"输出列：{', '.join(info['columns'])}\n主键：{', '.join(info['keys'])}\n"
              f"任务约定：{info['contract']}\n"
              "现在开始。第一步请只输出一个工具调用 JSON。")
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": prompt}]
    telemetry = {"model": model, "turn": 0, "parse_retries": 0, "prompt_tokens": 0,
                 "output_tokens": 0, "elapsed_s": 0.0, "tool_errors": []}
    last_sql = ""
    started = time.time()
    while True:
        head, _, _, events = read(run)
        used = len(events)
        submits = sum(e["action"]["tool"] == "submit" for e in events)
        last = events[-1]["result"] if events else None
        if last and last.get("status") == "pass":
            break
        if used >= 12 or submits >= 3:
            break
        if telemetry["turn"] >= MAX_MODEL_TURNS:
            telemetry["tool_errors"].append("model-turn-budget-exhausted")
            break
        content, prompt_n, output_n = chat(model, messages)
        telemetry["turn"] += 1
        telemetry["prompt_tokens"] += prompt_n or 0
        telemetry["output_tokens"] += output_n or 0
        messages.append({"role": "assistant", "content": content})
        action = parse_action(content)
        if action is None:
            telemetry["parse_retries"] += 1
            messages.append({"role": "user", "content":
                              "上一条不是有效的工具 JSON。请只输出一个 JSON 对象，"
                              "例如 {\"tool\":\"inspect\"} 或 {\"tool\":\"query\",\"sql\":\"SELECT ...\"}。"})
            continue
        tool = action.get("tool")
        sql = action.get("sql", "")
        if tool not in ("inspect", "query", "submit") or (tool != "inspect" and not isinstance(sql, str)):
            telemetry["parse_retries"] += 1
            messages.append({"role": "user", "content":
                              "工具调用无效。tool 只能是 inspect、query、submit；query 和 submit 需要字符串 sql。"})
            continue
        sql = sql if isinstance(sql, str) else ""
        # Reserve the final tool slot for a recorded submission.
        if tool != "submit" and used >= 11:
            telemetry["tool_errors"].append("call-budget-reserved-for-submit")
            sql = last_sql or ""
            tool = "submit"
        try:
            result = act(run, tool, sql)
        except Exception as error:  # input validation errors are model errors, not crashes
            telemetry["tool_errors"].append(f"{type(error).__name__}: {error}")
            messages.append({"role": "user", "content": f"工具返回错误：{error}。请修正后再试。"})
            continue
        if tool in ("query", "submit") and sql.strip():
            last_sql = sql
        if tool == "submit":
            messages.append({"role": "user", "content": "提交结果：" + tool_result_view(tool, result)})
        elif tool == "query":
            messages.append({"role": "user", "content": "查询结果：" + tool_result_view(tool, result)})
        else:
            messages.append({"role": "user", "content": "inspect 结果：" + tool_result_view(tool, result)})
    head, _, _, events = read(run)
    submits = [e for e in events if e["action"]["tool"] == "submit"]
    if not submits:
        # A failed empty submission keeps the run replayable while recording no answer.
        act(run, "submit", "")
        head, _, _, events = read(run)
        submits = [e for e in events if e["action"]["tool"] == "submit"]
    report = replay(run)
    score = report["final"]
    telemetry.update({
        "task": task, "run": str(run), "calls": len(events),
        "submits": len(submits), "status": score["status"],
        "score": score["score"], "maximum": score["maximum"],
        "elapsed_s": round(time.time() - started, 2),
        "tail": report["tail"],
    })
    (Path(run) / "agent.json").write_text(
        json.dumps(telemetry, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    return telemetry


def slug(model):
    return re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pack", default="packs/main")
    parser.add_argument("--out", default="evidence/local-qwen")
    parser.add_argument("--models", nargs="+", default=MODELS)
    parser.add_argument("--tasks", nargs="+", default=TASKS)
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=False)
    summary = []
    for model in args.models:
        for task in args.tasks:
            run = out / slug(model) / task
            print(f"== {model} / {task}", flush=True)
            item = run_one(args.pack, task, run, model)
            summary.append(item)
            print(json.dumps({k: item[k] for k in ("model", "task", "status", "score",
                                                   "maximum", "calls", "submits",
                                                   "elapsed_s")}, ensure_ascii=False),
                  flush=True)
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
