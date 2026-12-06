# AlphaResearch AI — Final Acceptance

日期：2026-12-06  
基线提交：`0b564c2` → `c832097` → `d63beb4`  
本次 LAST-MILE 目标：只修复 `RELEASE_BACKEND_AUDIT.md` 中列出的剩余 P0/P1 问题，不回退已有修复。

---

## 1. 本次实际修复

### P0-1 真实财务校验（替换 3 个常量 True）

**原问题**：`operating_other_liab_ratio_stable`、`cash_basis_gap_constant`、`unclassified_liabilities_held_constant` 直接返回 `True`。

**修复**：`src/finance/model.py` 新增 `_validation_checks()`，逐预测年重新计算：
- 经营性其他负债 / 营业收入相对基准年的偏离；
- 货币资金 − 现金及现金等价物的 gap 相对基准年的偏离；
- 未分类负债相对基准年的偏离。

每项返回 `PASS` / `FAIL` / `NOT_TESTABLE`，并保存 `base_value`、`forecast_values`、`max_deviation`、`tolerance`、`reason`。字段缺失时 `NOT_TESTABLE`，偏差超容差时 `FAIL`。`src/finance/screening.py` 会为 FAIL 生成 HIGH 模型问题，为 NOT_TESTABLE 生成 LOW 数据完整性问题。

**负向测试**：`tests/test_release_last_mile.py::test_validation_checks_compute_pass_fail_and_not_testable` 故意把经营性其他负债改成 20（基准 10）→ `FAIL`；删掉未分类负债 → `NOT_TESTABLE`。

### P0-2 Q4 现金流与 other_assets plug

**原问题**：`quarterly.py` 的 `FLOW_METRICS` 不含 `cff`/`fx_effect`，现金滚动的 `cash_end = cash + q4_cfo + q4_cfi` 漏掉 Q4 筹资现金流和汇率影响；`other_assets` 用会计恒等式反解为 plug，但模型未明确声明季度模型不完整。

**修复**：
- `FLOW_METRICS` 增加 `cff`、`fx_effect`。
- 现金滚动改为 `cash + q4_cfo + q4_cfi + q4_cff + q4_fx`；Q4 CFF 由上年 Q4（FY − 9M）按 YTD 增长估计。
- 若季度报告没有可解析的 CFF/FX，返回 `ATTENTION_PARTIAL_Q4_CASH_FLOWS`，记录 `cash_end_missing_flow_inputs`，不把缺失流量当作完整核验。
- `other_assets` 继续作为 `BALANCING_RESIDUAL_MODEL_PLUG` 明确披露；`unexplained_other_assets_residual` 单独保留；`composed.verification_status` 和 `model_validation.quarterly_model_complete=False` 明确季度模型不是完整年度报表。
- 质量标志新增 `Q4_MODEL_NOT_FULLY_VERIFIED`。

**测试**：`tests/test_release_last_mile.py` 用合成季度数据验证 CFF/FX 进入现金滚动；CFF 缺失时返回 partial 状态；真实美的季度桥因季度披露无 CFF 而标记 partial，不伪装完整。

### P0-3 补充文件证据完整性

**原问题**：`_verified_correction_evidence` 生成 `filing_id#pN` 合成 source_id，不能解析到真实 chunk。

**修复**：
- `src/finance/statements.py` 新增 `source_for_value(filing_id, page, value, db_path)`，在真实 chunk 中查找原始数值（含负数括号形式），返回真实 `source_id`。
- `review._verify_source_backed` 现在校验：filing 存在、公司一致、披露日期 <= PIT、页码属于该 filing；无效引用返回 `INVALID_CITATION` / `INVALID_PAGE`，`add_override` 直接拒绝。合法页但数值不在页内仍保留 `PENDING_VERIFICATION` 供人工复核。
- `_verified_correction_evidence` 优先使用真实 cited filing；source_id 解析成功标记 `CHUNK_LOCATED`，只能页级定位标记 `PAGE_LOCATED`，不再伪造 `#pN`；保留 `human_confirmed`、value、unit、page。
- 修复补充文件（如 `fixture-correction-2025`）的 source_note 解析，使补充数据可以真正解除 completeness 阻塞。

**负向测试**：`tests/test_release_last_mile.py` 验证无效页码、跨公司 filing、伪造 64 位 filing id 被拒绝；合法页码/数值解析到真实 chunk。`tests/test_review_pipeline.py::test_source_backed_correction_must_be_verified` 已更新为“无效页拒绝、合法页但错值 pending”。

### P0-4 证据核验等级

**修复**：
- `evidence.list_evidence` 为每条记录派生 `evidence_level`：
  - `PAGE_LOCATED`：只有 page；
  - `CHUNK_LOCATED`：有真实 source_id + page；
  - `LITERAL_MATCHED`：`LINKED_LITERAL_MATCH` + source_id；
  - `UNLOCATED`：无 page/source。
- `context_verified` 与 `human_verified` 只有在真正完成对应检查时才能为 True；当前 registry 只能证明到 literal/chunk 级，因此固定为 False，并明确返回计数 0。
- `evidence_statistics` 新增 `level_counts`、`context_verified_count`、`human_verified_count`。
- UI 透明度面板显示每条证据的 level，并明确说明 `LITERAL_MATCHED` 只是整数文本匹配，不是行列级财务核验。

**测试**：`tests/test_release_last_mile.py::test_evidence_levels_are_honest` 验证 LITERAL_MATCHED、context/human 均为 False；统计计数正确。

### P1-5 财务比率分析

**新增** `fact_resolver.financial_ratios()`，复用 49 个完整报表字段（新增 `net_profit_parent` 用于 ROE 母公司口径）：

- ROA = 净利润 / 平均总资产；
- ROE = 归母净利润 / 平均归母权益；
- 营业利润率、资产负债率、流动比率、速动比率；
- 应收/存货/应付周转率与天数；
- 现金转换周期 CCC；
- FCF = CFO − abs(CapEx)；
- CapEx / 营收。

平均余额需要上一年度可见期末值，否则 `NOT_TESTABLE`；应付周转明确标注 `APPROXIMATE_PURCHASES_COGS`；缺失值不以 0 代替；每项返回 formula、inputs、note、unit、status。

**测试**：`tests/test_release_last_mile.py::test_ratio_formulas_and_average_balance_behavior` 验证公式、2023 平均余额 NOT_TESTABLE、CCC 恒等式、应付近似口径。

### P1-6 公司研究 UI 同步

在现有公司研究布局下新增 4 个折叠区（不改变 KPI 布局）：
1. 完整历史财务数据：按利润表 / 资产负债表 / 现金流量表分组，展示后端 `full_statements` 中实际可用字段、年度、来源页、MISSING。
2. 财务比率分析：任务 5 的公式、年度值、PASS/NOT_TESTABLE。
3. 财务勾稽结果：PASS/FAIL/NOT_TESTABLE、残差、缺失字段。
4. 披露重列与数据来源：原始值、重列值、差额、重列 filing/日期、各年度 filing 版本。

中英文 key 已补齐；无硬编码财务数值。

### P1-7 AI_FAILED

**原问题**：同步 AI 调用失败返回 HTTP 200 + `status=AI_FAILED`，且 `ai_forecast_llm` 从错误的 `finance.model` 导入 `DeepSeek`。

**修复**：
- `ai_forecast_llm` 改为 `from ..agentic.model import DeepSeek`。
- `/api/model/000333/ai-investigate` 对 `AI_FAILED` 返回 **HTTP 502**，结构化 detail：`status=AI_FAILED`、`reason`、`proposals=[]`、`assumptions_unchanged=True`。
- 失败发生在 `ai_assumptions.build` 之前，不写提案、不修改已批准假设、不触发正式模型或 Wiki。

**测试**：`tests/test_ai_assumptions.py::test_ai_provider_failure_is_502_and_does_not_write` 模拟 provider 抛错，验证 502、结构化错误、提案数不变。

---

## 2. 实际测试结果

### 2.1 后端全量

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests
```

**427 passed, 5 skipped, 1 warning in 491.98s (8:11)**  
日志：`.pytest-temp/last_mile_final2.log`

### 2.2 定向回归

- `tests/test_release_last_mile.py`：8 passed
- `tests/test_ai_assumptions.py`：18 passed
- `tests/test_review_pipeline.py`：定向通过
- `tests/test_dual_mode.py::test_supplement_extraction_unblocks_the_model`：通过
- `tests/test_financial_model.py` / `test_financial_anchor.py` / `test_two_modes.py`：定向通过
- `tests/test_i18n_integrity.py`：5 passed
- `tests/test_frontend_runtime.py`：通过

### 2.3 前端与真实 Edge

- `python scripts/check_frontend.py`：`findings: []`
- `node scripts/frontend_runtime_check.mjs`：**63/63 passed**
- `node scripts/test_http_expectations.mjs`：**6/6 PASS**
- `node scripts/ui_browser_smoke.mjs`：**111/111 PASS**
  - JS Errors: 0
  - Unexpected API Errors: 0
  - Network Failures: 0
  - 日志：`.ui-temp/ui_browser_smoke.log`

说明：动态提前停止使离线调查在 Stop 轮询前完成；浏览器验收已区分“仍在运行”和“已提前完成”，仍保留真实 cancel 端点与 409 检查，没有把失败当通过。最终 Edge 运行仍为 111/111。


---

## 3. 5 个 skipped 的具体原因

实测 `pytest -rs`：
1. `tests/test_financial_anchor.py:181`：`could not import 'openpyxl': No module named 'openpyxl'`
2. `tests/test_financial_anchor.py:195`：同上。
3. `tests/test_two_modes.py:96`：同上。
4. `tests/test_point_in_time.py:187`：可选 `sentence-transformers/bge` 语义栈未安装，检索降级为 BM25；由 `test_retrieval_degradation.py` 覆盖词法路径 PIT 契约。
5. `tests/test_point_in_time.py:187`：同上（另一个参数化用例）。

`test_upload_chain.py` 本次 **没有 skip**，因为 `data/uploads/final/midea_2026_q3.pdf` 真实存在并通过测试。

这些 skip 不是失败，也不是通过。它们不影响课程核心 Demo、上传调查、财务模型和 RAG/Wiki 闭环；只影响 Excel 工作簿读取测试和可选语义检索增强。

---

## 4. 证据定位的真实限制

- 当前最高只能证明到 `LITERAL_MATCHED`：某个整数出现在所属 chunk 的文本中。
- 尚未完成行级、年度列级、合并/母公司口径级定位；`CONTEXT_VERIFIED` 固定为 False。
- 没有 PDF 坐标/bbox，禁止伪造。
- `HUMAN_VERIFIED` 目前没有从 `human_reviews` 逐条映射到 evidence registry，因此固定为 False，即使人工审核发生过；需要后续把复核事件绑定到 evidence_id。
- 页级证据（`PAGE_LOCATED`）允许保存，但不会声称数值级核验通过。

---

## 5. 季度模型实际支持范围

- 年度模型、固定历史预测实验（PIT 2025-03-30，2023–2024 → 2025–2027）保持完整。
- 季度桥只在 anchor 为 QUARTERLY 时启用；Q4 是估计值，不是实际披露季度。
- Q4 CFO/CFI/CFF/FX 有披露时按 `FY − 9M` 口径估计并进入现金滚动；没有披露时标记 `ATTENTION_PARTIAL_Q4_CASH_FLOWS`。
- `other_assets` 是显式 balancing residual / model plug；`quarterly_model_complete=False`，不声称季度模型是完整年度报表。
- 权益只加 Q4 净利润，未扣 Q4 分红（缺字段），已列入 `missing_inputs`。

---

## 6. 真实 DeepSeek 状态

- 未调用真实付费 DeepSeek API。
- `AI_NOT_CONFIGURED`、`AI_NOT_AUTHORISED`、`AI_FAILED` 路径均已用离线/模拟测试覆盖。
- 真实 provider 的网络、计费、限流、返回格式仍未验证；不得声称真实付费 AI 已通过验收。

---

## 7. 上传文件与 Git 安全

`data/uploads` 下有 10 个 UUID 目录，均包含同一份 `9c52a617...pdf`，大小 541,279，SHA-256 前缀 `9C52A6175A6F41E4`，与 `data/uploads/final/midea_2026_q3.pdf` 完全相同，判定为浏览器验收生成的重复临时上传，**不加入提交**。

`data/uploads/final/midea_2025_q3.pdf` 与 `midea_2026_q3.pdf` 是项目演示/真实输入，保留在本地；`data/uploads/` 整体未跟踪，本次提交不包含。

提交前检查并排除：`.env`、API Key、临时 SQLite/WAL、`.pytest-temp`、`.ui-temp`、`.repro-temp`、浏览器 profile、日志、重复上传 PDF、无关大文件。

---

## 8. 最终 Git

- 代码 + 验收文档提交：`90f070f`（Last-mile release: real model validation, Q4 cash flows, evidence levels and ratios）
- 本文件回填提交：当前 HEAD（仅文档变更，无代码变化）

前置有效提交：`0b564c2`（review datasets 500）、`c832097`（release hardening）、`d63beb4`（previous Edge audit）。


---

## 9. FINAL BUSINESS ACCEPTANCE（2026-12-06）

已在冻结版本 `fec6eb6` 上完成真实业务验收：

- 真实 Edge/CDP 网页操作。
- 真实上传 2023/2024/2025 美的年报（Filing SHA-256 与源文件一致）。
- 真实 DeepSeek：5 次在线调查，12 请求，29,556 tokens；另有 1 次真实 AI 假设调用（token 当前 UI 未暴露）。
- 四条核心链：Demo 离线 PASS；上传离线调查/TEST_ANALYST 审核 PASS、正式模型被 AI Gate 正确 409 阻断；Demo DeepSeek PASS；上传 PDF + DeepSeek PASS，正式模型 PASS。
- 历史 RAG：第二次运行真实命中 2 个 hint，`rag_influenced_plan=true`，Planner 增加实际调查步骤与工具；RAG 未进入 supporting evidence。
- Wiki：TEST_ANALYST 批准 Knowledge `6a82e5a3b42c431a94958d6446f42885`；审批后 PIT 2026-12-07 运行 `af187271...` 实际复用 1 条，`reused_fact_ids=[F-3d446df4c394a0f3]`。
- 独立复算：65 PASS / 0 FAIL（`scripts/independent_financial_recalc.py`）。
- 负向：未审核模型 409、WACC≤g 被拒、无效页码 422、伪造 filing 422、固定 Demo 无 2025 输入。
- 持久化验收环境：`data/acceptance/agent_runtime.db`；启动 `scripts/start_acceptance.ps1`；操作手册 `DEMO_AND_USER_GUIDE_CN.md`；答辩指南 `QUICK_DEMO_GUIDE_CN.md`；对照 `RAG_WIKI_COMPARISON.md`；完整报告 `FINAL_BUSINESS_ACCEPTANCE.md`。

最终判断：**READY_FOR_SUBMISSION（附带已披露限制）**。  
已知限制：证据最高 LITERAL_MATCHED；季度模型 partial；Wiki 复用需 PIT 晚于审批；AI 假设 token 未暴露；无模型权重训练。
