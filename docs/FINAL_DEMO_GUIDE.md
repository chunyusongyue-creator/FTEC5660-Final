# AlphaResearch AI — 最终演示指南（Demo Release Candidate）

## 1. 启动

```powershell
cd C:\Users\Lenovo\Desktop\AlphaResearch-AI
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

浏览器打开 `http://127.0.0.1:8000/`。

左侧导航：

| 入口 | 用途 | 是否经审核门 |
|---|---|---|
| Financial Overview | 三家可比公司财务总览 | — |
| Company Investigation | 单次异常调查（Planner→Verifier→Reflection） | — |
| Reports & History | 历史运行、导入恢复 | — |
| Verified Wiki / Knowledge Base | 已批准事实与 RAG 提示 | — |
| **Financial Review** | 完整审核闭环（抽取→筛查→调查→补件→审核→建模→报告） | **是** |
| Financial Modelling | 美的三表 + DCF 独立演示 | 否，标注 **Demo / Ungated Preview** |

## 2. 演示脚本（约 8 分钟）

### 场景 A：数据完整（主线）

1. 进入 **Financial Review**，点 **Start Review Session**；
2. Step 1 表格展示 45 科目 × 3 年，每行带页码与来源 chunk；
3. Step 2 展示 5 条问题：2 条 `EXPLAINED_DIFFERENCE`（2023 营业成本重分类，2024 年报 p.125）、3 条 `SUPPORTED_RISK_SIGNAL`；
4. 点 **Investigate Anomalies** → 状态 `AWAITING_FINANCIAL_REVIEW`；
5. 填 Reviewer、勾选两项确认 → **Accept Data & Generate Analysis** → `REVIEW_ACCEPTED`；
6. **Generate Reviewed Model** → `MODEL_GENERATED`，三项校验 PASS；
7. Financial Model Quality 显示四维：`PASS / PASS / PASS / ATTENTION`；
8. **Simulate Valuation Impact**：把 2026 收入增速改为 20% → EV 982.1 → 1,057.3（Δ 75.2），每股 125.99 → 135.7 左右；
9. **Download Review Report** 导出 11 章报告。

### 场景 B：数据缺失 → 补件 → 恢复

（演示时通过缺少 `capex`/`da` 的隔离数据构造）

1. 会话直接进入 `AWAITING_DOCUMENT_SUPPLEMENT`；
2. 页面显示 **Formal modelling is paused** + 缺失清单（字段/年度/分类/受阻公式/建议文件）；
3. 选择补充文件 → **Upload Supplement & Resume** → `AWAITING_FINANCIAL_REVIEW`；
4. 已有调查结果保留，不重跑；
5. 继续审核与建模。

### 场景 C：拒绝补件 → 终止

1. 在暂停页勾选"I understand formal modelling will stop" → **Decline Supplement & Stop**；
2. 状态 `STOPPED_INSUFFICIENT_DATA`；
3. 可导出 **Incomplete Financial Investigation — Modelling Not Performed**；
4. 刷新页面后仍显示终止，模型按钮保持锁定，质量显示 `BLOCKED`。

## 3. 关键界面状态

| 状态 | 页面表现 |
|---|---|
| `SCREENED` | 数据表 + 问题表，模型锁定 |
| `AWAITING_DOCUMENT_SUPPLEMENT` | 补件横幅 + 缺失清单 + 三个按钮 |
| `AWAITING_FINANCIAL_REVIEW` | 审核确认区可用 |
| `REVIEW_ACCEPTED` | 模型生成按钮可用 |
| `MODEL_GENERATED` | 质量评分卡 + 模型摘要 + 报告导出 |
| `STOPPED_INSUFFICIENT_DATA` | 终止横幅，模型锁定，质量 `BLOCKED` |

## 4. 已验证结果（真实执行）

| 项目 | 结果 |
|---|---|
| Python 全量测试 | **264 passed, 2 skipped, 0 failed** |
| 前端静态审计 | 0 findings |
| Node 离线运行时 | 55/55 PASS |
| 真实浏览器（Edge/CDP） | 66/66 PASS, exit 0 |

## 5. 财务结果（美的 000333，Base）

| 项目 | 2026 | 2027 | 2028 |
|---|---:|---:|---:|
| 收入（十亿元） | 511.7 | 573.7 | 643.2 |
| 净利润（十亿元） | 49.9 | 56.0 | 62.7 |
| CFO（十亿元） | 72.29 | 81.05 | 90.86 |
| 现金及现金等价物（十亿元） | 128.31 | 195.36 | 270.52 |

| 情景 | EV（十亿元） | 股权价值（十亿元） | 每股（元） |
|---|---:|---:|---:|
| Bear | 702.77 | 677.91 | 89.23 |
| Base | 990.95（含 0.5 现金可用性调整后 982.1） | — | 125.99 |
| Bull | 1,166.91 | 1,142.05 | 150.33 |

## 6. 仍未解决的模型风险

- 预测仅 2026–2028，终值占 EV 约 84%；
- 分红率默认 0（分红数据未抽取）；
- 现金可用性按 0.5 假设，货币资金与现金及现金等价物差额未分类；
- 未分类负债（2025 约 1,054 亿）名义保持不变，性质未断言；
- 股权桥接未调整少数股东权益；
- WACC 8.5%、永续增长 2.0% 为示例输入，非实时市场数据；
- 结论为 Demonstration Valuation，不是投资建议或目标价。

## 7. 不做什么

- 不支持其他公司三表建模；
- 不做研报分析；
- 不新增 Agent / 估值模型 / 向量数据库；
- 不修改原始 PDF、`research.db`、`agent_runtime.db`、已批准 Wiki 与历史运行。
