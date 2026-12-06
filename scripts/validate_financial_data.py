import sqlite3
import json
import math
from pathlib import Path
from collections import Counter

DB = Path("data/processed/research.db")
OUTPUT = Path("data/processed/data_validation.json")

FACTORS = {
    "元": 1,
    "千元": 1000,
    "万元": 10000,
    "亿元": 100000000,
    "CNY": 1,
    "CNY_thousand": 1000,
    "CNY_million": 1000000,
}

EXPECTED_METRICS = {
    "revenue",
    "operating_cost",
    "net_profit",
    "accounts_receivable",
    "inventory",
    "total_assets",
    "operating_cash_flow",
}

conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
conn.row_factory = sqlite3.Row

issues = []

def issue(level, category, detail):
    issues.append({
        "level": level,
        "category": category,
        "detail": detail,
    })

counts = {
    table: conn.execute(
        f"SELECT COUNT(*) FROM {table}"
    ).fetchone()[0]
    for table in ["filings", "chunks", "facts"]
}

rows = conn.execute("""
    SELECT f.*, a.company,
           a.year AS filing_year,
           a.published_at,
           c.page, c.text,
           c.filing_id AS chunk_filing_id
    FROM facts f
    LEFT JOIN filings a ON f.filing_id = a.id
    LEFT JOIN chunks c ON f.source_id = c.source_id
""").fetchall()

# 1. Database integrity
integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]

if integrity != "ok":
    issue("ERROR", "database_integrity", integrity)

# 2. Fact-level validation
for r in rows:
    fid = r["id"]

    if r["company"] is None:
        issue("ERROR", "missing_filing", fid)

    if r["page"] is None or r["page"] < 1:
        issue("ERROR", "invalid_page", fid)

    if not r["text"] or not r["text"].strip():
        issue("ERROR", "missing_evidence", fid)

    if r["chunk_filing_id"] != r["filing_id"]:
        issue("ERROR", "source_mismatch", fid)

    if r["unit"] not in FACTORS:
        issue("ERROR", "unknown_unit", fid)

    elif r["raw_value"] is None or r["value"] is None:
        issue("ERROR", "missing_value", fid)

    elif not all(math.isfinite(v) for v in
                 [r["raw_value"], r["value"]]):
        issue("ERROR", "non_finite_value", fid)

    elif not math.isclose(
        r["raw_value"] * FACTORS[r["unit"]],
        r["value"],
        rel_tol=1e-9,
        abs_tol=0.01,
    ):
        issue("ERROR", "unit_conversion", fid)

    if r["filing_year"] is not None:
        if r["year"] > r["filing_year"]:
            issue("ERROR", "future_fact_year", fid)

    if r["metric"] in {
        "inventory", "accounts_receivable", "total_assets"
    } and r["value"] is not None and r["value"] < 0:
        issue("WARNING", "negative_balance", fid)

# 3. Duplicate facts within the same filing
duplicates = conn.execute("""
    SELECT filing_id, metric, year, scope, COUNT(*) AS n
    FROM facts
    GROUP BY filing_id, metric, year, scope
    HAVING COUNT(*) > 1
""").fetchall()

for r in duplicates:
    issue("WARNING", "duplicate_fact", dict(r))

# 4. Financial metric coverage
coverage = conn.execute("""
    SELECT a.company, a.year AS filing_year,
           f.year AS fact_year, f.scope,
           COUNT(DISTINCT f.metric) AS metrics
    FROM facts f
    JOIN filings a ON f.filing_id = a.id
    GROUP BY a.id, f.year, f.scope
    ORDER BY a.company, a.year, f.year
""").fetchall()

actual_metrics = {r["metric"] for r in rows}

for r in coverage:
    if r["metrics"] < 7:
        issue("WARNING", "incomplete_metrics", dict(r))

for r in conn.execute("""
    SELECT a.id, a.company, a.year
    FROM filings a
    LEFT JOIN facts f ON a.id = f.filing_id
    GROUP BY a.id
    HAVING COUNT(f.id) = 0
"""):
    issue("WARNING", "filing_without_facts", dict(r))

summary = Counter(i["level"] for i in issues)

report = {
    "database": str(DB),
    "integrity": integrity,
    "counts": counts,
    "metrics": sorted(actual_metrics),
    "units": dict(Counter(r["unit"] for r in rows)),
    "coverage": [dict(r) for r in coverage],
    "errors": summary["ERROR"],
    "warnings": summary["WARNING"],
    "issues": issues,
}

OUTPUT.write_text(
    json.dumps(report, ensure_ascii=False, indent=2),
    encoding="utf-8",
)

print("\n========== DATA VALIDATION ==========")
print("Database integrity:", integrity)

for name, count in counts.items():
    print(f"{name}: {count}")

print("\nMetrics:", sorted(actual_metrics))
print("Units:", report["units"])

print("\n--- Financial coverage ---")
for r in coverage:
    print(
        r["company"],
        "filing:", r["filing_year"],
        "fact:", r["fact_year"],
        "scope:", r["scope"],
        "metrics:", r["metrics"],
    )

print("\n--- Issues ---")
for i in issues:
    print(i["level"], i["category"], i["detail"])

print("\nErrors:", summary["ERROR"])
print("Warnings:", summary["WARNING"])
print("Report:", OUTPUT)

conn.close()
raise SystemExit(1 if summary["ERROR"] else 0)
