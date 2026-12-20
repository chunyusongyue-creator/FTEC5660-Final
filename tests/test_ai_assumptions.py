"""AI forecast assumptions: evidence, validation, approval and model application."""
from __future__ import annotations

import json
import pathlib
import shutil

import pytest
from fastapi.testclient import TestClient

from src.finance import ai_assumptions, demo_eval, modes, model

TEMPLATE = 'data/processed/research.db'
PIT = modes.DEMO_PIT


@pytest.fixture
def db(tmp_path):
    target = tmp_path / 'research.sqlite'
    shutil.copyfile(TEMPLATE, target)
    return target


@pytest.fixture
def client(db, monkeypatch):
    from src.agentic import store
    monkeypatch.setattr(store, 'DATA_DB', db)
    from app import app
    return TestClient(app)


def _evidence(db):
    index = ai_assumptions.evidence_index(modes.DEMO_COMPANY, PIT, db)
    assert index
    return index


def _proposal(db, driver='revenue_growth', year=2025, proposed=0.05,
              evidence=None, direction='UP'):
    key = evidence or sorted(_evidence(db))[0]
    return {'driver': driver, 'year': year, 'proposed': proposed,
            'direction': direction, 'rationale': 'test rationale',
            'evidence_ids': [key], 'confidence': 'MEDIUM'}


# ------------------------------------------------------------------ validation
def test_proposal_is_verified_against_real_evidence(db):
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db,
                                  [_proposal(db)])
    assert result['valid_count'] == 1
    row = result['proposals'][0]
    assert row['validation_status'] == 'VERIFIED'
    assert row['approval_status'] == 'PROPOSED'
    assert row['traditional'] == pytest.approx(0.0944, rel=1e-3)


def test_proposal_without_evidence_is_rejected(db):
    proposal = _proposal(db)
    proposal['evidence_ids'] = []
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db, [proposal])
    assert result['valid_count'] == 0
    assert result['proposals'][0]['reasons'] == ['NO_EVIDENCE']


def test_invented_evidence_id_is_rejected(db):
    proposal = _proposal(db)
    proposal['evidence_ids'] = ['invented#p1']
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db, [proposal])
    assert result['proposals'][0]['validation_status'] == 'REJECTED'
    assert 'EVIDENCE_NOT_FOUND' in result['proposals'][0]['reasons']


def test_illegal_driver_is_rejected(db):
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db,
                                  [_proposal(db, driver='revenue')])
    assert 'DRIVER_NOT_SUPPORTED' in result['proposals'][0]['reasons']


def test_illegal_period_is_rejected(db):
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db,
                                  [_proposal(db, year=2024)])
    assert 'PERIOD_NOT_FORECASTABLE' in result['proposals'][0]['reasons']


def test_out_of_range_value_is_rejected(db):
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db,
                                  [_proposal(db, proposed=9.0)])
    assert 'VALUE_OUT_OF_RANGE' in result['proposals'][0]['reasons']


def test_contradictory_reuse_of_evidence_is_rejected(db):
    key = sorted(_evidence(db))[0]
    proposals = [_proposal(db, evidence=key, direction='UP'),
                 _proposal(db, driver='gross_margin', evidence=key, direction='DOWN')]
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db, proposals)
    assert result['valid_count'] == 1
    assert any('EVIDENCE_CONTRADICTORY_REUSE' in row['reasons']
               for row in result['proposals'])


def test_pit_violation_is_rejected(db):
    evidence = ai_assumptions.evidence_index(modes.DEMO_COMPANY, '2026-12-03', db)
    later = [key for key, item in evidence.items() if item['published_at'] > PIT]
    assert later, 'a post-PIT filing must exist to test the boundary'
    # Post-PIT filings are absent from the PIT evidence index entirely, so a
    # proposal citing them can never be verified.
    pit_index = ai_assumptions.evidence_index(modes.DEMO_COMPANY, PIT, db)
    assert all(item['published_at'] <= PIT for item in pit_index.values())
    assert later[0] not in pit_index
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db,
                                  [_proposal(db, evidence=later[0])])
    assert 'EVIDENCE_NOT_FOUND' in result['proposals'][0]['reasons']


# ------------------------------------------------------------------ approval
def test_unverified_proposal_cannot_be_approved(db):
    proposal = _proposal(db)
    proposal['evidence_ids'] = ['invented#p1']
    ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db, [proposal])
    stored = ai_assumptions.stored(modes.DEMO_COMPANY, 'fixed_demo', PIT, db)
    with pytest.raises(ValueError, match='cannot be approved'):
        ai_assumptions.decide(modes.DEMO_COMPANY, 'fixed_demo', PIT, db,
                              {stored[0]['proposal_id']: 'APPROVED'})


def test_rejection_leaves_the_model_unchanged(db):
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db,
                                  [_proposal(db)])
    proposal_id = result['proposals'][0]['proposal_id']
    before = model.run(modes.DEMO_COMPANY, db, mode='fixed_demo')['scenarios']['base']
    ai_assumptions.decide(modes.DEMO_COMPANY, 'fixed_demo', PIT, db,
                          {proposal_id: 'REJECTED'})
    after = model.run(modes.DEMO_COMPANY, db, mode='fixed_demo')['scenarios']['base']
    assert after['years'][0]['income_statement']['revenue'] == \
        pytest.approx(before['years'][0]['income_statement']['revenue'])
    assert ai_assumptions.approved_assumptions(modes.DEMO_COMPANY, 'fixed_demo',
                                               PIT, db) == {}


def test_approval_recomputes_the_same_engine(db):
    result = ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db,
                                  [_proposal(db, proposed=0.20)])
    proposal_id = result['proposals'][0]['proposal_id']
    ai_assumptions.decide(modes.DEMO_COMPANY, 'fixed_demo', PIT, db,
                          {proposal_id: 'APPROVED'})
    overlay = ai_assumptions.approved_assumptions(modes.DEMO_COMPANY, 'fixed_demo',
                                                  PIT, db)
    assert overlay == {'revenue_growth': {2025: 0.20}}
    baseline = model.run(modes.DEMO_COMPANY, db, mode='fixed_demo')
    assisted = model.run(modes.DEMO_COMPANY, db, mode='fixed_demo',
                         assumptions=overlay)
    base_revenue = baseline['scenarios']['base']['years'][0]['income_statement']['revenue']
    ai_revenue = assisted['scenarios']['base']['years'][0]['income_statement']['revenue']
    assert ai_revenue > base_revenue
    assert assisted['checks']['balance_sheet_balances'] is True
    assert assisted['checks']['cash_flow_ties'] is True
    assert assisted['valuation']['enterprise_value'] != \
        pytest.approx(baseline['valuation']['enterprise_value'])


def test_traditional_snapshot_is_not_overwritten(db):
    frozen = demo_eval.freeze_forecast(db)
    ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db, [_proposal(db)])
    again = demo_eval.freeze_forecast(db)
    assert again['snapshot_hash'] == frozen['snapshot_hash']


# ------------------------------------------------------------------ API and cost
def test_api_requires_paid_authorisation(client):
    response = client.post('/api/model/000333/ai-investigate',
                           json={'mode': 'fixed_demo', 'confirm_paid': False})
    assert response.json()['status'] == 'AI_NOT_AUTHORISED'


def test_api_reports_no_key_without_fabricating(client, monkeypatch):
    monkeypatch.delenv('DEEPSEEK_API_KEY', raising=False)
    response = client.post('/api/model/000333/ai-investigate',
                           json={'mode': 'fixed_demo', 'confirm_paid': True})
    assert response.status_code == 200
    assert response.json()['status'] == 'AI_NOT_CONFIGURED'
    assert response.json().get('proposals', []) == []


def test_api_lists_and_decides_proposals(client, db):
    ai_assumptions.build(modes.DEMO_COMPANY, PIT, 'fixed_demo', db, [_proposal(db)])
    listing = client.get('/api/model/000333/ai-proposals?mode=fixed_demo').json()
    assert listing['count'] == 1
    proposal_id = listing['proposals'][0]['proposal_id']
    decided = client.post('/api/model/000333/ai-decide',
                          json={'mode': 'fixed_demo',
                                'decisions': {proposal_id: 'APPROVED'}}).json()
    assert decided['approved'] == [proposal_id]
    assisted = client.get('/api/model/000333/ai-model?mode=fixed_demo')
    assert assisted.status_code == 200
    assert assisted.json()['assumptions_source'] == 'AI_ASSISTED'


def test_api_rejects_illegal_period_with_422(client):
    response = client.get('/api/model/000333?mode=uploaded&as_of=2026-12-03')
    years = response.json()['forecast_years']
    bad = client.post('/api/model/000333?mode=uploaded',
                      json={'as_of_date': '2026-12-03',
                            'assumptions': {'revenue_growth': {2026: 0.1}}})
    assert bad.status_code == 422
    assert years == [2027, 2028, 2029]


def test_uploaded_mode_proposals_use_its_own_years(db):
    result = ai_assumptions.build(modes.DEMO_COMPANY, '2026-12-03', 'uploaded', db, [])
    assert result['forecast_years'] == [2027, 2028, 2029]
    assert result['research_pit'] == '2026-12-03'

def test_ai_provider_failure_is_502_and_does_not_write(client, monkeypatch):
    monkeypatch.setenv('DEEPSEEK_API_KEY', 'test-key-not-used')
    before = client.get('/api/model/000333/ai-proposals?mode=fixed_demo').json()['count']
    from src.agentic import model as agentic_model
    monkeypatch.setattr(agentic_model.DeepSeek, 'json',
                        lambda *args, **kwargs: (_ for _ in ()).throw(
                            RuntimeError('simulated provider outage')))
    response = client.post('/api/model/000333/ai-investigate',
                           json={'mode': 'fixed_demo', 'confirm_paid': True})
    assert response.status_code == 502
    detail = response.json()['detail']
    assert detail['status'] == 'AI_FAILED'
    assert detail['assumptions_unchanged'] is True
    after = client.get('/api/model/000333/ai-proposals?mode=fixed_demo').json()['count']
    assert after == before
