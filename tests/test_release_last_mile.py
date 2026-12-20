"""Last-mile release regressions: real validation, Q4 cash, evidence, ratios."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from src.agentic import evidence, fact_resolver, review
from src.finance import model, quarterly, statements

DB = 'data/processed/research.db'
PIT = '2026-12-03'


def _synthetic_validation_inputs():
    history = {2025: {'values': {}}}
    ratios = {2025: {'operating_other_liab_ratio': 0.10, 'cash_basis_gap': 5.0,
                     'unclassified_liab': 10.0}}
    base = {'assumptions': {'base_year': 2025}, 'years': [{
        'income_statement': {'revenue': 100.0},
        'balance_sheet': {'operating_other_liabilities': 10.0,
                          'monetary_funds': 105.0, 'cash_equivalents': 100.0,
                          'unclassified_liabilities': 10.0},
    }]}
    return history, ratios, base


def test_validation_checks_compute_pass_fail_and_not_testable():
    history, ratios, base = _synthetic_validation_inputs()
    checks = {item['id']: item for item in
              model._validation_checks(history, ratios, base, 2025)}
    assert all(item['status'] == 'PASS' for item in checks.values())

    broken = {**base, 'years': [{**base['years'][0], 'balance_sheet': {
        **base['years'][0]['balance_sheet'], 'operating_other_liabilities': 20.0}}]}
    failed = {item['id']: item for item in
              model._validation_checks(history, ratios, broken, 2025)}
    assert failed['operating_other_liab_ratio_stable']['status'] == 'FAIL'
    assert failed['operating_other_liab_ratio_stable']['max_deviation'] > 0

    missing = {**base, 'years': [{**base['years'][0], 'balance_sheet': {
        **base['years'][0]['balance_sheet'], 'unclassified_liabilities': None}}]}
    not_testable = {item['id']: item for item in
                    model._validation_checks(history, ratios, missing, 2025)}
    assert not_testable['unclassified_liabilities_held_constant']['status'] == 'NOT_TESTABLE'


def test_model_payload_exposes_validation_status_not_constant_true():
    payload = model.run('000333', DB, as_of=PIT)
    checks = {item['id']: item for item in
              payload['model_validation']['validation_checks']}
    assert set(checks) == {'operating_other_liab_ratio_stable',
                           'cash_basis_gap_constant',
                           'unclassified_liabilities_held_constant'}
    assert all(item['status'] in ('PASS', 'FAIL', 'NOT_TESTABLE')
               for item in checks.values())
    assert payload['model_validation']['operating_other_liab_ratio_stable'] in (
        'PASS', 'FAIL', 'NOT_TESTABLE')


def _fake_quarterly(monkeypatch, *, cff=None):
    values = {'revenue': 100.0, 'cogs': -60.0, 'net_profit': 10.0, 'cfo': 20.0,
              'cfi': -5.0, 'cff': cff, 'fx_effect': 1.0, 'cash': 50.0,
              'accounts_receivable': 10.0, 'inventory': 10.0, 'accounts_payable': 5.0,
              'total_equity': 100.0, 'total_assets': 200.0, 'total_liabilities': 100.0}
    previous_ytd = {'revenue': 80.0, 'cogs': -50.0, 'net_profit': 8.0, 'cfo': 15.0,
                    'cfi': -4.0, 'cff': cff, 'fx_effect': 0.5,
                    'accounts_receivable': 9.0, 'inventory': 9.0,
                    'accounts_payable': 4.0}
    previous_fy = {'revenue': 120.0, 'cogs': -70.0, 'net_profit': 12.0, 'cfo': 25.0,
                   'cfi': -6.0, 'cff': cff, 'fx_effect': 1.0,
                   'accounts_receivable': 11.0, 'inventory': 11.0,
                   'accounts_payable': 6.0, 'total_assets': 220.0, 'cash': 60.0,
                   'total_equity': 110.0}
    monkeypatch.setattr(quarterly.anchor_module, 'resolve', lambda *a, **k: {
        'usable': True, 'mode': 'QUARTERLY', 'fiscal_year': 2026, 'quarter': 3})
    monkeypatch.setattr(quarterly.statements, 'load_quarter', lambda *a, **k: {
        'values': values, 'period_end': '2026-09-30', 'fields': {}, 'missing': []})
    monkeypatch.setattr(quarterly.statements, 'load_year', lambda *a, **k: {
        'values': previous_fy, 'fields': {}, 'missing': []})
    # The previous-year 9M values are supplied by the second load_quarter call.
    calls = {'n': 0}

    def load_quarter(*args, **kwargs):
        calls['n'] += 1
        return {'values': values if calls['n'] == 1 else previous_ytd,
                'period_end': '2026-09-30' if calls['n'] == 1 else '2025-09-30',
                'fields': {}, 'missing': []}
    monkeypatch.setattr(quarterly.statements, 'load_quarter', load_quarter)
    return values


def test_q4_cash_roll_includes_cff_and_fx(monkeypatch):
    values = _fake_quarterly(monkeypatch, cff=-3.0)
    bridge = quarterly.build('000333', PIT, DB)
    q4 = bridge['q4_estimate']
    expected = (values['cash'] + q4['cfo'] + q4['cfi'] + q4['cff']
                + q4['fx_effect'])
    assert bridge['balance_estimate']['cash_end'] == pytest.approx(expected)
    assert bridge['composed']['verification_status'] == 'ATTENTION_ESTIMATED_Q4'
    assert bridge['composed']['cash_end_missing_flow_inputs'] == []


def test_q4_missing_cff_is_flagged_not_passed_as_complete(monkeypatch):
    _fake_quarterly(monkeypatch, cff=None)
    bridge = quarterly.build('000333', PIT, DB)
    assert 'cff' in bridge['composed']['cash_end_missing_flow_inputs']
    assert bridge['composed']['verification_status'] == 'ATTENTION_PARTIAL_Q4_CASH_FLOWS'
    assert bridge['balance_estimate']['balancing_basis'] in ('EXPOSED_Q4_BALANCE_RESIDUAL', 'NONE')


def test_ratio_formulas_and_average_balance_behavior():
    resolved = fact_resolver.financial_ratios('000333', PIT, [2023, 2024, 2025])
    periods = {item['year']: item for item in resolved['periods']}
    # 2023 opening balance is not visible at this PIT -> average ratios are not testable.
    assert periods[2023]['ratios']['roa']['status'] == 'NOT_TESTABLE'
    assert periods[2024]['ratios']['roa']['status'] == 'PASS'
    p = periods[2024]['ratios']
    assert p['roa']['value'] == pytest.approx(
        p['roa']['inputs']['net_profit'] / p['roa']['inputs']['average_total_assets'])
    assert p['current_ratio']['value'] == pytest.approx(
        p['current_ratio']['inputs']['current_assets']
        / p['current_ratio']['inputs']['current_liabilities'])
    assert 'APPROXIMATE_PURCHASES_COGS' in (p['payable_turnover']['note'] or '')
    assert p['cash_conversion_cycle']['value'] == pytest.approx(
        p['receivable_days']['value'] + p['inventory_days']['value']
        - p['payable_days']['value'])


def test_supplement_citation_rejects_bad_page_and_foreign_filing():
    session = {'company': '000333', 'as_of_date': PIT, 'workspace_id': 'default',
               'years': [2023, 2024, 2025], 'data_path': DB}
    bad_page = review._verify_source_backed(session, 'cogs', 2023, -273481373,
                                            99999, 'default')
    assert bad_page['status'] == 'INVALID_PAGE'
    with sqlite3.connect(DB) as db:
        foreign = db.execute("SELECT id FROM filings WHERE company='000651' LIMIT 1").fetchone()[0]
    foreign_result = review._verify_source_backed(
        session, 'cogs', 2023, -273481373, 1, 'default', source_note=foreign)
    assert foreign_result['status'] == 'INVALID_CITATION'
    assert review._verify_source_backed(
        session, 'cogs', 2023, -273481373, 1, 'default',
        source_note='f' * 64)['status'] == 'INVALID_CITATION'


def test_valid_supplement_citation_resolves_real_chunk():
    session = {'company': '000333', 'as_of_date': PIT, 'workspace_id': 'default',
               'years': [2023, 2024, 2025], 'data_path': DB}
    entry = statements.load_year('000333', 2023, DB, as_of=PIT)
    meta = entry['fields']['cogs']
    result = review._verify_source_backed(session, 'cogs', 2023,
                                          entry['values']['cogs'], meta['page'],
                                          'default', source_note=meta['filing_id'])
    assert result['status'] == 'VERIFIED'
    assert result['source_id']
    assert result['evidence_level'] in ('CHUNK_LOCATED', 'PAGE_LOCATED')
    assert statements.source_for_value(meta['filing_id'], meta['page'],
                                       entry['values']['cogs'], DB)


def test_evidence_levels_are_honest(monkeypatch, tmp_path):
    from src.agentic import store
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    run = store.create_run('000333', 2025, PIT, 'offline', 1)
    fact = {'source_id': 'src-1', 'metric': 'revenue', 'year': 2025, 'scope': 'consolidated',
            'filing_id': 'f' * 64, 'raw_value': 100, 'value': 100, 'unit': 'CNY_thousand'}
    evidence.register_fact_evidence(
        run_id=run, version=1, workspace_id='default', company='000333', fact=fact,
        evidence={'text': '营业收入 100', 'page': 12, 'published_at': PIT},
        filing={'sha256': 'a' * 64}, verification_status='LINKED_LITERAL_MATCH')
    row = evidence.list_evidence(run, 1)[0]
    assert row['evidence_level'] == 'LITERAL_MATCHED'
    assert row['context_verified'] is False
    assert row['human_verified'] is False
    stats = evidence.evidence_statistics(run, 1)
    assert stats['level_counts']['LITERAL_MATCHED'] == 1
    assert stats['context_verified_count'] == 0
    assert stats['human_verified_count'] == 0
