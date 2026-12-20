"""Freeze the 2025 forecast, then evaluate it against the later actual report.

Two strictly ordered stages:

1. ``freeze_forecast`` runs the fixed demo model (2023-2024 inputs, PIT 2025-03-30),
   stores an immutable snapshot with its hashes and refuses to run if a snapshot
   already exists with different content.
2. ``evaluate`` loads the frozen snapshot and *then* reads the 2025 annual report.
   The actual values never enter the forecast, the agent context or the wiki.
"""
from __future__ import annotations

import hashlib
import json
import pathlib

from . import modes, model, statements

SNAPSHOT_DIR = pathlib.Path('outputs') / 'snapshots'
#: Historical snapshot from the previous model version.  It is read-only history;
#: new runs write a versioned file and never overwrite this record.
LEGACY_SNAPSHOT = SNAPSHOT_DIR / 'midea_2025_forecast.json'


def snapshot_path(model_version: str | None = None) -> pathlib.Path:
    version = str(model_version or model.MODEL_VERSION)
    safe = ''.join(ch if ch.isalnum() or ch in ('-', '_', '.') else '_' for ch in version)
    return SNAPSHOT_DIR / f'midea_2025_forecast_{safe}.json'


#: Active snapshot for the current model version.
SNAPSHOT = snapshot_path()

EVAL_METRICS = ('revenue', 'gross_profit', 'gross_margin', 'net_profit', 'cfo',
                'capex', 'da', 'cash_end', 'fcff')
LABELS = {'revenue': 'Revenue', 'gross_profit': 'Gross profit',
          'gross_margin': 'Gross margin',
          'net_profit': 'Consolidated net profit',
          'cfo': 'Operating cash flow', 'capex': 'Capital expenditure',
          'da': 'Depreciation and amortisation',
          'cash_end': 'Cash and cash equivalents', 'fcff': 'FCFF'}


def _hash(payload: dict) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str)
                          .encode('utf-8')).hexdigest()


def _metric(values: dict, metric: str) -> float | None:
    if metric == 'gross_margin':
        revenue, cogs = values.get('revenue'), values.get('cogs')
        if not revenue or cogs is None:
            return None
        # Reported cost of sales is negative; forecast cost of sales is positive.
        return 1 - abs(cogs) / revenue
    if metric == 'gross_profit':
        revenue, cogs = values.get('revenue'), values.get('cogs')
        if revenue is None or cogs is None:
            return None
        return revenue - abs(cogs)
    return values.get(metric)


def _actual_fcff(actual_payload: dict, previous_payload: dict) -> float | None:
    """Actual FCFF from the 2025 report using 2024 opening balances at the PIT."""
    required = ('revenue', 'cogs', 'accounts_receivable', 'inventory',
                'accounts_payable', 'capex', 'da')
    current = actual_payload.get('values') or {}
    previous = previous_payload.get('values') or {}
    if any(current.get(field) is None for field in required) or \
            any(previous.get(field) is None for field in
                ('accounts_receivable', 'inventory', 'accounts_payable')):
        return None
    ratios = model.historical_ratios({2024: previous_payload, 2025: actual_payload})
    current_ratio = ratios.get(2025) or {}
    previous_ratio = ratios.get(2024) or {}
    ebit = current_ratio.get('ebit_core')
    tax_rate = current_ratio.get('tax_rate')
    op_other = current_ratio.get('operating_other_liab')
    prev_op_other = previous_ratio.get('operating_other_liab')
    if None in (ebit, tax_rate, op_other, prev_op_other):
        return None
    nopat = ebit * (1 - tax_rate)
    delta_ar = current['accounts_receivable'] - previous['accounts_receivable']
    delta_inv = current['inventory'] - previous['inventory']
    delta_ap = current['accounts_payable'] - previous['accounts_payable']
    delta_other = op_other - prev_op_other
    delta_nwc = delta_ar + delta_inv - delta_ap - delta_other
    capex = -current['capex']
    return nopat + current['da'] - capex - delta_nwc


def _actual_metrics(actual_payload: dict, previous_payload: dict) -> dict:
    values = actual_payload.get('values') or {}
    return {
        'revenue': _metric(values, 'revenue'),
        'gross_profit': _metric(values, 'gross_profit'),
        'gross_margin': _metric(values, 'gross_margin'),
        'net_profit': _metric(values, 'net_profit'),
        'cfo': _metric(values, 'cfo'),
        'capex': _metric(values, 'capex'),
        'da': _metric(values, 'da'),
        'cash_end': _metric(values, 'cash_end'),
        'fcff': _actual_fcff(actual_payload, previous_payload),
    }


def freeze_forecast(db_path, force: bool = False) -> dict:
    """Stage 1: generate and persist the 2025 forecast snapshot."""
    payload = model.run(modes.DEMO_COMPANY, db_path, mode=modes.MODE_FIXED_DEMO)
    year = next(item for item in payload['scenarios']['base']['years']
                if item['year'] == modes.DEMO_TARGET_YEAR)
    forecast = {
        'revenue': year['income_statement']['revenue'],
        'gross_profit': year['income_statement'].get('gross_profit'),
        'net_profit': year['income_statement']['net_profit'],
        'cfo': year['cash_flow']['cfo'],
        'capex': year['cash_flow']['capex'],
        'da': year['income_statement'].get('da') or year['cash_flow'].get('da'),
    }
    if forecast['gross_profit'] is None and year['income_statement'].get('cogs') is not None:
        forecast['gross_profit'] = (year['income_statement']['revenue']
                                    - abs(year['income_statement']['cogs']))
    balance = year['balance_sheet']
    forecast['cash_end'] = balance.get('cash_equivalents')
    forecast['gross_margin'] = year['income_statement'].get('gross_margin')
    if forecast['gross_margin'] is None:
        forecast['gross_margin'] = _metric(
            {'revenue': year['income_statement']['revenue'],
             'cogs': year['income_statement']['cogs']}, 'gross_margin')
    forecast['fcff'] = next((row.get('fcff') for row in
                             (payload.get('valuation') or {}).get('forecast') or []
                             if int(row.get('year')) == int(modes.DEMO_TARGET_YEAR)), None)
    history = payload['historical']['statements']
    inputs = [{'year': int(y), 'filing_id': (history[y].get('filing') or {}).get('filing_id'),
               'published_at': (history[y].get('filing') or {}).get('published_at')}
              for y in modes.DEMO_INPUT_YEARS]
    snapshot = {
        'mode': modes.MODE_FIXED_DEMO,
        'company': modes.DEMO_COMPANY,
        'target_year': modes.DEMO_TARGET_YEAR,
        'research_pit': modes.DEMO_PIT,
        'inputs': inputs,
        'forecast': forecast,
        'forecast_years': payload['forecast_years'],
        'assumptions': payload['assumptions'],
        'valuation': {key: payload['valuation'].get(key) for key in
                      ('wacc', 'terminal_growth', 'enterprise_value', 'equity_value',
                       'value_per_share_cny', 'cash_availability_ratio', 'net_debt',
                       'nci', 'nci_deducted', 'nci_source')},
        'checks': payload['checks'],
        'model_version': model.MODEL_VERSION,
    }
    snapshot['snapshot_hash'] = _hash({k: v for k, v in snapshot.items()
                                       if k != 'snapshot_hash'})
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    if SNAPSHOT.exists() and not force:
        existing = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
        if existing.get('snapshot_hash') != snapshot['snapshot_hash']:
            raise RuntimeError('A different forecast snapshot is already frozen; '
                               'refusing to overwrite a locked experiment')
    SNAPSHOT.write_text(json.dumps(snapshot, ensure_ascii=False, indent=1),
                        encoding='utf-8')
    return snapshot


def _load_snapshot() -> dict:
    if not SNAPSHOT.exists():
        raise RuntimeError('No frozen forecast snapshot exists; run freeze first')
    snapshot = json.loads(SNAPSHOT.read_text(encoding='utf-8'))
    expected = snapshot.get('snapshot_hash')
    actual = _hash({k: v for k, v in snapshot.items() if k != 'snapshot_hash'})
    if expected != actual:
        raise RuntimeError('The frozen snapshot was modified')
    return snapshot


def load_snapshot() -> dict:
    """Public, read-only accessor for the active frozen snapshot."""
    return _load_snapshot()


def evaluate(db_path) -> dict:
    """Stage 2: compare the frozen forecast with the later 2025 annual report."""
    snapshot = _load_snapshot()
    actual_payload = statements.load_year(modes.DEMO_COMPANY, modes.DEMO_TARGET_YEAR,
                                          db_path, None)
    if not actual_payload.get('filing'):
        raise RuntimeError('The 2025 annual report is not available for evaluation')
    if actual_payload['filing'].get('published_at', '') <= modes.DEMO_PIT:
        raise RuntimeError('The evaluation target must be published after the PIT')
    previous_payload = statements.load_year(modes.DEMO_COMPANY,
                                            modes.DEMO_TARGET_YEAR - 1, db_path,
                                            modes.DEMO_PIT)
    actual = _actual_metrics(actual_payload, previous_payload)
    rows = []
    for metric in EVAL_METRICS:
        forecast = snapshot['forecast'].get(metric)
        real = actual.get(metric)
        rows.append(_row(metric, forecast, real))
    baseline = _baseline_rows(db_path, actual)
    return {'snapshot': {k: snapshot[k] for k in
                         ('snapshot_hash', 'research_pit', 'target_year',
                          'model_version')},
            'inputs': snapshot['inputs'],
            'target': {'year': modes.DEMO_TARGET_YEAR,
                       'filing_id': actual_payload['filing'].get('filing_id'),
                       'published_at': actual_payload['filing'].get('published_at')},
            'rows': rows, 'baseline': baseline,
            'leakage': {'target_published_at': actual_payload['filing'].get('published_at'),
                        'pit': modes.DEMO_PIT,
                        'target_after_pit': True,
                        'result': 'PASS'}}


def _row(metric: str, forecast, actual) -> dict:
    label = LABELS[metric]
    if forecast is None or actual is None:
        return {'metric': metric, 'label': label, 'forecast': forecast,
                'actual': actual, 'signed_error': None, 'absolute_error': None,
                'ape': None, 'status': 'NOT_COMPARABLE'}
    signed = forecast - actual
    if metric == 'gross_margin':
        return {'metric': metric, 'label': label, 'forecast': forecast,
                'actual': actual, 'signed_error': signed * 100,
                'absolute_error': abs(signed) * 100,
                'ape': abs(signed) * 100, 'status': 'OK',
                'unit': 'percentage_points'}
    return {'metric': metric, 'label': label, 'forecast': forecast,
            'actual': actual, 'signed_error': signed, 'absolute_error': abs(signed),
            'ape': None if actual == 0 else abs(signed) / abs(actual),
            'status': 'OK', 'unit': 'CNY_thousand'}


def _baseline_rows(db_path, actual: dict) -> list[dict]:
    """Naive baseline: 2025 = 2024 actual, using only PIT-visible data."""
    previous = statements.load_year(modes.DEMO_COMPANY, 2024, db_path,
                                    modes.DEMO_PIT)
    rows = []
    for metric in ('revenue', 'net_profit', 'cfo', 'capex'):
        base = _metric(previous['values'], metric)
        real = actual.get(metric)
        if base is None or real is None:
            continue
        signed = base - real
        rows.append({'metric': metric, 'label': LABELS[metric], 'baseline': base,
                     'actual': real, 'signed_error': signed,
                     'absolute_error': abs(signed),
                     'ape': None if real == 0 else abs(signed) / abs(real)})
    return rows
