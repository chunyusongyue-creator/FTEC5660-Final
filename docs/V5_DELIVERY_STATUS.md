# V5 交付状态（V5 Delivery Status）

- 日期：2026-12-20（Asia/Shanghai）
- GitHub 仓库：`chunyusongyue-creator/FTEC5660-Final`，`main` 分支
- 当前模型：`three-statement-dcf-5`
- 固定 Demo：PIT **2025-03-30**，历史 **2023–2024**，预测 **2025–2027**
- 固定 Demo Base 每股估值约 **111.1542 CNY**；历史派息率约 **68.9205%**；
  审核后基本面分析为 **10 类、88 项指标**
- 公开仓库是 **V5 交付快照**；其公开提交是交付基线，不构成项目最初的开发历史。

本文件只记录当前 V5 交付的验证结果和未完成项。项目架构、功能、安装、启动、数据来源、
金融模型口径和复现步骤以 [`README.md`](../README.md)、[`README_CN.md`](../README_CN.md)、
[`DATA_MANIFEST.md`](../DATA_MANIFEST.md) 和
[`V5_REPRODUCTION_GUIDE.md`](V5_REPRODUCTION_GUIDE.md) 为准；机器可读验收记录见
[`acceptance_artifacts/revision_5/acceptance_summary.json`](acceptance_artifacts/revision_5/acceptance_summary.json)。

## 1. 当前交付内容

- 业务源码、测试、前端、启动脚本和运行配置；
- 只读演示研究数据库种子与当前 V5 固定 Demo 快照；
- 7 个 V5 正式产物：固定预测快照、Forecast vs Actual 工作簿、Financial Backtest
  工作簿、正式模型 JSON / Markdown / Excel 和独立基本面分析 JSON；
- 历史真实 AI 运行的 Offline Replay 归档及其明确限制；
- 技术架构、数据清单、正式验收记录和完整复现指南。

原始财报 PDF 不随仓库分发。`DATA_MANIFEST.md` 记录官方下载渠道和 SHA-256，可通过
`python scripts/download_source_pdfs.py` 获取并校验。

## 2. 已完成的验证

| 检查 | 结果 |
|---|---|
| Python 全量离线测试 | **485 passed / 2 skipped / 1 warning**（487 collected） |
| 前端静态审计 | **0 findings** |
| 离线 DOM 运行时测试 | 通过 |
| 独立金融复算（已提交 V5 导出） | **49 passed / 0 failed / 0 skipped** |
| 7 个正式产物 SHA-256 | 与 `acceptance_summary.json` 全部一致 |
| 固定 Demo 关键口径 | PIT、模型版本、历史/预测年份、Base 每股估值和基本面指标数均与正式导出及验收记录一致 |
| 付费 API | 本交付未调用 |
| 真实浏览器验收 | 当前交付记录为 `NOT_RUN` |

全量测试中的 2 个 skip 是可选环境依赖相关的测试。正式产物的文件名、大小和 SHA-256
记录在 [`README.md`](../README.md) 第 11.3 节和 `acceptance_summary.json` 中。

## 3. 未完成验证与已知限制

- 真实 DeepSeek Live API 实验会产生费用，当前交付未执行；使用者需使用自己的 Key
  并明确确认付费调用。
- 当前交付未重新执行真实浏览器验收、真实 PDF 上传/补件/人工审核，及新的在线
  RAG/Wiki/AI 对照实验。
- 原始 PDF 缺失时，涉及上传和部分 PDF 数据的测试可能失败或跳过；这属于环境数据缺失，
  不应通过修改测试绕过。
- PIT 仅约束项目可见的文件、事实和审批记录，不能排除大模型训练数据中可能存在的未来
  信息；RAG/Wiki 对比不是严格因果实验。
- 证据等级最高为 `LITERAL_MATCHED`，尚未逐条达到 `HUMAN_VERIFIED`；季度 CFF/FX
  缺失时模型会标记部分季度现金流，`other_assets` 是显式 balancing residual。
- Offline Replay 归档不完整：缺少原始模型回答、提示词、token 用量和原始快照哈希；
  它是历史归档回放，不是新的 Live API 运行。
- WACC、永续增长、现金可用性比例和市场倍数输入是示例或使用者输入；项目不内置实时
  市场参数数据。财报未披露货币资金与现金及现金等价物差额的构成；未分类负债保持名义
  金额不变，少数股东权益按披露账面价值近似，而非市场公允价值。
- 重新生成的工作簿可能因运行环境或文件元数据与正式产物字节不同；正式结果以
  `docs/acceptance_artifacts/revision_5/formal_exports/` 为准，不能用新生成文件覆盖。
- 仓库暂无开源许可证；技术可 clone 不等于法律授权再分发。

## 4. 复现入口

1. 按 [`README.md`](../README.md) 或 [`README_CN.md`](../README_CN.md) 安装并启动。
2. 运行 `python scripts/init_demo_data.py` 初始化演示数据库和固定 Demo 快照。
3. 按 [`V5_REPRODUCTION_GUIDE.md`](V5_REPRODUCTION_GUIDE.md) 完成固定 Demo、独立
   复算、实验、验证和汇报数据生成。
4. 用 [`DATA_MANIFEST.md`](../DATA_MANIFEST.md) 核对种子、数据来源及正式产物哈希。
