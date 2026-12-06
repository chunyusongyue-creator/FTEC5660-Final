# AlphaResearch AI — RAG / Wiki 三阶段真实对照

验收 ID：`ALPHA-BA-20261206`  
冻结版本：`fec6eb6`  
同一工作区：`ac000000-0000-4000-8000-000000000003`  
模型：`deepseek-flash`；PIT 除特别说明外为 2026-12-03。  
本轮为真实业务对照，不是严格单变量因果实验：在线 LLM 有自然波动，第三次之后审批时间还引入了 PIT 边界变化。

## 1. 运行与知识 ID

| 标签 | 名称 | Run ID | PIT |
|---|---|---|---|
| A | ONLINE_BASELINE_NO_KNOWLEDGE | `24eb48a50f2b404594e096585bdb1601` | 2026-12-03 |
| B | ONLINE_RAG_REFERENCE_ONLY | `99850b0fbc494a06886cd412e37664e0` | 2026-12-03 |
| C | ONLINE_APPROVED_WIKI_REUSE（审批前，对照） | `b521ab6aa3d54deaa9215e5b085605b1` | 2026-12-03 |
| D | ONLINE_APPROVED_WIKI_REUSE_PIT_AFTER_APPROVAL | `af18727194a249e4843d4d6597b02b55` | 2026-12-07 |
| E | ONLINE_UPLOADED_PDF_INVESTIGATION | `ddabf85b777c43a09dd1a69e7e7403ab` | 2026-12-03 |

Knowledge ID：`6a82e5a3b42c431a94958d6446f42885`  
来源：Run A，Claim `51cd9ed7a6b2c1a8`，TEST_ANALYST，ACTIVE，valid_as_of 2026-12-03。

## 2. 指标对照

| 指标 | A 无知识 | B 仅历史 RAG | D 已批准 Wiki + RAG | 说明 |
|---|---:|---:|---:|---|
| Wiki 检索数量 | 0 | 0 | 1 | D 命中 Knowledge ID |
| Wiki 完全覆盖 | 0 | 0 | 1 | claim `51cd9ed7...` |
| Wiki 部分覆盖 | 0 | 0 | 0 | — |
| Wiki 实际复用 | 0 | 0 | 1 | `reused_fact_ids=[F-3d446df4c394a0f3]` |
| RAG 检索数量 | 0 | 2 | 2 | B/D 均命中 |
| RAG 唯一线索 | 0 | 2 | 2 | 内容级去重后 |
| RAG 影响规划 | false | **true** | **true** | `rag_influenced_plan=true` |
| API 请求 | 3 | 2 | 2 | 真实 DeepSeek |
| 总 Token | 10,168 | 3,092 | 3,059 | DeepSeek usage |
| 工具调用 | 见报告 | B 增加 get_financial_series / retrieve_evidence / compare_disclosures | 同 B 路径 | RAG 改变了计划 |
| 重复工具 | 0 | 0 | 0 | 动态停止后无重复轮次 |
| 缓存命中 | 0 | 0 | 0 | 每工作区冷启动 |
| 新增证据 | 6 | 6 | 4 | D 复用 Wiki 后减少 |
| 反思轮次 | 1 | 1 | 1 | 1 轮后无新可执行路径 |
| 停止原因 | No scheduled action... | 同 | 同 | 动态停止 |
| 数值核验 | SUPPORTED | SUPPORTED | SUPPORTED | 独立 Verifier |
| 因果核验 | 1 VERIFIED_CAUSAL + 1 PARTIAL | 同 | 同 | 未跳过未覆盖问题 |
| 未解决问题 | 1（c6fc... causal INSUFFICIENT） | 1 | 1 | Wiki 只覆盖 51cd... |
| 报告完整性 | 完整 | 完整 | 完整 | Markdown/JSON 均保存 |

C 对照：审批前第三次运行 `b521...`，Tokens 3,111，Requests 2，Wiki 复用 0。原因是审批发生在 2026-12-06，而 PIT 为 2026-12-03；严格 PIT 不允许复用晚于 PIT 批准的 knowledge。D 将 PIT 设为 2026-12-07 后复用 1，这是真实时间边界，不是绕过。

## 3. RAG 是否真正参与规划

B 的 Planner 输出：
- `rag_influenced=true`
- `rag_hint_ids=["H-886f248a7c4a346e","H-8c74a85c43c60117"]`
- `open_questions` 明确包含 RAG hint 的调查步骤（现金流间接法、应收/存货/应付、跨期重述、COGS 与销售费用重分类、披露调整金额勾稽）。
- 额外执行 `get_financial_series`、`retrieve_evidence`、`compare_disclosures`。

判定：**RAG_RETRIEVED = PASS，RAG_USED_FOR_PLANNING = PASS。**  
B 的 claim `supporting_evidence` 仍全部来自当前原始 filing，RAG 只出现在 `rag_hints_considered`；**RAG_USED_AS_FACT = 未发生**。

## 4. Wiki 是否真正复用

D 的 metadata：
- `wiki_reused_claim_count=1`
- `wiki_reused_claim_ids=["51cd9ed7a6b2c1a8"]`
- `wiki_full_coverage_claim_ids=["51cd9ed7a6b2c1a8"]`
- claim `51cd9ed7...` 的 `reused_from_wiki.source_run = 24eb48a50f2b404594e096585bdb1601`
- `reused_fact_ids=["F-3d446df4c394a0f3"]`

未覆盖 claim `c6fcbfc2...` 仍然执行调查，保持 SUPPORTED / causal INSUFFICIENT；没有因为 Wiki 命中而跳过整家公司分析。

判定：**WIKI_APPROVAL=PASS，WIKI_PERSISTENCE=PASS，WIKI_RETRIEVAL=PASS，WIKI_APPLICABILITY=PASS，WIKI_ACTUAL_REUSE=PASS，WIKI_PARTIAL_COVERAGE=NOT_TESTED（本轮没有部分覆盖样本），WIKI_INVALIDATION=由 pytest 覆盖，未在本轮业务运行中触发。**

## 5. 成本与归因

- B 比 A 少 7,076 tokens（-69.6%），但 B 是第二次运行，工具缓存/动态停止/模型波动均可能影响；不能把全部节省归因于 RAG。
- D 比 B 少 33 tokens（-1.1%），同时 Wiki 复用 1 条并减少 2 条新增证据；这更直接支持“已批准知识减少重复核验”，但仍不是单变量因果实验。
- C 与 D 的差异主要来自 PIT/审批时间，不是 Wiki 内容差异。

## 6. 安全边界

- RAG：`ground_truth_allowed=false`，`numeric_verification_allowed=false`，只进 planning。
- Wiki：必须 TEST_ANALYST 显式审批；来源 Run/Claim/签名/valid_as_of/approved_at 持久化。
- 两者均不能替代独立 verifier；不能绕过正式模型 AI Gate。
- 未进行 DeepSeek 权重训练或参数自更新；self-improving 仅指知识/规划/工具选择层面。
