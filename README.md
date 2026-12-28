# TraceForge

把缓存仿真实验的批次汇总表转换成**可重置、可执行、可自动验证**的 Agent 数据分析任务。

TraceForge 面向课题 **8.1 构建 Agent 长程推理数据的开源工具** 做一个可复现的本地原型：它固定起始材料与任务约定，记录每一步工具调用和环境反馈，用独立的 Python 计算核对提交的 SQL，并把同一条 SQL 放到改动过的对照表上复查，以识别“只对原表有效”的硬编码答案。

> 当前状态：`0.1.0` 本地原型。含一次可回放的本地小模型工具调用基线（见 `evidence/local-qwen/SUMMARY.md`），但它不是独立来源留出集，也不是主办方评测，且不含真实 SGLang 服务的命中率结果。任务包来源与许可证见 `NOTICE`。

## 一个具体例子

在 `packs/main` 的 LRU 记录里，1,048,576 token 容量下总体命中率为 **94.30%**，但内部留出组 `hold` 只有 **92.01%**。如果验收条件是“每组都达到 94%”，只看总体会选 1,048,576，按组检查则要选 2,097,152。任务 `budget` 要求 Agent 提交能同时算出这两种口径的 SQL，而不是数字。

另一个可用于复核的例子：在 262,144 token 容量下直接平均各批命中率，会把这份样本的 LRU 加权命中率从 54.9921% 估成 52.8180%，低估约 2.17 个百分点（`bias_pp = -2.1741012925`）。

## 快速开始

要求 Python >= 3.11，无第三方依赖。

```bash
python -m pip install .
python -m unittest -v
python calibration.py
python -m traceforge demo runs/demo
```

也可以在仓库根目录不安装直接运行 `python -m traceforge ...`。以下示例均以仓库根目录为当前目录（任务包路径指向本地的 `packs/`）；如果在别处运行，请把 `packs/main` 换成实际路径或使用 `demo --pack`。`demo`、`start`、`report`、`export` 的输出路径必须尚不存在；`start` 每次都会建立独立目录并保留以前的所有运行。

生成一个可离线打开的轨迹报告：

```text
runs/demo/report.html
evidence/report.html        # 已存档的多来源运行
```

## 三个任务

任务包由 `packs/<name>/manifest.json` 和 `batches.csv` 组成。`batches.csv` 每行是一批冷启动仿真记录：

```text
batch,capacity,policy,requests,tokens,hits,zero_outputs
```

`split` 由 `batch` 的首个连字符前缀得到，评测要求输入包含 `dev`、`cal`、`hold` 三组，容量至少两档，策略至少包含 `lru` 和 `slru`，且矩阵完整配对。

| 任务 | 目标 | 主键 | 输出列 |
| --- | --- | --- | --- |
| `weights` | 批均值偏差审计：比较按 token 加权的命中率与各批命中率的算术均值 | `capacity, policy` | `capacity, policy, batches, total_tokens, weighted_pct, macro_pct, bias_pp` |
| `paired` | 同批次策略对照：在每个 split、容量内配对 SLRU 与 LRU | `split, capacity` | `split, capacity, pairs, wins, ties, delta_pp, worst_batch` |
| `budget` | 分组容量决策：选出使三组各自达到阈值的最小容量，并对照只看总体的容量 | `policy` | `policy, capacity, worst_split, min_pct, pooled_capacity` |

完整要求（包括并列时按字典序取首项、无解填 `0`、百分数保留容差等）保存在任务包的 `manifest.json` 中。

## 工作流

```bash
# 从批次表固定一个新任务包；来源、授权和阈值必须明确填写
python -m traceforge build packs/main/batches.csv packs/new \
  --origin "我的仿真批次汇总" --rights "本地验证；发布前核实授权" --threshold 94

# 重置出一次全新运行，并标明轨迹来源与执行者
python -m traceforge start packs/main weights runs/my-run \
  --kind agent --actor "my agent / model / config"

# 三个工具：只读查看材料、执行 SELECT 查询、提交并评分
python -m traceforge inspect runs/my-run
python -m traceforge query runs/my-run --sql "SELECT split, COUNT(*) FROM batches GROUP BY split"
python -m traceforge submit runs/my-run --file answer.sql

# 从零复算每一步哈希，核对 answer.sql 与 score.json
python -m traceforge replay runs/my-run

# 导出可复查 JSONL，或生成不联网的 HTML 报告
python -m traceforge export runs/out.jsonl runs/my-run
python -m traceforge report runs/report.html runs/my-run
```

`start --kind` 可选 `reference`、`agent`、`calibration`、`human`，用来区分脚本参考、Agent 实跑、评分校准与人工操作；`actor` 应写清模型版本、工具环境或开发者参与情况。

## 评分与防抄机制

- `traceforge/tasks.py` 用 `fractions.Fraction` 独立计算每项期望结果，不执行提交的 SQL、不读取历史答案，也不保存黄金数字。
- `traceforge/engine.py` 对每个字段逐项比对，百分数和百分点绝对容差为 `1e-6`，整数必须精确匹配。
- 提交会同时在**原表**和由 `variation()` 生成的**确定性对照表**上运行。只有两边全部检查通过才算 `pass`；仅原表通过为 `partial`；两边都不通过为 `failed`。总分分别是 `weights` / `paired` 14 分、`budget` 12 分。
- SQL 在内存 SQLite 中运行：仅允许 `SELECT` 与白名单函数、`query_only`、进度限制、结果最多 256 行、SQL 最长 6000 字节、禁止 ATTACH 与写入。
- 每次运行最多 12 次操作、至多 3 次提交；通过或预算耗尽后必须在新目录重置，不能覆盖历史运行。
- 每条事件保存 `previous` 和 `sha256` 形成哈希链，并绑定输入指纹、工具版本、执行环境与任务版本；`replay` 会逐步重建并验证。
- `viewer.html` 只展示已复算事件，设置 `Content-Security-Policy` 为 `default-src 'none'`，不发起网络请求，且对嵌入 JSON 做 HTML 安全转义。

## 已验证的内容

以下都是本地原型结果，不是独立模型评测。

| 检查 | 结果 | 复现方式 |
| --- | --- | --- |
| 单元测试 | 22 项通过，51 个子测试通过 | `python -m unittest -v` 或 `python -m pytest -q` |
| 参考解与另一套 SQL | 两个任务包（`main` / `alternate`）各 3 个任务全部 `pass` | `python -m unittest -v` |
| 评分器校准（15 个事先标注样例） | 6 个正确解全部被接受；只验原表时 9 个错例有 3 个被误收；加对照表复算后 9 个错例全部被识别，6 个正确解仍全部通过 | `python calibration.py` |
| 另一版批次表单表核对 | 6 个正确解通过，9 个错例全部被拒绝 | `python calibration.py`（`older_version`） |
| 存档运行回放 | `evidence/` 下 18 条运行全部复算一致 | `python -m unittest -v`、`test_archived_traces` |
| 固定答案重试 | 先提交抄录数字得 `partial`，再提交 SQL 得 `pass` | `evidence/reference/correction` |
| 本地小模型工具调用基线（2 个模型 × 3 个任务） | 6 次中 1 次完全 `pass`（`qwen3.5:4b` 的 `weights`）；其余为 3 次 `partial`、2 次 `failed`；6 次均可回放 | `python agent_baseline.py --out evidence/local-qwen`，说明见 `evidence/local-qwen/SUMMARY.md` |

存档中的 `evidence/codex/` 是交互式开发者运行（`kind=agent`，执行者注明此前接触过参考示范），**不是盲测成绩**；`evidence/reference/` 是 Python 参考示范；`evidence/alternate/` 是在另一版汇总表上的参考示范；`evidence/calibration.json` 是上述 15 个样例的逐项记录。

`evidence/local-qwen/` 是本地 Ollama 中 `qwen2.5-coder:1.5b` 与 `qwen3.5:4b` 的真实工具调用基线（`kind=agent`，固定 `temperature=0`、`seed=42`、12 次调用 / 3 次提交预算，无人工改 SQL）。它们只跑现有任务包，**不是独立来源留出集，也不是盲测或官方成绩**；逐任务结果、模型摘要和失败类型见 `evidence/local-qwen/SUMMARY.md`。

## 目录结构

```text
traceforge/
  pack.py       批次表校验、输入指纹与任务包生成
  tasks.py      任务契约、独立 Python 期望值与确定性对照表
  engine.py     只读 SQLite 工具、逐字段评分与双表复查
  session.py    独立重置、事件哈希链、回放、导出
  demo.py       参考示范、错例与 JSONL 生成
  report.py     离线 HTML 报告生成
  viewer.html   报告页面模板
packs/          两个已固定的任务包及其 manifest
evidence/       参考解、错例、修正轨迹、交互运行、校准记录与本地模型基线
runs/quick/     一次本地 demo 产物（可重新生成）
calibration.py  15 个标注样例的评分器校准
agent_baseline.py  通过 Ollama 运行的本地小模型工具调用基线
test_traceforge.py
```

## 数据来源与边界

- `packs/main` 来自 **KVReplay 0.3.1 / AgentX Weka 256k** 的 CPU 仿真批次汇总，共 816 行、51 个批次、4 档容量 × 4 种策略；`packs/alternate` 来自 **KVReplay 0.3.0** 的同类汇总。两者共用同一批原始会话，不能当作独立留出集。
- 原始 AgentX 数据为 SemiAnalysis `cc-traces-weka-062126-256k`（revision `8fecd2fc56694469f758f0afbbb6335ad3043740`，数据集许可证为 Apache-2.0）；本仓库只包含聚合后的批次计数，不含原始轨迹文本，归属和许可证见 `NOTICE`。
- 任务包 `manifest.json` 的 `rights` 字段保留了构建时的本地验证声明；进一步再分发时仍应保留 `NOTICE` 中的来源与许可证说明。
- 这里验证的是单机原型：任务约定、重置、轨迹回放、评分器、换表复算，以及一次本地小模型基线。还没有独立来源的新工作空间、独立来源留出集或主办方隐藏集评测；这些是下一阶段工作。
- 备选课题 3.2 的 KVReplay 项目在其独立目录中，当前只有 CPU 仿真结果，尚未与真实 SGLang 服务校准，不能把 CPU 仿真当成真机成绩。

## 许可证

代码建议采用 Apache-2.0，见 `LICENSE`；任务数据按原始材料与汇总表的授权范围使用。
