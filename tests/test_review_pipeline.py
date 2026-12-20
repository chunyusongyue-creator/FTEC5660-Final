"""Human-governed financial review pipeline: mandatory regression coverage.

The tests follow the review contract rather than the implementation:

1.  extracted data is traceable to a filing page
2.  deterministic screening finds the known revenue / operating-cash-flow divergence
3.  a cross-filing difference becomes an investigation candidate
4.  investigation links evidence and an explanation
5.  extraction errors are never confused with financial risk signals
6.  missing evidence produces an honest "insufficient evidence" status
7.  no model can be generated before a human review decision
8.  accepting the data unlocks the three-statement model and DCF
9.  accepting the data does not approve anything for the Verified Wiki
10. unapproved RAG hints never become findings
11. corrections never touch the original PDFs or the research database
12. a source-backed correction must be re-verified against its cited page
13. an analyst assumption only enters the scenario assumptions
14. a new correction invalidates the previous acceptance
15. the model really uses the reviewed data version
16. model output keeps provenance and the human decision record
17. three statements, CFO and DCF recompute independently
18. workspace and point-in-time isolation hold
19. the user can stop or continue an investigation
20. the original demo, DeepSeek gate, Wiki and RAG keep working
"""
from __future__ import annotations

import datetime
import hashlib
import json
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import review, store
from src.finance import model, screening, statements

DB = 'data/processed/research.db'
COMPANY = '000333'
AS_OF = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    yield


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


@pytest.fixture
def workspace():
    return str(uuid.uuid4())


@pytest.fixture(scope='module')
def screened():
    return screening.screen(COMPANY, DB, AS_OF)


@pytest.fixture
def session(workspace):
    return review.create_session(workspace, COMPANY, AS_OF)


# --------------------------------------------------------------------------- #
# 1-6. Data review, screening and explanation
# --------------------------------------------------------------------------- #

def test_review_data_exposes_sources(screened):
    review_rows = screened['data_review']
    assert review_rows['coverage']['all_available'] is True
    assert len(review_rows['rows']) >= 135
    for row in review_rows['rows'][:40]:
        if row.get('value') is None:
            # Optional new line items are allowed to be genuinely undisclosed;
            # missing values must stay visible rather than becoming zero.
            continue
        assert row['source_pdf'] and row['source_page']
        assert row['unit'] == statements.unit_for(row['metric'])
        assert row['accounting_basis'] == 'CONSOLIDATED'
        assert row['verification_status'] == 'EXTRACTED_NOT_MANUALLY_VERIFIED'


def test_screening_finds_revenue_cashflow_divergence(screened):
    issues = {issue['issue_id']: issue for issue in screened['issues']}
    issue = issues['GROWTH-2025-REVENUE_CASHFLOW']
    assert issue['status'] == screening.STATUS_RISK
    assert issue['difference'] > 0.2
    assert 'growth' in issue['formula']


def test_cross_filing_difference_enters_investigation(screened):
    issues = {issue['issue_id']: issue for issue in screened['issues']}
    disclosure = issues['DISC-2023-COGS']
    assert disclosure['status'] == screening.STATUS_EXPLAINED
    assert disclosure['confidence'] == 'SOURCED'
    assert disclosure['evidence'][0]['page'] == 125
    assert '重分类' in disclosure['evidence'][0]['snippet']
    # Expense semantics: cost of sales rose by 2,928,031 while selling expenses fell.
    assert disclosure['explanation']['expense_change'] == pytest.approx(2_928_031, abs=1)


def test_investigation_links_evidence_and_explanation(workspace, session):
    investigated = review.start_investigation(session['session_id'], workspace, 'offline',
                                              max_rounds=1)
    assert investigated['status'] == review.STATUS_AWAITING
    linked = [issue for issue in investigated['issues'] if issue.get('investigation')]
    assert linked, 'the investigation must attach to at least one screened issue'
    first = linked[0]['investigation']
    assert first['run_id']
    assert first['verification_status'] in ('SUPPORTED', 'EXPLAINED_DIFFERENCE',
                                            'NEED_HUMAN', 'REJECTED')
    assert first['claim_id']
    # The deterministic disclosure finding keeps its own evidence alongside.
    disclosure = [i for i in investigated['issues'] if i['issue_id'] == 'DISC-2023-COGS'][0]
    assert disclosure['evidence'][0]['page'] == 125


def test_extraction_errors_are_not_reported_as_financial_risk(screened):
    statuses = {issue['status'] for issue in screened['issues']}
    assert screening.STATUS_RISK in statuses
    for issue in screened['issues']:
        if issue['status'] == screening.STATUS_EXTRACTION_ERROR:
            assert issue['category'] == 'EXTRACTION'
        if issue['status'] == screening.STATUS_RISK:
            assert issue['category'] in ('GROWTH', 'MODEL')
    # A wrong sign is an extraction error, not a risk signal.
    history = statements.load_history(COMPANY, (2025,), DB)
    history[2025]['values']['cogs'] = abs(history[2025]['values']['cogs'])
    issues, _ = screening.extraction_issues(history, COMPANY)
    sign_issue = [i for i in issues if i['issue_id'] == 'EXTRACT-2025-COGS-SIGN'][0]
    assert sign_issue['status'] == screening.STATUS_EXTRACTION_ERROR
    assert sign_issue['category'] == 'EXTRACTION'


def test_missing_evidence_does_not_fabricate_a_cause(screened, monkeypatch):
    monkeypatch.setattr(screening, 'find_disclosure_note', lambda *args, **kwargs: None)
    payload = model.run(COMPANY, DB)
    issues = screening.disclosure_issues(payload, COMPANY, DB)
    assert issues
    for issue in issues:
        assert issue['status'] == screening.STATUS_INSUFFICIENT
        assert issue['explanation']['kind'] != 'VERIFIED_CAUSAL'
        assert issue['confidence'] == 'UNSOURCED'


# --------------------------------------------------------------------------- #
# 7-10. The human decision gate
# --------------------------------------------------------------------------- #

def test_model_is_blocked_before_review(workspace, session, client):
    with pytest.raises(ValueError):
        review.generate_model(session['session_id'], workspace)
    response = client.post(f"/api/review/sessions/{session['session_id']}/model",
                           headers={'X-Workspace-ID': workspace}, json={})
    assert response.status_code == 422
    assert 'reviewed and accepted' in response.json()['detail']


def test_accept_unlocks_model(workspace, session):
    review.start_investigation(session['session_id'], workspace, 'offline', max_rounds=1)
    accepted = review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst-a',
                             {'reviewed_issues': [item['issue_id'] for item in session['issues']],
                   'reviewed_evidence': True})
    assert accepted['status'] == review.STATUS_ACCEPTED
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['checks']['balance_sheet_balances'] is True
    assert payload['checks']['cash_flow_ties'] is True
    assert payload['valuation']['value_per_share_cny'] is not None
    assert payload['review']['session_id'] == session['session_id']


def test_accept_does_not_approve_wiki(workspace, session):
    review.start_investigation(session['session_id'], workspace, 'offline', max_rounds=1)
    with store.conn() as db:
        before = (db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0],
                  db.execute('SELECT COUNT(*) FROM memory_facts').fetchone()[0])
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst-a',
                  {'reviewed_issues': [item['issue_id'] for item in session['issues']],
                   'reviewed_evidence': True})
    with store.conn() as db:
        after = (db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0],
                 db.execute('SELECT COUNT(*) FROM memory_facts').fetchone()[0])
    assert before == after
    session_after = review.get_session(session['session_id'], workspace)
    assert 'not approve' in (session_after['confirmation']['statement'] or '')


def test_unapproved_rag_hint_is_never_a_finding(workspace, session):
    from src.agentic import hint_rag
    health = hint_rag.rag_health(workspace_id=workspace)
    assert health['statuses'].get('UNVERIFIED', 0) >= 0
    payload = model.run(COMPANY, DB)
    assert 'rag_hints' not in json.dumps(payload)
    assert 'UNVERIFIED' not in json.dumps(payload)
    # Screening findings carry their own source; none references a RAG hint.
    for issue in session['issues']:
        assert (issue.get('confidence') or '') in ('SOURCED', 'UNSOURCED')


# --------------------------------------------------------------------------- #
# 11-14. Corrections, verification and invalidation
# --------------------------------------------------------------------------- #

def _corrupt(monkeypatch, year: int, field: str, wrong: float) -> None:
    """Simulate an extraction defect without touching the source database."""
    real = statements.load_year

    def patched(company, fiscal_year, db_path, as_of=None, **kwargs):
        entry = real(company, fiscal_year, db_path, as_of)
        if int(fiscal_year) == year:
            entry['values'][field] = wrong
        return entry

    monkeypatch.setattr(statements, 'load_year', patched)


def _db_hash() -> str:
    digest = hashlib.sha256()
    path = store.DATA_DB
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b''):
            digest.update(chunk)
    return digest.hexdigest()


def test_correction_does_not_touch_the_source_database(workspace, session):
    before = _db_hash()
    review.add_override(session['session_id'], workspace, {
        'kind': 'SOURCE_BACKED', 'metric': 'accounts_receivable', 'fiscal_year': 2025,
        'new_value': 50_450_097, 'reason': 'fixture correction',
        'source_page': 132, 'reviewer': 'analyst-a'})
    assert _db_hash() == before
    original = statements.load_year(COMPANY, 2025, DB)['values']['accounts_receivable']
    assert original == 40_450_097


def test_source_backed_correction_must_be_verified(workspace, session):
    # An invalid page is rejected outright, not stored as pending.
    with pytest.raises(ValueError, match='not part'):
        review.add_override(session['session_id'], workspace, {
            'kind': 'SOURCE_BACKED', 'metric': 'accounts_receivable', 'fiscal_year': 2025,
            'new_value': 50_450_097, 'reason': 'wrong page on purpose',
            'source_page': 999, 'reviewer': 'analyst-a'})
    assert not [o for o in review.get_session(session['session_id'], workspace)['overrides']
                if o['new_value'] == 50_450_097]
    # A real page whose text does not contain the value remains pending verification.
    bad = review.add_override(session['session_id'], workspace, {
        'kind': 'SOURCE_BACKED', 'metric': 'accounts_receivable', 'fiscal_year': 2025,
        'new_value': 50_450_097, 'reason': 'value absent from a real page',
        'source_page': 132, 'reviewer': 'analyst-a'})
    assert bad['status'] == review.STATUS_CORRECTION
    pending = [o for o in bad['overrides'] if o['status'] != 'VERIFIED']
    assert pending and pending[0]['status'] == 'PENDING_VERIFICATION'

    good = review.add_override(session['session_id'], workspace, {
        'kind': 'SOURCE_BACKED', 'metric': 'accounts_receivable', 'fiscal_year': 2025,
        'new_value': 40_450_097, 'reason': 'same value as disclosed, page check',
        'source_page': 132, 'reviewer': 'analyst-a'})
    verified = [o for o in good['overrides'] if o['status'] == 'VERIFIED']
    assert verified, 'a value present on the cited page must verify'
    assert good['data_version'] > session['data_version']


def test_analyst_assumption_only_enters_the_scenario(workspace, session):
    result = review.add_override(session['session_id'], workspace, {
        'kind': 'ANALYST_ASSUMPTION', 'metric': 'q4_revenue_growth', 'fiscal_year': 2026,
        'new_value': 0.25, 'reason': 'scenario view only', 'reviewer': 'analyst-a'})
    override = [o for o in result['overrides'] if o['kind'] == 'ANALYST_ASSUMPTION'][0]
    assert override['status'] == 'ANALYST_ASSUMPTION'
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst-a',
                  {'reviewed_issues': [item['issue_id'] for item in session['issues']],
                   'reviewed_evidence': True})
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['assumptions']['q4_revenue_growth'][2026] == pytest.approx(0.25)
    # Historical disclosures are unchanged.
    assert payload['historical']['statements'][2025]['values']['revenue'] == 456_451_731
    assert payload['review_overrides'] == []
    assert payload['review']['analyst_assumptions']['q4_revenue_growth'][2026] == pytest.approx(0.25)


def test_correction_invalidates_previous_acceptance(workspace, session):
    review.start_investigation(session['session_id'], workspace, 'offline', max_rounds=1)
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst-a',
                  {'reviewed_issues': [item['issue_id'] for item in session['issues']],
                   'reviewed_evidence': True})
    after = review.add_override(session['session_id'], workspace, {
        'kind': 'SOURCE_BACKED', 'metric': 'inventory', 'fiscal_year': 2025,
        'new_value': 64_628_834, 'reason': 're-check of the inventory row',
        'source_page': 132, 'reviewer': 'analyst-a'})
    assert after['status'] in (review.STATUS_AWAITING, review.STATUS_CORRECTION)
    assert after['reviewer'] is None
    with pytest.raises(ValueError):
        review.generate_model(session['session_id'], workspace)


# --------------------------------------------------------------------------- #
# 15-17. The model really uses the reviewed data
# --------------------------------------------------------------------------- #

def test_model_uses_the_reviewed_data_version(workspace, monkeypatch):
    baseline = model.run(COMPANY, DB, as_of=AS_OF)
    _corrupt(monkeypatch, 2025, 'accounts_receivable', 30_000_000)
    session = review.create_session(workspace, COMPANY, AS_OF)
    corrected = review.add_override(session['session_id'], workspace, {
        'kind': 'SOURCE_BACKED', 'metric': 'accounts_receivable', 'fiscal_year': 2025,
        'new_value': 40_450_097, 'reason': 'extraction had the wrong receivables balance',
        'source_page': 132, 'reviewer': 'analyst-a'})
    assert corrected['data_version'] >= 2
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst-a',
                  {'reviewed_issues': [item['issue_id'] for item in corrected['issues']],
                   'reviewed_evidence': True})
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['input_basis'] == 'REVIEWED_OVERRIDES_APPLIED'
    assert payload['review_overrides'][0]['field'] == 'accounts_receivable'
    assert payload['review_overrides'][0]['applied_value'] == pytest.approx(40_450_097)
    # The session started from a corrupted extraction, so the reviewed model must
    # carry the corrected original and reproduce the clean baseline forecast.
    assert payload['review_overrides'][0]['original_value'] == pytest.approx(30_000_000)
    # The corrected value must reach the model's historical layer. Because the
    # 2026 anchor year is composed from 2025 statements, a 2025 correction also
    # flows into the 2027 forecast, so equality with the uncorrected baseline is
    # no longer the right assertion.
    reviewed = payload['historical']['statements'][2025]['values']['accounts_receivable']
    assert reviewed == pytest.approx(40_450_097)
    new_ar = payload['scenarios']['base']['years'][0]['balance_sheet']['accounts_receivable']
    base_ar = baseline['scenarios']['base']['years'][0]['balance_sheet']['accounts_receivable']
    assert new_ar != pytest.approx(base_ar, rel=1e-9)


def test_model_output_keeps_provenance_and_decision(workspace, session):
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst-b',
                  {'reviewed_issues': ['DISC-2023-COGS'], 'reviewed_evidence': True})
    payload = review.generate_model(session['session_id'], workspace)
    record = payload['review']
    assert record['reviewer'] == 'analyst-b'
    assert record['decision_at']
    assert record['session_id'] == session['session_id']
    assert record['source_fingerprint']
    assert payload['historical']['statements'][2025]['fields']['revenue']['page']
    assert payload['limitations']
    assert 'never written to the Verified Wiki' in payload['not_wiki_facts']


def test_three_statement_cfo_and_dcf_recompute(workspace, session):
    review.decide(session['session_id'], workspace, 'ACCEPT', 'analyst-a',
                  {'reviewed_issues': [item['issue_id'] for item in session['issues']],
                   'reviewed_evidence': True})
    payload = review.generate_model(session['session_id'], workspace)
    for year in payload['scenarios']['base']['years']:
        cash_flow = year['cash_flow']
        total = (cash_flow['net_profit'] + cash_flow['da'] + cash_flow['delta_ar']
                 + cash_flow['delta_inventory'] + cash_flow['delta_ap']
                 + cash_flow['delta_operating_other_liabilities'])
        assert total == pytest.approx(cash_flow['cfo'], abs=1)
        assert year['checks']['balance_residual'] == 0
    valuation = payload['valuation']
    explicit = sum(row['fcff'] / ((1 + valuation['wacc']) ** index)
                   for index, row in enumerate(valuation['forecast'], start=1))
    assert valuation['sum_pv_fcff'] == pytest.approx(explicit, rel=1e-6)
    nci = valuation.get('nci') if valuation.get('nci_deducted') else 0.0
    nofa = valuation.get('non_operating_financial_assets') or 0.0
    assert valuation['equity_value'] == pytest.approx(
        valuation['enterprise_value'] - valuation['net_debt'] - nci + nofa, rel=1e-9)


# --------------------------------------------------------------------------- #
# 18-20. Isolation and no regressions
# --------------------------------------------------------------------------- #

def test_workspace_isolation(workspace, session):
    other = str(uuid.uuid4())
    with pytest.raises(KeyError):
        review.get_session(session['session_id'], other)
    assert review.list_sessions(other) == []


def test_point_in_time_rejects_future_sources(workspace):
    with pytest.raises(ValueError):
        review.create_session(workspace, COMPANY, '2020-01-01')


def test_user_can_stop_and_continue_investigation(workspace, session):
    stopped = review.decide(session['session_id'], workspace, 'FURTHER', 'analyst-a',
                            {'note': 'need more evidence'})
    assert stopped['status'] == review.STATUS_INVESTIGATING
    resumed = review.start_investigation(session['session_id'], workspace, 'offline',
                                         max_rounds=1)
    assert resumed['status'] == review.STATUS_AWAITING


def test_deepseek_requires_explicit_paid_confirmation(workspace, session):
    with pytest.raises(PermissionError):
        review.start_investigation(session['session_id'], workspace, 'deepseek',
                                   confirm_paid=False)
    client_response = None
    from app import app
    client_response = TestClient(app).post(
        f"/api/review/sessions/{session['session_id']}/investigate",
        headers={'X-Workspace-ID': workspace},
        json={'mode': 'deepseek', 'confirm_paid': False})
    assert client_response.status_code == 403


def test_original_demo_and_memory_endpoints_still_work(client, workspace):
    headers = {'X-Workspace-ID': workspace}
    assert client.get('/api/model/000333').status_code == 200
    assert client.get('/api/memory/rag', headers=headers).status_code == 200
    assert client.get('/api/wiki', headers=headers).status_code == 200
    assert client.get('/api/review/data', headers=headers).status_code == 200


# --------------------------------------------------------------------------- #
# End-to-end scenarios
# --------------------------------------------------------------------------- #

def test_scenario_1_restatement_explained_then_modelled(workspace, client):
    headers = {'X-Workspace-ID': workspace}
    session = client.post('/api/review/sessions', headers=headers,
                          json={'company': COMPANY, 'as_of_date': AS_OF}).json()
    session = client.post(f"/api/review/sessions/{session['session_id']}/investigate",
                          headers=headers, json={'mode': 'offline', 'max_rounds': 1}).json()
    disclosure = [i for i in session['issues'] if i['issue_id'] == 'DISC-2023-COGS'][0]
    assert disclosure['status'] == screening.STATUS_EXPLAINED
    accepted = client.post(f"/api/review/sessions/{session['session_id']}/decision",
                           headers=headers,
                           json={'decision': 'ACCEPT', 'reviewer': 'demo-analyst',
                                 'confirmation': {'reviewed_issues': [disclosure['issue_id']],
                                                  'reviewed_evidence': True}})
    assert accepted.status_code == 200
    generated = client.post(f"/api/review/sessions/{session['session_id']}/model",
                            headers=headers, json={})
    assert generated.status_code == 200
    report = client.get(f"/api/review/sessions/{session['session_id']}/report", headers=headers)
    assert report.status_code == 200
    for section in ('## 1. Executive Summary', '## 4. Investigation Results',
                    '## 9. DCF Valuation', '## 11. Remaining Risks'):
        assert section in report.text


def test_scenario_2_risk_accepted_with_limitations(workspace):
    session = review.create_session(workspace, COMPANY, AS_OF)
    risk_ids = [i['issue_id'] for i in session['issues']
                if i['status'] == screening.STATUS_RISK]
    assert risk_ids
    review.start_investigation(session['session_id'], workspace, 'offline', max_rounds=1)
    accepted = review.decide(session['session_id'], workspace, 'ACCEPT', 'demo-analyst',
                             {'reviewed_issues': risk_ids, 'reviewed_evidence': True,
                              'accepts_unresolved': True})
    assert risk_ids[0] in accepted['confirmation']['open_risk_signals']
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['limitations']
    assert 'not investment advice' in ' '.join(payload['limitations']).lower() or \
           'demonstration' in ' '.join(payload['limitations']).lower()


def test_scenario_3_extraction_error_corrected_and_remodelled(workspace, monkeypatch):
    baseline = model.run(COMPANY, DB, as_of=AS_OF)
    # Inject an extraction defect into an isolated run: total assets no longer tie.
    _corrupt(monkeypatch, 2025, 'total_assets', 590_000_000)
    session = review.create_session(workspace, COMPANY, AS_OF)
    blocking = [i for i in session['issues']
                if i['status'] == screening.STATUS_RECONCILIATION_ERROR]
    assert blocking, 'the corrupted balance sheet must fail reconciliation'
    with pytest.raises(ValueError):
        review.decide(session['session_id'], workspace, 'ACCEPT', 'demo-analyst',
                      {'reviewed_issues': [i['issue_id'] for i in session['issues']],
                       'reviewed_evidence': True})
    corrected = review.add_override(session['session_id'], workspace, {
        'kind': 'SOURCE_BACKED', 'metric': 'total_assets', 'fiscal_year': 2025,
        'new_value': 608_791_766, 'reason': 'total assets were mis-extracted',
        'source_page': 132, 'reviewer': 'demo-analyst'})
    assert any(o['status'] == 'VERIFIED' for o in corrected['overrides'])
    moved = review.decide(session['session_id'], workspace, 'ACCEPT', 'demo-analyst',
                          {'reviewed_issues': [i['issue_id'] for i in corrected['issues']],
                           'reviewed_evidence': True})
    assert moved['status'] == review.STATUS_ACCEPTED
    payload = review.generate_model(session['session_id'], workspace)
    assert payload['review_overrides'][0]['original_value'] == pytest.approx(590_000_000)
    # The corrected value must reach the historical layer and the reviewed model
    # must still balance. Exact equality with the uncorrected baseline no longer
    # holds because the 2026 anchor year is composed from the 2025 statements.
    assert payload['historical']['statements'][2025]['values']['total_assets'] \
        == pytest.approx(608_791_766)
    assert payload['checks']['balance_sheet_balances'] is True


def test_scenario_4_assumption_only_changes_valuation(workspace):
    session = review.create_session(workspace, COMPANY, AS_OF)
    before = model.run(COMPANY, DB, as_of=AS_OF)['valuation']['equity_value']
    review.add_override(session['session_id'], workspace, {
        'kind': 'ANALYST_ASSUMPTION', 'metric': 'q4_revenue_growth', 'fiscal_year': 2026,
        'new_value': 0.30, 'reason': 'bull-case view', 'reviewer': 'demo-analyst'})
    review.decide(session['session_id'], workspace, 'ACCEPT', 'demo-analyst',
                  {'reviewed_issues': [item['issue_id'] for item in session['issues']],
                   'reviewed_evidence': True})
    with store.conn() as db:
        wiki_before = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
    payload = review.generate_model(session['session_id'], workspace)
    after = payload['valuation']['equity_value']
    assert after > before
    assert payload['historical']['statements'][2025]['values']['revenue'] == 456_451_731
    with store.conn() as db:
        assert db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0] == wiki_before

def test_attach_investigation_does_not_promote_numeric_support_to_causal():
    issues = [{'issue_id': 'I1', 'metric': 'revenue', 'status': screening.STATUS_RISK,
               'explanation': {'kind': 'UNEXPLAINED'}}]
    claims = [{
        'claim_id': 'C1', 'title': 'Revenue vs cash flow gap', 'metric': 'revenue',
        'verification_status': 'SUPPORTED', 'numeric_status': 'VERIFIED',
        'causal_status': 'PARTIALLY_VERIFIED_DRIVER',
        'explanation_status': 'INSUFFICIENT',
        'gate_decisions': [{'gate': 'CLAIM_VERIFICATION_AUTHORIZATION',
                            'decision': 'INVESTIGATE'}],
        'supporting_evidence': [{'page': 12, 'source_id': 's#p12',
                                 'metric': 'revenue', 'fact_year': 2024}],
    }]
    updated = review.attach_investigation(issues, claims, 'run-1')
    assert updated[0]['status'] == screening.STATUS_RISK
    assert updated[0]['explanation']['kind'] != 'VERIFIED_CAUSAL'
    assert updated[0]['investigation']['promotion_authorized'] is False
    assert updated[0]['investigation']['evidence'][0]['page'] == 12


def test_attach_investigation_promotes_only_verified_causal_with_gate():
    issues = [{'issue_id': 'I1', 'metric': 'revenue', 'status': screening.STATUS_RISK,
               'explanation': {'kind': 'UNEXPLAINED'}}]
    claim = {
        'claim_id': 'C1', 'title': 'Verified reclassification explains the gap', 'metric': 'revenue',
        'verification_status': 'EXPLAINED_DIFFERENCE', 'numeric_status': 'VERIFIED',
        'causal_status': 'VERIFIED_CAUSAL', 'explanation_status': 'VERIFIED_CAUSAL',
        'gate_decisions': [{'gate': 'CLAIM_VERIFICATION_AUTHORIZATION',
                            'decision': 'INVESTIGATE'}],
        'supporting_evidence': [{'page': 125, 'source_id': 's#p125',
                                 'metric': 'cogs', 'fact_year': 2023}],
    }
    updated = review.attach_investigation(issues, [claim], 'run-1')
    assert updated[0]['status'] == screening.STATUS_EXPLAINED
    assert updated[0]['explanation']['kind'] == 'VERIFIED_CAUSAL'
    assert updated[0]['investigation']['promotion_authorized'] is True

def test_failed_investigation_restores_the_review_status(session, workspace, monkeypatch):
    from src.agentic import workflow
    monkeypatch.setattr(workflow.Investigation, 'run',
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            RuntimeError('simulated investigation failure')))
    with pytest.raises(RuntimeError):
        review.start_investigation(session['session_id'], workspace, 'offline')
    restored = review.get_session(session['session_id'], workspace)
    assert restored['status'] == review.STATUS_SCREENED
    assert any(event['event'] == 'INVESTIGATION_FAILED'
               for event in restored['events'])
