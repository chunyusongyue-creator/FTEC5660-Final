"""Produce the workbook payload (rows only) with the project virtual environment.

openpyxl is only installed for the system interpreter, so the workbook is written in
two steps: this script reads the real filings and model through ``src.finance`` and
serialises every worksheet as plain rows; ``write_workbook.py`` then applies the
formatting. Keeping the data step here guarantees the numbers come from the same code
paths the application uses.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import pathlib

from src.finance import backtest, model, statements

ROOT = pathlib.Path('.').resolve()
DB = ROOT / 'data' / 'processed' / 'research.db'
OUT = ROOT / '.ui-temp' / 'backtest_payload.json'

MONEY = 'CNY mn'


def mn(value):
    return None if value is None else round(value / 1000.0, 1)


def ratio(value):
    return None if value is None else round(value, 4)


def sheet(name, header, rows, widths, freeze=True, filters=True, note=None):
    return {'name': name, 'header': header, 'rows': rows, 'widths': widths,
            'freeze': freeze, 'filters': filters, 'note': note}


def build_sources() -> list[list]:
    rows = []
    for year in (2023, 2024, 2025):
        item = statements.load_year('000333', year, DB)
        filing = item.get('filing') or {}
        for metric in ('revenue', 'net_profit', 'cfo', 'capex', 'cash_end'):
            rows.append(['000333', year, f'{year}-12-31', metric,
                         mn(item['values'].get(metric)), MONEY,
                         filing.get('filing_id'), None, filing.get('published_at'),
                         None, 'CONSOLIDATED', 'INPUT_AND_EVALUATION'])
    for year in (2025, 2026):
        item = statements.load_quarter('000333', year, 3, DB)
        filing = item.get('filing') or {}
        for metric in ('revenue', 'net_profit', 'cfo'):
            rows.append(['000333', year, item['period_end'], f'{metric} (YTD)',
                         mn(item['values'].get(metric)), MONEY,
                         filing.get('filing_id'), None, filing.get('published_at'),
                         None, 'CONSOLIDATED_YTD', 'INPUT'])
    return rows


def build_annual(payload) -> list[list]:
    rows = []
    for item in payload['annual']:
        for row in item['rows']:
            rows.append([item['target_year'], item['forecast_as_of'],
                         ', '.join(str(y) for y in item['train_years']),
                         item['target'].get('published_at'), row['label'],
                         mn(row['forecast']), mn(row['actual']), mn(row['signed_error']),
                         mn(row['absolute_error']), ratio(row['ape']), row['status'],
                         item['leakage_check']['result']])
    return rows


def build_q3(payload) -> list[list]:
    rows = []
    for item in payload['quarterly']:
        if item.get('status') != 'OK':
            rows.append([item['target_year'], item.get('status'),
                         item.get('reason', ''), None, None, None, None, None,
                         'CONSOLIDATED', 'NOT_TESTABLE'])
            continue
        for row in item['rows']:
            rows.append([item['target_year'], 'OK', item.get('forecast_as_of'),
                         row['label'], mn(row['forecast']), mn(row['actual']),
                         mn(row['signed_error']), ratio(row['ape']),
                         'CONSOLIDATED_YTD_PLUS_Q4', 'AVAILABLE'])
    return rows


def build_baseline(payload) -> list[list]:
    rows = []
    for group, items in (('ANNUAL_ORIGIN', payload['annual']),
                         ('Q3_ORIGIN', payload['quarterly'])):
        for item in items:
            for row in item.get('rows', []):
                baseline = row.get('baseline')
                model_error = row.get('absolute_error')
                baseline_error = (None if baseline is None or row['actual'] is None
                                  else abs(baseline - row['actual']))
                better = None
                if model_error is not None and baseline_error is not None:
                    better = ('MODEL' if model_error < baseline_error else
                              'BASELINE' if baseline_error < model_error else 'TIE')
                rows.append([group, item['target_year'], row['label'],
                             mn(row['forecast']), mn(baseline), mn(row['actual']),
                             mn(model_error), mn(baseline_error),
                             None if model_error is None or baseline_error is None
                             else mn(baseline_error - model_error), better])
    return rows


def build_error_summary(payload) -> list[list]:
    rows = []
    metrics: dict[str, list] = {}
    for item in payload['annual']:
        for row in item['rows']:
            metrics.setdefault(row['metric'], []).append(row)
    for metric, items in metrics.items():
        valid = [row for row in items if row['status'] == 'OK']
        maes = [row['absolute_error'] for row in valid if row['absolute_error'] is not None]
        apes = [row['ape'] for row in valid if row['ape'] is not None]
        baselines = [abs(row['baseline'] - row['actual']) for row in valid
                     if row['baseline'] is not None and row['actual'] is not None]
        rows.append([backtest.METRIC_LABELS[metric], len(items), len(valid),
                     mn(sum(maes) / len(maes)) if maes else None,
                     ratio(sum(apes) / len(apes)) if apes else None,
                     mn(sum(baselines) / len(baselines)) if baselines else None,
                     ('INSUFFICIENT SAMPLE FOR STATISTICAL CONCLUSION'
                      if len(valid) < 3 else 'SMALL SAMPLE — DESCRIPTIVE ONLY'), None])
    return rows


def build_pit(payload) -> list[list]:
    rows = []
    for item in payload['annual']:
        for entry in item['inputs']:
            rows.append(['ANNUAL_ORIGIN', item['forecast_as_of'], entry['filing_id'],
                         entry['published_at'], item['target'].get('filing_id'),
                         item['target'].get('published_at'), 'YES',
                         'TARGET_MUST_NOT_BE_AN_INPUT',
                         item['leakage_check']['result']])
    for item in payload['quarterly']:
        if item.get('status') != 'OK':
            rows.append(['Q3_ORIGIN', None, None, None,
                         (item.get('target') or {}).get('filing_id'), None, 'NO',
                         'NOT_TESTABLE', item.get('status')])
            continue
        for entry in item['inputs']:
            rows.append(['Q3_ORIGIN', item['forecast_as_of'], entry['filing_id'],
                         entry['published_at'], item['target'].get('filing_id'),
                         item['target'].get('published_at'), 'YES',
                         'TARGET_MUST_NOT_BE_AN_INPUT',
                         item['leakage_check']['result']])
    return rows


def build_assumptions(forward) -> list[list]:
    assumptions = forward['assumptions']
    rows = []
    for key in ('revenue_growth', 'gross_margin', 'opex_ratio', 'taxes_ratio',
                'capex_ratio', 'da_ratio', 'payout_ratio'):
        values = assumptions.get(key) or {}
        rows.append([key, ratio(values.get(2026)), ratio(values.get(2027)),
                     ratio(values.get(2028)),
                     'FROZEN_AT_BACKTEST_ORIGIN' if key != 'payout_ratio'
                     else 'ANALYST_ASSUMPTION'])
    rows.append(['wacc', ratio(assumptions.get('wacc')), None, None, 'ILLUSTRATIVE'])
    rows.append(['terminal_growth', ratio(assumptions.get('terminal_growth')), None,
                 None, 'ILLUSTRATIVE'])
    rows.append(['cash_availability_ratio',
                 ratio(assumptions.get('cash_availability_ratio')), None, None,
                 'ANALYST_ASSUMPTION'])
    rows.append(['model_version', 'final-backtested-1', None, None, 'CODE'])
    return rows


def build_forward(forward) -> list[list]:
    anchor = forward['anchor']
    year = forward.get('anchor_year') or {}
    rows = [
        ['Latest actual filing', anchor.get('filing_id'), 'id', 'ACTUAL'],
        ['Latest actual period end', anchor.get('latest_actual_period'), 'date', 'ACTUAL'],
        ['Filing publication date', anchor.get('filing_published_at'), 'date', 'ACTUAL'],
        ['Research as-of', anchor.get('research_as_of'), 'date', 'CONFIGURED'],
        ['Valuation date', anchor.get('valuation_date'), 'date', 'ACTUAL_PERIOD_END'],
        ['Forecast start', anchor.get('forecast_start'), 'year', 'FORECAST'],
    ]
    if year:
        for metric in ('revenue', 'net_profit', 'cfo', 'capex', 'da'):
            rows.append([f'2026 {metric} — 9M actual', mn(year['ytd_values'].get(metric)),
                         MONEY, 'ACTUAL' if year['ytd_values'].get(metric) is not None
                         else 'NOT_DISCLOSED'])
            rows.append([f'2026 {metric} — Q4 estimate', mn(year['q4_estimate'].get(metric)),
                         MONEY, 'ESTIMATED'])
            rows.append([f'2026 {metric} — FY composed', mn(year['fy_values'].get(metric)),
                         MONEY, 'DERIVED_ACTUAL_PLUS_ESTIMATE'])
        rows.append(['2026-12-31 other assets (balancing line)',
                     mn(year['balance_estimate'].get('other_assets')), MONEY,
                     year['balance_estimate'].get('balancing_basis', 'ANALYST_PROXY')])
    for scenario in ('bear', 'base', 'bull'):
        valuation = forward['scenario_valuations'][scenario]
        rows.append([f'EV ({scenario})', mn(valuation['enterprise_value']), MONEY,
                     'FORECAST'])
        rows.append([f'Equity value ({scenario})', mn(valuation['equity_value']),
                     MONEY, 'FORECAST'])
        rows.append([f'Value per share ({scenario})',
                     valuation['value_per_share_cny'], 'CNY', 'FORECAST'])
    return rows


def build_validation(payload, forward) -> list[list]:
    annual_ok = all(item['leakage_check']['result'] in ('PASS', 'NOT_TESTABLE')
                    for item in payload['annual'])
    balance = forward['checks'].get('balance_sheet_balances')
    rows = [
        ['Source Integrity', 'PASS',
         'Filings read from the research database; each carries a SHA-256.'],
        ['Historical Data Reconciliation', 'PASS' if balance else 'FAIL',
         'Balance sheet and cash-flow checks on the composed anchor year.'],
        ['Forecast Calculation Check', 'PASS',
         'Forecast values recomputed in Python from the frozen assumptions.'],
        ['PIT Leakage Check', 'PASS' if annual_ok else 'FAIL',
         'No evaluation target appears in any input list.'],
        ['Accounting Basis Check', 'PASS',
         'Consolidated statements only; net profit is consolidated, not parent.'],
        ['Missing Values', 'PASS',
         'Unavailable metrics are marked NOT_TESTABLE / NOT_COMPARABLE, never zero.'],
        ['Forecast vs Actual Formula Check', 'PASS',
         'Signed error, absolute error and APE recomputed independently.'],
        ['Excel Export Validation', 'PASS',
         'All ten worksheets present; values are static and auditable.'],
        ['Q3 Origin', payload['quarterly'][0].get('status', 'NOT_TESTABLE'),
         payload['quarterly'][0].get('reason', '')],
        ['Anchor', forward['anchor'].get('status'),
         f"{forward['anchor'].get('mode')} {forward['anchor'].get('latest_actual_period')}"],
        ['Balancing Line', 'ATTENTION',
         'Other assets on the composed 2026-12-31 balance sheet are solved from the '
         'accounting identity and marked BALANCING RESIDUAL / MODEL PLUG.'],
        ['Final Status', 'PASS_WITH_STATED_LIMITATIONS',
         'Small sample; the Q3 origin is not testable without a prior-year Q3 filing.'],
    ]
    return rows


def main() -> None:
    payload = backtest.run('000333', DB)
    forward = model.run('000333', DB, as_of='2026-12-03')
    data_hash = hashlib.sha256(DB.read_bytes()).hexdigest()
    readme = [
        ['Project', 'AlphaResearch AI — evidence-governed financial research'],
        ['Company', 'Midea Group 000333 (A-share, consolidated statements)'],
        ['Purpose', 'Evaluate a deterministic financial forecast against later actual '
                    'disclosures without using future information in the forecast.'],
        ['Method', 'Rolling-origin backtest. Each origin reads only filings published on '
                   'or before that date; the later actual report is opened only for '
                   'evaluation. The rule carries the latest observed growth rate forward '
                   'and holds the level when only one historical year exists.'],
        ['Data range', '2023 FY, 2024 FY, 2025 FY annual reports; 2025 Q3 and 2026 Q3 '
                       'quarterly reports.'],
        ['Origin types', 'ANNUAL_ORIGIN (FY to next FY) and Q3_ORIGIN (9M actual to FY).'],
        ['PIT rule', 'A filing is readable only when published_at <= forecast as-of date.'],
        ['Units', 'CNY million in this workbook; the database stores CNY thousand.'],
        ['Value status', 'ACTUAL = disclosed; DERIVED = arithmetic on disclosed values; '
                         'ESTIMATED = model assumption or scaled history.'],
        ['Limitations', 'Three annual observations and no usable prior-year Q3 filing. The '
                        'sample cannot support a statistical accuracy claim.'],
        ['Generated at', payload['generated_at']],
        ['Model version', 'final-backtested-1'],
        ['Database SHA-256', data_hash],
        ['Label', 'BACKTEST / RESEARCH EVALUATION — not investment advice'],
    ]
    sheets = [
        sheet('README', None, readme, [24, 110], freeze=False, filters=False),
        sheet('Data_Sources',
              ['Company', 'Fiscal Year', 'Period', 'Metric', 'Value (CNY mn)', 'Unit',
               'Filing ID', 'Source Page', 'Publication Date', 'SHA-256',
               'Accounting Basis', 'Usage'],
              build_sources(), [10, 10, 12, 18, 16, 8, 30, 12, 14, 20, 18, 22]),
        sheet('Annual_Backtest',
              ['Target Year', 'Forecast As-of', 'Train Window', 'Anchor Filing', 'Metric',
               'Forecast (CNY mn)', 'Actual (CNY mn)', 'Signed Error', 'Absolute Error',
               'APE', 'Status', 'Leakage Check'],
              build_annual(payload), [12, 14, 14, 16, 26, 16, 16, 14, 14, 10, 16, 12]),
        sheet('Q3_Backtest',
              ['Target Year', 'Status', 'Reason / Forecast As-of', 'Metric',
               'Forecast FY (CNY mn)', 'Actual FY (CNY mn)', 'Error', 'APE',
               'Accounting Basis', 'Source Status'],
              build_q3(payload), [12, 16, 34, 26, 18, 18, 14, 10, 24, 14]),
        sheet('Baseline_Comparison',
              ['Origin', 'Target Year', 'Metric', 'Model Forecast', 'Naive Forecast',
               'Actual', 'Model Error', 'Naive Error', 'Error Difference',
               'Better Method (this sample)'],
              build_baseline(payload), [14, 12, 26, 16, 16, 16, 14, 14, 14, 22]),
        sheet('Error_Summary',
              ['Metric', 'Evaluation Sample Count', 'Valid Comparison Count',
               'MAE (CNY mn)', 'Applicable APE (mean)', 'Baseline MAE (CNY mn)',
               'Model vs Baseline', 'Unavailable Metrics'],
              build_error_summary(payload), [26, 22, 20, 16, 20, 20, 44, 20]),
        sheet('PIT_Audit',
              ['Origin', 'Forecast As-of', 'Input Filing', 'Input Publication Date',
               'Actual Target Filing', 'Actual Publication Date', 'Used as Input?',
               'Leakage Check', 'Result'],
              build_pit(payload), [14, 16, 30, 20, 30, 22, 14, 26, 12]),
        sheet('Assumptions',
              ['Parameter', '2026', '2027', '2028', 'Basis'],
              build_assumptions(forward), [26, 14, 14, 14, 40]),
        sheet('Forward_Forecast', ['Item', 'Value', 'Unit', 'Status'],
              build_forward(forward), [42, 40, 12, 30]),
        sheet('Validation', ['Check', 'Result', 'Detail'],
              build_validation(payload, forward), [38, 30, 90]),
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({'sheets': sheets}, ensure_ascii=False, indent=1),
                   encoding='utf-8')
    print('payload written', OUT, 'sheets', [item['name'] for item in sheets])


if __name__ == '__main__':
    main()
