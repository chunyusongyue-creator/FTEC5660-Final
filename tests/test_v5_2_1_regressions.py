"""V5.2.1 regression tests for the four reviewed defect fixes."""
from __future__ import annotations

import copy
import hashlib
import io
import json
import pathlib
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import evidence, finance, store, verifier
from src.finance import fundamentals, model, model_export

ROOT = pathlib.Path(__file__).resolve().parents[1]
DB = ROOT / 'data' / 'processed' / 'research.db'
PIT = '2025-03-30'


# --------------------------------------------------------------------------- #
# 1. Generic verifier unit matching
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize('reported_unit', [
    'CNY_yuan', '元', 'CNY_thousand', '千元', 'CNY_ten_thousand', '万元',
    'CNY_million', '百万元', 'CNY_hundred_million', '亿元',
])
def test_unit_conversion_and_original_literal_both_verify(reported_unit):
    reported = 1_234_567.0
    scale = evidence.unit_conversion_factor(reported_unit, 'CNY_thousand')
    normalized = reported * scale
    fact = {
        'reported_value': reported, 'reported_unit': reported_unit,
        'raw_value': normalized, 'unit': 'CNY_thousand',
        'unit_scale_to_cny_thousand': scale,
        'value': normalized * 1000.0, 'unit_status': 'FOUND',
    }
    check = evidence.verify_unit_conversion(fact)
    assert check['status'] == 'VERIFIED' and check['verified'] is True
    match = verifier._source_match(fact, '营业收入 1,234,567 元')
    assert match['status'] == 'LINKED_LITERAL_MATCH' and match['matched'] is True
    entry = verifier._evidence_entry(
        fact, {'page': 8, 'published_at': '2025-03-29', 'text': '营业收入 1,234,567 元'},
        True, match=match)
    assert entry['reported_value'] == reported
    assert entry['reported_unit'] == reported_unit
    assert entry['normalized_value'] == pytest.approx(normalized)
    assert entry['normalized_unit'] == 'CNY_thousand'
    assert entry['unit_scale_to_cny_thousand'] == pytest.approx(scale)
    assert entry['unit_conversion_verified'] is True


@pytest.mark.parametrize('unit', [None, '', 'UNKNOWN', 'CNY_quadrillion'])
def test_unknown_or_unsupported_units_are_unverified(unit):
    fact = {
        'reported_value': 1_234_567.0, 'reported_unit': unit,
        'raw_value': 1_234.567, 'unit': 'CNY_thousand',
        'unit_scale_to_cny_thousand': 0.001,
    }
    assert evidence.verify_unit_conversion(fact)['status'] == 'UNVERIFIED'
    assert verifier._source_match(fact, '1,234,567')['status'] == 'UNVERIFIED'


def test_missing_or_conflicting_unit_conversion_is_unverified():
    base = {
        'reported_value': 1_234_567.0, 'reported_unit': 'CNY_yuan',
        'raw_value': 1_234.567, 'unit': 'CNY_thousand',
        'unit_scale_to_cny_thousand': 0.001,
    }
    valid = verifier._source_match(base, '1,234,567')
    assert valid['status'] == 'LINKED_LITERAL_MATCH'
    # Stored factor conflicts with the declared units.
    conflict = dict(base, unit_scale_to_cny_thousand=1.0)
    assert verifier._source_match(conflict, '1,234,567')['status'] == 'UNVERIFIED'
    # Conversion factor is missing for a non-identity unit conversion.
    missing_scale = dict(base)
    missing_scale.pop('unit_scale_to_cny_thousand')
    assert verifier._source_match(missing_scale, '1,234,567')['status'] == 'UNVERIFIED'
    # Standardised amount is inconsistent with the disclosed amount.
    wrong_amount = dict(base, raw_value=1_234_567.0)
    assert verifier._source_match(wrong_amount, '1,234,567')['status'] == 'UNVERIFIED'
    # No original disclosure was retained.
    legacy_only = {'raw_value': 1_234.567, 'unit': 'CNY_thousand'}
    assert verifier._source_match(legacy_only, '1,234,567')['status'] == 'UNVERIFIED'


def test_original_pdf_literal_and_conversion_must_both_pass():
    fact = {
        'reported_value': 1_234_567.0, 'reported_unit': 'CNY_yuan',
        'raw_value': 1_234.567, 'unit': 'CNY_thousand',
        'unit_scale_to_cny_thousand': 0.001,
    }
    assert verifier._source_match(fact, 'no matching number')['status'] == \
        'LINKED_LITERAL_MISMATCH'
    bad_conversion = dict(fact, raw_value=1_234_567.0)
    assert verifier._source_match(bad_conversion, '1,234,567')['status'] == 'UNVERIFIED'


def test_negative_and_parenthesized_negative_literals():
    fact = {
        'reported_value': -1_234_567.0, 'reported_unit': 'CNY_yuan',
        'raw_value': -1_234.567, 'unit': 'CNY_thousand',
        'unit_scale_to_cny_thousand': 0.001,
    }
    assert verifier._source_match(fact, '净亏损 -1,234,567 元')['status'] == \
        'LINKED_LITERAL_MATCH'
    assert verifier._source_match(fact, '净亏损 (1,234,567) 元')['status'] == \
        'LINKED_LITERAL_MATCH'
    assert verifier._source_match(fact, '净亏损 （1,234,567） 元')['status'] == \
        'LINKED_LITERAL_MATCH'
    # A positive display of the same magnitude is not accepted for a negative fact.
    assert verifier._source_match(fact, '净亏损 1,234,567 元')['status'] == \
        'LINKED_LITERAL_MISMATCH'


def test_comparative_period_retains_original_disclosure_and_verifies():
    facts, _ = finance._statement_facts_for_year(
        '000651', 2025, '2026-12-03', DB)
    prior = facts[(2024, 'revenue')]
    assert prior['reported_value'] == pytest.approx(189_163_654_064.64)
    assert prior['reported_unit'] == 'CNY_yuan'
    assert prior['raw_value'] == pytest.approx(189_163_654.06464)
    assert prior['unit'] == 'CNY_thousand'
    assert prior['unit_scale_to_cny_thousand'] == pytest.approx(0.001)
    chunk = finance.source_evidence(prior['source_id'], '000651',
                                    '2026-12-03', DB)
    assert verifier._source_match(prior, chunk['text'])['status'] == \
        'LINKED_LITERAL_MATCH'


@pytest.mark.parametrize(('company', 'year', 'as_of'), [
    ('000333', 2024, '2025-03-30'),
    ('000651', 2025, '2026-12-03'),
    ('002594', 2025, '2026-03-31'),
])
def test_midea_gree_byd_evidence_verification(company, year, as_of):
    candidate = {'claim_id': 'C-v521-' + company, 'rule': 'revenue_cashflow',
                 'threshold': 0.2}
    result = verifier.verify_candidate(
        candidate, company, year, as_of, DB, authorize=False)
    assert result['supporting_evidence']
    for item in result['supporting_evidence']:
        assert item['machine_raw_value_literal_match'] is True
        assert item['unit_conversion_verified'] is True
        assert item['reported_value'] is not None and item['reported_unit']
        assert item['normalized_value'] is not None
        assert item['normalized_unit'] == 'CNY_thousand'
        assert item['unit_scale_to_cny_thousand'] is not None
    assert not any(('literal' in reason or 'Unit conversion' in reason)
                   for reason in result['missing_evidence'])


# --------------------------------------------------------------------------- #
# 2. BYD missing dividend field
# --------------------------------------------------------------------------- #

@pytest.fixture(scope='module')
def byd_missing_2022_dividend_payload():
    payload = model.run('002594', DB, as_of='2026-03-31', mode='uploaded')
    statements = payload['historical']['statements']
    entry = copy.deepcopy(statements[2023])
    for key in ('dividend_per_10_shares', 'cash_dividends',
                'cash_dividends_total', 'dividend_share_base'):
        (entry.get('values') or {}).pop(key, None)
        (entry.get('fields') or {}).pop(key, None)
    statements[2022] = entry
    payload['history_years'] = [2022, 2023, 2024, 2025]
    return payload


def test_byd_missing_2022_dividend_is_unknown_not_zero_and_exports(
        byd_missing_2022_dividend_payload):
    payload = byd_missing_2022_dividend_payload
    analysis = fundamentals.compute(payload)
    assert analysis['status'] == 'OK'
    dividend = next(item for item in analysis['metrics']
                    if item['key'] == 'dividend_per_share')
    assert dividend['values'][2022] is None
    assert dividend['status'] == 'PARTIAL'
    assert dividend['values'][2023] is not None

    data = model_export.json_export(payload, fundamentals=analysis)
    assert data['fundamental_analysis']['status'] == 'OK'
    exported_dividend = next(
        item for item in data['fundamental_analysis']['metrics']
        if item['key'] == 'dividend_per_share')
    assert exported_dividend['values'].get(2022,
                                           exported_dividend['values'].get('2022')) is None
    markdown = model_export.markdown_export(payload, fundamentals=analysis)
    assert '## Fundamental Analysis' in markdown
    from openpyxl import load_workbook
    book = load_workbook(io.BytesIO(
        model_export.workbook_bytes(payload, fundamentals=analysis)), read_only=True)
    assert 'Fundamental Analysis' in book.sheetnames


@pytest.mark.parametrize('model_source', ['TRADITIONAL', 'AI_ASSISTED'])
@pytest.mark.parametrize('output_format', ['json', 'markdown', 'xlsx'])
def test_byd_missing_dividend_post_exports(
        byd_missing_2022_dividend_payload, monkeypatch, model_source, output_format):
    import app as app_module
    client = TestClient(app_module.app)

    def fake_state(request, body):
        return {'payload': byd_missing_2022_dividend_payload,
                'model_source': model_source, 'what_if': False,
                'base_model_source': model_source}

    monkeypatch.setattr(app_module, '_page_state_from_input', fake_state)
    monkeypatch.setattr(app_module, '_export_ai_bundle',
                        lambda *a, **k: {'comparison': None, 'replay': None, 'usage': []})
    monkeypatch.setattr(app_module, '_actual_comparison_view', lambda *a, **k: {})
    body = {'mode': 'uploaded', 'model_source': model_source,
            'base_model_source': model_source, 'format': output_format,
            'language': 'zh'}
    response = client.post('/api/model/002594/export', json=body)
    assert response.status_code == 200, response.text
    if output_format == 'json':
        exported = response.json()['fundamental_analysis']
        assert exported['status'] == 'OK'
        exported_dividend = next(item for item in exported['metrics']
                                 if item['key'] == 'dividend_per_share')
        assert exported_dividend['values']['2022'] is None
    elif output_format == 'markdown':
        assert '## Fundamental Analysis' in response.text
    else:
        from openpyxl import load_workbook
        book = load_workbook(io.BytesIO(response.content), read_only=True)
        assert 'Fundamental Analysis' in book.sheetnames


def test_byd_missing_dividend_post_fundamentals(
        byd_missing_2022_dividend_payload, monkeypatch):
    import app as app_module
    client = TestClient(app_module.app)
    monkeypatch.setattr(
        app_module, '_page_state_from_input',
        lambda request, body: {
            'payload': byd_missing_2022_dividend_payload,
            'model_source': 'TRADITIONAL', 'what_if': False,
            'base_model_source': 'TRADITIONAL'})
    response = client.post('/api/model/002594/fundamentals',
                           json={'mode': 'uploaded'})
    assert response.status_code == 200, response.text
    dividend = next(item for item in response.json()['metrics']
                    if item['key'] == 'dividend_per_share')
    assert dividend['values']['2022'] is None


# --------------------------------------------------------------------------- #
# 3. Duplicate approval / cross-version approval conflict
# --------------------------------------------------------------------------- #

@pytest.fixture
def runtime_db(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    yield


def _seed_claim_run(workspace: str) -> tuple[str, str]:
    run = store.create_run('000333', 2025, PIT, 'deepseek', 2,
                           workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
    claim = {
        'claim_id': 'C-DUP', 'verification_status': 'SUPPORTED',
        'supporting_evidence': [{
            'metric': 'revenue', 'fact_year': 2024, 'source_id': 'src-1',
            'filing_sha256': 'a' * 64, 'published_at': '2025-03-29',
            'raw_value': 1_000.0, 'unit': 'CNY_thousand',
            'value_cny': 1_000_000.0, 'scope': 'consolidated', 'page': 1,
        }],
        'wiki_signature': 'sig-1',
        'gate_decisions': [{'gate': 'CLAIM_VERIFICATION_AUTHORIZATION',
                            'decision': 'INVESTIGATE'}],
        'rule': 'GROWTH-REVENUE',
        'calculation': {'formula': 'revenue 2024 / revenue 2023 - 1'},
    }
    store.save_report(run, 1, {'version': 1, 'status': 'PENDING_HUMAN_REVIEW',
                               'claims': [claim]})
    return run, 'C-DUP'


def _state_counts() -> tuple[int, int, int, int, list[str]]:
    with store.conn() as db:
        counts = tuple(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                       for table in ('human_reviews', 'wiki_entries', 'memories',
                                     'memory_facts'))
        statuses = [row['knowledge_status'] for row in
                    db.execute('SELECT knowledge_status FROM memory_facts')]
    return (*counts, statuses)


def test_duplicate_approval_is_idempotent_and_preserves_history(runtime_db):
    workspace = str(uuid.uuid4())
    run, claim_id = _seed_claim_run(workspace)
    first = store.approve(run, claim_id, request_id='evt-1')
    before = _state_counts()
    second = store.approve(run, claim_id, request_id='evt-2')
    assert second['idempotent'] is True
    assert second['event_id'] == first['event_id']
    assert second['wiki_id'] == first['wiki_id']
    assert second['fact_memory_ids'] == first['fact_memory_ids']
    assert _state_counts() == before


def test_cross_version_duplicate_approval_returns_conflict_without_rollback(runtime_db):
    workspace = str(uuid.uuid4())
    run, claim_id = _seed_claim_run(workspace)
    store.approve(run, claim_id, request_id='evt-1')
    before = _state_counts()
    claim = store.get_report(run, 1)['claims'][0]
    store.save_report(run, 2, {'version': 2, 'status': 'PENDING_HUMAN_REVIEW',
                               'claims': [claim]})
    with pytest.raises(store.ApprovalConflict, match='already has an active approval'):
        store.approve(run, claim_id, request_id='evt-3')
    assert _state_counts() == before
    assert 'APPROVED' in before[-1]


def test_duplicate_approval_http_status(runtime_db):
    import app as app_module
    client = TestClient(app_module.app)
    workspace = str(uuid.uuid4())
    run, claim_id = _seed_claim_run(workspace)
    headers = {'X-Workspace-ID': workspace}
    first = client.post(f'/api/runs/{run}/claims/{claim_id}/approve',
                        headers=headers, json={'event_id': 'evt-1'})
    assert first.status_code == 200, first.text
    second = client.post(f'/api/runs/{run}/claims/{claim_id}/approve',
                         headers=headers, json={'event_id': 'evt-2'})
    assert second.status_code == 200, second.text
    assert second.json()['event_id'] == 'evt-1'
    claim = store.get_report(run, 1)['claims'][0]
    store.save_report(run, 2, {'version': 2, 'status': 'PENDING_HUMAN_REVIEW',
                               'claims': [claim]})
    conflict = client.post(f'/api/runs/{run}/claims/{claim_id}/approve',
                           headers=headers, json={'event_id': 'evt-3'})
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()['detail']['status'] == 'ALREADY_APPROVED'
    assert _state_counts()[0:4] == (1, 1, 1, 1)


# --------------------------------------------------------------------------- #
# Fixed Demo protection
# --------------------------------------------------------------------------- #

def test_fixed_demo_value_and_payload_hash_unchanged():
    payload = model.run('000333', DB, as_of=PIT, mode='fixed_demo')
    assert payload['valuation']['value_per_share_cny'] == pytest.approx(111.1542)
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    assert hashlib.sha256(canonical.encode('utf-8')).hexdigest() == \
        'c409d4c49b3ed0599ae86a273d32e04a0faa2a6e8b63038ed66ca91086442460'
