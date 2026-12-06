"""Evidence-grounded AI forecast assumptions.

The AI never computes a financial figure. It may only propose values for the drivers
the existing Python model already exposes. Every proposal must cite evidence that
really exists in the filings under the point-in-time boundary; the verifier below
rejects anything else, and the model is only recomputed after a human approval.

Offline and unauthorised runs never fabricate a proposal: they return
``NOT_CONFIGURED`` / ``NOT_AUTHORISED`` and the traditional model stays available.
"""
from __future__ import annotations

import datetime
import json
import sqlite3
import uuid

from . import anchor as anchor_module
from . import model, modes, statements

PROMPT_VERSION = 'ai-forecast-1'

#: Drivers the Python model can consume; anything else is rejected.
ALLOWED_DRIVERS = (
    'revenue_growth', 'gross_margin', 'opex_ratio', 'taxes_ratio',
    'other_operating_ratio', 'net_finance_ratio', 'nonop_ratio', 'tax_rate',
    'ar_days', 'inv_days', 'ap_days', 'capex_ratio', 'da_ratio', 'payout_ratio',
    'net_debt_issue', 'q4_revenue_growth', 'q4_gross_margin', 'q4_net_margin',
    'q4_cfo_margin',
)
RATE_DRIVERS = {'revenue_growth': (-0.5, 0.6), 'gross_margin': (-0.5, 0.9),
                'opex_ratio': (0.0, 0.6), 'taxes_ratio': (0.0, 0.3),
                'other_operating_ratio': (-0.2, 0.2), 'net_finance_ratio': (-0.2, 0.2),
                'nonop_ratio': (-0.2, 0.3), 'tax_rate': (0.0, 0.5),
                'capex_ratio': (0.0, 0.4), 'da_ratio': (0.0, 0.2),
                'payout_ratio': (0.0, 1.0), 'net_debt_issue': (-0.2, 0.2),
                'q4_revenue_growth': (-0.5, 0.6), 'q4_gross_margin': (-0.5, 0.9),
                'q4_net_margin': (-0.3, 0.4), 'q4_cfo_margin': (-0.3, 0.5)}
STATUS_PROPOSED = 'PROPOSED'
STATUS_APPROVED = 'APPROVED'
STATUS_REJECTED = 'REJECTED'
STATUS_INVALID = 'INVALID'
STATUS_NOT_CONFIGURED = 'AI_NOT_CONFIGURED'
STATUS_NOT_AUTHORISED = 'AI_NOT_AUTHORISED'
STATUS_INSUFFICIENT = 'INSUFFICIENT_EVIDENCE'
STATUS_NOT_RUN = 'NOT_RUN'

PROPOSAL_FIELDS = ('proposal_id', 'driver', 'year', 'traditional', 'proposed',
                   'direction', 'rationale', 'evidence_ids', 'filing_id', 'page',
                   'published_at', 'accounting_basis', 'confidence',
                   'validation_status', 'approval_status', 'model_version')


def _connect(db_path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    connection.execute('''CREATE TABLE IF NOT EXISTS ai_proposals(
        proposal_id TEXT PRIMARY KEY, company TEXT NOT NULL, mode TEXT NOT NULL,
        research_pit TEXT NOT NULL, year INTEGER NOT NULL, driver TEXT NOT NULL,
        traditional REAL, proposed REAL, rationale TEXT, evidence_ids TEXT,
        filing_id TEXT, page INTEGER, published_at TEXT, accounting_basis TEXT,
        confidence TEXT, validation_status TEXT, approval_status TEXT,
        model_version TEXT, run_id TEXT, created_at TEXT NOT NULL,
        UNIQUE(company, mode, research_pit, year, driver))''')
    return connection


def evidence_index(company: str, as_of: str, db_path) -> dict:
    """Real, PIT-filtered evidence keyed by ``filing_id#page``."""
    index: dict[str, dict] = {}
    for kind, quarter in (('annual', None), ('q1', 1), ('q2', 2), ('q3', 3)):
        years = range(2023, int(as_of[:4]) + 1)
        for year in years:
            payload = (statements.load_quarter(company, year, quarter, db_path, as_of)
                       if quarter else
                       statements.load_year(company, year, db_path, as_of))
            filing = payload.get('filing') or {}
            if not filing.get('filing_id'):
                continue
            for field, meta in (payload.get('fields') or {}).items():
                key = f"{filing['filing_id']}#p{meta.get('page')}"
                index[key] = {'filing_id': filing['filing_id'], 'page': meta.get('page'),
                              'published_at': filing.get('published_at'),
                              'field': field, 'value': payload['values'].get(field),
                              'company': company,
                              'basis': 'CONSOLIDATED'}
    return index


def validation(proposals: list[dict], *, company: str, as_of: str,
               projection_years: list[int], evidence: dict) -> tuple[list[dict], list[dict]]:
    """Split proposals into verified and rejected, with explicit reasons."""
    valid, rejected = [], []
    used_evidence: dict[str, str] = {}
    for proposal in proposals:
        reasons = []
        driver = proposal.get('driver')
        year = proposal.get('year')
        if driver not in ALLOWED_DRIVERS:
            reasons.append('DRIVER_NOT_SUPPORTED')
        if not isinstance(year, int) or year not in projection_years:
            reasons.append('PERIOD_NOT_FORECASTABLE')
        proposed = proposal.get('proposed')
        if not isinstance(proposed, (int, float)) or isinstance(proposed, bool):
            reasons.append('VALUE_NOT_NUMERIC')
        elif driver in RATE_DRIVERS:
            low, high = RATE_DRIVERS[driver]
            if not low <= float(proposed) <= high:
                reasons.append('VALUE_OUT_OF_RANGE')
        ids = proposal.get('evidence_ids') or []
        if not ids:
            reasons.append('NO_EVIDENCE')
        for evidence_id in ids:
            item = evidence.get(evidence_id)
            if not item:
                reasons.append('EVIDENCE_NOT_FOUND')
                continue
            if item['company'] != company:
                reasons.append('EVIDENCE_OTHER_COMPANY')
            if (item.get('published_at') or '') > as_of:
                reasons.append('EVIDENCE_AFTER_PIT')
            direction = proposal.get('direction') or 'UP'
            if used_evidence.get(evidence_id) not in (None, direction):
                reasons.append('EVIDENCE_CONTRADICTORY_REUSE')
            used_evidence[evidence_id] = direction
        proposal = dict(proposal)
        proposal['validation_status'] = 'VERIFIED' if not reasons else 'REJECTED'
        proposal['reasons'] = sorted(set(reasons))
        proposal.setdefault('approval_status', STATUS_PROPOSED)
        (valid if not reasons else rejected).append(proposal)
    return valid, rejected


def build(company: str, as_of: str, mode: str, db_path,
          proposals: list[dict], run_id: str | None = None) -> dict:
    """Validate and persist proposals; nothing is applied to the model here."""
    resolved = anchor_module.resolve(company, as_of, db_path, mode)
    if modes.is_fixed_demo(mode):
        projection_years = [modes.DEMO_TARGET_YEAR, modes.DEMO_TARGET_YEAR + 1,
                            modes.DEMO_TARGET_YEAR + 2]
    else:
        projection_years = modes.forward_years(int(resolved.get('fiscal_year') or 0))
    evidence = evidence_index(company, as_of, db_path)
    traditional = model.run(company, db_path, mode=mode, as_of=as_of)['assumptions']
    prepared = []
    for proposal in proposals:
        item = dict(proposal)
        item.setdefault('proposal_id', uuid.uuid4().hex[:16])
        item['traditional'] = (traditional.get(item['driver']) or {}).get(item['year']) \
            if isinstance(traditional.get(item['driver']), dict) \
            else traditional.get(item['driver'])
        item['model_version'] = 'ai-forecast-1'
        prepared.append(item)
    valid, rejected = validation(prepared, company=company, as_of=as_of,
                                 projection_years=projection_years, evidence=evidence)
    _persist(company, mode, as_of, valid + rejected, run_id, db_path)
    return {'company': company, 'mode': mode, 'research_pit': as_of,
            'forecast_years': projection_years, 'run_id': run_id,
            'proposals': valid + rejected,
            'valid_count': len(valid), 'rejected_count': len(rejected),
            'evidence_count': len(evidence),
            'status': 'OK' if valid else (STATUS_INSUFFICIENT if not proposals else 'ALL_REJECTED')}


def _persist(company: str, mode: str, as_of: str, proposals: list[dict],
             run_id: str | None, db_path) -> None:
    connection = _connect(db_path)
    try:
        with connection:
            for item in proposals:
                connection.execute(
                    '''INSERT OR REPLACE INTO ai_proposals VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                    (item['proposal_id'], company, mode, as_of, int(item['year']),
                     item['driver'], item.get('traditional'), item.get('proposed'),
                     item.get('rationale'), json.dumps(item.get('evidence_ids') or []),
                     item.get('filing_id'), item.get('page'), item.get('published_at'),
                     item.get('accounting_basis'), item.get('confidence'),
                     item.get('validation_status'), item.get('approval_status', STATUS_PROPOSED),
                     item.get('model_version'), run_id,
                     datetime.datetime.now(datetime.timezone.utc).isoformat()))
    finally:
        connection.close()


def stored(company: str, mode: str, as_of: str, db_path) -> list[dict]:
    connection = _connect(db_path)
    try:
        rows = connection.execute(
            'SELECT * FROM ai_proposals WHERE company=? AND mode=? AND research_pit=? '
            'ORDER BY year, driver', (company, mode, as_of)).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def decide(company: str, mode: str, as_of: str, db_path,
           decisions: dict[str, str]) -> dict:
    """Approve or reject proposals; only verified ones may be approved."""
    connection = _connect(db_path)
    try:
        with connection:
            for proposal_id, decision in decisions.items():
                row = connection.execute(
                    'SELECT validation_status FROM ai_proposals WHERE proposal_id=?',
                    (proposal_id,)).fetchone()
                if not row:
                    raise KeyError(f'Unknown proposal {proposal_id}')
                if decision == STATUS_APPROVED and row['validation_status'] != 'VERIFIED':
                    raise ValueError('An unverified proposal cannot be approved')
                if decision not in (STATUS_APPROVED, STATUS_REJECTED):
                    raise ValueError('Decision must be APPROVED or REJECTED')
                connection.execute(
                    'UPDATE ai_proposals SET approval_status=? WHERE proposal_id=?',
                    (decision, proposal_id))
    finally:
        connection.close()
    return {'approved': sorted(k for k, v in decisions.items() if v == STATUS_APPROVED),
            'rejected': sorted(k for k, v in decisions.items() if v == STATUS_REJECTED)}


def approved_assumptions(company: str, mode: str, as_of: str, db_path) -> dict:
    """The assumption overlay that may be applied to the Python model."""
    overlay: dict = {}
    for row in stored(company, mode, as_of, db_path):
        if row['approval_status'] != STATUS_APPROVED:
            continue
        if row['validation_status'] != 'VERIFIED':
            continue
        driver, year = row['driver'], int(row['year'])
        if driver.startswith('q4_'):
            overlay[driver] = float(row['proposed'])
        else:
            overlay.setdefault(driver, {})[year] = float(row['proposed'])
    return overlay


def investigate(company: str, mode: str, as_of: str, db_path, *,
                confirm_paid: bool, max_rounds: int = 2) -> dict:
    """Run the real AI investigation; refuses instead of fabricating results."""
    if not confirm_paid:
        return {'status': STATUS_NOT_AUTHORISED,
                'reason': 'A paid AI investigation requires explicit confirmation'}
    from . import ai_forecast_llm
    return ai_forecast_llm.run(company, mode, as_of, db_path, max_rounds=max_rounds)
