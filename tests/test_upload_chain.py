"""Upload boundary and workspace dataset selection."""
from __future__ import annotations

import pathlib
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import review, store

PDF = pathlib.Path('data/uploads/final/midea_2026_q3.pdf')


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


def test_known_pdf_cannot_be_re_registered_with_other_metadata(client):
    """An already-indexed disclosure must never be overwritten by an upload."""
    if not PDF.exists():
        pytest.skip('the source PDF is not present in this environment')
    workspace = str(uuid.uuid4())
    with PDF.open('rb') as handle:
        response = client.post(
            '/api/filings/upload',
            headers={'X-Workspace-ID': workspace},
            files={'file': ('midea_2026_q3.pdf', handle, 'application/pdf')},
            data={'company': '000333', 'report_year': '2026', 'kind': 'annual',
                  'published_at': '2026-10-30'})
    assert response.status_code == 422
    assert 'Conflicting metadata' in response.json()['detail']


def test_upload_rejects_a_non_pdf(client):
    workspace = str(uuid.uuid4())
    response = client.post(
        '/api/filings/upload',
        headers={'X-Workspace-ID': workspace},
        files={'file': ('notes.txt', b'not a pdf', 'text/plain')},
        data={'company': '000333', 'report_year': '2026', 'kind': 'annual',
              'published_at': '2026-10-30'})
    assert response.status_code == 415


def test_workspace_dataset_is_reviewable_and_not_the_bundle(client):
    workspace = str(uuid.uuid4())
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': '2026-12-03'})
    assert session.status_code == 200, session.text
    payload = session.json()
    assert payload['data_path'].endswith('research.db')
    assert str(workspace) in str(payload['data_path'])
    assert 2025 in [int(year) for year in payload['years']]
    assert payload['status'] in (review.STATUS_SCREENED,
                                 review.STATUS_AWAITING_SUPPLEMENT)


def test_workspace_without_filings_is_blocked_not_faked(client, tmp_path, monkeypatch):
    """An empty workspace has no disclosure to review, so nothing is invented."""
    workspace = str(uuid.uuid4())
    from src.agentic.data_scope import _folder
    target = _folder(workspace) / 'research.db'
    target.parent.mkdir(parents=True, exist_ok=True)
    import sqlite3
    connection = sqlite3.connect(target)
    connection.execute('CREATE TABLE filings(id TEXT, company TEXT, year INTEGER, '
                       'kind TEXT, published_at TEXT, path TEXT, sha256 TEXT)')
    connection.commit()
    connection.close()
    response = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                           json={'company': '000333', 'as_of_date': '2026-12-03'})
    assert response.status_code == 422
    assert 'No annual report' in response.json()['detail']
