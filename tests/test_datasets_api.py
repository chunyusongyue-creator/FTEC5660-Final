"""Datasets endpoint must tolerate an older workspace schema and first-load races."""
from __future__ import annotations

import concurrent.futures
import sqlite3
import threading
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import review, store


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    from app import app
    return TestClient(app)


def _accept(client, workspace, session):
    response = client.post(f"/api/review/sessions/{session['session_id']}/decision",
                           headers={'X-Workspace-ID': workspace},
                           json={'decision': 'ACCEPT', 'reviewer': 'qa',
                                 'confirmation': {
                                     'reviewed_issues': [i['issue_id']
                                                         for i in session['issues']],
                                     'reviewed_evidence': True}})
    assert response.status_code == 200, response.text
    return response.json()


def test_datasets_returns_an_empty_list_on_a_fresh_database(client):
    workspace = str(uuid.uuid4())
    response = client.get('/api/review/datasets', headers={'X-Workspace-ID': workspace})
    assert response.status_code == 200
    assert response.json()['datasets'] == []


def test_datasets_tolerates_a_database_without_optional_columns(client):
    """A workspace created by an older build lacks snapshot/quality columns."""
    with store.conn() as db:
        db.execute('''CREATE TABLE financial_reviews(
            session_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, company TEXT NOT NULL,
            as_of_date TEXT NOT NULL, years TEXT NOT NULL, status TEXT NOT NULL,
            data_version INTEGER NOT NULL DEFAULT 1, source_fingerprint TEXT,
            issues TEXT, screening TEXT, reviewer TEXT, decision TEXT, decision_at TEXT,
            confirmation TEXT, model_payload TEXT, model_version TEXT, run_id TEXT,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')
        db.execute('''INSERT INTO financial_reviews VALUES(
            'fr-old','{ws}','000333','2026-12-03','[2026]','SCREENED',1,'abc',
            '[]','{{}}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,'2026-01-01','2026-01-01')'''
                   .format(ws=str(uuid.uuid4()) if False else str(uuid.uuid4())))
    workspace = str(uuid.uuid4())
    with store.conn() as db:
        db.execute("UPDATE financial_reviews SET workspace_id=? WHERE session_id='fr-old'",
                   (workspace,))
    response = client.get('/api/review/datasets', headers={'X-Workspace-ID': workspace})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload['datasets'] and payload['datasets'][0]['session_id'] == 'fr-old'
    assert payload['datasets'][0]['model_ready'] is False


def test_datasets_reports_blocked_reason_for_incomplete_review(client, tmp_path):
    workspace = str(uuid.uuid4())
    session = review.create_session(workspace, '000333', '2026-12-03')
    response = client.get('/api/review/datasets', headers={'X-Workspace-ID': workspace})
    entry = next(item for item in response.json()['datasets']
                 if item['session_id'] == session['session_id'])
    assert entry['model_ready'] is False
    assert entry['status'] == review.STATUS_SCREENED
    assert entry['blocked_reason'] == f'STATUS_{review.STATUS_SCREENED}'


def test_datasets_is_ready_for_an_accepted_run_linked_session(client):
    """Acceptance plus a linked run keeps the dataset selectable and BLOCKED before."""
    workspace = str(uuid.uuid4())
    run = store.create_run('000333', 2025, '2026-12-03', 'offline', 1,
                           workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': workspace},
                          json={'company': '000333', 'as_of_date': '2026-12-03',
                                'run_id': run}).json()
    assert session['run_id'] == run

    blocked = client.get('/api/review/datasets',
                         headers={'X-Workspace-ID': workspace}).json()['datasets'][0]
    assert blocked['model_ready'] is False
    assert blocked['blocked_reason'] == f'STATUS_{review.STATUS_SCREENED}'

    _accept(client, workspace, session)
    ready = client.get('/api/review/datasets',
                       headers={'X-Workspace-ID': workspace}).json()['datasets'][0]
    assert ready['status'] == review.STATUS_ACCEPTED
    assert ready['model_ready'] is True
    assert ready['reviewer'] == 'qa'
    assert ready['decision_at']


def test_datasets_are_scoped_to_the_requesting_workspace(client):
    owner = str(uuid.uuid4())
    session = client.post('/api/review/sessions', headers={'X-Workspace-ID': owner},
                          json={'company': '000333', 'as_of_date': '2026-12-03'}).json()
    _accept(client, owner, session)
    intruder = str(uuid.uuid4())
    listing = client.get('/api/review/datasets',
                         headers={'X-Workspace-ID': intruder}).json()
    assert listing['datasets'] == []


def test_concurrent_first_load_never_returns_500(client):
    """The browser fires /sessions and /datasets together on a pristine database."""
    workspace = str(uuid.uuid4())
    paths = ['/api/review/sessions', '/api/review/datasets'] * 2
    barrier = threading.Barrier(len(paths))

    def call(path):
        barrier.wait(timeout=15)
        return path, client.get(path, headers={'X-Workspace-ID': workspace})

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(paths)) as pool:
        results = [future.result() for future in
                   [pool.submit(call, path) for path in paths]]
    failures = [(path, response.status_code, response.text)
                for path, response in results if response.status_code != 200]
    assert not failures, failures
    datasets = next(response.json() for path, response in results
                    if path == '/api/review/datasets')
    assert datasets['datasets'] == []


class _Rows:
    """The stale column list a losing migrator has already read."""

    def __init__(self, rows):
        self._rows = rows

    def __iter__(self):
        return iter(self._rows)


class _StaleSchemaConnection:
    """Make the first column read lose the race, exactly as two requests can.

    On the first ``PRAGMA table_info`` the real rows are captured, then a second
    connection adds ``manifest_json`` (the competing request), and only then is the
    stale list returned. The following ``ALTER`` therefore sees a duplicate column.
    """

    def __init__(self, connection, path, state):
        self._connection = connection
        self._path = path
        self._state = state

    def execute(self, sql, parameters=()):
        cursor = self._connection.execute(sql, parameters)
        if not self._state['armed'] and 'PRAGMA table_info(financial_reviews)' in sql:
            self._state['armed'] = True
            rows = cursor.fetchall()
            with sqlite3.connect(self._path) as rival:
                rival.execute(
                    'ALTER TABLE financial_reviews ADD COLUMN manifest_json TEXT')
            return _Rows(rows)
        return cursor

    def executescript(self, script):
        return self._connection.executescript(script)

    def __enter__(self):
        self._connection.__enter__()
        return self

    def __exit__(self, *exc_info):
        return self._connection.__exit__(*exc_info)


def test_datasets_survives_a_competing_schema_migration(client, monkeypatch):
    review.init()
    with store.conn() as db:
        db.execute('ALTER TABLE financial_reviews DROP COLUMN manifest_json')
    state = {'armed': False}
    real_conn = store.conn

    def stale_conn(path=None):
        return _StaleSchemaConnection(real_conn(path), str(path or store.RUN_DB), state)

    monkeypatch.setattr(store, 'conn', stale_conn)
    workspace = str(uuid.uuid4())
    response = client.get('/api/review/datasets', headers={'X-Workspace-ID': workspace})
    assert response.status_code == 200, response.text
    assert response.json()['datasets'] == []
    assert state['armed'] is True
    with store.conn() as db:
        columns = {row[1] for row in db.execute(
            'PRAGMA table_info(financial_reviews)')}
    assert 'manifest_json' in columns
