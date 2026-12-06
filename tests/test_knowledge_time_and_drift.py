"""Knowledge cannot travel back in time, and changed data invalidates a review."""
from __future__ import annotations

import datetime
import pathlib
import sqlite3
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import review, store
from src.agentic.data_scope import _folder

PIT = '2025-03-30'
TODAY = datetime.date.today().isoformat()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    review.init()
    yield


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


def _workspace_with_data(tmp_path) -> str:
    workspace = str(uuid.uuid4())
    import shutil
    target = _folder(workspace) / 'research.db'
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile('data/processed/research.db', target)
    return workspace


# ---------------------------------------------------------------- time travel
def test_method_memory_is_invisible_before_its_approval():
    with store.conn() as db:
        db.execute('''INSERT INTO memories
            (memory_id,anomaly_type,method,failure_pattern,source_run,source_claim,
             approved_at,valid_as_of,workspace_id)
            VALUES(?,?,?,?,?,?,?,?,?)''',
                   ('m1', 'GROWTH', 'method text', 'pattern', 'run-1', 'c1',
                    TODAY + 'T10:00:00', PIT, 'ws-1'))
    # A historical query at the evidence date must not see a later approval.
    assert store.memories('GROWTH', PIT, workspace_id='ws-1') == []
    # A query on the approval date may use it.
    assert len(store.memories('GROWTH', TODAY, workspace_id='ws-1')) == 1


def test_wiki_entry_is_invisible_before_approval():
    with store.conn() as db:
        db.execute('''INSERT INTO wiki_entries
            (wiki_id,workspace_id,kind,anomaly_type,source_run,source_claim,
             source_version,signature,snapshot,method,approved_at,valid_as_of,status,
             company,source_signature)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                   ('w1', 'ws-1', 'FACT', 'GROWTH', 'run-1', 'c1', 1, 'sig-x', '{}',
                    'method', TODAY + 'T10:00:00', PIT, 'ACTIVE', '000333', 'src'))
    assert store.wiki_lookup('sig-x', PIT, workspace_id='ws-1') is None
    assert store.wiki_lookup('sig-x', TODAY, workspace_id='ws-1') is not None


# ---------------------------------------------------------------- data drift
def test_changed_data_invalidates_the_accepted_review(client, tmp_path):
    workspace = _workspace_with_data(tmp_path)
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': PIT}).json()
    client.post(f"/api/review/sessions/{session['session_id']}/decision",
                headers={'X-Workspace-ID': workspace},
                json={'decision': 'ACCEPT', 'reviewer': 'qa',
                      'confirmation': {
                          'reviewed_issues': [i['issue_id'] for i in session['issues']],
                          'reviewed_evidence': True}})
    # A later filing for an input year appears after acceptance, so the extracted
    # statements no longer match what the reviewer approved.
    target = _folder(workspace) / 'research.db'
    connection = sqlite3.connect(target)
    connection.execute(
        "INSERT INTO filings VALUES(?,?,?,?,?,?,?)",
        ('restated-2024', '000333', 2024, 'annual', '2025-03-30', 'x.pdf',
         'restated-2024'))
    connection.commit()
    connection.close()
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code in (409, 422)
    detail = response.json()['detail']
    assert 'snapshot' in str(detail).lower() or 'changed' in str(detail).lower()
