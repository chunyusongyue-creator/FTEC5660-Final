"""Anchor-driven modelling, quarterly composition and backtest integrity.

These tests use the bundled research database read-only; nothing is written to it.
"""
from __future__ import annotations

import datetime
import pathlib

import pytest

from src.finance import anchor, backtest, model, quarterly, statements

DB = 'data/processed/research.db'
AS_OF = '2026-12-03'


# --------------------------------------------------------------------------- anchor
def test_anchor_picks_the_latest_pit_filing():
    resolved = anchor.resolve('000333', AS_OF, DB)
    assert resolved['status'] == 'OK'
    assert resolved['kind'] == 'q3'
    assert resolved['period_end'] == '2026-09-30'
    assert resolved['published_at'] == '2026-10-30'
    assert resolved['remaining_quarters'] == 1


def test_anchor_ignores_a_filing_published_after_the_as_of_date():
    resolved = anchor.resolve('000333', '2026-10-29', DB)
    assert resolved['period_end'] != '2026-09-30'
    assert resolved['period_end'] == '2025-12-31'


def test_anchor_annual_mode_still_projects_the_next_year():
    resolved = anchor.resolve('000333', '2026-03-30', DB)
    assert resolved['mode'] in ('ANNUAL', 'QUARTERLY')


def test_earlier_as_of_falls_back_without_crashing():
    # On 2026-03-30 the 2025 annual report is not yet public, so the model must use
    # the latest available year instead of leaking the future filing.
    payload = model.run('000333', DB, as_of='2026-03-30')
    assert payload['anchor']['latest_actual_period'] <= '2026-03-30'
    assert payload['scenarios']['base']['years']


# ------------------------------------------------------------------------ quarterly
def test_quarterly_anchor_composes_the_fiscal_year():
    payload = model.run('000333', DB, as_of=AS_OF)
    year = payload['anchor_year']
    assert year['fiscal_year'] == 2026
    assert year['status'] == 'ACTUAL_YTD_PLUS_ESTIMATE'
    assert year['ytd_months'] == 9 and year['remaining_months'] == 3
    for metric in ('revenue', 'net_profit', 'cfo'):
        ytd = year['ytd_values'][metric]
        q4 = year['q4_estimate'][metric]
        assert year['fy_values'][metric] == pytest.approx(ytd + q4, rel=1e-6)


def test_forecast_starts_after_the_anchor_year():
    payload = model.run('000333', DB, as_of=AS_OF)
    # The uploaded mode forecasts the three complete fiscal years after the anchor
    # year (2026), so 2027-2029 rather than a two-year window.
    assert payload['forecast_years'] == [2027, 2028, 2029]
    assert payload['anchor']['forecast_start'] == 2027
    assert payload['periods'][-2]['status'] == 'FORECAST'


def test_period_status_distinguishes_actual_estimate_and_forecast():
    payload = model.run('000333', DB, as_of=AS_OF)
    statuses = {row['year']: row['status'] for row in payload['periods']}
    assert statuses[2025] == 'ACTUAL'
    assert statuses[2026] == 'ACTUAL_YTD_PLUS_ESTIMATE'
    assert statuses[2027] == 'FORECAST'
    assert statuses[2029] == 'FORECAST'


def test_value_status_marks_disclosed_estimated_and_derived():
    payload = model.run('000333', DB, as_of=AS_OF)
    status = payload['anchor_year']['value_status']['revenue']
    assert status == {'ytd': 'ACTUAL', 'q4': 'ESTIMATED', 'fy': 'DERIVED'}


def test_balance_sheet_is_rolled_from_the_anchor_period_end():
    payload = model.run('000333', DB, as_of=AS_OF)
    balance = payload['anchor_year']['balance_estimate']
    assert balance['balancing_line'] == 'other_assets'
    assert balance['balancing_basis'] in ('NONE', 'EXPOSED_Q4_BALANCE_RESIDUAL')
    assert payload['checks']['balance_sheet_balances'] is True


def test_balancing_plug_is_reported_as_a_warning():
    payload = model.run('000333', DB, as_of=AS_OF)
    codes = {flag['code'] for flag in payload['quality_flags']}
    assert 'BALANCING_RESIDUAL' in codes
    assert 'CAPEX_DA_ESTIMATED' in codes


def test_capex_and_da_are_estimated_not_claimed_as_actual():
    payload = model.run('000333', DB, as_of=AS_OF)
    year = payload['anchor_year']
    assert year['value_status']['capex']['ytd'] == 'NOT_DISCLOSED'
    assert year['value_status']['capex']['q4'] == 'ESTIMATED'
    assert year['value_status']['da']['q4'] == 'ESTIMATED'


def test_cash_flow_and_balance_checks_hold_on_the_composed_year():
    payload = model.run('000333', DB, as_of=AS_OF)
    checks = payload['checks']
    assert checks['cash_flow_ties'] is True
    assert checks['cfo_reconciles_from_detail'] is True
    assert abs(checks['max_balance_residual']) < 1


def test_valuation_date_is_the_composed_fiscal_year_end():
    payload = model.run('000333', DB, as_of=AS_OF)
    assert payload['anchor']['latest_actual_period'] == '2026-09-30'
    assert payload['anchor']['valuation_date'] == '2026-12-31'
    assert payload['anchor']['research_as_of'] == AS_OF


def test_scenarios_recompute_from_the_new_base():
    payload = model.run('000333', DB, as_of=AS_OF)
    values = {name: payload['scenario_valuations'][name]['value_per_share_cny']
              for name in ('bear', 'base', 'bull')}
    assert values['bear'] < values['base'] < values['bull']


# ------------------------------------------------------------------------- backtest
def test_annual_backtest_never_uses_the_target_filing():
    result = backtest.annual_backtest('000333', 2025, DB)
    assert result['leakage_check']['result'] == 'PASS'
    assert result['target']['filing_id'] not in {
        item['filing_id'] for item in result['inputs']}


def test_annual_backtest_uses_only_earlier_years():
    result = backtest.annual_backtest('000333', 2025, DB)
    assert result['train_years'] == [2023, 2024]
    assert result['forecast_as_of'] < result['target']['published_at']


def test_annual_backtest_errors_are_recomputable():
    result = backtest.annual_backtest('000333', 2025, DB)
    for row in result['rows']:
        if row['status'] != 'OK':
            continue
        signed = row['forecast'] - row['actual']
        if row['metric'] == 'gross_margin':
            assert row['signed_error'] == pytest.approx(signed * 100, rel=1e-9)
        else:
            assert row['signed_error'] == pytest.approx(signed, rel=1e-9)
            assert row['absolute_error'] == pytest.approx(abs(signed), rel=1e-9)


def test_zero_actual_yields_no_percentage_error():
    row = backtest._row('revenue', 10.0, 9.0, 0.0)
    assert row['ape'] is None
    assert row['status'] == 'OK'


def test_missing_actual_is_not_reported_as_zero():
    row = backtest._row('revenue', 10.0, 9.0, None)
    assert row['status'] == 'NOT_COMPARABLE'
    assert row['actual'] is None


def test_q3_origin_is_not_testable_without_a_prior_year_q3():
    result = backtest.q3_backtest('000333', 2025, DB)
    assert result['status'] == 'NOT_TESTABLE'
    assert result['rows'] == []


def test_backtest_payload_keeps_origin_types_separate():
    payload = backtest.run('000333', DB)
    assert {item['origin_type'] for item in payload['annual']} == {'ANNUAL_ORIGIN'}
    assert {item['origin_type'] for item in payload['quarterly']} == {'Q3_ORIGIN'}


# ---------------------------------------------------------------------------- excel
def test_workbook_contains_every_required_sheet():
    openpyxl = pytest.importorskip('openpyxl')
    load_workbook = openpyxl.load_workbook
    path = pathlib.Path('outputs/AlphaResearch_Midea_Financial_Backtest.xlsx')
    if not path.exists():
        pytest.skip('workbook has not been generated in this environment')
    book = load_workbook(path, read_only=True)
    expected = {'README', 'Data_Sources', 'Annual_Backtest', 'Q3_Backtest',
                'Baseline_Comparison', 'Error_Summary', 'PIT_Audit', 'Assumptions',
                'Forward_Forecast', 'Validation'}
    assert expected <= set(book.sheetnames)
    book.close()


def test_workbook_matches_the_model_numbers():
    openpyxl = pytest.importorskip('openpyxl')
    load_workbook = openpyxl.load_workbook
    path = pathlib.Path('outputs/AlphaResearch_Midea_Financial_Backtest.xlsx')
    if not path.exists():
        pytest.skip('workbook has not been generated in this environment')
    payload = model.run('000333', DB, as_of=AS_OF)
    book = load_workbook(path, read_only=True, data_only=True)
    sheet = book['Forward_Forecast']
    rows = {row[0]: row[1] for row in sheet.iter_rows(min_row=2, values_only=True)}
    assert rows['Latest actual period end'] == payload['anchor']['latest_actual_period']
    assert rows['Forecast start'] == payload['anchor']['forecast_start']
    book.close()


# ------------------------------------------------------------------- data integrity
def test_research_database_is_not_modified_by_the_model():
    import hashlib
    before = hashlib.sha256(pathlib.Path(DB).read_bytes()).hexdigest()
    model.run('000333', DB, as_of=AS_OF)
    backtest.run('000333', DB)
    after = hashlib.sha256(pathlib.Path(DB).read_bytes()).hexdigest()
    assert before == after
