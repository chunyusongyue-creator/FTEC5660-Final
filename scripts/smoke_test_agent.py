import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.tools.financial_tools import FinancialTools
from src.tools.disclosure_tools import DisclosureTools

AS_OF = "2026-06-30"

COMPANIES = {
    "000333": "Midea",
    "000651": "Gree",
    "002594": "BYD",
}

METRICS = [
    "revenue",
    "inventory",
    "accounts_receivable",
]

tools = FinancialTools()
disclosure = DisclosureTools()
results = []


def check(name, fn):
    try:
        data = fn()
        assert data, "Empty result"
        json.dumps(data, ensure_ascii=False, allow_nan=False)

        results.append({
            "test": name,
            "status": "PASS",
        })

        print("PASS", name)

    except Exception as exc:
        results.append({
            "test": name,
            "status": "FAIL",
            "error": str(exc),
        })

        print("FAIL", name, str(exc))


try:
    for company, name in COMPANIES.items():

        def search():
            rows = tools.search_filings(company, AS_OF)
            assert len(rows) >= 3
            assert all(r["published_at"] <= AS_OF for r in rows)
            return rows

        check(f"{name}: search_filings", search)

        for metric in METRICS:

            def series():
                rows = tools.get_financial_series(
                    company, metric, AS_OF
                )
                assert rows
                assert all(
                    r["published_at"] <= AS_OF for r in rows
                )
                return rows

            check(f"{name}: series/{metric}", series)

            def retrieve():
                rows = tools.retrieve_for_agent(
                    company=company,
                    query=metric.replace("_", " "),
                    as_of_date=AS_OF,
                    year=2025,
                    metric=metric,
                    top_k=5,
                )
                assert rows
                assert all(
                    r["published_at"] <= AS_OF for r in rows
                )
                assert all(r["page"] > 0 for r in rows)
                return rows

            check(f"{name}: retrieval/{metric}", retrieve)

        def compare():
            old = tools.search_filings(
                company, AS_OF, year=2023, kind="annual"
            )
            new = tools.search_filings(
                company, AS_OF, year=2024, kind="annual"
            )

            result = disclosure.compare_versions(
                old[0]["id"], new[0]["id"], AS_OF
            )

            assert result["compared_facts"] >= 7
            return result

        check(f"{name}: disclosure_comparison", compare)

finally:
    tools.close()
    disclosure.engine.db.close()

passed = sum(r["status"] == "PASS" for r in results)
failed = len(results) - passed

report = {
    "as_of_date": AS_OF,
    "total": len(results),
    "passed": passed,
    "failed": failed,
    "results": results,
}

output = Path("data/processed/agent_smoke_test.json")
output.write_text(
    json.dumps(report, ensure_ascii=False, indent=2),
    encoding="utf-8",
)

print("\n========== AGENT SMOKE TEST ==========")
print("Total:", len(results))
print("Passed:", passed)
print("Failed:", failed)
print("Report:", output)

raise SystemExit(1 if failed else 0)
