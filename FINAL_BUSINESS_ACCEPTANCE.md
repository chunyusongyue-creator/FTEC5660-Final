# AlphaResearch AI — 最终业务验收报告

> 说明：`data/acceptance/` 是本次验收机器上的持久化演示库，未提交 Git；公开仓库只包含脱敏的 `docs/acceptance_artifacts/`。其他开发者 clone 后不会自动拥有这些历史运行，需要按 README 重新生成。

验收 ID：`ALPHA-BA-20261206`  
冻结版本：`fec6eb6`（HEAD，业务代码未修改）  
验收日期：2026-12-06  
浏览器：Microsoft Edge / CDP，真实网页操作  
验收服务：`http://127.0.0.1:8020`  
持久化运行库：`data/acceptance/agent_runtime.db`  
持久化工作区：
- 离线/Demo/模型：`ac000000-0000-4000-8000-000000000001`
- 上传 PDF：`ac000000-0000-4000-8000-000000000002`
- 在线 RAG/Wiki：`ac000000-0000-4000-8000-000000000003`

## 1. 最终判断

**READY_FOR_SUBMISSION（附带已披露限制）**

四条核心业务链均真实执行：
- 内置 Demo + 离线：PASS。
- 真实 PDF 上传 + 离线：调查与 TEST_ANALYST 审核 PASS；正式模型被 AI Gate 正确阻断（预期安全行为）。
- 内置 Demo + 真实 DeepSeek：PASS。
- 真实 PDF 上传 + 真实 DeepSeek：PASS；随后在隔离工作区完成 TEST_ANALYST 正式建模，PASS。

真实 DeepSeek 总使用：**12 次请求 / 29,556 tokens**（5 次在线调查，未含 AI 假设调用；AI 调用 token 当前 UI 未暴露，标记 UNKNOWN）。  
未调用任何未授权 API；未输出密钥。

## 2. 四条核心业务链

### 2.1 内置 Demo + 离线

- Run：`dac20302a5104848a6fd2a641e8a6e05`（固定 Demo，2 轮预算，自然 1 轮停止）
- Run：`d13ceb46cf574b919cec071e0f6862d7`（000333 / 2025 / PIT 2026-12-03 / 5 轮预算，自然 1 轮停止）
- `llm_enabled=false`，`api_requests=0`，`api_tokens=0`，`runtime_kind=OFFLINE_DETERMINISTIC`。
- 动态停止原因：`No scheduled action can add evidence without repeating an execution.`
- 公司分析、工具轨迹、证据、Reflection、Gate 均生成。
- 固定历史预测：`history_years=[2023,2024]`，`forecast_years=[2025,2026,2027]`，`research_as_of=2025-03-30`，无 2025 实际值进入预测。
- 固定 Demo 每股价值：`109.8867`（PIT 2024 年报股本 7,655,955,883）。

### 2.2 真实 PDF 上传 + 离线

通过真实 Edge 文件输入上传：
- `data/raw/000333_2023_annual.pdf` → Filing `22f4915d...`（SHA-256 同）
- `data/raw/000333_2024_annual.pdf` → Filing `b17a9b9b...`
- `data/raw/000333_2025_annual.pdf` → Filing `16f95f70...`

上传后通过 `/api/filings/{id}/search-chunks` 验证每个 Filing 在 workspace DB 中真实可检索。  
Review Session `frc61a9b7a0afc41f1`：offline investigation Run `c066199130164da2ac19f30ffe978fb9`，状态 `AWAITING_FINANCIAL_REVIEW` → `REVIEW_ACCEPTED`（TEST_ANALYST）。  
尝试生成正式模型返回 **409 AI_REVIEW_MISMATCH**：这是正确的 AI 门禁，因为该调查是离线规则运行，不是完成 DeepSeek 调查。  
业务链状态：**调查/审核 PASS；正式模型 BLOCKED（预期门禁）**。

### 2.3 内置 Demo + 真实 DeepSeek

Run `24eb48a50f2b404594e096585bdb1601`：000333 / 2025 / PIT 2026-12-03 / 3 轮预算。  
- 3 次真实模型请求，10,168 tokens，1 轮自然停止。
- 2 个 claims：`c6fcbfc207d1e014` SUPPORTED / causal PARTIALLY_VERIFIED_DRIVER / INSUFFICIENT；`51cd9ed7a6b2c1a8` EXPLAINED_DIFFERENCE / VERIFIED_CAUSAL。
- 6 条证据，全部 `LITERAL_MATCHED`（不等于 CONTEXT/HUMAN 核验）。
- 最终 `PENDING_HUMAN_REVIEW`。

### 2.4 真实 PDF 上传 + 真实 DeepSeek

Run `ddabf85b777c43a09dd1a69e7e7403ab`（workspace `...002`）：3 次请求，10,126 tokens，1 轮自然停止。  
- 使用上传 workspace 的 filings；报告中的 filing_id/source_id 指向上传的年度报告 SHA。
- claims 同上；证据 6 条。
- Review Session `fr9af9015be73a4fd1`：`TEST_ANALYST` 接受，数据版本 1，source fingerprint `4f1aa8c3...`。
- 正式模型 PASS：EV 643,075,410.02；Equity 677,795,012.16；每股 **89.2171 CNY**；WACC 8.5%；g 2.0%；净债务 -34,719,602.14（净现金）。
- 模型导出：`docs/acceptance_artifacts/B_uploaded_formal_model.json`。

## 3. 历史 RAG 学习闭环

| 阶段 | Run ID | Tokens | Requests | RAG 检索 | RAG 用于规划 | 证据 |
|---|---|---:|---:|---:|---|---:|
| A 无知识基线 | `24eb48a50f2b404594e096585bdb1601` | 10,168 | 3 | 0 | false | 6 |
| B 仅历史 RAG | `99850b0fbc494a06886cd412e37664e0` | 3,092 | 2 | 2 | **true** | 6 |

B 的实际 Planner open_questions 含：
- `RAG hint H-886f248a7c4a346e: parse the indirect-method cash-flow reconciliation`
- `RAG hint H-886f248a7c4a346e: compare receivables, inventory and operating payables movements`
- `RAG hint H-8c74a85c43c60117: check whether the comparative period is restated`
- `RAG hint H-8c74a85c43c60117: check reclassification between cost of sales and selling expenses`

B 额外执行了 `get_financial_series`、`retrieve_evidence`、`compare_disclosures`，证明 RAG 改变了工具选择/顺序，而不是只显示命中数。  
RAG 仅以 `rag_hints_considered` 挂在 claims 上，**没有**进入 supporting_evidence，没有替代独立核验；API 返回的 RAG 视图：
- 3 条 hint、2 个不同 summary（内容级去重）；
- 所有 `ground_truth_allowed=false`；
- 所有 `numeric_verification_allowed=false`；
- 每条 hint 保留多个真实 `source_run_ids`。

## 4. Wiki 审批与复用闭环

测试审批：
- Knowledge ID：`6a82e5a3b42c431a94958d6446f42885`
- 来源 Run：`24eb48a50f2b404594e096585bdb1601`
- 来源 Claim：`51cd9ed7a6b2c1a8`
- 审批人：`TEST_ANALYST`（隔离验收环境）
- 审批时间：2026-12-06T08:49:34+00:00
- 数据版本/PIT：content signature `2043389c...`，valid_as_of `2026-12-03`
- 状态：ACTIVE

复用对照：
| 运行 | Run ID | PIT | Tokens | Wiki 复用 | 说明 |
|---|---|---|---:|---:|---|
| 审批前第三次 | `b521ab6aa3d54deaa9215e5b085605b1` | 2026-12-03 | 3,111 | 0 | 审批尚未发生 |
| 审批后第四次 | `af18727194a249e4843d4d6597b02b55` | 2026-12-07 | 3,059 | **1** | claim `51cd9ed7...` 复用，`reused_fact_ids=[F-3d446df4c394a0f3]`，`wiki_full_coverage_claim_ids` 包含该 claim |

审批后运行仍在未覆盖问题上执行正常调查：`c6fcbfc2...` 仍为 SUPPORTED / causal INSUFFICIENT，没有被 Wiki 跳过。  
PIT 限制：在原始 PIT 2026-12-03 下，Wiki 审批时间晚于 PIT，按严格 PIT 规则不能复用；复用验证使用审批日之后的 2026-12-07。这不是绕过，是真实时间边界。

## 5. 独立财务复算

独立脚本：`scripts/independent_financial_recalc.py`。  
它不导入生产财务公式，读取模型导出、SQLite 原始 facts、PDF chunks，使用本脚本公式复算。

结果：**65 PASS / 0 FAIL**  
覆盖：
- 7 个核心原始 facts 与模型历史值（含 COGS 符号口径）；
- 2023–2025 资产负债表恒等式；
- 2023–2025 现金滚动（CFO+CFI+CFF+FX）；
- 2023 COGS 原始 `273,481,373`、2024 重列 `276,409,404`、差额 `2,928,031`，销售费用反向 `+2,928,031`；
- 2024/2025 ROA、ROE、营业利润率、资产负债率、流动/速动比率、应收/存货/应付周转与天数、CCC、FCF、CapEx/营收；
- DCF EV、净债务、股权价值、每股价值、终值占比；WACC>g；输出有限非 NaN/Inf。

明细：`docs/acceptance_artifacts/independent_recalc.json`。

## 6. 负向与安全验收

- 未审核/离线调查生成正式模型：**409 AI_REVIEW_MISMATCH**（PASS，门禁有效）。
- WACC `0.01` ≤ g `0.02`：`valuation.error = "WACC must exceed terminal growth"`（PASS）。
- 无效 PDF 页码 `99999`：**422**（PASS）。
- 伪造 64 位 filing id：**422**（PASS）。
- 固定 Demo PIT 2025-03-30：history 仅 `[2023,2024]`，不含 2025（PASS）。
- AI provider 失败：后端返回 502 + `AI_FAILED`，不写假设（pytest 覆盖）。
- 未发现把 RAG 直接当事实的路径；RAG 只进 planning，claim 的 supporting evidence 仍来自原始 filing。

## 7. 上传文件与持久化

真实上传 PDF：
- 2023：`data/raw/000333_2023_annual.pdf`，6,617,110 bytes，SHA-256 `22f4915d...`
- 2024：`data/raw/000333_2024_annual.pdf`，6,737,887 bytes，SHA-256 `b17a9b9b...`
- 2025：`data/raw/000333_2025_annual.pdf`，5,942,399 bytes，SHA-256 `16f95f70...`
- Q3：`data/uploads/final/midea_2025_q3.pdf`、`midea_2026_q3.pdf`（已存在，未重复提交）

`data/uploads` 的 12 个 UUID 目录是浏览器验收重复上传的同一 `9C52A617...` PDF；**未提交**。`data/uploads/final` 的真实 PDF 保留本地，未提交。  
持久化验收库和导出、截图均保留在 `data/acceptance/`；未提交 Git，避免把本地数据库和用户文件带入版本库。

## 8. 真实 DeepSeek Token 汇总

| 运行 | Tokens | Requests |
|---|---:|---:|
| Baseline | 10,168 | 3 |
| RAG | 3,092 | 2 |
| Wiki 审批前 | 3,111 | 2 |
| Wiki 审批后复用 | 3,059 | 2 |
| Uploaded PDF | 10,126 | 3 |
| **合计** | **29,556** | **12** |

AI 辅助预测：1 次真实调用，生成 3 条 proposal；当前 UI/API 未暴露本次调用 token，标记 **UNKNOWN**，不伪造。  
模型：`deepseek-flash`（来自 `.env`，密钥未输出）。

## 9. 已披露限制

1. 证据最高 `LITERAL_MATCHED`，没有行列级/坐标级 `CONTEXT_VERIFIED`；`HUMAN_VERIFIED` 尚未逐条映射。
2. 季度模型对美的为 `ATTENTION_PARTIAL_Q4_CASH_FLOWS`：季度报告无可解析 Q4 CFF/FX，`other_assets` 是显式 balancing residual，`quarterly_model_complete=false`。
3. Wiki 在原始 PIT 2026-12-03 下无法复用审批晚于 PIT 的知识；已在 2026-12-07 真实验证复用。
4. AI 假设调用的 token 用量未由当前响应暴露。
5. 未调用真实 DeepSeek 训练/微调；self-improving 仅指知识、规划和工具选择。
6. 未实现 PDF bbox 高亮；不伪造坐标。

## 10. 交付文件

- 本报告：`FINAL_BUSINESS_ACCEPTANCE.md`
- 机器可读：`FINAL_BUSINESS_ACCEPTANCE.json`
- RAG/Wiki 对照：`RAG_WIKI_COMPARISON.md`
- 网页操作手册：`DEMO_AND_USER_GUIDE_CN.md`
- 答辩快速指南：`QUICK_DEMO_GUIDE_CN.md`
- 独立复算：`scripts/independent_financial_recalc.py`
- 验收驱动：`scripts/business_acceptance.mjs`
- 启动脚本：`scripts/start_acceptance.ps1`
- 截图：`data/acceptance/screenshots/`
- 导出：`data/acceptance/exports/`
- 日志：`data/acceptance/server_info.log`、`.ui-temp/ui_browser_smoke.log`

## 11. 最终浏览器回归与 skipped 说明

最终真实 Edge/CDP smoke（冻结代码未改）：
- **111/111 PASS**
- JS Errors 0
- Unexpected API Errors 0
- Network Failures 0
- 日志：`.ui-temp/ui_browser_smoke.log`

5 个 skipped 的真实原因（`pytest -rs` 实测）：
1. `tests/test_financial_anchor.py:181` — 缺少 `openpyxl`。
2. `tests/test_financial_anchor.py:195` — 缺少 `openpyxl`。
3. `tests/test_two_modes.py:96` — 缺少 `openpyxl`。
4. `tests/test_point_in_time.py:187` — 可选 sentence-transformers/bge 语义栈未安装（词法 BM25 路径由降级测试覆盖）。
5. 同上，另一个参数化用例。

这些 skip 不影响核心业务链；`test_upload_chain.py` 本次未 skip，因为 Q3 PDF 真实存在。

## 12. AI 提案表隔离限制

当前冻结代码把 `ai_proposals` 存在全局 `data/processed/research.db`，不是 workspace 级隔离。验收产生的 3 条 proposal 已保存到 `docs/acceptance_artifacts/G_ai_proposals.json`，随后从全局表删除，以恢复生产/测试隔离基线并保证最终 Edge smoke 111/111。
这是当前实现的真实限制；不修改冻结生产代码。

## 13. 持久化演示环境

- 启动：`powershell -ExecutionPolicy Bypass -File .\scripts\start_acceptance.ps1`
- 地址：`http://127.0.0.1:8020`
- 运行库：`data/acceptance/agent_runtime.db`
- 上传：`data/uploads/`
- 导出：`data/acceptance/exports/`
- 截图：`data/acceptance/screenshots/`
- 操作手册：`DEMO_AND_USER_GUIDE_CN.md`
- 答辩指南：`QUICK_DEMO_GUIDE_CN.md`
- RAG/Wiki 对照：`RAG_WIKI_COMPARISON.md`

## 14. Wiki UI Approve 实际操作补充

除在线工作区的 TEST_ANALYST 审批外，另在离线验收工作区 `...0001` 通过真实网页操作完成了一次 Approve：
- 打开 Reports & History，加载 Run `dac20302a5104848a6fd2a641e8a6e05`；
- 在 `51cd9ed7a6b2c1a8` claim 上点击 **Approve & Save to Wiki**；
- Wiki 实际保存 `2cbb15dfc15440c8b70c9388c26607b9`；
- 截图：`data/acceptance/screenshots/E_wiki_ui_approval.png`。

限制：当前 UI 的 Approve 按钮没有审核人输入字段，因此 UI 审批事件不能记录 `TEST_ANALYST` 字符串；在线工作区的 `TEST_ANALYST` 是通过真实审批 API 记录的。这是 UI 契约限制，不是伪造。
