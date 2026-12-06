"""Independent financial recalculation for the acceptance export.

This script deliberately does NOT import src.finance.model or its formula helpers.
Inputs are read from the saved model/report exports and raw SQLite facts/chunks;
expected values are recomputed here with plain arithmetic.
"""
from __future__ import annotations

import json
import math
import pathlib
import sqlite3
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
ACC = ROOT / 'data' / 'acceptance'
EXPORTS = ACC / 'exports'
BASE = 'http://127.0.0.1:8020'
WS_UPLOAD = 'ac000000-0000-4000-8000-000000000002'
DB = ROOT / 'data' / 'processed' / 'research.db'


def api(path):
    request = urllib.request.Request(BASE + path)
    request.add_header('X-Workspace-ID', WS_UPLOAD)
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.loads(response.read())


def close(a, b, tolerance):
    return a is not None and b is not None and abs(float(a) - float(b)) <= tolerance


results = []


def check(name, actual, expected, tolerance, detail=''):
    ok = close(actual, expected, tolerance)
    results.append({'name': name, 'status': 'PASS' if ok else 'FAIL',
                    'actual': actual, 'expected': expected,
                    'difference': None if actual is None or expected is None
                    else float(actual) - float(expected),
                    'tolerance': tolerance, 'detail': detail})
    return ok


model = json.loads((EXPORTS / 'B_uploaded_formal_model.json').read_text(encoding='utf-8'))
run = api('/api/runs/ddabf85b777c43a09dd1a69e7e7403ab')
report = run.get('company_analysis') or {}
analysis = report.get('ratio_analysis') or {}
history = model['historical']['statements']

# 1. Raw core facts from the research database vs model historical values.
raw = sqlite3.connect(DB)
raw.row_factory = sqlite3.Row
raw_map = {'revenue': 'revenue', 'cost_of_sales': 'cogs',
           'operating_cash_flow': 'cfo', 'net_profit': 'net_profit',
           'total_assets': 'total_assets'}
for year, payload in history.items():
    values = payload['values']
    for raw_name, model_name in raw_map.items():
        row = raw.execute('''SELECT a.raw_value FROM facts a
                             JOIN filings f ON f.id=a.filing_id
                             WHERE f.company='000333'
                             AND a.year=? AND a.metric=? AND a.scope='consolidated'
                             ORDER BY a.id LIMIT 1''', (int(year), raw_name)).fetchone()
        if row:
            expected_raw = abs(float(row['raw_value'])) if model_name == 'cogs' \
                else float(row['raw_value'])
            actual_value = abs(float(values[model_name])) if model_name == 'cogs' \
                else values.get(model_name)
            check(f'raw_{year}_{model_name}', actual_value, expected_raw, 0.5,
                  'SQLite facts.raw_value vs model historical value (cogs sign convention)')

# 2. Balance sheet and cash roll-forward identities.
for year, payload in history.items():
    v = payload['values']
    if None not in (v.get('total_assets'), v.get('total_liabilities'), v.get('total_equity')):
        check(f'balance_{year}', v['total_assets'],
              v['total_liabilities'] + v['total_equity'], 0.5,
              'assets - (liabilities + equity)')
    if None not in (v.get('cash_begin'), v.get('cash_end'), v.get('cfo'),
                    v.get('cfi'), v.get('cff')):
        check(f'cash_roll_{year}', v['cash_end'],
              v['cash_begin'] + v['cfo'] + v['cfi'] + v['cff']
              + (v.get('fx_effect') or 0.0), 0.5,
              'cash_begin + CFO + CFI + CFF + FX = cash_end')

# 3. 2023 COGS original vs 2024 annual comparative restatement.
chunks = sqlite3.connect(DB)
chunks.row_factory = sqlite3.Row
for literal in ('273,481,373', '276,409,404'):
    row = chunks.execute("SELECT filing_id,page,text FROM chunks WHERE text LIKE ? LIMIT 1",
                         (f'%{literal}%',)).fetchone()
    results.append({'name': f'pdf_literal_{literal}',
                    'status': 'PASS' if row else 'FAIL',
                    'actual': f'{row["filing_id"]}:{row["page"]}' if row else None,
                    'expected': literal, 'tolerance': None, 'detail': 'real PDF chunk'})
restatements = {(item['metric'], item['fiscal_year']): item
                for item in (report.get('restatements') or [])}
cogs = restatements.get(('cogs', 2023))
check('restatement_cogs_original', cogs['original_value'] if cogs else None, -273481373, 0.5)
check('restatement_cogs_restated', cogs['restated_value'] if cogs else None, -276409404, 0.5)
check('restatement_cogs_difference', abs(cogs['difference']) if cogs else None, 2928031, 0.5)
selling = restatements.get(('selling_expense', 2023))
check('restatement_selling_offset', selling['difference'] if selling else None, 2928031, 0.5)

# 4. Independent ratio recomputation from model historical values.
analysis_periods = {p['year']: p['ratios'] for p in analysis.get('periods', [])}
for year in (2024, 2025):
    v = history[str(year)]['values']
    p = history[str(year - 1)]['values']
    avg_assets = (v['total_assets'] + p['total_assets']) / 2
    avg_equity_parent = (v['equity_parent'] + p['equity_parent']) / 2
    avg_ar = (v['accounts_receivable'] + p['accounts_receivable']) / 2
    avg_inv = (v['inventory'] + p['inventory']) / 2
    avg_ap = (v['accounts_payable'] + p['accounts_payable']) / 2
    expected = {
        'roa': v['net_profit'] / avg_assets,
        'roe': v['net_profit_parent'] / avg_equity_parent,
        'operating_margin': v['operating_profit'] / v['revenue'],
        'debt_ratio': v['total_liabilities'] / v['total_assets'],
        'current_ratio': v['current_assets'] / v['current_liabilities'],
        'quick_ratio': (v['current_assets'] - v['inventory']) / v['current_liabilities'],
        'receivable_turnover': v['revenue'] / avg_ar,
        'inventory_turnover': abs(v['cogs']) / avg_inv,
        'payable_turnover': abs(v['cogs']) / avg_ap,
    }
    expected['receivable_days'] = 365 / expected['receivable_turnover']
    expected['inventory_days'] = 365 / expected['inventory_turnover']
    expected['payable_days'] = 365 / expected['payable_turnover']
    expected['cash_conversion_cycle'] = (expected['receivable_days']
                                         + expected['inventory_days']
                                         - expected['payable_days'])
    expected['free_cash_flow'] = v['cfo'] - abs(v['capex'])
    expected['capex_to_revenue'] = abs(v['capex']) / v['revenue']
    for key, value in expected.items():
        actual = (analysis_periods.get(year, {}).get(key) or {}).get('value')
        check(f'ratio_{year}_{key}', actual, value, 1e-8, 'independent formula')

# 5. Independent DCF recomputation.
valuation = model['valuation']
assumptions = model['assumptions']
years = model['scenarios']['base']['years']
wacc = float(assumptions['wacc'])
g = float(assumptions['terminal_growth'])
rows = []
for index, year in enumerate(years, start=1):
    income, cash = year['income_statement'], year['cash_flow']
    nopat = income['ebit_core'] * (1 - income['tax_rate'])
    delta_nwc = -(cash['delta_ar'] + cash['delta_inventory'] + cash['delta_ap']
                  + cash['delta_operating_other_liabilities'])
    fcff = nopat + cash['da'] - (-cash['capex']) - delta_nwc
    pv = fcff / ((1 + wacc) ** index)
    rows.append({'year': year['year'], 'fcff': fcff, 'pv': pv})
final_fcff = rows[-1]['fcff']
terminal = final_fcff * (1 + g) / (wacc - g)
pv_terminal = terminal / ((1 + wacc) ** len(rows))
ev = sum(row['pv'] for row in rows) + pv_terminal
base = history[str(assumptions['base_year'])]['values']
cash = base['cash']
cce = base['cash_end']
gap = cash - cce
available_cash = cce + gap * float(assumptions['cash_availability_ratio'])
net_debt = base_debt = None
# Model's base-year debt is the sum of its disclosed debt fields.
debt_fields = ('short_term_debt', 'current_portion_lt_debt', 'long_term_debt',
               'bonds_payable', 'lease_liability')
base_debt = sum(base.get(f) or 0.0 for f in debt_fields)
net_debt = base_debt - available_cash
equity = ev - net_debt
per_share = equity * 1000.0 / float(assumptions['shares_outstanding'])
check('dcf_ev', ev, valuation['enterprise_value'], 1.0)
check('dcf_net_debt', net_debt, valuation['net_debt'], 1.0)
check('dcf_equity', equity, valuation['equity_value'], 1.0)
check('dcf_per_share', per_share, valuation['value_per_share_cny'], 0.01)
check('dcf_terminal_share', pv_terminal / ev, valuation['terminal_value_share'], 1e-6)
results.append({'name': 'dcf_wacc_gt_g', 'status': 'PASS' if wacc > g else 'FAIL',
                'actual': wacc, 'expected': f'> {g}', 'tolerance': None,
                'detail': 'WACC must exceed terminal growth'})
results.append({'name': 'dcf_finite', 'status': 'PASS'
                if all(math.isfinite(x) for x in (ev, equity, per_share)) else 'FAIL',
                'actual': [ev, equity, per_share], 'expected': 'finite',
                'tolerance': None, 'detail': 'no NaN/Inf'})

summary = {'checks': results,
           'passed': sum(1 for r in results if r['status'] == 'PASS'),
           'failed': sum(1 for r in results if r['status'] == 'FAIL'),
           'model': 'B_uploaded_formal_model.json',
           'run_id': 'ddabf85b777c43a09dd1a69e7e7403ab'}
(EXPORTS / 'independent_recalc.json').write_text(
    json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
print(json.dumps({'passed': summary['passed'], 'failed': summary['failed'],
                  'failures': [r for r in results if r['status'] == 'FAIL']},
                 ensure_ascii=False, indent=1))
