"""Freeze the reviewed input snapshot (P0 2.5) and verify it before modelling."""
from __future__ import annotations

import hashlib
import json

from src.agentic import review, store
from src.finance import model, statements


def _canonical(payload) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)


def build_snapshot(session: dict) -> dict:
    """Capture every historical input used by the model, with its provenance."""
    data_path = review.session_data_path(session)
    years = tuple(session['years'])
    history = statements.load_history(session['company'], years, data_path)
    corrections = review._verified_corrections(session['session_id'],
                                               session['workspace_id'])
    applied = model._apply_overrides(history, corrections)

    rows, filings = [], {}
    for year in sorted(history):
        entry = history[year]
        filing = entry.get('filing') or {}
        if filing.get('filing_id'):
            filings[filing['filing_id']] = {
                'filing_id': filing['filing_id'],
                'fiscal_year': year,
                'published_at': filing.get('published_at'),
            }
        for field, value in (entry.get('values') or {}).items():
            meta = (entry.get('fields') or {}).get(field) or {}
            rows.append({
                'fiscal_year': year,
                'metric': field,
                'value': value,
                'unit': entry.get('unit'),
                'filing_id': filing.get('filing_id'),
                'source_id': meta.get('source_id'),
                'source_page': meta.get('page'),
                'published_at': meta.get('published_at') or filing.get('published_at'),
                'overridden': field in (entry.get('overrides') or {}),
            })
    manifest = sorted(filings.values(), key=lambda item: (item['fiscal_year'],
                                                          item['filing_id']))
    snapshot = {
        'session_id': session['session_id'],
        'workspace_id': session['workspace_id'],
        'company': session['company'],
        'as_of_date': session['as_of_date'],
        'years': list(years),
        'data_version': session['data_version'],
        'data_path': data_path,
        'filings': manifest,
        'rows': rows,
        'corrections': [
            {'metric': item['metric'], 'fiscal_year': item['fiscal_year'],
             'original_value': item['original_value'], 'new_value': item['new_value'],
             'kind': item['kind'], 'status': item['status'], 'reason': item['reason']}
            for item in session.get('overrides') or []
        ],
        'applied_overrides': applied,
    }
    snapshot['rows_hash'] = hashlib.sha256(
        _canonical([[row['fiscal_year'], row['metric'], row['value'], row['filing_id'],
                     row['source_page']] for row in rows]).encode()).hexdigest()
    snapshot['manifest_hash'] = hashlib.sha256(_canonical(manifest).encode()).hexdigest()
    return snapshot


def verify_snapshot(session: dict) -> tuple[bool, dict]:
    """Compare the live inputs with the frozen snapshot."""
    frozen = session.get('snapshot') or {}
    if not frozen:
        return False, {'reason': 'no snapshot was frozen for this review'}
    current = build_snapshot({**session, 'data_version': frozen.get('data_version')})
    same_rows = current['rows_hash'] == frozen.get('rows_hash')
    same_manifest = current['manifest_hash'] == frozen.get('manifest_hash')
    return same_rows and same_manifest, {
        'rows_match': same_rows,
        'manifest_match': same_manifest,
        'frozen_rows_hash': frozen.get('rows_hash'),
        'current_rows_hash': current['rows_hash'],
        'frozen_manifest_hash': frozen.get('manifest_hash'),
        'current_manifest_hash': current['manifest_hash'],
    }
