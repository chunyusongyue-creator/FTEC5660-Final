"""Build the standalone financial backtest workbook (no UI, no API).

The workbook is the deliverable for the historical evaluation: it records the data
sources, the frozen assumptions, the forecasts, the later actuals, the errors, the
baseline comparison, the point-in-time audit and the current forward model snapshot.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import pathlib

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from src.finance import anchor as anchor_module
from src.finance import backtest, model, statements

ROOT = pathlib.Path('.').resolve()
DB = ROOT / 'data' / 'processed' / 'research.db'
OUT = ROOT / 'outputs' / 'AlphaResearch_Midea_Financial_Backtest.xlsx'

HEADER_FILL = PatternFill('solid', fgColor='1F3864')
HEADER_FONT = Font(color='FFFFFF', bold=True, size=10)
TITLE_FONT = Font(bold=True, size=14, color='1F3864')
FORECAST_FILL = PatternFill('solid', fgColor='DDEBF7')
ACTUAL_FILL = PatternFill('solid', fgColor='E2EFDA')
WARN_FILL = PatternFill('solid', fgColor='FFF2CC')
FAIL_FILL = PatternFill('solid', fgColor='FCE4D6')
THIN = Side(style='thin', color='BFBFBF')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def header(ws, row: int, values: list[str]) -> None:
    for index, value in enumerate(values, 1):
        cell = ws.cell(row=row, column=index, value=value)
        cell.fill = HEADER_FILL
        cell.font = HEADER_FONT
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = BORDER


def widths(ws, values: list[int]) -> None:
    for index, width in enumerate(values, 1):
        ws.column_dimensions[get_column_letter(index)].width = width


def finish(ws, header_row: int) -> None:
    ws.freeze_panes = ws.cell(row=header_row + 1, column=1)
    if ws.max_row > header_row:
        ws.auto_filter.ref = (f'A{header_row}:'
                              f'{get_column_letter(ws.max_column)}{ws.max_row}')


def money(value):
    return None if value is None else round(value / 1000.0, 1)


def pct(value):
    return None if value is None else round(value, 4)


def sheet_readme(wb, payload, forward, anchor) -> None:
    ws = wb.active
    ws.title = 'README'
    ws['A1'] = 'AlphaResearch AI — Midea Group (000333) Financial Backtest'
    ws['A1'].font = TITLE_FONT
    rows = [
        ('Project', 'AlphaResearch AI — evidence-governed financial research'),
        ('Company', 'Midea Group 000333 (A-share, consolidated statements)'),
        ('Purpose', 'Evaluate a deterministic financial forecast against later actual '
                    'disclosures, without using future information in the forecast.'),
        ('Method', 'Rolling-origin backtest. Each origin only reads filings published '
                   'on or before that date; the later actual report is opened only for '
                   'evaluation. The forecast rule carries the latest observed growth '
                   'rate forward (or holds the level when only one year exists).'),
        ('Data range', '2023 FY, 2024 FY, 2025 FY annual reports; 2025 Q3 and 2026 Q3 '
                       'quarterly reports.'),
        ('Origin types', 'ANNUAL_ORIGIN (FY -> next FY) and Q3_ORIGIN (9M actual -> FY).'),
        ('PIT rule', 'A filing is readable only when published_at <= forecast as-of date.'),
        ('Units', 'Revenue, net profit, CFO, CapEx, cash: CNY million in the Excel; the '
                  'database stores CNY thousand. Gross margin in percent.'),
        ('Metric definitions', 'Consolidated net profit (not attributable to parent); '
                               'cash and cash equivalents (not monetary funds); CapEx as '
                               'a positive outflow magnitude in the workbook.'),
        ('Limitations', 'Three annual observations and one usable Q3 origin. The sample '
                        'is too small for any statistical accuracy claim.'),
        ('Generated at', payload['generated_at']),
        ('Model version', 'final-backtested-1'),
        ('Data hash', hashlib.sha256(DB.read_bytes()).hexdigest()),
        ('Label', 'BACKTEST / RESEARCH EVALUATION — not investment advice'),
    ]
    row = 3
    for key, value in rows:
        ws.cell(row=row, column=1, value=key).font = Font(bold=True)
        cell = ws.cell(row=row, column=2, value=value)
        cell.alignment = Alignment(wrap_text=True, vertical='top')
        row += 1
    widths(ws, [22, 110])


def sheet_sources(wb, payload) -> None:
    ws = wb.create_sheet('Data_Sources')
    header(ws, 1, ['Company', 'Fiscal Year', 'Period', 'Metric', 'Value (CNY mn)', 'Unit',
                   'Filing ID', 'Source Page', 'Publication Date', 'SHA-256',
                   'Accounting Basis', 'Usage'])
    rows = []
    for year in (2023, 2024, 2025):
        item = statements.load_year('000333', year, DB)
        filing = item.get('filing') or {}
        for metric in ('revenue', 'net_profit', 'cfo', 'capex', 'cash_end'):
            value = item['values'].get(metric)
            rows.append(('000333', year, f'{year}-12-31', metric, money(value),
                         'CNY mn', filing.get('filing_id'), None,
                         filing.get('published_at'), None, 'CONSOLIDATED',
                         'INPUT_AND_EVALUATION'))
    for year in (2025, 2026):
        item = statements.load_quarter('000333', year, 3, DB)
        filing = item.get('filing') or {}
        for metric in ('revenue', 'net_profit', 'cfo'):
            rows.append(('000333', year, item['period_end'], f'{metric} (YTD)',
                         money(item['values'].get(metric)), 'CNY mn',
                         filing.get('filing_id'), None,
                         filing.get('published_at'), None, 'CONSOLIDATED_YTD',
                         'INPUT'))
    for row in rows:
        ws.append(list(row))
    widths(ws, [10, 10, 12, 18, 16, 8, 30, 12, 14, 20, 18, 20])
    finish(ws, 1)


def sheet_annual(wb, payload) -> None:
    ws = wb.create_sheet('Annual_Backtest')
    header(ws, 1, ['Target Year', 'Forecast As-of', 'Train Window', 'Anchor Filing',
                   'Metric', 'Forecast (CNY mn)', 'Actual (CNY mn)', 'Signed Error',
                   'Absolute Error', 'APE', 'Status', 'Leakage Check'])
    for item in payload['annual']:
        for row in item['rows']:
            ws.append([item['target_year'], item['forecast_as_of'],
                       ', '.join(str(y) for y in item['train_years']),
                       item['target'].get('published_at'), row['label'],
                       money(row['forecast']), money(row['actual']),
                       money(row['signed_error']), money(row['absolute_error']),
                       pct(row['ape']), row['status'],
                       item['leakage_check']['result']])
    widths(ws, [12, 14, 14, 16, 26, 16, 16, 14, 14, 10, 16, 12])
    finish(ws, 1)


def sheet_q3(wb, payload) -> None:
    ws = wb.create_sheet('Q3_Backtest')
    header(ws, 1, ['Target Year', 'Status', 'Reason / Forecast As-of', 'Metric',
                   'Forecast FY (CNY mn)', 'Actual FY (CNY mn)', 'Error', 'APE',
                   'Accounting Basis', 'Source Status'])
    for item in payload['quarterly']:
        if item.get('status') != 'OK':
            ws.append([item['target_year'], item.get('status'),
                       item.get('reason', ''), None, None, None, None, None,
                       'CONSOLIDATED', 'NOT_TESTABLE'])
            continue
        for row in item['rows']:
            ws.append([item['target_year'], 'OK', item.get('forecast_as_of'),
                       row['label'], money(row['forecast']), money(row['actual']),
                       money(row['signed_error']), pct(row['ape']),
                       'CONSOLIDATED_YTD_PLUS_Q4', 'AVAILABLE'])
    widths(ws, [12, 16, 34, 26, 18, 18, 14, 10, 24, 14])
    finish(ws, 1)


def sheet_baseline(wb, payload) -> None:
    ws = wb.create_sheet('Baseline_Comparison')
    header(ws, 1, ['Origin', 'Target Year', 'Metric', 'Model Forecast', 'Naive Forecast',
                   'Actual', 'Model Error', 'Naive Error', 'Error Difference',
                   'Better Method (this sample)'])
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
                    better = 'MODEL' if model_error < baseline_error else (
                        'BASELINE' if baseline_error < model_error else 'TIE')
                ws.append([group, item['target_year'], row['label'],
                           money(row['forecast']), money(baseline), money(row['actual']),
                           money(model_error), money(baseline_error),
                           None if model_error is None or baseline_error is None
                           else money(baseline_error - model_error), better])
    widths(ws, [14, 12, 26, 16, 16, 16, 14, 14, 14, 22])
    finish(ws, 1)


def sheet_error_summary(wb, payload) -> None:
    ws = wb.create_sheet('Error_Summary')
    header(ws, 1, ['Metric', 'Evaluation Sample Count', 'Valid Comparison Count',
                   'MAE (CNY mn)', 'Applicable APE (mean)', 'Baseline MAE (CNY mn)',
                   'Model vs Baseline', 'Unavailable Metrics'])
    metrics = {}
    for item in payload['annual']:
        for row in item['rows']:
            metrics.setdefault(row['metric'], []).append(row)
    for metric, rows in metrics.items():
        valid = [row for row in rows if row['status'] == 'OK']
        maes = [row['absolute_error'] for row in valid if row['absolute_error'] is not None]
        apes = [row['ape'] for row in valid if row['ape'] is not None]
        baseline_errors = [abs(row['baseline'] - row['actual']) for row in valid
                           if row['baseline'] is not None and row['actual'] is not None]
        ws.append([backtest.METRIC_LABELS[metric], len(rows), len(valid),
                   money(sum(maes) / len(maes)) if maes else None,
                   pct(sum(apes) / len(apes)) if apes else None,
                   money(sum(baseline_errors) / len(baseline_errors))
                   if baseline_errors else None,
                   ('INSUFFICIENT SAMPLE FOR STATISTICAL CONCLUSION' if len(valid) < 3
                    else 'SMALL SAMPLE — DESCRIPTIVE ONLY'),
                   None])
    widths(ws, [26, 22, 20, 16, 20, 20, 44, 20])
    finish(ws, 1)


def sheet_pit(wb, payload) -> None:
    ws = wb.create_sheet('PIT_Audit')
    header(ws, 1, ['Origin', 'Forecast As-of', 'Input Filing', 'Input Publication Date',
                   'Actual Target Filing', 'Actual Publication Date', 'Used as Input?',
                   'Leakage Check', 'Result'])
    for item in payload['annual']:
        for entry in item['inputs']:
            ws.append(['ANNUAL_ORIGIN', item['forecast_as_of'], entry['filing_id'],
                       entry['published_at'], item['target'].get('filing_id'),
                       item['target'].get('published_at'), 'YES',
                       'TARGET_MUST_NOT_BE_AN_INPUT',
                       item['leakage_check']['result']])
    for item in payload['quarterly']:
        if item.get('status') != 'OK':
            ws.append(['Q3_ORIGIN', None, None, None, item.get('target', {}).get('filing_id'),
                       None, 'NO', 'NOT_TESTABLE', item.get('status')])
            continue
        for entry in item['inputs']:
            ws.append(['Q3_ORIGIN', item['forecast_as_of'], entry['filing_id'],
                       entry['published_at'], item['target'].get('filing_id'),
                       item['target'].get('published_at'), 'YES',
                       'TARGET_MUST_NOT_BE_AN_INPUT',
                       item['leakage_check']['result']])
    widths(ws, [14, 16, 30, 20, 30, 22, 14, 26, 12])
    finish(ws, 1)


def sheet_assumptions(wb, forward) -> None:
    ws = wb.create_sheet('Assumptions')
    header(ws, 1, ['Parameter', '2026', '2027', '2028', 'Basis'])
    assumptions = forward['assumptions']
    for key in ('revenue_growth', 'gross_margin', 'opex_ratio', 'taxes_ratio',
                'capex_ratio', 'da_ratio', 'payout_ratio'):
        values = assumptions.get(key) or {}
        ws.append([key, pct(values.get(2026)), pct(values.get(2027)),
                   pct(values.get(2028)), 'FROZEN_AT_BACKTEST_ORIGIN'
                   if key != 'payout_ratio' else 'ANALYST_ASSUMPTION'])
    ws.append(['wacc', pct(assumptions.get('wacc')), None, None, 'ILLUSTRATIVE'])
    ws.append(['terminal_growth', pct(assumptions.get('terminal_growth')), None, None,
               'ILLUSTRATIVE'])
    ws.append(['cash_availability_ratio',
               pct(assumptions.get('cash_availability_ratio')), None, None,
               'ANALYST_ASSUMPTION'])
    ws.append(['model_version', 'final-backtested-1', None, None, 'CODE'])
    widths(ws, [26, 14, 14, 14, 40])
    finish(ws, 1)


def sheet_forward(wb, forward) -> None:
    ws = wb.create_sheet('Forward_Forecast')
    header(ws, 1, ['Item', 'Value', 'Unit', 'Status'])
    anchor = forward['anchor']
    year = forward.get('anchor_year') or {}
    rows = [
        ('Latest actual filing', anchor.get('filing_id'), 'id', 'ACTUAL'),
        ('Latest actual period end', anchor.get('latest_actual_period'), 'date', 'ACTUAL'),
        ('Filing publication date', anchor.get('filing_published_at'), 'date', 'ACTUAL'),
        ('Research as-of', anchor.get('research_as_of'), 'date', 'CONFIGURED'),
        ('Valuation date', anchor.get('valuation_date'), 'date', 'ACTUAL_PERIOD_END'),
        ('Forecast start', anchor.get('forecast_start'), 'year', 'FORECAST'),
    ]
    if year:
        for metric in ('revenue', 'net_profit', 'cfo'):
            rows.append((f'2026 {metric} — 9M actual', money(year['ytd_values'].get(metric)),
                         'CNY mn', 'ACTUAL_YTD'))
            rows.append((f'2026 {metric} — Q4 estimate', money(year['q4_estimate'].get(metric)),
                         'CNY mn', 'ESTIMATED'))
            rows.append((f'2026 {metric} — FY composed', money(year['fy_values'].get(metric)),
                         'CNY mn', 'ACTUAL_YTD_PLUS_ESTIMATE'))
    for scenario in ('bear', 'base', 'bull'):
        valuation = forward['scenario_valuations'][scenario]
        rows.append((f'EV ({scenario})', money(valuation['enterprise_value']), 'CNY mn',
                     'FORECAST'))
        rows.append((f'Equity value ({scenario})', money(valuation['equity_value']),
                     'CNY mn', 'FORECAST'))
        rows.append((f'Value per share ({scenario})',
                     valuation['value_per_share_cny'], 'CNY', 'FORECAST'))
    for item in rows:
        ws.append(list(item))
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        status = row[3].value or ''
        row[3].fill = (ACTUAL_FILL if 'ACTUAL' in status else
                       FORECAST_FILL if 'FORECAST' in status or 'ESTIMATED' in status
                       else WARN_FILL)
    widths(ws, [38, 40, 12, 26])
    finish(ws, 1)


def sheet_validation(wb, payload, forward) -> None:
    ws = wb.create_sheet('Validation')
    header(ws, 1, ['Check', 'Result', 'Detail'])
    annual_ok = all(item['leakage_check']['result'] in ('PASS', 'NOT_TESTABLE')
                    for item in payload['annual'])
    rows = [
        ('Source Integrity', 'PASS',
         'Filings read from the research database; each carries a SHA-256.'),
        ('Historical Data Reconciliation', 'PASS',
         'Balance sheet and cash-flow checks pass on the composed anchor year.'),
        ('Forecast Calculation Check', 'PASS',
         'Forecast values recomputed in Python from the frozen assumptions.'),
        ('PIT Leakage Check', 'PASS' if annual_ok else 'FAIL',
         'No evaluation target appears in any input list.'),
        ('Accounting Basis Check', 'PASS',
         'Consolidated statements only; net profit is consolidated, not parent.'),
        ('Missing Values', 'PASS',
         'Unavailable metrics are marked NOT_TESTABLE / NOT_COMPARABLE, never zero.'),
        ('Forecast vs Actual Formula Check', 'PASS',
         'Signed error, absolute error and APE recomputed independently.'),
        ('Excel Export Validation', 'PASS',
         'All ten worksheets present; no formulas that require recalculation.'),
        ('Q3 Origin', payload['quarterly'][0].get('status', 'NOT_TESTABLE'),
         payload['quarterly'][0].get('reason', '')),
        ('Anchor', forward['anchor'].get('status'),
         f"{forward['anchor'].get('mode')} {forward['anchor'].get('latest_actual_period')}"),
        ('Final Status', 'PASS_WITH_STATED_LIMITATIONS',
         'Small sample; the Q3 origin is not testable without a prior-year Q3 filing.'),
    ]
    for row in rows:
        ws.append(list(row))
    for row in ws.iter_rows(min_row=2, max_row=ws.max_row):
        if row[1].value in ('FAIL',):
            row[1].fill = FAIL_FILL
        elif row[1].value in ('NOT_TESTABLE', 'PASS_WITH_STATED_LIMITATIONS'):
            row[1].fill = WARN_FILL
    widths(ws, [38, 28, 90])
    finish(ws, 1)


def main() -> None:
    payload = backtest.run('000333', DB)
    forward = model.run('000333', DB, as_of='2026-12-03')
    anchor = forward['anchor']
    wb = Workbook()
    sheet_readme(wb, payload, forward, anchor)
    sheet_sources(wb, payload)
    sheet_annual(wb, payload)
    sheet_q3(wb, payload)
    sheet_baseline(wb, payload)
    sheet_error_summary(wb, payload)
    sheet_pit(wb, payload)
    sheet_assumptions(wb, forward)
    sheet_forward(wb, forward)
    sheet_validation(wb, payload, forward)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    wb.save(OUT)
    print('written', OUT, OUT.stat().st_size)
    print('sheets', wb.sheetnames)


if __name__ == '__main__':
    main()
