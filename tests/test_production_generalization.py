"""Production-mode generalization contracts.

These tests use real review/model/AI/Replay code paths with isolated databases.
The "TESTCO" identifier is a relabelled copy of the bundled Midea data: it proves
the company contract, not a real external company's financial acceptance.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import model as agentic_model
from src.agentic import review, store
from src.finance import ai_assumptions, model, statements

DB_SOURCE = 'data/processed/research.db'
AS_OF = '2026-12-03'
COMPANY = 'TESTCO'


@pytest.fixture(autouse=True)
def no_paid_provider_calls(monkeypatch):
    calls: list = []

    def forbidden(self, *args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError('Unexpected paid provider call in an offline test')

    monkeypatch.setattr(agentic_model.DeepSeek, 'json', forbidden)
    return calls


@pytest.fixture
def custom_env(tmp_path, monkeypatch):
    seed = tmp_path / 'custom-seed.db'
    shutil.copyfile(DB_SOURCE, seed)
    with sqlite3.connect(seed) as db:
        db.execute("UPDATE filings SET company=? WHERE company='000333'", (COMPANY,))
    monkeypatch.setattr(store, 'DATA_DB', seed)
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.db')
    monkeypatch.setattr(store, 'ROOT', tmp_path)
    monkeypatch.setenv('ALPHA_REPLAY_DIR', str(tmp_path / 'replay_archives'))
    monkeypatch.setenv('ALPHA_REPLAY_MANIFEST', str(tmp_path / 'replay_manifest.json'))
    store.init()
    from app import app
    return {'client': TestClient(app), 'root': tmp_path, 'seed': seed}


@pytest.fixture
def statement_only_env(custom_env):
    """Same company as TESTCO, but its upload text has no legacy facts rows."""
    with sqlite3.connect(custom_env['seed']) as db:
        db.execute("DELETE FROM facts WHERE filing_id IN "
                   "(SELECT id FROM filings WHERE company=?)", (COMPANY,))
    return custom_env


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


def test_builtin_gree_and_byd_enter_review_and_pause_without_required_data(
        tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.db')
    monkeypatch.setattr(store, 'ROOT', tmp_path)
    store.init()
    from app import app
    client = TestClient(app)
    for company in ('000651', '002594'):
        workspace = str(uuid.uuid4())
        response = client.post('/api/review/sessions',
                               headers={'X-Workspace-ID': workspace},
                               json={'company': company, 'as_of_date': AS_OF})
        assert response.status_code == 200, response.text
        session = response.json()
        assert session['company'] == company
        assert session['years'] == [2023, 2024, 2025]
        assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
        assert session['missing']
    data = client.get('/api/review/data', params={'company': '002594',
                                                 'as_of_date': '2025-03-30'})
    assert data.status_code == 200, data.text
    assert data.json()['company'] == '002594'
    assert data.json()['years'] == [2023, 2024]
    filings = client.get('/api/review/filings', params={'company': '000651',
                                                        'as_of_date': '2025-03-30'})
    assert filings.status_code == 200, filings.text
    returned = filings.json()['filings']
    assert returned and all(item['company'] == '000651' for item in returned)
    assert all(item['published_at'] <= '2025-03-30' for item in returned)


def test_uploaded_non_builtin_company_reaches_current_company_model(
        custom_env, monkeypatch):
    client = custom_env['client']
    workspace = str(uuid.uuid4())
    headers = {'X-Workspace-ID': workspace}
    created = client.post('/api/review/sessions', headers=headers,
                          json={'company': COMPANY, 'as_of_date': AS_OF})
    assert created.status_code == 200, created.text
    session = created.json()
    assert session['company'] == COMPANY
    assert session['status'] == review.STATUS_SCREENED
    accepted = _accept(client, workspace, session)
    assert accepted['status'] == 'REVIEW_ACCEPTED'

    formal = client.post(f"/api/review/sessions/{session['session_id']}/model",
                         headers=headers, json={})
    assert formal.status_code == 200, formal.text
    traditional = formal.json()
    assert traditional['company'] == COMPANY
    assert traditional['company_name'] == COMPANY
    assert traditional['history_years'] == [2023, 2024, 2025]
    assert traditional['forecast_years'][0] == 2027
    report = client.get(f"/api/review/sessions/{session['session_id']}/report",
                        headers=headers)
    assert report.status_code == 200, report.text
    assert '# TESTCO — Financial Investigation Review' in report.text
    assert '| Item | 2027 | 2028 | 2029 |' in report.text
    assert 'testco-review-report.md' in report.headers.get('Content-Disposition', '')

    generic = client.get(
        f"/api/model/{COMPANY}?mode=uploaded&session_id={session['session_id']}",
        headers=headers)
    assert generic.status_code == 200, generic.text
    assert generic.json()['company'] == COMPANY
    # The legacy Midea path cannot open another company's reviewed session.
    mismatch = client.get(
        f"/api/model/000333?mode=uploaded&session_id={session['session_id']}",
        headers=headers)
    assert mismatch.status_code == 422

    stored_session = review.get_session(session['session_id'], workspace)
    evidence = ai_assumptions.evidence_index(
        COMPANY, AS_OF, stored_session['data_path'],
        filing_ids=[item['filing_id'] for item in stored_session['snapshot']['filings']],
        years=stored_session['snapshot'].get('years'))
    key = sorted(evidence)[0]
    _fake_provider(monkeypatch, {
        'driver': 'da_ratio', 'year': traditional['forecast_years'][0],
        'proposed': 0.0135, 'direction': 'UP',
        'rationale': 'company-scoped fake provider contract',
        'evidence_ids': [key], 'confidence': 'LOW'})

    investigated = client.post(
        f"/api/model/{COMPANY}/ai-investigate", headers=headers,
        json={'mode': 'uploaded', 'as_of': AS_OF,
              'session_id': session['session_id'], 'confirm_paid': True})
    assert investigated.status_code == 200, investigated.text
    result = investigated.json()
    assert result['status'] == 'OK'
    assert result['company'] == COMPANY
    assert result['valid_count'] == 1
    proposals = client.get(
        f"/api/model/{COMPANY}/ai-proposals?mode=uploaded&as_of={AS_OF}"
        f"&session_id={session['session_id']}", headers=headers).json()
    assert proposals['count'] == 1
    assert proposals['company'] == COMPANY
    cross_company = client.get(
        f"/api/model/000333/ai-proposals?mode=uploaded&as_of={AS_OF}"
        f"&session_id={session['session_id']}", headers=headers)
    assert cross_company.status_code == 422

    exported = client.post(f"/api/model/{COMPANY}/ai-replay/export", headers=headers,
                           json={'mode': 'uploaded', 'as_of': AS_OF,
                                 'session_id': session['session_id'], 'confirm': True})
    assert exported.status_code == 200, exported.text
    assert exported.json()['company'] == COMPANY
    replay = client.get(
        f"/api/model/{COMPANY}/ai-replay?mode=uploaded&as_of={AS_OF}"
        f"&session_id={session['session_id']}", headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.json()['status'] == 'AVAILABLE'
    assert replay.json()['count'] == 1
    imported = client.post(
        f"/api/model/{COMPANY}/ai-replay/import", headers=headers,
        json={'mode': 'uploaded', 'as_of': AS_OF,
              'session_id': session['session_id']})
    assert imported.status_code == 200, imported.text
    replay_body = imported.json()
    assert replay_body['replay']['count'] == 1
    copy = replay_body['replay']['proposals'][0]
    assert copy['validation_status'] == 'VERIFIED'
    decided = client.post(f"/api/model/{COMPANY}/ai-decide", headers=headers, json={
        'mode': 'uploaded', 'as_of': AS_OF, 'session_id': session['session_id'],
        'execution': 'offline_replay', 'decisions': {copy['proposal_id']: 'APPROVED'}})
    assert decided.status_code == 200, decided.text
    assisted = client.get(
        f"/api/model/{COMPANY}/ai-model?mode=uploaded&as_of={AS_OF}"
        f"&session_id={session['session_id']}&execution=offline_replay", headers=headers)
    assert assisted.status_code == 200, assisted.text
    assert assisted.json()['assumptions_source'] == 'AI_ASSISTED'
    assert assisted.json()['company'] == COMPANY

    # A reviewed change increments the data version and creates a new snapshot
    # basis. The old live proposal, replay archive and derived model must not bind
    # to the new session basis.
    old_version = review.get_session(session['session_id'], workspace)['data_version']
    changed = client.post(
        f"/api/review/sessions/{session['session_id']}/manual-entry", headers=headers,
        json={'metric': 'q4_revenue_growth', 'fiscal_year': 2026,
              'new_value': 0.11, 'reason': 'post-replay reviewed assumption',
              'source_page': None, 'source_note': None, 'reviewer': 'test-analyst'})
    assert changed.status_code == 200, changed.text
    assert changed.json()['data_version'] > old_version
    assert changed.json()['status'] == 'AWAITING_FINANCIAL_REVIEW'
    _accept(client, workspace, changed.json())
    regenerated = client.post(
        f"/api/review/sessions/{session['session_id']}/model", headers=headers, json={})
    assert regenerated.status_code == 200, regenerated.text
    q4_growth = regenerated.json()['assumptions']['q4_revenue_growth']
    assert q4_growth.get(2026, q4_growth.get('2026')) == pytest.approx(0.11)

    after = client.get(
        f"/api/model/{COMPANY}/ai-proposals?mode=uploaded&as_of={AS_OF}"
        f"&session_id={session['session_id']}", headers=headers)
    assert after.status_code == 200, after.text
    assert after.json()['count'] == 0
    old_replay = client.get(
        f"/api/model/{COMPANY}/ai-replay?mode=uploaded&as_of={AS_OF}"
        f"&session_id={session['session_id']}", headers=headers)
    assert old_replay.status_code == 200, old_replay.text
    assert old_replay.json()['status'] == 'AI_REPLAY_NOT_AVAILABLE'

    # The isolated custom dataset cannot move the bundled Fixed Demo basis.
    fixed = model.run('000333', DB_SOURCE, mode='fixed_demo')
    assert fixed['company'] == '000333'
    assert fixed['valuation']['value_per_share_cny'] == pytest.approx(111.1542)


def test_statement_only_upload_data_enters_agent_review_with_real_evidence(
        statement_only_env):
    client = statement_only_env['client']
    workspace = str(uuid.uuid4())
    headers = {'X-Workspace-ID': workspace}
    created = client.post('/api/review/sessions', headers=headers,
                          json={'company': COMPANY, 'as_of_date': AS_OF})
    assert created.status_code == 200, created.text
    session = created.json()
    assert session['status'] == review.STATUS_SCREENED
    assert session['completeness']['blocking_count'] == 0

    # The human review table receives statement-extracted required fields and
    # source ids even though the legacy facts table has no rows for this company.
    rows = {(item['fiscal_year'], item['metric']): item
            for item in session['screening']['data_review']['rows']}
    for metric in ('revenue', 'cogs', 'net_profit', 'cfo', 'capex', 'da',
                   'total_assets', 'total_liabilities', 'total_equity'):
        row = rows[(2025, metric)]
        assert row['value'] is not None
        assert row['source_id'] and row['source_page']

    with sqlite3.connect(statement_only_env['seed']) as db:
        legacy_facts = db.execute(
            "SELECT count(*) FROM facts a JOIN filings f ON f.id=a.filing_id "
            "WHERE f.company=?", (COMPANY,)).fetchone()[0]
    assert legacy_facts == 0

    investigated = client.post(
        f"/api/review/sessions/{session['session_id']}/investigate", headers=headers,
        json={'mode': 'offline', 'confirm_paid': False, 'max_rounds': 1})
    assert investigated.status_code == 200, investigated.text
    body = investigated.json()
    assert body['status'] == 'AWAITING_FINANCIAL_REVIEW'
    assert any(issue.get('investigation') for issue in body['issues'])

    run = client.get(f"/api/runs/{body['run_id']}", headers=headers)
    assert run.status_code == 200, run.text
    report = run.json()
    verified = [claim for claim in report['claims']
                if claim.get('verification_status') in ('SUPPORTED', 'EXPLAINED_DIFFERENCE')]
    assert verified, 'statement-only upload data must produce an evidence-backed Agent claim'
    assert any(item.get('source_id') and item.get('filing_id')
               for claim in verified for item in claim.get('supporting_evidence') or [])
    analysis = report.get('company_analysis') or {}
    periods = analysis.get('periods') or []
    assert periods and all(period['values_cny'].get('revenue') is not None for period in periods)
    last_source = (periods[-1].get('sources') or {}).get('revenue') or {}
    assert last_source.get('source_id') and last_source.get('filing_id')


def test_unreviewed_statement_only_session_blocks_formal_model_and_ai(
        statement_only_env):
    client = statement_only_env['client']
    workspace = str(uuid.uuid4())
    headers = {'X-Workspace-ID': workspace}
    created = client.post('/api/review/sessions', headers=headers,
                          json={'company': COMPANY, 'as_of_date': AS_OF})
    assert created.status_code == 200, created.text
    session = created.json()
    assert session['status'] == review.STATUS_SCREENED
    sid = session['session_id']

    formal = client.post(f'/api/review/sessions/{sid}/model', headers=headers, json={})
    assert formal.status_code in (409, 422)
    direct = client.get(
        f"/api/model/{COMPANY}?mode=uploaded&session_id={sid}", headers=headers)
    assert direct.status_code == 409
    proposals = client.get(
        f"/api/model/{COMPANY}/ai-proposals?mode=uploaded&as_of={AS_OF}&session_id={sid}",
        headers=headers)
    assert proposals.status_code == 200
    assert proposals.json()['status'] == 'AI_REVIEW_REQUIRED'
    assert proposals.json()['count'] == 0
    ai_start = client.post(
        f"/api/model/{COMPANY}/ai-investigate", headers=headers,
        json={'mode': 'uploaded', 'as_of': AS_OF, 'session_id': sid,
              'confirm_paid': True})
    assert ai_start.status_code == 409
    assert ai_start.json()['detail']['status'] == 'AI_REVIEW_REQUIRED'


def test_supplemented_field_is_frozen_with_verified_provenance(
        tmp_path, monkeypatch):
    from pathlib import Path
    from src.agentic import supplement
    from src.agentic.data_scope import _folder
    from tests.fixtures.make_supplement_db import build
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.db')
    monkeypatch.setattr(store, 'ROOT', tmp_path)
    store.init()
    review.init()
    supplement.init()
    workspace = str(uuid.uuid4())
    target = _folder(workspace) / 'research.db'
    target.parent.mkdir(parents=True, exist_ok=True)
    fixture_db = build(tmp_path / 'supplement-seed.db', Path(DB_SOURCE))
    target.write_bytes(fixture_db.read_bytes())
    session = review.create_session(workspace, '000333', AS_OF,
                                    data_path=str(target))
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert 'capex' in {item['field'] for item in session['missing']}
    resumed = supplement.upload_supplement(session['session_id'], workspace,
                                           'fixture-correction-2025')
    verified = [item for item in resumed['overrides']
                if item['metric'] == 'capex' and item['status'] == 'VERIFIED']
    assert verified
    review.decide(session['session_id'], workspace, 'ACCEPT', 'test-analyst',
                  {'reviewed_issues': [item['issue_id'] for item in resumed['issues']],
                   'reviewed_evidence': True})
    accepted = review.get_session(session['session_id'], workspace)
    row = next(item for item in accepted['snapshot']['rows']
               if item['metric'] == 'capex' and item['fiscal_year'] == 2025)
    assert row['value'] == pytest.approx(-11_141_889)
    assert row['overridden'] is True
    correction = next(item for item in accepted['snapshot']['corrections']
                      if item['metric'] == 'capex')
    assert correction['status'] == 'VERIFIED'
    assert correction['source_page'] == 1
    assert correction['source_note'] == 'fixture-correction-2025'
    assert 'current-year column of capex' in correction['verification']
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['historical']['statements'][2025]['values']['capex'] == \
        pytest.approx(-11_141_889)
    assert payload['review_overrides'][0]['field'] == 'capex'


def test_upload_accepts_a_non_builtin_company_and_pauses_for_review(
        tmp_path, monkeypatch):
    import pymupdf
    import app as app_module
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.db')
    monkeypatch.setattr(store, 'ROOT', tmp_path)
    monkeypatch.setattr(app_module, 'ROOT', tmp_path)
    store.init()
    from app import app
    client = TestClient(app)
    document = pymupdf.open()
    page = document.new_page()
    page.insert_text((72, 72), 'CUSTOM 2025 annual report\nRevenue 1,000')
    pdf = document.tobytes()
    document.close()
    workspace = str(uuid.uuid4())
    uploaded = client.post(
        '/api/filings/upload', headers={'X-Workspace-ID': workspace},
        files={'file': ('custom-2025.pdf', pdf, 'application/pdf')},
        data={'company': 'TESTUP', 'report_year': '2025', 'kind': 'annual',
              'published_at': '2026-03-31'})
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()['status'] == 'INGESTED_TEXT_ONLY'
    session = client.post('/api/review/sessions',
                          headers={'X-Workspace-ID': workspace},
                          json={'company': 'TESTUP', 'as_of_date': AS_OF})
    assert session.status_code == 200, session.text
    body = session.json()
    assert body['company'] == 'TESTUP'
    assert body['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert body['missing']


def test_uploaded_model_never_falls_back_to_midea_default_shares(tmp_path, monkeypatch):
    target = tmp_path / 'no-share.db'
    shutil.copyfile(DB_SOURCE, target)
    # Simulate a company whose share count is genuinely unavailable. The model
    # must block instead of using Midea's DEFAULT_SHARES; a second parser for
    # filers that disclose "股份总数" is tested separately.
    monkeypatch.setattr(statements, 'share_capital', lambda *args, **kwargs: {
        'shares': None, 'filing_id': None, 'published_at': None,
        'page': None, 'source_id': None, 'reason': 'share count unavailable'})
    with pytest.raises(ValueError, match='shares_outstanding'):
        model.run('000333', target, as_of=AS_OF, mode='uploaded')


def test_dynamic_2026_annual_chain_keeps_review_report_ai_and_export_periods(
        custom_env, monkeypatch):
    """A latest annual 2026 must produce 2027-2029 everywhere, not 2025-2027."""
    client = custom_env['client']
    with sqlite3.connect(custom_env['seed']) as db:
        db.execute("UPDATE filings SET year=year+1 WHERE company=? AND kind='annual'",
                   (COMPANY,))
    workspace = str(uuid.uuid4())
    headers = {'X-Workspace-ID': workspace}
    as_of = '2027-03-31'
    created = client.post('/api/review/sessions', headers=headers,
                          json={'company': COMPANY, 'as_of_date': as_of})
    assert created.status_code == 200, created.text
    session = created.json()
    assert session['company'] == COMPANY
    assert session['years'] == [2024, 2025, 2026]
    assert session['status'] == review.STATUS_SCREENED
    accepted = _accept(client, workspace, session)
    assert accepted['status'] == 'REVIEW_ACCEPTED'
    formal = client.post(f"/api/review/sessions/{session['session_id']}/model",
                         headers=headers, json={})
    assert formal.status_code == 200, formal.text
    traditional = formal.json()
    assert traditional['history_years'] == [2024, 2025, 2026]
    assert traditional['forecast_years'] == [2027, 2028, 2029]
    assert traditional['anchor']['fiscal_year'] == 2026
    report = client.get(f"/api/review/sessions/{session['session_id']}/report",
                        headers=headers)
    assert report.status_code == 200, report.text
    assert '| Item | 2027 | 2028 | 2029 |' in report.text
    exported = client.get(
        f"/api/model/{COMPANY}/export",
        params={'format': 'markdown', 'mode': 'uploaded', 'as_of': as_of,
                'session_id': session['session_id']}, headers=headers)
    assert exported.status_code == 200, exported.text
    assert '2027' in exported.text and '2028' in exported.text and '2029' in exported.text

    stored_session = review.get_session(session['session_id'], workspace)
    evidence = ai_assumptions.evidence_index(
        COMPANY, as_of, stored_session['data_path'],
        filing_ids=[item['filing_id'] for item in stored_session['snapshot']['filings']],
        years=stored_session['snapshot'].get('years'))
    key = sorted(evidence)[0]
    _fake_provider(monkeypatch, {
        'driver': 'revenue_growth', 'year': 2028, 'proposed': 0.0135,
        'direction': 'UP', 'rationale': 'dynamic 2026 anchor fake provider',
        'evidence_ids': [key], 'confidence': 'LOW'})
    investigated = client.post(
        f"/api/model/{COMPANY}/ai-investigate", headers=headers,
        json={'mode': 'uploaded', 'as_of': as_of,
              'session_id': session['session_id'], 'confirm_paid': True})
    assert investigated.status_code == 200, investigated.text
    result = investigated.json()
    assert result['status'] == 'OK'
    assert result['company'] == COMPANY
    assert result['valid_count'] == 1
    proposals = client.get(
        f"/api/model/{COMPANY}/ai-proposals?mode=uploaded&as_of={as_of}"
        f"&session_id={session['session_id']}", headers=headers).json()
    assert proposals['count'] == 1
    assert proposals['proposals'][0]['year'] == 2028
    decided = client.post(
        f"/api/model/{COMPANY}/ai-decide", headers=headers,
        json={'mode': 'uploaded', 'as_of': as_of,
              'session_id': session['session_id'],
              'decisions': {proposals['proposals'][0]['proposal_id']: 'APPROVED'}})
    assert decided.status_code == 200, decided.text
    assisted = client.get(
        f"/api/model/{COMPANY}/ai-model?mode=uploaded&as_of={as_of}"
        f"&session_id={session['session_id']}", headers=headers)
    assert assisted.status_code == 200, assisted.text
    assert assisted.json()['assumptions_source'] == 'AI_ASSISTED'
    assert assisted.json()['forecast_years'] == [2027, 2028, 2029]
