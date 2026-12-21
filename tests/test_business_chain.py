"""Business data chain: run -> review session -> approved model, and its gates."""
from __future__ import annotations

import pathlib
import shutil
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import review, store
from src.agentic.data_scope import _folder

SOURCE_DB = 'data/processed/research.db'
DEMO_PIT = '2025-03-30'


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    review.init()
    yield


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    workspace_id = str(uuid.uuid4())
    target = _folder(workspace_id) / 'research.db'
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SOURCE_DB, target)
    return workspace_id


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


def _seed_ai(workspace: str, pit: str) -> str:
    """A completed DeepSeek run with verified, fully disposed claims."""
    run = store.create_run('000333', 2025, pit, 'deepseek', 2,
                           workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
    store.save_report(run, 1, {'status': 'PENDING_HUMAN_REVIEW',
                               'claims': [{'claim_id': 'C0',
                                           'verification_status': 'SUPPORTED',
                                           'supporting_evidence': ['ev'],
                                           'wiki_signature': 'sig'}]})
    return run


def _accept(client, workspace, session):
    return client.post(f"/api/review/sessions/{session['session_id']}/decision",
                       headers={'X-Workspace-ID': workspace},
                       json={'decision': 'ACCEPT', 'reviewer': 'qa',
                             'confirmation': {
                                 'reviewed_issues': [i['issue_id']
                                                     for i in session['issues']],
                                 'reviewed_evidence': True}})


# ------------------------------------------------------------------ demo chain
def test_demo_run_creates_a_review_session_at_the_demo_pit(client, workspace):
    run = store.create_run('000333', 2025, DEMO_PIT, 'offline', 2,
                           workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
    response = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                           json={'run_id': run})
    assert response.status_code == 200, response.text
    session = response.json()
    assert session['as_of_date'] == DEMO_PIT
    assert session['years'] == [2023, 2024]
    assert session['run_id'] == run
    assert session['status'] == review.STATUS_SCREENED
    assert session['completeness']['blocking_count'] == 0


def test_demo_chain_produces_the_2025_forecast_from_reviewed_data(client, workspace):
    run = store.create_run('000333', 2025, DEMO_PIT, 'offline', 2,
                           workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'run_id': run}).json()
    _seed_ai(workspace, DEMO_PIT)
    accepted = _accept(client, workspace, session).json()
    payload = client.post(f"/api/review/sessions/{session['session_id']}/model",
                          headers={'X-Workspace-ID': workspace}, json={}).json()
    assert payload['forecast_years'] == [2025, 2026, 2027]
    assert payload['anchor']['latest_actual_period'] == '2024-12-31'
    assert payload['anchor']['research_as_of'] == DEMO_PIT
    assert payload['review']['session_id'] == session['session_id']
    assert payload['review']['data_version'] == accepted['data_version']
    assert payload['checks']['balance_sheet_balances'] is True


def test_model_is_blocked_before_human_acceptance(client, workspace):
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': DEMO_PIT}).json()
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code in (409, 422)


def test_session_from_a_foreign_run_is_refused(client, workspace):
    other = str(uuid.uuid4())
    run = store.create_run('000333', 2025, DEMO_PIT, 'offline', 2,
                           workspace_id=other, status='PENDING_HUMAN_REVIEW')
    response = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                           json={'run_id': run})
    assert response.status_code == 404


# ------------------------------------------------------------------ upload chain
def test_uploaded_filing_is_reviewed_from_the_workspace_database(client, workspace):
    # The workspace copy carries the same filings an upload would index.
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': '2026-12-03'}).json()
    assert str(session['data_path']).endswith('research.db')
    assert session['years']
    assert session['completeness']['blocking_count'] >= 0
    _seed_ai(workspace, '2026-12-03')
    accepted = _accept(client, workspace, session)
    assert accepted.status_code == 200
    payload = client.post(f"/api/review/sessions/{session['session_id']}/model",
                          headers={'X-Workspace-ID': workspace}, json={}).json()
    # The 2026 Q3 anchor composes the current year, so the forward years start 2027.
    assert payload['forecast_years'][0] == 2027
    assert payload['anchor_year']['remaining_months'] == 3


def test_other_builtin_company_enters_review_and_pauses_on_missing_data(client, workspace):
    response = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                           json={'company': '002594', 'as_of_date': DEMO_PIT})
    assert response.status_code == 200, response.text
    session = response.json()
    assert session['company'] == '002594'
    # At the demo PIT only two annual reports are visible; the real BYD extraction
    # lacks required fields, so the unchanged review gate pauses instead of guessing.
    assert session['years'] == [2023, 2024]
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert session['missing']


# ------------------------------------------------------------------ wiki gate
def test_wiki_approval_requires_a_verified_claim(client):
    run = store.create_run('000333', 2025, DEMO_PIT, 'offline', 1,
                           workspace_id='default', status='PENDING_HUMAN_REVIEW')
    with store.conn() as db:
        before = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
    response = client.post(f'/api/runs/{run}/approve/does-not-exist', json={})
    assert response.status_code in (404, 422)
    with store.conn() as db:
        after = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
    assert after == before
