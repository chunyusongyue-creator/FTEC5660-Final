"""Seed a controllable DeepSeek-style run for the browser acceptance test.

This is a *simulated client*: it writes the same records a completed DeepSeek
investigation produces (mode='deepseek', a report with verifier statuses and gate
decisions) into an isolated runtime database, then links it to the given review
session. No network call is made and no real API cost is incurred.
"""
from __future__ import annotations

import json
import os
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from src.agentic import store  # noqa: E402

runtime = os.environ.get('ALPHA_RUN_DB') or (sys.argv[1] if len(sys.argv) > 1 else '')
if runtime:
    store.RUN_DB = pathlib.Path(runtime)

workspace = sys.argv[2] if len(sys.argv) > 2 else 'default'
session_id = sys.argv[3] if len(sys.argv) > 3 else ''
as_of = sys.argv[4] if len(sys.argv) > 4 else '2025-03-30'

store.init()

run = store.create_run('000333', int(as_of[:4]), as_of, 'deepseek', 2,
                       workspace_id=workspace, status='PENDING_HUMAN_REVIEW')
claims = [{
    'claim_id': 'SIM-1',
    'verification_status': 'SUPPORTED',
    'supporting_evidence': [{
        'metric': 'revenue', 'fact_year': 2024,
        'source_id': '22f4915d91ada74a37eab8d074aef4c15420f3b1a8b5f5bd5777c00f97d58b86#p159',
        'published_at': '2025-03-29', 'raw_amount': 407096000,
        'value': 407096000, 'accounting_basis': 'as-reported'}],
    'wiki_signature': 'sim-signature',
    'gate_decisions': [{'gate': 'CLAIM_VERIFICATION_AUTHORIZATION',
                        'decision': 'INVESTIGATE'}],
    'rule': 'GROWTH-REVENUE',
    'calculation': {'formula': 'revenue 2024 / revenue 2023 - 1'},
}]
store.save_report(run, 1, {'version': 1, 'status': 'PENDING_HUMAN_REVIEW',
                           'claims': claims})

if session_id:
    with store.conn() as db:
        db.execute('UPDATE financial_reviews SET run_id=? WHERE session_id=?',
                   (run, session_id))

print(json.dumps({'run_id': run, 'session_id': session_id,
                  'database': str(store.RUN_DB)}))
