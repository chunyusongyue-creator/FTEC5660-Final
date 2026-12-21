"""Freeze the reviewed input snapshot and verify it before modelling.

The snapshot covers every live input the deterministic model will read: annual
reports, the latest quarterly anchor, prior-year quarterly comparatives, the share
capital source, filing hashes and verified manual corrections.  All reads use the
session PIT, so a disclosure after ``as_of_date`` can never enter the snapshot.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3

from src.agentic import review, store
from src.finance import anchor, model, quarterly, statements


def _canonical(payload) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def _filing_meta(data_path: str, filing_id: str | None) -> dict:
    if not filing_id:
        return {}
    with sqlite3.connect('file:' + str(data_path) + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        row = db.execute('SELECT id,company,year,kind,published_at,sha256,path '
                         'FROM filings WHERE id=?', (filing_id,)).fetchone()
    if not row:
        return {}
    return {
        'filing_id': row['id'],
        'company': row['company'],
        'fiscal_year': int(row['year']),
        'kind': row['kind'],
        'published_at': row['published_at'],
        'sha256': row['sha256'],
        'path': row['path'],
    }


def _add_filing(filings: dict, data_path: str, filing: dict | None,
                *, role: str, fiscal_year: int | None = None) -> None:
    if not filing:
        return
    filing_id = filing.get('filing_id') or filing.get('id')
    if not filing_id:
        return
    meta = _filing_meta(data_path, filing_id)
    meta.update({
        'filing_id': filing_id,
        'fiscal_year': (int(fiscal_year) if fiscal_year is not None
                        else filing.get('fiscal_year') or meta.get('fiscal_year')),
        'kind': filing.get('kind') or meta.get('kind'),
        'published_at': filing.get('published_at') or meta.get('published_at'),
        'sha256': filing.get('sha256') or meta.get('sha256'),
        'role': role,
        'roles': [role],
    })
    if filing_id in filings:
        existing = filings[filing_id]
        if role not in (existing.get('roles') or []):
            existing.setdefault('roles', []).append(role)
        return
    filings[filing_id] = meta


def _row(year, field, value, entry, filing, *, period_type: str,
         period_end: str | None, source: str | None = None) -> dict:
    meta = (entry.get('fields') or {}).get(field) or {}
    row = {
        'fiscal_year': int(year) if year is not None else None,
        'period_type': period_type,
        'period_end': period_end,
        'metric': field,
        'value': value,
        'unit': meta.get('unit') or entry.get('unit') or statements.UNIT,
        'filing_id': filing.get('filing_id') if filing else None,
        'source_id': meta.get('source_id'),
        'source_page': meta.get('page'),
        'published_at': meta.get('published_at') or (filing or {}).get('published_at'),
        'value_status': (entry.get('value_status') or {}).get(field)
        or ('ACTUAL_ZERO' if value == 0 else ('ACTUAL' if value is not None
                                              else 'NOT_DISCLOSED')),
        'overridden': field in (entry.get('overrides') or {}),
        'source': source or 'annual_report',
    }
    for key in ('reported_value', 'reported_prior_value', 'reported_unit',
                'unit_scale_to_cny_thousand'):
        if key in meta:
            row[key] = meta[key]
    if meta.get('sign_normalized'):
        row['sign_normalized'] = True
    if meta.get('unit_scaled'):
        row['unit_scaled'] = True
    return row


def build_snapshot(session: dict) -> dict:
    """Capture every historical input used by the model, with its provenance."""
    data_path = review.session_data_path(session)
    as_of = session['as_of_date']
    years = tuple(session['years'])
    history = statements.load_history(session['company'], years, data_path,
                                      as_of=as_of)
    corrections = review._verified_corrections(session['session_id'],
                                               session['workspace_id'])
    applied = model._apply_overrides(history, corrections)
    overrides = [dict(row) if not isinstance(row, dict) else row
                 for row in (session.get('overrides') or [])]
    manual_statement = {
        (int(item['fiscal_year']), item['metric']): item
        for item in overrides
        if item.get('kind') == review.OVERRIDE_MANUAL
        and item.get('status') == review.STATUS_MANUAL_CONFIRMED
        and item.get('fiscal_year') is not None
        and item.get('metric') in statements.FIELDS}
    manual_share = next((
        item for item in overrides
        if item.get('kind') == review.OVERRIDE_MANUAL
        and item.get('status') == review.STATUS_MANUAL_CONFIRMED
        and item.get('metric') == 'shares_outstanding'), None)

    rows, filings = [], {}
    for year in sorted(history):
        entry = history[year]
        filing = entry.get('filing') or {}
        if filing.get('filing_id'):
            _add_filing(filings, data_path, filing, role='annual',
                        fiscal_year=year)
        period_end = f'{year}-12-31'
        for field, value in (entry.get('values') or {}).items():
            row = _row(year, field, value, entry, filing,
                       period_type='annual', period_end=period_end,
                       source='annual_report')
            manual = manual_statement.get((int(year), field))
            if manual:
                # A confirmed manual value is not a filing extraction. Remove the
                # filing/source linkage so no report can present it as raw data.
                row.update({
                    'filing_id': None, 'source_id': None, 'source_page': None,
                    'published_at': None, 'source': 'manual_entry',
                    'source_type': review.OVERRIDE_MANUAL,
                    'human_confirmed': True, 'reviewer': manual.get('reviewer'),
                    'value_status': 'MANUAL_ENTERED',
                    'unit': review.override_unit(field),
                })
            rows.append(row)

    # The model's live quarterly anchor can be newer than the annual review years.
    # Freeze the actual Q3/YTD values, the prior-year Q3 comparative and the share
    # capital note; all are read under the same PIT.
    resolved = anchor.resolve(session['company'], as_of, data_path)
    bridge = {'applicable': False, 'anchor': resolved}
    if resolved.get('usable') and resolved.get('mode') == 'QUARTERLY':
        bridge = quarterly.build(session['company'], as_of, data_path)
    if bridge.get('applicable'):
        for key, role in (('ytd', 'quarterly_ytd'),
                          ('previous_ytd', 'prior_year_quarterly_ytd')):
            block = bridge.get(key) or {}
            filing = block.get('filing') or {}
            _add_filing(filings, data_path, filing, role=role)
            for field, value in (block.get('values') or {}).items():
                rows.append(_row(block.get('period_end', '')[:4], field, value,
                                 block, filing, period_type=role,
                                 period_end=block.get('period_end'),
                                 source='quarterly_report'))
        _add_filing(filings, data_path,
                    bridge.get('previous_fy', {}).get('filing'),
                    role='prior_year_annual')
    if bridge.get('anchor', {}).get('filing_id'):
        _add_filing(filings, data_path, bridge['anchor'], role='anchor')

    share_source = statements.share_capital(session['company'], data_path, as_of)
    if manual_share is not None:
        share_key = {
            'shares': float(manual_share['new_value']),
            'filing_id': None, 'published_at': None, 'page': None,
            'source_id': None,
            'source_type': review.OVERRIDE_MANUAL,
            'human_confirmed': True, 'manual_confirmed': True,
            'unit': 'shares', 'reviewer': manual_share.get('reviewer'),
            'fiscal_year': manual_share.get('fiscal_year'),
            'as_of_date': as_of,
            'reason': ('manually entered and confirmed by the reviewer; no filing '
                       'source is claimed'),
        }
    else:
        if share_source.get('filing_id'):
            _add_filing(filings, data_path,
                        {'filing_id': share_source['filing_id'],
                         'published_at': share_source.get('published_at'),
                         'kind': 'annual'},
                        role='share_capital')
        share_key = {
            'shares': share_source.get('shares'),
            'filing_id': share_source.get('filing_id'),
            'published_at': share_source.get('published_at'),
            'page': share_source.get('page'),
            'source_id': share_source.get('source_id'),
            'reason': share_source.get('reason'),
        }

    manifest = sorted(filings.values(), key=lambda item: (
        item.get('fiscal_year') or 0, item.get('role') or '', item['filing_id']))
    snapshot = {
        'session_id': session['session_id'],
        'workspace_id': session['workspace_id'],
        'company': session['company'],
        'as_of_date': as_of,
        'years': list(years),
        'data_version': session['data_version'],
        'data_path': data_path,
        'filings': manifest,
        'rows': rows,
        'quarterly': {
            'applicable': bool(bridge.get('applicable')),
            'anchor': bridge.get('anchor'),
            'period_end': (bridge.get('ytd') or {}).get('period_end'),
            'ytd_values': (bridge.get('ytd') or {}).get('values') or {},
            'previous_ytd_values': (bridge.get('previous_ytd') or {}).get('values') or {},
            'balance_status': bridge.get('balance_status') or {},
            'value_status': bridge.get('value_status') or {},
            'balance_estimate': bridge.get('balance_estimate') or {},
            'q4_balance_basis': bridge.get('q4_balance_basis') or {},
            'q4_estimate': bridge.get('q4_estimate') or {},
            'fy_estimate': bridge.get('fy_estimate') or {},
            'composed': bridge.get('composed') or {},
        },
        'share_capital': share_key,
        'corrections': [
            {'override_id': item.get('override_id'),
             'metric': item['metric'], 'fiscal_year': item['fiscal_year'],
             'original_value': item['original_value'], 'new_value': item['new_value'],
             'kind': item['kind'], 'status': item['status'], 'reason': item['reason'],
             'unit': review.override_unit(item['metric']),
             'source_page': item.get('source_page'),
             'source_note': item.get('source_note'),
             'verification': item.get('verification'),
             'reviewer': item.get('reviewer'),
             'created_at': item.get('created_at')}
            for item in (dict(row) if not isinstance(row, dict) else row
                         for row in (session.get('overrides') or []))
        ],
        'applied_overrides': applied,
    }
    # Include every source-bearing value that can affect the model.  Filing hashes
    # are in the manifest, so a raw-file change cannot pass verification.
    snapshot['rows_hash'] = hashlib.sha256(
        _canonical([[row['period_type'], row['fiscal_year'], row['metric'], row['value'],
                     row['filing_id'], row['source_page'], row['value_status']]
                    for row in rows]).encode()).hexdigest()
    snapshot['manifest_hash'] = hashlib.sha256(_canonical(manifest).encode()).hexdigest()
    snapshot['share_capital_hash'] = hashlib.sha256(
        _canonical(share_key).encode()).hexdigest()
    snapshot['snapshot_hash'] = hashlib.sha256(
        _canonical({k: snapshot[k] for k in ('as_of_date', 'years', 'rows_hash',
                                            'manifest_hash', 'share_capital_hash')})
        .encode()).hexdigest()
    return snapshot


def verify_snapshot(session: dict) -> tuple[bool, dict]:
    """Compare the live inputs with the frozen snapshot."""
    frozen = session.get('snapshot') or {}
    if not frozen:
        return False, {'reason': 'no snapshot was frozen for this review'}
    current = build_snapshot({**session, 'data_version': frozen.get('data_version')})
    checks = {
        'rows_match': current['rows_hash'] == frozen.get('rows_hash'),
        'manifest_match': current['manifest_hash'] == frozen.get('manifest_hash'),
        'share_capital_match': current['share_capital_hash'] == frozen.get(
            'share_capital_hash'),
        'quarterly_present': bool(current.get('quarterly', {}).get('applicable')),
    }
    return all((checks['rows_match'], checks['manifest_match'],
                checks['share_capital_match'])), {
        **checks,
        'frozen_rows_hash': frozen.get('rows_hash'),
        'current_rows_hash': current['rows_hash'],
        'frozen_manifest_hash': frozen.get('manifest_hash'),
        'current_manifest_hash': current['manifest_hash'],
        'frozen_share_capital_hash': frozen.get('share_capital_hash'),
        'current_share_capital_hash': current['share_capital_hash'],
    }


def model_input_manifest(session: dict, payload: dict) -> dict:
    """Return the exact input manifest attached to a generated formal model."""
    snapshot = session.get('snapshot') or {}
    base_year = (payload.get('assumptions') or {}).get('base_year')
    ratios = (payload.get('historical') or {}).get('ratios') or {}
    base_ratio = ratios.get(base_year) or ratios.get(str(base_year)) or {}
    return {
        'review_session_id': session['session_id'],
        'workspace_id': session['workspace_id'],
        'company': session['company'],
        'research_pit': session['as_of_date'],
        'data_version': session['data_version'],
        'model_version': payload.get('review', {}).get('model_version'),
        'base_engine_version': (payload.get('model_version')
                                or payload.get('review', {}).get('base_model_version')),
        'snapshot_hash': snapshot.get('snapshot_hash'),
        'snapshot_manifest_hash': snapshot.get('manifest_hash'),
        'snapshot_rows_hash': snapshot.get('rows_hash'),
        'filings': snapshot.get('filings') or [],
        'share_capital': snapshot.get('share_capital') or {},
        'quarterly_period': (snapshot.get('quarterly') or {}).get('period_end'),
        'quarterly_applicable': (snapshot.get('quarterly') or {}).get('applicable'),
        'quarterly_composed': (snapshot.get('quarterly') or {}).get('composed') or {},
        'annual_years': snapshot.get('years') or [],
        'annual_inputs': {
            str(year): {
                'filing': (payload.get('historical', {}).get('statements', {})
                           .get(year) or {}).get('filing'),
                'values': (payload.get('historical', {}).get('statements', {})
                           .get(year) or {}).get('values'),
                'missing': (payload.get('historical', {}).get('statements', {})
                            .get(year) or {}).get('missing'),
            }
            for year in (snapshot.get('years') or [])
        },
        'quarterly_inputs': {
            'annual_quarter_anchor': (payload.get('anchor_year') or {}).get('ytd_values'),
            'annual_quarter_estimate': (payload.get('anchor_year') or {}).get(
                'q4_estimate'),
            'annual_quarter_balance': (payload.get('anchor_year') or {}).get(
                'balance_estimate'),
        },
        'corrections': snapshot.get('corrections') or [],
        'analyst_assumptions': (payload.get('review') or {}).get(
            'analyst_assumptions') or {},
        'valuation_basis': payload.get('valuation_basis') or {},
        'dcf_parameters': {
            'wacc': (payload.get('assumptions') or {}).get('wacc'),
            'terminal_growth': (payload.get('assumptions') or {}).get('terminal_growth'),
            'cash_availability_ratio': (payload.get('assumptions') or {}).get(
                'cash_availability_ratio'),
            'shares_outstanding': (payload.get('assumptions') or {}).get(
                'shares_outstanding'),
            'base_year': (payload.get('assumptions') or {}).get('base_year'),
            'tax_rates': (payload.get('valuation') or {}).get('tax_rates'),
            'valuation_date': (payload.get('valuation') or {}).get('valuation_date'),
            'net_debt_date': (payload.get('valuation') or {}).get('net_debt_date'),
            'discount_start_date': (payload.get('valuation') or {}).get(
                'discount_start_date'),
            'forecast_start_year': (payload.get('valuation') or {}).get(
                'forecast_start_year'),
            'terminal_base_year': (payload.get('valuation') or {}).get(
                'terminal_base_year'),
        },
        'cash_debt_inputs': {
            'cash': (payload.get('anchor_year') or {}).get('balance_estimate', {}).get(
                'cash'),
            'cash_equivalents': (payload.get('anchor_year') or {}).get(
                'balance_estimate', {}).get('cash_end'),
            'debt': base_ratio.get('debt'),
            'balance_audit': payload.get('balance_audit') or {},
        },
        'anchor_year': payload.get('anchor_year') or {},
        'assumptions': payload.get('assumptions') or {},
    }
