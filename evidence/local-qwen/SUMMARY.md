# 本地模型基线（2026-12-28）

这是一次真实的本地工具调用基线：模型只收到任务约定、表结构说明以及自己调用 `inspect` / `query` / `submit` 的返回结果，没有参考解、没有人工修改 SQL。所有运行按 `kind=agent` 存档，并可用 `traceforge replay` 逐步复算。

**范围限制**：只跑现有的 `packs/main` 三个任务，不是独立来源留出集，也不是主办方隐藏集；模型和本机环境属于开发者一侧，不能当作官方成绩。

## 固定设置

- 运行器：`agent_baseline.py`，调用本机 Ollama `/api/chat`，`stream=false`、`think=false`。
- 采样：`temperature=0`、`seed=42`、`num_ctx=8192`、`num_predict=512`。
- 预算：最多 12 次工具调用、3 次 `submit`、20 轮模型回复；解析失败不记为工具调用。
- 提示：只含任务标题、目标、契约、输出列、主键和数据库列说明。

## 模型版本

| 模型 | 参数量 / 量化 | 上下文 | 摘要（digest） |
| --- | --- | --- | --- |
| `qwen2.5-coder:1.5b` | 1.54B / Q4_K_M | 32768 | `d7372fd828518a4d38b1eb196c673c31a85f2ed302b3d1e406c4c2d1b64a0668` |
| `qwen3.5:4b` | 4.21B / Q4_K_M | 262144 | `d8b0f5e9760cd1682034f292d7ef72ec46f432149be0df7574bf2d6e92e38c04` |

摘要由本机 Ollama `/api/tags` 读取；模型版本可能随上游更新而变化。

## 结果

| 模型 | 任务 | 结果 | 分数 | 调用 / 提交 | 轮数 | 输出 token | 备注 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| qwen2.5-coder:1.5b | weights | partial | 4/14 | 5 / 3 | 5 | 380 | 漏 `batches` 列；整数除法截断；宏平均公式错误 |
| qwen2.5-coder:1.5b | paired | partial | 4/14 | 5 / 3 | 5 | 456 | 没有按 batch 自连接；胜/平/差公式错误；最差批次取 MIN(batch) |
| qwen2.5-coder:1.5b | budget | failed | 0/12 | 4 / 3 | 4 | 372 | 把策略过滤成 split 名称；用 `hits>=94` 代替命中率；未做分组容量决策 |
| qwen3.5:4b | weights | **pass** | 14/14 | 2 / 1 | 2 | 116 | inspect 后一次提交通过 |
| qwen3.5:4b | paired | failed | 0/14 | 4 / 3 | 4 | 881 | 提交 SQL 报错 `ambiguous column name: split`，三次均未修复 |
| qwen3.5:4b | budget | partial | 5/12 | 4 / 3 | 4 | 732 | 容量取 `MIN(capacity)=262144`，未绑定三组阈值；子查询缺 capacity，`min_pct` 为 NULL |

汇总：`qwen2.5-coder:1.5b` 0/3 完全通过（2 partial、1 failed）；`qwen3.5:4b` 1/3 完全通过（1 pass、1 partial、1 failed）。合计 1/6 完全通过。解析重试次数均为 0。

## 失败类型（供后续评分器与失败案例表使用）

1. **口径与列契约错误**：漏输出列、整数除法导致百分比被截断、把“各批命中率的算术均值”写成 `AVG(hits)/SUM(tokens)`。这类答案看起来合理，但字段对不上。
2. **没有按主键配对**：`paired` 需要在每个 split、容量内按 batch 自连接 SLRU 与 LRU；模型直接对多策略行聚合，导致 pairs 翻倍、wins/ties/delta 错误。
3. **约束绑定错误**：`budget` 要求先按策略、容量、split 求命中率，再选择使三组都达标的最小容量；模型把阈值挂在单行 `hits` 上或只取全局 MIN(capacity)，并且 `min_pct` 子查询漏了容量关联。
4. **SQL 歧义未自查**：`qwen3.5:4b` 在 `paired` 中因自连接产生同名列，三次提交均报 `ambiguous column name: split`；它没有先 `query` 试跑再 `submit`。

## 复现

在本机启动 Ollama 并确保两个模型已拉取，然后从仓库根目录运行：

```bash
python agent_baseline.py --out evidence/local-qwen
```

注意 `--out` 目录必须尚不存在；脚本会重新生成六个运行目录和 `summary.json`。每个运行目录里的 `agent.json` 保存轮数、token、耗时、解析重试等遥测；`events.jsonl`、`answer.sql`、`score.json` 是 TraceForge 的标准可回放产物。

逐条回放：

```bash
python -m traceforge replay evidence/local-qwen/qwen2-5-coder-1-5b/weights
python -m traceforge replay evidence/local-qwen/qwen2-5-coder-1-5b/paired
python -m traceforge replay evidence/local-qwen/qwen2-5-coder-1-5b/budget
python -m traceforge replay evidence/local-qwen/qwen3-5-4b/weights
python -m traceforge replay evidence/local-qwen/qwen3-5-4b/paired
python -m traceforge replay evidence/local-qwen/qwen3-5-4b/budget
```
