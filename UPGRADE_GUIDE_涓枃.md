# AlphaResearch AI：公司综合分析与财报错误审查升级（局部替换）

本文件包**只包含需替换/新增的源码**，请基于 `AlphaResearch_AI_Complete_Repaired_Wiki_Bilingual_FastAPI.zip` 解压得到的完整项目使用。不要拿这个局部补丁当作完整独立项目运行。

## 使用方法（Windows）

1. 在 VS Code 的终端按 `Ctrl+C` 停止正在运行的 `uvicorn`。
2. 备份现有 `C:\Users\Lenovo\Desktop\AlphaResearch-AI` 文件夹；尤其保留 `data/processed/agent_runtime.db`、`data/uploads` 和 `.env`。
3. 将本补丁 ZIP **解压到 Windows 桌面**。解压后有 `AlphaResearch-AI` 文件夹，保持里面的 `src/agentic`、`web/static` 等原目录结构。
4. 将这个补丁文件夹的**内部文件与子文件夹**复制/合并到桌面**已有的** `AlphaResearch-AI` 文件夹，选择覆盖同名源码。勿放成 `AlphaResearch-AI/AlphaResearch-AI` 两层。**不要删除原项目中的其它文件**。
5. 在 VS Code 打开原 `AlphaResearch-AI` 文件夹，在终端运行：

```powershell
cd "C:\Users\Lenovo\Desktop\AlphaResearch-AI"
.\.venv\Scripts\python.exe -m pip install -r requirements-app.txt
.\.venv\Scripts\python.exe -c "from src.agentic import company_report,finance,store,tools,workflow; import app; print('IMPORT OK')"
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```

6. 浏览器打开 `http://127.0.0.1:8000`，按 `Ctrl+Shift+R` 强制刷新旧 JavaScript 缓存。到 **Company Investigation** 页面运行一次新调查，在新加入的综合报告区域查看结果并点击 **Download Full Analysis (.md)**。**Reports & History** 中仍可导出 Markdown/CSV/JSON。
7. 测试指令：

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests\test_agentic_system.py tests\test_wiki_i18n_concurrency.py tests\test_comprehensive_company_upgrade.py
```

## 替换/新增文件

| 目标相对路径 | 说明 |
|---|---|
| `app.py` | 完整公司报告下载接口与 CSV/Markdown 导出 |
| `src/agentic/company_report.py` | **新文件**：跨年财务分析、比率、同业比较、财报错误审查与来源索引 |
| `src/agentic/finance.py` | 兼容仅上传文本、尚未补齐金额的更正公告，避免污染完整财报的计算口径 |
| `src/agentic/tools.py` | 新增两个供 Agent 真实调用的白名单工具 |
| `src/agentic/workflow.py` | 无异常也运行完整财务分析；三 Agent 调查、独立复算、反思、Wiki 原逻辑保留 |
| `web/templates/index.html` | 综合报告区及一键下载按钮 |
| `web/static/app.js` | 显示财务年度表、比率、同业及错误候选；带工作区权限的原 PDF 打开 |
| `web/static/i18n.js` | 英语默认、中文 UI 翻译 |
| `web/static/app.css` | 综合分析 UI 样式 |
| `tests/test_comprehensive_company_upgrade.py` | **新文件**：零预警、历史截止日、导出、来源、数据覆盖等自动化测试 |
| `UPGRADE_GUIDE_中文.md` | 本说明文件 |

## 重要能力边界

- **即使一家公司没有触发规则异常，也会生成完整财务分析报告。**
- 报告包含：营收/净利润/经营现金流/资产的多年度趋势、增长率、毛利率/净利率、现金转换、应收、存货、同业比较、跨报告披露版本比对、抽取来源校验、独立核验、未解决问题及原 PDF 页码。
- 数据库目前仅有 **7 个财务字段**。因此**不能**可靠验证资产=负债+所有者权益、完整现金流勾稽等项目；这类检查标记 `NOT_TESTABLE`，绝不会虚构结论。
- `REVIEW_REQUIRED` 是潜在差异/审查线索，**不是已证实财报错误**；也不是造假指控、审计意见或投资建议。
- 旧的 Wiki、反思轮数设置、历史记录、不同工作区隔离以及原始 PDF/SQLite **都不需要删除或重建**。已保存的旧报告仍然保留。旧报告没有新增分析字段；重新运行可生成新结构。
- 在线 DeepSeek 模式仍需要原 `.env` 中的 API Key。未提供 Key 时可用离线模式；离线模式不会伪装成 LLM 决策。
- 真实 DeepSeek 模型、全量新增公告 OCR、完整报表自动识别和外部会计审计**尚未在本补丁中实测或实现**。
