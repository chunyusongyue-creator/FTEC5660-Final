# 历史回测报告（FINANCIAL BACKTEST REPORT）

**标签**：BACKTEST / RESEARCH EVALUATION · **公司**：美的集团 000333
**交付物**：`outputs/AlphaResearch_Midea_Financial_Backtest.xlsx`（10 个工作表）
**模型版本**：`final-backtested-1`

## 1. 历史数据划分

按时间先后切分，**不随机划分**：

| 回测 | 预测时点（origin） | 可用输入 | 目标（仅用于评价） |
|---|---|---|---|
| Annual 2024 | 2024-03-28（2023 年报披露后） | 2023 FY | 2024 FY |
| Annual 2025 | 2025-03-29（2024 年报披露后） | 2023–2024 FY | 2025 FY |
| Q3 2024 | — | 无 2024 Q3 报告 | **NOT_TESTABLE** |
| Q3 2025 | 2025-10-30（2025 三季报披露后） | 2025 9M、2024 FY | 2025 FY |

每年报与季报均按 `published_at <= origin` 过滤，目标年度报告只在预测冻结后读取。

## 2. 预测公式（确定性规则，非机器学习）

- **模型法**：若有两年历史，`Forecast = 最新值 × (1 + 最近一期增长率)`，增长率截断在 ±35%；
- 若只有一年历史（2024 回测），按 `SIMPLE_RULE_HOLD_LEVEL`（保持水平）；
- **Naive 基线**：`Forecast = 上一期实际值`；
- 毛利率：直接沿用最新观测毛利率。

这些规则在预测时冻结，评价期不参与任何参数估计。

## 3. 实际结果（年度回测）

### Annual 2024（仅 1 年历史，标记不可评估）

| 指标 | 预测 | 实际 | APE |
|---|---:|---:|---:|
| 营业收入 | 372.0 bn | 407.1 bn | 8.6% |
| 净利润 | 33.7 bn | 38.8 bn | 12.9% |
| CFO | 57.9 bn | 60.5 bn | 4.3% |
| CapEx | −6.3 bn | −7.8 bn | 19.5% |
| 期末现金 | 59.9 bn | 55.1 bn | 8.7% |
| 毛利率 | 26.3% | 26.3% | 0.07pp |

该组等价于 Naive（上年值），仅作参照，**不构成模型评估**。

### Annual 2025（可评估）

| 指标 | 模型预测 | 实际 | APE | Naive 基线 | 基线 APE |
|---|---:|---:|---:|---:|---:|
| 营业收入 | 445.6 bn | 456.5 bn | **2.4%** | 407.1 bn | 10.8% |
| 净利润 | 44.5 bn | 44.5 bn | **0.02%** | 38.8 bn | 12.9% |
| CFO | 63.2 bn | 53.3 bn | 18.5% | 60.5 bn | 13.4% |
| CapEx | −9.6 bn | −11.1 bn | 14.0% | −7.8 bn | 29.6% |
| 期末现金 | 68.5 bn | 68.5 bn | 0.0% | 55.1 bn | 19.5% |
| 毛利率 | 26.4% | 26.4% | 0.03pp | 26.3% | 0.11pp |

**样本内结论（仅描述）**：模型在收入、净利润、现金和毛利率上优于 Naive，在 CFO 上弱于 Naive。

## 4. 季度回测

| 目标 | 状态 | 原因 |
|---|---|---|
| Q3 2024 → 2024 FY | NOT_TESTABLE | 研究库无 2024 Q3 报告 |
| Q3 2025 → 2025 FY | NOT_TESTABLE | 缺少 2024 Q3 报告，无法计算上一年 Q4 单季基数 |

**未伪造任何季度数据。** 若要启用 Q3 回测，需再导入 2024 Q3 官方报告。

## 5. 误差指标定义

```
Signed Error   = Forecast − Actual
Absolute Error = |Signed Error|
APE            = |Forecast − Actual| / |Actual|      （Actual = 0 时为 N/A）
毛利率误差      = 百分点差（pp）
```

## 6. PIT / 泄露检查

`PIT_Audit` 表逐项记录：

- 预测时点、输入 filing 及其披露日；
- 目标 filing 及其披露日；
- `Used as Input?`、`Leakage Check`、`Result`。

结果：**PASS** —— 目标年报未出现在任何输入列表。

## 7. 样本量与结论限制

- 年度回测有效样本：**1 组**（2025）；2024 组仅 1 年历史，不可评估；
- 季度回测：**0 组可评估**；
- 因此 **INSUFFICIENT SAMPLE FOR STATISTICAL CONCLUSION**：不得据此宣称"模型准确率 95%"或普遍优于基线；
- 未进行任何基于回测结果的调参，因此不存在"用同一历史年度既调参又评估"的过拟合问题。

## 8. Excel 结构

| Sheet | 内容 |
|---|---|
| README | 方法、口径、PIT 规则、限制、数据 SHA-256 |
| Data_Sources | 每个输入/评价数据的来源、期间、filing、披露日 |
| Annual_Backtest | 年度滚动回测（Forecast/Actual/Error/APE/Leakage） |
| Q3_Backtest | 季度回测（NOT_TESTABLE 及原因） |
| Baseline_Comparison | 模型 vs Naive，逐指标误差差 |
| Error_Summary | 按指标汇总 MAE、APE、基线 MAE、样本不足声明 |
| PIT_Audit | 输入/目标 filing 与泄露检查 |
| Assumptions | 冻结的模型参数与来源 |
| Forward_Forecast | 最新前瞻预测快照（2026 9M+Q4、2027–2028、EV/每股） |
| Validation | 各项校验与最终状态 |

## 9. 复算

`src/finance/backtest.py` 中 `_row()` 独立计算 Signed/Absolute/APE；`tests/test_financial_anchor.py` 对 2025 组逐项复算并与模型输出比对，全部通过。
