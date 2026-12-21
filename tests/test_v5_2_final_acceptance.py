"""Final V5.2 acceptance evidence for dynamic periods and disclosure versions.

These tests use the bundled real filings. They are regression tests for the
acceptance fixes; the third-company lifecycle is exercised separately through
the real upload entry and is recorded in the local acceptance artifacts.
"""
from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from src.agentic import finance, review
from src.finance import comparison, completeness, model, model_export, statements

DB_SOURCE = 'data/processed/research.db'


def _copy_db(tmp_path: Path) -> Path:
    target = tmp_path / 'research.db'
    shutil.copyfile(DB_SOURCE, target)
    return target


def test_dynamic_forecast_periods_follow_the_annual_anchor(tmp_path):
    # Latest complete annual 2024 -> 2025-2027.
    first = model.run('000333', DB_SOURCE, as_of='2025-03-30', mode='uploaded')
    assert first['history_years'] == [2023, 2024]
    assert first['forecast_years'] == [2025, 2026, 2027]
    assert first['anchor']['mode'] == 'ANNUAL'
    assert first['valuation_basis']['first_forecast_year'] == 2025
    # Latest complete annual 2025 -> 2026-2028.
    second = model.run('000333', DB_SOURCE, as_of='2026-03-31', mode='uploaded')
    assert second['history_years'] == [2023, 2024, 2025]
    assert second['forecast_years'] == [2026, 2027, 2028]
    assert second['anchor']['mode'] == 'ANNUAL'
    assert second['valuation_basis']['first_forecast_year'] == 2026
    # Latest complete annual 2026 -> 2027-2029. Shift the bundled annual
    # filings one year forward in an isolated copy; the 2026 Q3 filing stays
    # the latest quarter and the annual 2026 still wins the anchor.
    target = _copy_db(tmp_path)
    with sqlite3.connect(target) as db:
        db.execute("UPDATE filings SET year=year+1 WHERE company='000333' "
                   "AND kind='annual'")
    third = model.run('000333', target, as_of='2027-03-31', mode='uploaded')
    assert third['history_years'] == [2024, 2025, 2026]
    assert third['forecast_years'] == [2027, 2028, 2029]
    assert third['anchor']['mode'] == 'ANNUAL'
    assert third['valuation_basis']['first_forecast_year'] == 2027
    # A quarterly anchor keeps YTD actual + Q4 estimate in its own year and
    # still starts the three-year forecast after that composed year.
    bridge = model.run('000333', DB_SOURCE, as_of='2026-12-03', mode='uploaded')
    assert bridge['anchor']['mode'] == 'QUARTERLY'
    assert bridge['anchor']['fiscal_year'] == 2026
    assert bridge['forecast_years'] == [2027, 2028, 2029]
    assert any(row['year'] == 2026 and row['status'] == 'ACTUAL_YTD_PLUS_ESTIMATE'
               for row in bridge['periods'])


def test_byd_real_annual_reports_are_extracted_and_forecast_2026_2028():
    entry = statements.load_year('002594', 2025, DB_SOURCE, as_of='2026-03-31')
    values = entry['values']
    assert values['revenue'] == 803_964_958
    assert values['cogs'] == -661_305_161
    assert values['income_tax'] == -5_992_291
    assert values['capex'] == -156_807_853
    assert entry['fields']['cogs']['sign_normalized'] is True
    assert entry['fields']['cogs']['reported_value'] == 661_305_161
    assert values['cash'] == 75_424_747
    assert values['accounts_receivable'] == 37_004_685
    assert values['inventory'] == 138_420_580
    assert values['total_liabilities'] == 625_190_698
    assert values['total_equity'] == 258_539_185
    assert values['accounts_payable'] == 186_742_375
    assert values['cfo'] == 59_135_544
    assert values['da'] == 80_525_784
    assert entry['fields']['da']['match_mode'] == 'component_sum'
    assert entry['fields']['da'].get('components')
    share = statements.share_capital('002594', DB_SOURCE, as_of='2026-03-31')
    assert share['shares'] == 9_117_197_565
    payload = model.run('002594', DB_SOURCE, as_of='2026-03-31', mode='uploaded')
    assert payload['anchor']['mode'] == 'ANNUAL'
    assert payload['history_years'] == [2023, 2024, 2025]
    assert payload['forecast_years'] == [2026, 2027, 2028]
    assert payload['valuation_basis']['first_forecast_year'] == 2026
    assert payload['checks']['balance_sheet_balances'] is True
    assert payload['checks']['cash_flow_ties'] is True
    # The real 2025 capex ratio exceeds NOPAT + D&A, so the model correctly
    # refuses a Gordon-growth valuation instead of fabricating a positive value.
    assert (payload['valuation'].get('error') or '').startswith(
        'Terminal FCFF must be positive and finite')


def test_newer_statement_filing_wins_over_old_facts_after_publication(tmp_path):
    target = _copy_db(tmp_path)
    cutoff = '2026-12-03'
    prior = finance.period_facts('000333', 2025, cutoff, path=target)
    old_filing = prior['filing']['id']
    assert prior['facts'][(2025, 'revenue')]['value'] == 456_451_731_000.0

    new_filing = 'b' * 64
    with sqlite3.connect(target) as db:
        db.row_factory = sqlite3.Row
        db.execute(
            'INSERT INTO filings(id,company,year,kind,published_at,path,sha256) '
            'VALUES(?,?,?,?,?,?,?)',
            (new_filing, '000333', 2025, 'annual', '2026-04-01',
             'data/uploads/new-annual.pdf', 'c' * 64))
        for row in db.execute('SELECT source_id,page,text FROM chunks WHERE filing_id=? '
                              'ORDER BY source_id', (old_filing,)).fetchall():
            source_id = new_filing + row['source_id'][len(old_filing):]
            text = row['text'].replace('456,451,731', '999,451,731')
            db.execute('INSERT INTO chunks VALUES(?,?,?,?)',
                       (source_id, new_filing, row['page'], text))
    # Before the new filing's publication date the PIT view still uses the old
    # annual report and must not fetch the future filing.
    before = finance.period_facts('000333', 2025, '2026-03-31', path=target)
    assert before['filing']['id'] == old_filing
    assert before['facts'][(2025, 'revenue')]['value'] == 456_451_731_000.0
    # After publication, the statement-bearing annual filing (which has chunks
    # but no legacy facts rows) supersedes the stale facts for the same year.
    after = finance.period_facts('000333', 2025, cutoff, path=target)
    assert after['filing']['id'] == new_filing
    assert after['facts'][(2025, 'revenue')]['filing_id'] == new_filing
    assert after['facts'][(2025, 'revenue')]['value'] == 999_451_731_000.0


def test_gree_yuan_report_is_standardized_for_statements_and_agent_tools():
    cutoff = '2026-12-03'
    entry = statements.load_year('000651', 2025, DB_SOURCE, as_of=cutoff)
    assert entry['unit'] == 'CNY_thousand'
    assert entry['unit_info']['status'] == 'FOUND'
    assert entry['unit_info']['unit'] == 'CNY_yuan'
    assert entry['unit_info']['scale'] == pytest.approx(0.001)
    assert entry['values']['revenue'] == pytest.approx(170_447_058.53357, rel=1e-9)
    assert entry['values']['cogs'] == pytest.approx(-119_641_353.21621, rel=1e-9)
    assert entry['fields']['revenue']['reported_value'] == pytest.approx(170_447_058_533.57)
    assert entry['fields']['revenue']['reported_unit'] == 'CNY_yuan'
    assert entry['fields']['revenue']['unit_scale_to_cny_thousand'] == pytest.approx(0.001)
    assert entry['fields']['cogs']['sign_normalized'] is True
    # EPS is already CNY per share; it must not be divided by 1000.
    assert entry['fields']['basic_eps']['unit'] == 'CNY_per_share'
    assert entry['values']['basic_eps'] == pytest.approx(5.2)
    period = finance.period_facts('000651', 2025, cutoff, path=DB_SOURCE)
    fact = period['facts'][(2025, 'revenue')]
    assert fact['value'] == pytest.approx(170_447_058_533.57)
    assert fact['raw_value'] == pytest.approx(170_447_058.53357)
    assert fact['unit'] == 'CNY_thousand'
    series = finance.fact_series('000651', 'revenue', cutoff, path=DB_SOURCE)
    row = next(item for item in series
               if item['year'] == 2025
               and item['filing_id'] == entry['filing']['filing_id'])
    assert row['value'] == pytest.approx(170_447_058_533.57)
    assert row['raw_value'] == pytest.approx(170_447_058.53357)
    assert row['unit'] == 'CNY_thousand'


@pytest.mark.parametrize(('marker', 'unit', 'scale'), [
    ('金额单位为人民币千元', 'CNY_thousand', 1.0),
    ('单位：人民币元', 'CNY_yuan', 0.001),
    ('单位：万元', 'CNY_ten_thousand', 10.0),
    ('金额单位：人民币百万元', 'CNY_million', 1000.0),
    ('报表的单位为：亿元', 'CNY_hundred_million', 100000.0),
])
def test_disclosed_units_map_to_the_model_unit(marker, unit, scale):
    pages = {1: f'合并资产负债表\n{marker}\n资产 100'}
    info = statements._detect_report_unit(
        pages, {'balance_sheet': [1], 'income': [], 'cashflow': []})
    assert info['status'] == 'FOUND'
    assert info['unit'] == unit
    assert info['scale'] == pytest.approx(scale)


def test_missing_report_unit_is_not_guessed(tmp_path):
    target = _copy_db(tmp_path)
    with sqlite3.connect(target) as db:
        db.execute("UPDATE chunks SET text=REPLACE(text, '金额单位为人民币千元', "
                   "'金额单位未披露') WHERE text LIKE '%金额单位为人民币千元%'")
    entry = statements.load_year('000333', 2025, target, as_of='2026-12-03')
    assert entry['unit'] == 'UNKNOWN'
    assert entry['unit_info']['status'] == 'NOT_FOUND'
    # The value is still raw, never silently converted on a guessed unit.
    assert entry['values']['revenue'] == 456_451_731
    assessed = completeness.assess_company('000333', target, (2025,),
                                           as_of='2026-12-03')
    assert assessed['status'] == completeness.STATUS_INCOMPLETE
    unit_issue = next(item for item in assessed['missing'] if item['field'] == 'unit')
    assert unit_issue['classification'] == completeness.ACCOUNTING_BASIS_UNCLEAR
    assert unit_issue['blocking'] is True


def test_sign_normalization_preserves_tax_benefits_and_parenthesized_values():
    assert statements._sign_normalize('income_tax', -100.0) == (-100.0, False)
    assert statements._sign_normalize('income_tax', 100.0) == (-100.0, True)
    assert statements._sign_normalize('cogs', -100.0) == (-100.0, False)
    assert statements._sign_normalize('revenue', -100.0) == (-100.0, False)
    assert statements._sign_normalize('capex', 100.0) == (-100.0, True)
    assert statements._numbers('(1,234 ) (5,678)') == [-1234.0, -5678.0]


def test_byd_dcf_unavailable_is_explained_by_real_negative_fcff():
    payload = model.run('002594', DB_SOURCE, as_of='2026-03-31', mode='uploaded')
    assert payload['checks']['balance_sheet_balances'] is True
    assert payload['checks']['cash_flow_ties'] is True
    assert payload['checks']['drivers_within_bounds'] is True
    error = payload['valuation'].get('error') or ''
    assert error.startswith('Terminal FCFF must be positive and finite')
    assert 'value_per_share_cny' not in payload['valuation']
    final = payload['scenarios']['base']['years'][-1]
    assert abs(final['cash_flow']['capex']) > final['cash_flow']['da']
    assert abs(final['cash_flow']['capex']) > (
        final['income_statement']['ebit_core']
        * (1 - final['income_statement']['tax_rate']) + final['cash_flow']['da'])


def test_dcf_unavailable_is_reported_in_review_and_exports_without_fabrication():
    payload = model.run('002594', DB_SOURCE, as_of='2026-03-31', mode='uploaded')
    session = {'company': '002594', 'issues': [], 'model_payload': payload}
    review_md = review.report_markdown(session, payload)
    assert 'DCF unavailable' in review_md
    assert 'no positive DCF value is fabricated' in review_md
    formal_md = model_export.markdown_export(payload)
    assert 'DCF unavailable / DCF 不可用' in formal_md
    from app import _model_markdown
    compatibility_md = _model_markdown(payload)
    assert 'DCF unavailable' in compatibility_md


def test_ai_assisted_keeps_traditional_manual_history_and_basis():
    from app import _ai_apply_overlay
    payload = model.run('000333', DB_SOURCE, as_of='2026-12-03', mode='uploaded')
    statements = payload.get('historical', {}).get('statements') or {}
    entry = statements.get(2025) or statements.get('2025')
    metric = 'accounts_receivable'
    manual_type = 'MANUAL_ENTRY'
    value = float(entry['values'][metric])
    field = dict((entry.get('fields') or {}).get(metric) or {})
    entry.setdefault('fields', {})[metric] = {
        **field,
        'source_id': None, 'page': None, 'published_at': None, 'filing_id': None,
        'source_type': manual_type,
        'human_confirmed': True, 'unit': 'CNY_thousand',
        'reviewer': 'test-reviewer', 'reason': 'test manual entry',
        'row': 'manually entered and confirmed', 'match_mode': manual_type,
    }
    entry.setdefault('overrides', {})[metric] = {
        'original': None, 'applied': value, 'unit': 'CNY_thousand',
        'source_type': manual_type, 'human_confirmed': True,
        'reviewer': 'test-reviewer', 'reason': 'test manual entry',
        'source_page': None, 'source_note': 'test',
    }
    entry.setdefault('value_status', {})[metric] = 'MANUAL_ENTERED'
    context = {
        'company': '000333', 'data_db': DB_SOURCE, 'research_pit': '2026-12-03',
        'data_mode': 'uploaded', 'history_years': payload.get('history_years'),
        'base_assumptions': model.assumption_inputs(payload.get('assumptions') or {}),
        'overrides': {metric: {2025: value}}, 'traditional_payload': payload,
        'execution_mode': 'live_api', 'review_session_id': 'test-session',
        'replay_session_id': None, 'data_version': 1,
        'snapshot_hash': 'test-snapshot-hash', 'basis_hash': 'test-basis-hash',
    }
    assisted, overlay = _ai_apply_overlay(context, [])
    assert assisted['historical'] == payload['historical']
    assisted_entry = (assisted['historical']['statements'].get(2025)
                      or assisted['historical']['statements'].get('2025'))
    assert assisted_entry['fields'][metric]['source_type'] == manual_type
    assert assisted_entry['value_status'][metric] == 'MANUAL_ENTERED'
    assert comparison.compare_payloads(payload, assisted, overlay=overlay)['status'] == 'OK'
