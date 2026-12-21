"""P0 financial-reliability regression tests (offline, local data only).

T1–T18 cover quarterly actuals, DCF date consistency, review snapshots and
missing-value semantics. No browser, no network and no paid model call is used.
"""
from __future__ import annotations

import math
import shutil
import sqlite3

import pytest

from src.agentic import review, store
from src.finance import completeness, model, quarterly, statements

DB = 'data/processed/research.db'
COMPANY = '000333'
AS_OF = '2026-12-19'


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    review.init()


@pytest.fixture
def review_db(tmp_path):
    target = tmp_path / 'research.db'
    shutil.copyfile(DB, target)
    return target


def _accepted_session(review_db: str, as_of: str = AS_OF):
    session = review.create_session('default', COMPANY, as_of,
                                    data_path=str(review_db))
    accepted = review.decide(
        session['session_id'], 'default', 'ACCEPT', 'p0-analyst',
        {'reviewed_issues': [issue['issue_id'] for issue in session['issues']],
         'reviewed_evidence': True})
    return session['session_id'], accepted


# T1 ------------------------------------------------------------------------
def test_t1_latest_quarterly_actual_debt_enters_the_model():
    payload = model.run(COMPANY, DB, as_of='2026-12-03')
    year = payload['anchor_year']
    actual = statements.load_quarter(COMPANY, 2026, 3, DB, '2026-12-03')['values']
    assert year['ytd_values']['short_term_debt'] == pytest.approx(
        actual['short_term_debt'])
    assert year['ytd_values']['long_term_debt'] == pytest.approx(
        actual['long_term_debt'])
    assert year['ytd_values']['lease_liability'] == pytest.approx(
        actual['lease_liability'])
    assert year['balance_estimate']['short_term_debt'] == pytest.approx(
        actual['short_term_debt'])
    assert year['q4_balance_basis']['short_term_debt']['method'] == \
        'ACTUAL_Q3_HELD_Q4'
    assert year['q4_balance_basis']['short_term_debt']['applied_change'] == 0.0
    assert year['balance_estimate']['short_term_debt'] != pytest.approx(
        payload['historical']['statements'][2025]['values']['short_term_debt'])
    assert 'ACTUAL_Q3' in year['balance_status']['short_term_debt']


# T2 ------------------------------------------------------------------------
def test_t2_quarterly_actual_is_preferred_over_prior_year_scaling():
    payload = model.run(COMPANY, DB, as_of='2026-12-03')
    current = payload['historical']['statements'][2026]['values']
    prior = payload['historical']['statements'][2025]['values']
    revenue_scale = current['revenue'] / prior['revenue']
    prior_scaled_debt = prior['short_term_debt'] * revenue_scale
    assert current['short_term_debt'] != pytest.approx(prior_scaled_debt)
    assert payload['anchor_year']['balance_status']['short_term_debt'].startswith(
        'ACTUAL_Q3_')


# T3 ------------------------------------------------------------------------
def test_t3_cumulative_and_single_quarter_flows_are_not_double_counted():
    bridge = quarterly.build(COMPANY, '2026-12-03', DB)
    ytd = bridge['ytd']['values']
    q4 = bridge['q4_estimate']
    fy = bridge['fy_estimate']
    for metric in ('revenue', 'cfo', 'net_profit'):
        assert fy[metric] == pytest.approx(ytd[metric] + q4[metric])
        assert q4[metric] < ytd[metric]
        assert bridge['value_status'][metric]['fy'] == 'DERIVED'


# T4 ------------------------------------------------------------------------
def test_t4_coarse_quarterly_missing_balance_is_estimated_and_labelled(monkeypatch):
    current = {'revenue': 100.0, 'cogs': -60.0, 'net_profit': 10.0,
               'cfo': 20.0, 'cash': 50.0, 'total_equity': 100.0,
               'total_assets': 200.0, 'total_liabilities': 100.0}
    previous_ytd = {'revenue': 80.0, 'cogs': -50.0, 'net_profit': 8.0,
                    'cfo': 15.0, 'cash': 40.0, 'total_equity': 90.0,
                    'total_assets': 180.0, 'total_liabilities': 90.0,
                    'short_term_debt': 10.0}
    previous_fy = {'revenue': 120.0, 'cogs': -70.0, 'net_profit': 12.0,
                   'cfo': 25.0, 'cash': 60.0, 'total_equity': 110.0,
                   'total_assets': 220.0, 'total_liabilities': 110.0,
                   'short_term_debt': 15.0}
    monkeypatch.setattr(quarterly.anchor_module, 'resolve', lambda *a, **k: {
        'usable': True, 'mode': 'QUARTERLY', 'fiscal_year': 2026, 'quarter': 3})
    monkeypatch.setattr(quarterly.statements, 'load_quarter', lambda *a, **k: {
        'values': current, 'period_end': '2026-09-30', 'fields': {}, 'missing': []})
    monkeypatch.setattr(quarterly.statements, 'load_year', lambda *a, **k: {
        'values': previous_fy, 'fields': {}, 'missing': []})
    # The second load_quarter call is the previous-year Q3 comparative.  It is
    # replaced below with the previous YTD values and must not be the current set.
    calls = {'n': 0}

    def load_quarter(*args, **kwargs):
        calls['n'] += 1
        return {'values': current if calls['n'] == 1 else previous_ytd,
                'period_end': '2026-09-30' if calls['n'] == 1 else '2025-09-30',
                'fields': {}, 'missing': []}

    monkeypatch.setattr(quarterly.statements, 'load_quarter', load_quarter)
    bridge = quarterly.build(COMPANY, '2026-12-03', DB)
    status = bridge['balance_status']['short_term_debt']
    assert status != 'NOT_DISCLOSED'
    assert 'ESTIMATED' in status
    assert bridge['balance_estimate']['short_term_debt'] is not None


# T5 ------------------------------------------------------------------------
def test_t5_valuation_and_net_debt_dates_match():
    payload = model.run(COMPANY, DB, as_of='2026-12-03')
    basis = payload['valuation_basis']
    assert basis['valuation_date'] == basis['net_debt_date'] == '2026-12-31'
    assert payload['valuation']['cash_date'] == payload['valuation']['debt_date'] == \
        basis['valuation_date']
    audit = payload['balance_audit']
    reported = audit['reported_q3']
    estimated = audit['estimated_before_adjustment']
    adjustment = audit['unverified_adjustment']
    final = audit['final_reconciled']
    assert reported['total_assets'] == 629_110_812
    assert reported['total_assets'] == pytest.approx(
        reported['total_liabilities'] + reported['total_equity'], abs=1)
    # Q3 2026 now exposes cash_end (98,134,557) and cff/fx (V5.2 statement
    # continuation extraction), so the composed Q4 estimate is based on the actual
    # Q3 cash-equivalent balance rather than the prior-gap fallback.
    assert estimated['total_assets'] == pytest.approx(640_241_353.32, abs=1)
    assert adjustment == pytest.approx(
        estimated['total_liabilities'] + estimated['total_equity']
        - estimated['total_assets'], abs=1)
    assert final['total_assets'] == pytest.approx(
        estimated['total_assets'] + adjustment, abs=1)
    assert final['total_assets'] == pytest.approx(
        final['total_liabilities'] + final['total_equity'], abs=1)
    assert final['balance_residual'] == pytest.approx(0, abs=1)
    assert audit['adjustment_is_verified'] is False


# T6 ------------------------------------------------------------------------
def test_t6_discounting_period_and_forecast_years_are_aligned():
    payload = model.run(COMPANY, DB, as_of='2026-12-03')
    valuation = payload['valuation']
    assert payload['forecast_years'] == [2027, 2028, 2029]
    assert valuation['forecast_start_year'] == 2027
    assert valuation['terminal_base_year'] == 2029
    assert valuation['discount_start_date'] == '2026-12-31'
    first = valuation['forecast'][0]
    assert first['discount_factor'] == pytest.approx(1 / (1 + valuation['wacc']))


# T7 ------------------------------------------------------------------------
def test_t7_bear_base_bull_share_the_same_valuation_basis():
    payload = model.run(COMPANY, DB, as_of='2026-12-03')
    dates = {name: (item.get('valuation_date'), item.get('net_debt_date'))
             for name, item in payload['scenario_valuations'].items()}
    assert set(dates.values()) == {('2026-12-31', '2026-12-31')}
    assert payload['valuation_basis']['scenario_basis_consistent'] is True


# T8 ------------------------------------------------------------------------
def test_t8_review_snapshot_contains_the_quarterly_actuals(review_db):
    session_id, accepted = _accepted_session(review_db)
    snapshot = accepted['snapshot']
    assert snapshot['quarterly']['applicable'] is True
    assert snapshot['quarterly']['period_end'] == '2026-09-30'
    q3_rows = [row for row in snapshot['rows']
               if row['period_type'] == 'quarterly_ytd'
               and row['metric'] in ('short_term_debt', 'long_term_debt',
                                     'lease_liability')]
    assert {row['metric'] for row in q3_rows} == {
        'short_term_debt', 'long_term_debt', 'lease_liability'}
    assert snapshot['quarterly']['balance_estimate']['short_term_debt'] == \
        pytest.approx(45_620_855)
    assert snapshot['quarterly']['q4_balance_basis']['short_term_debt']['method'] == \
        'ACTUAL_Q3_HELD_Q4'
    q3_filings = [item for item in snapshot['filings'] if item['kind'] == 'q3']
    assert any(item['filing_id'] ==
               statements.load_quarter(COMPANY, 2026, 3, review_db,
                                       AS_OF)['filing']['filing_id']
               for item in q3_filings)
    assert all(item.get('sha256') for item in snapshot['filings'])


# T8b ----------------------------------------------------------------------
def test_t8b_model_input_manifest_covers_dcf_shares_cash_debt_and_quarterly(review_db):
    session_id, _ = _accepted_session(review_db)
    payload = review.generate_model(session_id, 'default')
    manifest = payload['input_manifest']
    assert manifest['research_pit'] == AS_OF
    assert manifest['valuation_basis']['valuation_date'] == '2026-12-31'
    assert manifest['cash_debt_inputs']['cash'] == pytest.approx(
        payload['anchor_year']['balance_estimate']['cash'])
    assert manifest['cash_debt_inputs']['debt'] == pytest.approx(
        payload['historical']['ratios'][2026]['debt'])
    assert manifest['cash_debt_inputs']['balance_audit']['adjustment_is_verified'] is False
    assert manifest['dcf_parameters']['wacc'] == payload['assumptions']['wacc']
    assert manifest['dcf_parameters']['shares_outstanding'] == \
        payload['assumptions']['shares_outstanding']
    assert manifest['quarterly_period'] == '2026-09-30'
    assert any(item['kind'] == 'q3' for item in manifest['filings'])
    assert manifest['corrections'] == []
    assert manifest['analyst_assumptions'] == {}


# T9 ------------------------------------------------------------------------
def test_t9_snapshot_does_not_use_a_report_published_after_pit(review_db):
    session_id, accepted = _accepted_session(review_db, as_of='2025-12-31')
    snapshot = accepted['snapshot']
    assert not any(row['period_end'] == '2026-09-30' for row in snapshot['rows'])
    hidden = statements.load_quarter(COMPANY, 2026, 3, review_db, '2025-12-31')
    hidden_id = (hidden.get('filing') or {}).get('filing_id')
    assert not any(item['filing_id'] == hidden_id for item in snapshot['filings'])


# T10 -----------------------------------------------------------------------
def test_t10_quarterly_change_requires_re_review(review_db, monkeypatch):
    session_id, _ = _accepted_session(review_db)
    real = statements.load_year

    def changed(company, fiscal_year, db_path, as_of=None, **kwargs):
        entry = real(company, fiscal_year, db_path, as_of, **kwargs)
        if int(fiscal_year) == 2026 and kwargs.get('kind') == 'q3':
            entry['values']['short_term_debt'] = 99_000_000.0
        return entry

    monkeypatch.setattr(statements, 'load_year', changed)
    with pytest.raises(ValueError, match='snapshot|reviewed'):
        review.generate_model(session_id, 'default')
    assert review.get_session(session_id, 'default')['status'] != review.STATUS_ACCEPTED


# T11 -----------------------------------------------------------------------
def test_t11_changed_raw_filing_hash_requires_re_review(review_db):
    session_id, accepted = _accepted_session(review_db)
    filing_id = statements.load_quarter(COMPANY, 2026, 3, review_db,
                                       AS_OF)['filing']['filing_id']
    with sqlite3.connect(review_db) as db:
        db.execute('UPDATE filings SET sha256=? WHERE id=?', ('b' * 64, filing_id))
        db.commit()
    with pytest.raises(ValueError, match='snapshot|reviewed'):
        review.generate_model(session_id, 'default')


# T12 -----------------------------------------------------------------------
def test_t12_manual_correction_change_is_detected(review_db):
    session_id, accepted = _accepted_session(review_db)
    entry = statements.load_year(COMPANY, 2025, review_db, AS_OF)
    meta = entry['fields']['accounts_receivable']
    changed = review.add_override(session_id, 'default', {
        'kind': 'SOURCE_BACKED', 'metric': 'accounts_receivable',
        'fiscal_year': 2025, 'new_value': entry['values']['accounts_receivable'],
        'reason': 'P0 correction mutation', 'source_page': meta['page'],
        'reviewer': 'p0-analyst'})
    assert changed['data_version'] > 1
    with pytest.raises(ValueError, match='reviewed|model'):
        review.generate_model(session_id, 'default')


# T13 -----------------------------------------------------------------------
def test_t13_missing_rd_expense_is_not_silently_zero():
    history = statements.load_history(COMPANY, (2025,), DB, AS_OF)
    history[2025]['values']['rd_expense'] = None
    ratios = model.historical_ratios(history)[2025]
    assert ratios['opex'] is None
    assert ratios['opex_ratio'] is None
    assert ratios['opex_status'].startswith('INCOMPLETE:')


# T13b ----------------------------------------------------------------------
def test_t13b_reliable_disclosed_opex_aggregate_is_allowed_with_source():
    history = statements.load_history(COMPANY, (2025,), DB, AS_OF)
    values = history[2025]['values']
    original_opex = abs(values['selling_expense']) + abs(values['admin_expense']) \
        + abs(values['rd_expense'])
    values['rd_expense'] = None
    values['total_operating_expenses'] = original_opex
    ratios = model.historical_ratios(history)[2025]
    assert ratios['opex'] == pytest.approx(original_opex)
    assert ratios['opex_source'] == 'total_operating_expenses'
    assert ratios['opex_status'] == 'AGGREGATE_FALLBACK:total_operating_expenses'
    assert completeness.assess(history, years=(2025,))['status'] == \
        completeness.STATUS_COMPLETE


# T14 -----------------------------------------------------------------------
def test_t14_missing_debt_component_is_not_a_complete_debt():
    history = statements.load_history(COMPANY, (2025,), DB, AS_OF)
    history[2025]['values']['lease_liability'] = None
    ratios = model.historical_ratios(history)[2025]
    assert ratios['debt'] is None
    assert ratios['aggregate_status']['debt'].startswith('INCOMPLETE:')


# T14b ----------------------------------------------------------------------
def test_t14b_reliable_disclosed_debt_aggregate_is_allowed_with_source():
    history = statements.load_history(COMPANY, (2025,), DB, AS_OF)
    values = history[2025]['values']
    values['lease_liability'] = None
    aggregate = sum(values[f] for f in model.DEBT_FIELDS if values.get(f) is not None)
    values['total_debt'] = aggregate
    ratios = model.historical_ratios(history)[2025]
    assert ratios['debt'] == pytest.approx(aggregate)
    assert ratios['debt_source'] == 'total_debt'
    assert completeness.assess(history, years=(2025,))['status'] == \
        completeness.STATUS_COMPLETE


# T15 -----------------------------------------------------------------------
def test_t15_actual_zero_differs_from_missing():
    history = statements.load_history(COMPANY, (2025,), DB, AS_OF)
    history[2025]['values']['rd_expense'] = 0.0
    history[2025]['value_status']['rd_expense'] = 'ACTUAL_ZERO'
    ratios = model.historical_ratios(history)[2025]
    assert ratios['opex'] is not None
    assert ratios['opex_ratio'] is not None
    assert ratios['opex_status'] == 'COMPLETE'
    assert ratios['field_status']['rd_expense'] == 'ACTUAL_ZERO'


# T16 -----------------------------------------------------------------------
def test_t16_existing_human_and_ai_gates_still_block_unreviewed_models(review_db):
    session = review.create_session('default', COMPANY, AS_OF,
                                    data_path=str(review_db))
    with pytest.raises(ValueError, match='reviewed and accepted'):
        review.generate_model(session['session_id'], 'default')
    # The offline session is not a completed DeepSeek run; the AI gate must also
    # reject a formal model when that gate is requested.
    with pytest.raises(PermissionError):
        review.generate_model(session['session_id'], 'default',
                              require_ai_review=True)


# T17 -----------------------------------------------------------------------
def test_t17_three_statement_and_cash_flow_checks_remain_true():
    payload = model.run(COMPANY, DB, as_of='2026-12-03')
    for scenario in payload['scenarios'].values():
        for year in scenario['years']:
            assert abs(year['checks']['balance_residual']) < 1
            assert abs(year['checks']['cash_flow_residual']) < 1
            assert year['income_statement']['net_profit'] is not None
            assert year['cash_flow']['cfo'] is not None


# T18 -----------------------------------------------------------------------
def test_t18_dcf_independent_recalculation():
    payload = model.run(COMPANY, DB, as_of='2026-12-03')
    valuation = payload['valuation']
    explicit = 0.0
    for index, row in enumerate(valuation['forecast'], start=1):
        fcff = (row['ebit'] * (1 - row['tax_rate']) + row['da']
                - row['capex'] - row['delta_nwc'])
        explicit += fcff / ((1 + valuation['wacc']) ** index)
    terminal = (valuation['forecast'][-1]['fcff']
                * (1 + valuation['terminal_growth'])
                / (valuation['wacc'] - valuation['terminal_growth']))
    pv_terminal = terminal / ((1 + valuation['wacc']) ** len(valuation['forecast']))
    ev = explicit + pv_terminal
    assert valuation['enterprise_value'] == pytest.approx(ev, rel=1e-6)
    nci = valuation.get('nci') if valuation.get('nci_deducted') else 0.0
    nofa = valuation.get('non_operating_financial_assets') or 0.0
    assert valuation['equity_value'] == pytest.approx(
        ev - valuation['net_debt'] - nci + nofa, rel=1e-6)
    assert math.isfinite(valuation['value_per_share_cny'])
