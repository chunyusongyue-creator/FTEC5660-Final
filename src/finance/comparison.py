"""Traditional vs approved AI-assisted model comparison.

Pure formatting/comparison over two payloads produced by the same Python finance
engine. It never computes an AI figure itself: the caller must have applied only
APPROVED + VERIFIED assumptions and must have established that both payloads share
the same company, PIT, forecast window and historical inputs.
"""
from __future__ import annotations

import json

from . import demo_eval, model, modes

#: (metric, section, key, unit).  `gross_margin` is computed from gross profit/revenue.
METRICS = (
    ('revenue', 'income_statement', 'revenue', 'CNY_thousand'),
    ('gross_profit', 'income_statement', 'gross_profit', 'CNY_thousand'),
    ('gross_margin', 'income_statement', 'gross_profit', 'ratio'),
    ('net_profit', 'income_statement', 'net_profit', 'CNY_thousand'),
    ('cfo', 'cash_flow', 'cfo', 'CNY_thousand'),
    ('capex', 'cash_flow', 'capex', 'CNY_thousand'),
    ('da', 'cash_flow', 'da', 'CNY_thousand'),
    ('fcff', None, 'fcff', 'CNY_thousand'),
)
METRIC_LABELS = {'revenue': 'Revenue', 'gross_profit': 'Gross profit',
                 'gross_margin': 'Gross margin', 'net_profit': 'Net profit',
                 'cfo': 'Operating cash flow', 'capex': 'CapEx (cash outflow)',
                 'da': 'D&A', 'fcff': 'FCFF', 'cash_end': 'Cash and cash equivalents'}


def _canonical(value) -> str:
    return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)


def _basis_signature(payload: dict) -> str:
    anchor = payload.get('anchor') or {}
    review = payload.get('review') or {}
    signature = {
        'company': payload.get('company'),
        'mode': payload.get('mode'),
        'model_version': payload.get('model_version'),
        'history_years': [int(year) for year in payload.get('history_years') or []],
        'forecast_years': [int(year) for year in payload.get('forecast_years') or []],
        'anchor': {
            'research_as_of': anchor.get('research_as_of'),
            'fiscal_year': anchor.get('fiscal_year'),
            'filing_id': anchor.get('filing_id'),
            'mode': anchor.get('mode'),
            'basis': anchor.get('basis'),
        },
        'historical': payload.get('historical'),
        'review_session_id': review.get('session_id'),
        'data_version': review.get('data_version'),
        'snapshot_manifest_hash': review.get('snapshot_manifest_hash'),
        'snapshot_rows_hash': review.get('snapshot_rows_hash'),
    }
    return _canonical(signature)


def _forecast_year(payload: dict, year: int) -> dict:
    for item in ((payload.get('scenarios') or {}).get('base') or {}).get('years') or []:
        if int(item.get('year')) == int(year):
            return item
    return {}


def _valuation_fcff(payload: dict, year: int):
    for item in (payload.get('valuation') or {}).get('forecast') or []:
        if int(item.get('year')) == int(year):
            return item.get('fcff')
    return None


def _forecast_metric(payload: dict, year: int, metric: str):
    if metric == 'fcff':
        return _valuation_fcff(payload, year)
    for name, section, key, unit in METRICS:
        if name != metric:
            continue
        if metric == 'gross_margin':
            gross = ((_forecast_year(payload, year).get('income_statement') or {})
                     .get('gross_profit'))
            revenue = ((_forecast_year(payload, year).get('income_statement') or {})
                       .get('revenue'))
            return gross / revenue if gross is not None and revenue else None
        return (((_forecast_year(payload, year).get(section) or {}).get(key))
                if section else None)
    if metric == 'cash_end':
        return ((_forecast_year(payload, year).get('balance_sheet') or {})
                .get('cash_equivalents'))
    return None


def _close(left, right, tolerance=1e-9):
    if isinstance(left, dict) and isinstance(right, dict):
        return (set(left) == set(right) and
                all(_close(left[key], right[key], tolerance) for key in left))
    if isinstance(left, (int, float)) and isinstance(right, (int, float)) \
            and not isinstance(left, bool) and not isinstance(right, bool):
        return abs(float(left) - float(right)) <= tolerance
    return left == right


def _assumptions_match(traditional: dict, assisted: dict, overlay: dict | None) -> tuple[bool, list[str]]:
    """Verify that only the approved AI overlay differs from the traditional inputs."""
    base = model.assumption_inputs(traditional.get('assumptions') or {})
    other = model.assumption_inputs(assisted.get('assumptions') or {})
    overlay = overlay or {}
    mismatches = []
    for key in sorted(set(base) | set(other) | set(overlay)):
        left, right = base.get(key), other.get(key)
        if key in overlay:
            allowed = overlay[key]
            if isinstance(allowed, dict):
                if not isinstance(right, dict):
                    mismatches.append(f'{key}:approved overlay is not a year map')
                    continue
                for year in sorted(set((left or {})) | set(right) | set(allowed)):
                    if year in allowed:
                        if not _close(right.get(year), allowed[year], 1e-9):
                            mismatches.append(f'{key}:{year}:approved value differs')
                    elif not _close((left or {}).get(year), right.get(year), 1e-9):
                        mismatches.append(f'{key}:{year}:unapproved change')
            else:
                # Q4 drivers are scalars in the model; the approved overlay replaces
                # only that scalar.
                if not _close(right, allowed, 1e-9):
                    mismatches.append(f'{key}:approved value differs')
        else:
            if not _close(left, right, 1e-9):
                mismatches.append(f'{key}:not covered by approved overlay')
    return not mismatches, mismatches


def _display_value(metric, value):
    """CapEx is displayed as a positive cash-outflow magnitude in comparisons."""
    if metric == 'capex' and value is not None:
        return abs(value)
    return value


def _difference(base, other):
    if base is None or other is None:
        return None, None
    diff = float(other) - float(base)
    pct = None if float(base) == 0 else diff / abs(float(base))
    return diff, pct


def compare_payloads(traditional: dict | None, assisted: dict | None,
                     overlay: dict | None = None) -> dict:
    """Compare the Base scenario of two engine payloads on an identical basis."""
    if not traditional or not assisted:
        return {'status': 'NOT_RUN', 'rows': [], 'dcf_per_share': None,
                'reason': 'Both the traditional and the approved AI-assisted payload '
                          'are required.'}
    if _basis_signature(traditional) != _basis_signature(assisted):
        return {
            'status': 'BLOCKED_BASE_MISMATCH',
            'rows': [],
            'dcf_per_share': None,
            'reason': ('The traditional and AI-assisted models do not share the same '
                       'company, PIT, forecast window, review session or historical '
                       'input data. Direct comparison is refused.'),
        }
    assumptions_ok, mismatches = _assumptions_match(traditional, assisted, overlay)
    if not assumptions_ok:
        return {
            'status': 'BLOCKED_BASE_MISMATCH',
            'rows': [],
            'dcf_per_share': None,
            'reason': ('The traditional and AI-assisted models differ outside the '
                       'approved AI overlay: ' + '; '.join(mismatches[:8])),
            'base_assumption_differences': mismatches,
        }
    years = [int(year) for year in traditional.get('forecast_years') or []]
    rows = []
    for year in years:
        for metric, section, key, unit in METRICS:
            base_value = _display_value(metric, _forecast_metric(traditional, year, metric))
            ai_value = _display_value(metric, _forecast_metric(assisted, year, metric))
            diff, pct = _difference(base_value, ai_value)
            row = {
                'metric': metric, 'label': METRIC_LABELS[metric], 'year': year,
                'unit': unit, 'traditional': base_value, 'ai_assisted': ai_value,
                'difference': diff, 'difference_pct': pct,
                'status': 'OK' if diff is not None else 'NOT_COMPARABLE',
            }
            if unit == 'ratio':
                row['difference_pp'] = (None if diff is None else diff * 100.0)
                row['difference_pct'] = None
            rows.append(row)
    base_ps = (traditional.get('valuation') or {}).get('value_per_share_cny')
    ai_ps = (assisted.get('valuation') or {}).get('value_per_share_cny')
    diff, pct = _difference(base_ps, ai_ps)
    return {
        'status': 'OK',
        'company': traditional.get('company'),
        'mode': traditional.get('mode'),
        'model_version': traditional.get('model_version'),
        'forecast_years': years,
        'rows': rows,
        'dcf_per_share': {
            'traditional': base_ps, 'ai_assisted': ai_ps,
            'difference': diff, 'difference_pct': pct,
            'unit': 'CNY_per_share',
            'status': 'OK' if diff is not None else 'NOT_COMPARABLE',
        },
        'basis': {
            'same_company': traditional.get('company') == assisted.get('company'),
            'same_pit': ((traditional.get('anchor') or {}).get('research_as_of') ==
                         (assisted.get('anchor') or {}).get('research_as_of')),
            'same_forecast_window': years == [int(year) for year in
                                              assisted.get('forecast_years') or []],
            'same_historical_inputs': True,
            'base_assumptions_equal_except_approved_ai': True,
            'wacc_equal': _close((traditional.get('assumptions') or {}).get('wacc'),
                                 (assisted.get('assumptions') or {}).get('wacc')),
            'terminal_growth_equal': _close(
                (traditional.get('assumptions') or {}).get('terminal_growth'),
                (assisted.get('assumptions') or {}).get('terminal_growth')),
            'review_session_id': ((traditional.get('review') or {}).get('session_id')),
            'data_version': ((traditional.get('review') or {}).get('data_version')),
            'snapshot_manifest_hash': ((traditional.get('review') or {}).get(
                'snapshot_manifest_hash')),
        },
    }


ACTUAL_METRIC_SPECS = (
    ('revenue', 'Revenue', 'CNY_thousand', 'CNY_thousand'),
    ('gross_profit', 'Gross profit', 'CNY_thousand', 'CNY_thousand'),
    ('gross_margin', 'Gross margin', 'ratio', 'percentage_points'),
    ('net_profit', 'Net profit', 'CNY_thousand', 'CNY_thousand'),
    ('cfo', 'Operating cash flow', 'CNY_thousand', 'CNY_thousand'),
    ('capex', 'CapEx (cash outflow)', 'CNY_thousand', 'CNY_thousand'),
    ('da', 'D&A', 'CNY_thousand', 'CNY_thousand'),
    ('cash_end', 'Cash and cash equivalents', 'CNY_thousand', 'CNY_thousand'),
    ('fcff', 'FCFF', 'CNY_thousand', 'CNY_thousand'),
)


def _verify_frozen_base(traditional: dict, evaluate_payload: dict,
                        snapshot: dict) -> list[str]:
    errors = []
    if snapshot.get('model_version') != traditional.get('model_version'):
        errors.append(
            f"model_version frozen={snapshot.get('model_version')} "
            f"current={traditional.get('model_version')}")
    base_inputs = model.assumption_inputs(traditional.get('assumptions') or {})
    frozen_inputs = model.assumption_inputs(snapshot.get('assumptions') or {})
    if not _close(base_inputs, frozen_inputs, 1e-9):
        errors.append('base forecast assumptions differ from the frozen snapshot')
    target_year = int(snapshot.get('target_year') or modes.DEMO_TARGET_YEAR)
    for row in evaluate_payload.get('rows') or []:
        metric = row.get('metric')
        frozen = row.get('forecast')
        current = _forecast_metric(traditional, target_year, metric)
        tolerance = 1e-6 if metric == 'gross_margin' else 1.0
        if frozen is not None and current is not None and abs(float(frozen) - float(current)) > tolerance:
            errors.append(f'2025 forecast {metric} differs from frozen snapshot')
    current_valuation = traditional.get('valuation') or {}
    frozen_valuation = snapshot.get('valuation') or {}
    for key in ('wacc', 'terminal_growth', 'enterprise_value', 'equity_value',
                'value_per_share_cny', 'net_debt', 'nci'):
        if key not in frozen_valuation or frozen_valuation.get(key) is None:
            continue
        current_value = current_valuation.get(key)
        if current_value is None:
            errors.append(f'valuation {key} missing from current model')
            continue
        tolerance = 1e-4 if key == 'value_per_share_cny' else 1e-3
        if abs(float(frozen_valuation[key]) - float(current_value)) > tolerance:
            errors.append(f'valuation {key} differs from frozen snapshot')
    return errors


def _forecast_error(forecast, actual, unit: str, error_unit: str):
    if forecast is None or actual is None:
        return {'absolute_error': None, 'ape': None, 'signed_error': None,
                'error_unit': error_unit}
    signed = float(forecast) - float(actual)
    if error_unit == 'percentage_points':
        absolute = abs(signed) * 100.0
        return {'absolute_error': absolute, 'ape': None,
                'signed_error': signed * 100.0,
                'percentage_point_error': absolute,
                'error_unit': error_unit}
    absolute = abs(signed)
    ape = None if float(actual) == 0 else absolute / abs(float(actual))
    return {'absolute_error': absolute, 'ape': ape, 'signed_error': signed,
            'error_unit': error_unit}


def _ai_verdict(traditional_abs, ai_abs, *, ai_available: bool, actual_available: bool,
                ai_present: bool = False):
    if not actual_available:
        return 'NOT_COMPARABLE'
    if not ai_available:
        return 'NOT_APPROVED' if ai_present else 'NOT_RUN'
    if traditional_abs is None or ai_abs is None:
        return 'NOT_COMPARABLE'
    if ai_abs < traditional_abs - 1e-9:
        return 'BETTER'
    if ai_abs > traditional_abs + 1e-9:
        return 'WORSE'
    return 'UNCHANGED'


def compare_actual(traditional: dict, assisted: dict | None = None, *,
                   overlay: dict | None = None, db_path=None,
                   ai_present: bool = False) -> dict:
    """Traditional vs AI-assisted vs the later 2025 actual report (Fixed Demo).

    The actual report is opened only through ``demo_eval.evaluate`` after the
    frozen snapshot has been loaded and verified.  The Traditional column comes
    from that frozen snapshot; the AI column comes from the current approved
    AI-assisted payload which must share the same base.
    """
    if not traditional:
        return {'status': 'NOT_RUN', 'rows': [],
                'reason': 'The traditional model payload is required.'}
    if traditional.get('mode') != modes.MODE_FIXED_DEMO:
        return {'status': 'NOT_AVAILABLE', 'rows': [],
                'reason': 'Forecast-vs-actual comparison is available only for the Fixed Demo.'}
    try:
        snapshot = demo_eval.load_snapshot()
        evaluated = demo_eval.evaluate(db_path)
    except Exception as exc:
        return {'status': 'FROZEN_SNAPSHOT_REQUIRED', 'rows': [],
                'reason': f'The frozen forecast snapshot is unavailable or invalid: {exc}'}
    frozen_errors = _verify_frozen_base(traditional, evaluated, snapshot)
    if frozen_errors:
        return {
            'status': 'BLOCKED_FROZEN_SNAPSHOT_MISMATCH',
            'rows': [],
            'reason': ('The current traditional model or its 2025 forecast does not '
                       'match the frozen snapshot: ' + '; '.join(frozen_errors[:8])),
            'frozen_mismatches': frozen_errors,
        }
    ai_available = bool(assisted)
    if ai_available:
        ai_check = compare_payloads(traditional, assisted, overlay=overlay)
        if ai_check.get('status') != 'OK':
            return {
                'status': 'BLOCKED_BASE_MISMATCH', 'rows': [],
                'reason': ai_check.get('reason'),
                'ai_comparison': ai_check,
            }
    target = evaluated.get('target') or {}
    target_year = int(snapshot.get('target_year') or modes.DEMO_TARGET_YEAR)
    rows_by_metric = {row.get('metric'): row for row in evaluated.get('rows') or []}
    rows = []
    for metric, label, value_unit, error_unit in ACTUAL_METRIC_SPECS:
        frozen_row = rows_by_metric.get(metric) or {}
        traditional_forecast = frozen_row.get('forecast')
        actual = frozen_row.get('actual')
        if metric == 'capex':
            traditional_forecast = (None if traditional_forecast is None
                                    else abs(traditional_forecast))
            actual = None if actual is None else abs(actual)
        ai_forecast = (_display_value(metric, _forecast_metric(assisted, target_year, metric))
                       if assisted else None)
        trad_err = _forecast_error(traditional_forecast, actual, value_unit, error_unit)
        ai_err = _forecast_error(ai_forecast, actual, value_unit, error_unit)
        improvement_abs = None
        if trad_err['absolute_error'] is not None and ai_err['absolute_error'] is not None:
            improvement_abs = (trad_err['absolute_error'] - ai_err['absolute_error'])
        improvement_ape = None
        if trad_err['ape'] is not None and ai_err['ape'] is not None:
            improvement_ape = trad_err['ape'] - ai_err['ape']
        rows.append({
            'metric': metric, 'label': label, 'year': target_year,
            'unit': value_unit, 'error_unit': error_unit,
            'traditional': traditional_forecast,
            'ai_assisted': ai_forecast,
            'actual': actual,
            'traditional_absolute_error': trad_err['absolute_error'],
            'traditional_ape': trad_err['ape'],
            'ai_absolute_error': ai_err['absolute_error'],
            'ai_ape': ai_err['ape'],
            'traditional_percentage_point_error': trad_err.get('percentage_point_error'),
            'ai_percentage_point_error': ai_err.get('percentage_point_error'),
            'ai_improvement_absolute': improvement_abs,
            'ai_improvement_ape': improvement_ape,
            'ai_verdict': _ai_verdict(trad_err['absolute_error'], ai_err['absolute_error'],
                                      ai_available=ai_available,
                                      actual_available=actual is not None,
                                      ai_present=ai_present),
            'status': (('NOT_APPROVED' if ai_present else 'NOT_RUN')
                       if not ai_available else
                       'OK' if actual is not None else 'NOT_COMPARABLE'),
        })
    base_ps = (traditional.get('valuation') or {}).get('value_per_share_cny')
    ai_ps = ((assisted or {}).get('valuation') or {}).get('value_per_share_cny')
    dcf = {
        'traditional': base_ps, 'ai_assisted': ai_ps,
        'difference': None if base_ps is None or ai_ps is None else ai_ps - base_ps,
        'difference_pct': (None if base_ps in (None, 0) or ai_ps is None
                           else (ai_ps - base_ps) / abs(base_ps)),
        'frozen_snapshot_dcf': (snapshot.get('valuation') or {}).get('value_per_share_cny'),
        'actual_market_price': None,
        'note': ('DCF per share is an intrinsic-value model output. No historical '
                 'market price is presented as the true value; the comparison is '
                 'Traditional vs AI-assisted only.'),
    }
    status = 'OK' if ai_available else ('NOT_APPROVED' if ai_present else 'NOT_RUN')
    return {
        'status': status,
        'ai_available': ai_available,
        'ai_present': bool(ai_present),
        'company': modes.DEMO_COMPANY,
        'target_year': target_year,
        'forecast_years': snapshot.get('forecast_years'),
        'snapshot': {
            'snapshot_hash': snapshot.get('snapshot_hash'),
            'research_pit': snapshot.get('research_pit'),
            'model_version': snapshot.get('model_version'),
            'target_year': snapshot.get('target_year'),
            'input_filings': snapshot.get('inputs') or [],
        },
        'target': target,
        'leakage': evaluated.get('leakage') or {},
        'rows': rows,
        'dcf_per_share': dcf,
        'note': ('Actual values are read only after the frozen forecast snapshot. '
                 'AI-assisted values are shown only for APPROVED + VERIFIED '
                 'assumptions on the same base; AI can be worse than Traditional.'),
    }
