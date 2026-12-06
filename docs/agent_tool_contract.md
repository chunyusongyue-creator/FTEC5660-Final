# AlphaResearch-AI — Agent Tool Contract

## Owner

Member 1: Data Engine, Financial Tools,
Retrieval, Disclosure Comparison and Watchlist.

## Recommended imports

from src.tools.financial_tools import FinancialTools
from src.tools.disclosure_tools import DisclosureTools
from src.tools.watchlist import Watchlist

## FinancialTools

Default database:
data/processed/research.db

### search_filings

search_filings(company, as_of_date, year=None, kind=None)

Returns filings visible at the specified cutoff date.

### retrieve_for_agent

retrieve_for_agent(
    company, query, as_of_date,
    top_k=5, year=None, kind=None, metric=None
)

Recommended retrieval entry point.

- Hybrid retrieval by default.
- Scoped Hybrid when a metric is specified.
- English financial queries are translated.
- top_k must be an integer between 1 and 50.
- as_of_date must be a valid ISO date.
- No future filings should be returned.
- BGE reranker is not enabled.

### retrieve_evidence

retrieve_evidence(
    company, query, as_of_date,
    top_k=5, semantic=False, scope=None,
    year=None, kind=None, metric=None
)

Legacy configurable retrieval interface.

### get_financial_series

get_financial_series(
    company, metric, as_of_date,
    scope="consolidated"
)

Returns financial facts and associated provenance.

### calculate_ratios

calculate_ratios(previous, current, threshold=0.20)

Uses financial value dictionaries.

Implemented screening rules:
- Revenue versus operating cash flow.
- Accounts receivable versus revenue.
- Inventory growth and turnover.

The current interface accepts value dictionaries,
not fact IDs. Agents must preserve input provenance.

### compare_disclosures

compare_disclosures(id1, id2, as_of_date)

Compares financial disclosures through the data engine.

### close

close()

Closes the database connection.

## DisclosureTools

compare_versions(id1, id2, as_of_date)

Provides structured financial fact comparison,
including before/after evidence, unmatched facts,
unit changes and evidence completeness.

## Watchlist

add_company(company, added_at=None)
remove_company(company)
scan(as_of_date=None)
pending_events(as_of_date=None)
investigation_events(as_of_date=None)
mark_reviewed(company, filing_id)

Watchlist scanning is explicitly triggered.
No background scheduler is currently provided.

## Agent Integration Requirements

1. Pass the same as_of_date to every research tool.
2. Preserve company identifiers as strings.
3. Preserve source IDs and filing IDs.
4. Do not invent missing financial values.
5. Distinguish screening alerts from verified claims.
6. Route claim verification to Member 2's verifier.
7. Preserve original evidence when generating reports.
8. Explicitly handle empty results and tool errors.

## Example

tools = FinancialTools()

try:
    evidence = tools.retrieve_for_agent(
        company="000333",
        query="营业收入",
        as_of_date="2026-06-30",
        year=2025,
        metric="revenue",
        top_k=5
    )
finally:
    tools.close()

## Validation

- Automated tests: 39 passed.
- Real-data smoke checks: 24 passed.
- Financial data validation: 0 errors, 0 warnings.
- Scoped Hybrid Hit@5: 100% on 27 internal queries.
- Mean warmed retrieval latency: 16.7ms.

## Remaining Acceptance Items

- Independent human-labelled retrieval evaluation.
- Original PDF value verification.
- Real correction-announcement validation.
- Fact-ID-based calculation contract alignment.
- Member 2 verifier integration.
- Member 3 evidence ledger and UI integration.
