# 双模式工作流（Dual-Mode Workflow）

AlphaResearch AI 提供两个清晰入口，共用同一套财务数据检查、多 Agent 调查、证据核验、人工审核、数据版本管理与估值引擎。

| 入口 | 用途 | 是否经审核门 |
|---|---|---|
| **Midea Demo** | 美的集团 000333 / 2023–2025 完整演示 | 是（审核后建模） |
| **External Document Analysis** | 外部披露来源 / 上传 PDF 的分析 | 是（数据完整且审核后建模） |

## 1. Midea Demo — 两种测试模式

### Offline Test / 离线测试

- 不调用付费 DeepSeek，页面明确显示 `OFFLINE DEMO / NO LIVE LLM CALL`；
- 使用确定性筛查 + 现有离线调查流程 + 独立 Verifier；
- 结果可用于界面演示与回归，**不计入真实 DeepSeek 效果评测**；
- 不写入 Verified Wiki。

### Live API Test / 真实 API 测试

- 页面明确显示 `LIVE API RUN / REAL PAID DEEPSEEK CALLS`；
- 必须先勾选"我了解本次运行会产生付费 API 调用"；
- 每次点击 **Start New Live Investigation** 都会：
  1. 新建 Run ID；
  2. 以 `mode=deepseek` 重新执行 Planner → Investigator → Verifier → Reflection；
  3. 保存本次的执行轨迹、证据、反思与 token 记录；
  4. 记录 Wiki 复用与 RAG 提示计数（允许为 0）。
- 未配置 `DEEPSEEK_API_KEY` 时返回 `API_NOT_CONFIGURED`，**不会**回退到离线模式并冒充成功；
- 绝不重放旧报告冒充新运行。

#### Wiki / RAG 生命周期实验（Run A → Run B）

1. **Run A（Baseline）**：重新调查美的年报，记录 Wiki 命中、实际复用事实、RAG 提示、工具调用、轮次、token、成本与结论。
2. **人工批准**：在审核界面仅对"有原始来源 + 已通过独立核验 + 与来源一致 + PIT/Workspace 有效 + 无冲突"的结论点击 **Approve Verified Fact to Wiki**。普通"接受数据建模"**不会**批准任何 Wiki 事实。
3. **Run B**：再次点击 Start New Live Investigation，新建 Run，保留已批准 Wiki，观察是否被复用。
4. **Compare Runs**：并排显示两次运行的计数与差值。若模型/参数/as-of 不同，界面提示"不宜直接比较"。
5. 若未观察到复用效果，界面如实显示 0 命中——不编造收益。

## 2. External Document Analysis

### 2.1 外部披露来源（CNINFO）

唯一适配器：`src/finance/external_source.py`。

- 状态接口：`GET /api/external/provider` 返回 `NOT_CONFIGURED` / `OK` / `PROVIDER_UNAVAILABLE`；
- 默认关闭，需设置 `ALPHA_CNINFO_ENABLED=1` 才发起查询；基础地址可用 `ALPHA_CNINFO_BASE` 覆盖；
- **安全边界**：仅允许 `cninfo.com.cn` 域名白名单，15 秒超时，40 MB 上限，拒绝内网/回环地址与非 http(s) 协议，重定向后重新校验（SSRF 防护）；
- 只有真实下载并校验 PDF 后才标记 `DOWNLOADED`，并计算 SHA-256 后走既有上传入库流程；
- 巨潮网页端接口**不是**稳定的官方开放 API，本项目不声称长期兼容，也不做批量抓取。

未配置时的返回：

```json
{"provider":"cninfo","status":"NOT_CONFIGURED","announcements":[],"note":"Set ALPHA_CNINFO_ENABLED=1 to query this provider."}
```

### 2.2 上传 PDF

- 复用现有 `POST /api/filings/upload`，写入**当前 workspace 的数据快照**；
- 校验：PDF 头、页数、公司、年份、类型、披露日期、SHA-256；
- 仅建立文本索引，返回 `INGESTED_TEXT_ONLY`，**不宣称**财务字段已提取；
- 之后由 Financial Review 在该 workspace 数据源上完成抽取、筛查、审核。

### 2.3 支持程度分级

| 状态 | 含义 |
|---|---|
| `FULL_MODELLING_SUPPORTED` | 美的 000333 / 2023–2025，三表 + DCF 可完整生成 |
| `PARTIAL_ANALYSIS_SUPPORTED` | 可检索、可抽取部分字段、可做部分筛查与调查 |
| `UNSUPPORTED_FOR_FULL_MODE_MODELLING` | 版式或公司不支持正式建模，仅出调查报告 |
| `INSUFFICIENT_DATA` | 原文确实缺少建模必需数据，需要补件 |

必须区分"资料本身缺失"与"解析器不支持该版式"——后者不应要求用户反复补件。

## 3. 数据完整性 → 暂停 → 补件 → 恢复/终止

依赖图来自 `model.py` 的真实公式（`REQUIRED` 阻塞、`CONDITIONALLY_REQUIRED` 不阻塞、`OPTIONAL` 忽略）。

```text
SCREENED ──(必需数据缺失)──▶ AWAITING_DOCUMENT_SUPPLEMENT
                                   │ 上传补充文件（真实解析）
                                   ▼
                        SUPPLEMENT_VALIDATING
                            │            │
                        已补全        仍缺失
                            ▼            ▼
                       DATA_READY   继续暂停
                            ▼
              AWAITING_FINANCIAL_REVIEW（保留已有调查）
                            │
                  拒绝补件 ──▶ STOPPED_INSUFFICIENT_DATA
```

补件必须真正进入数据版本：

1. 校验文件（公司/年度/披露日期 ≤ as-of/SHA-256）；
2. 用 `statements.extract_from_filing()` 解析该文件自身的表格；
3. 每个字段回到所引页码复核（数值必须在当年列）；
4. 通过者写入 `financial_overrides`（`SOURCE_BACKED` + `VERIFIED`），`data_version + 1`；
5. 与既有披露冲突的字段记录为 `conflicts`，不覆盖；
6. 重跑完整性检查，补全才恢复，否则继续暂停。

无来源的手工数字只能记为 `UNSUPPORTED_MANUAL / UNVERIFIED_CANDIDATE`，**不能**解除阻塞。

## 4. 审核与冻结

- `REVIEW_ACCEPTED` 时冻结 **Reviewed Input Snapshot**：每个 Metric/Year 的数值、单位、filing_id、source_id、页码、披露日期、rows_hash、manifest_hash；
- 生成模型前重新计算快照哈希；不一致则**作废审核**、状态回到 `AWAITING_FINANCIAL_REVIEW`，必须重新确认；
- 模型输出携带 `review.snapshot_manifest_hash`、`review.filings`、`review.corrections`。

## 5. 正式模型 vs 假设性预览

| | 正式模型 | 预览 |
|---|---|---|
| 前置 | 数据完整 + `REVIEW_ACCEPTED` + 快照一致 | 无 |
| 历史数据 | 冻结快照 + 已验证修正 | 原始抽取 |
| 标记 | `input_basis` + `review` | **Demo / Ungated Preview** |
| 可导出正式报告 | 是 | 否 |

## 6. V5 验证结果

| 项目 | 结果 |
|---|---|
| Python 全量测试（V5 验收记录） | 485 passed / 2 skipped / 1 warning（487 collected） |
| 前端静态审计 | 0 findings |
| 离线 DOM 运行时 | 通过 |
| 真实浏览器（Edge/CDP） | V5 验收未执行（NOT_RUN） |

Base 三表（十亿元，2025 / 2026 / 2027）：收入 445.58 / 487.65 / 533.68；净利润 42.42 / 46.42 / 50.80；CFO 59.28 / 64.88 / 71.00；期末现金及现金等价物 76.58 / 100.08 / 125.79。

V5 估值（现金可用性 0.5，终值占 EV 84.1%）：Bear EV 592.78 / 每股 80.1978；Base EV 829.78 / 每股 111.1542；Bull EV 987.34 / 每股 131.7342。

当前交付验证状态与未运行项见 `docs/V5_DELIVERY_STATUS.md`。

## 7. 配置

```powershell
# 可选：启用 CNINFO 查询
$env:ALPHA_CNINFO_ENABLED = "1"
# 可选：覆盖基础地址
$env:ALPHA_CNINFO_BASE = "http://www.cninfo.com.cn"
# Live API 需要（未配置时界面显示 API_NOT_CONFIGURED）
$env:DEEPSEEK_API_KEY = "..."
```

## 8. 已知限制

- 真实 DeepSeek 运行需用户付费授权；本轮**未执行**真实付费调用，标记 `NOT_RUN`；
- CNINFO 适配器在未配置时只返回 `NOT_CONFIGURED`，未做真实联网验证；
- 非美的公司/版式不支持完整三表建模；
- 未分类负债、现金口径差额仍按假设保持不变；
- 结论为 Demonstration Valuation，不是投资建议。
