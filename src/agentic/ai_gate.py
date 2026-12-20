"""Gate formal modelling on a real, verified AI investigation.

A session may be reviewed and previewed without AI, but the formal model is only
generated when a genuine DeepSeek run exists for the same workspace, company and
research PIT, its report carries verified claims, and every open claim has a recorded
human disposition. Nothing here trusts a front-end flag.
"""
from __future__ import annotations

import json

from . import store

OPEN_STATUSES = {'NEED_HUMAN', 'INSUFFICIENT_EVIDENCE', 'REJECTED',
                 'INSUFFICIENT', 'UNRESOLVED_DISCLOSURE_CONFLICT', 'NOT_TESTABLE'}
VERIFIED_STATUSES = {'SUPPORTED', 'EXPLAINED_DIFFERENCE'}


def _runs(workspace_id: str) -> list[dict]:
    with store.conn() as db:
        rows = db.execute(
            "SELECT run_id, mode, company, year, as_of_date, status, api_tokens "
            "FROM runs WHERE workspace_id=? ORDER BY created_at DESC",
            (workspace_id,)).fetchall()
    return [dict(row) for row in rows]


def _claims(run_id: str) -> list[dict]:
    report = store.get_report(run_id)
    return list((report or {}).get('claims') or [])


def _dispositions(run_id: str) -> set[str]:
    with store.conn() as db:
        rows = db.execute('SELECT claim_id FROM human_reviews WHERE run_id=?',
                          (run_id,)).fetchall()
    return {row[0] for row in rows}


def evaluate(session: dict) -> dict:
    """Return ``{ok, code, reasons, run_id}`` for the formal-model gate."""
    workspace = session.get('workspace_id')
    company = session.get('company')
    pit = session.get('as_of_date')
    linked = session.get('run_id')
    if linked:
        # A linked session accepts exactly one run: the one it was created from.
        candidates = [run for run in _runs(workspace)
                      if run.get('run_id') == linked
                      and run.get('mode') == 'deepseek'
                      and run.get('company') == company
                      and run.get('as_of_date') == pit
                      and run.get('status') == 'PENDING_HUMAN_REVIEW']
        if not candidates:
            return {'ok': False, 'code': 'AI_REVIEW_MISMATCH', 'run_id': linked,
                    'reasons': ['The investigation linked to this review is not a '
                                'completed DeepSeek run for the same company and '
                                'research PIT.']}
    else:
        candidates = [run for run in _runs(workspace)
                      if run.get('mode') == 'deepseek'
                      and run.get('company') == company
                      and run.get('as_of_date') == pit
                      and run.get('status') == 'PENDING_HUMAN_REVIEW']
    if not candidates:
        return {'ok': False, 'code': 'AI_REVIEW_REQUIRED', 'run_id': None,
                'reasons': ['No completed DeepSeek investigation exists for this '
                            'workspace, company and research PIT. Offline rule runs '
                            'cannot authorise the formal model.']}
    for run in candidates:
        claims = _claims(run['run_id'])
        if not claims:
            continue
        verified = [claim for claim in claims
                    if claim.get('verification_status') in VERIFIED_STATUSES]
        if not verified:
            continue
        disposition = _dispositions(run['run_id'])
        unresolved = [claim for claim in claims
                      if claim.get('verification_status') in OPEN_STATUSES
                      and claim.get('claim_id') not in disposition]
        if unresolved:
            return {'ok': False, 'code': 'AI_CLAIMS_PENDING', 'run_id': run['run_id'],
                    'reasons': [f'{len(unresolved)} claim(s) still need a human '
                                'disposition before formal modelling.'],
                    'pending_claim_ids': [c['claim_id'] for c in unresolved]}
        return {'ok': True, 'code': 'AI_REVIEW_PASSED', 'run_id': run['run_id'],
                'reasons': [], 'verified_claims': len(verified),
                'claims': len(claims), 'model': 'deepseek'}
    return {'ok': False, 'code': 'AI_REVIEW_INCOMPLETE', 'run_id': None,
            'reasons': ['The DeepSeek investigation has no report with verified claims.']}
