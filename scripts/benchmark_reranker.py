import sys
import json
import time
import statistics
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1])
)

from src.tools.financial_tools import FinancialTools

tools = FinancialTools()

from sentence_transformers import CrossEncoder

reranker = CrossEncoder(
    "BAAI/bge-reranker-base",
    device="cpu",
    max_length=512,
)

def retrieve_reranked(**kwargs):
    rerank = kwargs.pop("rerank", False)

    if not rerank:
        return tools.retrieve_evidence(**kwargs)

    top_k = kwargs.get("top_k", 5)
    kwargs["top_k"] = 20

    candidates = tools.retrieve_evidence(**kwargs)

    if not candidates:
        return []

    scores = reranker.predict(
        [(kwargs["query"], r["text"]) for r in candidates],
        batch_size=8,
        show_progress_bar=False,
    )

    ranked = sorted(
        zip(candidates, scores),
        key=lambda pair: float(pair[1]),
        reverse=True,
    )

    return [
        dict(row, reranker_score=float(score))
        for row, score in ranked[:top_k]
    ]

AS_OF = "2026-11-29"

COMPANIES = {
    "000333": "Midea",
    "000651": "Gree",
    "002594": "BYD",
}

QUERIES = {
    "revenue": "revenue",
    "operating_cash_flow": "operating cash flow",
    "inventory": "inventory",
}

METHODS = {
    "C_Scoped_Hybrid": {
        "semantic": True,
        "scope": "consolidated",
    },
    "D_Scoped_Hybrid_Reranker": {
        "semantic": True,
        "scope": "consolidated",
        "rerank": True,
    },
}

cases = []

for company, name in COMPANIES.items():
    for year in (2023, 2024, 2025):
        filings = tools.search_filings(
            company, AS_OF,
            year=year, kind="annual"
        )

        assert len(filings) == 1
        filing = filings[0]

        for metric, query in QUERIES.items():
            rows = tools.engine.db.execute("""
                SELECT DISTINCT a.source_id, c.page
                FROM facts a
                JOIN chunks c
                  ON c.source_id = a.source_id
                WHERE a.filing_id = ?
                  AND a.metric = ?
                  AND a.scope = 'consolidated'
                  AND a.year = ?
            """, (
                filing["id"], metric, year
            )).fetchall()

            assert rows, "Missing reference evidence"

            cases.append({
                "company": company,
                "company_name": name,
                "year": year,
                "metric": metric,
                "query": query,
                "source_ids": sorted({
                    r["source_id"] for r in rows
                }),
                "pages": sorted({
                    r["page"] for r in rows
                }),
            })

print(f"Evaluation cases: {len(cases)}", flush=True)

results = []
warmup_results = []

for method, config in METHODS.items():
    print(f"\nRunning {method}", flush=True)

    warmed = set()

    for case in cases:
        kwargs = {
            "company": case["company"],
            "query": case["query"],
            "as_of_date": AS_OF,
            "year": case["year"],
            "kind": "annual",
            "top_k": 5,
            **config,
        }

        key = (case["company"], case["year"])

        if key not in warmed:
            start = time.perf_counter()
            retrieve_reranked(**kwargs)
            warmup_results.append({
                "method": method,
                "company": case["company"],
                "year": case["year"],
                "seconds": time.perf_counter() - start,
            })
            warmed.add(key)

        start = time.perf_counter()
        evidence = retrieve_reranked(**kwargs)
        elapsed = time.perf_counter() - start

        source_rank = next(
            (
                i for i, row in enumerate(evidence, 1)
                if row["source_id"] in case["source_ids"]
            ),
            None
        )

        page_rank = next(
            (
                i for i, row in enumerate(evidence, 1)
                if row["page"] in case["pages"]
            ),
            None
        )

        results.append({
            **case,
            "method": method,
            "source_rank": source_rank,
            "page_rank": page_rank,
            "hit_at_1": int(source_rank == 1),
            "hit_at_5": int(source_rank is not None),
            "reciprocal_rank": (
                1 / source_rank if source_rank else 0
            ),
            "page_hit_at_5": int(page_rank is not None),
            "latency_seconds": elapsed,
            "retrieved_source_ids": [
                r["source_id"] for r in evidence
            ],
        })

        print(
            f"{case['company_name']:8} "
            f"FY{case['year']} "
            f"{case['metric']:22} "
            f"Rank={str(source_rank):4} "
            f"Time={elapsed:.3f}s",
            flush=True
        )

summary = {}

for method in METHODS:
    subset = [
        r for r in results
        if r["method"] == method
    ]

    summary[method] = {
        "queries": len(subset),
        "hit_at_1": statistics.mean(
            r["hit_at_1"] for r in subset
        ),
        "hit_at_5": statistics.mean(
            r["hit_at_5"] for r in subset
        ),
        "mrr_at_5": statistics.mean(
            r["reciprocal_rank"] for r in subset
        ),
        "page_hit_at_5": statistics.mean(
            r["page_hit_at_5"] for r in subset
        ),
        "mean_latency_seconds": statistics.mean(
            r["latency_seconds"] for r in subset
        ),
    }

output = Path("data/processed/reranker_benchmark.json")

output.write_text(
    json.dumps({
        "as_of_date": AS_OF,
        "reference_type": "extracted_fact_source",
        "latency_type": "warm_cache",
        "summary": summary,
        "cases": cases,
        "results": results,
        "warmup_results": warmup_results,
    }, ensure_ascii=False, indent=2),
    encoding="utf-8"
)

print("\n" + "=" * 80)
print("RETRIEVAL BENCHMARK SUMMARY")
print("=" * 80)

for method, s in summary.items():
    print(f"\n{method}")
    print(f"Queries:       {s['queries']}")
    print(f"Hit@1:         {s['hit_at_1']:.2%}")
    print(f"Hit@5:         {s['hit_at_5']:.2%}")
    print(f"MRR@5:         {s['mrr_at_5']:.4f}")
    print(f"Page Hit@5:    {s['page_hit_at_5']:.2%}")
    print(f"Mean Latency:  {s['mean_latency_seconds']:.4f}s")

print(f"\nTotal evaluation runs: {len(results)}")
print(f"Results saved to: {output}")
print("Benchmark completed.")
