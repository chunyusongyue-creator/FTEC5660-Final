from src.data_engine import DataEngine
from datetime import date
from src.tools.disclosure_tools import DisclosureTools


class Watchlist:
    def __init__(self, db_path="data/processed/research.db"):
        self.db_path = db_path
        self.engine = DataEngine(db_path)
        self.db = self.engine.db

        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS watchlist (
            company TEXT PRIMARY KEY,
            added_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS watchlist_events (
            company TEXT NOT NULL,
            filing_id TEXT NOT NULL,
            detected_at TEXT NOT NULL,
            status TEXT DEFAULT 'PENDING',
            PRIMARY KEY (company, filing_id)
        );
        """)

    def add_company(self, company, added_at=None):
        added_at = added_at or date.today().isoformat()
        date.fromisoformat(added_at)

        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO watchlist "
                "VALUES (?, ?)",
                (company, added_at)
            )

    def remove_company(self, company):
        with self.db:
            self.db.execute(
                "DELETE FROM watchlist WHERE company=?",
                (company,)
            )

    def scan(self, as_of_date=None):
        as_of_date = as_of_date or date.today().isoformat()
        date.fromisoformat(as_of_date)

        with self.db:
            cursor = self.db.execute("""
                INSERT OR IGNORE INTO watchlist_events
                (company, filing_id, detected_at, status)
                SELECT w.company, f.id, ?, 'PENDING'
                FROM watchlist w
                JOIN filings f ON w.company=f.company
                WHERE f.published_at >= w.added_at
                AND f.published_at <= ?
            """, (as_of_date, as_of_date))

        return {"new_events": cursor.rowcount}

    def pending_events(self, as_of_date=None):
        as_of_date = as_of_date or date.today().isoformat()
        date.fromisoformat(as_of_date)

        return [
            dict(row) for row in self.db.execute("""
                SELECT e.*, f.year, f.kind, f.published_at
                FROM watchlist_events e
                JOIN filings f ON e.filing_id=f.id
                WHERE e.status='PENDING'
                AND e.detected_at <= ?
                AND f.published_at <= ?
                ORDER BY f.published_at
            """, (as_of_date, as_of_date))
        ]

    def mark_reviewed(self, company, filing_id):
        with self.db:
            self.db.execute("""
                UPDATE watchlist_events
                SET status='REVIEWED'
                WHERE company=? AND filing_id=?
            """, (company, filing_id))


    def investigation_events(self, as_of_date=None):
        as_of_date = as_of_date or date.today().isoformat()
        events = self.pending_events(as_of_date)
        results = []
        disclosure = DisclosureTools(self.db_path)

        try:
            for event in events:
                result = dict(event)

                previous = self.db.execute("""
                    SELECT id FROM filings
                    WHERE company=?
                    AND published_at < ?
                    AND year <= ?
                    AND EXISTS (
                        SELECT 1 FROM facts
                        WHERE facts.filing_id=filings.id
                    )
                    ORDER BY year DESC, published_at DESC, id DESC
                    LIMIT 1
                """, (
                    event["company"],
                    event["published_at"],
                    event["year"]
                )).fetchone()

                result.update({
                    "event_type": "NEW_DISCLOSURE",
                    "previous_filing_id": None,
                    "comparison": None,
                    "affected_metrics": [],
                    "requires_reinvestigation": True,
                    "comparison_status": "NO_BASELINE",
                })

                if previous:
                    result["previous_filing_id"] = previous["id"]

                    try:
                        comparison = disclosure.compare_versions(
                            previous["id"],
                            event["filing_id"],
                            as_of_date
                        )

                        result["comparison"] = comparison

                        changed = [
                            r for r in comparison["changes"]
                            if r["status"] == "REVIEW_REQUIRED"
                        ]

                        result["affected_metrics"] = sorted({
                            r["after"]["metric"] for r in changed
                        })

                        if comparison["compared_facts"] == 0:
                            result["comparison_status"] = "NO_COMMON_FACTS"
                        elif changed:
                            result["comparison_status"] = "CHANGES_DETECTED"
                            result["event_type"] = "DISCLOSURE_CHANGE"
                        else:
                            result["comparison_status"] = "NO_VALUE_CHANGE"

                    except ValueError as exc:
                        result["comparison_status"] = "COMPARISON_ERROR"
                        result["error"] = str(exc)

                results.append(result)

        finally:
            disclosure.engine.db.close()

        return results
