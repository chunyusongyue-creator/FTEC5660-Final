# AlphaResearch AI — Agent Memory & Evidence Architecture

This document explains why the system is built the way it is. It is written to be
defensible in a technical interview, so it separates **what is implemented and
measured** from **what is deliberately not claimed**.

Everything below runs on Python 3.12 + SQLite + FastAPI on Windows, with no
external vector database, no graph database and no GPU.

---

## 1. Why three memory types?

A financial investigation produces three genuinely different kinds of knowledge,
and conflating them is what makes "agent memory" unsafe:

| Layer | Question it answers | Trust rule | Reusable? |
|---|---|---|---|
| **Fact memory** | "What is Midea's FY2023 cost of sales, per which filing?" | Source-bound, independently verified, human-approved | Yes, only while approved **and** point-in-time eligible |
| **Procedural memory** | "What is a reliable way to investigate a cross-report difference?" | Method, not fact; promoted after review | Yes, to reorder/annotate the plan — never to assert a number |
| **Episodic memory** | "What happened last time, and what failed?" | Narrative summary, always a candidate | Only after human review; even then it creates a *candidate* method |

If all three live in one table, a model-generated sentence such as "the difference
was probably a restatement" can be retrieved as though it were a verified number.
Separating the layers makes that impossible by construction: only
`memory_facts.knowledge_status = 'APPROVED'` is ever returned as reusable
knowledge, and procedural/episodic entries can only influence *ordering* and
*annotation* of the deterministic plan.

## 2. Why SQLite instead of a vector database?

* **Auditability.** Every claim must be traceable to `filing_id`, SHA-256, page and
  publication date. Relational rows make that a join, not a metadata blob.
* **Point-in-time correctness.** The critical filter is `published_at <= as_of`,
  which is a SQL predicate. Vector stores make it an afterthought.
* **Deterministic tests.** The whole suite runs offline in ~2 minutes on Windows.
* **Cost and footprint.** No embedding service, no 2 GB model download, no
  network dependency; the shipped app requirements deliberately exclude the heavy
  ML stack.
* **Chinese text still works.** SQLite 3.49 with the FTS5 `trigram` tokenizer
  segments Chinese without a dictionary (`营业成本`, `经重列` both match). The
  tokenizer is probed at startup; when FTS5 is unavailable the keyword path is
  used and the degradation is reported in every retrieval result
  (`fts.available = false`).

A vector index can be layered on later behind the same `retrieve()` contract;
nothing above the retrieval stage assumes lexical matching.

## 3. How hybrid retrieval works

`src/agentic/retrieval.py` implements four stages. The ordering is the safety
property: model involvement comes *after* deterministic filtering, never before.

**Stage A — structured filtering (Python/SQL only).**
Workspace, company, fiscal year, metric, accounting scope, knowledge status, and
the point-in-time predicate `latest_source_published_at <= as_of_date`. A model
cannot widen these; they are not parameters the planner controls.

**Stage B — candidate retrieval.**
Exact structured match (metric/company/year) + keyword and bilingual-alias overlap
+ FTS5 BM25 (`trigram`). Aliases live in `memory.METRIC_ALIASES` and are
deliberately *not* allowed to merge different accounting concepts:
`NON_EQUIVALENT_METRICS` blocks a `营业成本` query from returning a revenue fact,
and `resolve_metric()` returns `None` when a query matches two metrics, which
disables alias-based boosting instead of guessing.

**Stage C — optional semantic matching.**
At most **one** model call, and only when the deterministic top two scores are
within 15% of each other (`stage_c_ambiguous`). It answers MATCH / NOT_MATCH /
UNCERTAIN about relevance and may filter candidates. It cannot approve a fact,
cannot widen filters and cannot bypass stage D.

**Stage D — safe reuse (deterministic).**
`eligibility()` runs a fixed checklist: `APPROVED`, not superseded, has sources,
has publication dates, PIT-eligible at the cutoff, company/fiscal-year/metric/
scope match. Only then is a fact listed in `reusable`.

Every retrieval call can be recorded in `knowledge_reuse_trace` with the query,
retrieved ids, ranking reasons, whether a model was called and which facts were
actually reused.

## 4. How evidence provenance prevents false reuse

Three independent mechanisms:

1. **Evidence Registry** (`evidence_registry`) — every number the verifier accepts
   is stored with `filing_sha256`, `source_id`, `page`, `unit`,
   `accounting_scope`, normalised value and a verification status
   (`LINKED_LITERAL_MATCH` only when the raw integer actually appears in the
   cited chunk).
2. **Gate 2 (claim verification)** — before a claim becomes a finding, Python
   re-opens the original filing, compares the SHA-256, checks the page is
   locatable, checks `raw_value × unit_factor == value_cny`, requires a
   deterministic recalculation and a contrary-evidence search, and rejects
   anything published after the cutoff. The LLM never authorises its own claim.
3. **Source fingerprint binding** — an approved fact is bound to the fingerprint of
   every filing visible at approval time. A new filing changes the fingerprint and
   `suspend_stale_wiki` suspends the entry, so a stale number cannot be replayed.

## 5. How temporal versioning handles restatements

A restatement is normal accounting, not an error, so the system stores versions
instead of overwriting:

* `accounting_basis` distinguishes `as-reported` from `restated-comparative`.
* `source_publication_dates` and `latest_source_published_at` gate reuse by date.
* `knowledge_status` moves `APPROVED → CONTESTED` when a new disclosure reports a
  materially different value for the same company/metric/year/basis
  (`memory.detect_conflicts`), and `CONTESTED → SUPERSEDED` once a human approves
  the replacement (`memory.supersede_fact`, which writes a
  `SUPERSEDED_BY` relation).
* Nothing is deleted: the old version, its sources and its approval event stay in
  the audit trail.

The Midea regression case is the reference implementation: FY2023 cost of sales is
273,481,373 thousand in the 2023 annual report and 276,409,404 thousand in the 2024
annual report's restated comparative. The engine finds the policy-change note,
matches the disclosed `2,928,031` thousand reclassification from 销售费用 to
营业成本, and reconciles it exactly (residual 0) before returning
`EXPLAINED_DIFFERENCE`. If the disclosed amount had not matched, the honest
outcome would be `UNRESOLVED_DISCLOSURE_CONFLICT`, not an invented explanation.

## 6. How human approval controls memory promotion

The state machine is closed and enforced in Python:

```
CANDIDATE ──mark_verified(gate_passed=True)──▶ VERIFIED_PENDING_APPROVAL
      │                                              │
      └──────────────revoke──────────────────────────┤
                                                     ▼
                                   approve_fact(approved_by=<human>) ──▶ APPROVED
APPROVED ──detect_conflicts──▶ CONTESTED ──approve──▶ APPROVED
APPROVED/CONTESTED ──supersede_fact──▶ SUPERSEDED
any non-terminal ──revoke_fact──▶ REVOKED
```

Guarantees:

* `approve_fact` rejects `agent`, `llm`, `model`, `system` and empty approvers.
* Illegal transitions raise; there is no path back into `APPROVED` from
  `SUPERSEDED`/`REVOKED`.
* Transitions are **single-statement compare-and-set**
  (`UPDATE … WHERE knowledge_status = <observed>`), so two concurrent approvals
  cannot both win. A test spawns four threads and asserts exactly one success.
* Episodes are created as `CANDIDATE`; promoting an episode requires a human
  review first and still produces a `CANDIDATE` procedure.

## 7. How procedural memory supports self-improvement

The Planner is deterministic first, which makes "learning" measurable rather than
rhetorical:

1. `retrieval.procedures_for_investigation` selects **approved** procedures whose
   `applicable_scenarios` match the current candidates.
2. Their `recommended_tools` reorder the scheduled task queue. Tasks are never
   removed, priorities are never ignored, and no status is changed.
3. Usage counters increment only from an observed run outcome
   (`record_procedure_use(success = recommended tools were used AND no claim
   remained unresolved)`) — never from model self-report.
4. Approved episodic memory is passed to the Planner as context
   (`InvestigationPlan.episodic_memory`) and recorded in the plan for audit.

Seeded procedures start as `CANDIDATE`, so by default the Planner behaves exactly
as before approval. That is why the procedural change is visible in tests and in
Experiment C rather than being an unobservable "maybe it helped".

## 8. How effectiveness is measured

`evaluation/run_memory_experiments.py` produces the machine-readable result
`evaluation/memory_experiment_results.json`. That generated JSON is not committed in
V5; regenerate it locally with `python evaluation/run_memory_experiments.py`. The
tables below record the historical offline run from this machine (Python 3.12.10,
SQLite 3.49.1, offline mode, zero paid model calls):

**Experiment A — retrieval ablations** (6 facts, 7 queries, fixture-derived labels)

| Mode | Precision | Recall@3 | MRR | Incorrect reuse | Median latency |
|---|---|---|---|---|---|
| keyword only | 0.762 | 1.00 | 1.00 | 0.00 | 3.57 ms |
| exact + keyword + BM25 (trigram) | 0.762 | 1.00 | 1.00 | 0.00 | 8.04 ms |
| hybrid + semantic hook (no model) | 0.762 | 1.00 | 1.00 | 0.00 | 6.93 ms |

**Honest reading:** the corpus is small and unambiguous, so the ablation is *not
discriminative*; BM25 and the semantic hook add latency without changing ranks.
Semantic reranking quality is **Not Measured** (no embedding stack, no paid call).

**Experiment B — knowledge reuse** (same task, isolated workspaces)

| | Rounds | Tool calls | Reused claims | Latency | Citation completeness |
|---|---|---|---|---|---|
| without memory | 2 | 7 | 0 | 3,598 ms | 1.00 |
| with verified memory | 0 | 0 | 2 | 384 ms | 1.00 |

Δ = 7 tool calls, 2 rounds and ~3.2 s saved on an identical, source-matched task.
Token-cost difference is **Not Measured** (offline mode makes no model call).

**Experiment C — procedural memory**

Without an approved procedure the Planner's memory tool order is empty; after
approval it is `investigate_restatement → retrieve_evidence → compare_disclosures`
and the plan's task order changes accordingly (`tool_order_changed = true`).
Reduction in tool calls was **not observed** in a one-round run — reported as
measured, not improved.

## 9. Known limitations

* The ablation corpus is too small to prove retrieval superiority; a larger,
  expert-labelled set is required before claiming accuracy improvements.
* No live DeepSeek evaluation was run in this upgrade (budget/authorisation), so
  all token-cost deltas are unmeasured by design.
* Authentication is not implemented; workspace isolation is a bearer-ID boundary
  for a local prototype, not production authorisation.
* Only seven structured financial fields exist; balance-sheet identities remain
  `NOT_TESTABLE` and are reported as such rather than fabricated.
* The optional LangGraph checkpointer is no longer on the execution path; the
  Evidence Registry, hypotheses, gate decisions and reflection records provide the
  durable audit trail instead.
