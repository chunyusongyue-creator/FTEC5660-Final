# 交付验证状态（V5.2 当前版本；保留 V5/V5.1 历史）

- 日期：2026-12-21（Asia/Shanghai）
- 当前版本：**V5.2**
- 正式模型版本：`three-statement-dcf-5`
- 仓库：`chunyusongyue-creator/FTEC5660-Final`，`main` 分支
- 固定 Demo：PIT **2025-03-30**，历史 **2023–2024**，预测 **2025–2027**；
  Base 每股估值约 **111.1542 CNY**；历史派息率约 **68.9205%**；
  审核后基本面分析 **10 类、88 项指标**

本文件分别记录 V5.2 当前验收和 V5、V5.1 历史记录。历史数字不作为 V5.2 当前结果。
V5.2 特定验收产物是本地验收证据，不随本仓库公开分发；Git 中公开的 7 个正式产物仍是
V5 revision_5，不能把它们当作 V5.2 的 BYD 输出。公开复现入口、数据来源和新公司条件见
[`README.md`](../README.md)、[`README_CN.md`](../README_CN.md)、
[`DATA_MANIFEST.md`](../DATA_MANIFEST.md) 和
[`V5_REPRODUCTION_GUIDE.md`](V5_REPRODUCTION_GUIDE.md)。

## 1. V5.2 当前验收（2026-12-21）

V5.2 最终本地验收在待发布业务源码上完成；随后的文档修订不改代码或测试结果。除明确
标为历史的项目外，本节数字属于 V5.2。

### 1.1 自动测试

- `python -m pytest -q tests`：**531 passed / 5 skipped / 1 warning / 0 failed**。
- 5 个 skip 是此前记录的 3 个工作簿未生成检查与 2 个可选 semantic-stack 参数化；
  1 个 warning 是 Starlette/httpx 弃用提示。
- V5 的 485/2/1 和 V5.1 的 506/5/1 只作为历史记录保留（见第 3 节）。

### 1.2 真实 BYD 002594 Production 全链

- 通过真实上传接口导入 BYD 2023、2024、2025 三份官方年报，建立独立 workspace；
  PIT 为 2026-03-31，历史 2023–2025，预测 2026–2028。
- 审核数据：**225 行**，即 3 个年度 × 当前 **75 个报表字段**；7 个非阻塞问题、
  2 条用户确认的 `MANUAL_ENTRY`（2023/2024 `bonds_payable`=0）、0 blocking、
  完整性 `COMPLETE`、data version 3。
- **225 行、75 字段、Fixed Demo 49 项、BYD 300 项是不同计数**：
  75 是字段数；49 和 300 是独立复算检查数，不是字段数。
- 真实 Agent：3 次请求、4,430 tokens、9 次工具调用，得到 1 个 supported claim；
  因果解释仍为 `INSUFFICIENT`，未保存到 Verified Wiki。
- 真实 AI 预测：1 次请求，输入 3,335 + 输出 3,174 = 6,509 tokens，生成 18 条
  proposal；最终 **5 条批准 / 13 条拒绝**。总计 **10,939 tokens**。
- V5.2 验收中的财务审核接受和 AI proposal 决定通过现有正式接口执行，记录为
  **Agent-Assisted Approval**，不是真实人工审批。只有 `APPROVED + VERIFIED`
  proposal 进入 AI-Assisted 模型。

### 1.3 Traditional、AI-Assisted 与独立复算

- Traditional 三表 checks 通过；AI-Assisted 的 historical 与 Traditional 一致，
  manual 来源保留，comparison 状态为 `OK`。
- 两者 DCF 均不可用，原因是真实的负 terminal FCFF：
  Traditional `-37,500,257.894917`，AI-Assisted `-34,912,059.363057`；
  没有伪造每股估值。
- V5.2 的 8 个 BYD 正式导出（Traditional/AI-Assisted × JSON、英文 Markdown、
  中文 Markdown、Excel）已在本地核验哈希；未覆盖公开的 V5 正式产物。
- 独立复算：**BYD 300/300**、**Fixed Demo 49/49**，均 0 failed。
- Fixed Demo 仍为 **111.1542 CNY**；payload SHA-256 为
  `c409d4c49b3ed0599ae86a273d32e04a0faa2a6e8b63038ed66ca91086442460`。

### 1.4 Production Replay

- 上传模式 BYD Replay 归档含 18 条 proposal；无 Key 进程可读取归档和副本，
  provider 状态为 `API_NOT_CONFIGURED`。
- Live 批准 5 条；保守重验后只重新批准 2 条 tax_rate 副本，3 条 live 已批准的
  revenue_growth 副本因既有 `EVIDENCE_CONTRADICTORY_REUSE` 被拒。
- 该差异不能写成完全一致复现，也不能为恢复批准而绕过门禁或直接改库。

### 1.5 浏览器验收

- 当前代码 Fixed Demo 定向真实浏览器验收：**11/11 PASS**。
- BYD 有真实 Edge 定向证据，覆盖审核状态、Agent claim/Evidence Ledger、
  AI proposal 审批状态、Traditional/AI-Assisted comparison、DCF 不可用（中英文）。
- 既有全量 `ui_browser_smoke.mjs` 仍超时未通过，未计为通过；不能用定向验收冒充
  全量浏览器烟测通过。

### 1.6 V5.2 边界

- 真实公司完整业务验收只覆盖 BYD 002594；第四家真实公司尚未真实验收。
  `TESTCO` 是重标 Midea 数据的契约测试，不是真实公司验收。
- 未知报告单位会安全阻断；目前没有专门的人工确认单位 UI。
- 尚无完整生产身份认证/RBAC；workspace 是逻辑隔离标识，不是认证边界。
- PIT 只约束项目可见的文件、事实和审批记录，不能排除 LLM 训练数据中已经包含的
  未来信息。

## 2. 公开产物、启动与独立复现

- 公开的 7 个正式产物仍是 V5 revision_5，位于
  [`acceptance_artifacts/revision_5/formal_exports/`](acceptance_artifacts/revision_5/formal_exports/)；
  其机器可读记录是
  [`acceptance_summary.json`](acceptance_artifacts/revision_5/acceptance_summary.json)。
- 示例 seed 和公开启动命令见 README；离线启动不需要 API Key。原始 11 份财报 PDF
  不随 Git 分发，按 [`DATA_MANIFEST.md`](../DATA_MANIFEST.md) 的官方链接用
  `python scripts/download_source_pdfs.py` 下载并校验 SHA-256。
- V5.2 的本地验收产物（BYD 导出、复算、Replay、审批账本、截图等）不在 Git 中；
  公开报告只引用计数、哈希和结论，不引用私人路径、原始响应或运行数据。
- 新公司/Production 上传的公司标识已无内置公司白名单，但这不等于所有公司、PDF
  版式或扫描件均可成功运行。新公司至少需要满足：文本型 PDF、合法元数据与 PIT 可见
  年报、可唯一识别的金额单位、75 字段中的必需字段和来源、债务/费用分项、可解析或
  人工确认的股本、完整性 `COMPLETE`、有名称的 reviewer 接受，以及默认 AI-review
  gate 所需的已完成 DeepSeek 调查和已核验 claim（Agent 代行时标记
  **Agent-Assisted Approval**）。详细条件和界面顺序见 README/README_CN 与复现指南。
- V5.2 的 Real Agent/AI 和 AI 辅助预测会产生费用，必须由使用者自行配置 Key 并明确
  确认；离线测试和 Offline Replay 不需要 API Key。

## 3. 历史记录（不得当作 V5.2 当前结果）

| 版本 | 历史测试 | 历史真实 API/浏览器 | 历史结果与限制 |
|---|---|---|---|
| **V5**（2026-12-19/20） | **485 passed / 2 skipped / 1 warning** | V5 验收阶段真实 Live API 未运行；浏览器 `NOT_RUN` | 7 个 V5 正式产物；独立复算 49/49；公开 V5 交付 |
| **V5.1**（2026-12-20） | **506 passed / 5 skipped / 1 warning** | 一次真实 fixed-demo API E2E，5,634 tokens；浏览器烟测未通过 | 15 proposal（10 验证/5 拒绝），Agent-Assisted Review（历史标签，明确非人工）批准 2/拒绝 13；AI-Assisted 109.9812 vs Traditional 111.1542；49/49；原生 Replay 15 条，archive_complete=false 仅因 `ORIGINAL_SNAPSHOT_HASH_NOT_ARCHIVED` |
| **V5.2**（2026-12-21） | **531 passed / 5 skipped / 1 warning** | 真实 BYD Agent + AI，10,939 tokens；Fixed Demo 11/11、BYD Edge；全量浏览器烟测超时 | 225 行、75 字段、8 个本地 BYD 导出、BYD 300/300、Fixed Demo 49/49、Replay 保守重验 5→2；当前结果 |

- V5 验收记录中的 485/2/1、旧文档中的 “49-field” 和旧截图都是 V5 历史记录；
  V5.2 当前抽取器为 **75** 个字段，不能把 49 当成 V5.2 字段数。
- 历史数值（如旧模型版本的 109.8867、125.99 CNY/股）不能被当作 V5/V5.2 当前结果。
- V5.1 原生 Replay 的 `archive_complete=false` 仅由旧的
  `ORIGINAL_SNAPSHOT_HASH_NOT_ARCHIVED` 造成；它不代表 V5.2 上传模式归档一定不完整。
- V5.2 的当前限制和未验证项见第 4 节；历史记录没有被本次文档修订覆盖或改写。

## 4. 已知限制与未完成验证

1. Replay 重验采用保守交集，V5.2 Live 批准 5 条而 Replay 只重新批准 2 条；
   不得宣称完全一致复现。
2. 未知单位安全阻断，目前没有专门的“确认单位”UI。
3. 全量浏览器烟测超时未通过；当前只有 Fixed Demo 11/11 和 BYD 真实 Edge 定向证据。
4. 尚无完整生产身份认证/RBAC；workspace 不是认证边界。
5. PIT 不能完全排除 LLM 预训练数据中的未来信息。
6. BYD V5.2 因真实负 terminal FCFF 导致 DCF 不可用。
7. 第四家真实公司尚未完整验收，第四家公司不能被描述为已通过。
8. 证据最高等级为 `LITERAL_MATCHED`；`HUMAN_VERIFIED` 尚未逐条映射。
9. 仓库暂无开源许可证；技术可 clone/修改不等于法律授权再分发。

## 5. 相关公开文档

- [`README.md`](../README.md) / [`README_CN.md`](../README_CN.md)：当前版本说明、启动、
  新公司条件、限制和测试。
- [`DATA_MANIFEST.md`](../DATA_MANIFEST.md)：种子、11 份官方财报的链接/哈希和接口。
- [`V5_REPRODUCTION_GUIDE.md`](V5_REPRODUCTION_GUIDE.md)：独立复现步骤（保留 V5 历史
  流程，包含 V5.2 新公司/Replay 说明）。
- [`acceptance_artifacts/revision_5/README.md`](acceptance_artifacts/revision_5/README.md)：
  V5 历史验收与正式产物。
