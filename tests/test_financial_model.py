"""Acceptance tests for the Midea three-statement model and DCF demo.

Covers the acceptance criteria: traced historical data, balance-sheet and cash-flow
reconciliation on the correct cash basis, driver linkage, per-year DCF tax, scenario
ordering, liability classification, restatement labelling, Wiki isolation and API
behaviour.  Everything runs offline against the shipped ``research.db``; the
runtime database is never written.
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

from src.agentic import store
from src.finance import completeness, model, statements

DB = 'data/processed/research.db'
COMPANY = '000333'


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    yield


@pytest.fixture(scope='module')
def payload():
    return model.run(COMPANY, DB)


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


#: The driver tests exercise a 2026 forecast year. On 2026-03-31 the 2025 annual
#: report is public and the 2026 year is still entirely in the future, so 2026 is a
#: legal projection year (an earlier, legal PIT rather than a silent remap).
DRIVER_AS_OF = '2026-03-31'


def _rerun(overrides):
    return model.run(COMPANY, DB, assumptions=overrides, as_of=DRIVER_AS_OF)


# --------------------------------------------------------------------------- #
# 1. Historical data is traceable
# --------------------------------------------------------------------------- #

def test_every_historical_field_has_source_provenance(payload):
    statements_by_year = payload['historical']['statements']
    assert set(payload['history_years']) == {2023, 2024, 2025}
    for year in payload['history_years']:
        entry = statements_by_year[year]
        assert entry['filing']['filing_id']
        assert entry['filing']['published_at']
        required = set(completeness.REQUIRED_FIELDS)
        missing_required = sorted(set(entry['missing']) & required)
        assert missing_required == [], f'{year} still missing required {missing_required}'
        for field, meta in entry['fields'].items():
            assert meta['page'] and meta['page'] > 0, field
            assert meta['source_id'], field
            assert meta['published_at'], field
            assert meta['unit'] == statements.unit_for(field), field
            assert entry['values'][field] is not None, field


def test_extracted_values_match_the_research_database_facts(payload):
    db = sqlite3.connect('file:' + DB + '?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    checked = 0
    for year in payload['history_years']:
        entry = payload['historical']['statements'][year]
        filing_id = entry['filing']['filing_id']
        rows = db.execute('SELECT metric,raw_value FROM facts WHERE filing_id=? AND year=?',
                          (filing_id, year)).fetchall()
        for row in rows:
            extracted = entry['values'].get(row['metric'])
            if extracted is None:
                continue
            assert extracted == row['raw_value'], f'{year} {row["metric"]}'
            checked += 1
    assert checked >= 15


def test_truncated_numbers_are_dropped_not_misread():
    """A number cut by a chunk boundary must not become a wrong comparative."""
    history = statements.load_history(COMPANY, (2023, 2024), DB)
    # The 2024 report carries ``311,738,5`` for the 2023 comparative of total
    # liabilities: the parser must drop it rather than report 3,117,385.
    prior = history[2024]['fields']['total_liabilities']['prior_value']
    assert prior is None
    assert history[2024]['values']['total_liabilities'] == 376_684_462


# --------------------------------------------------------------------------- #
# 2. Historical reconciliation
# --------------------------------------------------------------------------- #

def test_historical_balance_sheet_and_cash_flow_tie_out(payload):
    for year in payload['history_years']:
        v = payload['historical']['statements'][year]['values']
        assert v['total_assets'] == pytest.approx(
            v['total_liabilities'] + v['total_equity'], abs=1.0), year
        change = v['cash_end'] - v['cash_begin']
        total = (v['cfo'] + v['cfi'] + v['cff'] + (v['fx_effect'] or 0))
        assert change == pytest.approx(total, abs=1.0), year


def test_liability_buckets_reconstruct_total_liabilities(payload):
    for year in payload['history_years']:
        breakdown = payload['historical']['liability_classification'][year]
        total = (breakdown['accounts_payable'] + breakdown['operating_other']
                 + breakdown['debt'] + breakdown['unclassified'])
        reported = payload['historical']['statements'][year]['values']['total_liabilities']
        assert total == pytest.approx(reported, abs=1.0), year
        # The named unclassified items must explain the residual bucket.
        named = sum(value or 0 for value in breakdown['unclassified_items'].values())
        assert named == pytest.approx(breakdown['unclassified'], abs=1.0), year


# --------------------------------------------------------------------------- #
# 3. P0-1: other-liability recursion
# --------------------------------------------------------------------------- #

def test_operating_other_liabilities_ratio_is_constant(payload):
    for name, scenario in payload['scenarios'].items():
        ratios = [year['drivers']['operating_other_liab_to_revenue']
                  for year in scenario['years']]
        assert max(ratios) - min(ratios) < 1e-9, (name, ratios)
        base_ratio = payload['historical']['ratios'][payload['assumptions']['base_year']][
            'operating_other_liab_ratio']
        assert ratios[0] == pytest.approx(base_ratio, rel=1e-6)


def test_no_unintended_acceleration_in_other_liabilities(payload):
    years = payload['scenarios']['base']['years']
    for previous, current in zip(years, years[1:]):
        revenue_growth = current['income_statement']['revenue'] / previous['income_statement']['revenue'] - 1
        liability_growth = (current['balance_sheet']['operating_other_liabilities']
                            / previous['balance_sheet']['operating_other_liabilities'] - 1)
        assert liability_growth == pytest.approx(revenue_growth, rel=1e-9)

    # The abandoned recursion divided each year's updated balance by the fixed base
    # revenue, compounding the implied ratio.  The 2x constant that used to guard this
    # was calibrated to the old prior-year-scaled operating-liability base; after P0
    # uses the actual Q3 base, that constant is no longer a valid invariant.  Compare
    # every year directly with the old recursive counterfactual instead.
    base = payload['historical']['statements'][2025]['values']
    broad_2025 = (base['total_liabilities'] - base['accounts_payable']
                  - payload['historical']['ratios'][2025]['debt'])
    old_formula = broad_2025
    for year in payload['scenarios']['base']['years']:
        old_formula = year['income_statement']['revenue'] * (old_formula / base['revenue'])
        assert year['balance_sheet']['operating_other_liabilities'] < old_formula


def test_unclassified_liabilities_are_held_flat_not_grown(payload):
    for scenario in payload['scenarios'].values():
        values = [year['balance_sheet']['unclassified_liabilities']
                  for year in scenario['years']]
        assert len(set(values)) == 1
        for year in scenario['years']:
            assert year['cash_flow']['unclassified_liability_change'] == 0.0


# --------------------------------------------------------------------------- #
# 4. P0-4: the cash-flow statement is complete
# --------------------------------------------------------------------------- #

def test_cfo_equals_sum_of_displayed_items(payload):
    component_keys = ('net_profit', 'da', 'delta_ar', 'delta_inventory', 'delta_ap',
                      'delta_operating_other_liabilities')
    for name, scenario in payload['scenarios'].items():
        for year in scenario['years']:
            cash_flow = year['cash_flow']
            total = sum(cash_flow[key] for key in component_keys)
            assert total == pytest.approx(cash_flow['cfo'], abs=1.0), (name, year['year'])
            assert abs(year['checks']['cfo_detail_residual']) < 1.0
    assert payload['checks']['cfo_reconciles_from_detail'] is True


def test_forecast_balances_and_ties_for_every_year_and_scenario(payload):
    for name, scenario in payload['scenarios'].items():
        assert scenario['years'], name
        for year in scenario['years']:
            assert abs(year['checks']['balance_residual']) < 1.0, (name, year['year'])
            assert abs(year['checks']['cash_flow_residual']) < 1.0, (name, year['year'])
            bs = year['balance_sheet']
            assert bs['total_assets'] == pytest.approx(
                bs['total_liabilities'] + bs['equity'], abs=1.0)
            cf = year['cash_flow']
            assert cf['cfo'] + cf['cfi'] + cf['cff'] == pytest.approx(
                cf['net_change'], abs=1.0)
            assert cf['cash_equivalents_end'] - cf['cash_equivalents_begin'] == pytest.approx(
                cf['net_change'], abs=1.0)


# --------------------------------------------------------------------------- #
# 5. P0-3: cash basis
# --------------------------------------------------------------------------- #

def test_cash_basis_separates_monetary_funds_from_equivalents(payload):
    rows = {row['year']: row for row in payload['cash_basis']['rows']}
    for year, expected in {2023: (81_673_846, 59_887_260),
                           2024: (140_410_308, 55_118_728),
                           2025: (85_247_150, 68_508_670)}.items():
        assert rows[year]['monetary_funds'] == pytest.approx(expected[0])
        assert rows[year]['cash_equivalents'] == pytest.approx(expected[1])
        assert rows[year]['difference'] == pytest.approx(expected[0] - expected[1])
    assert rows[2025]['difference'] == pytest.approx(payload['cash_basis']['gap'])
    assert 'unclassified' in payload['cash_basis']['note'].lower()


def test_forecast_rolls_cash_equivalents_and_keeps_the_gap_constant(payload):
    gap = payload['cash_basis']['gap']
    for scenario in payload['scenarios'].values():
        for year in scenario['years']:
            bs = year['balance_sheet']
            assert bs['monetary_funds'] - bs['cash_equivalents'] == pytest.approx(gap, abs=1.0)
            assert year['cash_flow']['cash_equivalents_begin'] == pytest.approx(
                bs['cash_equivalents'] - year['cash_flow']['net_change'], abs=1.0)


# --------------------------------------------------------------------------- #
# 6. P0-2: per-year DCF tax
# --------------------------------------------------------------------------- #

def test_dcf_uses_each_years_own_tax_rate(payload):
    base = payload['valuation']
    same_pit = _rerun({})
    years = same_pit['forecast_years']
    base_same = same_pit['valuation']
    higher = _rerun({'tax_rate': {years[0]: 0.25, years[1]:
                                  same_pit['assumptions']['tax_rate'][years[1]]}})['valuation']
    first_base, first_higher = base_same['forecast'][0], higher['forecast'][0]
    assert first_higher['tax_rate'] == pytest.approx(0.25)
    assert first_higher['nopat'] < first_base['nopat']
    assert first_higher['fcff'] < first_base['fcff']
    assert first_higher['pv_fcff'] < first_base['pv_fcff']
    # Later years must not be dragged along by the terminal rate.
    for later_index in (1,):
        assert higher['forecast'][later_index]['fcff'] == pytest.approx(
            base_same['forecast'][later_index]['fcff'], rel=1e-9)
    assert higher['enterprise_value'] < base_same['enterprise_value']


def test_dcf_arithmetic_recomputes(payload):
    valuation = payload['valuation']
    wacc = valuation['wacc']
    growth = valuation['terminal_growth']
    explicit = 0.0
    for index, row in enumerate(valuation['forecast'], start=1):
        nopat = row['ebit'] * (1 - row['tax_rate'])
        assert row['nopat'] == pytest.approx(nopat, rel=1e-6)
        fcff = nopat + row['da'] - row['capex'] - row['delta_nwc']
        assert row['fcff'] == pytest.approx(fcff, rel=1e-6)
        explicit += row['fcff'] / ((1 + wacc) ** index)
    assert valuation['sum_pv_fcff'] == pytest.approx(explicit, rel=1e-6)
    final = valuation['forecast'][-1]['fcff']
    terminal = final * (1 + growth) / (wacc - growth)
    assert valuation['terminal_value'] == pytest.approx(terminal, rel=1e-6)
    pv_terminal = terminal / ((1 + wacc) ** len(valuation['forecast']))
    assert valuation['enterprise_value'] == pytest.approx(explicit + pv_terminal, rel=1e-6)
    nci = valuation.get('nci') if valuation.get('nci_deducted') else 0.0
    nofa = valuation.get('non_operating_financial_assets') or 0.0
    assert valuation['equity_value'] == pytest.approx(
        valuation['enterprise_value'] - valuation['net_debt'] - nci + nofa, rel=1e-9)
    assert valuation['value_per_share_cny'] == pytest.approx(
        valuation['equity_value'] * 1000 / valuation['shares_outstanding'], abs=1e-3)


def test_dcf_working_capital_matches_the_cash_flow_statement(payload):
    for row, year in zip(payload['valuation']['forecast'],
                         payload['scenarios']['base']['years']):
        cf = year['cash_flow']
        expected = -(cf['delta_ar'] + cf['delta_inventory'] + cf['delta_ap']
                     + cf['delta_operating_other_liabilities'])
        assert row['delta_nwc'] == pytest.approx(expected, abs=1.0)


def test_dcf_rejects_invalid_discounting(payload):
    result = model.dcf(payload['historical']['statements'], payload['historical']['ratios'],
                       payload['scenarios']['base'],
                       {**payload['assumptions'], 'wacc': 0.02, 'terminal_growth': 0.03})
    assert 'error' in result


# --------------------------------------------------------------------------- #
# 7. Driver linkage
# --------------------------------------------------------------------------- #

def test_revenue_growth_drives_profit_and_cash_flow(payload):
    base = payload['scenarios']['base']['years'][0]
    higher = _rerun({'revenue_growth': {2026: 0.20, 2027: 0.20, 2028: 0.20}})
    up = higher['scenarios']['base']['years'][0]
    assert up['income_statement']['revenue'] > base['income_statement']['revenue']
    assert up['income_statement']['net_profit'] > base['income_statement']['net_profit']
    assert up['cash_flow']['cfo'] > base['cash_flow']['cfo']
    assert up['balance_sheet']['accounts_receivable'] > \
        base['balance_sheet']['accounts_receivable']
    assert higher['checks']['balance_sheet_balances'] is True
    assert higher['checks']['cash_flow_ties'] is True


def test_gross_margin_drives_profit(payload):
    same = _rerun({})
    base = same['scenarios']['base']['years'][0]
    better = _rerun({'gross_margin': {year: 0.30 for year in same['forecast_years']}})
    up = better['scenarios']['base']['years'][0]
    assert up['income_statement']['cogs'] < base['income_statement']['cogs']
    assert up['income_statement']['net_profit'] > base['income_statement']['net_profit']
    assert better['checks']['balance_sheet_balances'] is True


def test_capex_drives_cash_flow_and_assets(payload):
    base = payload['scenarios']['base']['years'][0]
    higher = _rerun({'capex_ratio': {2026: 0.05, 2027: 0.05, 2028: 0.05}})
    up = higher['scenarios']['base']['years'][0]
    assert -up['cash_flow']['capex'] > -base['cash_flow']['capex']
    assert up['cash_flow']['cfi'] < base['cash_flow']['cfi']
    assert up['balance_sheet']['other_assets'] > base['balance_sheet']['other_assets']
    assert up['balance_sheet']['cash_equivalents'] < base['balance_sheet']['cash_equivalents']
    assert higher['checks']['balance_sheet_balances'] is True
    assert higher['checks']['cash_flow_ties'] is True


# --------------------------------------------------------------------------- #
# 8. No undisclosed plug
# --------------------------------------------------------------------------- #

def test_any_balancing_plug_is_explicitly_disclosed():
    """A balancing line is allowed only when it is labelled as a model plug."""
    payload = model.run(COMPANY, DB, as_of='2026-12-03')
    anchor_year = payload.get('anchor_year') or {}
    balance = anchor_year.get('balance_estimate') or {}
    if balance.get('balancing_line'):
        assert balance['balancing_basis'] in ('EXPOSED_Q4_BALANCE_RESIDUAL', 'NONE')
        codes = {flag['code'] for flag in payload.get('quality_flags', [])}
        assert 'BALANCING_RESIDUAL' in codes, 'a plug must raise a quality warning'
    else:
        assert payload['checks']['balance_sheet_balances'] is True

def test_historical_forecast_and_assumptions_are_separated(payload):
    anchor_year = str((payload.get('anchor_year') or {}).get('fiscal_year', ''))
    for year, entry in payload['historical']['statements'].items():
        if str(year) == anchor_year:
            # The anchor year mixes disclosed year-to-date values with an estimate;
            # its provenance is reported in anchor_year.value_status instead.
            continue
        assert entry['fields'], 'historical values carry provenance'
    for scenario in payload['scenarios'].values():
        for year in scenario['years']:
            assert 'fields' not in year
            assert 'source_id' not in repr(year)
    assert payload['assumption_note']
    assert 'not market data' in payload['assumption_note']
    assert 'never written to the Verified Wiki' in payload['not_wiki_facts']
    assert payload['limitations']
    assert any('demonstration' in item.lower() for item in payload['limitations'])


def test_2023_original_disclosure_flagged_against_comparative(payload):
    report = payload['restatement']
    rows = {row['year']: row for row in report['rows']}
    differences = {item['field']: item for item in rows[2023]['differences']}
    # The 2024 report reclassified RMB 2.93bn from cost of sales to selling expenses.
    assert 'cogs' in differences and 'selling_expense' in differences
    # comparative minus original: cost of sales falls by 2.93bn, selling expenses
    # rise by the same amount (a reclassification, not a change in profit).
    assert differences['cogs']['difference'] == pytest.approx(-2_928_031, abs=1)
    assert differences['selling_expense']['difference'] == pytest.approx(2_928_031, abs=1)
    # The model keeps the original 2023 disclosure.
    original = payload['historical']['statements'][2023]['values']['cogs']
    assert original == pytest.approx(-273_481_373)
    assert rows[2024]['differences'] == []


# --------------------------------------------------------------------------- #
# 10. Scenarios and sensitivity
# --------------------------------------------------------------------------- #

def test_scenarios_are_distinct_and_ordered(payload):
    values = {name: payload['scenario_valuations'][name]['value_per_share_cny']
              for name in ('base', 'bull', 'bear')}
    assert values['bull'] > values['base'] > values['bear']
    revenue = {name: payload['scenarios'][name]['years'][-1]['income_statement']['revenue']
               for name in ('base', 'bull', 'bear')}
    assert revenue['bull'] > revenue['base'] > revenue['bear']
    for name, scenario in payload['scenarios'].items():
        assert scenario['checks']['balance_sheet_balances'] is True, name
        assert scenario['checks']['cash_flow_ties'] is True, name


def test_sensitivity_grid_is_complete(payload):
    grid = payload['sensitivity']
    assert len(grid['grid']) == len(grid['wacc_axis'])
    for row in grid['grid']:
        assert len(row) == len(grid['growth_axis'])
        for cell in row:
            assert cell['error'] is None
            assert cell['value_per_share_cny'] is not None
    centre = grid['grid'][len(grid['grid']) // 2]
    assert centre[0]['value_per_share_cny'] <= grid['grid'][0][0]['value_per_share_cny']


# --------------------------------------------------------------------------- #
# 11. Isolation
# --------------------------------------------------------------------------- #

def test_forecast_outputs_are_not_written_to_memory(payload):
    with store.conn() as db:
        wiki_before = db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0]
        facts_before = db.execute('SELECT COUNT(*) FROM memory_facts').fetchone()[0]
        runs_before = db.execute('SELECT COUNT(*) FROM runs').fetchone()[0]
    model.run(COMPANY, DB)
    with store.conn() as db:
        assert db.execute('SELECT COUNT(*) FROM wiki_entries').fetchone()[0] == wiki_before
        assert db.execute('SELECT COUNT(*) FROM memory_facts').fetchone()[0] == facts_before
        assert db.execute('SELECT COUNT(*) FROM runs').fetchone()[0] == runs_before


def test_agent_and_rag_modules_still_import_and_work():
    from src.agentic import hint_rag, memory, retrieval
    assert hasattr(retrieval, 'retrieve')
    assert hasattr(memory, 'fact_health')
    assert 'statuses' in hint_rag.rag_health(workspace_id='default')
    assert memory.fact_health(workspace_id='default')['facts_total'] >= 0


# --------------------------------------------------------------------------- #
# API
# --------------------------------------------------------------------------- #

def test_api_returns_model_with_checks(client):
    response = client.get('/api/model/000333')
    assert response.status_code == 200
    body = response.json()
    assert body['checks']['balance_sheet_balances'] is True
    assert body['checks']['cash_flow_ties'] is True
    assert body['checks']['cfo_reconciles_from_detail'] is True
    assert set(body['scenarios']) == {'base', 'bull', 'bear'}
    assert body['valuation']['value_per_share_cny'] is not None
    assert body['valuation']['tax_rates']
    assert body['cash_basis']['gap'] is not None


def test_api_recalculates_with_user_assumptions(client):
    base = client.get('/api/model/000333?as_of=2026-03-31').json()
    # A legal earlier PIT keeps 2026 inside the projection window; with today's
    # as-of the 2026 year is partly actual and a 2026 full-year driver is rejected.
    response = client.post('/api/model/000333', json={
        'as_of_date': '2026-03-31',
        'assumptions': {'revenue_growth': {'2026': 0.2, '2027': 0.2, '2028': 0.2}}})
    assert response.status_code == 200
    higher = response.json()
    assert higher['scenarios']['base']['years'][0]['drivers']['revenue_growth'] == 0.2
    assert higher['valuation']['enterprise_value'] > base['valuation']['enterprise_value']


def test_api_rejects_invalid_or_unknown_assumptions(client):
    assert client.post('/api/model/000333',
                       json={'assumptions': {'wacc': 0.95}}).status_code == 422
    assert client.post('/api/model/000333',
                       json={'assumptions': {'nope': 1}}).status_code == 422
    assert client.post('/api/model/000333',
                       json={'assumptions': {'revenue_growth': {'not-a-year': 0.1}}}).status_code == 422


def test_api_export_markdown_contains_sections(client):
    response = client.get('/api/model/000333/export?format=markdown')
    assert response.status_code == 200
    text = response.text
    for section in ('## Model checks', '## Cash basis', '## Liability classification',
                    '## Historical statements', '## Forecast', '## Valuation'):
        assert section in text
    assert 'Verified Wiki' in text


def test_model_routes_are_company_generic_and_keep_the_midea_alias(client):
    from app import app
    paths = {getattr(route, 'path', '') for route in app.routes}
    assert '/api/model/000333' in paths
    assert '/api/model/{company}' in paths
    assert '/api/model/{company}/ai-proposals' in paths
    # Legacy Midea aliases still resolve; Fixed Demo remains scoped to Midea.
    legacy = client.get('/api/model/000333?mode=fixed_demo')
    assert legacy.status_code == 200
    assert legacy.json()['company'] == '000333'
    assert legacy.json()['valuation']['value_per_share_cny'] == pytest.approx(111.1542)
    refused = client.get('/api/model/000651?mode=fixed_demo')
    assert refused.status_code == 422
    assert 'Fixed Demo' in refused.json()['detail']
