"""Write the formatted workbook from the JSON payload using openpyxl.

Run with the system interpreter that provides openpyxl; the payload itself was built
by the project virtual environment from the real filings and model.
"""
from __future__ import annotations

import argparse
import json
import pathlib

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAYLOAD = ROOT / '.ui-temp' / 'backtest_payload.json'
DEFAULT_OUT = ROOT / 'outputs' / 'AlphaResearch_Midea_Financial_Backtest.xlsx'

HEADER_FILL = PatternFill('solid', fgColor='1F3864')
HEADER_FONT = Font(color='FFFFFF', bold=True, size=10)
TITLE_FONT = Font(bold=True, size=14, color='1F3864')
FORECAST_FONT = Font(color='1F4E79')
ACTUAL_FONT = Font(color='375623')
WARN_FONT = Font(color='9C5700')
FAIL_FONT = Font(color='9C0006')
THIN = Side(style='thin', color='BFBFBF')
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
FORECAST_FILL = PatternFill('solid', fgColor='DDEBF7')
ACTUAL_FILL = PatternFill('solid', fgColor='E2EFDA')
WARN_FILL = PatternFill('solid', fgColor='FFF2CC')
FAIL_FILL = PatternFill('solid', fgColor='FCE4D6')


def write_sheet(wb, spec: dict) -> None:
    ws = wb.create_sheet(spec['name'])
    header = spec.get('header')
    row = 1
    if header:
        for index, value in enumerate(header, 1):
            cell = ws.cell(row=row, column=index, value=value)
            cell.fill = HEADER_FILL
            cell.font = HEADER_FONT
            cell.alignment = Alignment(horizontal='center', vertical='center',
                                       wrap_text=True)
            cell.border = BORDER
        data_start = 2
    else:
        data_start = 1
    for offset, values in enumerate(spec['rows']):
        for index, value in enumerate(values, 1):
            cell = ws.cell(row=data_start + offset, column=index, value=value)
            cell.border = BORDER
            cell.alignment = Alignment(vertical='top', wrap_text=False)
            if isinstance(value, float) and abs(value) >= 1 and index >= 5:
                cell.number_format = '#,##0.0'
            elif isinstance(value, float):
                cell.number_format = '0.0000'
    for index, width in enumerate(spec['widths'], 1):
        ws.column_dimensions[get_column_letter(index)].width = width
    if header and spec.get('freeze', True):
        ws.freeze_panes = ws.cell(row=2, column=1)
    if header and spec.get('filters', True) and ws.max_row > 1:
        ws.auto_filter.ref = f'A1:{get_column_letter(ws.max_column)}{ws.max_row}'
    # Status column colouring keeps actual, estimate and blocked rows readable.
    if header:
        for status_column in (2, 3, 11):
            if status_column > ws.max_column:
                continue
            for row_index in range(2, ws.max_row + 1):
                cell = ws.cell(row=row_index, column=status_column)
                text = str(cell.value or '')
                if text in ('PASS', 'OK', 'ACTUAL', 'AVAILABLE'):
                    cell.fill = ACTUAL_FILL
                elif 'FORECAST' in text or 'ESTIMATE' in text or 'DERIVED' in text:
                    cell.fill = FORECAST_FILL
                elif text in ('FAIL', 'NOT_COMPARABLE'):
                    cell.fill = FAIL_FILL
                elif text in ('NOT_TESTABLE', 'ATTENTION',
                              'PASS_WITH_STATED_LIMITATIONS', 'CONFIGURED'):
                    cell.fill = WARN_FILL
    if spec['name'] == 'README':
        ws['A1'].font = TITLE_FONT
        ws.column_dimensions['A'].width = 24
        ws.column_dimensions['B'].width = 110


def main() -> None:
    parser = argparse.ArgumentParser(description='Write a formatted workbook from a JSON payload.')
    parser.add_argument('--payload', type=pathlib.Path, default=PAYLOAD,
                        help='Payload JSON produced by build_backtest_payload.py or '
                             'build_demo_eval_payload.py')
    parser.add_argument('--out', type=pathlib.Path, default=None,
                        help='Optional output .xlsx path; otherwise payload["output"] '
                             'or the historical backtest default is used')
    args = parser.parse_args()
    payload = json.loads(args.payload.read_text(encoding='utf-8'))
    if args.out is not None:
        out = args.out
    elif payload.get('output'):
        out = ROOT / payload['output']
    else:
        out = DEFAULT_OUT
    wb = Workbook()
    wb.remove(wb.active)
    for spec in payload['sheets']:
        write_sheet(wb, spec)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    print('written', out, out.stat().st_size)
    print('sheets', wb.sheetnames)


if __name__ == '__main__':
    main()
