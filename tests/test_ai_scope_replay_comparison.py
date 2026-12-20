"""P0 AI scope, offline replay and Traditional vs AI-Assisted comparison.

All live-provider paths are mocked. Offline replay is tested against the committed
historical artifact and never calls DeepSeek. Each test uses a disposable data and
runtime database under pytest's temporary directory.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.agentic import model as agentic_model
from src.agentic import review, store
from src.finance import ai_assumptions, comparison, model, modes

DB_SOURCE = 'data/processed/research.db'
AS_OF = '2026-12-03'
PIT = modes.DEMO_PIT
ARCHIVE = Path('docs/acceptance_artifacts/G_ai_proposals.json')
SNAPSHOT = Path('outputs/snapshots/midea_2025_forecast.json')


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _legacy_count(db: Path) -> int:
    connection = sqlite3.connect(str(db))
    try:
        return connection.execute('SELECT count(*) FROM ai_proposals').fetchone()[0]
    finally:
        connection.close()


@pytest.fixture(autouse=True)
def no_paid_provider_calls(monkeypatch):
    """Fail loudly if a test reaches the real DeepSeek client."""
    calls: list = []

    def forbidden(self, *args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError('Unexpected paid provider call in an offline test')

    monkeypatch.setattr(agentic_model.DeepSeek, 'json', forbidden)
    return calls


@pytest.fixture
def env(tmp_path, monkeypatch):
    seed = tmp_path / 'seed.db'
    shutil.copyfile(DB_SOURCE, seed)
    monkeypatch.setattr(store, 'DATA_DB', seed)
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.db')
    monkeypatch.setattr(store, 'ROOT', tmp_path)
    store.init()
    from app import app
    return {'client': TestClient(app), 'seed': seed, 'root': tmp_path}


def _accept(client: TestClient, workspace: str, session: dict) -> dict:
    response = client.post(
        f"/api/review/sessions/{session['session_id']}/decision",
        headers={'X-Workspace-ID': workspace},
        json={'decision': 'ACCEPT', 'reviewer': 'test-analyst',
              'confirmation': {'reviewed_issues': [item['issue_id'] for item in session['issues']],
                               'reviewed_evidence': True}})
    assert response.status_code == 200, response.text
    return response.json()


def _fake_provider(monkeypatch, proposed: dict):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key-not-used')

    def fake(self, system, user, **kwargs):
        content = json.dumps({'proposals': [proposed]})
        self.last_finish_reason = 'stop'
        self.last_raw_response = content
        self.last_usage = {'prompt_tokens': 10, 'completion_tokens': 10,
                           'total_tokens': 20}
        self.last_request = {'system': system, 'user': user,
                             'max_tokens': kwargs.get('max_tokens')}
        self.last_response_id = 'test-provider-response'
        self.last_response_model = 'deepseek-flash'
        self.last_reasoning_chars = 0
        self.requests += 1
        return {'proposals': [proposed]}

    monkeypatch.setattr(agentic_model.DeepSeek, 'json', fake)


# --------------------------------------------------------------------------- #
# Offline Replay
# --------------------------------------------------------------------------- #
def test_offline_replay_preserves_history_and_never_calls_the_provider(env, monkeypatch,
                                                                      no_paid_provider_calls):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key-not-used')
    before = _sha(ARCHIVE)
    response = env['client'].get('/api/model/000333/ai-replay?mode=fixed_demo')
    assert response.status_code == 200
    body = response.json()
    assert body['status'] == 'AVAILABLE'
    assert body['execution_mode'] == 'offline_replay'
    assert body['is_live_call'] is False
    assert body['count'] == 3
    assert body['archive_complete'] is False
    assert {'RAW_MODEL_RESPONSE_NOT_ARCHIVED', 'PROMPT_NOT_ARCHIVED',
            'TOKEN_USAGE_NOT_ARCHIVED',
            'ORIGINAL_SNAPSHOT_HASH_NOT_ARCHIVED'} <= set(body['limitation_codes'])
    for row in body['proposals']:
        assert row['approval_status'] == 'PROPOSED'
        assert row['archived_approval_status'] == 'PROPOSED'
        assert row['validation_status'] == 'VERIFIED'
        assert row['archived_validation_status'] == 'VERIFIED'
        assert row['current_validation_status'] == 'REJECTED'
        assert 'DRIVER_DENOMINATOR_MISMATCH' in row['current_validation_reasons']
        assert any(issue.get('code') == 'DRIVER_DENOMINATOR_MISMATCH'
                   for issue in (row.get('current_semantic_issues') or []))
        assert row['run_id'] == 'ai-99c2ccb392f4'
        assert row['research_pit'] == PIT
        assert row['model_version'] == 'ai-forecast-1'
        assert row['confidence'] == 'LOW'
        assert row['evidence_ids_list']
        assert row['read_only'] is True
        assert row['traditional_match'] is True
    assert body['replay']['count'] == 0
    assert _sha(ARCHIVE) == before
    assert no_paid_provider_calls == []


def test_replay_import_is_independent_and_enables_real_comparison(env, no_paid_provider_calls):
    client = env['client']
    archive_before = _sha(ARCHIVE)
    legacy_before = _legacy_count(env['seed'])
    snapshot_before = _sha(SNAPSHOT) if SNAPSHOT.exists() else None

    imported = client.post('/api/model/000333/ai-replay/import',
                           json={'mode': 'fixed_demo'})
    assert imported.status_code == 200, imported.text
    rows = imported.json()['replay']['proposals']
    assert len(rows) == 3
    assert all(row['approval_status'] == 'PROPOSED' for row in rows)
    assert all(row['original_approval_status'] == 'PROPOSED' for row in rows)
    assert all(row['validation_status'] == 'REJECTED' for row in rows)
    assert all(row['original_validation_status'] == 'VERIFIED' for row in rows)
    assert all(any(issue.get('code') == 'DRIVER_DENOMINATOR_MISMATCH'
                   for issue in (row.get('semantic_issues') or [])) for row in rows)
    assert all(row['original_proposal_id'] for row in rows)
    assert all(row['proposal_id'] != row['original_proposal_id'] for row in rows)

    archive_after_import = client.get('/api/model/000333/ai-replay?mode=fixed_demo').json()
    assert archive_after_import['count'] == 3
    assert all(row['approval_status'] == 'PROPOSED'
               for row in archive_after_import['proposals'])

    # No approved copy means no AI-assisted figure is computed.
    not_approved = client.get(
        '/api/model/000333/comparison?mode=fixed_demo&execution=offline_replay')
    assert not_approved.status_code == 200
    assert not_approved.json()['status'] == 'NOT_APPROVED'
    assert not_approved.json()['comparison'] is None
    blocked = client.get(
        '/api/model/000333/ai-model?mode=fixed_demo&execution=offline_replay')
    assert blocked.status_code == 409

    # The old archive's D&A / total-assets rationale must be rejected by the current
    # denominator rule. The historical VERIFIED record is preserved, but current
    # approval and current AI-assisted modelling are blocked.
    first = rows[0]
    decided = client.post('/api/model/000333/ai-decide', json={
        'mode': 'fixed_demo', 'execution': 'offline_replay',
        'decisions': {first['proposal_id']: 'APPROVED'}})
    assert decided.status_code == 422, decided.text
    assert 'unverified proposal cannot be approved' in decided.text.lower()

    archive_after_approval = client.get(
        '/api/model/000333/ai-replay?mode=fixed_demo').json()
    assert all(row['approval_status'] == 'PROPOSED'
               and row['validation_status'] == 'VERIFIED'
               and row['current_validation_status'] == 'REJECTED'
               for row in archive_after_approval['proposals'])
    assert all(row['approval_status'] == 'PROPOSED' and row['validation_status'] == 'REJECTED'
               for row in rows)

    assisted = client.get(
        '/api/model/000333/ai-model?mode=fixed_demo&execution=offline_replay')
    assert assisted.status_code == 409
    compared = client.get(
        '/api/model/000333/comparison?mode=fixed_demo&execution=offline_replay')
    assert compared.status_code == 200, compared.text
    body = compared.json()
    assert body['status'] in ('NOT_APPROVED', 'AI_REJECTED')
    assert body['comparison'] is None
    assert body['approved_proposals'] == []
    assert all(row['validation_status'] == 'REJECTED' for row in body['proposals'])

    assert _sha(ARCHIVE) == archive_before
    assert _legacy_count(env['seed']) == legacy_before
    if snapshot_before is not None:
        assert _sha(SNAPSHOT) == snapshot_before
    assert no_paid_provider_calls == []


# --------------------------------------------------------------------------- #
# Uploaded data: reviewed session binding and workspace isolation
# --------------------------------------------------------------------------- #
def test_uploaded_ai_uses_only_the_reviewed_workspace_snapshot(env, monkeypatch):
    client = env['client']
    workspace = str(uuid.uuid4())
    headers = {'X-Workspace-ID': workspace}
    session = client.post('/api/review/sessions', headers=headers,
                          json={'company': '000333', 'as_of_date': AS_OF}).json()
    sid = session['session_id']

    unbound = client.get(
        f'/api/model/000333/ai-proposals?mode=uploaded&as_of={AS_OF}', headers=headers)
    assert unbound.status_code == 200
    assert unbound.json()['status'] == 'AI_REVIEW_REQUIRED'
    assert unbound.json()['count'] == 0

    refused = client.post('/api/model/000333/ai-investigate', headers=headers,
                          json={'mode': 'uploaded', 'as_of': AS_OF,
                                'session_id': sid, 'confirm_paid': True})
    assert refused.status_code == 409
    assert refused.json()['detail']['status'] == 'AI_REVIEW_REQUIRED'

    accepted = _accept(client, workspace, session)
    assert accepted['status'] == 'REVIEW_ACCEPTED'
    unauthorised = client.post('/api/model/000333/ai-investigate', headers=headers,
                               json={'mode': 'uploaded', 'as_of': AS_OF,
                                     'session_id': sid, 'confirm_paid': False})
    assert unauthorised.status_code == 200
    assert unauthorised.json()['status'] == 'AI_NOT_AUTHORISED'
    formal = client.post(f'/api/review/sessions/{sid}/model', headers=headers, json={})
    assert formal.status_code == 200, formal.text
    traditional = formal.json()
    forecast_year = traditional['forecast_years'][0]

    stored_session = review.get_session(sid, workspace)
    evidence = ai_assumptions.evidence_index(
        '000333', AS_OF, stored_session['data_path'],
        filing_ids=[item['filing_id'] for item in stored_session['snapshot']['filings']],
        years=stored_session['snapshot'].get('years'))
    key = sorted(evidence)[0]

    # Once the session snapshot is frozen, the AI endpoint must not read the global
    # bundled database. Point it at an empty database and prove the call still works.
    empty = env['root'] / 'empty_seed.db'
    shutil.copyfile(env['seed'], empty)
    with sqlite3.connect(str(empty)) as db:
        db.execute('DELETE FROM facts')
        db.execute('DELETE FROM chunks')
        db.execute('DELETE FROM filings')
    monkeypatch.setattr(store, 'DATA_DB', empty)

    _fake_provider(monkeypatch, {
        'driver': 'da_ratio', 'year': forecast_year, 'proposed': 0.0135,
        'direction': 'UP', 'rationale': 'evidence-bound uploaded test',
        'evidence_ids': [key], 'confidence': 'LOW'})

    investigated = client.post(
        '/api/model/000333/ai-investigate', headers=headers,
        json={'mode': 'uploaded', 'as_of': AS_OF, 'session_id': sid,
              'confirm_paid': True})
    assert investigated.status_code == 200, investigated.text
    result = investigated.json()
    assert result['status'] == 'OK'
    assert result['valid_count'] == 1
    assert result['review_session_id'] == sid
    assert result['data_version'] == traditional['review']['data_version']
    assert result['forecast_years'] == traditional['forecast_years']

    listing = client.get(
        f'/api/model/000333/ai-proposals?mode=uploaded&as_of={AS_OF}&session_id={sid}',
        headers=headers).json()
    assert listing['count'] == 1
    row = listing['proposals'][0]
    assert row['approval_status'] == 'PROPOSED'
    assert row['validation_status'] == 'VERIFIED'
    assert row['review_session_id'] == sid
    assert row['data_version'] == traditional['review']['data_version']
    assert row['basis_hash'] == result['basis_hash']

    before_approval = client.get(
        f'/api/model/000333/comparison?mode=uploaded&as_of={AS_OF}&session_id={sid}',
        headers=headers).json()
    assert before_approval['status'] == 'NOT_APPROVED'
    assert before_approval['comparison'] is None

    decided = client.post('/api/model/000333/ai-decide', headers=headers, json={
        'mode': 'uploaded', 'as_of': AS_OF, 'session_id': sid,
        'decisions': {row['proposal_id']: 'APPROVED'}})
    assert decided.status_code == 200, decided.text

    assisted = client.get(
        f'/api/model/000333/ai-model?mode=uploaded&as_of={AS_OF}&session_id={sid}',
        headers=headers)
    assert assisted.status_code == 200, assisted.text
    payload = assisted.json()
    assert payload['assumptions_source'] == 'AI_ASSISTED'
    assert payload['review']['session_id'] == sid
    assert payload['forecast_years'] == traditional['forecast_years']
    assert payload['historical'] == traditional['historical']
    assert payload['approved_assumptions']['da_ratio'] == {
        str(forecast_year): pytest.approx(0.0135)}

    compared = client.get(
        f'/api/model/000333/comparison?mode=uploaded&as_of={AS_OF}&session_id={sid}',
        headers=headers)
    assert compared.status_code == 200, compared.text
    assert compared.json()['status'] == 'OK'

    # The formal reviewed Traditional Model is never overwritten by the AI overlay.
    after = review.get_session(sid, workspace)
    assert after['model_payload']['valuation']['value_per_share_cny'] == \
        traditional['valuation']['value_per_share_cny']

    # A second review session in the same workspace cannot approve the first
    # session's proposal.
    second = client.post('/api/review/sessions', headers=headers,
                         json={'company': '000333', 'as_of_date': AS_OF}).json()
    _accept(client, workspace, second)
    cross_session = client.post('/api/model/000333/ai-decide', headers=headers, json={
        'mode': 'uploaded', 'as_of': AS_OF, 'session_id': second['session_id'],
        'decisions': {row['proposal_id']: 'REJECTED'}})
    assert cross_session.status_code == 404

    # A different workspace cannot read the session or the proposal.
    other_headers = {'X-Workspace-ID': str(uuid.uuid4())}
    hidden = client.get(
        f'/api/model/000333/ai-proposals?mode=uploaded&as_of={AS_OF}&session_id={sid}',
        headers=other_headers)
    assert hidden.status_code == 404
    wrong_pit = client.get(
        f'/api/model/000333/ai-proposals?mode=uploaded&as_of=2026-12-04&session_id={sid}',
        headers=headers)
    assert wrong_pit.status_code == 422


def test_fixed_demo_ai_proposals_are_workspace_scoped(env, monkeypatch):
    client = env['client']
    workspace_a = str(uuid.uuid4())
    workspace_b = str(uuid.uuid4())
    headers_a = {'X-Workspace-ID': workspace_a}
    headers_b = {'X-Workspace-ID': workspace_b}
    evidence = ai_assumptions.evidence_index('000333', PIT, env['seed'])
    _fake_provider(monkeypatch, {
        'driver': 'da_ratio', 'year': 2025, 'proposed': 0.0135,
        'direction': 'UP', 'rationale': 'workspace isolation test',
        'evidence_ids': [sorted(evidence)[0]], 'confidence': 'LOW'})

    investigated = client.post('/api/model/000333/ai-investigate', headers=headers_a,
                               json={'mode': 'fixed_demo', 'confirm_paid': True})
    assert investigated.status_code == 200, investigated.text
    assert investigated.json()['status'] == 'OK'

    listing_a = client.get('/api/model/000333/ai-proposals?mode=fixed_demo',
                           headers=headers_a).json()
    listing_b = client.get('/api/model/000333/ai-proposals?mode=fixed_demo',
                           headers=headers_b).json()
    assert listing_a['count'] == 1
    assert listing_b['count'] == 0
    proposal_id = listing_a['proposals'][0]['proposal_id']

    cross = client.post('/api/model/000333/ai-decide', headers=headers_b,
                        json={'mode': 'fixed_demo',
                              'decisions': {proposal_id: 'APPROVED'}})
    assert cross.status_code == 404
    cross_model = client.get('/api/model/000333/ai-model?mode=fixed_demo',
                             headers=headers_b)
    assert cross_model.status_code == 409

    approved = client.post('/api/model/000333/ai-decide', headers=headers_a,
                           json={'mode': 'fixed_demo',
                                 'decisions': {proposal_id: 'APPROVED'}})
    assert approved.status_code == 200
    own_model = client.get('/api/model/000333/ai-model?mode=fixed_demo',
                           headers=headers_a)
    assert own_model.status_code == 200
    assert own_model.json()['assumptions_source'] == 'AI_ASSISTED'


# --------------------------------------------------------------------------- #
# Comparison guards and P1 provenance
# --------------------------------------------------------------------------- #
def test_comparison_refuses_a_different_data_basis(env):
    client = env['client']
    no_ai = client.get('/api/model/000333/comparison?mode=fixed_demo&execution=live_api').json()
    assert no_ai['status'] == 'NOT_RUN'
    assert no_ai['comparison'] is None

    traditional = model.run('000333', env['seed'], mode='fixed_demo')
    altered = model.run('000333', env['seed'], mode='fixed_demo')
    year = next(iter(altered['historical']['statements']))
    altered['historical']['statements'][year]['values']['revenue'] += 1
    result = comparison.compare_payloads(traditional, altered)
    assert result['status'] == 'BLOCKED_BASE_MISMATCH'
    assert result['rows'] == []
    assert 'same' in result['reason'].lower()


def test_wacc_example_is_unchanged_and_explicitly_illustrative():
    payload = model.run('000333', DB_SOURCE, mode='fixed_demo')
    assert payload['valuation']['wacc'] == pytest.approx(0.085)
    assert payload['valuation']['terminal_growth'] == pytest.approx(0.02)
    assert payload['market_parameters']['capm_wacc_available'] is False
    assert 'illustrative' in payload['parameter_sources']['wacc'].lower()
    provenance = payload['assumption_provenance']
    assert provenance['wacc']['classification'] == 'ILLUSTRATIVE_ANALYST_ASSUMPTION'
    assert provenance['terminal_growth']['market_data_used'] is False
    assert provenance['shares_outstanding']['classification'] == 'DISCLOSED_SHARE_CAPITAL'
    assert provenance['shares_outstanding']['filing_id']
    assert provenance['payout_ratio']['classification'] == 'HISTORICAL_DERIVED'
    assert provenance['payout_ratio']['data_status'] == 'CASH_DIVIDENDS_DISCLOSED'
    assert provenance['net_debt_issue']['classification'] == 'MODEL_DEFAULT'
    assert provenance['working_capital_days']['classification'] == 'HISTORICAL_DERIVED'
    assert payload['valuation_basis']['share_capital']['filing_id']
    assert payload['valuation_basis']['scenario_basis_consistent'] is True
    assert payload['valuation']['valuation_date'] == '2024-12-31'
    assert payload['anchor']['research_as_of'] == '2025-03-30'
    assert payload['model_validation']['terminal_value_share_high'] is True

    shares = next(item for item in payload['equity_bridge'] if item['item'] == 'Shares')
    assert shares['assumption_status'] == 'DISCLOSED_SHARE_CAPITAL'
    assert shares['filing_id'] == payload['valuation_basis']['share_capital']['filing_id']
    assert shares['source_page'] == payload['valuation_basis']['share_capital']['page']
    assert shares['value'] == payload['valuation']['shares_outstanding']

    bad = model.run('000333', DB_SOURCE, mode='fixed_demo',
                    assumptions={'wacc': 0.02, 'terminal_growth': 0.03},
                    scenarios=('base',))
    assert bad['valuation']['error'] == 'WACC must exceed terminal growth'
    assert payload['checks']['balance_sheet_balances'] is True
    assert payload['checks']['cash_flow_ties'] is True


def test_ai_driver_units_and_bounds_match_the_model_semantics(env):
    evidence = ai_assumptions.evidence_index('000333', PIT, env['seed'])
    key = sorted(evidence)[0]

    def proposal(driver, value):
        return {'driver': driver, 'year': 2025, 'proposed': value,
                'direction': 'UP', 'rationale': 'unit and range check',
                'evidence_ids': [key], 'confidence': 'LOW'}

    bad_days = ai_assumptions.build(
        '000333', PIT, 'fixed_demo', env['seed'],
        [proposal('ar_days', 400)], workspace_id='range-days-bad')
    assert bad_days['valid_count'] == 0
    assert 'VALUE_OUT_OF_RANGE' in bad_days['proposals'][0]['reasons']

    good_days = ai_assumptions.build(
        '000333', PIT, 'fixed_demo', env['seed'],
        [proposal('ar_days', 60)], workspace_id='range-days-good')
    assert good_days['valid_count'] == 1

    # net_debt_issue is an absolute CNY-thousand change, not a ±20% rate.
    good_debt = ai_assumptions.build(
        '000333', PIT, 'fixed_demo', env['seed'],
        [proposal('net_debt_issue', 100000)], workspace_id='range-debt-good')
    assert good_debt['valid_count'] == 1


def test_legacy_global_proposals_are_preserved_but_read_only(env):
    seed = env['seed']
    connection = sqlite3.connect(str(seed))
    try:
        connection.execute('''
            INSERT INTO ai_proposals(proposal_id, company, mode, research_pit, year,
                driver, traditional, proposed, rationale, evidence_ids, filing_id, page,
                published_at, accounting_basis, confidence, validation_status,
                approval_status, model_version, run_id, created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            ('legacy-test', '000333', 'fixed_demo', PIT, 2025, 'da_ratio',
             0.019216, 0.0135, 'legacy row', '[]', None, None, None, 'CONSOLIDATED',
             'LOW', 'VERIFIED', 'PROPOSED', 'ai-forecast-1', 'ai-legacy',
             '2026-01-01T00:00:00+00:00'))
        connection.commit()
    finally:
        connection.close()

    legacy = ai_assumptions.stored('000333', 'fixed_demo', PIT, seed,
                                   include_legacy=True)
    assert len(legacy) == 1
    assert legacy[0]['legacy'] is True
    assert legacy[0]['read_only'] is True
    assert legacy[0]['approval_status'] == 'PROPOSED'
    assert ai_assumptions.stored('000333', 'fixed_demo', PIT, seed) == []
    assert ai_assumptions.approved_assumptions('000333', 'fixed_demo', PIT, seed) == {}

    with pytest.raises(ValueError, match='legacy'):
        ai_assumptions.decide('000333', 'fixed_demo', PIT, seed,
                              {'legacy-test': 'APPROVED'})

    # The API never mixes the old global table into a workspace's live list.
    listed = env['client'].get('/api/model/000333/ai-proposals?mode=fixed_demo',
                               headers={'X-Workspace-ID': 'default'}).json()
    assert listed['count'] == 0

    connection = sqlite3.connect(str(seed))
    try:
        remaining = connection.execute(
            "SELECT approval_status, validation_status FROM ai_proposals "
            "WHERE proposal_id='legacy-test'").fetchone()
    finally:
        connection.close()
    assert remaining == ('PROPOSED', 'VERIFIED')
