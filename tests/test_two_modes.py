"""Two-mode architecture: fixed demo boundary and uploaded forecasting."""
from __future__ import annotations

import json
import pathlib

import pytest

from src.finance import demo_eval, model, modes, statements

DB = 'data/processed/research.db'


# --------------------------------------------------------------------- fixed demo
def test_demo_uses_only_2023_and_2024_inputs():
    payload = model.run(modes.DEMO_COMPANY, DB, mode=modes.MODE_FIXED_DEMO)
    assert payload['mode'] == modes.MODE_FIXED_DEMO
    assert payload['history_years'] == [2023, 2024]
    assert payload['anchor']['latest_actual_period'] == '2024-12-31'
    assert payload['anchor']['filing_published_at'] == '2025-03-29'


def test_demo_target_is_2025_and_forecast_starts_there():
    payload = model.run(modes.DEMO_COMPANY, DB, mode=modes.MODE_FIXED_DEMO)
    assert payload['forecast_years'][0] == 2025
    assert payload['scenarios']['base']['years'][0]['year'] == 2025


def test_demo_cannot_see_the_2025_annual_report():
    payload = model.run(modes.DEMO_COMPANY, DB, mode=modes.MODE_FIXED_DEMO)
    for entry in payload['historical']['statements'].values():
        published = (entry.get('filing') or {}).get('published_at')
        if published:
            assert published <= modes.DEMO_PIT


def test_newer_filings_do_not_move_the_demo():
    before = model.run(modes.DEMO_COMPANY, DB, mode=modes.MODE_FIXED_DEMO)
    # The database already contains 2025 Q3, 2025 annual and 2026 Q3 filings.
    assert before['anchor']['latest_actual_period'] == '2024-12-31'
    assert 2025 in before['forecast_years']


def test_demo_three_statements_tie_out():
    payload = model.run(modes.DEMO_COMPANY, DB, mode=modes.MODE_FIXED_DEMO)
    checks = payload['checks']
    assert checks['balance_sheet_balances'] is True
    assert checks['cash_flow_ties'] is True
    assert checks['cfo_reconciles_from_detail'] is True


def test_demo_dcf_uses_only_frozen_inputs():
    snapshot = demo_eval.freeze_forecast(DB)
    published = [item['published_at'] for item in snapshot['inputs']]
    assert published == ['2024-03-28', '2025-03-29']
    assert all(value <= modes.DEMO_PIT for value in published)


def test_forecast_snapshot_is_locked():
    first = demo_eval.freeze_forecast(DB)
    second = demo_eval.freeze_forecast(DB)
    assert first['snapshot_hash'] == second['snapshot_hash']


def test_evaluation_requires_a_frozen_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(demo_eval, 'SNAPSHOT', tmp_path / 'missing.json')
    with pytest.raises(RuntimeError, match='frozen'):
        demo_eval.evaluate(DB)


def test_evaluation_target_is_published_after_the_pit():
    result = demo_eval.evaluate(DB)
    assert result['target']['published_at'] > modes.DEMO_PIT
    assert result['leakage']['result'] == 'PASS'
    assert result['leakage']['target_after_pit'] is True


def test_evaluation_reports_real_errors():
    result = demo_eval.evaluate(DB)
    rows = {row['metric']: row for row in result['rows']}
    assert rows['revenue']['forecast'] and rows['revenue']['actual']
    assert rows['revenue']['ape'] == pytest.approx(
        abs(rows['revenue']['forecast'] - rows['revenue']['actual'])
        / abs(rows['revenue']['actual']), rel=1e-9)
    assert rows['gross_margin']['unit'] == 'percentage_points'


def test_baseline_uses_the_same_pit_history():
    result = demo_eval.evaluate(DB)
    assert result['baseline']
    for row in result['baseline']:
        assert row['ape'] is None or row['ape'] >= 0


def test_demo_excel_contains_the_required_sheets():
    openpyxl = pytest.importorskip('openpyxl')
    path = pathlib.Path('outputs/AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx')
    if not path.exists():
        pytest.skip('workbook not generated in this environment')
    book = openpyxl.load_workbook(path, read_only=True)
    expected = {'README', 'Historical_2023_2024', 'Forecast_2025', 'Actual_2025',
                'Forecast_vs_Actual', 'Baseline_Comparison', 'Assumptions',
                'Source_Manifest', 'PIT_Leakage_Audit', 'Model_Validation',
                'Wiki_AB_Comparison'}
    assert expected <= set(book.sheetnames)
    book.close()


# ------------------------------------------------------------------ uploaded mode
def test_uploaded_mode_forecasts_three_complete_years():
    payload = model.run('000333', DB, mode=modes.MODE_UPLOADED, as_of='2026-12-03')
    assert payload['mode'] == modes.MODE_UPLOADED
    assert payload['anchor']['latest_actual_period'] == '2026-09-30'
    assert payload['forecast_years'] == [2027, 2028, 2029]


def test_uploaded_quarterly_anchor_estimates_current_year_then_forecasts():
    payload = model.run('000333', DB, mode=modes.MODE_UPLOADED, as_of='2026-12-03')
    year = payload['anchor_year']
    assert year['fiscal_year'] == 2026
    assert year['remaining_months'] == 3
    assert payload['forecast_years'][0] == 2027


def test_uploaded_mode_does_not_reuse_the_demo_window():
    demo = model.run(modes.DEMO_COMPANY, DB, mode=modes.MODE_FIXED_DEMO)
    uploaded = model.run('000333', DB, mode=modes.MODE_UPLOADED, as_of='2026-12-03')
    assert demo['forecast_years'] != uploaded['forecast_years']
    assert demo['anchor']['latest_actual_period'] != uploaded['anchor']['latest_actual_period']


def test_uploaded_mode_rejects_an_illegal_year():
    with pytest.raises(ValueError, match='INVALID_FORECAST_PERIOD'):
        model.run('000333', DB, mode=modes.MODE_UPLOADED, as_of='2026-12-03',
                  assumptions={'revenue_growth': {2026: 0.1}})


def test_uploaded_mode_driver_changes_the_target_year():
    base = model.run('000333', DB, mode=modes.MODE_UPLOADED, as_of='2026-12-03')
    target = base['forecast_years'][0]
    higher = model.run('000333', DB, mode=modes.MODE_UPLOADED, as_of='2026-12-03',
                       assumptions={'revenue_growth': {target: 0.10}})
    first = higher['scenarios']['base']['years'][0]['income_statement']['revenue']
    previous = base['scenarios']['base']['years'][0]['income_statement']['revenue']
    assert first > previous


def test_forward_years_follow_the_anchor():
    assert modes.forward_years(2025) == [2026, 2027, 2028]
    assert modes.forward_years(2026) == [2027, 2028, 2029]
    assert modes.forward_years(2027) == [2028, 2029, 2030]


def test_demo_boundary_matches_the_verified_disclosure_dates():
    import sqlite3
    boundary = modes.demo_boundary()
    db = sqlite3.connect('file:' + str(pathlib.Path(DB).resolve()) + '?mode=ro', uri=True)
    try:
        for year, published in boundary['required_published'].items():
            row = db.execute(
                "SELECT published_at FROM filings WHERE company=? AND year=? AND kind='annual'",
                (boundary['company'], year)).fetchone()
            assert row and row[0] == published
        for year, published in boundary['excluded_published'].items():
            row = db.execute(
                "SELECT published_at FROM filings WHERE company=? AND year=? AND "
                "kind='annual'", (boundary['company'], year)).fetchone()
            assert row and row[0] >= published
    finally:
        db.close()
