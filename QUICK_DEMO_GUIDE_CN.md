# AlphaResearch AI — 5–10 分钟答辩快速演示

> `data/acceptance/` 与 `data/uploads/` 为本机持久化验收环境，不在 Git；公开复现请使用 `README.md` 的 seed 初始化流程和 `docs/acceptance_artifacts/`。

冻结版本：`fec6eb6`  
启动：`powershell -ExecutionPolicy Bypass -File .\scripts\start_acceptance.ps1`  
地址：`http://127.0.0.1:8020`

> 优先播放已保存的真实运行，避免现场依赖网络；不要把手动加载的历史结果说成现场实时 API。

## 演示顺序（约 8 分钟）

1. **首页 / 中文切换（30 秒）**
   - 展示 11 个导航、DeepSeek configured、公司研究/财务建模入口。

2. **公司研究 + 离线调查（1 分钟）**
   - Company Investigation → Run Midea Offline Demo。
   - 展示 Run `dac20302a510...`、工具轨迹、证据、Reflection、停止原因。
   - 说明：离线 0 LLM 请求。

3. **完整财务分析 / 49 字段（1 分钟）**
   - 打开刚完成的公司报告。
   - 展开“完整历史财务数据”“财务比率分析”“财务勾稽结果”“披露重列与数据来源”。
   - 指出 2023 COGS 273,481,373 → 2024 重列 276,409,404，差额 2,928,031；销售费用反向。
   - 说明缺失显示 NOT_TESTABLE，不用 0。

4. **上传真实财报（1 分钟）**
   - Filing Watchlist & Uploads → 选择 `data/raw/000333_2025_annual.pdf` → Upload & Index。
   - 展示真实 Filing ID `16f95f70...`、SHA-256、原文搜索页码。
   - 强调上传不会自动成为已核验事实。

5. **真实 DeepSeek 调查（2 分钟，现场可选）**
   - 展示已保存的 Baseline Run `24eb48a5...`（10,168 tokens / 3 请求）。
   - 打开工具轨迹、Verifier、Evidence Gate、未解决因果问题。
   - 说明真实付费调用已授权；若现场网络不稳，直接播放历史。

6. **历史 RAG 学习（1 分钟）**
   - 展示 RAG Run `99850b0f...`。
   - 指出 `rag_influenced_plan=true`、2 条 hint、Planner open_questions 的实际调查步骤、额外工具调用。
   - 强调 RAG 只影响计划，`ground_truth_allowed=false`，不进入 supporting evidence。

7. **Wiki 审批与复用（1 分钟）**
   - Verified Wiki 展示 Knowledge `6a82e5a3...`（TEST_ANALYST）。
   - 展示复用 Run `af187271...`：`wiki_reused_claim_count=1`、`reused_fact_ids=[F-3d446...]`、未覆盖问题仍调查。
   - 说明 PIT 2026-12-03 审批晚于 PIT 不能复用；2026-12-07 真实复用。

8. **财务审核与正式模型（1 分钟）**
   - Review Session `fr9af9015...`：TEST_ANALYST、REVIEW_ACCEPTED、数据版本 1、source fingerprint。
   - 正式模型：EV 643,075,410；每股 89.2171；DCF/三表/敏感性。
   - 指出离线调查生成模型被 409 拒绝，门禁有效。

9. **AI 辅助预测（30 秒）**
   - AI 面板展示 3 条 proposal（未自动生效）。
   - 说明 Python 是唯一计算引擎，未批准假设不能进入正式模型。

10. **历史与下载（30 秒）**
   - Reports & History 展示本次所有 Run；下载 Markdown/JSON。
   - 证据台账展示 `LITERAL_MATCHED` 限制。

## 现场实时 vs 已保存

- 实时可做：离线 Demo、修改模型假设重算、上传小文件、打开历史。
- 建议播放：真实 DeepSeek 调查、RAG/Wiki 复用（已保存 Run，避免网络/成本）。
- 明确说：“以下 DeepSeek 结果是本次真实验收已保存的运行，不是现场重新调用。”

## 关键文件

- 操作手册：`DEMO_AND_USER_GUIDE_CN.md`
- 完整验收：`FINAL_BUSINESS_ACCEPTANCE.md`
- RAG/Wiki 对照：`RAG_WIKI_COMPARISON.md`
- 截图：`data/acceptance/screenshots/`
- 导出：`data/acceptance/exports/`
