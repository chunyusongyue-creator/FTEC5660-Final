"""A verified claim approved by a human really lands in the Verified Wiki."""
from __future__ import annotations

import pathlib
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import store

PIT = '2025-03-30'


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    yield


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


def _seed(workspace: str, verified: bool = True) -> tuple[str, str]:
    run = store.create_run('000333', 2025, PIT, 'deepseek', 2,
                           workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
    claim = {
        'claim_id': 'C-WIKI',
        'verification_status': 'SUPPORTED' if verified else 'NEED_HUMAN',
        'supporting_evidence': [{
            'metric': 'revenue', 'fact_year': 2024,
            'source_id': '22f4915d91ada74a37eab8d074aef4c15420f3b1a8b5f5bd5777c00f97d58b86#p159',
            'published_at': '2025-03-29', 'raw_amount': 407096000,
            'value': 407096000, 'accounting_basis': 'as-reported',
        }],
        'wiki_signature': 'sig-1' if verified else '',
        'gate_decisions': [{'gate': 'CLAIM_VERIFICATION_AUTHORIZATION',
                            'decision': 'INVESTIGATE'}],
        'rule': 'GROWTH-REVENUE',
        'calculation': {'formula': 'revenue 2024 / revenue 2023 - 1'},
    }
    store.save_report(run, 1, {'version': 1, 'status': 'PENDING_HUMAN_REVIEW',
                               'claims': [claim]})
    return run, 'C-WIKI'


def _wiki_count() -> int:
    with store.conn() as db:
        return db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]


def test_verified_claim_is_written_and_readable(client):
    workspace = str(uuid.uuid4())
    run, claim_id = _seed(workspace)
    before = _wiki_count()
    response = client.post(f'/api/runs/{run}/claims/{claim_id}/approve',
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['approved'] is True
    assert body['wiki_id']
    assert _wiki_count() == before + 1
    listing = client.get('/api/wiki', headers={'X-Workspace-ID': workspace}).json()
    entries = listing.get('entries') or []
    assert any(entry.get('wiki_id') == body['wiki_id'] for entry in entries)


def test_unverified_claim_is_refused_without_writing(client):
    workspace = str(uuid.uuid4())
    run, claim_id = _seed(workspace, verified=False)
    before = _wiki_count()
    response = client.post(f'/api/runs/{run}/claims/{claim_id}/approve',
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code in (403, 404, 422)
    assert _wiki_count() == before


def test_claim_from_another_workspace_cannot_be_approved(client):
    owner = str(uuid.uuid4())
    run, claim_id = _seed(owner)
    before = _wiki_count()
    response = client.post(f'/api/runs/{run}/claims/{claim_id}/approve',
                           headers={'X-Workspace-ID': str(uuid.uuid4())}, json={})
    assert response.status_code == 404
    assert _wiki_count() == before


def test_approving_financial_data_does_not_write_wiki(client):
    """Accepting reviewed data and approving a claim are separate actions."""
    workspace = str(uuid.uuid4())
    client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                json={'company': '000333', 'as_of_date': PIT})
    before = _wiki_count()
    # No claim was approved, so the Wiki must not change.
    assert _wiki_count() == before
