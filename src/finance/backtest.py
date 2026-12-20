"""Rolling-origin historical backtests and the Excel evaluation workbook.

The backtest is strictly point-in-time: for each origin only filings published on or
before that date may be read to calibrate the forecast. The later actual report is
opened only after the forecast is frozen, and the audit sheet records both dates so a
reviewer can verify there is no leakage.

Nothing here writes to the research database, the wiki or the agent runtime.
"""
from __future__ import annotations

import datetime
import json
import pathlib
from typing import Iterable

from . import statements

METRICS = ('revenue', 'net_profit', 'cfo', 'capex', 'cash_end', 'gross_margin')
METRIC_LABELS = {'revenue': 'Revenue', 'net_profit': 'Consolidated net profit',
                 'cfo': 'Operating cash flow', 'capex': 'Capital expenditure',
                 'cash_end': 'Cash and cash equivalents', 'gross_margin': 'Gross margin'}


def _filing_for(company: str, year: int, db_path, as_of: str | None = None,
                kind: str = 'annual') -> dict | None:
    return statements._filing(company, year, db_path, as_of, kind)


def _published(company: str, year: int, db_path, kind: str = 'annual') -> str | None:
    filing = _filing_for(company, year, db_path, None, kind)
    return filing['published_at'] if filing else None


def _value(payload: dict, metric: str) -> float | None:
    if metric == 'gross_margin':
        revenue = payload['values'].get('revenue')
        cogs = payload['values'].get('cogs')
        if not revenue or cogs is None:
            return None
        return 1 - (-cogs / revenue)
    return payload['values'].get(metric)


def _origin_for(target_year: int, db_path, company: str) -> tuple[str, list[int]]:
    """The first day after the target year's previous report was published."""
    previous = _published(company, target_year - 1, db_path)
    # Every fiscal year strictly before the target is legitimate training input.
    years = list(range(2023, target_year))
    return (previous or f'{target_year - 1}-12-31'), years


def _forecast_metric(history: list[dict], metric: str, method: str) -> float | None:
    """Deterministic forecast from the frozen history only."""
    values = [_value(item, metric) for item in history]
    if not values or values[-1] is None:
        return None
    if method == 'naive':
        return values[-1]
    # Simple rule: carry the latest observed growth rate forward when two periods
    # are available, otherwise hold the level flat. No parameter is fitted on the
    # evaluation period.
    if metric == 'gross_margin':
        return values[-1]
    if len(values) >= 2 and values[-2] not in (None, 0):
        growth = values[-1] / values[-2] - 1
        growth = max(min(growth, 0.35), -0.35)
        return values[-1] * (1 + growth)
    return values[-1]


def annual_backtest(company: str, target_year: int, db_path) -> dict:
    """Forecast a fiscal year from the reports available before it was published."""
    origin, train_years = _origin_for(target_year, db_path, company)
    history = [statements.load_year(company, year, db_path, origin) for year in train_years]
    history = [item for item in history if item['values']]
    train_years = [year for year, item in zip(train_years, history)] if False else \
        [year for year in train_years
         if statements.load_year(company, year, db_path, origin)['values']]
    actual_payload = statements.load_year(company, target_year, db_path, None)
    actual_filing = actual_payload.get('filing') or {}
    rows = []
    for metric in METRICS:
        actual = _value(actual_payload, metric)
        model_value = _forecast_metric(history, metric, 'model')
        naive_value = _forecast_metric(history, metric, 'naive')
        rows.append(_row(metric, model_value, naive_value, actual))
    return {
        'origin_type': 'ANNUAL_ORIGIN', 'target_year': target_year,
        'forecast_as_of': origin, 'train_years': train_years,
        'history_count': len(history),
        'method': 'SIMPLE_RULE_CARRY_LATEST_GROWTH' if len(history) >= 2
                  else 'SIMPLE_RULE_HOLD_LEVEL',
        'evaluable': len(history) >= 2,
        'rows': rows,
        'inputs': [{'year': year, 'filing_id': item['filing'].get('filing_id'),
                    'published_at': item['filing'].get('published_at'),
                    'kind': item['filing'].get('kind')}
                   for year, item in zip(train_years, history)],
        'target': {'year': target_year, 'filing_id': actual_filing.get('filing_id'),
                   'published_at': actual_filing.get('published_at'),
                   'kind': actual_filing.get('kind')},
        'leakage_check': _leakage(history, actual_filing),
    }


def _row(metric: str, forecast, baseline, actual) -> dict:
    label = METRIC_LABELS[metric]
    if forecast is None or actual is None:
        status = 'NOT_TESTABLE'
        if actual is None:
            status = 'NOT_COMPARABLE'
        return {'metric': metric, 'label': label, 'forecast': forecast,
                'baseline': baseline, 'actual': actual, 'signed_error': None,
                'absolute_error': None, 'ape': None, 'status': status}
    signed = forecast - actual
    absolute = abs(signed)
    if metric == 'gross_margin':
        # Percentage points are the meaningful unit for a ratio.
        signed_pp = signed * 100
        ape = None if actual == 0 else abs(signed_pp)
        return {'metric': metric, 'label': label, 'forecast': forecast,
                'baseline': baseline, 'actual': actual, 'signed_error': signed_pp,
                'absolute_error': abs(signed_pp), 'ape': ape,
                'status': 'OK', 'unit': 'percentage_points'}
    ape = None if actual == 0 else absolute / abs(actual)
    return {'metric': metric, 'label': label, 'forecast': forecast,
            'baseline': baseline, 'actual': actual, 'signed_error': signed,
            'absolute_error': absolute, 'ape': ape, 'status': 'OK', 'unit': 'CNY_thousand'}


def _leakage(history: list[dict], actual_filing: dict) -> dict:
    used = {item['filing'].get('filing_id') for item in history}
    target = actual_filing.get('filing_id')
    if not target:
        return {'target_filing_used_as_input': None, 'result': 'NOT_TESTABLE'}
    return {'target_filing_used_as_input': target in used,
            'result': 'FAIL' if target in used else 'PASS'}


def q3_backtest(company: str, target_year: int, db_path) -> dict:
    """Q3-origin backtest: forecast Q4 from the Q3 report, compare with the annual."""
    origin = _published(company, target_year, db_path, 'q3')
    if not origin:
        return {'origin_type': 'Q3_ORIGIN', 'target_year': target_year,
                'status': 'NOT_TESTABLE',
                'reason': 'No Q3 filing is available for this year', 'rows': []}
    ytd = statements.load_quarter(company, target_year, 3, db_path, origin)
    previous_ytd = statements.load_quarter(company, target_year - 1, 3, db_path, None)
    previous_fy = statements.load_year(company, target_year - 1, db_path, None)
    actual_fy = statements.load_year(company, target_year, db_path, None)
    if not previous_ytd['values'].get('revenue') or not previous_fy['values'].get('revenue'):
        return {'origin_type': 'Q3_ORIGIN', 'target_year': target_year,
                'status': 'NOT_TESTABLE',
                'reason': 'The previous year Q3 or FY filing is unavailable', 'rows': []}
    rows = []
    for metric in METRICS:
        ytd_value = _value(ytd, metric)
        prev_ytd_value = _value(previous_ytd, metric)
        prev_fy_value = _value(previous_fy, metric)
        actual = _value(actual_fy, metric)
        if metric == 'gross_margin':
            q4 = _forecast_metric([previous_fy, ytd], metric, 'model')
            forecast_fy = q4
        elif None in (ytd_value, prev_ytd_value, prev_fy_value):
            rows.append(_row(metric, None, None, actual))
            continue
        else:
            prev_q4 = prev_fy_value - prev_ytd_value
            ratio = (ytd_value / prev_ytd_value) if prev_ytd_value else 1.0
            q4 = prev_q4 * ratio
            forecast_fy = ytd_value + q4
        rows.append(_row(metric, forecast_fy, None, actual))
    return {'origin_type': 'Q3_ORIGIN', 'target_year': target_year,
            'status': 'OK', 'forecast_as_of': origin,
            'ytd_period_end': ytd['period_end'],
            'inputs': [{'filing_id': ytd['filing']['filing_id'],
                        'published_at': ytd['filing']['published_at'], 'kind': 'q3'},
                       {'filing_id': previous_fy['filing']['filing_id'],
                        'published_at': previous_fy['filing']['published_at'],
                        'kind': 'annual'}],
            'target': {'filing_id': actual_fy['filing']['filing_id'],
                       'published_at': actual_fy['filing']['published_at']},
            'leakage_check': _leakage([ytd, previous_fy],
                                      actual_fy.get('filing') or {}),
            'rows': rows}


def run(company: str, db_path, years: Iterable[int] = (2024, 2025)) -> dict:
    annual = [annual_backtest(company, year, db_path) for year in years]
    quarterly = [q3_backtest(company, year, db_path) for year in years]
    return {'company': company,
            'generated_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'annual': annual, 'quarterly': quarterly,
            'note': ('Rolling-origin backtests, not a trained statistical model. '
                     'Each origin only reads filings published before that date.')}


def summary_rows(payload: dict) -> list[dict]:
    """Flatten the backtest into the rows used by the Excel summary sheet."""
    rows = []
    for group in ('annual', 'quarterly'):
        for run_item in payload[group]:
            for row in run_item['rows']:
                rows.append({'origin': run_item['origin_type'],
                             'target_year': run_item['target_year'],
                             'metric': row['metric'], 'status': row['status'],
                             'forecast': row['forecast'], 'actual': row['actual'],
                             'absolute_error': row['absolute_error'],
                             'ape': row['ape']})
    return rows
