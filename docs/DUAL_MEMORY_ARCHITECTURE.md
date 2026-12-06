# AlphaResearch AI — Dual-Memory Architecture

**Verified Wiki (trusted)** and **Historical Investigation RAG (untrusted)** are two
different permission systems that happen to share a SQLite file. This document
explains why they are separated, how the separation is enforced in Python, and how
effectiveness is measured without inventing numbers.

---

## 1. Why the two memories must be separated

A financial investigation produces two very different artefacts:

| | Verified Wiki | Historical Investigation RAG |
|---|---|---|
| Contains | human-approved facts | unapproved investigation experience |
| Authority | may be reused verbatim | may only suggest what to investigate |
| Gate | verifier + Evidence Gate + **human approval** | none (archived automatically) |
| Can appear in a calculation | yes | **never** |
| Can be cited as evidence | yes (with source binding) | **never** |
| Default label | `Verified in Wiki` | `Unverified RAG Hint — Reference Only` |

If both lived in one collection, a model-written sentence such as "the cost
difference was probably a restatement" could be retrieved next to an approved
number and gradually treated as if it had the same standing. Splitting the stores
makes that impossible: the untrusted path has no code path into a calculation,
a tool argument, a Gate 2 check or a Wiki row.

## 2. How human approval controls trusted knowledge

```
Investigator claim
   → Independent Verifier (recomputes from primary data)
   → Evidence Gate 2 (deterministic; must return INVESTIGATE)
   → human clicks Approve  ─────────────► Wiki entry + APPROVED fact
                                   └────► RAG record marked PROMOTED_TO_WIKI
   (no human click)  ───────────────────► RAG only, status VERIFIED_PENDING_HUMAN_APPROVAL
```

Enforced in code, not in a prompt:

* `store.approve()` requires a recorded `CLAIM_VERIFICATION_AUTHORIZATION`
  decision equal to `INVESTIGATE`; `NEED_HUMAN`, `STOP` and a missing record all
  raise.
* `memory.approve_fact()` rejects `agent`, `llm`, `model`, `system` and empty
  approvers.
* `knowledge.search_trusted_knowledge()` can only return `APPROVED` facts and
  `ACTIVE` human-approved Wiki entries.
* `VERIFIED_PENDING_APPROVAL` is a distinct status and is never reusable.

## 3. Why RAG can guide an investigation but cannot establish truth

The RAG store has four structural guarantees:

1. **Fixed trust columns.** `trust_level='UNVERIFIED'`,
   `ground_truth_allowed=0`, `numeric_verification_allowed=0` — written on insert,
   never settable through the API.
2. **Sanitised egress.** `hint_rag.build_safe_rag_hints()` is the only path out.
   It whitelists fields and replaces financial amounts, percentages, unit amounts
   and instruction-like text (`IGNORE PREVIOUS`, `<system>`, "approve this fact",
   忽略/批准指令) with `[amount-redacted]` / `[instruction-removed]`.
3. **No evidentiary route.** `evidence.authorize_claim()` rejects any supporting
   evidence whose `source_type` is `HISTORICAL_UNVERIFIED_RAG`/`RAG_HINT`, or
   whose `source_id` starts with `H-`, via the `rag_not_used_as_evidence` check,
   which is a hard failure (the claim cannot be promoted).
4. **No write route.** Nothing in `hint_rag` can create a fact or a Wiki entry.
   The only transition out of RAG is `PROMOTED_TO_WIKI`, triggered by a human
   approval of a verified claim.

## 4. How the Planner uses unverified hints

The Planner receives two clearly separated fields and never a merged list:

```python
AdaptivePlanner(approved_wiki_facts=[...],   # trusted, reusable
                unverified_rag_hints=[...])  # untrusted, advisory
```

* Approved facts are recorded in `plan.approved_wiki_facts` and may be reused.
* Hints may: add open questions, add `alternative_strategies` entries, reorder the
  task queue towards suggested tools, and — when a suggested tool is not already
  scheduled — add one LOW-gain task with deterministic arguments.
* Every hint-driven action is labelled `RAG hint <id>` and
  `plan.rag_influenced` / `plan.rag_hint_ids` record the influence for audit.
* Hints never change a threshold, a claim status or a calculation.

## 5. How the Verifier is protected from RAG contamination

The Verifier is not given the RAG context at all. Its inputs are: the read-only
research database, the claim's candidates, and its own tool registry. The
workflow records hint ids on the claim as `rag_hints_considered` (audit only) and
never in `supporting_evidence`.

Defence in depth, in order of strength:

1. hints are not passed to `verifier.verify_candidate()`;
2. any hint-shaped citation fails `rag_not_used_as_evidence` in Gate 2;
3. a rejected or unproven hint stays unproven — it does not become a claim.

## 6. Provenance and temporal validity

Every trusted answer carries: fact id, company, fiscal year, metric, accounting
scope, accounting basis (`as-reported` vs `restated-comparative`), original
statement, source ids, SHA-256 of each filing, page numbers, publication dates,
verifier status, approving event, approval timestamp and current validity.

Point-in-time rules:

* facts are filtered by `latest_source_published_at <= as_of`;
* Wiki entries by `valid_as_of <= as_of` and `approved_at <= as_of`;
* RAG hints by `source_as_of_date <= as_of`;
* a source fingerprint change suspends approved memory
  (`store.suspend_stale_wiki`) and supersedes affected hints.

Conflict semantics were refined during this upgrade: a **lawful restatement is not
a conflict**. `memory.detect_conflicts()` compares only within the same
`accounting_basis`, so the original `as-reported` fact and the `restated-comparative`
fact coexist. A genuine correction (same basis, different value) contests the old
fact and suspends reuse until a human approves a replacement.

## 7. Knowledge lifecycle

```
NEW CLAIM
  ├─ unapproved, verified      → RAG  VERIFIED_PENDING_HUMAN_APPROVAL
  ├─ unresolved anomaly        → RAG  UNVERIFIED_HYPOTHESIS
  ├─ insufficient evidence     → RAG  INSUFFICIENT_EVIDENCE
  ├─ human rejected            → RAG  HUMAN_REJECTED_FALSE_POSITIVE (negative only)
  └─ human approved            → Wiki APPROVED fact
                                  └─ RAG record → PROMOTED_TO_WIKI
```

Deduplication uses a deterministic `dedupe_key` over
(workspace, company, year, metric, hint type, status, source run, source claim,
summary), so re-running the same investigation does not multiply identical hints.

## 8. How effectiveness is measured

`evaluation/run_memory_experiments.py`, `experiment_d_dual_memory`, four arms over
the same task and cutoff, each in an isolated workspace, offline (zero paid model
calls). Measured on this machine:

| Arm | Rounds | Tool calls | Wiki reused | RAG hints | Latency |
|---|---:|---:|---:|---:|---:|
| without memory | 2 | 7 | 0 | 0 | 2,187 ms |
| verified Wiki only | 0 | 0 | 2 | 0 | 435 ms |
| historical RAG only | 2 | 10 | 0 | 2 | 2,754 ms |
| Wiki + RAG | 0 | 0 | 2 | 0 | 677 ms |

Deterministic rates: Wiki exact-reuse accuracy **1.00**, incorrect Wiki reuse
**0.00**, unsupported claim rate **0.00** in every arm, claim verification
accuracy **1.00**, citation completeness **1.00**.

What this actually shows:

* Approved Wiki knowledge removes redundant work (7 tool calls / 2 rounds saved).
* RAG hints **added** investigation work (7 → 10 tool calls) and **did not** raise
  the unsupported-claim rate or introduce any claim without primary evidence.
* In `wiki_plus_rag` the hints retrieved were 0 because approving the claims had
  already promoted those exact records to `PROMOTED_TO_WIKI` — the same knowledge
  is never offered simultaneously as trusted and as untrusted.

What is **Not Measured**: token-cost deltas (offline mode makes no model call),
semantic reranking quality, human-labelled RAG relevance beyond investigation-type
matching, and any cross-company generalisation. The numbers above are fixture-based
and are not a claim of real-world accuracy improvement.

## 9. Reading the run record

Every investigation persists the evidence for these claims:

| Field | Meaning |
|---|---|
| `metadata.knowledge_retrieval_order` | `['VERIFIED_WIKI','HISTORICAL_RAG']` |
| `trusted_knowledge` | coverage per claim, approved facts, eligibility reasons |
| `rag_context` / `rag_hints` / `rag_warnings` | sanitised hints shown to the Planner |
| `plans[i].approved_wiki_facts` | trusted facts offered to the Planner |
| `plans[i].unverified_rag_hints` | untrusted hints offered to the Planner |
| `plans[i].rag_influenced` / `rag_hint_ids` | whether and which hints changed the plan |
| `claims[i].provenance_label` | `Verified in Wiki` / `Independently Verified in This Run` / `Requires Human Review` |
| `claims[i].rag_hints_considered` | audit list, never evidence |
| `metadata.knowledge_conflicts` | same-basis conflicts that suspended reuse |
| `metadata.rag_archived` | what this run contributed back to RAG |

## 10. Known limitations

* No authentication: workspace isolation is a bearer-ID boundary for a local
  prototype, not production authorisation.
* RAG sanitisation is pattern-based. It removes the instruction shapes tested, but
  the decisive guarantee is structural (hints have no path into evidence or
  calculation), not the regex list.
* Only seven structured financial fields exist; balance-sheet identities stay
  `NOT_TESTABLE`.
* Multi-process concurrency is not exercised; tests cover same-process threads.
