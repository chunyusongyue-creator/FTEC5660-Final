# AlphaResearch V5.2 独立复现与 Report 数据生成指南（保留 V5 历史步骤）

- 适用模型：**`three-statement-dcf-5`**（模型版本不变）
- 当前版本：**V5.2**（2026-12-21）
- 交付基线：GitHub 仓库 `FTEC5660-Final`，`main` 分支
- 固定 Demo：PIT **2025-03-30** · 历史 **2023、2024** · 预测 **2025、2026、2027** · Base 每股估值约 **111.1542 CNY** · 历史派息率约 **68.9205%** · 基本面 **10 类 / 88 项指标**

本指南供朋友从 GitHub 重新 clone 后独立完成实验、生成新版结果并撰写 Report。
**V5 正式结果只能来自正式代码和正式导出**；旧版本数值（例如 `two-mode-demo-2` 的
109.8867、旧文档中的 125.99）不能冒充 V5 或 V5.2 结果。V5.2 当前状态与 V5/V5.1
历史记录见 [`V5_DELIVERY_STATUS.md`](V5_DELIVERY_STATUS.md)，正式产物见
[`acceptance_artifacts/revision_5/README.md`](acceptance_artifacts/revision_5/README.md)。

V5.2 最终本地验收（2026-12-21）在待发布业务源码上得到 **531 passed / 5 skipped / 1
warning / 0 failed**，并完成真实 BYD 002594 三份年报的 Production 全链（225 行
审核数据、真实 Agent/AI、18 条提案、5 批准/13 拒绝）、BYD 300/300 与 Fixed Demo
49/49 独立复算、上传模式 Replay 无 Key 复现、8 个本地正式导出和真实浏览器定向证据。
验收审批通过正式接口执行并标记为 **Agent-Assisted Approval**，不是真实人工审批。
V5.2 特定验收产物为本地证据，不随本仓库分发；Git 中公开的 7 个正式产物仍是 V5
revision_5，不能当成 V5.2 的 BYD 输出。当前已知限制（包括 BYD DCF 不可用、Replay
保守重验、未知单位阻断、全量浏览器烟测超时、无生产身份认证、PIT 不能排除训练数据
未来信息、第四家公司尚未真实验收）集中在第 16 节；所有数字的实际含义以本指南中明确
标注的 V5 历史、V5.2 当前和本次运行记录为准。

本指南第 6–8 节的详细操作与命令保留为 **V5 历史流程**，仍适用于固定 Demo 和相同
金融契约；V5.1/V5.2 新增的审阅范围、AI 预算/Replay、上传模式绑定和新公司条件见
相应段落与 README。不要把 V5 的 485 项、V5.1 的 506 项、V5.2 的 531 项，或 V5.2
的 225 行 / 75 字段 / 49 项 / 300 项混为同一个计数。

> **诚实与安全边界（贯穿全部实验）**
> - 不在 Git、截图、日志或 Report 中写入 API Key、`.env`、私人数据库、上传原文或
>   用户历史记录。
> - 不伪造 Wiki 批准时间，不修改运行数据库来制造“批准后复用”。
> - PIT 控制只约束本项目可见的文件、事实和审批记录，**不能完全排除大模型训练数据
>   中已经包含的未来信息**。
> - Offline Replay 是历史归档回放，**不是新的 Live API 运行**；历史真实 AI 归档也
>   不代表本次新运行。
> - 涉及 DeepSeek Live API 的实验会产生真实费用，必须自行确认并记录用量；未配置
>   Key 时只做离线实验。
> - 本指南列出的离线/测试命令不需要真实 API 或浏览器；真实 API、上传和浏览器是否
>   执行，以本文件开头的 V5.2 状态及 `V5_DELIVERY_STATUS.md` 的历史记录为准，不能
>   把 V5 历史“未运行”记录当作当前版本结果。下面标为“在线/付费”的步骤需要你亲自
>   执行并由你记录；V5.2 验收的 Agent-Assisted Approval 也不能冒充真实人工审批。

## 0. 总体执行顺序

建议按以下顺序执行，避免旧输入或缺失数据库导致后续失败：

1. clone 仓库并创建虚拟环境（第 1 节）。
2. `python scripts/init_demo_data.py` 初始化种子；需要原始 PDF 时运行
   `python scripts/download_source_pdfs.py` 下载并校验（第 2 节）。
3. 配置 API Key（只在做 Live API 实验时需要，第 3 节）。
4. 启动项目并检查健康状态（第 4 节）。
5. 完成离线测试（第 5 节）。
6. 做 V5 固定 Demo 金融模型与独立复算（第 6 节）。
7. 做 RAG/Wiki 三组对照（第 7 节）。
8. 做 Traditional vs AI-Assisted 对照（第 8 节）。
9. 做 PDF 上传、补件、人工审核和上传模式正式建模（第 9 节）。
10. 做 Governance / PIT / Evidence / 人工审核验证（第 10 节）。
11. 做基本面分析和 Company Report（第 11 节）。
12. 做新的 Offline Replay 归档及持久化验证（第 12 节）。
13. 运行 Benchmark 与其他离线评估（第 13 节）。
14. 按第 14 节整理 Report 数据包（第 14 节）。
15. 对照第 15 节逐项记录前置条件、输出路径和成功判定。

## 1. Clone 原 GitHub 仓库及环境安装

Windows PowerShell：

```powershell
git clone https://github.com/chunyusongyue-creator/FTEC5660-Final.git FTEC5660-Final
cd FTEC5660-Final
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-app.txt
```

macOS / Linux：

```bash
git clone https://github.com/chunyusongyue-creator/FTEC5660-Final.git FTEC5660-Final
cd FTEC5660-Final
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements-app.txt
```

要求：

- Python **3.11+**（推荐 3.12）；Node.js **20+** 仅在运行前端测试时需要。
- 项目本身只需要 Python；浏览器验收不是普通运行的必需项。
- 如果下载的是 GitHub ZIP，解压后在 `FTEC5660-Final/` 内运行相同命令。
- 可选依赖：`requirements-optional.txt`（语义检索、历史研究脚本）和
  `requirements-graph.txt`（可选 LangGraph）。没有它们时，核心 BM25 和离线功能仍可运行。
- Windows 建议使用较短目录，避免 SQLite / workspace 路径过长。

在后续命令前可设置（PowerShell）：

```powershell
$env:PYTHONPATH = (Get-Location).Path
```

## 2. Seed 初始化及原始财报获取

### 2.1 初始化种子

```powershell
python scripts/init_demo_data.py
```

成功时应看到数据库统计：

- `filings=11`
- `facts=126`
- `chunks=5939`
- `ai_proposals=0`
- `offline_replay_archive=True`

脚本会恢复：

- `data/processed/research.db`：只读演示研究数据库；
- `outputs/snapshots/midea_2025_forecast.json`：旧版兼容快照（Legacy）；
- `outputs/snapshots/midea_2025_forecast_three-statement-dcf-5.json`：当前 V5 快照。

脚本不会恢复 Run、Wiki、RAG、上传文件或 API Key。已有数据库不会被静默覆盖；
需要重建时使用 `python scripts/init_demo_data.py --force`。不要用 `--force` 覆盖你正在
用于 Report 的运行数据。

### 2.2 原始财报（官方链接下载，不入 Git）

11 份原始财报不随仓库分发。运行以下命令，从
[`DATA_MANIFEST.md`](../DATA_MANIFEST.md) 记录的巨潮官方直链下载 9 份年报至
`data/raw/`、2 份季度报告至 `data/uploads/final/`，并核对文件名、字节数与 SHA-256：

```powershell
python scripts/download_source_pdfs.py
```

脚本会跳过已存在且字节数、SHA-256 都与清单一致的文件；若现有文件哈希不一致，会
明确报错且不覆盖，请先人工确认并移走错误文件后再运行。也可手动补件：从
`DATA_MANIFEST.md` 的官方渠道找到对应报告，放入清单指定路径并校验哈希。若官方链接
失效、受访问限制或无法确认对应版本，不要绕过限制。核对示例：

```powershell
Get-FileHash data\raw\000333_2024_annual.pdf -Algorithm SHA256
```

`data/raw/`、`data/uploads/`、`data/acceptance/` 均被 Git 忽略，不应提交。
如果尚未下载或无法补件，离线 Demo、固定 Demo 模型和大部分测试仍可运行，但涉及
PDF 原文下载/上传的测试会失败或跳过；这是环境数据缺失，不是业务代码失败。不要通过
删除或弱化测试来掩盖。季度 PDF 是可选材料；没有它们时，季度相关测试应跳过。

## 3. API 配置及安全要求

复制模板并填写自己的 Key：

```powershell
Copy-Item .env.example .env
# 只在自己的 .env 中填写 DEEPSEEK_API_KEY，不要把 .env 分享给任何人
```

`.env.example` 中的配置项：

```dotenv
DEEPSEEK_API_KEY=your_api_key_here
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_BASE_URL=https://api.deepseek.com
```

安全要求：

- `.env` 已被 Git 忽略；不要强制加入 Git，不要在 Report、聊天、截图中展示 Key。
- 不要把 `data/processed/agent_runtime.db`、`data/acceptance/`、`data/uploads/`、
  `data/workspaces/` 或私人运行数据库提交到 GitHub。
- 检查 `git status --ignored`，确保 Key、数据库、截图等没有被意外暂存。
- 每个 Live API 操作在 UI 中都有明确的付费确认；不要绕过确认，也不要把
  `ALPHA_REQUIRE_AI_REVIEW=0` 作为正常实验配置。
- 建议使用单独的实验 Key、设置额度或实验后轮换；费用以你自己的账户为准。
- Offline Demo 和 Offline Replay 不需要 Key，也不调用 DeepSeek。
- 检查配置：启动后访问 `/api/health`（`deepseek_configured`）或 `/api/live/status`，
  也可以看页面顶部状态。未配置时 Live API 返回 `AI_NOT_CONFIGURED`，不要降级伪装成
  已运行。

## 4. 项目启动方法

```powershell
python scripts/init_demo_data.py
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:8000`。API 文档在 `/docs`。停止服务用 `Ctrl+C`。如果端口
被占用，换一个端口（例如 `--port 8010`）并打开对应地址。确认运行的是当前代码：
看启动进程命令、`/api/health` 和新页面行为；不要复用仍在运行的旧 uvicorn 进程。

Windows 也可使用 `INSTALL_AND_START_WINDOWS.bat` 或 `start_windows.bat`。启动脚本
只在没有数据库时初始化 seed；如果已有数据库，不会自动重建。`scripts/start_acceptance.ps1`
依赖本机持久化验收数据库，不是普通复现的前提。

## 5. 离线测试方法

先完成 seed 初始化并放好原始 PDF（第 2 节）。以下测试不调用真实 LLM，不需要 API Key：

```powershell
python -m pytest tests -q
python scripts/check_frontend.py
node scripts/test_http_expectations.mjs
node scripts/frontend_runtime_check.mjs
```

建议保存日志（`report_data` 目录只放本地，见第 14 节）：

```powershell
New-Item -ItemType Directory -Force report_data\tests | Out-Null
python -m pytest tests -q *> report_data\tests\pytest_full.txt
python scripts/check_frontend.py *> report_data\tests\frontend_static.txt
node scripts/test_http_expectations.mjs *> report_data\tests\http_expectations.txt
node scripts/frontend_runtime_check.mjs *> report_data\tests\frontend_runtime.txt
```

针对 V5 金融和 AI 契约的额外离线检查：

```powershell
python -m pytest -q tests/test_p0_financial_reliability.py tests/test_financial_model.py tests/test_fundamentals.py tests/test_ai_scope_replay_comparison.py
```

核对 7 个正式产物 SHA-256（固定 Demo 正式导出，预期全部为 True）：

```powershell
$rec = Get-Content docs\acceptance_artifacts\revision_5\acceptance_summary.json -Raw | ConvertFrom-Json
foreach ($p in $rec.formal_exports.PSObject.Properties) {
  $file = Join-Path 'docs\acceptance_artifacts\revision_5\formal_exports' (Split-Path $p.Value.path -Leaf)
  $hash = (Get-FileHash $file -Algorithm SHA256).Hash.ToLower()
  '{0} {1}' -f ($hash -eq $p.Value.sha256), (Split-Path $p.Value.path -Leaf)
}
```

说明：

- 测试使用 Mock、Fixture、本地确定性逻辑或本地 `127.0.0.1` 提供方，不调用真实 DeepSeek。
- `node scripts/test_http_expectations.mjs` 是纯 Node 的期望 HTTP 记账单元测试，不启动
  服务、不访问网络。
- `node scripts/frontend_runtime_check.mjs` 用最小 DOM 离线执行真实前端脚本，不启动
  浏览器；它会写出 `.ui-temp/frontend_runtime_report.json`，可复制到 Report 数据目录。
- `node scripts/ui_browser_smoke.mjs` 会启动服务并驱动 Edge/Chrome。V5 历史验收未运行
  它；V5.2 当前全量烟测仍未通过（超时），但 Fixed Demo 定向验收为 11/11，BYD 有真实
  Edge 定向证据；不要把定向证据写成全量烟测通过。它属于可选的浏览器验收，不是离线
  pytest 的替代品。
- V5 历史验收记录为 485 passed / 2 skipped / 1 warning（487 collected），V5.1 为
  506/5/1，V5.2 当前为 **531 passed / 5 skipped / 1 warning / 0 failed**。这些是各自
  版本的记录，不是你自己机器上必然得到的数字。你的 Report 必须使用本次实际命令输出；
  只要出现 failure，就应调查原因，不要通过删测试、跳过测试或修改断言来“制造通过”。
- Windows 上如果出现 Python 临时目录/ACL 权限问题，先区分环境问题与业务失败。
  本项目的 `conftest.py` 已在 Windows 下把临时根目录放到仓库内 `.pytest-temp/`；
  不要为通过测试而修改业务代码或放宽安全边界。

## 6. V5 金融模型及独立计算复现

### 6.1 固定 Demo Traditional 模型

前置条件：完成第 2 节种子初始化；如需页面导出，先启动第 4 节服务。

步骤：

1. 打开 **Financial Modelling**。
2. 在数据源区域选择固定示例（**Sample / Fixed Demo**，PIT 2025-03-30）。
3. 核对：历史年份 2023、2024；预测年份 2025、2026、2027；Base 模型版本为
   `three-statement-dcf-5`。
4. 核对 Base 结果：EV ≈ 829,778,551（千元）、Equity ≈ 850,991,405（千元）、
   每股 ≈ **111.1542 CNY**；终值占 EV ≈ 84.07%；派息率约 **68.9205%**，来源
   `CASH_DIVIDENDS_DISCLOSED`。
5. 检查三表校验、Base/Bull/Bear 情景、敏感性、WACC 计算器与 Fundamental Analysis
   面板。
6. 用页面顶部按钮下载 JSON（**JSON**）、Markdown 和 Excel。JSON 是完整导出包，包含
   `model`、`fundamental_analysis`、`export_metadata`；这比只取原始模型 payload 更
   适合独立复算。
7. 记录下载文件名、文件大小和 SHA-256（例如
   `Get-FileHash report_data\model\fixed_demo_model.json -Algorithm SHA256`）。
8. 不要修改 `docs/acceptance_artifacts/revision_5/formal_exports/` 下的正式产物；
   你的新导出另存到本地 Report 数据目录。

当前 `validation`/`model_validation` 应显示校验通过；三表残差为 0 或系统标明的容差
范围内，DCF 现金桥接包含有息债务、可用现金、少数股东权益与非经营性金融资产。

### 6.2 独立金融计算验证（重点）

脚本：

```powershell
python scripts/init_demo_data.py
python scripts/independent_financial_recalc.py
# 你自己的新导出（推荐）：
python scripts/independent_financial_recalc.py --export report_data\model\fixed_demo_model.json --out report_data\model\independent_recalc.json
```

说明：

- 默认输入是已提交的 V5 正式 JSON 导出；用自己的新导出时必须传 `--export`。
- 脚本读取 JSON 导出和 `data/processed/research.db`；上传模式若使用 workspace 的
  `research.db`（例如经过上传或人工修订），追加
  `--db data/workspaces/<workspace-id>/research.db`。不导入 `src.finance` 的公式函数，
  不启动服务，不调用网络或 API。
- 它重新计算：原始事实 vs 模型历史值、资产负债/现金滚动恒等式、2023 COGS 重述、
  实际历史年度的 reviewed 基本面比率，以及 DCF（FCFF、终值、EV、净债务、NCI、
  非经营性金融资产、Equity、每股）。含“实际季度 + 剩余季度估计”的组合锚点年度
  不计入 reviewed 基本面；脚本改用 YTD+Q4 桥接独立核对组合年度，并检查该年度没有
  被混入 reviewed 基本面范围。
- V5 的 EV→Equity 桥接为：`EV − 净债务 − NCI + 非经营性金融资产`；派息率来自披露
  分红，不是旧版“默认 0”。
- 如果输入是只有 `model` 的原始 payload，没有 `fundamental_analysis`，脚本会把基本面
  比率检查标为 skipped；要得到完整检查请使用页面 JSON 导出的完整 bundle。
- 请通过 `--export` 传入自己的 JSON 导出，不依赖固定运行文件。

成功判定：脚本退出码为 0，输出 `failed: 0`，且 `skipped` 为空（使用完整 JSON bundle
时）。固定 Demo 为 49 项；上述 2026 组合锚点上传模型为 89 项（相对早期 88 项新增
`cash_roll_2026` 检查）；V5.2 的真实 BYD 独立复算为 **300/300**。**49、89、300 是
独立复算检查数，不是字段数**；当前 statements 提取器有 **75 个字段**，BYD 审核数据
225 行来自 3 个年度 × 75 个字段。把 `independent_recalc.json` 与输入导出的 SHA-256
一起保存。

### 6.3 可选：本地重生成两个工作簿

`docs/acceptance_artifacts/revision_5/formal_exports/` 已提供正式版本；只有在你需要验证
生成流程时才重跑。命令都从仓库根运行：

```powershell
$env:PYTHONPATH = (Get-Location).Path
python scripts\build_backtest_payload.py
python scripts\build_demo_eval_payload.py
python scripts\write_workbook.py --payload .ui-temp\backtest_payload.json --out outputs\AlphaResearch_Midea_Financial_Backtest.xlsx
python scripts\write_workbook.py --payload .ui-temp\demo_eval_payload.json --out outputs\AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx
```

输出在 `outputs/`（被 Git 忽略），不要覆盖 `formal_exports/`。当前权威工作簿是
`formal_exports/` 中的那两份和 16-sheet 正式模型工作簿。若重生成结果与正式产物的
SHA-256 不同，Report 中应如实说明差异并检查时间戳/环境，而不是静默替换正式产物。

## 7. RAG / Wiki 三组对照实验

目标：在相同模型、任务、公司、PIT 和最大轮数下，比较

1. **Baseline**：无历史 RAG、无可复用 Wiki；
2. **RAG Only**：有历史调查 RAG 提示，无已批准 Wiki；
3. **RAG + Approved Wiki**：有历史 RAG 提示，并有在 PIT 之前已批准、且来源指纹
   匹配的 Wiki 条目。

建议每组独立运行 **3 次**。这不是严格单变量因果实验：LLM 随机性、缓存、运行历史和
工具选择都会影响数字；Report 中应按描述性比较记录，不能把所有差异都归因于 RAG/Wiki。

### 7.1 前置条件与污染控制

- 完成种子初始化，配置自己的 Key，并明确授权付费调用。
- 每组每个重复使用**独立的 workspace ID**，避免历史 Run、RAG、Wiki 和缓存互相污染。
  `tool_cache` 也按 workspace 隔离；因此新 workspace 同时隔离工具缓存和知识库。
  UI 的 workspace 由浏览器 localStorage 的 `alpha-workspace-v1` 决定；可在自己的
  浏览器开发者工具执行（每次换成新的 UUID）：

  ```javascript
  localStorage.setItem('alpha-workspace-v1', '<new-uuid>');
  location.reload();
  ```

  也可以在 API 调用中使用同名 `X-Workspace-ID` 请求头。记录每个 workspace ID；
  不要用“Recover Run”把其他组的 Run 复制进来。
- 同一组内保持相同：公司 `000333`、年度 `2025`、PIT、`DEEPSEEK_MODEL`、最大轮数
  （例如 3）、任务提示（无额外 challenge）、是否批准 Wiki 的规则。
- **PIT 必须不早于 Wiki 批准时间**。建议选择一个在实验批准动作之后的 PIT（例如
  2027-01-15 或你实际执行日之后的日期），三组统一使用该 PIT。若坚持使用固定 Demo
  PIT 2025-03-30，则新批准的 Wiki 因批准时间晚于 PIT 而**不能**合法复用；此时
  RAG + Wiki 组复用数为 0 是正确结果，必须在 Report 中说明，不能伪造批准时间。
- RAG 由同一 workspace 的历史调查自动产生。为控制成本，建议在 RAG 组和 RAG+Wiki
  组的每个重复中，先用一次**离线**调查作为 seed（同公司/年度/PIT），再做被测量的
  Live 调查；如果使用 Live seed，记录并计入全部 token 成本。所有组的 seed 方法应
  一致，并在 Report 中记录。若需要 baseline 组完全没有历史 RAG，必须使用全新
  workspace，不能在同一 workspace 连续跑三次后仍称为 Baseline。
- 不得手工写入 `rag_hints`/`wiki_entries`、修改 `approved_at`、把 `as_of` 调到批准
  时间之前来制造“可复用”。
- 不要要求系统“保证没有未来信息”：PIT 只控制本项目数据与审批时间，无法控制模型
  训练语料中的信息。

### 7.2 执行顺序

对每个组、每个重复：

1. 新建 workspace（7.1）并记录 workspace ID。
2. 若是 RAG 或 RAG+Wiki 组：用相同公司/年度/PIT 先跑一次离线调查作为 seed；确认
   Run 完成并查看 `Historical RAG` 视图中是否出现 hint。RAG 组**不批准**任何 Wiki；
   RAG+Wiki 组只批准本组运行期间真实核验通过、且系统允许进入 Wiki 的 claim。
   Wiki 批准入口：**Reports & History** → 打开 seed Run → 对可批准 claim 点击
   `✓ Approve & Save to Wiki`（或 `POST /api/runs/{run_id}/claims/{claim_id}/approve`）；
   随后从 Verified Wiki 或 `/api/wiki` 读取真实 `approved_at`。
3. 记录 Wiki 的 `wiki_id`、`source_run`、`approved_at`、`valid_as_of`（来自
   Verified Wiki / `/api/wiki`），并确认 PIT ≥ 批准时间。**不要修改这些值**。
4. 记录当前 `DEEPSEEK_MODEL`、PIT、最大轮数和工作区，开始一次真实 Live 调查：
   - 页面：**Company Investigation** → 设置公司/年度/PIT/Execution Mode =
     `DeepSeek (live API)`/轮数 → **Start Investigation**；或 Financial Review 的
     模式卡片中选择 **Live API Test** 并勾选付费确认。
   - 同一 workspace 的历史 RAG 会自动参与；不要手工关闭/伪造 RAG。
5. 等待终态（通常是 `PENDING_HUMAN_REVIEW`）。记录 Run ID 和状态；失败/取消也要
   保存错误，不要重跑后丢弃失败记录。
6. 在 **Reports & History** 打开该 Run，下载：
   - 报告 JSON / Markdown / CSV；
   - `Download Full Audit History`（完整运行历史）；
   - 如使用 Live API，记录 `/api/live/runs/<run_id>/metrics` 的返回。
7. 在 **Knowledge Base → Historical RAG** 确认 hint 的 `ground_truth_allowed=false`、
   不进入 supporting evidence；在报告中记录 `rag_hints_retrieved`、
   `rag_influenced_plan`、`rag_hint_ids_used`。
8. 若对比两个 Run，使用 **Compare Runs**（要求同一 workspace）；跨 workspace 时只能
   手工合并指标表，不能把 `/api/live/compare` 的跨 workspace 比较当作同条件对照。
9. 保存 screenshots、Console/API 日志和本组指标表；不要用浏览器缓存中的旧 Run 冒充本次。

### 7.3 必须记录的指标

每行至少包含：

- `workspace_id`、`run_id`、组别、重复序号、PIT、`DEEPSEEK_MODEL`、最大轮数；
- `api_requests`、`api_tokens`、`api_tokens_status`（AVAILABLE / PARTIAL / UNKNOWN）、
  每次请求的 usage（若报告提供）；
- `tool_calls`、`tool_failures`、`llm_calls`、`reflection_rounds`、`rounds_completed`；
- `evidence_records`、`claims`、`claims_supported`、`claims_unresolved`；
- `rag_hints`、`rag_influenced_plan`、`rag_hint_ids_used`；
- `wiki_reused_claim_count`、`wiki_reused_claim_ids`、`wiki_full_coverage`、
  `wiki_partial_coverage`；
- `early_stop_reason`、实际运行时间（开始/结束时间差）、失败原因（如有）；
- 证据质量的人工说明（来源页码可追溯性、未解决事项、反证、是否只到
  `LITERAL_MATCHED`）；不要把“有证据引用”写成“已完全核验”。
- Wiki 批准记录（`wiki_id`、`approved_at`、`valid_as_of`、来源 Run/claim）。

字段来源：Run 导出、`/api/runs/<run_id>`、`/api/runs/<run_id>/export?format=json`、
`/api/live/runs/<run_id>/metrics`、`/api/live/compare`，以及报告中的 `metadata`、
`evidence_registry.statistics`、`claims`。token 状态为 UNKNOWN 时不要猜数字。

### 7.4 输出路径与成功判定

建议路径：

```text
report_data/experiments/rag_wiki/
  baseline/run_1/{run.json, report.md, metrics.json, screenshots/}
  rag_only/run_1/{seed_run.json, run.json, report.md, metrics.json, screenshots/}
  rag_plus_wiki/run_1/{seed_run.json, wiki_entries.json, run.json, metrics.json, screenshots/}
```

成功判定（不是仅看 token 变少）：

- Baseline 三次运行均 `rag_hints_retrieved=0`（或明确记录为 0）且
  `wiki_reused_claim_count=0`。
- RAG Only 在 seed 后有 RAG hint 记录；`wiki_reused_claim_count=0`；
  `rag_influenced_plan` 按实际值记录（可以是 false，不能为求效果强改）。
- RAG + Wiki 的批准均真实发生且 PIT 合法；满足来源指纹和完整覆盖时
  `wiki_reused_claim_count>0`，否则记录真实原因（PIT、来源不匹配、部分覆盖等）。
- 每组 3 个独立重复齐全；workspace、模型、公司、年度、PIT、最大轮数一致；没有
  借用其他组的 Wiki 或跨组复制 Run。
- 所有 Run 的 JSON/Markdown/metrics/日志/截图可对应到 Run ID，失败也没有被删除。
- RAG 只影响计划，不能被当作事实或数学证据。

## 8. Traditional 与 AI-Assisted 对照实验

### 8.1 前置条件

- 完成第 2 节种子初始化，模型数据基础与 PIT 明确（固定 Demo：PIT 2025-03-30；
  上传模式：`MODEL_READY` 的已审核会话并绑定正确数据版本）。
- 做真实新实验需要 DeepSeek Key、付费授权，并在 UI 勾选付费确认。
- 先保存 Traditional 模型；不要让 what-if 临时修改混入比较。比较页使用的是服务器端
  同数据基础的 Traditional Model，临时表单修改属于独立 what-if。
- 每次重复建议使用独立 workspace，记录 PIT、模型、数据版本、审核会话 ID。

### 8.2 执行顺序

1. 打开 **Financial Modelling**，选择数据源并确认固定 Demo 或已审核上传数据集。
2. 下载 Traditional JSON/Markdown/Excel；记录 SHA-256。
3. 在 **AI Forecast Assumptions** 面板选择 **Live API (paid)**，勾选付费确认，点击
   **Investigate with AI**。等待 proposal 生成；此时只能看到建议，不能进入模型。
4. 阅读每条 proposal 的证据、驱动项、置信度/验证状态和来源；逐条 **Approve** 或
   **Reject**。只有 APPROVED + VERIFIED 的假设可以进入重算；记录每条决定、时间和
   reviewer（如界面提供）。若由验收 Agent 在用户明确委托下代行审批，必须记录为
   **Agent-Assisted Approval**，不得写成真实人工审批。
5. 点击 **Show AI-assisted model**。检查：
   - 是否仍有未批准/未验证的 proposal 被排除；
   - Traditional vs AI-Assisted 比较是否为同一公司、PIT、数据版本和预测期间；
   - 比较状态若为 `NOT_RUN` / `NOT_APPROVED` / `BLOCKED_BASE_MISMATCH`，按原状态记录，
     不要强行补齐。
6. 下载 AI-Assisted JSON/Markdown/Excel；在固定 Demo 下再查看
   **Traditional vs AI-Assisted vs Actual** 面板（2025 年报只在快照验证后用于评价）。
7. 对 AI-Assisted 的完整 JSON 导出运行独立复算：

   ```powershell
   python scripts\independent_financial_recalc.py --export report_data\model\ai_assisted_model.json --out report_data\model\ai_assisted_recalc.json
   ```

8. 记录 AI 调用的 token、请求数、工具调用/耗时、proposal 数量、批准/拒绝数量、
   模型假设变化和比较结果；token 不可见时标记 UNKNOWN。

如果只想验证无 Key 的审批/重算流程，可在 Offline Replay 中查看归档建议并用
**Create independent demo session** 审批副本后点击 **Show AI-assisted model**；但必须
标注这是 **Offline Replay**，不是新的 Live API 结果，也不能把归档建议当作本次在线实验。

### 8.3 输出与成功判定

输出：Traditional 导出、AI proposal 原始响应/提案列表、决策记录、AI-Assisted 导出、
比较表、独立复算结果、token/请求日志、截图。建议每个重复一个子目录。
成功判定：proposal 从未自动生效；只有批准且验证的假设进入重算；比较基础一致；
比较状态与审批状态一致；Traditional 模型、冻结快照和历史归档未被修改；费用和用量
可追溯。若做稳定性比较，建议至少 3 次独立 Live 运行（使用相同基础与审批策略），
但不得把不同基础/不同 PIT 的数字算作同一比较。

## 9. PDF 上传、补件、审核与正式建模

### 9.1 前置条件

- 按第 2.2 节运行 `python scripts/download_source_pdfs.py`，将真实年报 PDF 下载到
  `data/raw/` 并核对 SHA-256；季度 PDF 可选，放入 `data/uploads/final/`。官方链接
  不可用时按 [DATA_MANIFEST](../DATA_MANIFEST.md) 人工补件，不绕过访问限制。
- 上传只是建立文本索引，**不会自动把数值变成已核验事实**。
- 上传模式的正式模型需要 `REVIEW_ACCEPTED`/`MODEL_GENERATED` 审核基础，并受 AI Gate
  约束。正式模型通常需要与审核会话绑定的 DeepSeek 调查；只跑离线调查时，生成正式
  模型会被正确拒绝。做完整链路需要付费 API；不做付费时，只能验证上传/筛查/离线
  调查/门禁拒绝，并在 Report 中标注 `NOT_RUN`。

### 9.2 执行顺序

1. 启动服务，打开 **Filing Watchlist & Uploads**。
2. 选择公司、Report Year、Publication Date、Filing Type（Annual / Correction），
   选择 PDF，点击 **Upload & Index PDF**。返回真实 `filing_id`/SHA-256；保存上传
   响应并核对 SHA-256 与源文件一致。
3. 使用 **Search PDF Text** 搜索 `营业收入`/`revenue` 等关键词，确认能定位到原文页码。
4. 如需来源可追溯的人工修订，使用 **Manually Attested Correction Data** 填写
   `source_id`、财年、指标、金额、单位并勾选人工确认；保存后检查数据版本变化，原始
   事实不被覆盖。
5. 打开 **Human-Governed Financial Review**，切到 **Uploaded Financial Analysis**，
   点击 **Start Review Session**。检查 Step 1 抽取数据和来源，以及 Step 2 的异常
   调查问题。
6. 做调查：
   - 离线调查：点击 **Investigate Anomalies**（不勾选付费）；之后生成正式模型应被
     AI Gate 拒绝（记录 409 与 `AI_REVIEW_MISMATCH`/`AI_REVIEW_REQUIRED`），这是治理
     成功，不是 bug。
   - 付费调查：勾选 **Allow a paid DeepSeek investigation** 再调查，并等待审核状态。
7. 如数据不完整：系统应进入 `AWAITING_DOCUMENT_SUPPLEMENT`，显示缺失字段、受阻公式
   和建议文件。只有实际上传了真实补充/更正文件后才恢复；不要手工改数据库的缺失
   状态。若没有真实缺失数据集，不要伪造补件流程，记录未触发原因。
8. 在 Reviewer 填审阅人，勾选两项确认（已查看问题及证据、接受未解决事项），点击
   **Accept Data & Generate Analysis**，检查 `REVIEW_ACCEPTED` 和冻结快照哈希。
   若由验收 Agent 在用户明确委托下代行，Reviewer/审批记录必须明确写
   **Agent-Assisted Approval**，不得冒充真实人工审核。
9. 点击 **Generate Reviewed Model**，等待 `MODEL_GENERATED`；检查模型质量、数据版本、
   快照/来源指纹、三表与 DCF 校验。
10. 点击 **Open Reviewed Model** 打开上传模式模型；下载完整 JSON/Markdown/Excel。
11. 如需独立复算，用步骤 10 的完整 JSON 导出运行第 6.2 节脚本；上传数据经修订时
    追加 `--db data/workspaces/<workspace-id>/research.db`，以便对照该 workspace 的
    原始事实。
12. 点击 **Download Review Report** 保存审核报告；如使用补件，保存补件/恢复前后的
    状态、版本和报告。

### 9.3 输出与成功判定

输出：上传响应（含 filing_id/SHA）、检索 chunk、审核会话 JSON/状态转换、审核报告
Markdown、正式模型 JSON/Markdown/Excel、独立复算 JSON、日志和截图。
成功判定：上传哈希一致；抽取来源可追溯；离线调查不能绕过正式模型门禁；只有有名称
的 reviewer 接受并满足 AI 审查条件后才能生成正式模型（Agent 代行时必须标记
**Agent-Assisted Approval**，不得冒充人工）；数据版本/快照在审核后不可被静默改变；
补件/拒绝补件都保留原调查结果；不存在直接改库绕过审核的操作。

季度补充/更正：只有拿到真实 Q3 或更正公告时才做。上传后在 Watchlist 搜索、登记人工
确认数据，检查是否出现新的数据版本；季度 CFF/FX 缺失时按 `ATTENTION_PARTIAL_Q4_CASH_FLOWS`
和 `quarterly_model_complete=false` 如实记录，不要把季度拼接模型说成完整年度核验。

### 9.4 新公司 / Production 上传（V5.2 适用条件）

Production 入口接受任意合法公司标识；内置三家公司仅用于 Fixed Demo/比较和显示，
不是生产白名单。**这不是对所有公司、所有财报版式或扫描 PDF 的通用成功承诺。**

使用新公司前至少满足：

- 文本型 PDF（无 OCR）、合法上传元数据、披露日期不晚于 PIT；默认取该 PIT 下最近
  三份可见年报，预测从最新可用 anchor 之后开始。
- 合并报表的金额单位可唯一识别为元/千元/万元/百万元/亿元；缺失或冲突会阻断。
- 每个审核年度可提取当前 **75** 个报表字段中的必需字段，且具备 filing/page/source_id
  来源；缺少关键字段、债务/费用分项或股本时暂停，不能把缺失当零。
- 股本来自年报股本附注或已确认 `MANUAL_ENTRY`；上传公司不继承 Midea 默认股数。
- 必需字段无法从披露定位时，不得伪造 filing/source；在审核界面按明确金额、单位、
  理由和人工确认记录为 `MANUAL_ENTRY`/`MANUAL_CONFIRMED`，不得把它写成财报原始数据。
- 审核数据达到 `COMPLETE`、0 blocking 并有有名称的 reviewer 接受；默认 AI-review
  gate 还要求同一 workspace/公司/PIT 的已完成 DeepSeek 调查、已核验 claim 和 reviewer
  处置。正式模型和 AI 提案的门禁不能被跳过；如由验收 Agent 代行审批，必须明确标记
  **Agent-Assisted Approval**，不得冒充人工作出。
- V5.2 只对 BYD 002594 做了真实完整业务验收；第四家真实公司尚未完整验收。`TESTCO`
  是重标 Midea 数据的契约测试，不是真实公司验收。不同公司可能仍需补件或人工确认。

建议顺序：启动服务 → **Uploaded Financial Analysis**（Production）→ 填公司/年度/PIT
→ 上传需要的年报 → **Human-Governed Financial Review** → **Start Review Session**
→ 检查抽取数据和问题 → 必要时补件/人工确认 → 满足审核与 AI Gate 条件后接受数据
→ **Generate Reviewed Model** → 下载导出、独立复算，再按需导出 Replay。真实 API
（Agent/AI）和 AI 辅助预测会产生费用并需单独授权；不能把离线调查说成真实 DeepSeek
调查。V5.2 的 8 个 BYD 导出、300 项复算和截图是本地证据，未随本仓库分发。

## 10. Governance、PIT、Evidence 与审核/审批验证

建议用单独一节记录以下检查（可在同一 workspace 里完成，但要记录 Run/会话 ID）：

| 检查 | 操作 | 期望与成功判定 |
|---|---|---|
| 固定 Demo PIT | 查看固定 Demo 模型和导出 | 历史仅 2023/2024；2025 年报只用于评价，不进入模型输入 |
| PIT 可见性 | 选早于文件披露日的 PIT 查看调查/上传数据；再选晚于披露日的 PIT | 前者排除该 filing，后者才可见；不得靠 UI 绕过时间 |
| 离线调查门禁 | 上传/审核会话中以 offline 调查后尝试 Generate Reviewed Model | 409；状态不是 `MODEL_GENERATED`；如出现 AI 错误码，照实记录 |
| 审核/批准 | 未填写 Reviewer 或未确认“已查看问题及证据”时尝试 Accept | 被拒绝；两项确认的实际勾选状态写入审核记录，确认后进入 REVIEW_ACCEPTED。Agent 代行时必须记录为 Agent-Assisted Approval |
| 快照保护 | 重跑 freeze 或修改 frozen snapshot | 哈希不一致时拒绝覆盖；离线自动测试覆盖 |
| AI 假设门禁 | 生成 proposal 后不批准，查看 AI-Assisted/比较 | `NOT_RUN`/`NOT_APPROVED`；未批准假设不进入计算 |
| Wiki PIT | 批准 Wiki 后用 PIT 早于批准时间运行；再用 PIT 不早于批准运行 | 前次复用为 0；后次在来源匹配时复用；真实批准时间不可改 |
| Evidence | 打开 Evidence Ledger / claim 证据 | 有 filing、页码、chunk、值；级别到 `LITERAL_MATCHED` 为止，不夸称为完整人工核验 |
| Wiki 同源 | 仅在同一 workspace、同签名/数据版本下复用 | 跨 workspace 或不同来源不得复用 |
| 历史与回放 | 查看 Offline Replay 标记与归档来源 | 明确 `is_live_call=false`，不得冒充本次 Live API |

输出：每项检查的 UI/API 截图或 JSON、状态码、Run/Session ID、通过/失败/未运行原因。
如果某项因没有 Key、没有 PDF 或没有真实补件而未执行，写 `NOT_RUN` 并说明，不要
写“通过”。

## 11. 基本面分析与 Company Report

### 11.1 基本面分析

前置条件：种子初始化；固定 Demo 模型或已审核上传模型。固定 Demo 应显示 10 类、
88 项指标，历史年份 2023、2024。

步骤：

1. 非固定 Demo 模型可在 Financial Modelling → Fundamental Analysis 面板输入可选市场
   参数（股价、日期、股数、市值）；没有市场参数时，市场类指标应为 N/A，不能编造。
2. 检查公式、定义、来源字段、缺失状态和 `statement_inputs`；缺失不应显示为 0。
3. 下载的完整 JSON 中核对：
   - `fundamental_analysis.status = OK`；
   - `len(metrics) = 88`；
   - `len(categories) = 10`；
   - `years = 2023/2024`（V5 固定 Demo）。
4. 如使用 API：`POST /api/model/000333/fundamentals` 可从前端当前模型状态重算；
   `expected_context_hash` 防止页面状态过期。不要绕过该哈希。

### 11.2 Company Report

步骤：

1. 在 **Company Investigation** 运行一次调查（Offline Demo 即可验证基本报告；上传模式
   可有自己的报告）。
2. 在 **Reports & History** 打开 Run；查看 Company Analysis / Comprehensive Report，
   以及 JSON/CSV/Markdown 导出。
3. 如已有审核后正式模型，核对 Company Report 的正式期间、增长和比率段使用 reviewed
   model payload；peer benchmark、filing-fact error audit、full-statement layer、
   raw screening candidates 仍是单独标注的部分。
4. 保存报告 JSON/CSV/Markdown、来源证据和模型导出；记录 Run ID、版本、数据版本和 PIT。

成功判定：基本面指标与模型历史值一致、缺失为 N/A、无市场数据时市场倍数为 N/A；
Company Report 的正式段与模型基础一致，未把 peer/filing audit 混写为同一基线；
报告中没有虚构证据或行号。

## 12. Offline Replay 生成及持久化验证

### 12.1 前置条件

- 已完成一次真实 Live API AI 运行并生成 proposal；配置和授权正常；记录 Run ID、
  proposal ID、model、prompt 版本和 token 用量（若可得）。
- 归档只做只读保存，不发起新的 API 调用。历史 `G_ai_proposals.json` 不得被覆盖，
  UI 仍可能将其作为旧版历史证据。

### 12.2 生成新归档

1. 在 Financial Modelling 的 AI 面板生成并审阅 Live API proposals；可批准/拒绝，
   也可以保留 PROPOSED，但归档会如实记录状态。
2. 点击生成的 **Export current live run to Offline Replay**（仅 Live API 且有 proposal
   时出现）并在确认框中确认；或调用 `POST /api/model/<company>/ai-replay/export`
   （Fixed Demo 的旧 `/api/model/000333/...` 路径仍保留），请求体至少含
   `mode: "fixed_demo"`（或 `uploaded`）和 `confirm: true`；Uploaded 还必须带已审核
   的 `session_id` 和对应 `as_of`，必要时传 `run_id`。
3. 记录返回的 `archive_id`、`path`、`source_sha256`、`archive_complete`、
   `limitation_codes`、`proposal_count`、`run_ids` 和 `manifest_path`。
4. 默认输出位置（以仓库根为基准）：
   - `docs/acceptance_artifacts/ai_replay/replay_<company>_<mode>_<as-of>_<archive_id>.json`
   - `docs/acceptance_artifacts/replay_manifest.json`
   旧归档和 `G_ai_proposals.json` 保留为历史记录；manifest 的 `current` 指针只指向
   本次 scope 的当前归档。生成的文件是否提交到你自己的分支由你决定；Report 引用的
   SHA-256 必须与文件一致。

### 12.3 持久化与无 Key 验证

1. 停止并重启 uvicorn（保留运行时数据库和归档文件）。再次打开 Offline Replay，确认
   能读取新归档的 proposal、原 Run ID、PIT、模型版本、证据、置信度、验证状态和审批
   状态。
2. 在**不配置 DEEPSEEK_API_KEY** 的新进程或环境中打开 Offline Replay，确认仍可读取且
   不会发起调用；Live API 应显示未配置，而不是静默回退。
3. 检查 `replay_manifest.json` 当前指针和新归档 SHA-256，保存 manifest 副本。
4. 检查页面/报告是否显示 `is_live_call=false` 和归档不完整限制；如
   `archive_complete=false`，在 Report 中列出 `limitation_codes`，不能声称已完整归档
   提示词、原始响应或 token。
5. 重新启动后检查 Run、Wiki、审核会话仍可从本地运行库恢复；这些运行时数据库不提交
   Git，Report 只引用必要的脱敏导出和本地证据。

成功判定：新归档文件生成且 manifest 指向正确；旧归档仍可读且未被覆盖；无 Key 可回放；
无新增 API 调用；状态/限制如实显示；重启后数据仍在。历史归档和旧版 replay 不能写成
本次 Live API 结果。

### 12.4 V5.2 Production/Uploaded Replay 保守重验

- 上传/Production 模式也可以导出和导入 Replay；归档绑定 company、PIT、review
  session、data version、冻结快照和 basis fingerprint，不匹配时拒绝导入。
- 导入副本不继承 live 审批；只有在归档原验证和当前重验都为 VERIFIED 时才可重新批准。
- V5.2 BYD 验收中，live 批准 5 条，Replay 无 Key 重验后只重新批准 2 条 tax_rate
  副本；3 条 live 已批准的 revenue_growth 副本因既有
  `EVIDENCE_CONTRADICTORY_REUSE` 被拒。该差异是保守交集限制，不是允许放宽门禁或
  直接改库的理由。
- 无 Key 进程可读取归档和副本；`provider_status=API_NOT_CONFIGURED`，不得把
  Replay 说成新的 Live API 运行。V5.2 的 Replay 归档、审批账本和截图是本地证据，
  未随本仓库分发。

## 13. Benchmark 与其他离线实验

以下脚本不启动网页、不调用 DeepSeek；输出默认写到本地生成目录（被 Git 忽略或应在
提交前检查）。执行前先完成 seed 初始化。

```powershell
# 规则/覆盖率 benchmark：写出 evaluation/actual_rule_results.csv 与 actual_summary.json
python evaluation/run_benchmarks.py --as-of 2026-12-03

# 记忆层离线实验（内部使用临时数据库与离线规则，不调用付费模型）
python evaluation/run_memory_experiments.py --json report_data/benchmarks/memory_experiment_results.json

# 检索 benchmark（可选语义栈；写出 data/processed/retrieval_benchmark.json）
python scripts/benchmark_retrieval.py

# 可选：reranker benchmark；需要 requirements-optional 的 sentence-transformers 和模型下载
python scripts/benchmark_reranker.py
```

说明：

- `evaluation/run_benchmarks.py` 默认是 9 个真实公司/年度案例 × 3 条规则的规则评估；
  `precision/recall/f1` 明确为 `null`，因为缺少人工标注，不能编造准确率。
- `run_memory_experiments.py` 的黄金标签是 fixture-derived，不是专家标注；报告里保留
  其 disclaimer。
- `benchmark_reranker.py` 会加载 BGE reranker 并可能下载模型，属于可选依赖，不保证
  离线；没有依赖时不要将其跳过说成“已完成”。
- `scripts/smoke_test_agent.py`、`scripts/validate_financial_data.py` 等旧研究脚本仍保留，
  但它们不是 V5 正式验收路径；若使用其输出，请先核对字段/指标命名和版本，并明确
  标注为辅助/历史，不能替代本指南的 V5 检查与正式导出。
- 不运行 `scripts/ui_browser_smoke.mjs` 也可以完成 Report 的离线部分；如果运行浏览器
  验收，需 Edge/Chrome，并单独记录退出码和截图。

输出：benchmark CSV/JSON、命令 stdout 日志、可选依赖状态、运行环境版本。成功判定：
命令退出码为 0，输出字段与脚本说明一致；未制作人工标注的指标必须为 null/Not
Measured；报告未把检索/记忆实验当作 V5 模型收益证明。

## 14. Report 所需原始数据、表格、截图、JSON、Excel 与日志

建议在仓库外或本地 `report_data/`（不要提交 Key、数据库、原文和隐私数据）建立：

```text
report_data/
  env/                         # Python/Node 版本、Git commit、pip freeze（脱敏）
  tests/                       # pytest、前端静态、HTTP 契约、前端运行时日志
  model/
    fixed_demo_model.json/.md/.xlsx
    uploaded_model.json/.md/.xlsx
    ai_assisted_model.json/.md/.xlsx
    independent_recalc.json / ai_assisted_recalc.json
  experiments/
    rag_wiki/{baseline,rag_only,rag_plus_wiki}/run_{1,2,3}/
    traditional_vs_ai/run_{1,2,3}/
    upload_review/{...}
    offline_replay/{archive, manifest, screenshots}
  benchmarks/
  screenshots/
  logs/
```

### 14.1 可直接由系统/脚本生成的文件

- 固定 Demo / 上传 / AI-Assisted 的 JSON、Markdown、Excel 导出（页面按钮或 API）；
- Run JSON、Markdown、CSV、完整审计历史（Reports & History / `/api/runs/<id>/export`）；
- Review Session JSON / Review Report Markdown；
- Wiki 条目 JSON（`/api/wiki/<id>/download`）；
- Offline Replay 归档 JSON 和 `replay_manifest.json`；
- `independent_recalc.json`；
- `evaluation/actual_rule_results.csv`、`evaluation/actual_summary.json`、
  `memory_experiment_results.json`、检索 benchmark JSON；
- pytest、前端静态、HTTP 契约、前端运行时的 stdout 日志；`.ui-temp/frontend_runtime_report.json`。

### 14.2 必须人工整理或人工截取的内容

- 实验分组、Run 与重复序号对应表、workspace ID、PIT/模型/轮数设置；
- RAG/Wiki 三组、Traditional vs AI 的对照表与结论；
- 每条 AI proposal 的批准/拒绝理由和证据判断；
- 证据质量评价、未解决事项、失败/取消原因、停止原因；
- 费用/token 汇总（未知值标 UNKNOWN）；
- 每个关键页面的截图（Home、Fixed Demo、Fundamental Analysis、Comparison、
  RAG hints/Knowledge、Wiki、Review、Upload、Offline Replay、治理拒绝等）；
- Report 正文、方法、限制、未完成验证和所有者确认记录。

截图必须能对应 Run/时间/页面状态；不要把历史 `docs/acceptance_artifacts` 中的旧截图
当作本次实验截图。截图前检查没有 Key、私人路径、姓名、浏览器 profile 等敏感信息。

### 14.3 必查一致性

- 你引用的每个数字都能在 JSON/日志/表格中找到来源，且标注是 Forecast、Actual、
  Model output、AI proposal 还是人工输入；
- V5 正式产物（`formal_exports/` 的 7 个文件）不要被你的新运行覆盖；你的新结果与
  正式历史结果分开命名和标注；
- 表格中的 token/请求数/运行时间来自实际运行，不以 V5 历史验收记录替代本次结果；
- 未运行的 Live API、浏览器、上传、补件或 Benchmark 明确写 `NOT_RUN` 及原因。

## 15. 实验前置条件、顺序、输出与成功判定总表

| 编号 | 实验 | 前置条件与顺序 | 主要输出 | 成功判定 |
|---|---|---|---|---|
| E1 | 环境与种子 | clone → venv → pip → `init_demo_data.py` | 环境信息、`research.db`、两个 snapshot | 11 filings/126 facts/5,939 chunks；`ai_proposals=0`；无 Key 泄露 |
| E2 | 离线测试 | 第 2 节 + PDF（如需）→ pytest/静态/Node | 测试日志、前端报告 | pytest 0 failed；静态 0 findings；HTTP/运行时通过；失败有解释 |
| E3 | 固定 Demo 金融模型 | E1 → 启动 → Financial Modelling | JSON/MD/XLSX、截图 | PIT/年份/模型版本正确；三表/DCF 校验通过；每股约 111.1542 |
| E4 | 独立金融复算 | E1 → 生成新 JSON 导出 → recalc | `independent_recalc.json` | `failed=0`，完整 bundle 时 `skipped=[]`；失败不隐瞒 |
| E5 | RAG/Wiki 三组 | E1 + Key + PIT ≥ 批准时间 → 每组 3 个全新 workspace | 每组 3 份 Run/指标/截图 | Baseline 无 RAG/Wiki；RAG 有 hint；Wiki 复用真实合法；记录 token/请求/工具/停止原因 |
| E6 | Traditional vs AI | E1 + Key + 已有 Traditional → Live AI → 审批 → Show AI-assisted | 两套模型导出、比较表、决策记录 | proposal 不自动生效；只批准+验证假设进入；基础一致；token 可追溯 |
| E7 | PDF 上传与审核 | 真实 PDF → upload → review | 上传响应、Review JSON/MD、模型导出 | SHA 一致；离线调查被门禁；付费调查 + 有名称 reviewer 确认后才生成正式模型；Agent 代行时标记 Agent-Assisted Approval |
| E8 | 补件/更正 | 真实缺失/更正文件（不可伪造） | 状态转换、补件/审核记录 | 缺失会暂停；真实补件后可恢复；原结果保留；无补件则记录未触发 |
| E9 | Governance/PIT/Evidence | E2/E7 → 逐项检查 | 截图/JSON/状态码 | 未来 filing 不可见；门禁/确认/快照/Wiki 同源均按规则 |
| E10 | 基本面与 Company Report | E1/E3 → Financial Modelling / Reports | 88-metric JSON、报告 JSON/CSV/MD | 10 类/88 指标；缺失 N/A；正式段与 reviewed model 一致 |
| E11 | Offline Replay | E6 Live 运行 → Export → 重启/无 Key | 新归档、manifest、回放截图 | 新归档/manifest 正确；旧归档不覆盖；无 API 调用；限制如实显示 |
| E12 | Benchmark/记忆 | E1 → 运行 evaluation 脚本 | CSV/JSON/日志 | 退出码 0；未标注指标为 null；不冒充 V5 模型验证 |
| E13 | Report 数据包 | E1–E12 完成 | 第 14 节目录 | 数据、来源、日志、截图、限制、未运行项齐全 |

## 16. 已知限制与尚未完成的验证

- V5 历史交付前离线检查没有执行真实 DeepSeek、浏览器、真实上传/审核；V5.2 当前
  本地验收则已完成真实 BYD Agent/AI、上传审核、Replay 和定向浏览器验证（见文首），
  但 V5.2 特定产物不随仓库分发，也不能把 V5/V5.1 历史数字当作 V5.2 结果。
- V5.2 的真实公司验收是 BYD 002594；第四家真实公司尚未完整验收，`TESTCO` 只是
  重标 Midea 数据的契约测试。任意公司、任意扫描 PDF 或任意版式均不保证成功；
  缺少单位、必需字段或股本时会暂停。
- 真实 DeepSeek/Live API、AI 预测和真实浏览器不会由离线测试自动执行；需要使用者
  自带 Key/浏览器并明确确认费用。V5.2 的验收审核和 AI 提案审批是
  **Agent-Assisted Approval**，不是真实人工审批；其他实验如代行审批也必须明确标注。
- 原始年报和季度 PDF 不在 Git 中；请运行 `python scripts/download_source_pdfs.py`
  下载并核对 SHA-256，链接不可用时按第 2.2 节人工补件；未补件时上传实验和部分测试
  无法运行。
- PIT 规则不控制 LLM 训练数据中的未来信息；Wiki 复用还依赖精确来源指纹、workspace
  和审批时间；批准晚于 PIT 时复用为 0 是正确行为。
- 证据最高 `LITERAL_MATCHED`，没有行列/bbox 精确定位，`HUMAN_VERIFIED` 尚未逐条映射。
- 季度 CFF/FX 缺失时模型标记部分季度现金流，`other_assets` 是显式 balancing residual。
- WACC、永续增长、市场倍数的市场输入是示例/使用者输入；没有内置实时市场数据。
- Offline Replay 归档可能不完整，必须显示并记录 limitation codes；历史 AI 归档不是
  本次 Live 结果。V5.2 BYD live 批准 5 条，而 Replay 保守重验只重新批准 2 条
  （3 条 revenue_growth 副本因 `EVIDENCE_CONTRADICTORY_REUSE` 被拒），不能声称完全
  一致复现。
- 未知报告单位会安全阻断；当前没有专门的人工确认单位 UI，单位缺失或冲突时不能猜测。
- 尚无完整生产身份认证/RBAC；workspace 是逻辑隔离标识，不是安全认证边界。
- BYD V5.2 因真实负 terminal FCFF 导致 DCF 不可用；不得为了得到正估值而改公式、
  改历史数据或绕过门禁。
- RAG/Wiki/AI 实验结果受随机性和缓存影响，不是严格因果效果的统计证明；建议 3 次
  重复只是降低偶然性，不等于显著性。
- V5 历史验收记录中的浏览器状态为 `NOT_RUN`；V5.2 全量 `ui_browser_smoke.mjs`
  仍超时未通过。当前只有 Fixed Demo 11/11 和 BYD 真实 Edge 定向证据，不能写成全量
  浏览器烟测通过。
- 仓库暂无开源许可证；不要假定可以再分发。所有提交/推送必须由仓库所有者明确确认。
