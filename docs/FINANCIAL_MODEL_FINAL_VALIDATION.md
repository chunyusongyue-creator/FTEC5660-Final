# 最终财务模型验证（FINANCIAL MODEL FINAL VALIDATION）

**版本**：`final-backtested-1` · **公司**：美的集团 000333 · **单位**：人民币千元（Excel 用百万元）

## 1. 最新财报期间

| 项目 | 值 |
|---|---|
| 最新实际期间 | **2026-09-30**（2026 年三季报，年初至报告期末累计） |
| 披露日期 | **2026-10-30** |
| Filing ID | `9c52a6175a6f41e4dec481127e278dfe3dc832901defd0e4ed053a47cc597805` |
| 报表口径 | 合并报表，人民币千元 |
| 研究基准日（PIT） | 2026-12-03 |
| 估值基准日 | **2026-09-30**（最新实际资产负债表日） |
| 预测起点 | **2027 财年** |

该季报通过受控文件导入机制接入（`scripts/import_quarterly_reports.py`），原库先做时间戳备份，导入仅追加 filing 与页级 chunk，不覆盖任何既有记录。

## 2. 动态 Forecast Anchor

`src/finance/anchor.py` 按以下规则选择锚点，不再固定 2025 年末：

1. 取 `published_at <= as_of` 的全部年报/季报；
2. 按 `period_end` 排序取最新；
3. 若该报告无法抽取核心合并字段（收入、成本、净利、总资产、总负债、权益、货币资金、应收、存货、应付、CFO），则退回上一期并在结果中说明 `INSUFFICIENT`；
4. 年报 → 下一年度为预测起点；Q1/Q2/Q3 → 当年度按 `YTD 实际 + 剩余季度估计` 合成，预测从下一年度开始。

当前解析结果：`status=OK, mode=QUARTERLY, quarter=3, remaining_quarters=1`。

### 期间状态

| 期间 | 状态 |
|---|---|
| 2023–2025 FY | ACTUAL |
| 2026 年 1–9 月 | ACTUAL（YTD） |
| 2026 Q4 | ESTIMATED |
| 2026 FY | 9M ACTUAL + Q4 ESTIMATE = **DERIVED** |
| 2027–2028 FY | FORECAST |

## 3. Q4 估计方法（可解释、逐项标注）

`src/finance/quarterly.py`：

```
Q4_metric = (上一年 FY − 上一年 9M) × (本年度 9M / 上一年 9M)
```

- 对 CapEx、D&A（季报不披露）：`Q4 = 上一年全年金额 × (全年收入比例) × (Q4 收入估计 / 全年收入)`，标记 `PREVIOUS_FY_RATIO_TO_REVENUE`；
- 9M 同样未披露的 CapEx/D&A，其 9M 部分按上一年全年 × 本年 9M 收入占比推算，标记 `+YTD_RATIO`；
- 全年流量 = 9M 实际 + Q4 估计（`DERIVED`）；
- 资产负债表以 2026-09-30 实际余额为基础滚动，不再使用 2025 年末。

### 2026 实际结果（2026-09-30，ACTUAL）

| 科目 | 金额（十亿元） |
|---|---:|
| 营业收入 | 367.36 |
| 营业成本 | −273.82 |
| 净利润 | 41.50 |
| 经营活动现金流 | 40.19 |
| 货币资金 | 110.40 |
| 应收账款 | 52.03 |
| 存货 | 56.63 |
| 应付账款 | 92.97 |
| 总资产 | 629.11 |
| 总负债 | 392.71 |
| 所有者权益 | 236.40 |

### 2026 Q4 估计与全年（ESTIMATED / DERIVED）

| 科目 | Q4 估计 | 2026 全年 | 状态 |
|---|---:|---:|---|
| 营业收入 | 94.50 | 461.87 | ESTIMATED / DERIVED |
| 营业成本 | −68.04 | −341.85 | ESTIMATED / DERIVED |
| 净利润 | 6.32 | 47.82 | ESTIMATED / DERIVED |
| 经营活动现金流 | −2.62 | 37.57 | ESTIMATED / DERIVED |
| 资本开支 | −2.31 | −11.27 | ESTIMATED（9M 亦未披露） |
| 折旧摊销 | 1.93 | 9.45 | ESTIMATED（9M 亦未披露） |

## 4. 三表联动

- **利润表**：2027–2028 以 2026 合成年为基数，按增长率、毛利率、费用率、税率驱动；
- **资产负债表**：从 2026-09-30 余额滚动，Q4 的应收/存货/应付按上一年 Q4 季节性估计；
- **现金流量表**：CFO 由净利润 + D&A − ΔNWC 明细复算；CCE 逐期滚动；
- **勾稽**：`balance_sheet_balances=True`（最大残差 0）、`cash_flow_ties=True`（残差 0）、`cfo_reconciles_from_detail=True`。

## 5. 现金、债务、分红、NCI

| 项目 | 处理 | 状态 |
|---|---|---|
| 货币资金 vs 现金及现金等价物 | 分别建模，差额按 2025 年口径保持不变 | ACTUAL + 假设 |
| 现金可用性 | `cash_availability_ratio = 0.5` | **ILLUSTRATIVE**（示例假设） |
| 有息债务 | 短期借款 + 长期借款 + 应付债券 + 租赁负债 | ACTUAL 分类 |
| 经营性应付款 | 不计入有息债务 | ACTUAL 分类 |
| 分红 | 预测期 payout 默认 0 | **ANALYST_ASSUMPTION**（待真实分红政策校准） |
| 少数股东权益 | 未单独从 EV 扣除；每股价值使用合并口径 | **ANALYST_PROXY**（账面近似，未按市场公允价值） |
| 股数 | 6,663,000 千股（演示口径） | 需按最新总股本复核 |

### 股权价值桥接

```
Enterprise Value
− Interest-bearing debt
+ Available cash (monetary funds × cash_availability_ratio)
= Equity value
÷ shares
= Value per share
```

桥接明细在 `valuation` 段逐项输出，含 `source`、`value`、`basis`、`treatment`、`assumption_status`。

## 5b. ???????equity_bridge?

???? `equity_bridge` ?????

| ?? | ?? | ?? |
|---|---|---|
| Enterprise value | ADD | MODEL_OUTPUT |
| ???? | DEDUCT | ACTUAL |
| ????????? ? 0.5? | ADD | ANALYST_ASSUMPTION |
| ?????? | NOT_MODELED | ANALYST_PROXY????????????????? |
| ???????? | NOT_MODELED | NOT_VERIFIED??????? |
| Equity value | RESULT | MODEL_OUTPUT |
| ?? | DIVISOR | NOT_VERIFIED?????? |
| ???? | RESULT | MODEL_OUTPUT |

?????EV 647.62 bn?Equity 635.02 bn??? 83.59 ??Bear 58.18 / Base 83.59 / Bull 99.83??

**?????**?`INVALID_FORECAST_PERIOD` ???? 2026 ????? 2026 ??????????2026 Q4 ?? `q4_revenue_growth` ?????????????

## 6. DCF

- `FCFF = EBIT × (1 − 分年税率) + D&A − CapEx − ΔOperating NWC`
- 分年度有效税率，不使用单一税率；
- WACC 9.0%、永续增长 2.0%：**ILLUSTRATIVE**（示例值，非市场推导）；
- 终值占比约 84%，敏感性表保留 WACC ±1% × g ±0.5%；
- **折现期间与估值基准日一致**：以 2026-09-30 为估值日，2027 起为完整预测年；不把已过去但未披露的 Q4 现金流当作未来现金流。

## 7. 新旧模型差异

| 项目 | 旧模型 | 新模型 |
|---|---|---|
| 历史终点 | 2025-12-31 | **2026-09-30** |
| 预测起点 | 2026 | **2027** |
| 2026 处理 | 全年预测 | **9M 实际 + Q4 估计** |
| 2026 收入 | 511.7 bn（预测） | **461.87 bn（实际+估计）** |
| 2027 收入 | 573.7 bn | **467.4 bn** |
| 2028 收入 | 643.2 bn | **472.9 bn** |
| Base 每股价值 | 125.99 元 | **83.59 元** |

**变化原因**：2026 年 1–9 月实际收入同比仅 +1.2%（367.4 vs 363.1 bn），增长率假设由旧模型隐含的 12% 降至实际水平；同时估值基准日提前至 2026-09-30。这是数据驱动的结果，**没有为维持旧估值而调整任何假设**。

## 8. 财务简化假设（全部显式标注）

1. **2026-12-31 其他资产为恒等式反解**：`other_assets = 总负债 + 权益 − 货币资金 − 应收 − 存货`，标记 **BALANCING RESIDUAL / MODEL PLUG**，并在 `quality_flags` 中提示 `BALANCING_RESIDUAL`（severity=ATTENTION）。**不宣称模型无 Plug。**
2. CapEx/D&A 的 Q4 与 9M 均为估计，标记 `CAPEX_DA_ESTIMATED`。
3. 2026 年末现金及现金等价物由估计的 Q4 现金流滚动，标记 `CASH_END_ESTIMATED`。
4. 未分类负债、其他经营性负债按历史比率保持不变。
5. 分红率 0%、现金可用性 0.5、WACC 9.0%、永续增长 2.0% 均为示例假设。
6. NCI 未按市场公允价值处理，仅作账面近似。

## 9. 数据验证结果

| 检查 | 结果 |
|---|---|
| 最新季度来源真实（官方 PDF、SHA-256） | PASS |
| 单位（人民币千元）与合并口径 | PASS |
| 披露日期 PIT 过滤 | PASS |
| 9M 累计与单季不混用 | PASS（取累计列，已核验列顺序） |
| 2026 FY = 9M + Q4 | PASS（逐项加总一致） |
| 2027–2028 继承新基数 | PASS |
| 三表勾稽 | PASS（残差 0） |
| CFO 明细复算 | PASS |
| 估值日与折现期一致 | PASS |
| Plug 显式披露 | PASS（`BALANCING_RESIDUAL`） |

## 10. 已知限制

- 季报不披露 CapEx、D&A、CFF、期初期末现金，均需估计；
- 2026 年 9M 的其他资产无法独立验证，只能恒等式反解；
- 股数为演示口径，需按最新总股本复核；
- WACC 与永续增长为示例值，不是市场推导；
- 本模型为演示估值，不构成投资建议。
