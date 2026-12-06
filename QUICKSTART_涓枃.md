# AlphaResearch AI 中文快速启动（全量数据包）

## 一、交付内容

解压后得到 `AlphaResearch-AI` 文件夹，其中已经包含第一位同学原有的 9 份 PDF、SQLite 数据库、126 条财务事实、5,868 个检索文本块。重点新增第二位同学的 Planner / Investigator / Verifier + DeepSeek 动态工具调用 + 用户可自定义轮数的反思 + 审核后长期记忆 + 人工否决重审；第三位同学的 FastAPI 页面、可追溯证据台账、图表和导出。

**离线模式是真实 Python/SQL 计算与核验，不是 DeepSeek。** 想让大模型自己选择工具，必须提供自己的 DeepSeek API Key，并切换到 DeepSeek 模式。

## 二、Windows 安装（建议 Python 3.11 或 3.12）

在项目目录打开 PowerShell，依次执行：

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements-app.txt
python -m pip install -r requirements-graph.txt
python -m uvicorn app:app --host 127.0.0.1 --port 8000
```

其中 `requirements-graph.txt` 是推荐的 LangGraph 依赖。如果没装成功，仍然可以使用有限状态 + SQLite 模式。正常安装需有网络环境。

浏览器打开：**http://127.0.0.1:8000**；API 自动文档：**http://127.0.0.1:8000/docs**。

不配置 Key 时请选 **离线规则演示**，也能体验自选轮数的反思及来源复算。

## 三、开启真正的 DeepSeek

复制 `.env.example`，重命名为 `.env`，编辑：

```
DEEPSEEK_API_KEY=你自己的API密钥
DEEPSEEK_MODEL=deepseek-flash
DEEPSEEK_BASE_URL=https://api.deepseek.com
```

保存、重启 FastAPI，并在页面的“执行模式”选 DeepSeek。**不要把 Key 发给其他同学或上传 GitHub。** DeepSeek 调用可能收费；本次交付尚未在没有你 Key 的情况下测试实际线上请求。

## 四、推荐展示顺序（Demo）

1. 选美的集团、2025 年、截至 2026-12-03，查看营收/现金流与同业仪表盘。
2. 在“多 Agent 调查”自由设定反思轮数（例如 **5 轮**），先以离线模式启动完整任务；切换 DeepSeek 后可展示真实模型调用。
3. 打开“证据台账”，检查源文件、数字、单位和 PDF 页码，可直接点击回原文。
4. 展示每一轮的 Planner→Investigator→Verifier→Reflection 结果、工具日志和独立复算。
5. 在“报告与重审”输入具体质疑，点击“否决并重审”，保留 V1，生成 V2，对比差异。人工确认通过后，只存储调查方法，不跨公司复用财务事实。
6. 演示 What-if 阈值模拟（不修改原始数据）。如有真正更正公告，可上传、搜索页码、人工登记财务事实，再对比披露版本。
7. 运行以下测试与评测，解释 30% 节省时间尚待验证：

```powershell
python -m pytest -q tests/test_agentic_system.py
python evaluation/run_benchmarks.py
```

## 五、原则和未完成项

这是一套**可运行、可复现的课程研究原型**，而非可直接商用的金融系统。不能保证课程满分，也不能把财务异常判定为舞弊。原 PDF 源网址、真实更正公告、完整抽取人工核对、真实 DeepSeek 计费实验、30 例独立人工标注及 A–F 组公平消融实验仍需团队实证补齐。系统目前只应在本机使用，公网部署需加鉴权、队列、限流、恶意文件防护。
