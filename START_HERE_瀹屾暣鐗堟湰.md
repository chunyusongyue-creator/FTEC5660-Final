# AlphaResearch AI — 完整整合版 / Complete Integrated Release

本 ZIP 已包含 **原始 9 份年报 PDF、research.db、所有 Python 模块、FastAPI 前端、默认英文/中文切换、Wiki、历史记录、隔离运行及测试**。它不是增量补丁，不需要把以前的 9 个或 12 KB 修复包复制进来。

## Windows 从零安装 / First run

1. 把压缩包解压到桌面或其他文件夹，**确保得到一层 `AlphaResearch-AI` 文件夹**，不是 `AlphaResearch-AI/AlphaResearch-AI`。
2. 双击根目录的 **`INSTALL_AND_START_WINDOWS.bat`**。首次运行会生成 `.venv` 并安装包，需要网络；**不要使用原来损坏的 `.venv`**。
3. 终端显示 `MODULE IMPORT OK` 和 `FILINGS: 9` 后，在浏览器打开 **http://127.0.0.1:8000**。保持终端打开；按 `Ctrl+C` 结束服务。
4. 网页默认英文，右上方切换 `English / 中文`。切换只作用于 UI，不会修改财务事实、原始证据或大模型原始回答。
5. Agent 页的 `Reflection Rounds` 可以自由设置正整数，不设业务固定上限。轮数越多，等待时间、费用及资源消耗越大；后台任务可以请求停止（正在进行的模型 API 调用不会立即强制终止）。

### PowerShell 手动启动

在 `AlphaResearch-AI` 目录中执行：

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-app.txt
.\.venv\Scripts\python.exe -c "from src.agentic import finance,store,tools; import app; print('IMPORT OK')"
.\.venv\Scripts\python.exe -m uvicorn app:app --host 127.0.0.1 --port 8000
```

如果你的 Python 是 3.11 或 3.13，请把第一行 `py -3.12` 换成 `py -3`，后面的虚拟环境命令不变。系统也提供 `start_windows.bat` 用于以后免安装启动。

## DeepSeek 真实在线运行

复制 `.env.example` 为 `.env`，把 `DEEPSEEK_API_KEY=...` 设置为你自己的密钥，重新启动本地服务器。API Key **只保存在本地 `.env`，不要上传到公开 GitHub 或截图**。选择 `DeepSeek (live API)` 才会请求模型；`Offline rules demo` 不会假冒 LLM 推理。模型服务、账单和网络状态仍需要自己验证。

## 保存历史与复用 Wiki

- 调查结果及过程日志保存到 `data/processed/agent_runtime.db`；工作区上传文件在 `data/uploads/`，各工作区新建的财务库在 `data/workspaces/`。
- **只有独立核验为 SUPPORTED 且人工批准**的结论可进入 Wiki。重用数值需同一工作区、来源指纹完全相同、且审核日期不晚于调查截止日；相似问题不自动等同于相同数字。
- `Reports & History` 可查看与下载任务及 V1/V2 版本；`Verified Wiki` 可查看与下载审核条目。
- 浏览器使用本地 UUID 区分工作区；它**不是安全的账号登录/认证体系**。本项目仅建议绑定 `127.0.0.1` 在本机使用，不要公开部署或存入他人机密材料。

## 替换旧项目时保护已有的历史资料

**不要在旧项目上直接解压覆盖。** 推荐先把旧 `AlphaResearch-AI` 重命名为 `AlphaResearch-AI-backup`，然后解压这个完整 ZIP 为新的 `AlphaResearch-AI`，创建全新的 `.venv`。

若旧项目尚留有历史记录，需要把下面的文件/目录从备份迁移到**新项目对应路径**（先关闭两个服务器）：

- `data/processed/agent_runtime.db` （如果存在，请先确认它是 SQLite 文件）
- `data/uploads/`、`data/workspaces/` （如果你上传过 PDF 或人工修订过事实）
- `.env` （如保存了 DeepSeek API Key，请不要与他人分享）

**不要覆盖**新包内的 `data/processed/research.db` 或 9 份 `data/raw/*.pdf`。旧项目若仍有 SQLite `-wal`/`-shm` 文件，应确保在服务器完全关闭并完成 checkpoint/备份之后再迁移数据库，避免丢失未写回记录。

## 验证状态 / Known boundaries

- 已验证完整项目的 Python 导入、FastAPI 主要路由与 Agent/Wiki/工作区历史测试。
- 原始数据来自第一位同学的提取成果；并非财务审计后的保证数据。
- 未提供 DeepSeek 密钥，**未执行真实付费模型 API 端到端调用**。
- 可选 LangGraph 由 `requirements-graph.txt` 单独安装；依赖未安装时走 SQLite 持久化有限状态流程。
- 原成员的混合检索实验如果启用 `sentence-transformers`，可能需要额外下载大型模型；初次启动的网页与基本 Agent 不依赖下载 embedding 模型。
- 规则报警不构成舞弊定性或投资建议。
