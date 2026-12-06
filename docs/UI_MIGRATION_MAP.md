# UI 迁移映射与验收说明（UI Migration Map）

**基线**：`9e45e11` → 本轮重构后提交
**原则**：不删除任何业务页面与后端能力；只重组导航与入口，Home 提供两条业务流程。

## 1. 导航重组

| 原位置（10 个平级） | 新位置 |
|---|---|
| Financial Overview | 侧栏隐藏；Home →「公司概览」；仍可直达 `#tab-overview` |
| Multi-Agent Investigation | **业务 A 主入口**：侧栏「公司研究」 |
| Financial Review | 高级工具「财务审核」；业务 B 的「审核数据」跳转 |
| Financial Modelling | **业务 B 主入口**：侧栏「财务建模」 |
| Evidence Ledger | 高级工具 |
| Reports & History | 高级工具；Home「继续历史任务」 |
| Verified Wiki | 高级工具；Home「已审核知识 Wiki」 |
| Knowledge Base | 高级工具；Home「知识库」 |
| Filing Watchlist | 高级工具；Home「公告监测」 |
| Experiments | 侧栏隐藏；Home「研究实验（开发）」 |

新增 `Home` 页面（`#tab-home`），含两张业务卡片与一个高级工具区。

## 2. 功能 → 位置映射（节选）

| 功能 | DOM / 入口 | JS | API | 新位置 |
|---|---|---|---|---|
| 开始审核会话 | `#review-start` | `review.js::wire` | `POST /api/review/sessions` | 财务审核页（标题已恢复可见） |
| 启动调查 | `#start-investigate` | `app.js` | `POST /api/investigations/start` | 公司研究页 |
| 取消调查 | `#cancel-investigate` | `app.js` | `POST /api/runs/{id}/cancel` | 公司研究页 |
| 报告 / V1-V2 | `#run-history`、`#report-detail` | `app.js` | `GET /api/reports/*` | 高级工具 → 报告与历史 |
| 证据台账 | `#tab-evidence` | `app.js` | `GET /api/evidence/*` | 高级工具 |
| Wiki 审批 / 撤销 | `#tab-wiki` | `app.js` | `POST /api/wiki/*` | 高级工具 |
| 知识库 / RAG | `#tab-knowledge` | `app.js` | `GET /api/memory/*` | 高级工具 |
| 三表 / DCF | `#model-*` | `model.js` | `GET|POST /api/model/000333` | 业务 B |
| AI 假设 | `#ai-panel` | `ai-assist.js` | `/ai-proposals`、`/ai-investigate`、`/ai-decide`、`/ai-model` | 业务 B |
| 上传 / 外部来源 | `#review-upload-form`、`#external-*` | `modes.js` | `/api/filings/upload`、`/api/external/*` | 公司研究 → 上传财报分析 |
| 两模式切换 | `#review-mode-tabs` | `modes.js` | — | 公司研究页 |
| 首页入口 | `#tab-home [data-goto]` | `home.js` | — | Home |

## 3. 未删除的能力

Planner / Investigator / Verifier / Reflection、多轮与工具调用、Claim Reject → V2、Evidence Ledger、Verified Wiki 审批/撤销、Facts/Procedures/Episodes/RAG、Workspace 隔离与 Run 恢复、PIT、抽取/筛查/人工修正/补件、Python 三表与 DCF、传统与 AI 假设、固定 Demo 与上传模式、冻结快照与 Excel —— 全部保留，仅入口位置变化。

## 4. 已知限制

1. 三表模型仅支持美的 000333；其他公司在 UI 中应显示 BLOCKED，不得宣称通用。
2. AI 付费调查需显式授权；本轮未执行真实 DeepSeek 调用，AI 结果状态为 NOT_RUN。
3. 浏览器端到端验收需在本机执行（沙箱内 Edge 无法启动）。
4. 实验页仍为方案展示，未实现 Single-Agent 对照实验，已从主导航移除以免误读为已完成结果。

## 5. 业务闭环实现（本轮）

### 业务 A — 公司研究

`#research-steps` 提供五步轨道（选择数据 / 异常筛查 / Agent 调查 / 人工审核 / 报告与 Wiki），
每步通过既有 `.nav-item[data-tab]` 进入对应工作台，不需要用户在导航中猜测。

`#review-start` 的标题区已恢复可见，因此「开始审核流程」不再被隐藏。

### 业务 B — 财务建模

模型页顶部 `#dataset-bar`（`web/static/workflow.js`）：

| 控件 | 行为 | API |
|---|---|---|
| 数据集下拉 | 列出示例与全部审核会话（公司、期间、版本、状态） | `GET /api/review/datasets` |
| 加载数据集 | 有 `model_payload` 时直接渲染该会话的模型 | `GET /api/review/sessions/{id}` |
| 生成已审核模型 | 仅 MODEL_READY 时可用 | `POST /api/review/sessions/{id}/model` |
| 上传财报 | 跳转财务审核页并定位上传表单 | 复用 `POST /api/filings/upload` |

`MODEL_READY` 判定：`status in (REVIEW_ACCEPTED, MODEL_GENERATED)`、`decision_at` 存在、
`completeness.blocking_count == 0`；其余返回 `blocked_reason` 而不是可用状态。

### 闭环证据（自动测试）

`tests/test_workflow_datasets.py`：

1. 审核前 `model_ready=false`，人工接受后为 `true`；
2. 生成的模型 `review.session_id / data_version / snapshot_manifest_hash / source_fingerprint`
   与审核会话完全一致；
3. 被阻塞的会话无法生成模型；
4. 数据集不跨 workspace 泄漏；
5. 审核会话生成的模型与固定示例的 PIT、预测年份不同，证明没有静默回退到 Demo。
