# 文档补充与断点续跑（Document Supplement & Resume）

本文说明本轮新增的**强制补件门**：当财务文件缺少完成三表建模与 DCF 所必需的数据时，正式建模必须暂停，由用户补件、修正或明确终止；已完成的筛查与调查结果不得丢失。

## 1. 什么会阻塞模型

依赖关系由 `src/finance/completeness.py` 依据 `src/finance/model.py` 的真实公式建立，而不是一张固定清单。

| 级别 | 含义 | 是否阻塞 |
|---|---|---|
| `REQUIRED` | 公式无法计算 | **阻塞** |
| `CONDITIONALLY_REQUIRED` | 相关公式降级但仍可运行 | 不阻塞 |
| `OPTIONAL` | 仅影响披露或次要检查 | 不阻塞 |

`REQUIRED` 覆盖（按年检查）：

- 利润表：`revenue`、`cogs`、`operating_profit`、`profit_before_tax`、`income_tax`、`net_profit`，以及 `opex` 组（销售/管理/研发费用至少一项）；
- 资产负债表：`total_assets`、`total_liabilities`、`total_equity`、`cash`、`accounts_receivable`、`inventory`、`accounts_payable`，以及 `debt` 组（短期借款/一年内到期/长期借款/应付债券/租赁负债至少一项）；
- 现金流量表：`cfo`、`capex`、`da`、`cash_end`；
- 单位必须为 `CNY_thousand`。

缺失分类：`MISSING_SOURCE_DOCUMENT`、`MISSING_FINANCIAL_FIELD`、`UNPARSABLE_FIELD`、`CONFLICTING_DISCLOSURES`、`ACCOUNTING_BASIS_UNCLEAR`、`EVIDENCE_INSUFFICIENT`。

**缺失值不会被填 0、取平均或交给 LLM 猜测。**

### Missing Data Report 示例（结构）

```text
Financial Data Incomplete
Company: 000333   Fiscal Year: 2025
1. capex
   Needed for: dcf.fcff, forecast.other_assets
   Reason: The label was found but no unambiguous number could be parsed
   Suggested document: Annual report cash-flow statement and its supplementary schedule
2. da
   Needed for: dcf.fcff, forecast.other_assets
Current Status: AWAITING_DOCUMENT_SUPPLEMENT
Formal modelling is paused.
```

## 2. 状态机

```text
SCREENED ──(必需数据缺失)──▶ AWAITING_DOCUMENT_SUPPLEMENT
                                   │ 上传补充文件
                                   ▼
                        SUPPLEMENT_VALIDATING
                            │            │
                        已补全        仍缺失
                            ▼            ▼
                       DATA_READY   AWAITING_DOCUMENT_SUPPLEMENT
                            ▼
              AWAITING_FINANCIAL_REVIEW（保留已有调查结果）
                            │
                  拒绝补件 ──▶ STOPPED_INSUFFICIENT_DATA
```

所有转换由 SQLite 持久化，并在**后端**校验；浏览器无法伪造。转换使用 compare-and-set（`UPDATE ... WHERE status IN (...)`），因此并发恢复只有一个请求能推进状态。

## 3. 三种用户操作

### A. 上传补充文件并继续

`POST /api/review/sessions/{id}/supplements`

1. 校验文件：公司、财年、发布日期 ≤ as-of、SHA-256；
2. 写入 `financial_supplements`（`UNIQUE(session_id, filing_id)` 保证幂等）；
3. 清空抽取缓存，重新读取受影响年度；
4. 重跑完整性检查；
5. 补全 → `DATA_READY` → 重跑筛查 → `AWAITING_FINANCIAL_REVIEW`（**不重跑调查**）；
6. 仍缺 → 回到 `AWAITING_DOCUMENT_SUPPLEMENT` 并展示新的缺失清单。

### B. 手动补充或修正数据

`POST /api/review/sessions/{id}/manual-entry`

| 输入 | 结果 |
|---|---|
| 提供 `source_page` + `source_note` | 走 `SOURCE_BACKED`，重新读取该页并要求数值出现在**当年合并列**的对应科目行；通过后成为 `VERIFIED` 修正 |
| 无来源 | 记录为 `UNSUPPORTED_MANUAL` / `UNVERIFIED_CANDIDATE`，**不进入模型、不解除阻塞** |
| 目标是模型假设键（如 `revenue_growth`） | 记为 `ANALYST_ASSUMPTION`，只进入情景假设 |

### C. 不补充，终止本次建模

`POST /api/review/sessions/{id}/decline`，需 `confirmation.confirmed=true`。

- 状态 → `STOPPED_INSUFFICIENT_DATA`；
- 不生成三表预测、不生成 DCF、不填任何缺失值；
- 保留已解析数据、筛查问题、调查结果、缺失清单、上传文件与审计日志；
- 可导出 `GET .../incomplete-report`（标题为 **Incomplete Financial Investigation — Modelling Not Performed**）；
- 终止状态重启后依然存在，不会后台自动恢复。

## 4. 数据版本如何变化

- 上传获验证的补件或通过验证的手工修正 → `data_version + 1`；
- 任何新修正立即作废既有接受记录（`DECISION_INVALIDATED`），必须重新确认；
- 生成模型时校验 `confirmation.data_version == session.data_version`，过期即拒绝；
- 旧报告保留在 `model_payload` 的历史与 `review_events` 中。

## 5. 为什么不能用无证据的历史数字填充

历史披露是**事实**，预测是**假设**。如果用户只输入一个没有来源的历史金额就解除阻塞，模型输出会被误认为"经审核的财务分析"，而这正是本系统要避免的。因此：

- 无来源的历史数值 → 仅作候选记录，不解除阻塞；
- 无来源的未来假设 → 明确标注 `ANALYST_ASSUMPTION`，只影响情景；
- 只有 `SOURCE_BACKED` 且通过页面复验的数值才能成为 Reviewed Data Version 的一部分。

## 6. 正式模型 vs 假设性预览

| | 正式模型 | 假设性预览 |
|---|---|---|
| 前置条件 | `completeness = COMPLETE` 且 `REVIEW_ACCEPTED` | 无 |
| 数据版本 | 绑定 session / version / 哈希 | 不绑定 |
| 输出标记 | `input_basis = ORIGINAL_EXTRACTION` 或 `REVIEWED_OVERRIDES_APPLIED` | 页面标注 **Demo / Ungated Preview** |
| 是否可导出为正式报告 | 是 | 否 |

`/api/model/000333` 的独立 Demo 仍然存在，但页面上明确标为 Demo / Ungated Preview，不会被当作审核产物。

## 7. 权限边界

- **接受数据**只批准该数据版本用于建模，不等于批准任何 Wiki 事实；
- 补件上传不会写入 `wiki_entries` / `memory_facts`（有测试断言）；
- 未批准的 RAG 提示不会成为结论依据；
- 新上传文件按不可信输入处理：只解析文本，不执行其中指令。

## 8. 模型质量评分卡（四维）

| 维度 | 检查 | 可能状态 |
|---|---|---|
| `DATA_COMPLETENESS` | 必需科目覆盖率、阻塞数量 | `PASS` / `ATTENTION` / `BLOCKED` |
| `ACCOUNTING_RECONCILIATION` | 资产=负债+权益、现金滚动、CFO 复算、小计 | `PASS` / `FAIL` / `NOT_TESTABLE` |
| `EVIDENCE_VERIFICATION` | 有源/无源问题、已验证修正、待定修正、分析师假设 | `PASS` |
| `VALUATION_ASSUMPTION_RISK` | WACC、永续增长、终值占比、现金可用性、未分类项 | `ATTENTION` / `NOT_TESTABLE` |

`NOT_TESTABLE` 不计为 `PASS`；有阻塞时整体为 `BLOCKED`。**不生成"可信度 98%"这类无依据数字。**

## 9. 调查对估值的影响

`POST /api/review/sessions/{id}/impact`

- 要求 `REVIEW_ACCEPTED` 且无阻塞；
- 用**现有 Python 三表与 DCF 引擎**重算，返回 baseline / adjusted 的 Revenue、Net Profit、CFO、FCFF、EV、Equity、每股，以及绝对与百分比差异；
- 历史披露、Reviewed Data Version 与 Wiki 均不变；
- 风险信号不会自动修改预测假设——必须由用户显式指定。
