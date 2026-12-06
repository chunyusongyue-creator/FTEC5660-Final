import argparse
import json
import sqlite3
from pathlib import Path
from datetime import date
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.data_engine import calculate_ratios

parser = argparse.ArgumentParser()
parser.add_argument("--as-of", default="2026-11-29")
parser.add_argument("--threshold", type=float, default=0.20)
args = parser.parse_args()

date.fromisoformat(args.as_of)

if not 0 <= args.threshold <= 1:
    parser.error("Threshold must be between 0 and 1.")

DB_PATH = "data/processed/research.db"
OUTPUT_PATH = Path("data/processed/screening_results.json")

METRICS = [
    "revenue",
    "operating_cash_flow",
    "accounts_receivable",
    "inventory",
    "cost_of_sales",
    "net_profit",
    "total_assets",
]

COMPANIES = {
    "000333": "Midea",
    "000651": "Gree",
    "002594": "BYD",
}


def growth(previous, current):
    if previous is None or current is None:
        return None
    if previous <= 0:
        return None
    return (current - previous) / previous


def fmt(value):
    return "N/A" if value is None else f"{value:.2%}"


db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row

filings = db.execute("""
    SELECT *
    FROM filings
    WHERE kind = 'annual'
      AND published_at <= ?
    ORDER BY company, year, published_at
""", (args.as_of,)).fetchall()

results = []

for filing in filings:
    company = filing["company"]
    year = filing["year"]

    if company not in COMPANIES or year not in range(2023, 2026):
        continue

    rows = db.execute("""
        SELECT a.*, c.page
        FROM facts a
        JOIN chunks c ON c.source_id = a.source_id
        WHERE a.filing_id = ?
          AND a.scope = 'consolidated'
          AND a.year IN (?, ?)
    """, (filing["id"], year - 1, year)).fetchall()

    facts = {}

    for row in rows:
        key = (row["metric"], row["year"])

        if key in facts:
            raise ValueError(f"Duplicate financial fact: {key}")

        facts[key] = dict(row)

    def value(metric, period):
        return facts.get((metric, period), {}).get("value")

    rates = {
        metric: growth(
            value(metric, year - 1),
            value(metric, year)
        )
        for metric in METRICS
    }

    previous = {
        metric: value(metric, year - 1)
        for metric in METRICS
    }

    current = {
        metric: value(metric, year)
        for metric in METRICS
    }

    current["inventory_begin"] = previous["inventory"]

    calculated = calculate_ratios(
        previous, current, args.threshold
    )

    rule_names = {
        "revenue_cashflow": "R01_REVENUE_CASHFLOW",
        "receivables_revenue": "R02_RECEIVABLES_REVENUE",
        "inventory_revenue": "R03_INVENTORY_REVENUE",
    }

    rules = [
        {
            "rule": rule_names[r["rule"]],
            "difference": r["difference"],
            "threshold": args.threshold,
            "status": (
                "INSUFFICIENT_DATA"
                if r["triggered"] is None
                else "REVIEW_REQUIRED"
                if r["triggered"]
                else "PASS"
            ),
        }
        for r in calculated
    ]

    turnover = next(
        r["turnover_current"]
        for r in calculated
        if r["rule"] == "inventory_revenue"
    )

    result = {
        "company": company,
        "company_name": COMPANIES[company],
        "reporting_year": year,
        "filing_id": filing["id"],
        "published_at": filing["published_at"],
        "as_of_date": args.as_of,
        "growth_rates": rates,
        "inventory_turnover": turnover,
        "rules": rules,
        "evidence": [
            {
                "fact_id": row["id"],
                "source_id": row["source_id"],
                "metric": row["metric"],
                "year": row["year"],
                "page": row["page"],
                "raw_value": row["raw_value"],
                "unit": row["unit"],
                "normalized_value": row["value"],
            }
            for row in rows
        ],
    }

    results.append(result)

    print(f"\n{COMPANIES[company]} | FY{year}")
    print("-" * 48)

    for metric in METRICS:
        print(f"{metric:24} {fmt(rates[metric])}")

    print(
        "Inventory turnover:",
        "N/A" if turnover is None else f"{turnover:.2f}x"
    )

    for rule in rules:
        print(
            f"{rule['rule']:28} "
            f"{rule['status']:20} "
            f"{fmt(rule['difference'])}"
        )

all_rules = [
    rule
    for result in results
    for rule in result["rules"]
]

summary = {
    "reports": len(results),
    "screening_cases": len(all_rules),
    "review_required": sum(
        r["status"] == "REVIEW_REQUIRED" for r in all_rules
    ),
    "passed": sum(
        r["status"] == "PASS" for r in all_rules
    ),
    "insufficient_data": sum(
        r["status"] == "INSUFFICIENT_DATA" for r in all_rules
    ),
}

OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

OUTPUT_PATH.write_text(
    json.dumps(
        {
            "summary": summary,
            "results": results,
        },
        ensure_ascii=False,
        indent=2,
        allow_nan=False,
    ),
    encoding="utf-8",
)

print("\n" + "=" * 48)
print("FINANCIAL SCREENING SUMMARY")
print("=" * 48)

for key, val in summary.items():
    print(f"{key:24} {val}")

print(f"\nResults saved to: {OUTPUT_PATH}")

db.close()
