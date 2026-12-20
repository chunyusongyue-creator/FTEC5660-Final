"""AI-Assisted forecast budget, retry, status and native Replay regression tests.

All provider calls in this module are local fakes. They verify the bounded retry
state machine, request budgets, persistence, API failure statuses, review gates and
the native Replay export/import path without using a paid model.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.agentic import model as agentic_model
from src.agentic import store
from src.finance import ai_assumptions, ai_forecast_llm, model, modes

ROOT = Path(__file__).resolve().parents[1]
DB_SOURCE = ROOT / 'data' / 'processed' / 'research.db'
ARCHIVE = ROOT / 'docs' / 'acceptance_artifacts' / 'G_ai_proposals.json'
PIT = modes.DEMO_PIT
COMPANY = modes.DEMO_COMPANY


class ProviderStatusError(Exception):
    def __init__(self, status_code: int):
        super().__init__(f'simulated provider status {status_code}')
        self.status_code = status_code


def _proposal(db, *, driver='revenue_growth', year=2025, proposed=0.05,
              direction='UP', rationale='Evidence-backed assumption.'):
    evidence = ai_assumptions.evidence_index(COMPANY, PIT, db)
    return {'driver': driver, 'year': year, 'proposed': proposed,
            'direction': direction, 'rationale': rationale,
            'evidence_ids': [sorted(evidence)[0]], 'confidence': 'MEDIUM'}


def _install_fake(monkeypatch, script):
    """Replace the paid client with a scripted local provider."""
    calls = []

    class FakeDeepSeek:
        def __init__(self, max_retries=None):
            self.max_retries = max_retries
            self.model = 'deepseek-flash'
            self.requests = 0
            self.last_finish_reason = None
            self.last_raw_response = None
            self.last_usage = None
            self.last_request = None
            self.last_response_id = None
            self.last_response_model = 'deepseek-flash'
            self.last_reasoning_chars = 0

        def json(self, system, user, max_tokens=None):
            index = len(calls)
            calls.append({'max_tokens': max_tokens, 'system': system,
                          'user': user, 'max_retries': self.max_retries})
            self.requests += 1
            if index >= len(script):
                raise AssertionError('Unexpected extra provider call')
            item = script[index]
            if isinstance(item, BaseException):
                self.last_finish_reason = None
                self.last_raw_response = None
                self.last_usage = None
                raise item
            raw = item.get('raw')
            if item.get('parse_warning'):
                if raw is None:
                    raw = '{"proposals": ['
                result = {'note': raw[:1000], 'parse_warning': True}
            else:
                result = item.get('payload', {'proposals': []})
                if raw is None:
                    raw = json.dumps(result, ensure_ascii=False)
            self.last_finish_reason = item.get('finish_reason', 'stop')
            self.last_raw_response = raw
            self.last_usage = item.get('usage', {
                'prompt_tokens': 10, 'completion_tokens': 2, 'total_tokens': 12})
            self.last_response_id = f'test-{index + 1}'
            self.last_response_model = 'deepseek-flash'
            self.last_request = {
                'model': 'deepseek-flash',
                'messages': [{'role': 'system', 'content': system},
                             {'role': 'user', 'content': user}],
                'max_tokens': max_tokens,
            }
            self.last_reasoning_chars = item.get('reasoning_chars', 0)
            return result

    monkeypatch.setattr(agentic_model, 'DeepSeek', FakeDeepSeek)
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key-not-used')
    monkeypatch.setenv('DEEPSEEK_AI_FORECAST_BACKOFF_SECONDS', '0')
    return calls


@pytest.fixture(autouse=True)
def _never_call_real_provider(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError('Unexpected paid provider call in an offline test')
    monkeypatch.setattr(agentic_model.DeepSeek, 'json', forbidden)


@pytest.fixture
def db(tmp_path):
    target = tmp_path / 'research.db'
    shutil.copyfile(DB_SOURCE, target)
    return target


@pytest.fixture
def client(db, tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'DATA_DB', db)
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.db')
    monkeypatch.setattr(store, 'ROOT', tmp_path)
    monkeypatch.setenv('ALPHA_REPLAY_DIR', str(tmp_path / 'replay_archives'))
    monkeypatch.setenv('ALPHA_REPLAY_MANIFEST', str(tmp_path / 'replay_manifest.json'))
    store.init()
    from app import app
    return TestClient(app)


def _run_rows(proposal_db, run_id):
    connection = sqlite3.connect(str(proposal_db))
    connection.row_factory = sqlite3.Row
    try:
        rows = [dict(row) for row in connection.execute(
            'SELECT * FROM ai_forecast_runs WHERE run_id=?', (run_id,)).fetchall()]
        proposals = [dict(row) for row in connection.execute(
            'SELECT * FROM ai_forecast_proposals WHERE run_id=?', (run_id,)).fetchall()]
    finally:
        connection.close()
    return rows, proposals


# ------------------------------------------------------------------ budgets/retry
def test_forecast_budget_defaults_override_and_safety_cap(monkeypatch):
    for name in ('DEEPSEEK_AI_FORECAST_MAX_TOKENS',
                 'DEEPSEEK_AI_FORECAST_RETRY_MAX_TOKENS',
                 'DEEPSEEK_AI_FORECAST_MAX_ATTEMPTS',
                 'DEEPSEEK_AI_FORECAST_BACKOFF_SECONDS'):
        monkeypatch.delenv(name, raising=False)
    settings = ai_forecast_llm.forecast_budget_settings()
    assert settings == {'max_tokens': 16384, 'retry_max_tokens': 32768,
                        'max_attempts': 3, 'backoff_seconds': 1.0}

    monkeypatch.setenv('DEEPSEEK_AI_FORECAST_MAX_TOKENS', '30000')
    monkeypatch.setenv('DEEPSEEK_AI_FORECAST_RETRY_MAX_TOKENS', '40000')
    monkeypatch.setenv('DEEPSEEK_AI_FORECAST_MAX_ATTEMPTS', '9')
    monkeypatch.setenv('DEEPSEEK_AI_FORECAST_BACKOFF_SECONDS', '0.25')
    settings = ai_forecast_llm.forecast_budget_settings()
    assert settings['max_tokens'] == 30000
    assert settings['retry_max_tokens'] == 40000
    assert settings['max_attempts'] == 3
    assert settings['backoff_seconds'] == 0.25


def test_shared_deepseek_default_budget_is_still_1250_and_can_be_overridden():
    agent = agentic_model.DeepSeek.__new__(agentic_model.DeepSeek)
    seen = {}

    class Completions:
        def create(self, **kwargs):
            seen.update(kwargs)
            message = SimpleNamespace(content='{}', tool_calls=None)
            answer = SimpleNamespace(
                choices=[SimpleNamespace(message=message, finish_reason='stop')],
                usage=None, id='unit-test', model='deepseek-flash')
            return answer

    agent.client = SimpleNamespace(chat=SimpleNamespace(completions=Completions()))
    agent.model = 'deepseek-flash'
    agent.tokens = 0
    agent.requests = 0
    agent.usage_available = False
    agent.usage_records = 0
    agent.usage_missing = 0
    agent.last_request = None
    agent.last_raw_response = None
    agent.last_response = None
    agent.last_response_id = None
    agent.last_response_model = None
    agent.last_finish_reason = None
    agent.last_usage = None
    agent.last_reasoning_chars = 0
    agent.call_log = []

    agent.call([{'role': 'user', 'content': 'hello'}])
    assert seen['max_tokens'] == 1250
    agent.call([{'role': 'user', 'content': 'hello'}], max_tokens=16384)
    assert seen['max_tokens'] == 16384


def test_length_truncation_retries_with_higher_budget_and_records_attempts(
        db, tmp_path, monkeypatch):
    proposal = _proposal(db)
    calls = _install_fake(monkeypatch, [
        {'finish_reason': 'length', 'parse_warning': True,
         'usage': {'prompt_tokens': 2703, 'completion_tokens': 1250,
                   'total_tokens': 3953}},
        {'finish_reason': 'stop', 'payload': {'proposals': [proposal]},
         'usage': {'prompt_tokens': 2703, 'completion_tokens': 25,
                   'total_tokens': 2728}},
    ])
    payload = model.run(COMPANY, db, mode='fixed_demo')
    proposal_db = tmp_path / 'proposals.sqlite'
    result = ai_forecast_llm.run(
        COMPANY, 'fixed_demo', PIT, db, base_payload=payload,
        proposal_db_path=proposal_db, context_hash='ctx-test-1')

    assert [call['max_tokens'] for call in calls] == [16384, 32768]
    assert [attempt['max_tokens'] for attempt in result['attempts']] == [16384, 32768]
    assert result['status'] == 'OK'
    assert result['valid_count'] == 1
    assert result['finish_reason'] == 'stop'
    assert result['requests'] == 2
    assert result['tokens'] == 3953 + 2728
    assert result['prompt_tokens'] == 5406
    assert result['completion_tokens'] == 1275
    assert result['usage_status'] == 'AVAILABLE'
    assert result['context_hash'] == 'ctx-test-1'
    assert result['attempts'][0]['failure_code'] == 'FINISH_REASON_LENGTH'
    assert result['attempts'][0]['retry_reason'] == 'FINISH_REASON_LENGTH'
    assert result['attempts'][0]['finish_reason'] == 'length'
    assert result['attempts'][1]['parse_ok'] is True

    rows, proposals = _run_rows(proposal_db, result['run_id'])
    assert len(rows) == 1
    row = rows[0]
    assert row['final_status'] == 'OK'
    assert row['finish_reason'] == 'stop'
    assert row['requests'] == 2
    assert row['total_tokens'] == 6681
    assert json.loads(row['attempts']) == result['attempts']
    assert len(proposals) == 1
    assert proposals[0]['approval_status'] == ai_assumptions.STATUS_PROPOSED


def test_three_truncated_answers_fail_without_proposals(db, tmp_path, monkeypatch):
    _install_fake(monkeypatch, [
        {'finish_reason': 'length', 'parse_warning': True,
         'usage': {'prompt_tokens': 2703, 'completion_tokens': 1250,
                   'total_tokens': 3953}},
    ] * 3)
    payload = model.run(COMPANY, db, mode='fixed_demo')
    proposal_db = tmp_path / 'proposals.sqlite'
    result = ai_forecast_llm.run(
        COMPANY, 'fixed_demo', PIT, db, base_payload=payload,
        proposal_db_path=proposal_db)

    assert result['status'] == ai_assumptions.STATUS_OUTPUT_TRUNCATED
    assert result['proposals'] == []
    assert result['requests'] == 3
    assert result['attempt_count'] == 3
    assert [attempt['max_tokens'] for attempt in result['attempts']] == [
        16384, 32768, 32768]
    assert all(attempt['failure_code'] == 'FINISH_REASON_LENGTH'
               for attempt in result['attempts'])
    rows, proposals = _run_rows(proposal_db, result['run_id'])
    assert rows[0]['final_status'] == ai_assumptions.STATUS_OUTPUT_TRUNCATED
    assert proposals == []


def test_stored_direction_is_retained_for_replay_revalidation(db, tmp_path):
    proposal = _proposal(db, direction='DOWN')
    payload = model.run(COMPANY, db, mode='fixed_demo')
    proposal_db = tmp_path / 'proposals.sqlite'
    built = ai_assumptions.build(
        COMPANY, PIT, 'fixed_demo', db, [proposal], run_id='run-direction-test',
        workspace_id='default', proposal_db_path=proposal_db, base_payload=payload)
    assert built['valid_count'] == 1
    rows = ai_assumptions.stored(
        COMPANY, 'fixed_demo', PIT, proposal_db, workspace_id='default',
        execution_mode=ai_assumptions.EXECUTION_LIVE)
    assert rows[0]['direction'] == 'DOWN'
    conflict = dict(rows[0])
    conflict.update({'proposal_id': 'conflict-proposal', 'year': 2026,
                     'direction': 'UP'})
    evidence = ai_assumptions.evidence_index(COMPANY, PIT, db)
    _, rejected = ai_assumptions.validation(
        [rows[0], conflict], company=COMPANY, as_of=PIT,
        projection_years=[2025, 2026, 2027], evidence=evidence,
        base_payload=payload)
    assert any(item['proposal_id'] == 'conflict-proposal'
               and 'EVIDENCE_CONTRADICTORY_REUSE' in item['reasons']
               for item in rejected)


def test_replay_loader_restores_direction_for_older_archive_format(db, tmp_path):
    proposals = [_proposal(db, direction='DOWN'),
                 _proposal(db, year=2026, direction='UP')]
    payload = model.run(COMPANY, db, mode='fixed_demo')
    proposal_db = tmp_path / 'proposals.sqlite'
    built = ai_assumptions.build(
        COMPANY, PIT, 'fixed_demo', db, proposals, run_id='run-direction-archive',
        workspace_id='default', proposal_db_path=proposal_db, base_payload=payload)
    assert built['valid_count'] == 1 and built['rejected_count'] == 1
    archive = ai_assumptions.build_replay_archive(
        COMPANY, 'fixed_demo', PIT, payload, proposal_db,
        archive_dir=tmp_path / 'archives', manifest_path=tmp_path / 'manifest.json')
    source = json.loads(Path(archive['path']).read_text(encoding='utf-8'))
    for row in source['proposals']:
        row.pop('direction', None)  # older archives kept it only in evidence_validation
    old_path = tmp_path / 'older-format-archive.json'
    old_path.write_text(json.dumps(source, ensure_ascii=False), encoding='utf-8')
    view = ai_assumptions.load_replay_archive(
        company=COMPANY, mode='fixed_demo', as_of=PIT, evidence_db_path=db,
        base_payload=payload, archive_path=old_path)
    assert view['status'] == 'AVAILABLE'
    assert all(row.get('direction') in ('UP', 'DOWN') for row in view['proposals'])
    assert any('EVIDENCE_CONTRADICTORY_REUSE' in (row.get('current_validation_reasons') or [])
               for row in view['proposals'])


def test_replay_copy_never_upgrades_an_originally_rejected_proposal():
    assert ai_assumptions.replay_copy_validation(
        'VERIFIED', 'VERIFIED', True) == 'VERIFIED'
    assert ai_assumptions.replay_copy_validation(
        'REJECTED', 'VERIFIED', True) == 'REJECTED'
    assert ai_assumptions.replay_copy_validation(
        'VERIFIED', 'REJECTED', True) == 'REJECTED'
    assert ai_assumptions.replay_copy_validation(
        'VERIFIED', 'VERIFIED', False) == 'REJECTED'


def test_incomplete_json_retry_does_not_escalate_budget_and_can_return_zero(
        db, tmp_path, monkeypatch):
    calls = _install_fake(monkeypatch, [
        {'finish_reason': 'stop', 'parse_warning': True},
        {'finish_reason': 'stop', 'payload': {'proposals': []}},
    ])
    payload = model.run(COMPANY, db, mode='fixed_demo')
    result = ai_forecast_llm.run(
        COMPANY, 'fixed_demo', PIT, db, base_payload=payload,
        proposal_db_path=tmp_path / 'proposals.sqlite')

    assert [call['max_tokens'] for call in calls] == [16384, 16384]
    assert result['status'] == ai_assumptions.STATUS_NO_PROPOSALS
    assert result['valid_count'] == 0
    assert result['rejected_count'] == 0
    assert result['attempt_count'] == 2
    assert result['attempts'][0]['failure_code'] == 'INVALID_JSON'
    assert result['attempts'][1]['parse_ok'] is True


@pytest.mark.parametrize('response,expected', [
    ({'finish_reason': 'stop', 'raw': '', 'payload': {}},
     ai_assumptions.STATUS_EMPTY_RESPONSE),
    ({'finish_reason': 'stop', 'payload': {'proposals': 'not-a-list'}},
     ai_assumptions.STATUS_INVALID_SCHEMA),
    ({'finish_reason': 'stop', 'payload': {'unexpected': []}},
     ai_assumptions.STATUS_INVALID_SCHEMA),
    ({'finish_reason': 'stop', 'parse_warning': True},
     ai_assumptions.STATUS_INVALID_JSON),
])
def test_invalid_structured_responses_are_explicit_failures(
        response, expected, db, tmp_path, monkeypatch):
    monkeypatch.setenv('DEEPSEEK_AI_FORECAST_MAX_ATTEMPTS', '2')
    _install_fake(monkeypatch, [response, response])
    payload = model.run(COMPANY, db, mode='fixed_demo')
    result = ai_forecast_llm.run(
        COMPANY, 'fixed_demo', PIT, db, base_payload=payload,
        proposal_db_path=tmp_path / 'proposals.sqlite')
    assert result['status'] == expected
    assert result['proposals'] == []
    assert result['attempt_count'] == 2


@pytest.mark.parametrize('exception,expected,attempts', [
    (ProviderStatusError(429), ai_assumptions.STATUS_RATE_LIMITED, 2),
    (ProviderStatusError(503), ai_assumptions.STATUS_PROVIDER_ERROR, 2),
    (TimeoutError('simulated timeout'), ai_assumptions.STATUS_API_TIMEOUT, 2),
    (ProviderStatusError(401), ai_assumptions.STATUS_AI_FAILED, 1),
])
def test_provider_errors_retry_only_when_recoverable(
        exception, expected, attempts, db, tmp_path, monkeypatch):
    monkeypatch.setenv('DEEPSEEK_AI_FORECAST_MAX_ATTEMPTS', '2')
    calls = _install_fake(monkeypatch, [exception, exception])
    payload = model.run(COMPANY, db, mode='fixed_demo')
    result = ai_forecast_llm.run(
        COMPANY, 'fixed_demo', PIT, db, base_payload=payload,
        proposal_db_path=tmp_path / 'proposals.sqlite')
    assert result['status'] == expected
    assert result['attempt_count'] == attempts
    assert len(calls) == attempts
    assert all(call['max_tokens'] == 16384 for call in calls)


# ---------------------------------------------------------------------- API status
def test_api_returns_clear_502_after_three_truncations(client, monkeypatch):
    _install_fake(monkeypatch, [
        {'finish_reason': 'length', 'parse_warning': True,
         'usage': {'prompt_tokens': 2703, 'completion_tokens': 1250,
                   'total_tokens': 3953}},
    ] * 3)
    response = client.post('/api/model/000333/ai-investigate', json={
        'mode': 'fixed_demo', 'confirm_paid': True, 'execution': 'live_api'})
    assert response.status_code == 502, response.text
    detail = response.json()['detail']
    assert detail['status'] == ai_assumptions.STATUS_OUTPUT_TRUNCATED
    assert detail['attempt_count'] == 3
    assert detail['finish_reason'] == 'length'
    assert len(detail['attempts']) == 3
    assert detail['assumptions_unchanged'] is True
    listing = client.get('/api/model/000333/ai-proposals?mode=fixed_demo').json()
    assert listing['count'] == 0


def test_api_distinguishes_complete_zero_proposals_from_failure(client, monkeypatch):
    _install_fake(monkeypatch, [
        {'finish_reason': 'stop', 'payload': {'proposals': []},
         'usage': {'prompt_tokens': 20, 'completion_tokens': 5,
                   'total_tokens': 25}},
    ])
    response = client.post('/api/model/000333/ai-investigate', json={
        'mode': 'fixed_demo', 'confirm_paid': True, 'execution': 'live_api'})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['status'] == ai_assumptions.STATUS_NO_PROPOSALS
    assert body['count'] == 0
    assert body['requests'] == 1
    assert body['finish_reason'] == 'stop'
    listing = client.get('/api/model/000333/ai-proposals?mode=fixed_demo').json()
    assert listing['count'] == 0
    assert listing['latest_usage']['finish_reason'] == 'stop'
    assert listing['latest_usage']['final_status'] == ai_assumptions.STATUS_NO_PROPOSALS


def test_api_evidence_rejection_is_distinct_from_model_zero(client, monkeypatch):
    bad = _proposal(DB_SOURCE)
    bad['evidence_ids'] = ['invented#p1']
    _install_fake(monkeypatch, [{'payload': {'proposals': [bad]}}])
    response = client.post('/api/model/000333/ai-investigate', json={
        'mode': 'fixed_demo', 'confirm_paid': True, 'execution': 'live_api'})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['status'] == 'ALL_REJECTED'
    assert body['valid_count'] == 0
    assert body['rejected_count'] == 1
    assert body['proposals'][0]['validation_status'] == 'REJECTED'
    assert 'EVIDENCE_NOT_FOUND' in body['proposals'][0]['reasons']


def test_ai_model_is_blocked_before_approval_and_context_hash_matches_page(
        client, monkeypatch):
    proposal = _proposal(DB_SOURCE)
    _install_fake(monkeypatch, [{'payload': {'proposals': [proposal]}}])
    investigated = client.post('/api/model/000333/ai-investigate', json={
        'mode': 'fixed_demo', 'confirm_paid': True, 'execution': 'live_api'})
    assert investigated.status_code == 200, investigated.text
    result = investigated.json()
    assert result['status'] == 'OK'
    assert result['proposals'][0]['approval_status'] == 'PROPOSED'

    page = client.get('/api/model/000333?mode=fixed_demo').json()
    assert result['context_hash'] == page['model_context']['context_hash']
    assert result['basis_hash']

    blocked = client.get('/api/model/000333/ai-model?mode=fixed_demo')
    assert blocked.status_code == 409
    assert blocked.json()['detail']['status'] == 'NOT_APPROVED'

    proposal_id = result['proposals'][0]['proposal_id']
    decided = client.post('/api/model/000333/ai-decide', json={
        'mode': 'fixed_demo',
        'decisions': {proposal_id: 'APPROVED'}})
    assert decided.status_code == 200, decided.text
    assisted = client.get('/api/model/000333/ai-model?mode=fixed_demo')
    assert assisted.status_code == 200, assisted.text
    assert assisted.json()['assumptions_source'] == 'AI_ASSISTED'


def test_context_hash_mismatch_blocks_page_export(client):
    response = client.post('/api/model/000333/export', json={
        'mode': 'fixed_demo', 'format': 'json', 'what_if': False,
        'base_model_source': 'TRADITIONAL',
        'expected_context_hash': 'definitely-not-the-current-context'})
    assert response.status_code == 409
    detail = response.json()['detail']
    assert detail['status'] == 'MODEL_CONTEXT_CHANGED'
    assert detail['expected_context_hash'] == 'definitely-not-the-current-context'
    assert detail['current_context_hash'] != detail['expected_context_hash']


# ---------------------------------------------------------------- native replayer
def test_native_replay_export_import_no_key_review_and_zero_proposal_guard(
        client, monkeypatch):
    # A workspace with no live proposals must refuse to create a replay archive.
    empty_export = client.post('/api/model/000333/ai-replay/export', json={
        'mode': 'fixed_demo', 'confirm': True})
    assert empty_export.status_code == 409
    assert 'No live AI forecast proposals' in empty_export.json()['detail']

    old_archive_hash = hashlib.sha256(ARCHIVE.read_bytes()).hexdigest()
    proposals = [
        _proposal(DB_SOURCE, driver='revenue_growth', year=2025, proposed=0.05),
        _proposal(DB_SOURCE, driver='gross_margin', year=2025, proposed=0.30),
    ]
    _install_fake(monkeypatch, [{'payload': {'proposals': proposals}}])
    live_headers = {'X-Workspace-ID': str(uuid.uuid4())}
    live = client.post('/api/model/000333/ai-investigate', headers=live_headers,
                       json={'mode': 'fixed_demo', 'confirm_paid': True})
    assert live.status_code == 200, live.text
    live_body = live.json()
    assert live_body['status'] == 'OK'
    assert live_body['valid_count'] == 2
    live_proposals_before = client.get(
        '/api/model/000333/ai-proposals?mode=fixed_demo',
        headers=live_headers).json()

    exported = client.post('/api/model/000333/ai-replay/export',
                           headers=live_headers,
                           json={'mode': 'fixed_demo', 'confirm': True})
    assert exported.status_code == 200, exported.text
    archive = exported.json()
    assert archive['status'] == 'OK'
    assert archive['proposal_count'] == 2
    assert archive['archive_complete'] is False
    assert 'ORIGINAL_SNAPSHOT_HASH_NOT_ARCHIVED' in archive['limitation_codes']
    assert archive['context_hash'] == live_body['context_hash']
    assert Path(archive['path']).is_file()
    archive_hash = hashlib.sha256(Path(archive['path']).read_bytes()).hexdigest()
    assert archive_hash == archive['source_sha256']
    manifest = json.loads(Path(archive['manifest_path']).read_text(encoding='utf-8'))
    current = manifest['current'][f'{COMPANY}|fixed_demo|{PIT}']
    assert current == archive['archive_id']
    entry = next(item for item in manifest['archives']
                 if item['archive_id'] == archive['archive_id'])
    assert entry['context_hash'] == live_body['context_hash']
    archive_payload = json.loads(Path(archive['path']).read_text(encoding='utf-8'))
    assert archive_payload['context_hash'] == live_body['context_hash']
    assert archive_payload['archive_complete'] is False
    assert 'ORIGINAL_SNAPSHOT_HASH_NOT_ARCHIVED' in archive_payload['limitation_codes']
    assert archive_payload['prompt']
    assert archive_payload['raw_response']
    assert archive_payload['tokens'] == live_body['tokens']
    assert archive_payload['runs'][0]['finish_reason'] == 'stop'
    assert archive_payload['runs'][0]['attempts'][0]['max_tokens'] == 16384
    assert archive_payload['approval_summary'] == {'PROPOSED': 2}
    assert all(row['evidence_ids'] for row in archive_payload['proposals'])
    assert all(row.get('direction') for row in archive_payload['proposals'])

    # No-key replay: remove the key and make any provider call fail loudly.
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)

    def forbidden(*args, **kwargs):
        raise AssertionError('Offline Replay must never call the provider')
    monkeypatch.setattr(agentic_model.DeepSeek, 'json', forbidden)

    replay_headers = {'X-Workspace-ID': str(uuid.uuid4())}
    imported = client.post('/api/model/000333/ai-replay/import',
                           headers=replay_headers,
                           json={'mode': 'fixed_demo'})
    assert imported.status_code == 200, imported.text
    imported_body = imported.json()
    assert imported_body['status'] == 'AVAILABLE'
    assert imported_body['execution_mode'] == 'offline_replay'
    assert imported_body['is_live_call'] is False
    assert imported_body['context_hash'] == live_body['context_hash']
    assert imported_body['count'] == 2
    assert imported_body['replay']['count'] == 2
    copies = imported_body['replay']['proposals']
    assert all(not item.get('read_only') for item in copies)
    assert all(item['approval_status'] == 'PROPOSED' for item in copies)

    approve = copies[0]['proposal_id']
    reject = copies[1]['proposal_id']
    decided = client.post('/api/model/000333/ai-decide',
                          headers=replay_headers,
                          json={'mode': 'fixed_demo', 'execution': 'offline_replay',
                                'decisions': {approve: 'APPROVED',
                                              reject: 'REJECTED'}})
    assert decided.status_code == 200, decided.text
    assert decided.json()['approved'] == [approve]
    assert decided.json()['rejected'] == [reject]

    # The independent replay session changed, but live records and exact archive did not.
    live_proposals_after = client.get(
        '/api/model/000333/ai-proposals?mode=fixed_demo',
        headers=live_headers).json()
    assert live_proposals_after['count'] == live_proposals_before['count']
    assert [item['approval_status'] for item in live_proposals_after['proposals']] == [
        'PROPOSED', 'PROPOSED']
    assert hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() == old_archive_hash
    assert hashlib.sha256(Path(archive['path']).read_bytes()).hexdigest() == archive_hash
