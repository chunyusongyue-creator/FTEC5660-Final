# AlphaResearch AI — FTEC5660 最终交付（中文说明）

本仓库是 FTEC5660 课程项目最终版本：证据驱动的 A 股财报研究、财报异常调查、
多 Agent 独立核验、人工审核、历史 RAG / 已审核 Wiki，以及确定性的三表预测与 DCF。

> 这是课程/研究原型，不是商业审计、舞弊认定、投资建议或自动交易系统。
> 筛选预警只是待核查线索，不是已证实财报错误。

当前正式模型版本为 **`three-statement-dcf-5`**。固定 Demo 的 PIT 为 **2025-03-30**，
历史年份 **2023、2024**，预测年份 **2025、2026、2027**；固定 Demo Base 每股估值约
**111.1542 CNY**；历史派息率约 **68.9205%**；审核后基本面分析包含 **10 类、88 项指标**。
这些数值来自实际代码、正式导出和
[`docs/acceptance_artifacts/revision_5/acceptance_summary.json`](docs/acceptance_artifacts/revision_5/acceptance_summary.json)，
不以旧版文档或旧快照为准。

## 快速启动（不需要 API Key）

Windows PowerShell：

```powershell
git clone https://github.com/chunyusongyue-creator/FTEC5660-Final.git FTEC5660-Final
cd FTEC5660-Final
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-app.txt
python scripts/init_demo_data.py
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:8000`。macOS/Linux 把激活命令换成
`source .venv/bin/activate`。如果下载的是 GitHub **ZIP** 而不是 clone，解压后在
`FTEC5660-Final` 文件夹运行相同命令。

Windows 上建议使用较短路径；过深的路径在创建 workspace 数据库时可能触发 Windows /
SQLite 路径长度限制。

`scripts/init_demo_data.py` 从 `data/seed/research.db.gz` 还原只读演示数据库，并恢复
固定 Demo 快照。它不会还原任何历史运行、Wiki、RAG 或 API Key。旧版
`data/seed/midea_2025_forecast.json` 仍保留用于兼容，但属于 Legacy/Historical，不是
当前正式模型快照；当前模型快照是
`data/seed/midea_2025_forecast_three-statement-dcf-5.json`。

## 数据与正式产物

- 示例研究库：`data/seed/research.db.gz`（11 个 filing、126 条事实、5,939 个检索
  chunk，无历史运行）。详细大小与 SHA-256 见 [DATA_MANIFEST.md](DATA_MANIFEST.md)。
- 11 份原始财报（9 份年报 + 2 份季度报告）不随 Git 分发。`DATA_MANIFEST.md` 已记录
  文件名、披露日期、SHA-256 和巨潮官方直链；运行 `python scripts/download_source_pdfs.py`
  可一键下载至 `data/raw/` 和 `data/uploads/final/` 并校验哈希。已存在且正确会跳过；
  哈希不一致会报错且不覆盖原文件。
- 如果官方链接失效、被访问限制或无法确认对应版本，请按 `DATA_MANIFEST.md` 的官方渠道
  和文件名人工下载/补件，并核对 SHA-256；不要绕过访问限制。
- 真实 AI 历史归档：`docs/acceptance_artifacts/G_ai_proposals.json`（3 条 PROPOSED
  建议；用于 Offline Replay，不是本次 Live API 调用结果）。
- V5 的 7 个正式产物位于
  [`docs/acceptance_artifacts/revision_5/formal_exports/`](docs/acceptance_artifacts/revision_5/formal_exports/)，
  包括固定预测快照、Forecast vs Actual 工作簿、Financial Backtest 工作簿、正式模型
  JSON / Markdown / Excel 工作簿和独立基本面 JSON。验收记录中的 `outputs/` 是运行时
  路径；Git 中保存的是 `formal_exports/` 下的同名、同哈希副本。
- `outputs/`、`data/acceptance/`、`data/uploads/`、`data/workspaces/` 等为本地运行
  数据，默认被 Git 忽略，不会出现在干净 clone 中。

## 配置自己的 DeepSeek Key（可选，会产生费用）

```powershell
Copy-Item .env.example .env
# 编辑 .env，填写自己的 DEEPSEEK_API_KEY
```

离线 Demo 完全不调用 API。AI 辅助预测有两个独立执行方式：

- **Offline Replay（离线回放）**：不需要 Key，不调用 DeepSeek，只读取已归档的真实
  运行；原 run_id、PIT、模型版本、证据、置信度、验证状态和审批状态保持不变。已提交
  的旧归档缺少原始模型回答、提示词、token 用量和原始快照哈希，界面会明确显示该限制。
  新导出的原生归档会记录提示词、原始回答、token、每次尝试的预算/结束原因和 context
  hash；仍缺少的项目会保留在 limitation_codes 中（例如固定 Demo 的原始快照哈希）。
  导入后的审核副本只有在“归档原始验证”和“当前重新验证”均为 VERIFIED 时才可批准；
  Replay 不会把原本被拒绝的建议提升为可批准。
- **Live API（在线 API）**：真实调用 DeepSeek，会产生费用，必须由用户明确确认付费。
  Uploaded 模式还必须绑定已审核会话；只有 APPROVED + VERIFIED 的 AI 建议才进入
  Python 重算。未配置 Key 时显示 `AI_NOT_CONFIGURED`。AI 辅助预测使用独立输出预算
  （`DEEPSEEK_AI_FORECAST_MAX_TOKENS`，默认 16384；重试预算默认 32768）和最多 3 次
  逻辑尝试，不改变调查/核验等其它 Agent 模块的预算。应按所选模型的真实最大输出长度
  配置并保留余量；截断、空响应、无效 JSON 或结构错误会明确失败，不会被当作 0 条建议。

密钥只在服务端读取，不写入浏览器、日志或 Git。`.env`、API Key、本地运行数据库、
上传文件和用户历史记录均不得上传或提交。

## 主要页面

- **Home**：项目入口与状态。
- **Company Investigation / Company Research**：离线/在线调查、报告、工具轨迹、证据。
- **Financial Modelling**：固定/上传模型、可编辑假设、DCF、情景、敏感性、WACC、
  基本面分析、AI 建议与对比。
- **Human-Governed Financial Review**：抽取、筛查、调查、补件、人工审核、正式模型门禁。
- **Evidence Ledger**：来源、页码、金额、证据等级、PDF 链接。
- **Reports & History**：历史 Run、版本、JSON/CSV/Markdown 下载。
- **Verified Wiki**：人工批准的复用知识。
- **Knowledge Base**：事实、流程、经验、健康、RAG、检索追踪。
- **Filing Watchlist & Uploads**：PDF 上传/索引、人工更正登记。

## 复现 V5

完整步骤、执行顺序、输出路径与成功判定标准见
[`docs/V5_REPRODUCTION_GUIDE.md`](docs/V5_REPRODUCTION_GUIDE.md)，数据与文件哈希见
[DATA_MANIFEST.md](DATA_MANIFEST.md)。核心原则：

- 先运行 `python scripts/init_demo_data.py`，再启动应用或运行依赖数据库的脚本。
- Traditional 模型完全由 Python 计算；AI 只提出假设，必须经过人工审批和 Python 重算。
- RAG 只影响调查计划，不是事实来源；已批准 Wiki 也只在 PIT、公司、年度和数据版本
  匹配时复用。
- 不要声称 PIT 控制能够完全排除大模型训练数据中的未来信息。
- 独立金融复算需先生成新的 JSON 导出，再运行
  `python scripts/independent_financial_recalc.py --export <export.json>`。

## 当前验证记录

`docs/acceptance_artifacts/revision_5/acceptance_summary.json` 记录了 V5 验收时的：

- 全量 pytest：**485 passed / 2 skipped / 1 warning**，共 487 collected；
- 前端静态审计：**0 findings**；
- 离线 DOM 运行时测试通过；
- V5 验收 stage 中 **Live API / 真实 DeepSeek 未运行**，浏览器验收为 `NOT_RUN`。

当前交付验证状态与未运行项见
[`docs/V5_DELIVERY_STATUS.md`](docs/V5_DELIVERY_STATUS.md)。早期验收版本的测试数量和截图不代表当前版本。

## 金融模型要点

- 历史三表来自原始年报；固定 Demo 使用 2023–2024 实际值，2025 年报仅用于事后评价，
  不进入固定 Demo 输入。
- 历史值使用 PIT 年报的原始披露；后续年报比较期只用于识别重述，不替换原始值。
- 三表闭环：资产 = 负债 + 权益；期末现金 = 期初现金 + CFO + CFI + CFF + FX。
- 现金口径分别建模：现金流按现金及现金等价物滚动，资产负债表列示货币资金；两者
  差额作为未分类口径差额保持不变，不假定为受限资金或可用资金。股权桥接仅计入现金
  及现金等价物及按显式 `cash_availability_ratio`（默认 0.5，示例假设）计入的差额份额。
- 负债分为经营性、有息债务和未分类三类；未分类部分保持名义金额不变，不计入经营现金流。
- DCF：`FCFF = EBIT_core × (1 − 税率) + D&A − CapEx − ΔNWC`，显式折现与 Gordon 终值。
- EV→股权桥接扣除有息债务、按披露账面价值扣除少数股东权益，并加入明确抽取的
  非经营性金融工具资产；不把战略长期股权投资和投资性房地产加入该桥接。
- 派息率默认使用年报披露的现金分红 / 合并净利润；只有披露缺失时才回退到 0 并标记
  `PAYOUT_MODEL_DEFAULT`。净新增债务默认 0，`net_debt_issue` 是千元人民币绝对变动额。
- WACC（示例 8.5%）与永续增长率（示例 2.0%）是示例性分析输入；系统不内置 PIT
  市场参数数据，不宣称实时 CAPM 推导。
- 预测、DCF、情景区间和敏感性只是研究演示，不是投资建议或目标价。
- 旧版本（如 `two-mode-demo-2`）的 109.8867 CNY/股、125.99 CNY/股等数值仅属于历史
  快照或历史文档，不得当作 V5 当前结果。

## 重要限制

- 证据最高 `LITERAL_MATCHED`，没有行列级/bbox 定位；`HUMAN_VERIFIED` 尚未逐条映射。
- 季度 CFF/FX 缺失时模型标记 `ATTENTION_PARTIAL_Q4_CASH_FLOWS`，`other_assets` 是
  显式 balancing residual。
- Wiki 只能在审批时间和 `valid_as_of` 不晚于 PIT 时复用。
- 旧全局 `ai_proposals` 表保留为只读历史证据；新的 AI 建议表按 workspace、数据模式、
  PIT、执行方式、审核会话/数据版本和模型基础指纹隔离。
- Offline Replay 归档不完整（缺少原始模型回答、提示词、token 用量、原始快照哈希）。
- 股权桥接中的 `cash_availability_ratio` 是示例假设（固定 Demo 默认 0.5）；财报未披露
  货币资金与现金及现金等价物差额的构成。未分类负债保持名义金额不变，少数股东权益按
  披露账面价值近似，而非市场公允价值。
- 在线 LLM 输出具有随机性；RAG/Wiki 对照不是严格单变量因果实验。**PIT 控制不能完全
  排除大模型训练数据中的未来信息**。
- 仅支持种子/清单中配置的公司和版式；不支持任意上市公司或任意扫描 PDF。
- 仓库暂无开源许可证；技术可 clone 不等于法律授权再分发。

## 详细文档

- [README.md](README.md) — English full documentation。
- [docs/V5_REPRODUCTION_GUIDE.md](docs/V5_REPRODUCTION_GUIDE.md) — 朋友独立复现与 Report
  数据生成指南。
- [docs/V5_DELIVERY_STATUS.md](docs/V5_DELIVERY_STATUS.md) — V5 验证状态与未运行项。
- [docs/acceptance_artifacts/revision_5/README.md](docs/acceptance_artifacts/revision_5/README.md) — V5 验收记录与正式产物。
- [DATA_MANIFEST.md](DATA_MANIFEST.md) — 种子、PDF 获取方式、正式产物哈希。
- [docs/FUNDAMENTAL_ANALYSIS.md](docs/FUNDAMENTAL_ANALYSIS.md) — 基本面分析与抽取口径。
- [docs/TWO_MODE_DEMO_GUIDE.md](docs/TWO_MODE_DEMO_GUIDE.md) — 双模式工作说明（部分历史验证结果已标注）。

## 测试

不需要 API Key：

```powershell
python -m pytest -q tests
python scripts/check_frontend.py
node scripts/test_http_expectations.mjs
node scripts/frontend_runtime_check.mjs
# 只验证 AI 范围 / 离线回放 / 对比（不调用付费 API）
python -m pytest -q tests/test_ai_assumptions.py tests/test_ai_scope_replay_comparison.py
```

真实 DeepSeek 业务验收会产生费用，默认不要求执行。浏览器 smoke
（`node scripts/ui_browser_smoke.mjs`）会启动服务并需要 Edge/Chrome，当前交付验证未运行。

---

模型版本：`three-statement-dcf-5`。公开仓库是 V5 交付快照，不是项目最初的开发历史。
