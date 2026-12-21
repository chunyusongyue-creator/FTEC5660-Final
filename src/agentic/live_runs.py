"""Live DeepSeek investigation runs and run-to-run comparison.

A live run always creates a NEW ``run_id`` and executes the existing
Planner → Investigator → Verifier → Reflection pipeline in ``deepseek`` mode. It
never replays a stored report, and it refuses to start when no API key is
configured instead of silently falling back to the offline path.

The comparison reads the persisted records of two runs; it reports what was
observed and never asserts that Wiki reuse reduced cost or improved accuracy.
"""
from __future__ import annotations

import datetime
import json
import os

from src.agentic import store

STATUS_NOT_CONFIGURED = 'API_NOT_CONFIGURED'
STATUS_READY = 'READY'
RUNTIME_OFFLINE = 'DEMO_OFFLINE'
RUNTIME_LIVE = 'DEMO_LIVE_API'
RUNTIME_EXTERNAL = 'EXTERNAL_DOCUMENT'


def api_status() -> dict:
    key = os.environ.get('DEEPSEEK_API_KEY') or ''
    model = os.environ.get('DEEPSEEK_MODEL') or 'deepseek-chat'
    return {
        'configured': bool(key.strip()),
        'status': STATUS_READY if key.strip() else STATUS_NOT_CONFIGURED,
        'model': model,
        'note': ('A live run performs real paid model calls. Confirm before starting.'
                 if key.strip() else
                 'No DEEPSEEK_API_KEY is configured; live runs are unavailable and the '
                 'offline demo must be used instead.'),
    }


def start_live_investigation(workspace_id: str, company: str = '000333', year: int = 2025,
                             as_of_date: str | None = None, max_rounds: int = 3,
                             confirm_paid: bool = False, challenge: str = '',
                             session_id: str | None = None,
                             data_path: str | None = None) -> dict:
    if not confirm_paid:
        raise PermissionError('A live DeepSeek run requires explicit cost confirmation')
    status = api_status()
    if not status['configured']:
        raise RuntimeError(STATUS_NOT_CONFIGURED)
    as_of = as_of_date or datetime.date.today().isoformat()
    from src.agentic.workflow import Investigation
    investigation = Investigation(data_path) if data_path else Investigation()
    payload = investigation.run(company, int(year), as_of, mode='deepseek',
                                max_rounds=max_rounds, workspace_id=workspace_id,
                                challenge=challenge)
    run_id = payload.get('run_id')
    if not run_id:
        raise RuntimeError('The live investigation did not create a run')
    metrics = run_metrics(run_id, workspace_id)
    summary = {
        'run_id': run_id,
        'runtime_kind': RUNTIME_LIVE,
        'mode': 'deepseek',
        'model': status['model'],
        'company': company,
        'year': int(year),
        'as_of_date': as_of,
        'max_rounds': max_rounds,
        'session_id': session_id,
        'workspace_id': workspace_id,
        'started_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'metrics': metrics,
        'trace_available': bool(store.get_traces(run_id)),
    }
    _record_run_meta(run_id, workspace_id, summary)
    return summary


def _record_run_meta(run_id: str, workspace_id: str, summary: dict) -> None:
    with store.conn() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS live_run_meta(
            run_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, runtime_kind TEXT,
            model TEXT, session_id TEXT, summary TEXT, created_at TEXT NOT NULL)''')
        db.execute('INSERT OR REPLACE INTO live_run_meta VALUES(?,?,?,?,?,?,?)',
                   (run_id, workspace_id, summary.get('runtime_kind'),
                    summary.get('model'), summary.get('session_id'),
                    json.dumps(summary, ensure_ascii=False, default=str),
                    datetime.datetime.now(datetime.timezone.utc).isoformat()))


def run_kind(run_id: str, workspace_id: str) -> str:
    with store.conn() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS live_run_meta(
            run_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, runtime_kind TEXT,
            model TEXT, session_id TEXT, summary TEXT, created_at TEXT NOT NULL)''')
        row = db.execute('SELECT runtime_kind FROM live_run_meta WHERE run_id=? AND '
                         'workspace_id=?', (run_id, workspace_id)).fetchone()
    if row and row['runtime_kind']:
        return row['runtime_kind']
    run = store.load_run(run_id)
    return RUNTIME_LIVE if run and run.get('mode') == 'deepseek' else RUNTIME_OFFLINE


def _meta_row(run_id: str, workspace_id: str) -> dict:
    with store.conn() as db:
        db.execute('''CREATE TABLE IF NOT EXISTS live_run_meta(
            run_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, runtime_kind TEXT,
            model TEXT, session_id TEXT, summary TEXT, created_at TEXT NOT NULL)''')
        row = db.execute('SELECT * FROM live_run_meta WHERE run_id=? AND workspace_id=?',
                         (run_id, workspace_id)).fetchone()
    if not row:
        return {}
    payload = dict(row)
    try:
        payload['summary'] = json.loads(payload.get('summary') or '{}')
    except json.JSONDecodeError:
        payload['summary'] = {}
    return payload


def run_metrics(run_id: str, workspace_id: str) -> dict:
    """Observed counters for one run, read from its persisted records."""
    run = store.load_run(run_id)
    if not run:
        raise KeyError('run not found')
    if run.get('workspace_id') != workspace_id:
        raise KeyError('run not found in this workspace')
    report = store.get_report(run_id) or {}
    metadata = report.get('metadata') or {}
    claims = report.get('claims') or []
    meta = _meta_row(run_id, workspace_id)
    traces = store.get_traces(run_id) or []
    reflections = store.get_reflections(run_id) or []
    supported = sum(1 for claim in claims
                    if claim.get('verification_status') in ('SUPPORTED',
                                                            'EXPLAINED_DIFFERENCE'))
    unresolved = sum(1 for claim in claims
                     if claim.get('verification_status') in (
                         'NEED_HUMAN', 'REJECTED', 'INSUFFICIENT_EVIDENCE',
                         'INSUFFICIENT', 'UNRESOLVED_DISCLOSURE_CONFLICT',
                         'NOT_TESTABLE'))
    return {
        'run_id': run_id,
        'mode': run.get('mode'),
        'runtime_kind': run_kind(run_id, workspace_id),
        # The runs table has no model column; the model actually used is recorded in
        # live_run_meta at start time, with the report metadata and environment as
        # fallbacks. None means "not recorded", which the UI shows explicitly.
        'model': (meta.get('model') or metadata.get('model')
                  or os.environ.get('DEEPSEEK_MODEL') or None),
        'status': run.get('status'),
        'error': run.get('error'),
        'finished_at': run.get('finished_at'),
        'as_of_date': run.get('as_of_date'),
        'max_rounds': run.get('max_rounds'),
        'created_at': run.get('created_at'),
        'wiki_reused_claims': metadata.get('wiki_reused_claim_count', 0),
        'wiki_reused_claim_ids': metadata.get('wiki_reused_claim_ids') or [],
        'wiki_full_coverage': len(metadata.get('wiki_full_coverage_claim_ids') or []),
        'wiki_partial_coverage': len(metadata.get('wiki_partial_coverage_claim_ids') or []),
        'rag_hints': metadata.get('rag_hints_retrieved', 0),
        'rag_trust_level': metadata.get('rag_trust_level'),
        'llm_calls': metadata.get('llm_calls',
                                  metadata.get('api_requests', 0)),
        'api_tokens': run.get('api_tokens') or metadata.get('api_tokens') or 0,
        'api_tokens_status': metadata.get('api_tokens_status') or (
            'UNKNOWN' if run.get('mode') == 'deepseek' else 'NOT_APPLICABLE'),
        'api_requests': metadata.get('api_requests', 0),
        'tool_calls': metadata.get('tool_calls', len(traces)),
        'tool_failures': metadata.get('tool_failures', 0),
        'reflection_rounds': metadata.get('reflection_rounds', len(reflections)),
        'rounds_completed': metadata.get('rounds_completed', run.get('current_round')),
        'evidence_records': metadata.get('evidence_records', 0),
        'claims': len(claims),
        'claims_supported': supported,
        'claims_unresolved': unresolved,
        'estimated_cost_usd': metadata.get('estimated_cost_usd'),
    }


def compare_runs(run_a: str, run_b: str, workspace_id: str) -> dict:
    left = run_metrics(run_a, workspace_id)
    right = run_metrics(run_b, workspace_id)
    comparable = (
        left.get('mode') == right.get('mode')
        and left.get('model') == right.get('model')
        and left.get('as_of_date') == right.get('as_of_date')
    )
    rows = []
    for key in ('wiki_reused_claims', 'wiki_full_coverage', 'wiki_partial_coverage',
                'rag_hints', 'llm_calls', 'api_tokens', 'tool_calls',
                'reflection_rounds', 'evidence_records', 'claims',
                'claims_supported', 'claims_unresolved'):
        rows.append({'metric': key, 'run_a': left.get(key), 'run_b': right.get(key),
                     'delta': (right.get(key) or 0) - (left.get(key) or 0)
                     if isinstance(left.get(key), (int, float))
                     and isinstance(right.get(key), (int, float)) else None})
    return {
        'run_a': left, 'run_b': right, 'rows': rows,
        'comparable': bool(comparable),
        'warning': None if comparable else
                   ('The two runs used a different model, mode or as-of date; the '
                    'comparison is indicative only and must not be read as an effect '
                    'of Wiki reuse.'),
        'note': ('Counts are read from the persisted records of both runs. No claim is '
                 'made that Wiki reuse reduced cost or improved accuracy.'),
    }
