"""Shared model-context metadata and context hashes.

The web page, recalculation endpoints and exports must agree on the exact data
basis.  This module constructs a small, deterministic context block and a hash of
the effective assumptions and provenance.  The same helper is used when a reviewed
model is read from storage and when the API recomputes it.
"""
from __future__ import annotations

import datetime
import hashlib
import json

from . import model, wacc


def _normalise(value):
    if isinstance(value, dict):
        return {str(key): _normalise(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_normalise(item) for item in value]
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return str(value)


def default_wacc_basis(payload: dict) -> dict:
    assumptions = payload.get('assumptions') or {}
    try:
        return wacc.calculate_manual(assumptions.get('wacc'), assumptions.get('terminal_growth'))
    except ValueError as exc:
        return {
            'status': 'INVALID', 'mode': 'manual',
            'classification': wacc.MANUAL_CLASSIFICATION,
            'wacc': assumptions.get('wacc'),
            'terminal_growth': assumptions.get('terminal_growth'),
            'error': str(exc),
            'inputs': {'manual_wacc': assumptions.get('wacc'),
                       'terminal_growth': assumptions.get('terminal_growth')},
            'derived': {}, 'formula': {}, 'sources': {}, 'dates': {},
            'warnings': [str(exc)], 'example_only': False, 'limitations': [],
        }


def build_context(payload: dict, *, data_mode: str, data_basis: str,
                  formal: bool, preview: bool, reviewed: bool,
                  workspace_id: str, research_pit: str,
                  review_session_id: str | None = None, data_version=None,
                  snapshot_hash: str | None = None,
                  source_fingerprint: str | None = None,
                  model_source: str = 'TRADITIONAL', what_if: bool = False,
                  base_model_source: str | None = None,
                  wacc_basis: dict | None = None, ai_info: dict | None = None,
                  generated_at: str | None = None) -> dict:
    assumptions = payload.get('assumptions') or {}
    if wacc_basis is None:
        wacc_basis = default_wacc_basis(payload)
    source = (base_model_source or
              ('AI_ASSISTED' if model_source == 'AI_ASSISTED' else 'TRADITIONAL'))
    if model_source == 'AI_ASSISTED':
        source = base_model_source or 'TRADITIONAL'
    if model_source == 'WHAT_IF' and base_model_source:
        source = base_model_source
    context = {
        'model_version': payload.get('model_version') or model.MODEL_VERSION,
        'base_engine_version': model.MODEL_VERSION,
        'data_mode': data_mode,
        'data_basis': data_basis,
        'formal': bool(formal),
        'preview': bool(preview),
        'reviewed': bool(reviewed),
        'what_if': bool(what_if),
        'model_source': model_source,
        'base_model_source': source,
        'company': payload.get('company'),
        'workspace_id': workspace_id,
        'research_pit': research_pit,
        'review_session_id': review_session_id,
        'data_version': data_version,
        'snapshot_hash': snapshot_hash,
        'source_fingerprint': source_fingerprint,
        'review_model_version': (payload.get('review') or {}).get('model_version'),
        'forecast_years': [int(year) for year in payload.get('forecast_years') or []],
        'wacc_basis': wacc_basis,
        'ai_info': ai_info or {},
        'generated_at': generated_at or datetime.datetime.now(
            datetime.timezone.utc).isoformat(),
    }
    canonical = {
        'schema': 'model-context-1',
        'data_mode': context['data_mode'],
        'data_basis': context['data_basis'],
        'formal': context['formal'],
        'preview': context['preview'],
        'reviewed': context['reviewed'],
        'what_if': context['what_if'],
        'model_source': context['model_source'],
        'base_model_source': context['base_model_source'],
        'model_version': context['model_version'],
        'workspace_id': context['workspace_id'],
        'research_pit': context['research_pit'],
        'review_session_id': context['review_session_id'],
        'data_version': context['data_version'],
        'snapshot_hash': context['snapshot_hash'],
        'source_fingerprint': context['source_fingerprint'],
        'review_model_version': context['review_model_version'],
        'forecast_years': context['forecast_years'],
        'assumption_inputs': _normalise(payload.get('assumption_inputs')
                                        or model.assumption_inputs(assumptions)),
        'share_capital_source': _normalise(assumptions.get('shares_outstanding_source')),
        'wacc_basis': _normalise(wacc_basis),
        'ai_info': _normalise(ai_info or {}),
    }
    context['context_hash'] = hashlib.sha256(
        json.dumps(canonical, sort_keys=True, ensure_ascii=False, default=str)
        .encode('utf-8')).hexdigest()
    return context


def annotate(payload: dict, context: dict) -> dict:
    payload['model_context'] = context
    return payload
