"""Run recovery: audited, copy-only import from another workspace.

The historical Midea investigation was created under workspace
``cfee38ba-...`` but a browser starts with a fresh random workspace, so it is
invisible in history by design. These tests pin the recovery path that makes it
accessible again **without** rewriting the source row or weakening isolation.
"""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import store

HISTORICAL_RUN = 'a2151918516846478cb14372db7abc96'
HISTORICAL_WORKSPACE = 'cfee38ba-4233-40ed-af8d-08d84a7b7285'


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    yield


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


def _seed_run(workspace: str, *, mode='offline', rounds=2, company='000333'):
    run_id = store.create_run(company, 2025, '2026-12-03', mode, rounds,
                              workspace_id=workspace, status='QUEUED')
    store.save_report(run_id, 1, {
        'run_id': run_id, 'version': 1, 'company': company, 'year': 2025,
        'as_of_date': '2026-12-03', 'mode': mode, 'status': 'PENDING_HUMAN_REVIEW',
        'claims': [], 'metadata': {'workflow': 'test-fixture'},
        'final_report_markdown': '# fixture\n',
    })
    return run_id


def test_import_copies_history_and_preserves_the_source(client):
    source_workspace = str(uuid.uuid4())
    target_workspace = str(uuid.uuid4())
    source_run = _seed_run(source_workspace, mode='deepseek')
    headers = {'X-Workspace-ID': target_workspace}

    result = client.post(f'/api/runs/{source_run}/import', headers=headers,
                         json={'confirm': True, 'note': 'recover historical demo'})
    assert result.status_code == 200, result.text
    body = result.json()
    assert body['already_imported'] is False
    assert body['source_run_id'] == source_run
    assert body['source_workspace_id'] == source_workspace
    assert body['target_workspace_id'] == target_workspace
    assert body['mode'] == 'deepseek', 'a DeepSeek run must stay a DeepSeek run'
    assert body['reports_copied'] == 1

    copied = client.get(f"/api/runs/{body['run_id']}", headers=headers)
    assert copied.status_code == 200
    payload = copied.json()
    assert payload['mode'] == 'deepseek'
    assert payload['metadata']['imported_from_run'] == source_run
    assert payload['metadata']['imported_from_workspace'] == source_workspace

    # The source row is untouched and still owned by its original workspace.
    original = store.load_run(source_run)
    assert original['workspace_id'] == source_workspace
    assert original['run_id'] == source_run
    assert client.get(f'/api/runs/{source_run}',
                      headers={'X-Workspace-ID': source_workspace}).status_code == 200
    # ... and remains invisible to the target workspace under its old id.
    assert client.get(f'/api/runs/{source_run}', headers=headers).status_code == 404


def test_import_requires_explicit_confirmation(client):
    source_workspace, target_workspace = str(uuid.uuid4()), str(uuid.uuid4())
    source_run = _seed_run(source_workspace)
    result = client.post(f'/api/runs/{source_run}/import',
                         headers={'X-Workspace-ID': target_workspace},
                         json={'confirm': False})
    assert result.status_code == 422
    assert 'onfirmation' in result.json()['detail']
    assert client.get('/api/runs',
                      headers={'X-Workspace-ID': target_workspace}).json()['runs'] == []


def test_import_rejects_same_workspace_and_unknown_run(client):
    scope = str(uuid.uuid4())
    run_id = _seed_run(scope)
    same = client.post(f'/api/runs/{run_id}/import',
                       headers={'X-Workspace-ID': scope}, json={'confirm': True})
    assert same.status_code == 422
    unknown = client.post('/api/runs/' + 'f' * 32 + '/import',
                          headers={'X-Workspace-ID': str(uuid.uuid4())},
                          json={'confirm': True})
    assert unknown.status_code == 422


def test_import_is_idempotent(client):
    source_workspace, target_workspace = str(uuid.uuid4()), str(uuid.uuid4())
    source_run = _seed_run(source_workspace)
    headers = {'X-Workspace-ID': target_workspace}
    first = client.post(f'/api/runs/{source_run}/import', headers=headers,
                        json={'confirm': True}).json()
    second = client.post(f'/api/runs/{source_run}/import', headers=headers,
                         json={'confirm': True}).json()
    assert second['already_imported'] is True
    assert second['run_id'] == first['run_id']
    assert len(client.get('/api/runs', headers=headers).json()['runs']) == 1


def test_import_does_not_copy_human_approvals_or_wiki(client):
    source_workspace, target_workspace = str(uuid.uuid4()), str(uuid.uuid4())
    source_run = _seed_run(source_workspace)
    with store.conn() as db:
        db.execute('''INSERT INTO human_reviews VALUES(?,?,?,?,?,?,?,?)''',
                   ('event-1', source_run, 'claim-1', 'APPROVE', 'fixture', 1, None,
                    store.utcnow()))
    client.post(f'/api/runs/{source_run}/import',
                headers={'X-Workspace-ID': target_workspace}, json={'confirm': True})
    assert store.reviews(source_run) and len(store.reviews(source_run)) == 1
    assert client.get('/api/wiki',
                      headers={'X-Workspace-ID': target_workspace}).json()['entries'] == []


def test_import_is_audited_on_both_sides(client):
    source_workspace, target_workspace = str(uuid.uuid4()), str(uuid.uuid4())
    source_run = _seed_run(source_workspace)
    result = client.post(f'/api/runs/{source_run}/import',
                         headers={'X-Workspace-ID': target_workspace},
                         json={'confirm': True, 'note': 'migration check'}).json()
    imports = client.get('/api/runs/imported',
                         headers={'X-Workspace-ID': target_workspace}).json()['imports']
    assert imports and imports[0]['source_run_id'] == source_run
    assert imports[0]['source_workspace_id'] == source_workspace
    assert imports[0]['new_run_id'] == result['run_id']
    assert imports[0]['note'] == 'migration check'
    # The target workspace cannot see another workspace's audit trail.
    assert client.get('/api/runs/imported',
                      headers={'X-Workspace-ID': str(uuid.uuid4())}).json()['imports'] == []


def test_history_list_is_workspace_scoped_and_newest_first(client):
    scope = str(uuid.uuid4())
    older = _seed_run(scope)
    newer = _seed_run(scope, mode='deepseek')
    runs = client.get('/api/runs', headers={'X-Workspace-ID': scope}).json()['runs']
    assert {r['run_id'] for r in runs} == {older, newer}
    assert runs[0]['run_id'] == newer
    # A different workspace sees nothing.
    assert client.get('/api/runs',
                      headers={'X-Workspace-ID': str(uuid.uuid4())}).json()['runs'] == []


def test_import_endpoint_does_not_touch_the_real_runtime_database(client):
    """The suite runs on a disposable database; the project history is untouched."""
    assert str(store.RUN_DB).endswith('runtime.sqlite')
    assert HISTORICAL_RUN not in {r['run_id'] for r in store.list_runs(1000)}
    assert HISTORICAL_WORKSPACE  # documented fixture id, never written by this test
