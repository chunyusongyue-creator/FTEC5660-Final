"""Historical RAG must merge equivalent findings without merging provenance."""
from __future__ import annotations

import uuid

import pytest

from src.agentic import hint_rag, store


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    hint_rag.init_schema()
    yield


def _hint(workspace, run_id, summary='Cash conversion gap repeats in successive runs',
          metric='operating_cash_flow', fiscal_year=2025, as_of='2026-06-01'):
    return hint_rag.propose_hint(
        workspace_id=workspace, hint_type='KNOWN_FAILURE_MODE',
        status='VERIFIED_PENDING_HUMAN_APPROVAL', summary=summary,
        company='000333', fiscal_year=fiscal_year, metric=metric,
        investigation_type='cash_conversion', source_run_id=run_id,
        source_claim_id='C-' + run_id, source_as_of_date=as_of)


def test_equivalent_hints_merge_and_preserve_all_run_ids():
    workspace = str(uuid.uuid4())
    _hint(workspace, 'run-a')
    _hint(workspace, 'run-b')
    _hint(workspace, 'run-c')
    raw = hint_rag.list_hints(workspace_id=workspace)
    assert len(raw) == 3  # original history rows are retained
    merged = hint_rag.list_hints(workspace_id=workspace, dedupe=True)
    assert len(merged) == 1
    assert set(merged[0]['source_run_ids']) == {'run-a', 'run-b', 'run-c'}
    safe = hint_rag.build_safe_rag_hints(merged)
    assert len(safe) == 1
    assert set(safe[0]['source_run_ids']) == {'run-a', 'run-b', 'run-c'}
    assert safe[0]['ground_truth_allowed'] is False
    assert safe[0]['numeric_verification_allowed'] is False


def test_retrieval_deduplicates_and_does_not_truthify():
    workspace = str(uuid.uuid4())
    for index in range(5):
        _hint(workspace, f'run-{index}')
    result = hint_rag.retrieve_hints(workspace_id=workspace, company='000333',
                                     investigation_type='cash_conversion',
                                     as_of_date='2026-12-31', top_k=5)
    summaries = [item['summary'] for item in result['hints']]
    assert len(summaries) == len(set(summaries)) == 1
    assert len(result['hints'][0]['source_run_ids']) == 5


def test_materially_different_hints_are_not_merged():
    workspace = str(uuid.uuid4())
    _hint(workspace, 'run-a', summary='Cash conversion gap', metric='operating_cash_flow',
          fiscal_year=2025)
    _hint(workspace, 'run-b', summary='Inventory build at a different year',
          metric='inventory', fiscal_year=2024)
    _hint(workspace, 'run-c', summary='Cash conversion gap', metric='operating_cash_flow',
          fiscal_year=2024)
    merged = hint_rag.list_hints(workspace_id=workspace, dedupe=True)
    assert len(merged) == 3


def test_hints_are_point_in_time_bounded():
    workspace = str(uuid.uuid4())
    _hint(workspace, 'run-future', as_of='2026-06-01')
    early = hint_rag.retrieve_hints(workspace_id=workspace, company='000333',
                                    as_of_date='2025-12-31')
    assert early['hints'] == []
    later = hint_rag.retrieve_hints(workspace_id=workspace, company='000333',
                                    as_of_date='2026-12-31')
    assert len(later['hints']) == 1
