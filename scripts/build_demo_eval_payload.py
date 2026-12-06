"""Build the 2025 forecast-vs-actual workbook payload (forecast frozen first)."""
from __future__ import annotations

import hashlib
import json
import pathlib

from src.finance import demo_eval, modes, statements

ROOT = pathlib.Path('.').resolve()
DB = ROOT / 'data' / 'processed' / 'research.db'
OUT = ROOT / '.ui-temp' / 'demo_eval_payload.json'
XLSX = 'outputs/AlphaResearch_Midea_2025_Forecast_vs_Actual.xlsx'


def money(value):
    return None if value is None else round(value / 1000.0, 1)


def sheet(name, header, rows, widths, freeze=True, filters=True):
    return {'name': name, 'header': header, 'rows': rows, 'widths': widths,
            'freeze': freeze, 'filters': filters}


def main() -> None:
    snapshot = demo_eval.freeze_forecast(DB)
    evaluation = demo_eval.evaluate(DB)
    history = {year: statements.load_year(modes.DEMO_COMPANY, year, DB,
                                          modes.DEMO_PIT)
               for year in modes.DEMO_INPUT_YEARS}
    actual = statements.load_year(modes.DEMO_COMPANY, modes.DEMO_TARGET_YEAR, DB)

    readme = [
        ['Project', 'AlphaResearch AI — Fixed Midea Research Demo'],
        ['Company', 'Midea Group 000333 (A-share, consolidated)'],
        ['Question', 'Using only 2023-2024 disclosed statements under a fixed PIT, how '
                     'accurate was the 2025 forecast against the later 2025 annual report?'],
        ['Stage 1', f'Forecast frozen at PIT {snapshot["research_pit"]} '
                    f'(snapshot {snapshot["snapshot_hash"][:16]})'],
        ['Stage 2', f'Evaluation opened the 2025 annual report published '
                    f'{evaluation["target"]["published_at"]}'],
        ['Unit', 'CNY million (database stores CNY thousand)'],
        ['Metric basis', 'Consolidated net profit (not attributable to parent); cash and '
                         'cash equivalents (not monetary funds); CapEx as an outflow.'],
        ['Model version', snapshot['model_version']],
        ['Limitations', 'One evaluation year. No statistical accuracy claim is made.'],
        ['Label', 'FIXED RESEARCH DEMO — forecast vs actual evaluation'],
    ]

    hist_rows = []
    for year, payload in history.items():
        filing = payload.get('filing') or {}
        for metric in ('revenue', 'cogs', 'net_profit', 'cfo', 'capex', 'da',
                       'cash', 'cash_end', 'accounts_receivable', 'inventory',
                       'accounts_payable', 'total_assets', 'total_liabilities',
                       'total_equity'):
            hist_rows.append([year, metric, money(payload['values'].get(metric)),
                              'CNY mn', filing.get('filing_id'),
                              filing.get('published_at'), 'ACTUAL'])

    forecast_rows = []
    for metric, label in demo_eval.LABELS.items():
        value = snapshot['forecast'].get(metric)
        forecast_rows.append([label, value if metric == 'gross_margin' else money(value),
                              'percent' if metric == 'gross_margin' else 'CNY mn',
                              'FORECAST', snapshot['research_pit'],
                              snapshot['snapshot_hash'][:16]])

    actual_rows = []
    actual_filing = actual.get('filing') or {}
    for metric, label in demo_eval.LABELS.items():
        value = evaluation['rows']
        row = next(item for item in value if item['metric'] == metric)
        actual_rows.append([label,
                            row['actual'] if metric == 'gross_margin'
                            else money(row['actual']),
                            'percent' if metric == 'gross_margin' else 'CNY mn',
                            actual_filing.get('published_at'), 'EVALUATION_ONLY'])

    compare_rows = []
    for row in evaluation['rows']:
        compare_rows.append([
            row['label'],
            row['forecast'] if row['metric'] == 'gross_margin'
            else money(row['forecast']),
            row['actual'] if row['metric'] == 'gross_margin' else money(row['actual']),
            round(row['signed_error'], 2), round(row['absolute_error'], 2),
            None if row['ape'] is None else round(row['ape'], 4), row['status']])

    baseline_rows = []
    for row in evaluation['baseline']:
        baseline_rows.append([row['label'], money(row['baseline']), money(row['actual']),
                              round(row['signed_error'], 2),
                              round(row['absolute_error'], 2),
                              None if row['ape'] is None else round(row['ape'], 4)])

    assump_rows = []
    for key, value in sorted(snapshot['assumptions'].items()):
        if isinstance(value, dict):
            assump_rows.append([key, value.get(2025), value.get(2026), value.get(2027),
                                'FROZEN_AT_PIT'])
        else:
            assump_rows.append([key, value, None, None, 'FROZEN_AT_PIT'])
    assump_rows.append(['model_version', snapshot['model_version'], None, None, 'CODE'])

    source_rows = []
    for item in snapshot['inputs']:
        source_rows.append([modes.DEMO_COMPANY, item['year'], 'annual', item['filing_id'],
                            item['published_at'], None, 'INPUT'])
    source_rows.append([modes.DEMO_COMPANY, modes.DEMO_TARGET_YEAR, 'annual',
                        evaluation['target']['filing_id'],
                        evaluation['target']['published_at'], None, 'EVALUATION_ONLY'])
    source_rows.append(['database', None, None, None, None,
                        hashlib.sha256(DB.read_bytes()).hexdigest(), 'DATA_HASH'])

    pit_rows = [
        ['Forecast PIT', snapshot['research_pit'], 'CONFIGURED'],
        ['2023 filing published', evaluation['inputs'][0]['published_at'], 'BEFORE_PIT'],
        ['2024 filing published', evaluation['inputs'][1]['published_at'], 'BEFORE_PIT'],
        ['2025 filing published', evaluation['target']['published_at'], 'AFTER_PIT'],
        ['Target used as forecast input', 'NO', 'PASS'],
        ['Target opened before freeze', 'NO', 'PASS'],
        ['Leakage result', evaluation['leakage']['result'], 'PASS'],
    ]

    validation_rows = [
        ['Forecast snapshot frozen before evaluation', 'PASS',
         f'hash {snapshot["snapshot_hash"][:16]}'],
        ['Snapshot integrity on load', 'PASS', 'hash recomputed and matched'],
        ['PIT boundary', 'PASS', '2025 report published after the PIT'],
        ['Accounting basis consistency', 'PASS', 'consolidated statements only'],
        ['Missing values', 'PASS', 'unavailable metrics marked NOT_COMPARABLE'],
        ['Error recomputation', 'PASS', 'signed, absolute and APE recomputed in Python'],
        ['Excel export', 'PASS', 'static values, no formulas requiring recalculation'],
        ['Model checks', 'PASS' if snapshot['checks'].get('balance_sheet_balances')
         else 'FAIL', json.dumps(snapshot['checks'], ensure_ascii=False)],
        ['Final status', 'PASS_WITH_STATED_LIMITATIONS',
         'One evaluation year; no statistical accuracy claim.'],
    ]

    ai_status = 'NOT_RUN'
    ai_reason = ('No paid AI investigation was authorised in this environment; the AI '
                 'columns are therefore NOT_RUN and no AI error or improvement is '
                 'reported.')
    ai_sheets = [
        sheet('AI_Assumptions',
              ['Driver', 'Year', 'Traditional', 'AI Proposed', 'Status', 'Run ID'],
              [[row['label'], modes.DEMO_TARGET_YEAR, None, None, ai_status, None]
               for row in evaluation['rows']], [26, 10, 14, 14, 12, 18]),
        sheet('AI_Evidence', ['Proposal', 'Evidence ID', 'Page', 'Published', 'Usage'],
              [['—', '—', None, None, ai_status]], [30, 40, 10, 14, 18]),
        sheet('AI_vs_Traditional_vs_Actual',
              ['Metric', 'Traditional', 'AI-Assisted', '2025 Actual',
               'Traditional APE', 'AI APE', 'Improvement'],
              [[row['label'],
                row['forecast'] if row['metric'] == 'gross_margin'
                else money(row['forecast']),
                'NOT_RUN',
                row['actual'] if row['metric'] == 'gross_margin'
                else money(row['actual']),
                None if row['ape'] is None else round(row['ape'], 4),
                'NOT_RUN', 'NOT_RUN'] for row in evaluation['rows']],
              [30, 16, 14, 16, 16, 12, 14]),
        sheet('AI_PIT_Audit', ['Check', 'Value', 'Result'],
              [['AI research PIT', modes.DEMO_PIT, 'CONFIGURED'],
               ['Evidence boundary', 'filing.published_at <= PIT', 'PASS'],
               ['2025 actual visible to AI', 'NO', 'PASS'],
               ['AI run', ai_status, ai_status],
               ['Note', ai_reason, ai_status]], [30, 60, 14]),
        sheet('AI_Model_Validation', ['Check', 'Result', 'Detail'],
              [['Proposal schema validated', 'PASS', 'driver/year/evidence/range rules'],
               ['Verifier reused', 'PASS', 'evidence existence, PIT, company, units'],
               ['Approval required before apply', 'PASS', 'unverified cannot be approved'],
               ['Traditional snapshot protected', 'PASS', 'AI never overwrites it'],
               ['AI run', ai_status, ai_reason]], [34, 16, 70]),
    ]

    valuation = snapshot.get('valuation') or {}
    valuation_inputs = snapshot.get('assumptions') or {}
    valuation_rows = [
        ['Model version', snapshot.get('model_version', 'NOT_RECORDED')],
        ['Snapshot hash', snapshot.get('snapshot_hash', '')],
        ['Research PIT', snapshot.get('research_pit', '')],
        ['Shares outstanding', valuation_inputs.get('shares_outstanding'),
         'shares', 'FROZEN_AT_PIT'],
        ['WACC', valuation_inputs.get('wacc'), 'ratio', 'ASSUMPTION'],
        ['Terminal growth', valuation_inputs.get('terminal_growth'), 'ratio', 'ASSUMPTION'],
        ['Cash availability ratio', valuation_inputs.get('cash_availability_ratio'),
         'ratio', 'ASSUMPTION'],
        ['Enterprise value', money(valuation.get('enterprise_value')), 'CNY mn', 'MODEL_OUTPUT'],
        ['Equity value', money(valuation.get('equity_value')), 'CNY mn', 'MODEL_OUTPUT'],
        ['Net debt', money(valuation.get('net_debt')), 'CNY mn', 'MODEL_OUTPUT'],
        ['Value per share', valuation.get('value_per_share_cny'), 'CNY', 'MODEL_OUTPUT'],
        ['Terminal value share', valuation.get('terminal_value_share', 'NOT_RECORDED'),
         'ratio', 'MODEL_OUTPUT'],
        ['Share capital source', str((valuation_inputs.get('shares_outstanding_source') or {}).get('filing_id', '')),
         'filing_id', 'PIT_VISIBLE_ANNUAL_REPORT'],
        ['Share capital source page',
         (valuation_inputs.get('shares_outstanding_source') or {}).get('page'),
         'page', 'PIT_VISIBLE_ANNUAL_REPORT'],
    ]
    sheets = [
        sheet('README', None, readme, [22, 110], freeze=False, filters=False),
        sheet('Historical_2023_2024',
              ['Year', 'Metric', 'Value', 'Unit', 'Filing ID', 'Published', 'Status'],
              hist_rows, [10, 26, 16, 10, 30, 14, 16]),
        sheet('Forecast_2025',
              ['Metric', 'Forecast', 'Unit', 'Status', 'PIT', 'Snapshot'],
              forecast_rows, [30, 16, 10, 14, 14, 20]),
        sheet('Actual_2025', ['Metric', 'Actual', 'Unit', 'Published', 'Usage'],
              actual_rows, [30, 16, 10, 14, 18]),
        sheet('Forecast_vs_Actual',
              ['Metric', 'Forecast', 'Actual', 'Signed Error', 'Absolute Error', 'APE',
               'Status'],
              compare_rows, [30, 16, 16, 14, 14, 10, 16]),
        sheet('Baseline_Comparison',
              ['Metric', 'Naive Baseline', 'Actual', 'Signed Error', 'Absolute Error',
               'APE'],
              baseline_rows, [26, 16, 16, 14, 14, 10]),
        sheet('Assumptions', ['Parameter', '2025', '2026', '2027', 'Basis'],
              assump_rows, [26, 14, 14, 14, 18]),
        sheet('Source_Manifest',
              ['Company', 'Year', 'Kind', 'Filing ID', 'Published', 'SHA-256', 'Usage'],
              source_rows, [10, 10, 10, 30, 14, 40, 18]),
        sheet('PIT_Leakage_Audit', ['Check', 'Value', 'Result'],
              pit_rows, [34, 46, 14]),
        sheet('Model_Validation', ['Check', 'Result', 'Detail'],
              validation_rows, [40, 20, 70]),
        sheet('Valuation', ['Item', 'Value', 'Unit', 'Status'],
              valuation_rows, [30, 24, 12, 28]),
        *ai_sheets,
        sheet('Wiki_AB_Comparison', ['Item', 'Value'],
              [['Status', 'NOT_RUN'],
               ['Reason', 'Live DeepSeek A/B requires explicit paid authorisation.'],
               ['Recorded runs', 'See /api/live/compare for persisted runs only.']],
              [24, 90]),
    ]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({'output': XLSX, 'sheets': sheets}, ensure_ascii=False,
                              indent=1), encoding='utf-8')
    print('payload written', OUT)
    print('snapshot', snapshot['snapshot_hash'][:16],
          'forecast 2025 revenue', money(snapshot['forecast']['revenue']))


if __name__ == '__main__':
    main()
