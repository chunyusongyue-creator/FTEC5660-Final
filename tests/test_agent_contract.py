import json
import pytest

from src.tools.financial_tools import FinancialTools
from src.tools.disclosure_tools import DisclosureTools
from src.tools.watchlist import Watchlist

from test_point_in_time import pit_db, BEFORE, AFTER


def assert_json(data):
    encoded = json.dumps(
        data, ensure_ascii=False, allow_nan=False
    )
    assert json.loads(encoded) == data


def test_agent_search_contract(pit_db):
    tools = FinancialTools(pit_db)
    try:
        rows = tools.search_filings("TEST", BEFORE)
        assert len(rows) == 1
        assert_json(rows)
    finally:
        tools.close()


def test_agent_financial_contract(pit_db):
    tools = FinancialTools(pit_db)
    try:
        rows = tools.get_financial_series(
            "TEST", "cash", BEFORE
        )
        assert len(rows) == 1
        assert_json(rows)
    finally:
        tools.close()


@pytest.mark.parametrize("metric", [None, "cash"])
def test_agent_retrieval_contract(
    pit_db, tmp_path, monkeypatch, metric
):
    monkeypatch.chdir(tmp_path)
    tools = FinancialTools(pit_db)
    try:
        rows = tools.retrieve_for_agent(
            company="TEST",
            query="货币资金",
            as_of_date=BEFORE,
            metric=metric
        )
        assert rows
        assert {r["filing_id"] for r in rows} == {"old"}
        assert_json(rows)
    finally:
        tools.close()


@pytest.mark.parametrize("query,cutoff,top_k", [
    ("", BEFORE, 5),
    ("   ", BEFORE, 5),
    ("cash", "invalid", 5),
    ("cash", BEFORE, 0),
    ("cash", BEFORE, 51),
    ("cash", BEFORE, 1.5),
])
def test_agent_invalid_parameters(
    pit_db, query, cutoff, top_k
):
    tools = FinancialTools(pit_db)
    try:
        with pytest.raises(ValueError):
            tools.retrieve_for_agent(
                "TEST", query, cutoff, top_k=top_k
            )
    finally:
        tools.close()


def test_agent_disclosure_contract(pit_db):
    tools = DisclosureTools(pit_db)
    try:
        result = tools.compare_versions(
            "old", "new", AFTER
        )
        assert result["changed_facts"] == 1
        assert_json(result)
    finally:
        tools.engine.db.close()


def test_agent_watchlist_contract(pit_db):
    watchlist = Watchlist(pit_db)
    try:
        watchlist.add_company(
            "TEST", added_at="2024-04-02"
        )
        watchlist.scan(AFTER)
        events = watchlist.investigation_events(AFTER)

        assert len(events) == 1
        assert events[0]["requires_reinvestigation"]
        assert_json(events)
    finally:
        watchlist.engine.db.close()
