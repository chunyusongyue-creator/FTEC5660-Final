# AlphaResearch AI — FTEC5660 最终交付（中文说明）

本仓库是 FTEC5660 课程项目最终版本：证据驱动的 A 股财报研究、财报异常调查、
多 Agent 独立核验、人工审核、历史 RAG / 已审核 Wiki，以及确定性的三表预测与 DCF。

> 这是课程/研究原型，不是商业审计、舞弊认定、投资建议或自动交易系统。
> 筛选预警只是待核查线索，不是已证实财报错误。

## 快速启动（不需要 API Key）

Windows PowerShell：

```powershell
git clone https://github.com/chunyusongyue-creator/FTEC5660-Final.git FTEC5660-Final
cd FTEC5660-Final
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-app.txt
python scripts/init_demo_data.py
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

打开 `http://127.0.0.1:8000`。

macOS/Linux 把激活命令换成 `source .venv/bin/activate`。

`scripts/init_demo_data.py` 会从 `data/seed/research.db.gz` 还原只读演示数据库；
不会还原任何历史运行、Wiki、RAG 或 API Key。

## 配置自己的 DeepSeek Key（可选，会产生费用）

```powershell
Copy-Item .env.example .env
# 编辑 .env，填写自己的 DEEPSEEK_API_KEY
```

离线 Demo 完全不调用 API。在线调查和 AI 辅助预测假设会调用 DeepSeek，可能产生费用。
密钥只在服务端读取，不写入浏览器、日志或 Git。

## 真实数据

- 仓库提交了压缩演示数据库：`data/seed/research.db.gz`（11 个 filing、126 个 fact、
  5,939 个 chunk，无历史运行）。
- 年报 PDF 不随 Git 分发；`DATA_MANIFEST.md` 列出文件名、披露日期、SHA-256 和官方
  披露渠道。需要 PDF 链接或上传测试时，把文件放到 `data/raw/`。
- 固定预测快照：`data/seed/midea_2025_forecast.json`。

## 主要页面

- **Home**：项目入口与状态。
- **Company Investigation / Company Research**：离线/在线调查、报告、工具轨迹、证据。
- **Financial Modelling**：固定/上传模型、可编辑假设、DCF、情景、敏感性、AI 建议。
- **Human-Governed Financial Review**：抽取、筛查、调查、人工审核、正式模型门禁。
- **Evidence Ledger**：来源、页码、金额、证据等级、PDF 链接。
- **Reports & History**：历史 Run、版本、JSON/CSV/Markdown 下载。
- **Verified Wiki**：人工批准的复用知识。
- **Knowledge Base**：事实、流程、经验、健康、RAG、检索追踪。
- **Filing Watchlist & Uploads**：PDF 上传/索引、人工更正登记。

## 12 个 UI 复现实验

完整实验矩阵、状态和真实 Run ID 见英文 [README.md](README.md) 第 10 节；摘要：

1. 内置离线 Demo — PASS
2. 固定历史预测 — PASS（含 2025 事后评价工作簿）
3. 真实 PDF 上传 + 离线调查 — PARTIAL（调查/审核 PASS；正式模型被 AI 门禁正确 409）
4. DeepSeek 无知识基线 — PASS
5. 历史 RAG 参考 — PASS（实际影响 Planner）
6. Wiki 批准与复用 — PASS（在线 API 审批 + UI Approve 分别验证）
7. 上传 PDF + DeepSeek — PASS
8. 人工审核 + 正式模型 — PASS
9. 可编辑假设/DCF/情景 — PASS
10. AI 辅助预测建议 — PARTIAL（生成 3 条建议，审批/重算未执行）
11. 季度补充/更正 — LIMITATION（无真实更正公告；季度 CFF/FX partial）
12. 历史/证据/Wiki/刷新 — PASS

## 真实验收结果

- 后端 pytest：427 passed / 5 skipped / 1 warning
- 前端 runtime：63/63
- HTTP checks：6/6
- 真实 Edge：111/111，0 JS / 0 意外 API / 0 网络失败
- 独立财务复算：65 PASS / 0 FAIL
- 真实 DeepSeek：5 次在线调查、12 请求、29,556 tokens；另有 1 次 AI 建议调用，token 未暴露

已保存结果和截图在 `docs/acceptance_artifacts/`；详细报告见
[FINAL_BUSINESS_ACCEPTANCE.md](FINAL_BUSINESS_ACCEPTANCE.md) 和
[FINAL_BUSINESS_ACCEPTANCE.json](FINAL_BUSINESS_ACCEPTANCE.json)。


## Excel 工作簿（已提交）

- `docs/financial_workbooks/AlphaResearch_Midea_Financial_Backtest.xlsx`
  SHA-256 `B158C643F6209DED389FE96B35D235142A910246F41D7B4D84BB10A1710FF8D6`
- `docs/financial_workbooks/AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx`
  SHA-256 `44F49D170CFAF35D59666E981F65F63A508F7592DD9A9E7E87E5FEE0AE4F105E`
  包含固定模型 `two-mode-demo-2`、PIT 2025-03-30、股本 7,655,955,883、每股 109.8867 CNY。

从种子数据库重新生成（不调用 DeepSeek）：

```powershell
$env:PYTHONPATH=(Get-Location).Path
.venv\Scripts\python.exe scripts\build_backtest_payload.py
.venv\Scripts\python.exe scripts\build_demo_eval_payload.py
python scripts\write_workbook.py --payload .ui-temp\backtest_payload.json --out outputs\AlphaResearch_Midea_Financial_Backtest.xlsx
python scripts\write_workbook.py --payload .ui-temp\demo_eval_payload.json --out outputs\AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx
```

## 重要限制

- 证据最高 `LITERAL_MATCHED`，没有行列级/bbox 定位；`HUMAN_VERIFIED` 尚未逐条映射。
- 季度 CFF/FX 缺失时模型标记 `ATTENTION_PARTIAL_Q4_CASH_FLOWS`，`other_assets`
  是显式 balancing residual。
- Wiki 只能在 PIT 不早于审批时间时复用。
- AI proposal 存在全局表而非 workspace 隔离；部分 AI token 不可见。
- 不支持任意上市公司/任意扫描 PDF；不进行 DeepSeek 权重训练。
- 仓库暂无开源许可证；技术可 clone 不等于法律授权再分发。

## 详细中文文档

- [DEMO_AND_USER_GUIDE_CN.md](DEMO_AND_USER_GUIDE_CN.md) — 完整网页操作手册（10 个教程）
- [QUICK_DEMO_GUIDE_CN.md](QUICK_DEMO_GUIDE_CN.md) — 5–10 分钟答辩演示
- [RAG_WIKI_COMPARISON.md](RAG_WIKI_COMPARISON.md) — RAG/Wiki 三阶段对照
- [DATA_MANIFEST.md](DATA_MANIFEST.md) — 数据与 PDF 获取方式
- [FINAL_BUSINESS_ACCEPTANCE.md](FINAL_BUSINESS_ACCEPTANCE.md) — 真实业务验收

## 测试

不需要 API Key：

```powershell
python -m pytest -q tests
python scripts/check_frontend.py
node scripts/test_http_expectations.mjs
node scripts/frontend_runtime_check.mjs
node scripts/ui_browser_smoke.mjs
```

真实 DeepSeek 业务验收会产生费用，默认不要求老师执行。
