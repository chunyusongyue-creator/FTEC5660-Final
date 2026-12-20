"""Dynamic forecast anchor: the latest usable filing under point-in-time rules.

The anchor decides where actual data stops and where the forecast starts. It is
derived from the filings themselves (publication date, fiscal period, kind, data
completeness), never from a hard-coded year:

* latest annual  -> forecast starts the following fiscal year
* latest Q1/Q2/Q3 -> the remaining quarters are estimated, the fiscal year is
  composed as ``YTD actual + estimate``, and the next fiscal year is forecast

A filing is only usable when its consolidated statements actually yield the core
fields the model needs; otherwise the caller must fall back to the previous period
and report the gap instead of guessing.
"""
from __future__ import annotations

import datetime

from . import modes
from . import statements

CORE_FIELDS = ('revenue', 'cogs', 'net_profit', 'total_assets', 'total_liabilities',
               'total_equity', 'cash', 'accounts_receivable', 'inventory',
               'accounts_payable', 'cfo')

KIND_ORDER = {'q3': 3, 'q2': 2, 'q1': 1, 'annual': 4}


def _period_end(kind: str, year: int) -> str:
    if kind == 'annual':
        return f'{year}-12-31'
    quarter = KIND_ORDER.get(kind, 0)
    month = 3 * quarter
    day = 31 if quarter in (1, 4) else 30
    return f'{year}-{month:02d}-{day:02d}'


def _available(company: str, as_of: str, db_path) -> list[dict]:
    import sqlite3
    from pathlib import Path
    source = sqlite3.connect('file:' + str(Path(db_path).resolve()) + '?mode=ro', uri=True)
    source.row_factory = sqlite3.Row
    try:
        rows = source.execute(
            "SELECT id,company,year,kind,published_at,sha256,path FROM filings "
            "WHERE company=? AND published_at<=? AND kind IN ('annual','q1','q2','q3')",
            (company, as_of)).fetchall()
    finally:
        source.close()
    filings = []
    for row in rows:
        item = dict(row)
        item['period_end'] = _period_end(item['kind'], int(item['year']))
        filings.append(item)
    filings.sort(key=lambda item: (item['period_end'], item['published_at']))
    return filings


def resolve(company: str, as_of: str, db_path,
            mode: str = modes.MODE_UPLOADED) -> dict:
    """Return the latest usable anchor and why it was chosen.

    In fixed-demo mode the anchor is pinned to the 2024 annual report at the demo
    PIT: the 2025 annual report is evaluation-only and is never offered here, even
    though it already exists in the database.
    """
    if modes.is_fixed_demo(mode):
        as_of = modes.DEMO_PIT
        company = modes.DEMO_COMPANY
    filings = _available(company, as_of, db_path)
    if not filings:
        return {'status': 'NO_DISCLOSURE', 'usable': False,
                'reason': 'No filing was published on or before the as-of date',
                'as_of_date': as_of, 'candidates': []}
    candidates = []
    for item in reversed(filings):
        payload = statements.load_quarter(company, int(item['year']),
                                          KIND_ORDER[item['kind']], db_path, as_of) \
            if item['kind'] != 'annual' else \
            statements.load_year(company, int(item['year']), db_path, as_of)
        present = [field for field in CORE_FIELDS
                   if payload['values'].get(field) is not None]
        missing_core = [field for field in CORE_FIELDS if field not in present]
        candidates.append({'filing_id': item['id'], 'kind': item['kind'],
                           'fiscal_year': int(item['year']),
                           'period_end': item['period_end'],
                           'published_at': item['published_at'],
                           'missing_core': missing_core,
                           'usable': not missing_core})
        if not missing_core:
            return {'status': 'OK', 'usable': True,
                    'filing_id': item['id'], 'kind': item['kind'],
                    'fiscal_year': int(item['year']),
                    'quarter': KIND_ORDER.get(item['kind']),
                    'period_end': item['period_end'],
                    'published_at': item['published_at'],
                    'sha256': item.get('sha256'),
                    'as_of_date': as_of,
                    'remaining_quarters': (4 - KIND_ORDER[item['kind']])
                    if item['kind'] != 'annual' else 0,
                    'mode': 'ANNUAL' if item['kind'] == 'annual' else 'QUARTERLY',
                    'candidates': candidates}
    return {'status': 'INSUFFICIENT', 'usable': False,
            'reason': 'The latest filings are missing core consolidated fields',
            'as_of_date': as_of, 'candidates': candidates}


def fiscal_year_state(anchor: dict, as_of: str) -> dict:
    """Label the anchor year as actual, partial or fully estimated."""
    if anchor.get('kind') == 'annual':
        return {'year': anchor['fiscal_year'], 'status': 'ACTUAL',
                'ytd_months': 12, 'remaining_months': 0}
    quarter = int(anchor.get('quarter') or 0)
    return {'year': anchor['fiscal_year'], 'status': 'ACTUAL_YTD',
            'ytd_months': quarter * 3, 'remaining_months': 12 - quarter * 3}


def valuation_date(anchor: dict) -> str:
    """The model values the business at the last actual balance-sheet date."""
    return anchor.get('period_end') or ''


def timeline(anchor: dict, forecast_years) -> list[dict]:
    rows = []
    for item in anchor.get('candidates') or []:
        rows.append({'period_end': item['period_end'], 'kind': item['kind'],
                     'filed': item['published_at'], 'usable': item['usable']})
    return rows
