"""Reviewed-dataset to model binding, through the real API."""
from __future__ import annotations

import datetime
import pathlib
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import review, store
from src.agentic.data_scope import _folder
from tests.fixtures.make_supplement_db import build

DB = 'data/processed/research.db'
AS_OF = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    review.init()
    yield


@pytest.fixture
def workspace(tmp_path):
    workspace_id = str(uuid.uuid4())
    source = build(tmp_path / 'data' / 'research.db', pathlib.Path(DB), keep_capex=True)
    target = _folder(workspace_id) / 'research.db'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(source.read_bytes())
    return workspace_id


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


def _accept(client, workspace, session):
    return client.post(f"/api/review/sessions/{session['session_id']}/decision",
                       headers={'X-Workspace-ID': workspace},
                       json={'decision': 'ACCEPT', 'reviewer': 'qa',
                             'confirmation': {
                                 'reviewed_issues': [i['issue_id']
                                                     for i in session['issues']],
                                 'reviewed_evidence': True}}).json()


def test_dataset_is_ready_only_after_human_acceptance(client, workspace):
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': AS_OF}).json()
    before = client.get('/api/review/datasets', headers={'X-Workspace-ID': workspace}).json()
    entry = next(item for item in before['datasets']
                 if item['session_id'] == session['session_id'])
    assert entry['model_ready'] is False
    assert entry['blocked_reason'] and entry['blocked_reason'].startswith('STATUS_')

    _accept(client, workspace, session)
    after = client.get('/api/review/datasets', headers={'X-Workspace-ID': workspace}).json()
    entry = next(item for item in after['datasets']
                 if item['session_id'] == session['session_id'])
    assert entry['model_ready'] is True
    assert entry['reviewer'] == 'qa'
    assert entry['data_version'] >= 1


def test_model_uses_the_reviewed_dataset_version(client, workspace):
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': AS_OF}).json()
    accepted = _accept(client, workspace, session)
    payload = client.post(f"/api/review/sessions/{session['session_id']}/model",
                          headers={'X-Workspace-ID': workspace}, json={}).json()
    assert payload['review']['session_id'] == session['session_id']
    assert payload['review']['data_version'] == accepted['data_version']
    assert payload['review']['snapshot_manifest_hash'] == \
        accepted['snapshot']['manifest_hash']
    assert payload['review']['source_fingerprint'] == \
        accepted['source_fingerprint']


def test_blocked_dataset_cannot_produce_a_model(client, tmp_path):
    # Build a workspace whose 2024 report genuinely lacks capex, so completeness
    # blocks the session for a real reason rather than a date artefact.
    workspace = str(uuid.uuid4())
    source = build(tmp_path / 'blocked' / 'research.db', pathlib.Path(DB))
    target = _folder(workspace) / 'research.db'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(source.read_bytes())
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': AS_OF}).json()
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code in (409, 422)


def test_datasets_do_not_leak_across_workspaces(client, workspace):
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': AS_OF}).json()
    _accept(client, workspace, session)
    other = str(uuid.uuid4())
    listing = client.get('/api/review/datasets', headers={'X-Workspace-ID': other}).json()
    assert all(item['session_id'] != session['session_id']
               for item in listing['datasets'])


def test_generated_model_is_not_the_fixed_demo(client, workspace):
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': AS_OF}).json()
    _accept(client, workspace, session)
    payload = client.post(f"/api/review/sessions/{session['session_id']}/model",
                          headers={'X-Workspace-ID': workspace}, json={}).json()
    demo = client.get('/api/model/000333?mode=fixed_demo').json()
    # The reviewed session is anchored on the workspace PIT, not the demo window.
    assert payload['anchor']['research_as_of'] == AS_OF
    assert demo['anchor']['research_as_of'] != AS_OF
    assert payload['forecast_years'] != demo['forecast_years']
