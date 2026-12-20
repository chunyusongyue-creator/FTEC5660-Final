from src.data_engine import DataEngine
from datetime import date


class DisclosureTools:
    def __init__(self, db_path="data/processed/research.db"):
        self.engine = DataEngine(db_path)

    def compare_versions(
        self, old_filing_id, new_filing_id, as_of_date
    ):
        date.fromisoformat(as_of_date)

        filings = [
            self.engine.db.execute(
                "SELECT * FROM filings "
                "WHERE id=? AND published_at<=?",
                (fid, as_of_date)
            ).fetchone()
            for fid in (old_filing_id, new_filing_id)
        ]

        if any(f is None for f in filings):
            raise ValueError("Missing or future disclosure")

        old, new = filings

        if old["company"] != new["company"]:
            raise ValueError("Company mismatch")

        if old_filing_id == new_filing_id:
            raise ValueError("Identical disclosure versions")

        if old["published_at"] > new["published_at"]:
            raise ValueError("Invalid disclosure order")

        def load_facts(filing_id):
            rows = self.engine.db.execute(
                "SELECT * FROM facts WHERE filing_id=?",
                (filing_id,)
            )
            result = {}

            for row in rows:
                key = (
                    row["metric"],
                    row["year"],
                    row["scope"]
                )

                if key in result:
                    raise ValueError(
                        f"Ambiguous financial fact: {key}"
                    )

                result[key] = dict(row)

            return result

        before = load_facts(old_filing_id)
        after = load_facts(new_filing_id)

        changes = []
        unmatched = []

        for key in sorted(before.keys() | after.keys()):
            if key not in before or key not in after:
                unmatched.append({
                    "metric": key[0],
                    "year": key[1],
                    "scope": key[2],
                    "status": "UNMATCHED",
                    "reason": (
                        "ONLY_IN_OLD"
                        if key in before else "ONLY_IN_NEW"
                    )
                })
                continue

            a, b = before[key], after[key]

            result = self.engine.compare_disclosures(
                a["id"], b["id"], as_of_date
            )

            result["change_percent"] = (
                round(
                    (b["value"] - a["value"])
                    / abs(a["value"]) * 100, 2
                )
                if a["value"] != 0 else None
            )

            result["unit_changed"] = a["unit"] != b["unit"]

            for side, fact in (
                ("before", a), ("after", b)
            ):
                evidence = self.engine.db.execute(
                    "SELECT source_id, filing_id, page, text "
                    "FROM chunks WHERE source_id=? AND filing_id=?",
                    (fact["source_id"], fact["filing_id"])
                ).fetchone()

                result[side + "_evidence"] = (
                    dict(evidence) if evidence else None
                )

            result["evidence_complete"] = (
                result["before_evidence"] is not None
                and result["after_evidence"] is not None
            )

            changes.append(result)

        return {
            "company": old["company"],
            "as_of_date": as_of_date,
            "old_filing_id": old_filing_id,
            "new_filing_id": new_filing_id,
            "compared_facts": len(changes),
            "changed_facts": sum(
                r["status"] == "REVIEW_REQUIRED"
                for r in changes
            ),
            "changes": changes,
            "unmatched": unmatched
        }
