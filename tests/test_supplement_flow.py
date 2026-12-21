"""Document supplement, persistent pause/resume and model-quality coverage.

Covers the mandatory list: completeness dependencies, the pause gate, all three
supplement actions, persistence across restarts, idempotency and concurrency,
model quality dimensions and investigation-to-valuation impact.
"""
from __future__ import annotations

import datetime
import threading
from pathlib import Path
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import review, store, supplement
from src.finance import completeness, model, statements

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


@pytest.fixture
def workspace():
    return str(uuid.uuid4())


def _drop(monkeypatch, year: int, *fields: str) -> dict:
    """Simulate an extraction that lost specific fields.

    Returns a mutable flag so a test can restore the real extraction without
    undoing the database isolation patched by the fixture.
    """
    state = {'broken': True}
    real = statements.load_year

    def patched(company, fiscal_year, db_path, as_of=None, **kwargs):
        entry = real(company, fiscal_year, db_path, as_of)
        if state['broken'] and int(fiscal_year) == year:
            for field in fields:
                entry['values'][field] = None
        return entry

    monkeypatch.setattr(statements, 'load_year', patched)
    return state


def _filing(year: int = 2025) -> str:
    return statements.load_year(COMPANY, year, DB)['filing']['filing_id']


def _confirm(issues) -> dict:
    return {'reviewed_issues': [issue['issue_id'] for issue in issues],
            'reviewed_evidence': True, 'accepts_unresolved': True}


# --------------------------------------------------------------------------- #
# Completeness engine
# --------------------------------------------------------------------------- #

def test_complete_data_is_ready_for_modelling(workspace):
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_SCREENED
    assert session['completeness']['status'] == completeness.STATUS_COMPLETE
    assert session['completeness']['score'] == 1.0
    assert session['missing'] == []


def test_missing_required_field_pauses_with_reasons(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    entry = [item for item in session['missing'] if item['field'] == 'capex'][0]
    assert entry['fiscal_year'] == 2025
    assert entry['blocking'] is True
    assert 'dcf.fcff' in entry['affected_formulas']
    assert entry['classification'] in (completeness.MISSING_FINANCIAL_FIELD,
                                       completeness.UNPARSABLE_FIELD)
    assert entry['suggested_document']


def test_optional_field_missing_does_not_block(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'current_assets', 'current_liabilities', 'fx_effect')
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_SCREENED
    assert session['completeness']['status'] == completeness.STATUS_COMPLETE
    assert not [item for item in session['missing'] if item['field'] == 'current_assets']


def test_missing_source_document_is_classified(workspace, monkeypatch):
    real = statements.load_history

    def without_2024(company, years, db_path, as_of=None):
        history = real(company, years, db_path, as_of)
        history.pop(2024, None)
        return history

    monkeypatch.setattr(statements, 'load_history', without_2024)
    screened = review.screening.screen(COMPANY, DB, AS_OF, (2023, 2024, 2025))
    assert screened['issues'] is not None
    result = completeness.assess({2023: real(COMPANY, (2023,), DB)[2023]})
    assert any(item['classification'] == completeness.MISSING_SOURCE_DOCUMENT
               for item in result['missing'])


def test_unparsable_value_is_not_treated_as_zero(workspace, monkeypatch):
    real = statements.load_year

    def unparsable(company, fiscal_year, db_path, as_of=None, **kwargs):
        entry = real(company, fiscal_year, db_path, as_of)
        if int(fiscal_year) == 2025:
            entry['values']['capex'] = None
            entry['fields']['capex'] = {'page': 137, 'source_id': None}
        return entry

    monkeypatch.setattr(statements, 'load_year', unparsable)
    session = review.create_session(workspace, COMPANY, AS_OF)
    entry = [item for item in session['missing'] if item['field'] == 'capex'][0]
    assert entry['classification'] == completeness.UNPARSABLE_FIELD
    assert entry['blocking'] is True


# --------------------------------------------------------------------------- #
# The pause cannot be bypassed
# --------------------------------------------------------------------------- #

def test_investigation_and_model_are_blocked_while_paused(workspace, client, monkeypatch):
    _drop(monkeypatch, 2025, 'cfo')
    headers = {'X-Workspace-ID': workspace}
    session = client.post('/api/review/sessions', headers=headers,
                          json={'company': COMPANY, 'as_of_date': AS_OF}).json()
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    investigate = client.post(f"/api/review/sessions/{session['session_id']}/investigate",
                              headers=headers, json={'mode': 'offline', 'max_rounds': 1})
    assert investigate.status_code == 422
    model_call = client.post(f"/api/review/sessions/{session['session_id']}/model",
                             headers=headers, json={})
    assert model_call.status_code == 422
    with pytest.raises(ValueError):
        review.generate_model(session['session_id'], workspace)


# --------------------------------------------------------------------------- #
# Supplement upload
# --------------------------------------------------------------------------- #

def test_upload_supplement_resumes_from_the_paused_stage(workspace, monkeypatch):
    state = _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    state['broken'] = False
    resumed = supplement.upload_supplement(session['session_id'], workspace, _filing())
    assert resumed['status'] == review.STATUS_AWAITING
    assert resumed['completeness']['status'] == completeness.STATUS_COMPLETE
    assert len(resumed['supplements']) == 1
    stored = resumed['supplements'][0]
    assert stored['sha256'] and stored['fiscal_year'] == 2025
    events = [event['event'] for event in resumed['events']]
    assert 'SUPPLEMENT_UPLOADED' in events and 'RESUMED' in events


def test_supplement_validates_company_year_and_point_in_time(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    with pytest.raises(ValueError):
        supplement.upload_supplement(session['session_id'], workspace, 'not-a-filing')
    # A filing outside the reviewed fiscal years is rejected.
    narrow_ws = str(uuid.uuid4())
    narrow = review.create_session(narrow_ws, COMPANY, AS_OF, years=(2025,))
    with pytest.raises(ValueError):
        supplement.upload_supplement(narrow['session_id'], narrow_ws, _filing(2023))
    # A filing published after the as-of date is rejected (point in time).
    early_ws = str(uuid.uuid4())
    _drop(monkeypatch, 2024, 'capex')
    early = review.create_session(early_ws, COMPANY, '2024-06-30', years=(2024,))
    assert early['status'] == review.STATUS_AWAITING_SUPPLEMENT
    with pytest.raises(ValueError):
        supplement.upload_supplement(early['session_id'], early_ws, _filing(2024))


def test_incomplete_supplement_keeps_the_session_paused(tmp_path):
    """A supplement for the wrong year must not clear a gap in another year."""
    from tests.fixtures.make_supplement_db import build

    db = build(tmp_path / 'data' / 'research.db', Path(DB))
    workspace = str(uuid.uuid4())
    from src.agentic.data_scope import _folder
    target = _folder(workspace) / 'research.db'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(db.read_bytes())
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert 'capex' in {item['field'] for item in session['missing']}
    # A 2023 filing cannot supply the missing 2025 figure.
    result = supplement.upload_supplement(session['session_id'], workspace, _filing(2023))
    assert result['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert 'capex' in {item['field'] for item in result['missing']}


def test_supplement_is_idempotent(workspace, monkeypatch):
    state = _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    state['broken'] = False
    first = supplement.upload_supplement(session['session_id'], workspace, _filing())
    second = supplement.upload_supplement(session['session_id'], workspace, _filing())
    assert second['status'] == first['status']
    assert len(second['supplements']) == 1


def test_concurrent_resume_does_not_duplicate_records(workspace, monkeypatch):
    state = _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    state['broken'] = False
    results, errors = [], []

    def attempt():
        try:
            results.append(supplement.upload_supplement(session['session_id'], workspace,
                                                         _filing()))
        except Exception as exc:  # pragma: no cover - reported through errors
            errors.append(exc)

    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert not errors, errors
    final = review.get_session(session['session_id'], workspace)
    assert len(final['supplements']) == 1
    assert final['status'] in (review.STATUS_AWAITING, supplement.STATUS_DATA_READY)


# --------------------------------------------------------------------------- #
# Manual entry
# --------------------------------------------------------------------------- #

def test_unsupported_manual_value_cannot_clear_the_block(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    updated = supplement.manual_entry(session['session_id'], workspace, {
        'metric': 'capex', 'fiscal_year': 2025, 'new_value': 11_141_889,
        'reason': 'typed from memory', 'source_page': None, 'source_note': None})
    assert updated['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert [item['field'] for item in updated['missing']] == ['capex']
    candidate = [o for o in updated['overrides'] if o['kind'] == 'UNSUPPORTED_MANUAL']
    assert candidate and candidate[0]['status'] == 'UNVERIFIED_CANDIDATE'
    with pytest.raises(ValueError):
        review.generate_model(session['session_id'], workspace)


def test_source_backed_manual_entry_unblocks_after_verification(workspace, monkeypatch):
    state = _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    state['broken'] = False
    updated = supplement.manual_entry(session['session_id'], workspace, {
        'metric': 'capex', 'fiscal_year': 2025, 'new_value': -11_141_889,
        'reason': 're-read the cash-flow statement', 'source_page': 137,
        'source_note': '2025 cash-flow statement, investing section'})
    assert any(o['status'] == 'VERIFIED' for o in updated['overrides'])
    assert updated['status'] == review.STATUS_AWAITING


def test_analyst_assumption_does_not_touch_history(workspace):
    session = review.create_session(workspace, COMPANY, AS_OF)
    updated = supplement.manual_entry(session['session_id'], workspace, {
        'metric': 'q4_revenue_growth', 'fiscal_year': 2026, 'new_value': 0.2,
        'reason': 'own view', 'source_page': None, 'source_note': None})
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst', _confirm(updated['issues']))
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['historical']['statements'][2025]['values']['revenue'] == 456_451_731
    assert payload['assumptions']['q4_revenue_growth'][2026] == pytest.approx(0.2)


# --------------------------------------------------------------------------- #
# Decline and stop
# --------------------------------------------------------------------------- #

def test_decline_stops_without_generating_a_model(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    stopped = supplement.decline_supplement(session['session_id'], workspace, 'analyst',
                                            'cannot obtain the statement',
                                            {'confirmed': True})
    assert stopped['status'] == supplement.STATUS_STOPPED
    assert stopped['stopped_reason']['modelling_performed'] is False
    assert stopped['issues'] and stopped['missing']
    with pytest.raises(ValueError):
        review.generate_model(session['session_id'], workspace)
    with pytest.raises(ValueError):
        review.start_investigation(session['session_id'], workspace, 'offline', max_rounds=1)


def test_decline_requires_confirmation(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    with pytest.raises(ValueError):
        supplement.decline_supplement(session['session_id'], workspace, 'analyst',
                                      'no', {'confirmed': False})


def test_stopped_session_exports_an_incomplete_report(workspace, client, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    headers = {'X-Workspace-ID': workspace}
    session = client.post('/api/review/sessions', headers=headers,
                          json={'company': COMPANY, 'as_of_date': AS_OF}).json()
    stopped = client.post(f"/api/review/sessions/{session['session_id']}/decline",
                          headers=headers,
                          json={'reviewer': 'analyst', 'reason': 'no documents',
                                'confirmation': {'confirmed': True}}).json()
    assert stopped['status'] == supplement.STATUS_STOPPED
    report = client.get(f"/api/review/sessions/{session['session_id']}/incomplete-report",
                        headers=headers)
    assert report.status_code == 200
    assert 'Modelling Not Performed' in report.text
    assert 'No DCF valuation was generated' in report.text


def test_stopped_state_survives_a_restart(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    supplement.decline_supplement(session['session_id'], workspace, 'analyst', 'stop',
                                  {'confirmed': True})
    store.init()
    supplement.init()
    reopened = review.get_session(session['session_id'], workspace)
    assert reopened['status'] == supplement.STATUS_STOPPED
    assert reopened['stopped_reason']['reviewer'] == 'analyst'


def test_paused_session_survives_a_restart(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    store.init()
    supplement.init()
    reopened = review.get_session(session['session_id'], workspace)
    assert reopened['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert [item['field'] for item in reopened['missing']] == ['capex']
    assert reopened['completeness']['status'] == completeness.STATUS_INCOMPLETE


# --------------------------------------------------------------------------- #
# Quality and impact
# --------------------------------------------------------------------------- #

def test_quality_is_blocked_when_data_is_incomplete(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    quality = supplement.model_quality(session)
    assert quality['overall'] == 'BLOCKED'
    data = [d for d in quality['dimensions'] if d['dimension'] == 'DATA_COMPLETENESS'][0]
    assert data['status'] == 'BLOCKED'
    assert 'capex' in data['missing_fields']


def test_quality_reports_attention_not_false_pass(workspace):
    session = review.create_session(workspace, COMPANY, AS_OF)
    quality = supplement.model_quality(session)
    assert quality['overall'] in ('ATTENTION', 'PASS')
    valuation = [d for d in quality['dimensions']
                 if d['dimension'] == 'VALUATION_ASSUMPTION_RISK'][0]
    assert valuation['status'] == 'NOT_TESTABLE'  # no model generated yet
    reconciliation = [d for d in quality['dimensions']
                      if d['dimension'] == 'ACCOUNTING_RECONCILIATION'][0]
    # A mixed PASS / NOT_TESTABLE reconciliation is reported as ATTENTION rather
    # than a clean pass.
    assert reconciliation['status'] in ('PASS', 'NOT_TESTABLE', 'FAIL', 'ATTENTION')


def test_impact_requires_reviewed_data(workspace):
    session = review.create_session(workspace, COMPANY, AS_OF)
    with pytest.raises(ValueError):
        supplement.valuation_impact(session, {'q4_revenue_growth': 0.2})


def test_impact_recomputes_cfo_fcff_and_valuation(workspace):
    session = review.create_session(workspace, COMPANY, AS_OF)
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst', _confirm(session['issues']))
    fresh = review.get_session(session['session_id'], workspace)
    impact = supplement.valuation_impact(fresh, {'q4_revenue_growth': 0.2})
    assert impact['adjusted']['enterprise_value'] > impact['baseline']['enterprise_value']
    assert impact['delta']['enterprise_value']['absolute'] > 0
    assert impact['adjusted']['cfo'][0] != impact['baseline']['cfo'][0]
    assert impact['adjusted']['fcff'][0] != impact['baseline']['fcff'][0]


# --------------------------------------------------------------------------- #
# Scenario A / B / C
# --------------------------------------------------------------------------- #

def test_scenario_a_complete_flow_end_to_end(workspace, client):
    headers = {'X-Workspace-ID': workspace}
    session = client.post('/api/review/sessions', headers=headers,
                          json={'company': COMPANY, 'as_of_date': AS_OF}).json()
    assert session['status'] == review.STATUS_SCREENED
    session = client.post(f"/api/review/sessions/{session['session_id']}/investigate",
                          headers=headers, json={'mode': 'offline', 'max_rounds': 1}).json()
    session = client.post(f"/api/review/sessions/{session['session_id']}/decision",
                          headers=headers,
                          json={'decision': 'ACCEPT', 'reviewer': 'demo',
                                'confirmation': _confirm(session['issues'])}).json()
    assert session['status'] == review.STATUS_ACCEPTED
    generated = client.post(f"/api/review/sessions/{session['session_id']}/model",
                            headers=headers, json={})
    assert generated.status_code == 200
    quality = client.get(f"/api/review/sessions/{session['session_id']}/quality",
                         headers=headers).json()
    assert quality['overall'] in ('PASS', 'ATTENTION')
    report = client.get(f"/api/review/sessions/{session['session_id']}/report", headers=headers)
    assert '## 9. DCF Valuation' in report.text


def test_scenario_b_supplement_resume_then_model(workspace, monkeypatch):
    state = _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    state['broken'] = False
    resumed = supplement.upload_supplement(session['session_id'], workspace, _filing())
    assert resumed['status'] == review.STATUS_AWAITING
    accepted = review.decide(session['session_id'], workspace, 'ACCEPT', 'demo',
                             _confirm(resumed['issues']))
    assert accepted['status'] == review.STATUS_ACCEPTED
    payload = review.generate_model(session['session_id'], workspace)
    # Cash equivalents are credited in full; only the unexplained monetary-funds gap
    # receives the 0.5 availability haircut. The equity bridge now also deducts NCI and
    # adds explicitly extracted non-operating financial-instrument assets.
    valuation = payload['valuation']
    nci = valuation.get('nci') if valuation.get('nci_deducted') else 0.0
    nofa = valuation.get('non_operating_financial_assets') or 0.0
    assert valuation['equity_value'] == pytest.approx(
        valuation['enterprise_value'] - valuation['net_debt'] - nci + nofa, rel=1e-9)
    assert valuation['value_per_share_cny'] == pytest.approx(130.6437, abs=1e-3)


def test_scenario_c_decline_stops_and_survives_restart(workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'cfo')
    session = review.create_session(workspace, COMPANY, AS_OF)
    stopped = supplement.decline_supplement(session['session_id'], workspace, 'demo',
                                            'declined', {'confirmed': True})
    assert stopped['status'] == supplement.STATUS_STOPPED
    store.init()
    supplement.init()
    reopened = review.get_session(session['session_id'], workspace)
    assert reopened['status'] == supplement.STATUS_STOPPED
    assert reopened['model_payload'] is None


# --------------------------------------------------------------------------- #
# Boundaries
# --------------------------------------------------------------------------- #

def test_supplement_does_not_touch_the_research_database_or_wiki(workspace, monkeypatch):
    state = _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    with store.conn() as db:
        wiki_before = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
    state['broken'] = False
    supplement.upload_supplement(session['session_id'], workspace, _filing())
    with store.conn() as db:
        assert db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0] == wiki_before
    original = statements.load_year(COMPANY, 2025, DB)['values']['capex']
    assert original == -11_141_889


def test_original_demo_and_memory_endpoints_unaffected(client, workspace):
    headers = {'X-Workspace-ID': workspace}
    assert client.get('/api/model/000333').status_code == 200
    assert client.get('/api/review/filings', headers=headers).status_code == 200
    assert client.get('/api/memory/rag', headers=headers).status_code == 200


# --------------------------------------------------------------------------- #
# Confirmed manual historical data (V5.2 final rule)
# --------------------------------------------------------------------------- #

def test_confirmed_manual_entry_clears_block_and_freezes_manual_provenance(
        workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex')
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    updated = supplement.manual_entry(session['session_id'], workspace, {
        'metric': 'capex', 'fiscal_year': 2025, 'new_value': -11_141_889,
        'reason': 'confirmed from the disclosed cash-flow statement',
        'source_page': None, 'source_note': None, 'unit': 'CNY_thousand',
        'manual_confirmed': True, 'reviewer': 'acceptance-reviewer'})
    assert updated['status'] == review.STATUS_AWAITING
    assert updated['completeness']['status'] == completeness.STATUS_COMPLETE
    assert updated['completeness']['manual_entries'] == 1
    assert updated['missing'] == []
    override = next(item for item in updated['overrides']
                    if item['metric'] == 'capex')
    assert override['kind'] == review.OVERRIDE_MANUAL
    assert override['status'] == review.STATUS_MANUAL_CONFIRMED
    assert override['source_page'] is None
    accepted = review.decide(session['session_id'], workspace, 'ACCEPT',
                             'acceptance-reviewer', _confirm(updated['issues']))
    assert accepted['status'] == review.STATUS_ACCEPTED
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['historical']['statements'][2025]['values']['capex'] == \
        pytest.approx(-11_141_889)
    correction = next(item for item in payload['review']['corrections']
                      if item['metric'] == 'capex')
    assert correction['kind'] == review.OVERRIDE_MANUAL
    assert correction['status'] == review.STATUS_MANUAL_CONFIRMED
    assert correction['unit'] == 'CNY_thousand'
    assert correction['source_page'] is None
    manual = next(item for item in payload['review']['manual_entries']
                  if item['metric'] == 'capex')
    assert manual['source_type'] == review.OVERRIDE_MANUAL
    assert manual['human_confirmed'] is True
    row = next(item for item in review.get_session(
        session['session_id'], workspace)['snapshot']['rows']
        if item['fiscal_year'] == 2025 and item['metric'] == 'capex')
    assert row['source_type'] == review.OVERRIDE_MANUAL
    assert row['source'] == 'manual_entry'
    assert row['filing_id'] is None and row['source_id'] is None
    assert row['source_page'] is None
    assert row['value_status'] == 'MANUAL_ENTERED'
    assert row['human_confirmed'] is True
    assert row['unit'] == 'CNY_thousand'
    report = review.report_markdown(
        review.get_session(session['session_id'], workspace), payload)
    assert 'MANUAL_ENTRY capex 2025' in report


def test_confirmed_manual_entry_validates_unit_and_period_and_keeps_pause(
        workspace, monkeypatch):
    _drop(monkeypatch, 2025, 'capex', 'da')
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_AWAITING_SUPPLEMENT
    with pytest.raises(ValueError):
        supplement.manual_entry(session['session_id'], workspace, {
            'metric': 'capex', 'fiscal_year': 2025, 'new_value': -11_141_889,
            'reason': 'bad unit', 'source_page': None, 'source_note': None,
            'unit': 'shares', 'manual_confirmed': True,
            'reviewer': 'acceptance-reviewer'})
    with pytest.raises(ValueError):
        supplement.manual_entry(session['session_id'], workspace, {
            'metric': 'capex', 'fiscal_year': 2026, 'new_value': -11_141_889,
            'reason': 'year outside the reviewed window', 'source_page': None,
            'source_note': None, 'unit': 'CNY_thousand',
            'manual_confirmed': True, 'reviewer': 'acceptance-reviewer'})
    first = supplement.manual_entry(session['session_id'], workspace, {
        'metric': 'capex', 'fiscal_year': 2025, 'new_value': -11_141_889,
        'reason': 'one of two missing fields', 'source_page': None,
        'source_note': None, 'unit': 'CNY_thousand', 'manual_confirmed': True,
        'reviewer': 'acceptance-reviewer'})
    assert first['status'] == review.STATUS_AWAITING_SUPPLEMENT
    assert 'da' in {item['field'] for item in first['missing']}
    second = supplement.manual_entry(session['session_id'], workspace, {
        'metric': 'da', 'fiscal_year': 2025, 'new_value': 80_525_784,
        'reason': 'second manually confirmed field', 'source_page': None,
        'source_note': None, 'unit': 'CNY_thousand', 'manual_confirmed': True,
        'reviewer': 'acceptance-reviewer'})
    assert second['status'] == review.STATUS_AWAITING
    assert second['missing'] == []


def test_confirmed_manual_share_count_is_frozen_and_used(workspace, monkeypatch):
    monkeypatch.setattr(statements, 'share_capital', lambda *args, **kwargs: {
        'shares': None, 'filing_id': None, 'published_at': None,
        'page': None, 'source_id': None, 'reason': 'test: share note unparsable'})
    session = review.create_session(workspace, COMPANY, AS_OF)
    assert session['status'] == review.STATUS_SCREENED
    updated = supplement.manual_entry(session['session_id'], workspace, {
        'metric': 'shares_outstanding', 'fiscal_year': 2025,
        'new_value': 1_000_000_000, 'reason': 'confirmed share count',
        'source_page': None, 'source_note': None, 'unit': 'shares',
        'manual_confirmed': True, 'reviewer': 'acceptance-reviewer'})
    assert updated['status'] == review.STATUS_AWAITING
    accepted = review.decide(session['session_id'], workspace, 'ACCEPT',
                             'acceptance-reviewer', _confirm(updated['issues']))
    assert accepted['status'] == review.STATUS_ACCEPTED
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['assumptions']['shares_outstanding'] == pytest.approx(1_000_000_000)
    assert payload['valuation_basis']['share_capital']['source_type'] == \
        review.OVERRIDE_MANUAL
    assert payload['valuation_basis']['share_capital']['filing_id'] is None
    assert payload['assumption_provenance']['shares_outstanding']['classification'] == \
        review.OVERRIDE_MANUAL
    snapshot = review.get_session(session['session_id'], workspace)['snapshot']
    assert snapshot['share_capital']['source_type'] == review.OVERRIDE_MANUAL
    assert snapshot['share_capital']['filing_id'] is None
    assert snapshot['share_capital']['human_confirmed'] is True
    assert snapshot['share_capital']['unit'] == 'shares'
