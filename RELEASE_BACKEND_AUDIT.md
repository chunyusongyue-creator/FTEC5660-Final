# AlphaResearch AI — Release Backend Audit

日期：2026-12-06  
基线：`0b564c2`（已包含 `/api/review/datasets` 并发迁移修复）  
范围：底层财务事实 → 财务计算 → Agent 调度 → 证据核验 → 人工审核 → API → 回归测试 → UI 契约同步。

---

## 1. 本次实际修复的问题与根因

### 1.1 公司研究只有 7 个财务字段，审核页却有完整报表

**根因**
- `src/finance/statements.py` 已能从 PDF 抽取 48 个合并报表字段，但 `company_report.py` 只使用 `src/agentic/finance.py` 的 7 个 `facts` 指标。
- 公司报告甚至把资产负债表/现金流勾稽硬编码为 `NOT_TESTABLE`，理由是“只有 7 个字段”。

**修复**
- 新增 `src/agentic/fact_resolver.py`：统一只读适配层，同时读取：
  - 7 个 PIT 选中的 `facts` 指标（`selected_facts`）；
  - 48 个完整报表字段（`facts`，来自原始年报 PDF）；
  - 下一份年报的比较期重列值（`restatements`）。
- 每个事实显式带 `company_id`、`fiscal_year`、`accounting_scope`、`published_at`、`filing_id`、`disclosure_version`、`source_id`、`page`、`unit`、`value_basis`、`verification_status`。
- 缺失值返回 `status=MISSING` 且 `value=None`，不以 0 代替。
- `company_report.build` 新增 `full_statements`、`fact_coverage`、`restatements`，并用完整报表执行：
  - `Assets = Liabilities + Equity`；
  - `Beginning cash + CFO + CFI + CFF + FX = Ending cash`；
  - 留存收益/分红仍因字段缺失标记 `NOT_TESTABLE`，没有估算。
- 公司报告正式勾稽检查的 `category` 保持向后兼容的 `FORMAL_RECONCILIATION`，新增 `dimension=ACCOUNTING_RECONCILIATION`。

**验证结果**
- 2023–2025 三年 48/48 字段可用；资产负债表残差 0；现金勾稽残差 0。
- 2023 营业成本原始值 `273,481,373`，2024 年报重列 `276,409,404`，差额 `2,928,031`；销售费用反向 `+2,928,031`，重分类没有被重复扣减。
- 原始值与重列值同时保留，未覆盖原始披露。

### 1.2 固定历史实验 PIT 与 2025 数据展示

**根因**
- 模型页“负债分类说明”里硬编码了 `(RMB 92.5bn in 2025)`，而固定实验 PIT 是 2025-03-30，2025 年报尚未披露。该数字来自 2025 年报，属于展示层的未来数据。
- 说明文字还把 `deferred_income` / `lt_payroll_payable` 写成经营性负债，但代码把它们放在未分类负债。
- 固定 demo 的每股价值使用了只在 2025 年报出现的股本 `7,597,145,346`；PIT 2025-03-30 可见的 2024 年报为 `7,655,955,883`。
- `model.run` 的 `statements.load_history` 使用调用方 `as_of` 而不是已解析的 `resolved_as_of`，固定 demo 可能绕过 PIT 过滤。
- `/api/model/000333/export` 不接受 `mode`/`as_of`，固定 demo 页面下载会得到 uploaded 模型。

**修复**
- 删除硬编码的 2025 数字；负债分类说明与 `OPERATING_LIABILITY_FIELDS` / `UNCLASSIFIED_LIABILITY_FIELDS` 保持一致。
- 新增 `statements.share_capital(company, db_path, as_of)`：从 PIT 可见的最新年报解析“总股本为 X 元”，保留 filing/page/source。
- `model.run` 使用 `resolved_as_of` 读取历史，并把 PIT 股本写入 `assumptions.shares_outstanding_source`。
- 固定 demo 快照按修正后的 PIT 股本重新冻结，`model_version` 提升为 `two-mode-demo-2`（明确的版本变更，不静默改历史）。
- `/api/model/000333/export` 新增 `mode`、`as_of` 参数；前端下载链接传入当前 mode。

**验证结果**
- 固定 demo PIT 2025-03-30 使用 2024 年报 `7,655,955,883` 股（p.165），每股价值由 `107.1098` 修正为 `109.8867`。
- 2026-12-03 uploaded 模型仍使用 2025 年报口径。

### 1.3 财务计算与模型质量

**已修复**
- 零营收/零成本时 `ar_days/inv_days/ap_days` 不再因 `None * 365` 崩溃，改为 `None`；负余额不产生负天数。
- 缺失 `operating_profit` / `income_tax` 不再被当作 0：`ebit_core`、`tax_rate` 返回 `None`；缺失 EBIT 使预测返回 `base year incomplete`，不再生成零 EBIT、免税的虚高利润。缺失税率使用可见的 `tax_rate_defaulted` 默认值。
- DCF 增加有限性和边界检查：WACC/terminal growth/FCFF/shares 必须有限；WACC > g；terminal FCFF > 0；EV > 0；`cash_availability_ratio` 必须在 0–1。
- 净债务现金口径修正：现金及现金等价物全额计入；只有“货币资金 − 现金及现金等价物”的未解释差额才乘可用比例。旧逻辑对所有货币资金打折，系统性高估净债务。
- 修复 `_scenario_assumptions` 被 provenance 字典（`shares_outstanding_source`）破坏的问题；bull/base/bear 重新有差异。
- 修复 `_equity_bridge` 的 `Shares` 取错 key（`shares` → `shares_outstanding`）。
- `/api/model/000333` 的 `cash_availability_ratio` 现在可编辑；删除无计算用途的 `interest_rate`。
- 增长率差值改为 `pp`（百分点），不再用 `%` 冒充。
- 终值占比 > 75% 生成 `TERMINAL_VALUE_SHARE_HIGH` 提示，不当作计算错误。

**新增回归测试**
- `tests/test_financial_quality.py`（8 项）：零分母、缺失 EBIT/税、NaN/Inf DCF、负终值 FCFF、现金可用比例、股本桥、PIT 股本、API 可编辑假设、pp 标签。

### 1.4 Agent 多轮调查与动态停止

**根因**
- `max_rounds` 是强制循环次数，`adaptive_stop` 默认 False 且生产调用方从不传，所有 STOP 决策被忽略。
- 失败工具不会进入 `completed_calls`，planner 每轮重复同一失败查询。
- RAG hint 任务绕过 completed_calls 去重。
- Verifier 每轮固定调用一次 `retrieve_evidence`，被误计为 Investigator 重复。
- 因果缺口（`PARTIALLY_VERIFIED_DRIVER` / `explanation_status=INSUFFICIENT`）不计入 remaining uncertainty。

**修复**
- `max_rounds` 作为预算；`STOP_OBJECTIVES_MET` / `STOP_NO_ACTION` / `STOP_NO_GAIN` / `STOP_BUDGET` 始终生效，`STOP_DIMINISHING` 仍需显式 `adaptive_stop`（不设固定 2/3 轮规则）。
- 新增 `STOP_NO_GAIN`：无可执行调查路径且本轮无新证据/解决/假设修订。
- 工具去重 key 增加 `source_signature`（数据版本）；失败调用进入 `failed_calls`，同参数不无限重试。
- 反射快照排除 Verifier 的强制调用；加入 hypothesis `open_questions` 作为真实剩余不确定性。
- 预算耗尽时写入非空 `early_stop_reason`。
- metadata 增加 `runtime_kind=OFFLINE_DETERMINISTIC/DEEPSEEK_LIVE` 和 `offline_is_not_llm`；报告头显示 runtime，离线不再可被读成 LLM 自主调查。

**行为变化**
- 离线运行在无新可执行路径时通常 1 轮停止，而不是消耗完 5/7 轮。相关测试从“必须等于预算”改为“1 ≤ rounds ≤ 预算 + early_stop_reason + 公司分析仍执行”。

### 1.5 RAG 相同内容重复

**根因**
- `_dedupe_key` 包含 `source_run_id/source_claim_id`，同一发现每次运行生成新 hint；`content_hash` 存了但从未用于去重。
- 读取路径只按 `hint_id` 去重，5 条相同 cash_conversion 占满 top_k。

**修复**
- 新增内容级 `_content_key`，包含 workspace/company/FY/metric/type/status/summary/checks/tools/missing/failure_mode；不包含 run id。
- `dedupe_by_content` 合并等价行，保留全部 `source_run_ids`；原始数据库行不删除。
- `build_safe_rag_hints` 与 `/api/memory/rag`（`dedupe=True`）使用内容去重。
- `ground_truth_allowed=false`、`numeric_verification_allowed=false` 保持不变。

**新增测试**
- `tests/test_rag_dedupe.py`（4 项）：写入 3 条等价 hint 原始行仍为 3、读取合并为 1 且保留 3 个 run id；top_k 不再被重复占满；不同 FY/metric 不合并；PIT 过滤。

### 1.6 证据 `6 records / traceable 1` 的真实原因

**结论：不是 1/6，而是 6/6（100%），前端把 ratio `1.0` 直接渲染成了 `1`。**

- `evidence_statistics` 的 `traceable_ratio = linked / total`；6 条全部 `LINKED_LITERAL_MATCH` 时 ratio = `1.0`。
- 旧 UI `memory.js` 输出 `traceable 1`，看起来像 1 条。
- 修复：新增 `literal_match_count`、`literal_match_denominator`、`traceable_percent`；metadata 与 Markdown 输出 `6/6 (100.0%)`；UI 改为 `digit-literal match 6/6 · 100%`。

**未完成的部分**
- 当前 literal match 仍是“整页/整 chunk 文本包含该整数”，不是行级、年度列级、合并/母公司口径级定位；没有坐标信息，因此没有伪造 bounding box。
- 该限制保留在审计文档，未声称已达到数值级定位。

### 1.7 人工审核、因果核验与门禁

**已修复**
- `review.attach_investigation` 之前把任何 `SUPPORTED` claim 升级为 `VERIFIED_CAUSAL`，并读取不存在的 `claim['evidence']/claim['statement']`。
- 现在只有同时满足：
  - `verification_status ∈ {SUPPORTED, EXPLAINED_DIFFERENCE}`；
  - `causal_status == VERIFIED_CAUSAL`；
  - `CLAIM_VERIFICATION_AUTHORIZATION` gate 决策为 `INVESTIGATE`；
  才设置 `EXPLAINED_DIFFERENCE / VERIFIED_CAUSAL`。
- 否则保留风险状态，并写入 `promotion_authorized=False`；证据从 `supporting_evidence` 复制 page/source_id/metric/year。
- `ai_gate.OPEN_STATUSES` 增加 `INSUFFICIENT`、`UNRESOLVED_DISCLOSURE_CONFLICT`、`NOT_TESTABLE`；gate 只接受 `PENDING_HUMAN_REVIEW` 状态的 run，避免失败/运行中 run 授权正式模型。
- `live_runs` 的 unresolved 统计使用同一状态集合。
- `review.start_investigation` 失败时回滚 session 状态到进入前状态，并记录 `INVESTIGATION_FAILED`，不再卡在 `INVESTIGATING`。
- 报告 “Unresolved issues” 现在包含 gate 未通过的 claim、因果未证实 claim、有 missing_evidence 的 claim，不再只列 `INSUFFICIENT`。

### 1.8 API 与 UI 契约

- `/api/model/000333/export` 支持 `mode` / `as_of`。
- `/api/model/000333` 接受 `cash_availability_ratio`，拒绝越界值。
- `/api/memory/rag` 返回内容去重后的 hints，并带 `source_run_ids`。
- 公司报告 API 增加完整报表字段，旧字段全部保留。
- UI 同步：
  - 债务分类/“7 字段”说明改为完整报表口径；
  - 证据计数显示 `6/6 · 100%`；
  - review 页问题计数统一为 `open/total`，缺失数据空状态使用独立文案；
  - 模型下载链接携带当前 `mode`，避免固定 demo 下载 uploaded 模型。

---

## 2. 修改文件

**新增**
- `src/agentic/fact_resolver.py`
- `tests/test_fact_resolver.py`
- `tests/test_financial_quality.py`
- `tests/test_rag_dedupe.py`
- `RELEASE_BACKEND_AUDIT.md`

**后端**
- `app.py`
- `src/agentic/ai_gate.py`
- `src/agentic/company_report.py`
- `src/agentic/evidence.py`
- `src/agentic/hint_rag.py`
- `src/agentic/live_runs.py`
- `src/agentic/reflection.py`
- `src/agentic/review.py`
- `src/agentic/schemas.py`
- `src/agentic/workflow.py`
- `src/finance/demo_eval.py`
- `src/finance/model.py`
- `src/finance/screening.py`
- `src/finance/statements.py`

**测试**
- `tests/test_agentic_system.py`
- `tests/test_ai_gate.py`
- `tests/test_comprehensive_company_upgrade.py`
- `tests/test_correctness_fixes.py`
- `tests/test_dual_memory.py`
- `tests/test_review_pipeline.py`
- `tests/test_supplement_flow.py`
- `tests/test_wiki_i18n_concurrency.py`

**UI**
- `web/static/i18n.js`
- `web/static/i18n-memory.js`
- `web/static/memory.js`
- `web/static/model.js`
- `web/static/review.js`

---

## 3. 实际测试命令与结果

### 3.1 后端全量

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests
```

**427 passed, 5 skipped, 1 warning in 491.98s (8:11)**（LAST-MILE 最终全量；日志 `.pytest-temp/last_mile_final2.log`）

保留的 warning 仅为 FastAPI TestClient 的 `httpx` 弃用提示，不是失败。

### 3.2 UI / i18n 定向

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests\test_i18n_integrity.py tests\test_frontend_runtime.py
```

**11 passed**

### 3.3 前端静态与运行时

```powershell
.\.venv\Scripts\python.exe scripts\check_frontend.py
node scripts\frontend_runtime_check.mjs
node scripts\test_http_expectations.mjs
```

- `check_frontend.py`: `findings: []`
- `frontend_runtime_check.mjs`: **63/63 passed**
- `test_http_expectations.mjs`: **6/6 PASS**

### 3.4 全量日志

- 最终后端日志：`.pytest-temp/release_final.log`
- 最终前端运行日志：`.pytest-temp/frontend_runtime_final.log`

### 3.5 真实 Edge 浏览器验收

```powershell
node scripts/ui_browser_smoke.mjs
```

**111/111 PASS**

- JS Errors: 0
- Unexpected API Errors: 0
- Network Failures: 0
- `/api/review/datasets` 的 HTTP 500 未再出现
- 浏览器：Microsoft Edge / CDP，headless
- 完整日志：`.ui-temp/ui_browser_smoke.log`

说明：本环境第一次运行 headless Edge 时被 DSH sandbox 拒绝 mojo 通道；为真实浏览器验收单独授权一次完全访问后完成，该命令本身只访问本机 FastAPI 和隔离测试数据库，没有调用付费 DeepSeek。

---

## 4. 尚未完成 / 未声称完成

> 本节记录 LAST-MILE 修复后的最新状态；已修复项不再列为未完成。

1. **证据数值级定位**：当前最高为 `LITERAL_MATCHED`（整数出现在所属 chunk），尚未完成行级、年度列级、合并/母公司口径级定位；`CONTEXT_VERIFIED` / `HUMAN_VERIFIED` 仍为 0，不伪造 bbox。
2. **季度模型完整性**：Q4 CFF/FX 已纳入现金滚动；美的季度披露没有可解析 CFF/FX 时标记 `ATTENTION_PARTIAL_Q4_CASH_FLOWS`，`other_assets` 仍是显式 balancing residual，`quarterly_model_complete=False`。不声称季度模型是完整年度报表。
3. **公告更正闭环**：上传/索引/人工登记路径未做本轮全量重新审计；未验证所有文件类型、大小、PIT 和版本关联。
4. **API 负向测试**：未对全部 80+ 路由逐一补 404/422/500 负向测试。
5. **真实付费 DeepSeek**：未调用；所有验证均为离线/模拟。真实 DeepSeek 付费入口保持关闭，未产生费用。

---

## 5. API schema 变更（向后兼容）

| 接口/对象 | 新增 | 说明 |
|---|---|---|
| `company_report.build` | `full_statements`, `fact_coverage`, `restatements` | 完整 48 字段报表层；旧字段保留 |
| `company_report.audit.checks` | `dimension` | 保留 `category=FORMAL_RECONCILIATION`，新增 `ACCOUNTING_RECONCILIATION` 维度 |
| `evidence_statistics` | `literal_match_count`, `literal_match_denominator`, `traceable_percent` | `traceable_ratio` 保留 |
| `model.run` metadata | `tax_rate_defaulted`, `terminal_value_share`, `terminal_value_share_high`, `shares_outstanding_source` | 可追踪假设 |
| `model` assumptions | `cash_availability_ratio` 可 POST；`interest_rate` 不再接受 | 旧 payload 含 `interest_rate` 会 422 |
| `GET /api/model/000333/export` | `mode`, `as_of` | 默认仍为 uploaded，避免破坏旧调用 |
| `GET /api/memory/rag` | `source_run_ids`, 去重视图 | 原始行不删除 |
| `workflow.metadata` | `runtime_kind`, `offline_is_not_llm`, `evidence_literal_match_count`, `evidence_traceable_percent` | 报告/UI 使用 |
| `reflection.continue_decision` | `STOP_NO_GAIN` | 新增停止原因 |

---

## 6. 下一阶段 UI 必须同步的内容

1. 公司研究页目前仍只渲染 7 个 KPI/字段；后端 `full_statements` 已提供 48 字段、逐字段来源和 `MISSING` 状态，UI 需要新增/替换为完整报表明细视图。
2. 公司报告 `audit.checks` 现在有按年度的资产负债/现金勾稽 PASS/FAIL/NOT_TESTABLE，UI 不再应统一显示“无法勾稽”。
3. review 页已改为 `open/total`，但仍需确认所有“待核查线索”计数都来自同一 `openIssues` 派生函数。
4. 模型页下载已带 `mode`，需要在浏览器中确认固定 demo 下载的 JSON/Markdown 不再包含 2025 实际值。
5. 证据台账 UI 仍需从“页级匹配”改为展示具体科目、年度列、口径和原文行；后端目前只能提供 chunk/page，不能伪造 bbox。
6. `/api/model/000333/export` 默认仍是 uploaded；如果 UI 不传 `mode`，旧链接仍会下载 uploaded 模型。

---

## 7. 浏览器验收复跑命令

```powershell
node scripts/ui_browser_smoke.mjs
```

预期：无意外 4xx/5xx、无 JS 错误、无网络失败；HTTP 500 的 `/api/review/datasets` 不再出现。若新增检查，以实际总数为准。

---

## 8. LAST-MILE RELEASE UPDATE（2026-12-06）

本轮只修复审计列出的 P0/P1，不改变总体架构，不回退 c832097/d63beb4/0b564c2。

### 8.1 实际修复

- **真实财务校验**：`model._validation_checks()` 逐预测年计算经营性其他负债/营收比、现金口径 gap、未分类负债；返回 PASS/FAIL/NOT_TESTABLE 及偏差/容差；`screening.model_issues` 消费真实状态。负向测试故意篡改预测数据使校验 FAIL。
- **Q4 现金流**：`quarterly.FLOW_METRICS` 增加 cff/fx_effect；现金滚动包含 Q4 CFO/CFI/CFF/FX；季度披露缺 CFF/FX 时返回 `ATTENTION_PARTIAL_Q4_CASH_FLOWS`；`other_assets` 明确为 balancing residual，`quarterly_model_complete=False`。
- **补充文件证据**：`statements.source_for_value()` 解析真实 chunk；`review._verify_source_backed()` 校验 filing 存在、公司、PIT、页码；无效引用/页码直接拒绝，合法页但错值保持 pending；`_verified_correction_evidence()` 不再生成 `filing_id#pN`，返回真实 source_id 或 PAGE_LOCATED。
- **证据等级**：evidence registry 派生 PAGE_LOCATED/CHUNK_LOCATED/LITERAL_MATCHED/UNLOCATED；CONTEXT_VERIFIED/HUMAN_VERIFIED 只有真实检查后才可为 True，当前为 0；UI 显示等级并注明限制。
- **财务比率**：新增 `fact_resolver.financial_ratios()`，实现 ROA、ROE（归母口径）、营业利润率、资产负债率、流动/速动比率、应收/存货/应付周转率与天数、CCC、FCF、CapEx/营收；平均余额缺上年期末时 NOT_TESTABLE；应付周转标注 APPROXIMATE_PURCHASES_COGS。
- **公司研究 UI**：新增四个折叠区（完整历史财务数据、财务比率、勾稽结果、重列与来源），保持 7 个核心 KPI 和原布局。
- **AI_FAILED**：修正 `ai_forecast_llm` DeepSeek 导入；同步调用失败返回 HTTP 502 + 结构化 detail，失败不写提案、不改已批准假设、不触发正式模型/Wiki。

### 8.2 新增测试

- `tests/test_release_last_mile.py`：真实校验 PASS/FAIL/NOT_TESTABLE、Q4 CFF/FX、缺 CFF partial、比率公式/平均余额/CCC、无效页码/跨公司/伪造 filing、真实 chunk 解析、证据等级。
- `tests/test_ai_assumptions.py::test_ai_provider_failure_is_502_and_does_not_write`。
- 更新 `tests/test_review_pipeline.py` 的补充文件负向断言：无效页拒绝、合法页错值 pending。

### 8.3 最终结果

- 后端全量：**427 passed, 5 skipped**（`.pytest-temp/last_mile_final2.log`）
- `check_frontend.py`: findings 0
- `frontend_runtime_check.mjs`: 63/63
- `test_http_expectations.mjs`: 6/6
- 真实 Edge: **111/111 PASS**，0 JS / 0 unexpected API / 0 network（`.ui-temp/ui_browser_smoke.log`）

### 8.4 API schema 增量

- `company_report.build`: `ratio_analysis`（新增）；`full_statements`/`fact_coverage`/`restatements` 保留。
- `model_validation`: 三项状态字符串 + `validation_checks`；`quarterly_model_complete`、`quarterly_verification_status`、`quarterly_missing_inputs`。
- `evidence_statistics`: `level_counts`、`context_verified_count`、`human_verified_count`。
- `POST /api/model/000333/ai-investigate`: `AI_FAILED` 现在返回 **502**（结构 `status/reason/proposals/assumptions_unchanged`），不再是 200。
- 季度 bridge: `composed.cash_end_status`、`cash_end_missing_flow_inputs`、`unexplained_other_assets_residual`。
- 财务报表新增 `net_profit_parent` 字段（49 个完整字段）。

---

## 9. FINAL BUSINESS ACCEPTANCE（2026-12-06）

冻结版本 `fec6eb6` 上完成真实业务验收，详见 `FINAL_BUSINESS_ACCEPTANCE.md`、`FINAL_BUSINESS_ACCEPTANCE.json`、`RAG_WIKI_COMPARISON.md`。

- 真实上传 2023/2024/2025 年报：Filing `22f4915d...` / `b17a9b9b...` / `16f95f70...`，SHA-256 与源文件一致。
- 真实 DeepSeek：Baseline `24eb48a5...` 10,168 tokens/3 req；RAG `99850b0f...` 3,092/2；审批前 `b521ab6a...` 3,111/2；审批后复用 `af187271...` 3,059/2；上传 PDF `ddabf85b...` 10,126/3。合计 29,556 tokens / 12 请求。
- RAG：`rag_influenced_plan=true`，Planner 使用 hint 生成实际 open_questions 与额外工具；RAG 不进入 supporting evidence。
- Wiki：Knowledge `6a82e5a3b42c431a94958d6446f42885`，TEST_ANALYST；审批后 PIT 2026-12-07 复用 1 条 claim，`reused_fact_ids=[F-3d446df4c394a0f3]`。
- 独立复算：65 PASS / 0 FAIL。
- 负向：AI Gate 409 有效；WACC≤g 被拒；无效页码/伪造 filing 422。
- 持久化：`data/acceptance/agent_runtime.db`；启动 `scripts/start_acceptance.ps1`；指南 `DEMO_AND_USER_GUIDE_CN.md`。
