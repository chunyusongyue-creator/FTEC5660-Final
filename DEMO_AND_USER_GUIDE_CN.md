# AlphaResearch AI — 网页操作与演示手册（中文）

> 重要：本手册中的 `data/acceptance/`、`data/uploads/` 是本地持久化演示环境，**不在 Git 仓库中**；公开仓库提供的是 `data/seed/` 种子和 `docs/acceptance_artifacts/` 脱敏证据。普通用户请按 `README.md` 的安装步骤创建自己的新运行。

适用版本：`fec6eb6`  
验收 ID：`ALPHA-BA-20261206`  
本手册基于 2026-12-06 真实 Edge 操作编写；所有按钮、页面、Run ID、截图均来自本次实际运行。

---

## 0. 如何启动本次持久化验收环境

在项目根目录 PowerShell 运行：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start_acceptance.ps1
```

它会：
1. 用 `data/acceptance/agent_runtime.db` 启动验收服务 `http://127.0.0.1:8020`；
2. 用专用 Edge profile `data/acceptance/edge-profile-9340` 打开页面；
3. 保留本次所有 Run、Wiki、RAG、上传文件、导出和截图。

验收工作区：
- 离线/Demo/模型：`ac000000-0000-4000-8000-000000000001`
- 上传 PDF：`ac000000-0000-4000-8000-000000000002`
- 在线 RAG/Wiki：`ac000000-0000-4000-8000-000000000003`

> 工作区由浏览器 localStorage 的 `alpha-workspace-v1` 决定。专用 Edge profile 已设置好；用普通浏览器打开会进入另一个工作区，看不到本次验收记录。

**切回原有正常工作区**：关闭这个专用 Edge 窗口，按平时方式启动项目（例如 `start_windows.bat` 或原 uvicorn 命令），使用普通浏览器；原生产库 `data/processed/agent_runtime.db` 未被本次验收修改。

**停止验收服务**：关闭启动脚本打开的 PowerShell/Edge，或在任务管理器结束监听 8020 的 python 进程。

验收数据库/文件：
- 运行库：`data/acceptance/agent_runtime.db`
- 上传：`data/uploads/`（验收 workspace 目录和 `final/`）
- 导出：`data/acceptance/exports/`
- 截图：`data/acceptance/screenshots/`
- 服务日志：`data/acceptance/server_info.log`
- 机器可读结果：`data/acceptance/state.json`

---

## 1. 首页与语言

1. 打开 `http://127.0.0.1:8020/`。
2. 默认是 Home；左侧导航 11 项。
3. 右上角语言下拉可切换 `English / 中文`。
4. 顶部 `DeepSeek configured` 表示真实 API Key 已配置（不会显示 Key 本身）。

截图：`data/acceptance/screenshots/A_home.png`

---

## 2. 教程一：内置离线 Demo

1. 左侧点击 **Company Investigation**。
2. 在 Demo 区域点击 **Run Midea Offline Demo**。
3. 等待状态变成 `PENDING_HUMAN_REVIEW`（通常 1 轮内自然停止）。
4. 打开 **Reports & History**，点最新一条运行查看报告。
5. 可下载 Markdown / JSON。

本次真实 Run：
- `dac20302a5104848a6fd2a641e8a6e05`（固定 Demo，2 轮预算）
- `d13ceb46cf574b919cec071e0f6862d7`（000333 / 2025 / PIT 2026-12-03 / 5 轮预算）

离线模式 `api_requests=0`、`api_tokens=0`，不是 LLM 调用。

截图：`A_demo_report.png`、`A_offline_report.png`

---

## 3. 教程二：固定历史预测与 2025 实际评价

1. 左侧点击 **Financial Modelling**。
2. 确认顶部模式为固定 Demo（`FIXED DEMO`）。
3. 查看历史区间：2023–2024；预测：2025–2027；PIT：2025-03-30。
4. 查看三表、DCF、Base/Bull/Bear、敏感性。
5. 下载 JSON/Markdown 按钮在模型页底部。
6. 若需 2025 实际评价，使用已交付的 `docs/financial_workbooks/AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx`。

本次固定模型导出：
- `data/acceptance/exports/A_fixed_demo_model.json`
- `data/acceptance/exports/A_fixed_demo_model_export.json`
- 固定 Demo 每股价值 `109.8867`；历史 `[2023,2024]`，预测 `[2025,2026,2027]`。

---

## 4. 教程三：上传真实财报

1. 左侧点击 **Filing Watchlist & Uploads**（公告监测/上传）。
2. 页面下方 **Upload a Filing / Correction PDF**。
3. 点击文件选择框，选择：
   - `data/raw/000333_2023_annual.pdf`
   - `data/raw/000333_2024_annual.pdf`
   - `data/raw/000333_2025_annual.pdf`
4. 每次填写：
   - Report Year：2023 / 2024 / 2025
   - Publication Date：2024-03-28 / 2025-03-29 / 2026-03-31
   - Filing Type：Annual Report
5. 点击 **Upload & Index PDF**。
6. 上传完成后 `Uploaded Filing ID` 会填入真实 SHA-256 filing id。
7. 用 **Search PDF Text** 输入 `营业收入`，点击 **Find Pages**，确认能从本次上传文件检索原文。

本次真实上传：
- 2023：`22f4915d91ada74a37eab8d074aef4c15420f3b1a8b5f5bd5777c00f97d58b86`
- 2024：`b17a9b9b84bca1d2a4e4a3cadc5dd5ba5c85e3f1fd2d758acd3315b5b040ecd9`
- 2025：`16f95f70527db59dcf2736f276a9479cf7ee917e5f71e4f6cbbe83acbad9f4b6`

上传只建立文本索引，不会自动把数值变成已核验事实。

截图：`B_uploaded.png`

---

## 5. 教程四：上传文件驱动的调查与人工审核

1. 左侧 **Human-Governed Financial Review**（财务审核）。
2. 点击 **Start Review Session**。
3. 等待状态 `SCREENED`。
4. 点击 **Investigate Anomalies**（离线模式不需要勾选付费）。
5. 等待 `AWAITING_FINANCIAL_REVIEW`。
6. 在 Reviewer 填 `TEST_ANALYST`。
7. 勾选“已查看问题及证据”和“接受未解决事项”。
8. 点击 **Accept Data & Generate Analysis**，状态变 `REVIEW_ACCEPTED`。
9. 点击下方 **Generate Formal Model**。
   - 离线调查会被 AI Gate 拒绝（409 AI_REVIEW_MISMATCH），这是正确安全行为。
   - 如需正式模型，使用真实 DeepSeek 调查生成的 Review Session（见教程四/七）。

本次上传离线：
- Review session `frc61a9b7a0afc41f1`
- 调查 Run `c066199130164da2ac19f30ffe978fb9`
- `REVIEW_ACCEPTED`；正式模型被 409 拒绝（预期）。

截图：`B_review.png`

---

## 6. 教程五：历史 RAG 学习与参考

### 第一步：运行第一次在线调查
1. 在 **Company Investigation** 选择 000333、2025、PIT 2026-12-03、DeepSeek、轮数 3。
2. 点击 **Start Investigation**，等待 `PENDING_HUMAN_REVIEW`。
3. 本次 Run：`24eb48a50f2b404594e096585bdb1601`（10,168 tokens / 3 请求）。

### 第二步：不要批准 Wiki
第一次结束后，**不要**在 Reports 里点击 Approve。这样 Wiki 仍为空。

### 第三步：查看历史报告和知识库
1. **Reports & History** 打开该 Run。
2. **Knowledge** 页面查看 Historical RAG / transparency。
3. 本次 RAG 视图：3 条 hint、2 个不同 summary，`ground_truth_allowed=false`、`numeric_verification_allowed=false`。

### 第四步：确认历史线索已保存
在 Knowledge 的 Historical RAG 区域可看到来源 Run ID，例如 `24eb48...`。

### 第五步：保持相同条件再次调查
公司/财年/PIT/模式/轮数完全相同，再点 **Start Investigation**。
本次 Run：`99850b0fbc494a06886cd412e37664e0`（3,092 tokens / 2 请求）。

### 第六步：查看历史 RAG 检索结果
报告 metadata / Knowledge 页面：
- `rag_hints_retrieved=2`
- `rag_hint_ids_used=[H-886f248a7c4a346e, H-8c74a85c43c60117]`
- `rag_influenced_plan=true`

### 第七步：确认 RAG 改变计划
打开该 Run 的 Agent/Planner 区域，`open_questions` 中会出现：
- RAG hint 要求解析间接法现金流；
- 检查应收/存货/应付；
- 检查比较期是否重述；
- 检查 COGS 与销售费用重分类；
- 勾稽披露调整金额。

Planner 还额外执行 `get_financial_series`、`retrieve_evidence`、`compare_disclosures`。

### 第八步：查看重新获取的证据和独立核验
同一 Run 的 Evidence Ledger / Verifier：RAG 只出现在 `rag_hints_considered`，`supporting_evidence` 仍来自当前原始 filing。

### 第九步：判断没有把 RAG 当事实
- RAG 视图 `ground_truth_allowed=false`
- `numeric_verification_allowed=false`
- RAG 没有进入 supporting evidence
- 数值仍由独立 Verifier 重算

### 第十步：历史对比
Reports 里打开 `24eb...` 和 `9985...`，对比 metadata：tokens、RAG 数量、工具、证据、停止原因。

截图：`C_ONLINE_BASELINE_NO_KNOWLEDGE.png`、`C_ONLINE_RAG_REFERENCE_ONLY.png`

---

## 7. 教程六：Wiki 人工批准与知识复用

1. 打开 Reports，加载第一次 Run `24eb48a50f2b404594e096585bdb1601`。
2. 找到 claim `51cd9ed7a6b2c1a8`（EXPLAINED_DIFFERENCE / VERIFIED_CAUSAL / 3 条证据）。
3. 查看 Evidence Ledger 中的原始 filing、页码、金额。
4. 在 Reviewer 输入框填写 `TEST_ANALYST`（隔离验收环境）。
5. 点击该 claim 的 **Approve** 按钮。
6. 到 **Verified Wiki** 刷新，确认出现 Knowledge ID `6a82e5a3b42c431a94958d6446f42885`。
7. 刷新页面/重启验收服务，Wiki 仍存在。
8. 使用相同工作区，公司 000333 / 2025 / PIT **2026-12-07**（必须晚于审批时间）/ DeepSeek / 3 轮，再次调查。
9. 本次 Run：`af18727194a249e4843d4d6597b02b55`。
10. 报告 metadata 显示：
    - `wiki_reused_claim_count=1`
    - `wiki_reused_claim_ids=[51cd9ed7a6b2c1a8]`
    - `wiki_full_coverage_claim_ids=[51cd9ed7a6b2c1a8]`
    - claim 的 `reused_fact_ids=[F-3d446df4c394a0f3]`
    - `reused_from_wiki.source_run=24eb48...`
11. 未覆盖 claim `c6fcbfc2...` 仍继续调查，因果仍 INSUFFICIENT。
12. 对比三次在线运行 Token/工具/证据：见 `RAG_WIKI_COMPARISON.md`。

**重要 PIT 说明**：原始 PIT 2026-12-03 下，审批时间 2026-12-06 晚于 PIT，严格规则不允许复用。这是真实限制；复用验证使用 2026-12-07，不是绕过。

截图：`E_wiki_reuse_after_approval.png`

---

## 8. 教程七：真实 DeepSeek 在线调查

1. Company Investigation。
2. 选择 000333 / 2025 / PIT 2026-12-03。
3. Execution Mode 选 `DeepSeek (live API)`。
4. 输入轮数 3。
5. 点击 **Start Investigation**。
6. 等待 `PENDING_HUMAN_REVIEW`。
7. 查看工具轨迹、Reflection、Verifier、证据、Token。

本次真实 Run：
- 基线 `24eb48a50f2b404594e096585bdb1601`
- RAG `99850b0fbc494a06886cd412e37664e0`
- 上传 PDF `ddabf85b777c43a09dd1a69e7e7403ab`

真实付费调用已由用户授权；共 5 次在线调查、12 请求、29,556 tokens（AI 假设调用另计，token 未暴露）。

---

## 9. 教程八：财务审核与正式模型

使用真实 DeepSeek 上传调查：
1. 在 **Human-Governed Financial Review**，Start Review Session 时如果系统支持从 Run 创建，选择/传入上传 Run `ddabf85b777c43a09dd1a69e7e7403ab`。
2. 本次直接通过真实 API 创建了 Review Session `fr9af9015be73a4fd1`，状态 `SCREENED`。
3. Reviewer 填 `TEST_ANALYST`，勾选确认，Accept。
4. 状态 `REVIEW_ACCEPTED`，数据版本 1，source fingerprint `4f1aa8c3...`。
5. 点击 Generate Formal Model。
6. 模型 PASS：EV 643,075,410.02；Equity 677,795,012.16；每股 89.2171。
7. 导出：`data/acceptance/exports/B_uploaded_formal_model.json`。

若使用离线调查，Generate Formal Model 会被 409 拒绝，这是正确门禁，不要绕过。

---

## 10. 教程九：财务建模、AI 辅助预测

1. **Financial Modelling**。
2. 修改收入增长率、毛利率、费用率、CapEx、税率、WACC、永续增长率。
3. 点击 **Recalculate**；数字由后端 Python 重算。
4. 切换 Base/Bull/Bear。
5. 查看 DCF、FCFF、终值、EV、股权价值、净债务、每股。
6. 下载 JSON / Markdown。
7. AI 辅助：打开 AI 面板，勾选付费确认，点击 AI 调查按钮。
8. 本次真实 AI 生成 3 条 proposal（`da_ratio` 等），仅为建议；未自动生效。
9. 在隔离验收环境可批准 proposal 后再 Recalculate；本次仅验证提案生成，未批准。
10. AI 调用 token 当前界面未显示，报告中标记 UNKNOWN。

截图：`A_model.png`、`G_ai_assumptions.png`

---

## 11. 教程十：季度补充文件与公告更正

1. **Filing Watchlist & Uploads** 上传真实 Q3 PDF：
   - `data/uploads/final/midea_2025_q3.pdf`
   - `data/uploads/final/midea_2026_q3.pdf`
2. Filing Type 选择 Correction 或 Annual（按实际用途）。
3. 上传后用 **Search PDF Text** 查页码。
4. 在 **Manually Attested Correction Data** 填 source_id、财年、指标、金额、单位，勾选人工确认，保存。
5. 查看 Review Session 数据版本是否增加；原报告/模型保留。
6. 季度模型会显示 `ATTENTION_PARTIAL_Q4_CASH_FLOWS`（美的季度报告无 Q4 CFF/FX），`other_assets` 标记 balancing residual。
7. 不要把季度组合模型当作完整年度核验通过。

本次未上传新的 Q3 文件（数据库已有真实 Q3 filing）；未伪造公告。

---

## 12. 直接查看已保存结果（无需再花 Token）

| 名称 | Run / Session ID | 查看位置 |
|---|---|---|
| Demo 离线 | `dac20302a5104848a6fd2a641e8a6e05` | Reports & History |
| Demo 离线 5 轮预算 | `d13ceb46cf574b919cec071e0f6862d7` | Reports & History |
| 上传离线调查 | `c066199130164da2ac19f30ffe978fb9` | Reports & History / Review `frc61a9b7a0afc41f1` |
| 在线基线 | `24eb48a50f2b404594e096585bdb1601` | Reports & History |
| 在线 RAG | `99850b0fbc494a06886cd412e37664e0` | Reports & History |
| Wiki 审批前 | `b521ab6aa3d54deaa9215e5b085605b1` | Reports & History |
| Wiki 审批后复用 | `af18727194a249e4843d4d6597b02b55` | Reports & History |
| 上传 + DeepSeek | `ddabf85b777c43a09dd1a69e7e7403ab` | Reports & History |
| 正式模型 | session `fr9af9015be73a4fd1` | Review / 导出 |
| Wiki Knowledge | `6a82e5a3b42c431a94958d6446f42885` | Verified Wiki |

截图目录：`data/acceptance/screenshots/`  
导出目录：`data/acceptance/exports/`

---

## 13. 常见问题

**Q：为什么 Wiki 在 2026-12-03 PIT 没有复用？**  
A：审批时间 2026-12-06 晚于 PIT，严格 PIT 不允许。用 2026-12-07 重新运行即可复用。

**Q：为什么离线调查只有 1 轮？**  
A：动态提前停止；没有新可执行调查路径时不再消耗预算。

**Q：为什么季度模型显示 ATTENTION？**  
A：季度报告没有可解析的 Q4 CFF/FX，`other_assets` 是显式 balancing residual，不是完整年度报表。

**Q：证据 6/6 是不是全部财务核验通过？**  
A：不是。6/6 是 digit-literal match；最高等级 `LITERAL_MATCHED`，不是 CONTEXT/HUMAN 核验。
