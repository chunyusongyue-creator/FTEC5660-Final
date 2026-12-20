"""A real (offline) investigation claim travels to the Verified Wiki end to end."""
from __future__ import annotations

import pathlib
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import store
from src.agentic.workflow import Investigation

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


def _investigate(workspace: str) -> tuple[str, list[dict]]:
    payload = Investigation().run('000333', 2025, PIT, mode='offline', max_rounds=2,
                                  workspace_id=workspace)
    report = store.get_report(payload['run_id'])
    return payload['run_id'], list(report.get('claims') or [])


def _approvable(claims: list[dict]) -> dict | None:
    for claim in claims:
        if (claim.get('verification_status') in ('SUPPORTED', 'EXPLAINED_DIFFERENCE')
                and claim.get('supporting_evidence') and claim.get('wiki_signature')
                and (claim.get('gate_decisions') or [])):
            return claim
    return None


def test_real_claim_is_approved_written_and_reusable(client):
    workspace = str(uuid.uuid4())
    run, claims = _investigate(workspace)
    claim = _approvable(claims)
    assert claim, 'the offline investigation should produce an approvable claim'
    with store.conn() as db:
        before = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
    response = client.post(f"/api/runs/{run}/claims/{claim['claim_id']}/approve",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['approved'] is True and body['wiki_id']
    with store.conn() as db:
        after = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
        saved = db.execute('SELECT wiki_id,workspace_id FROM wiki_entries WHERE wiki_id=?',
                           (body['wiki_id'],)).fetchone()
    assert after == before + 1
    assert saved and saved['workspace_id'] == workspace
    listing = client.get('/api/wiki', headers={'X-Workspace-ID': workspace}).json()
    assert any(entry.get('wiki_id') == body['wiki_id']
               for entry in (listing.get('entries') or []))

    # The stored entry carries a validity date at or before the research PIT, which
    # is what makes it reusable by later investigations under the same boundary.
    with store.conn() as db:
        row = db.execute('SELECT valid_as_of, workspace_id, company FROM wiki_entries '
                         'WHERE wiki_id=?', (body['wiki_id'],)).fetchone()
    assert row is not None
    assert str(row['valid_as_of']) <= PIT
    assert row['workspace_id'] == workspace and row['company'] == '000333'


def test_data_acceptance_never_writes_wiki(client):
    workspace = str(uuid.uuid4())
    with store.conn() as db:
        before = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': PIT}).json()
    client.post(f"/api/review/sessions/{session['session_id']}/decision",
                headers={'X-Workspace-ID': workspace},
                json={'decision': 'ACCEPT', 'reviewer': 'qa',
                      'confirmation': {
                          'reviewed_issues': [i['issue_id'] for i in session['issues']],
                          'reviewed_evidence': True}})
    with store.conn() as db:
        after = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
    assert after == before
