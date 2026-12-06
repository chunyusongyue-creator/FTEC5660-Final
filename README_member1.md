# AlphaResearch-AI — Member 1 Deliverables

## 1. Responsibilities

- Financial disclosure collection and ingestion
- Financial data extraction and normalization
- Point-in-Time data access
- BM25 and semantic hybrid retrieval
- Financial anomaly screening
- Cross-disclosure comparison
- Watchlist and investigation events
- Agent tool interfaces and evaluation

## 2. Dataset

Companies:
- Midea (000333)
- Gree (000651)
- BYD (002594)

Coverage:
- Annual reports for 2023–2025
- 9 annual reports
- 5,868 evidence chunks
- 126 extracted financial facts
- 7 financial metrics

## 3. Implemented Features

### Data Engine

SQLite-based financial disclosure and evidence storage.
Source IDs connect financial facts with evidence chunks.
Financial values retain unit and provenance information.

### Point-in-Time

Historical cutoff filtering for filings, financial facts,
retrieval, disclosure comparison and watchlist events.

Semantic retrieval cache isolation has been tested.

### Retrieval

BM25, semantic retrieval, hybrid ranking and
financial metadata-based scoped retrieval.

Scoped Hybrid is the recommended production method.

A BGE reranker was evaluated but not adopted because
it reduced exact evidence retrieval accuracy and
increased latency.

### Financial Screening

Three unified financial screening rules:

1. Revenue versus operating cash flow.
2. Accounts receivable versus revenue.
3. Inventory growth and turnover.

Screening alerts require further investigation.
They are not confirmed fraud findings.

### Disclosure Comparison

- Before/after financial fact comparison
- Evidence provenance
- Unmatched fact detection
- Unit change detection
- Evidence completeness

### Watchlist

- Company registration
- New filing detection
- Duplicate event prevention
- Pending investigation events
- Financial disclosure change detection
- Reviewed event tracking

Watchlist scanning is explicitly triggered.
No background scheduler is currently implemented.

### Agent Interfaces

FinancialTools, DisclosureTools and Watchlist
provide callable interfaces for downstream agents.

See docs/agent_tool_contract.md.

## 4. Evaluation Results

### Automated Tests

39 passed.

### Real-data Interface Checks

24 passed, 0 failed.

### Financial Data Validation

126 financial facts checked.
0 internal validation errors.
0 warnings.

This does not establish original PDF value accuracy.

### Financial Screening

- 9 screening cases
- 27 rule evaluations
- 6 review-required results
- 21 passed results
- 0 insufficient-data results

### Retrieval Benchmark

| Method | Hit@1 | Hit@5 | MRR@5 |
|---|---:|---:|---:|
| BM25 | 0.00% | 48.15% | 0.1617 |
| Hybrid | 3.70% | 48.15% | 0.1691 |
| Scoped Hybrid | 48.15% | 100.00% | 0.7068 |
| Scoped Hybrid + Reranker | 22.22% | 74.07% | 0.4056 |

Scoped Hybrid mean warmed latency: 16.7ms.

Reranker mean warmed latency: 982ms.

The benchmark uses 27 internal financial queries.
Ground truth is derived from extracted financial facts.
Independent human-labelled evaluation is still required.

## 5. Setup and Execution

Run from the project root.

Install dependencies:

    pip install -r requirements.txt

Run automated tests:

    python -m pytest tests/ -q

Run real-data interface checks:

    python scripts/smoke_test_agent.py

Run financial data validation:

    python scripts/validate_financial_data.py

Run retrieval benchmark:

    python scripts/benchmark_retrieval.py

Run reranker experiment:

    python scripts/benchmark_reranker.py

Semantic models may download on first use.

Real-data scripts require the populated research database.
The database and raw PDFs are distributed separately
from the Git source repository.

The current metadata CSV files alone are not guaranteed
to reproduce all populated financial facts.

## 6. Integration Documents

- docs/agent_tool_contract.md
- docs/evidence_ledger_contract.md
- docs/retrieval_experiment.md

## 7. Remaining Acceptance Items

- Original PDF value verification
- Independent human-labelled retrieval benchmark
- Real correction-announcement validation
- Fact-ID-based calculation contract alignment
- Member 2 claim verifier integration
- Member 3 evidence ledger and UI integration
- End-to-end team acceptance testing

## 8. Status

Core Member 1 implementation and internal interface
validation completed.

Full project acceptance remains pending.
