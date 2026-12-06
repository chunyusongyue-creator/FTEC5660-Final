import pytest

from src.data_engine import DataEngine
from src.tools.financial_tools import FinancialTools
from src.tools.disclosure_tools import DisclosureTools
from src.tools.watchlist import Watchlist

BEFORE = "2024-05-31"
AFTER = "2024-06-01"

try:  # Optional heavy dependency; the shipped app requirements exclude it.
    import sentence_transformers  # noqa: F401
    HAS_SEMANTIC_STACK = True
except Exception:
    HAS_SEMANTIC_STACK = False


@pytest.fixture
def pit_db(tmp_path):
    path = tmp_path / "pit.db"
    engine = DataEngine(path)

    with engine.db:
        engine.db.executemany(
            "INSERT INTO filings VALUES(?,?,?,?,?,?,?)",
            [
                ("old", "TEST", 2023, "annual",
                 "2024-04-01", "old.pdf", "old"),
                ("new", "TEST", 2023, "correction",
                 AFTER, "new.pdf", "new"),
            ]
        )

        engine.db.executemany(
            "INSERT INTO chunks VALUES(?,?,?,?)",
            [
                ("old:1:0", "old", 1, "货币资金 100 元"),
                ("new:1:0", "new", 1, "货币资金 40 元"),
            ]
        )

    engine.add_fact(
        "old", "old:1:0", "cash",
        2023, "consolidated", 100, "CNY"
    )
    engine.add_fact(
        "new", "new:1:0", "cash",
        2023, "consolidated", 40, "CNY"
    )

    engine.db.close()
    return path


@pytest.mark.parametrize("cutoff,expected", [
    ("2024-03-31", set()),
    ("2024-04-01", {"old"}),
    (BEFORE, {"old"}),
    (AFTER, {"old", "new"}),
])
def test_search_filings(pit_db, cutoff, expected):
    tools = FinancialTools(pit_db)
    try:
        rows = tools.search_filings("TEST", cutoff)
        assert {r["id"] for r in rows} == expected
    finally:
        tools.engine.db.close()


@pytest.mark.parametrize("cutoff,expected", [
    (BEFORE, {100}),
    (AFTER, {100, 40}),
])
def test_financial_series(pit_db, cutoff, expected):
    tools = FinancialTools(pit_db)
    try:
        rows = tools.get_financial_series(
            "TEST", "cash", cutoff
        )
        assert {r["value"] for r in rows} == expected
        assert all(r["published_at"] <= cutoff for r in rows)
    finally:
        tools.engine.db.close()


@pytest.mark.parametrize("scope,metric", [
    (None, None),
    ("consolidated", "cash"),
])
@pytest.mark.parametrize("cutoff,expected", [
    (BEFORE, {"old"}),
    (AFTER, {"old", "new"}),
])
def test_retrieval(pit_db, scope, metric, cutoff, expected):
    engine = DataEngine(pit_db)
    try:
        rows = engine.retrieve_evidence(
            query="货币资金",
            filing_ids=["old", "new"],
            as_of_date=cutoff,
            top_k=10,
            semantic=False,
            scope=scope,
            metric=metric
        )
        assert {r["filing_id"] for r in rows} == expected
        assert all(r["published_at"] <= cutoff for r in rows)
    finally:
        engine.db.close()


def test_agent_retrieval(pit_db):
    tools = FinancialTools(pit_db)
    try:
        rows = tools.retrieve_evidence(
            company="TEST",
            query="货币资金",
            as_of_date=BEFORE,
            top_k=10,
            semantic=False,
            scope="consolidated",
            metric="cash"
        )
        assert {r["filing_id"] for r in rows} == {"old"}
    finally:
        tools.engine.db.close()


def test_compare_facts(pit_db):
    tools = FinancialTools(pit_db)
    try:
        ids = {
            r["filing_id"]: r["id"]
            for r in tools.engine.db.execute(
                "SELECT id, filing_id FROM facts"
            )
        }

        with pytest.raises(ValueError, match="Missing or future fact"):
            tools.compare_disclosures(
                ids["old"], ids["new"], BEFORE
            )

        result = tools.compare_disclosures(
            ids["old"], ids["new"], AFTER
        )
        assert result["difference"] == -60
        assert result["status"] == "REVIEW_REQUIRED"
    finally:
        tools.engine.db.close()


def test_compare_versions(pit_db):
    tools = DisclosureTools(pit_db)
    try:
        with pytest.raises(ValueError, match="Missing or future disclosure"):
            tools.compare_versions("old", "new", BEFORE)

        result = tools.compare_versions("old", "new", AFTER)
        assert result["compared_facts"] == 1
        assert result["changed_facts"] == 1
        assert result["changes"][0]["difference"] == -60
    finally:
        tools.engine.db.close()


def test_watchlist(pit_db):
    watchlist = Watchlist(pit_db)
    try:
        watchlist.add_company("TEST", added_at="2024-04-02")

        assert watchlist.scan(BEFORE)["new_events"] == 0
        assert watchlist.pending_events(BEFORE) == []

        assert watchlist.scan(AFTER)["new_events"] == 1
        assert watchlist.scan(AFTER)["new_events"] == 0

        events = watchlist.pending_events(AFTER)
        assert len(events) == 1
        assert events[0]["filing_id"] == "new"

        assert watchlist.pending_events(BEFORE) == []
    finally:
        watchlist.engine.db.close()


@pytest.mark.skipif(
    not HAS_SEMANTIC_STACK,
    reason=(
        "optional sentence-transformers/bge embedding stack is not installed in "
        "this environment; retrieval degrades to BM25 (semantic_status="
        "UNAVAILABLE_*) and tests/test_retrieval_degradation.py covers the "
        "point-in-time isolation contract on the lexical path instead"
    ),
)
@pytest.mark.parametrize("scope,metric", [
    (None, None),
    ("consolidated", "cash"),
])
def test_hybrid_cache_point_in_time(
    pit_db, tmp_path, monkeypatch, scope, metric
):
    monkeypatch.chdir(tmp_path)
    engine = DataEngine(pit_db)

    try:
        for cutoff, expected in [
            (AFTER, {"old", "new"}),
            (BEFORE, {"old"}),
            (AFTER, {"old", "new"}),
            (BEFORE, {"old"}),
            ("2024-03-31", set()),
        ]:
            rows = engine.retrieve_evidence(
                query="货币资金",
                filing_ids=["old", "new"],
                as_of_date=cutoff,
                top_k=10,
                semantic=True,
                scope=scope,
                metric=metric
            )

            assert {r["filing_id"] for r in rows} == expected
            assert all(
                r["published_at"] <= cutoff for r in rows
            )

        cache_files = list(
            (tmp_path / "data/indexes").glob("*.npy")
        )
        assert len(cache_files) == 2

    finally:
        engine.db.close()


def test_disclosure_evidence(pit_db):
    tools = DisclosureTools(pit_db)
    try:
        result = tools.compare_versions("old", "new", AFTER)
        change = result["changes"][0]

        assert change["difference"] == -60
        assert change["change_percent"] == -60
        assert change["evidence_complete"] is True
        assert change["unit_changed"] is False

        assert change["before_evidence"]["page"] == 1
        assert change["after_evidence"]["page"] == 1
        assert change["before_evidence"]["filing_id"] == "old"
        assert change["after_evidence"]["filing_id"] == "new"
        assert "100" in change["before_evidence"]["text"]
        assert "40" in change["after_evidence"]["text"]
    finally:
        tools.engine.db.close()


def test_disclosure_unmatched(pit_db):
    tools = DisclosureTools(pit_db)
    try:
        tools.engine.add_fact(
            "old", "old:1:0", "inventory",
            2023, "consolidated", 20, "CNY"
        )
        tools.engine.add_fact(
            "new", "new:1:0", "revenue",
            2023, "consolidated", 50, "CNY"
        )

        result = tools.compare_versions("old", "new", AFTER)

        unmatched = {
            r["metric"]: r["reason"]
            for r in result["unmatched"]
        }

        assert unmatched["inventory"] == "ONLY_IN_OLD"
        assert unmatched["revenue"] == "ONLY_IN_NEW"
    finally:
        tools.engine.db.close()


@pytest.mark.parametrize("old,new", [
    ("old", "old"),
    ("new", "old"),
])
def test_invalid_disclosure_order(pit_db, old, new):
    tools = DisclosureTools(pit_db)
    try:
        with pytest.raises(ValueError):
            tools.compare_versions(old, new, AFTER)
    finally:
        tools.engine.db.close()


def test_disclosure_zero_baseline(pit_db):
    tools = DisclosureTools(pit_db)
    try:
        with tools.engine.db:
            tools.engine.db.execute(
                "UPDATE facts SET raw_value=0, value=0 "
                "WHERE filing_id='old'"
            )

        result = tools.compare_versions("old", "new", AFTER)
        change = result["changes"][0]

        assert change["difference"] == 40
        assert change["change_percent"] is None
        assert change["status"] == "REVIEW_REQUIRED"
    finally:
        tools.engine.db.close()



def test_watchlist_investigation(pit_db):
    w = Watchlist(pit_db)
    try:
        w.add_company("TEST", added_at="2024-04-02")
        w.scan(BEFORE)
        assert w.investigation_events(BEFORE) == []

        w.scan(AFTER)
        events = w.investigation_events(AFTER)
        assert len(events) == 1

        e = events[0]
        assert e["previous_filing_id"] == "old"
        assert e["event_type"] == "DISCLOSURE_CHANGE"
        assert e["comparison_status"] == "CHANGES_DETECTED"
        assert e["affected_metrics"] == ["cash"]
        assert e["requires_reinvestigation"] is True
        assert e["comparison"]["changed_facts"] == 1

        assert w.investigation_events(BEFORE) == []

        w.scan(AFTER)
        assert len(w.investigation_events(AFTER)) == 1

        w.mark_reviewed("TEST", "new")
        assert w.investigation_events(AFTER) == []
    finally:
        w.engine.db.close()


def test_watchlist_no_baseline(pit_db):
    w = Watchlist(pit_db)
    try:
        w.add_company("TEST", added_at="2024-03-01")
        w.scan("2024-04-01")
        e = w.investigation_events("2024-04-01")[0]
        assert e["comparison_status"] == "NO_BASELINE"
        assert e["previous_filing_id"] is None
    finally:
        w.engine.db.close()


def test_watchlist_unchanged_disclosure(pit_db):
    w = Watchlist(pit_db)
    try:
        with w.db:
            w.db.execute(
                "UPDATE facts SET raw_value=100, value=100 "
                "WHERE filing_id='new'"
            )

        w.add_company("TEST", added_at="2024-04-02")
        w.scan(AFTER)

        e = w.investigation_events(AFTER)[0]
        assert e["comparison_status"] == "NO_VALUE_CHANGE"
        assert e["affected_metrics"] == []
    finally:
        w.engine.db.close()
