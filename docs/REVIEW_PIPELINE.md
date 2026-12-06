# Human-Governed Financial Analysis Pipeline

`Upload / Select Filing → Detect → Investigate → Explain → Human Review → Correct or Accept → Model → Value → Report`

本文件说明本轮新增的人工审核闭环：数据从年报抽取后，必须经过确定性筛查、可选的多智能体调查、以及**明确的人工审核决定**，才允许生成三表预测与 DCF。原始 PDF、`research.db`、`agent_runtime.db`、已批准 Wiki 与历史运行记录均不被修改。

## 1. 分步流程

| 步骤 | 后端 | 说明 |
|---|---|---|
| Step 1 Review Financial Data | `GET /api/review/data` | 45 个科目 × 2023–2025，逐行显示数值、单位、来源文件、页码、会计口径、校验状态与数据警告 |
| Step 2 Detect & Investigate | `POST /api/review/sessions`、`.../investigate` | 先跑 Python 确定性筛查（5 类），再由现有 Planner→Investigator→Verifier→Reflection 调查 |
| Step 3 Review / Correct | `.../overrides`、`.../verify`、`.../decision` | 三种决定：接受、修正、继续调查 |
| Step 4 Generate | `.../model`、`.../report` | 只有 `REVIEW_ACCEPTED` 才能生成；报告含 11 个章节 |

## 2. 确定性筛查（不调用模型）

| 类别 | 检查 | 状态语义 |
|---|---|---|
| `GROWTH` | 收入 vs 经营现金流、应收/存货 vs 收入、净利润 vs 经营现金流（复用 `agentic.finance` 规则，阈值 20%） | `SUPPORTED_RISK_SIGNAL` |
| `RECONCILIATION` | 资产=负债+权益、现金滚动、CFO 可复算性、小计关系 | 失败为 `CONFIRMED_RECONCILIATION_ERROR`；无法测试为 `NOT_TESTABLE` |
| `DISCLOSURE` | 本年原始披露 vs 次年比较期 | 找到会计政策附注为 `EXPLAINED_DIFFERENCE`，否则 `INSUFFICIENT_EVIDENCE` |
| `EXTRACTION` | 单位一致、符号约定、多值匹配、截断数字 | 客观缺陷为 `EXTRACTION_ERROR` |
| `MODEL` | 递推异常、现金口径混用、隐藏平衡项、税率与现金流口径、驱动假设合理性 | 违反为错误，越界为风险信号 |

**筛选项不是指控。** `SUPPORTED_RISK_SIGNAL` 只表示数值异常成立，不代表披露错误或舞弊。

### 2023 年营业成本重分类（VERIFIED_CAUSAL）

2024 年报 p.125（解释第 18 号）原文：

> …保证类产品质保费自销售费用重分类至营业成本
> 2023 年度：销售费用（千元） −2,928,031；营业成本（千元） +2,928,031

因此：营业成本**上升** 29.28 亿元、销售费用**下降** 29.28 亿元，净利润不变。系统在运行时按金额在年报中检索该附注，只有命中才给出 `VERIFIED_CAUSAL`；否则降级为 `INSUFFICIENT_EVIDENCE`。

## 3. 状态机与数据版本

```
SCREENED ──investigate──▶ INVESTIGATING ──▶ AWAITING_FINANCIAL_REVIEW
   │                                              │
   │                              ┌───────────────┼────────────────┐
   │                          ACCEPT           CORRECT          FURTHER
   │                              ▼               ▼                ▼
   │                       REVIEW_ACCEPTED  CORRECTION_PENDING  INVESTIGATING
   │                              │          _VERIFICATION
   │                       generate_model         │ (verified)
   │                              ▼               ▼
   └──────────────────────── MODEL_GENERATED  回到 AWAITING（版本 +1，需重新审核）
```

规则（全部在后端校验）：

- `ACCEPT` 仅在 `AWAITING`/`SCREENED` 可用；存在**阻塞问题**（`EXTRACTION_ERROR`、`CONFIRMED_RECONCILIATION_ERROR`）时拒绝；
- 必须提交审核人、已复核的问题清单、以及"已查看证据"确认；
- 任何新的修正都会**作废**此前的接受记录（`DECISION_INVALIDATED`），并要求重新确认；
- `generate_model` 校验 `confirmation.data_version == session.data_version`，过期即拒绝；
- 所有状态转换写入 `review_events`（actor、时间、明细）。

### 两种修正

| 类型 | 校验 | 用途 |
|---|---|---|
| `SOURCE_BACKED` | 重新读取所引页码，要求新值出现在**当年合并列**的对应科目行；不通过则 `PENDING_VERIFICATION` | 修正提取错误 |
| `ANALYST_ASSUMPTION` | 无来源要求；目标必须是模型假设键（如 `revenue_growth`） | 仅进入情景假设 |

`SOURCE_BACKED` 的校验刻意严格：仅出现在比较期列或页面其他位置的数字**不予通过**，因为那正是错列/误取比较期的情形。修正通过后会**重新执行整套筛查**（`RESCREENED` 事件），阻塞项随之更新。

## 4. 审核后的数据如何进入模型

```python
overrides = {"accounts_receivable": {2025: 40450097.0}}   # 仅已验证修正
payload = model.run("000333", DATA_DB, assumptions=..., overrides=overrides)
```

- 覆盖层只作用于内存中的历史数据，**不写数据库**；
- 输出 `input_basis = REVIEWED_OVERRIDES_APPLIED`，并附 `review_overrides`（原值/新值/年度）；
- 输出 `review` 绑定：`session_id`、`workspace_id`、`data_version`、`source_fingerprint`、`reviewer`、`decision_at`、已复核问题、修正清单、分析师假设、`as_of_date`、`model_version`；
- 独立 Demo 页面保留 `/api/model/000333`，并标注 **Demo / Ungated Preview**，与审核流程产物明确区分。

## 5. 证据边界

- **接受数据 ≠ 批准 Wiki**：接受只写 `review_events` 与审核记录，`wiki_entries` / `memory_facts` 行数不变（有测试断言）；
- **未批准的 RAG 提示不能成为结论**：筛选项的 `confidence` 只取 `SOURCED` / `UNSOURCED`，不含 RAG 内容；
- **预测与估值不进入 Wiki**；
- 工作区隔离与 PIT：审核会话按 `X-Workspace-ID` 隔离，`as_of` 早于任一年报时拒绝创建。

## 6. 本轮财务口径修复

| 项目 | 修复 |
|---|---|
| DCF 股权桥接 | 新增可编辑假设 `cash_availability_ratio`（默认 0.5）：货币资金中与现金及现金等价物的差额未分类，不按 100% 计入净债务；仅部分可用 |
| 经营性负债 | 递延收益、长期应付职工薪酬移出经营性桶（现金时点未核验），改为名义保持不变 |
| 重分类方向 | `restatement_report` 增加 `expense_change`（正数=费用上升）与 `sign_note`，避免把存储负号读成经济含义 |
| 模型验证 | 新增驱动假设边界检查（收入增速、毛利率、费用率、CapEx、税率、经营性负债率），残差为零不再等同于模型可靠 |

## 7. 剩余限制

- 仅覆盖美的集团 000333 与 2023–2025 年报；
- 新上传 PDF 仅做格式/页数/公司/期间/发布时间的初步检查，本轮不承诺任意格式的三表解析；
- 调查默认离线；真实 DeepSeek 调查需 `confirm_paid=true` 显式授权；
- `SOURCE_BACKED` 校验依赖可解析的报表页；扫描版 PDF 无法自动校验；
- 未分类负债与现金口径差额均保持不变，未做进一步拆分；
- 估值仍为 Demonstration Valuation，不是投资建议。
