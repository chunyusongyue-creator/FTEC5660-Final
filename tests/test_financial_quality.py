"""Financial model guards: zeros, missing inputs, non-finite DCF and PIT shares."""
from __future__ import annotations

import math

import pytest
from fastapi.testclient import TestClient

from src.finance import model, screening

DB = 'data/processed/research.db'
LATEST_PIT = '2026-12-03'


def _base_values(**overrides):
    values = {
        'revenue': 1000.0, 'cogs': -600.0, 'selling_expense': -50.0,
        'admin_expense': -30.0, 'rd_expense': -20.0, 'taxes_surcharges': -5.0,
        'finance_income': 0.0, 'operating_profit': 150.0, 'profit_before_tax': 150.0,
        'income_tax': -30.0, 'net_profit': 120.0, 'cash': 300.0, 'cash_end': 280.0,
        'accounts_receivable': 100.0, 'inventory': 80.0, 'accounts_payable': 60.0,
        'total_assets': 800.0, 'total_liabilities': 500.0, 'total_equity': 300.0,
        'cfo': 140.0, 'cfi': -80.0, 'cff': -40.0, 'fx_effect': 0.0,
        'capex': -80.0, 'da': 40.0,
    }
    values.update(overrides)
    return values


def test_zero_revenue_returns_none_days_instead_of_crashing():
    ratios = model.historical_ratios({2025: {'values': {
        'revenue': 0.0, 'cogs': 0.0, 'accounts_receivable': 100.0,
        'inventory': 50.0, 'accounts_payable': 20.0}}})
    assert ratios[2025]['ar_days'] is None
    assert ratios[2025]['inv_days'] is None
    assert ratios[2025]['ap_days'] is None
    assert ratios[2025]['gross_margin'] is None


def test_missing_operating_profit_or_tax_is_not_silently_zero():
    history = {2025: {'values': _base_values(operating_profit=None,
                                              income_tax=None)}}
    ratios = model.historical_ratios(history)
    assert ratios[2025]['ebit_core'] is None
    assert ratios[2025]['tax_rate'] is None
    defaults = model.default_assumptions(history, ratios, [2026])
    assert defaults['tax_rate_defaulted'] is True
    # A missing EBIT line blocks the forecast instead of producing zero EBIT and
    # a tax-free, inflated profit.
    payload = model.forecast(history, ratios, defaults)
    assert payload.get('error') == 'base year incomplete'
    assert 'ebit_core' in payload['missing']


def _dcf_inputs(ebit=100.0):
    forecast = {'years': [{
        'year': 2026,
        'income_statement': {'tax_rate': 0.1, 'ebit_core': ebit},
        'cash_flow': {'da': 10.0, 'capex': 5.0, 'delta_ar': 0.0,
                      'delta_inventory': 0.0, 'delta_ap': 0.0,
                      'delta_operating_other_liabilities': 0.0},
    }]}
    history = {2025: {'values': {'cash': 100.0, 'cash_end': 100.0}}}
    ratios = {2025: {'debt': 0.0}}
    assumptions = {'wacc': 0.085, 'terminal_growth': 0.02, 'base_year': 2025,
                   'cash_availability_ratio': 0.5, 'shares_outstanding': 1000.0}
    return forecast, history, ratios, assumptions


def test_dcf_rejects_non_finite_inputs():
    forecast, history, ratios, assumptions = _dcf_inputs()
    for bad in (float('nan'), float('inf')):
        result = model.dcf(history, ratios, forecast, {**assumptions, 'wacc': bad})
        assert 'finite' in result['error']
    result = model.dcf(history, ratios, forecast,
                       {**assumptions, 'shares_outstanding': float('nan')})
    assert 'error' in result


def test_dcf_rejects_negative_terminal_fcff_and_bad_availability():
    forecast, history, ratios, assumptions = _dcf_inputs(ebit=-10_000.0)
    assert 'Terminal FCFF' in model.dcf(history, ratios, forecast, assumptions)['error']
    forecast, history, ratios, assumptions = _dcf_inputs()
    assert 'cash_availability_ratio' in model.dcf(
        history, ratios, forecast,
        {**assumptions, 'cash_availability_ratio': 1.5})['error']


def test_equity_bridge_reports_the_actual_share_count():
    payload = model.run('000333', DB, as_of=LATEST_PIT)
    shares = {item['item']: item['value'] for item in payload['equity_bridge']}
    assert shares['Shares'] == payload['valuation']['shares_outstanding']
    assert shares['Shares'] and math.isfinite(shares['Shares'])


def test_fixed_demo_share_count_is_pit_visible():
    payload = model.run('000333', DB, mode='fixed_demo')
    source = payload['assumptions']['shares_outstanding_source']
    assert source['published_at'] <= '2025-03-30'
    assert source['filing_id']
    assert payload['valuation']['shares_outstanding'] != 7_597_145_346
    assert payload['valuation']['shares_outstanding'] == 7_655_955_883


def test_cash_availability_assumption_is_editable_through_the_api():
    from app import app
    client = TestClient(app)
    ok = client.post('/api/model/000333', json={
        'assumptions': {'cash_availability_ratio': 0.8}, 'mode': 'uploaded'})
    assert ok.status_code == 200, ok.text
    assert ok.json()['valuation']['cash_availability_ratio'] == pytest.approx(0.8)
    bad = client.post('/api/model/000333', json={
        'assumptions': {'cash_availability_ratio': 1.5}, 'mode': 'uploaded'})
    assert bad.status_code == 422


def test_growth_gaps_are_labelled_in_percentage_points():
    result = screening.screen('000333', DB, LATEST_PIT)
    growth = [issue for issue in result['issues']
              if issue['category'] == 'GROWTH' and issue['status'] == screening.STATUS_RISK]
    assert growth
    for issue in growth:
        assert 'pp' in issue['trigger']
