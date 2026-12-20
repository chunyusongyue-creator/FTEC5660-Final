"""Point-in-time isolation of the retrieval path when the optional embedding
stack is absent.

``retrieve_for_agent`` is the documented agent entry point and used to require
``sentence-transformers`` unconditionally: with the shipped app requirements the
whole retrieval contract raised ``ModuleNotFoundError`` before returning a row.
These tests pin the degradation behaviour and keep the point-in-time guarantee
covered without a multi-gigabyte model download.
"""
import pytest

from src.data_engine import DataEngine
from src.tools.financial_tools import FinancialTools

BEFORE = '2024-05-31'
AFTER = '2024-06-01'


@pytest.fixture
def pit_db(tmp_path):
    path = tmp_path / 'pit.db'
    engine = DataEngine(path)
    with engine.db:
        engine.db.executemany(
            'INSERT INTO filings VALUES(?,?,?,?,?,?,?)',
            [('old', 'TEST', 2023, 'annual', '2024-04-01', 'old.pdf', 'old'),
             ('new', 'TEST', 2023, 'correction', AFTER, 'new.pdf', 'new')],
        )
        engine.db.executemany(
            'INSERT INTO chunks VALUES(?,?,?,?)',
            [('old:1:0', 'old', 1, '货币资金 100 元'),
             ('new:1:0', 'new', 1, '货币资金 40 元')],
        )
    engine.add_fact('old', 'old:1:0', 'cash', 2023, 'consolidated', 100, 'CNY')
    engine.add_fact('new', 'new:1:0', 'cash', 2023, 'consolidated', 40, 'CNY')
    engine.db.close()
    return path


def test_retrieval_reports_semantic_degradation_explicitly(pit_db, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = DataEngine(pit_db)
    try:
        rows = engine.retrieve_evidence(
            query='货币资金', filing_ids=['old', 'new'], as_of_date=AFTER,
            top_k=10, semantic=True)
        assert rows, 'lexical path must still return matches'
        assert all(r['semantic_status'] in (
            'USED_CACHED', 'USED_COMPUTED',
            'UNAVAILABLE_MISSING_SENTENCE_TRANSFORMERS',
            'UNAVAILABLE_MODEL_LOAD_FAILED') for r in rows)
        # The status must be uniform and never silently claim a hybrid run.
        assert len({r['semantic_status'] for r in rows}) == 1
    finally:
        engine.db.close()


def test_retrieval_never_crosses_the_cutoff(pit_db, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = DataEngine(pit_db)
    try:
        seen = {}
        for cutoff in (AFTER, BEFORE, AFTER, '2024-03-31'):
            rows = engine.retrieve_evidence(
                query='货币资金', filing_ids=['old', 'new'], as_of_date=cutoff,
                top_k=10, semantic=True)
            assert all(r['published_at'] <= cutoff for r in rows)
            seen[cutoff] = {r['filing_id'] for r in rows}
        assert seen[AFTER] == {'old', 'new'}
        assert seen[BEFORE] == {'old'}
        assert seen['2024-03-31'] == set()
    finally:
        engine.db.close()


def test_agent_entry_point_works_without_optional_stack(pit_db, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tools = FinancialTools(pit_db)
    try:
        rows = tools.retrieve_for_agent(company='TEST', query='货币资金', as_of_date=BEFORE)
        assert rows
        assert {r['filing_id'] for r in rows} == {'old'}
    finally:
        tools.close()
