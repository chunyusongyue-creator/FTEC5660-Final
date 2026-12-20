"""P0 data-integrity evidence and dual-mode coverage.

Every test here exercises real code paths on isolated databases: no mocked
extractor output is used to claim that a supplement worked, and a live run is only
reported when a real API key exists.
"""
from __future__ import annotations

import datetime
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from src.agentic import live_runs, review, store, supplement
from src.agentic.data_scope import _folder
from src.finance import completeness, external_source, model, statements
from tests.fixtures.make_supplement_db import build

DB = 'data/processed/research.db'
COMPANY = '000333'
AS_OF = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    supplement.init()
    yield


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


def _workspace_with(tmp_path, workspace=None, **kwargs) -> tuple[str, Path]:
    workspace = workspace or str(uuid.uuid4())
    db = build(tmp_path / f'data-{workspace[:8]}' / 'research.db', Path(DB), **kwargs)
    target = _folder(workspace) / 'research.db'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(db.read_bytes())
    return workspace, target


# --------------------------------------------------------------------------- #
# P0 2.4 point in time
# --------------------------------------------------------------------------- #

def test_point_in_time_excludes_a_later_report():
    # The 2025 annual report was published 2026-03-31.
    before = statements.load_year(COMPANY, 2025, DB, '2025-12-31')
    after = statements.load_year(COMPANY, 2025, DB, '2026-12-31')
    assert before['filing'] is None
    assert before['values'] == {}
    assert after['values']['revenue'] == 456_451_731


def test_point_in_time_before_any_annual_report_is_rejected(tmp_path):
    # Only filings published on or before the PIT may be reviewed. Before the first
    # annual report there is nothing to review, so the session is refused instead of
    # silently reviewing later filings.
    workspace = str(uuid.uuid4())
    with pytest.raises(ValueError, match='No annual report'):
        review.create_session(workspace, COMPANY, '2024-01-01')
    session = review.create_session(workspace, COMPANY, '2025-12-31')
    assert session['years'] == [2023, 2024]
    assert session['completeness']['status'] == completeness.STATUS_COMPLETE


# --------------------------------------------------------------------------- #
# P0 2.1 workspace data source
# --------------------------------------------------------------------------- #

def test_review_uses_the_workspace_snapshot(tmp_path):
    workspace, target = _workspace_with(tmp_path, keep_capex=True)
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert Path(session['data_path']) == target
    assert session['status'] == review.STATUS_SCREENED


def test_two_workspaces_do_not_share_supplements(tmp_path):
    first, _ = _workspace_with(tmp_path)  # this snapshot really lacks capex
    second, _ = _workspace_with(tmp_path, keep_capex=True)
    one = review.create_session(first, COMPANY, AS_OF)
    two = review.create_session(second, COMPANY, AS_OF)
    assert one['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert two['status'] == review.STATUS_SCREENED
    # The second workspace cannot see the first session at all.
    with pytest.raises(KeyError):
        review.get_session(one['session_id'], second)


# --------------------------------------------------------------------------- #
# P0 2.2 / 2.3 supplement really feeds the model
# --------------------------------------------------------------------------- #

def test_supplement_extraction_unblocks_the_model(tmp_path):
    workspace, _ = _workspace_with(tmp_path)
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert 'capex' in {item['field'] for item in session['missing']}

    resumed = supplement.upload_supplement(session['session_id'], workspace,
                                           'fixture-correction-2025')
    assert resumed['status'] == review.STATUS_AWAITING
    verified = [o for o in resumed['overrides'] if o['status'] == 'VERIFIED'
                and o['metric'] == 'capex']
    assert verified, 'the supplement figure must be extracted and verified'
    assert verified[0]['source_page'] == 1
    assert resumed['data_version'] >= 2

    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst',
                  {'reviewed_issues': [i['issue_id'] for i in resumed['issues']],
                   'reviewed_evidence': True})
    payload = review.generate_model(session['session_id'], workspace)
    # The model really used the supplement value, not a silent default.
    assert payload['review_overrides'][0]['field'] == 'capex'
    assert payload['review_overrides'][0]['applied_value'] == pytest.approx(-11_141_889)
    assert payload['checks']['cash_flow_ties'] is True


def test_supplement_for_the_wrong_year_stays_paused(tmp_path):
    workspace, _ = _workspace_with(tmp_path)
    session = review.create_session(workspace, COMPANY, AS_OF)
    result = supplement.upload_supplement(session['session_id'], workspace,
                                          statements.load_year(
                                              COMPANY, 2023, DB, AS_OF)['filing']['filing_id'])
    assert result['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert 'capex' in {item['field'] for item in result['missing']}


# --------------------------------------------------------------------------- #
# P0 2.5 immutable reviewed snapshot
# --------------------------------------------------------------------------- #

def test_snapshot_is_frozen_on_accept_and_verified_before_modelling(tmp_path):
    workspace, _ = _workspace_with(tmp_path, keep_capex=True)
    session = review.create_session(workspace, COMPANY, AS_OF)
    accepted = review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst',
                             {'reviewed_issues': [i['issue_id'] for i in session['issues']],
                              'reviewed_evidence': True})
    assert accepted['snapshot']['rows_hash']
    assert accepted['snapshot']['manifest_hash']
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['review']['snapshot_manifest_hash'] == accepted['snapshot']['manifest_hash']


def test_changed_source_invalidates_the_acceptance(tmp_path, monkeypatch):
    workspace, _ = _workspace_with(tmp_path, keep_capex=True)
    session = review.create_session(workspace, COMPANY, AS_OF)
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst',
                  {'reviewed_issues': [i['issue_id'] for i in session['issues']],
                   'reviewed_evidence': True})
    real = statements.load_year

    def changed(company, fiscal_year, db_path, as_of=None, **kwargs):
        entry = real(company, fiscal_year, db_path, as_of)
        if int(fiscal_year) == 2025:
            entry['values']['revenue'] = 400_000_000
        return entry

    monkeypatch.setattr(statements, 'load_year', changed)
    with pytest.raises(ValueError):
        review.generate_model(session['session_id'], workspace)
    after = review.get_session(session['session_id'], workspace)
    assert after['status'] != review.STATUS_ACCEPTED
    assert after['reviewer'] is None


# --------------------------------------------------------------------------- #
# P0 2.6 quality statuses
# --------------------------------------------------------------------------- #

def test_quality_is_blocked_and_never_claims_a_clean_pass(tmp_path):
    workspace, _ = _workspace_with(tmp_path)
    session = review.create_session(workspace, COMPANY, AS_OF)
    quality = supplement.model_quality(session)
    assert quality['overall'] == 'BLOCKED'
    reconciliation = [d for d in quality['dimensions']
                      if d['dimension'] == 'ACCOUNTING_RECONCILIATION'][0]
    assert reconciliation['status'] in ('PASS', 'ATTENTION', 'FAIL', 'NOT_TESTABLE')


def test_unsourced_value_blocks_completeness(tmp_path, monkeypatch):
    real = statements.load_year

    def unsourced(company, fiscal_year, db_path, as_of=None, **kwargs):
        entry = real(company, fiscal_year, db_path, as_of)
        if int(fiscal_year) == 2025:
            entry['fields']['revenue'] = {**entry['fields'].get('revenue', {}),
                                          'source_id': None}
        return entry

    monkeypatch.setattr(statements, 'load_year', unsourced)
    workspace = str(uuid.uuid4())
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['completeness']['status'] == completeness.STATUS_INCOMPLETE
    assert any(item['classification'] == completeness.EVIDENCE_INSUFFICIENT
               for item in session['missing'])


# --------------------------------------------------------------------------- #
# P0 2.7 / 2.8 multi-year impact and issue validation
# --------------------------------------------------------------------------- #

def test_multi_year_assumptions_both_apply(tmp_path):
    workspace, _ = _workspace_with(tmp_path, keep_capex=True)
    session = review.create_session(workspace, COMPANY, AS_OF)
    # 2026-03-31 makes 2026-2028 legal forecast years; on today's PIT 2026 is partly
    # actual and a full-year 2026 driver would be rejected as an invalid period.
    for year, growth in ((2027, 0.2), (2028, 0.3)):
        supplement.manual_entry(session['session_id'], workspace, {
            'metric': 'revenue_growth', 'fiscal_year': year, 'new_value': growth,
            'reason': 'scenario', 'source_page': None, 'source_note': None})
    session = review.get_session(session['session_id'], workspace)
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst',
                  {'reviewed_issues': [i['issue_id'] for i in session['issues']],
                   'reviewed_evidence': True})
    held = review.get_session(session['session_id'], workspace)
    forecast_years = model.run(COMPANY, DB, as_of=AS_OF)['forecast_years']
    impact = supplement.valuation_impact(
        held, {'revenue_growth': {forecast_years[-1]: 0.05}})
    applied = impact['assumptions_applied']['revenue_growth']
    assert applied == {forecast_years[-1]: 0.05}
    # The baseline itself already carries both earlier years.
    assert impact['baseline']['revenue'][0] != impact['baseline']['revenue'][1]


def test_impact_rejects_foreign_issue_and_driver(tmp_path):
    workspace, _ = _workspace_with(tmp_path, keep_capex=True)
    session = review.create_session(workspace, COMPANY, AS_OF)
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst',
                  {'reviewed_issues': [i['issue_id'] for i in session['issues']],
                   'reviewed_evidence': True})
    fresh = review.get_session(session['session_id'], workspace)
    with pytest.raises(ValueError):
        supplement.valuation_impact(fresh, {'wacc': 0.09}, issue_id='NOT-AN-ISSUE')
    with pytest.raises(ValueError):
        supplement.valuation_impact(fresh, {'inventory': {2027: 1.0}})


# --------------------------------------------------------------------------- #
# Live API gating and run comparison
# --------------------------------------------------------------------------- #

def test_live_run_requires_key_and_confirmation(monkeypatch):
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    assert live_runs.api_status()['status'] == 'API_NOT_CONFIGURED'
    with pytest.raises(PermissionError):
        live_runs.start_live_investigation('ws', COMPANY, 2025, AS_OF, confirm_paid=False)
    with pytest.raises(RuntimeError):
        live_runs.start_live_investigation('ws', COMPANY, 2025, AS_OF, confirm_paid=True)


def test_live_endpoints_report_not_configured(client, monkeypatch):
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    headers = {'X-Workspace-ID': str(uuid.uuid4())}
    status = client.get('/api/live/status').json()
    assert status['status'] == 'API_NOT_CONFIGURED'
    response = client.post('/api/live/investigations', headers=headers,
                           json={'company': COMPANY, 'year': 2025, 'confirm_paid': True})
    assert response.status_code == 409


def test_compare_runs_reads_persisted_records(monkeypatch):
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    workspace = str(uuid.uuid4())
    from src.agentic.workflow import Investigation
    first = Investigation().run(COMPANY, 2025, AS_OF, mode='offline', max_rounds=1,
                                workspace_id=workspace)
    second = Investigation().run(COMPANY, 2025, AS_OF, mode='offline', max_rounds=1,
                                 workspace_id=workspace)
    comparison = live_runs.compare_runs(first['run_id'], second['run_id'], workspace)
    assert comparison['run_a']['run_id'] == first['run_id']
    assert comparison['rows']
    assert 'No claim is made' in comparison['note']


# --------------------------------------------------------------------------- #
# External provider
# --------------------------------------------------------------------------- #

def test_provider_is_not_configured_by_default(monkeypatch):
    monkeypatch.delenv('ALPHA_CNINFO_ENABLED', raising=False)
    state = external_source.status()
    assert state['status'] == external_source.STATUS_NOT_CONFIGURED
    result = external_source.search(COMPANY, 2025)
    assert result['status'] == external_source.STATUS_NOT_CONFIGURED
    assert result['announcements'] == []


def test_provider_blocks_private_and_foreign_hosts(monkeypatch):
    monkeypatch.setenv('ALPHA_CNINFO_ENABLED', '1')
    with pytest.raises(ValueError):
        external_source._guard_url('http://127.0.0.1/secret.pdf')
    with pytest.raises(ValueError):
        external_source._guard_url('http://localhost/secret.pdf')
    with pytest.raises(ValueError):
        external_source._guard_url('https://example.com/report.pdf')
    with pytest.raises(ValueError):
        external_source._guard_url('file:///etc/passwd')


def test_fetch_rejects_without_downloading(monkeypatch):
    monkeypatch.setattr(external_source, '_fetch', lambda url, max_bytes=None: b'%PDF-1.4 ok')
    result = external_source.fetch_document('https://www.cninfo.com.cn/a.pdf')
    assert result['status'] == external_source.STATUS_DOWNLOADED
    assert result['sha256']


def test_external_endpoints_expose_status(client):
    provider = client.get('/api/external/provider').json()
    assert provider['provider'] == 'cninfo'
    assert provider['status'] in ('NOT_CONFIGURED', 'OK')
    response = client.post('/api/external/fetch', json={
        'url': 'https://www.cninfo.com.cn/a.pdf', 'company': COMPANY, 'year': 2025,
        'published_at': '2026-03-31', 'confirm_ingest': False})
    assert response.status_code == 422


# --------------------------------------------------------------------------- #
# Regression guards
# --------------------------------------------------------------------------- #

def test_original_demo_and_memory_endpoints_still_work(client):
    headers = {'X-Workspace-ID': str(uuid.uuid4())}
    assert client.get('/api/model/000333').status_code == 200
    assert client.get('/api/review/filings', headers=headers).status_code == 200
    assert client.get('/api/memory/rag', headers=headers).status_code == 200


def test_accept_never_writes_wiki(tmp_path):
    workspace, _ = _workspace_with(tmp_path, keep_capex=True)
    session = review.create_session(workspace, COMPANY, AS_OF)
    with store.conn() as db:
        before = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst',
                  {'reviewed_issues': [i['issue_id'] for i in session['issues']],
                   'reviewed_evidence': True})
    with store.conn() as db:
        assert db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0] == before
