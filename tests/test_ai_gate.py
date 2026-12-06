"""Formal modelling is gated on a real, verified AI investigation."""
from __future__ import annotations

import json
import pathlib
import shutil
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import review, store
from src.agentic.data_scope import _folder

SOURCE_DB = 'data/processed/research.db'
PIT = '2025-03-30'


@pytest.fixture(autouse=True)
def _enable_gate(monkeypatch):
    # The gate is on by default in production; the data-layer suite switches it off,
    # so these tests switch it back on explicitly.
    monkeypatch.setenv('ALPHA_REQUIRE_AI_REVIEW', '1')


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    review.init()
    yield


@pytest.fixture
def workspace():
    workspace_id = str(uuid.uuid4())
    target = _folder(workspace_id) / 'research.db'
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SOURCE_DB, target)
    return workspace_id


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


def _session(client, workspace):
    created = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': PIT}).json()
    client.post(f"/api/review/sessions/{created['session_id']}/decision",
                headers={'X-Workspace-ID': workspace},
                json={'decision': 'ACCEPT', 'reviewer': 'qa',
                      'confirmation': {
                          'reviewed_issues': [i['issue_id'] for i in created['issues']],
                          'reviewed_evidence': True}})
    return created


def _seed_ai(workspace, statuses):
    run = store.create_run('000333', 2025, PIT, 'deepseek', 2,
                           workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
    claims = [{'claim_id': f'C{i}', 'verification_status': status,
               'supporting_evidence': ['ev'], 'wiki_signature': 'sig'}
              for i, status in enumerate(statuses)]
    store.save_report(run, 1, {'status': 'PENDING_HUMAN_REVIEW', 'claims': claims})
    return run


def test_model_refused_without_any_ai_investigation(client, workspace):
    session = _session(client, workspace)
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 409
    detail = response.json()['detail']
    assert detail['code'] == 'AI_REVIEW_REQUIRED'
    assert 'DeepSeek' in ' '.join(detail['reasons'])


def test_offline_rule_run_cannot_authorise_the_model(client, workspace):
    store.create_run('000333', 2025, PIT, 'offline', 2, workspace_id=workspace,
                     status='PENDING_HUMAN_REVIEW')
    session = _session(client, workspace)
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 409
    assert response.json()['detail']['code'] == 'AI_REVIEW_REQUIRED'


def test_ai_run_without_a_report_is_refused(client, workspace):
    store.create_run('000333', 2025, PIT, 'deepseek', 2, workspace_id=workspace,
                     status='PENDING_HUMAN_REVIEW')
    session = _session(client, workspace)
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 409
    assert response.json()['detail']['code'] in ('AI_REVIEW_REQUIRED',
                                                 'AI_REVIEW_INCOMPLETE')


def test_pending_ai_claims_block_the_model(client, workspace):
    _seed_ai(workspace, ['SUPPORTED', 'NEED_HUMAN'])
    session = _session(client, workspace)
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 409
    detail = response.json()['detail']
    assert detail['code'] == 'AI_CLAIMS_PENDING'


def test_insufficient_or_not_testable_claims_block_the_model(client, workspace):
    for status in ('INSUFFICIENT', 'UNRESOLVED_DISCLOSURE_CONFLICT', 'NOT_TESTABLE'):
        _seed_ai(workspace, ['SUPPORTED', status])
        session = _session(client, workspace)
        response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                               headers={'X-Workspace-ID': workspace}, json={})
        assert response.status_code == 409, (status, response.text)
        assert response.json()['detail']['code'] == 'AI_CLAIMS_PENDING'


def test_disposed_claims_allow_the_formal_model(client, workspace):
    run = _seed_ai(workspace, ['SUPPORTED', 'NEED_HUMAN'])
    session = _session(client, workspace)
    # The pending claim must carry a recorded human disposition.
    with store.conn() as db:
        db.execute('''INSERT INTO human_reviews
            (event_id,run_id,claim_id,action,reason,previous_version,next_version,
             created_at) VALUES(?,?,?,?,?,?,?,?)''',
                   ('ev-1', run, 'C1', 'APPROVED', 'accepted by analyst', 1, 1,
                    '2026-01-01T00:00:00Z'))
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['forecast_years'][0] == 2025
    assert payload['review']['session_id'] == session['session_id']


def test_ai_run_from_another_pit_does_not_unlock_the_model(client, workspace):
    store.create_run('000333', 2025, '2026-12-03', 'deepseek', 2,
                     workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
    session = _session(client, workspace)
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 409


def test_gate_does_not_borrow_another_run(client, workspace):
    """A session linked to run A cannot be unlocked by a better run B."""
    run_a = store.create_run('000333', 2025, PIT, 'offline', 2,
                             workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'run_id': run_a}).json()
    client.post(f"/api/review/sessions/{session['session_id']}/decision",
                headers={'X-Workspace-ID': workspace},
                json={'decision': 'ACCEPT', 'reviewer': 'qa',
                      'confirmation': {
                          'reviewed_issues': [i['issue_id'] for i in session['issues']],
                          'reviewed_evidence': True}})
    # A different, fully verified DeepSeek run exists for the same company and PIT.
    _seed_ai(workspace, ['SUPPORTED'])
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 409
    assert response.json()['detail']['code'] == 'AI_REVIEW_MISMATCH'
