# 双模式最终说明（Two-Mode Demo Guide）

**版本**：`three-statement-dcf-5`（V5） · **公司示例**：美的集团 000333 · **单位**：人民币千元（Excel 用百万元）

系统严格分为两个业务模式，共享底层工具，但在**数据可见性、预测时间、运行记录与模型输出**上隔离。

## 1. Mode A — 美的固定研究实验

| 项目 | 固定值 |
|---|---|
| 公司 | 000333 |
| 历史输入 | 2023 FY（2024-03-28 披露）、2024 FY（2025-03-29 披露） |
| 研究基准日（PIT） | **2025-03-30** |
| 预测目标 | **2025 FY** |
| 可评价目标 | 2025 FY 实际（2026-03-31 披露） |
| 评价数据 | **EVALUATION_ONLY** |

**这是产品决策，不是数据默认值**：向数据库新增 2025 Q3、2025 年报或 2026 Q3，都不会改变 Demo 的输入年份或预测目标。

后端强制边界：`src/finance/modes.py` 固定公司、输入年份、PIT 与目标年；`anchor.resolve(mode='fixed_demo')` 只返回 2024 年报锚点；所有 `published_at > 2025-03-30` 的 filing 在预测、调查与 Wiki 检索中被排除。

### 预测结果（2025）

| 科目（十亿元） | 2025 预测 |
|---|---:|
| 营业收入 | 445.58 |
| 净利润 | 42.42 |
| 经营活动现金流 | 59.28 |
| 资本开支 | −8.58 |
| 折旧摊销 | 8.56 |
| 期末现金及现金等价物 | 76.58 |
| 毛利率 | 26.42% |

三表勾稽：`balance_sheet_balances=True`、`cash_flow_ties=True`、`cfo_reconciles_from_detail=True`。

DCF 内部按 2025–2027 现金流折现（2026–2027 标记为 DCF 内部期间，不与任何实际值比较），估值参数 WACC 8.5%、永续增长 2.0%（**ILLUSTRATIVE**）。

### 冻结 → 评估

```text
freeze_forecast()  → outputs/snapshots/midea_2025_forecast_three-statement-dcf-5.json（含 snapshot_hash）
# 旧 outputs/snapshots/midea_2025_forecast.json 仅保留作兼容历史快照
evaluate()         → 校验快照哈希后才读取 2025 年报
```

- 快照一旦存在且哈希不同，拒绝覆盖；
- 载入时重新计算哈希，被篡改即报错；
- 2025 年报披露日 2026-03-31 > PIT 2025-03-30，泄露检查 PASS。

### 2025 预测 vs 实际

| 科目 | 预测 | 实际 | Signed | APE |
|---|---:|---:|---:|---:|
| 营业收入 | 445.58 | 456.45 | −10.87 | 2.38% |
| 净利润 | 42.42 | 44.52 | −2.10 | 4.73% |
| CFO | 59.28 | 53.35 | +5.94 | 11.12% |
| CapEx | −8.58 | −11.14 | +2.56 | 23.0% |
| D&A | 8.56 | 9.34 | −0.78 | 8.32% |
| 期末 CCE | 76.58 | 68.51 | +8.08 | 11.8% |
| 毛利率 | 26.42% | 26.39% | +0.03pp | 0.03pp |

Baseline（2025 = 2024 实际）：收入 407.1、净利润 38.8、CFO 60.5、CapEx −7.8。

**结论**：收入与利润预测优于 Naive，CFO/CapEx/期末现金劣于或接近基线；期末现金误差 11.8%，仍受现金及现金等价物口径与分红/融资假设简化影响。**样本仅 1 年，不作统计准确率结论。**

### Wiki Run A / Run B

- Run A / Run B 需真实 DeepSeek 付费运行；
- **本轮未执行**（未获付费授权），状态 `NOT_RUN`；
- 接口与授权门控已验证：未勾选付费确认 → 403；无密钥 → 409 `API_NOT_CONFIGURED`；
- 不自动启动 Run B，不把旧运行冒充当轮新实验。

### Offline / Live

| 模式 | 行为 |
|---|---|
| Offline | 0 次 DeepSeek 调用（已插桩验证） |
| Live | 新 Run ID、真实 Trace、需显式付费确认；未授权后端拒绝 |

## 2. Mode B — 上传财报与未来预测

| 概念 | 规则 |
|---|---|
| 最新实际报告 | PIT 下最新、可解析、核心字段完整的 filing |
| 当前财年剩余期间 | 若最新为季报，则当年剩余季度为 Current-Year Estimate |
| 三年预测 | 最新实际报告所在财年**之后三个完整财年** |

示例（PIT 2026-12-03，2026 Q3 报告）：

```text
2026 Q3 Actual → 2026 Q4 Estimate → 2027 / 2028 / 2029 Forecast
```

上传模式**不做**历史 Holdout，不生成 Forecast vs Actual，不展示美的固定 Demo 的年份。

### 合法期间校验

- 逐年驱动只允许出现在预测年份（如 2027–2029）；
- 2026 全年驱动 → `INVALID_FORECAST_PERIOD`（API 422）；
- 当年可编辑杠杆为 Q4 驱动：`q4_revenue_growth`、`q4_gross_margin`、`q4_net_margin`、`q4_cfo_margin`。

### 数据完整性

若最新报告缺少建模必需字段：显示补件状态并阻塞，**不**回退旧模型、**不**套用美的假设。

## 3. 数据隔离证据

| 检查 | 结果 |
|---|---|
| Demo 预测不含 2025 年报 | PASS（输入仅 2023/2024） |
| Demo 不受 2026 Q3 影响 | PASS（锚点固定 2024-12-31） |
| 上传模式不复用 Demo 年份 | PASS（2027–2029 vs 2025–2027） |
| 预测快照锁定 | PASS（哈希不同即拒绝覆盖） |
| 评估仅在冻结后读取实际 | PASS（`evaluate()` 校验快照） |
| 缓存/请求带模式 | `GET/POST /api/model/000333?mode=fixed_demo|uploaded` |

## 4. UI

Financial Review 保留两个入口：

- **美的集团固定实验 / Midea Fixed Research Demo** — `2023–2024 Actual → 2025 Forecast → 2025 Actual Evaluation`
- **真实财报上传与未来预测 / Uploaded Financial Analysis** — 最新合法财报 → 当年剩余期间估计 → 未来三年预测

Financial Modelling 页面顶部显示当前模式徽标（`FIXED DEMO (2023–2024 → 2025)` / `UPLOADED MODE (dynamic anchor)`），年份与假设随模式切换。

## 5. 验证结果

V5 验收记录（`docs/acceptance_artifacts/revision_5/acceptance_summary.json`）：

```
pytest tests            → 485 passed / 2 skipped / 1 warning（487 collected）
check_frontend.py       → 0 findings
frontend_runtime_check  → 离线 DOM 运行时测试通过
Edge/CDP 真实浏览器     → V5 未执行（NOT_RUN）
正式模型工作簿          → 16 个 Sheet（含 Fundamental Analysis）
```

当前交付验证状态与未运行项见 `docs/V5_DELIVERY_STATUS.md`。

## 6. 已知限制

1. 2025 评估仅一个样本，不构成统计结论；
2. 期末现金预测误差 11.8%，仍受 CCE 口径与分红/融资假设简化影响；
3. WACC 8.5%、g 2.0%、现金可用性 0.5 为示例假设；
4. NCI 按披露的“总权益 − 归母权益”账面价值扣除，不是市场价值；股数使用 2024 年报股本披露；
5. Mode B 季度锚点的 CapEx/D&A 为估计，其他资产为 `BALANCING_RESIDUAL / MODEL_PLUG`；
6. Wiki A/B 未执行真实运行（`NOT_RUN`）；
7. 未执行任何未经授权的付费 API 调用。
