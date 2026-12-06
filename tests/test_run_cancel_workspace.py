"""Run cancellation: workspace boundary and status contract."""
from __future__ import annotations

import pathlib
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    from app import app
    return TestClient(app)


def _run(workspace: str, status: str = 'RUNNING') -> str:
    run_id = store.create_run('000333', 2025, '2026-12-03', 'offline', 2,
                              workspace_id=workspace, status=status)
    return run_id


def _cancel(client, run_id: str, workspace: str | None):
    headers = {'X-Workspace-ID': workspace} if workspace else {}
    return client.post(f'/api/runs/{run_id}/cancel', headers=headers)


def test_same_workspace_running_run_can_be_cancelled(client):
    workspace = str(uuid.uuid4())
    run_id = _run(workspace, 'RUNNING')
    response = _cancel(client, run_id, workspace)
    assert response.status_code == 200
    assert response.json()['cancel_requested'] is True


def test_same_workspace_queued_run_can_be_cancelled(client):
    workspace = str(uuid.uuid4())
    run_id = _run(workspace, 'QUEUED')
    assert _cancel(client, run_id, workspace).status_code == 200


def test_finished_run_returns_409_with_the_documented_message(client):
    workspace = str(uuid.uuid4())
    run_id = _run(workspace, 'PENDING_HUMAN_REVIEW')
    response = _cancel(client, run_id, workspace)
    assert response.status_code == 409
    assert response.json()['detail'] == (
        'Only queued/running investigations can be cancelled')


def test_repeat_cancel_is_a_state_conflict(client):
    workspace = str(uuid.uuid4())
    run_id = _run(workspace, 'CANCELLED')
    response = _cancel(client, run_id, workspace)
    assert response.status_code == 409
    assert 'Only queued/running' in response.json()['detail']


def test_other_workspace_is_hidden_as_404(client):
    owner = str(uuid.uuid4())
    intruder = str(uuid.uuid4())
    run_id = _run(owner, 'RUNNING')
    response = _cancel(client, run_id, intruder)
    assert response.status_code == 404
    assert response.json()['detail'] == 'Investigation not found in this workspace'
    # The owner's run must be untouched by the rejected attempt.
    assert store.load_run(run_id)['cancel_requested'] in (0, None)


def test_default_workspace_cannot_cancel_a_uuid_workspace_run(client):
    owner = str(uuid.uuid4())
    run_id = _run(owner, 'RUNNING')
    response = client.post(f'/api/runs/{run_id}/cancel')  # no header -> 'default'
    assert response.status_code == 404


def test_unknown_run_is_404(client):
    workspace = str(uuid.uuid4())
    response = _cancel(client, 'does-not-exist-run', workspace)
    assert response.status_code == 404


def test_empty_run_id_never_matches_the_cancel_route(client):
    workspace = str(uuid.uuid4())
    response = _cancel(client, '', workspace)
    assert response.status_code in (404, 405)
    assert 'cancel_requested' not in response.text


def test_cancel_does_not_affect_other_workspace_runs(client):
    first, second = str(uuid.uuid4()), str(uuid.uuid4())
    run_a = _run(first, 'RUNNING')
    run_b = _run(second, 'RUNNING')
    assert _cancel(client, run_a, first).status_code == 200
    assert not store.load_run(run_b).get('cancel_requested')
    assert _cancel(client, run_b, second).status_code == 200


def test_invalid_workspace_header_is_rejected(client):
    workspace = str(uuid.uuid4())
    run_id = _run(workspace, 'RUNNING')
    response = client.post(f'/api/runs/{run_id}/cancel',
                           headers={'X-Workspace-ID': 'not-a-uuid'})
    assert response.status_code == 400
