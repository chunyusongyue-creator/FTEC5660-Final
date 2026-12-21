"""Document supplement, pause/resume and model-quality extensions.

This module extends :mod:`src.agentic.review` with the mandatory supplement gate.
It deliberately reuses the review session, the override overlay and the existing
model; it does not create a second review system.

State machine (persisted in SQLite, validated server-side)::

    SCREENED ──(required data missing)──▶ AWAITING_DOCUMENT_SUPPLEMENT
                                              │ upload supplement
                                              ▼
                                   SUPPLEMENT_VALIDATING
                                       │            │
                                  complete      still missing
                                       ▼            ▼
                                  DATA_READY   AWAITING_DOCUMENT_SUPPLEMENT
                                       ▼
                       AWAITING_FINANCIAL_REVIEW (previous work retained)
                                              │
                        decline ──────────────▶ STOPPED_INSUFFICIENT_DATA

Formal modelling requires ``completeness.status == COMPLETE`` and
``review.status == REVIEW_ACCEPTED``; neither can be satisfied from the browser.
"""
from __future__ import annotations

import datetime
import json
import uuid
from pathlib import Path

from src.agentic import review, store
from src.finance import completeness, model, statements

STATUS_AWAITING_SUPPLEMENT = 'AWAITING_DOCUMENT_SUPPLEMENT'
STATUS_SUPPLEMENT_VALIDATING = 'SUPPLEMENT_VALIDATING'
STATUS_DATA_READY = 'DATA_READY'
STATUS_STOPPED = 'STOPPED_INSUFFICIENT_DATA'

OVERRIDE_UNSUPPORTED = 'UNSUPPORTED_MANUAL'
SUPPLEMENT_ACCEPTED = 'ACCEPTED'


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _new_id(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:16]


def init() -> None:
    """Add the supplement table; review.init() owns the shared column migration."""
    review.init()
    with store.conn() as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS financial_supplements(
            supplement_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
            workspace_id TEXT NOT NULL, filing_id TEXT, company TEXT, fiscal_year INTEGER,
            published_at TEXT, sha256 TEXT, note TEXT, reviewer TEXT, status TEXT,
            validation TEXT, created_at TEXT NOT NULL, UNIQUE(session_id,filing_id));
        ''')


def _guarded_update(session_id: str, workspace_id: str, expected, **fields) -> bool:
    """Compare-and-set transition: only one concurrent caller can move the session."""
    fields['updated_at'] = _now()
    assignments = ','.join(f'{key}=?' for key in fields)
    placeholders = ','.join('?' * len(expected))
    with store.conn() as db:
        cursor = db.execute(
            f'UPDATE financial_reviews SET {assignments} WHERE session_id=? AND '
            f'workspace_id=? AND status IN ({placeholders})',
            (*fields.values(), session_id, workspace_id, *expected))
        return cursor.rowcount == 1


def refresh_completeness(session_id: str, workspace_id: str, save: bool = True) -> dict:
    session = review.get_session(session_id, workspace_id)
    corrections = review._verified_corrections(session_id, workspace_id)
    result = completeness.assess_company(session['company'], review.session_data_path(session),
                                         tuple(session['years']), corrections or None,
                                         as_of=session['as_of_date'],
                                         evidence=review._verified_correction_evidence(
                                             session_id, workspace_id))
    if save:
        with store.conn() as db:
            db.execute('''UPDATE financial_reviews SET completeness_json=?, missing_json=?
                          WHERE session_id=? AND workspace_id=?''',
                       (json.dumps(result, ensure_ascii=False),
                        json.dumps(result['blocking_missing'], ensure_ascii=False),
                        session_id, workspace_id))
    return result


def get_missing(session: dict) -> list[dict]:
    return session.get('missing') or []


def supplements(session_id: str, workspace_id: str) -> list[dict]:
    with store.conn() as db:
        rows = db.execute('SELECT * FROM financial_supplements WHERE session_id=? AND '
                          'workspace_id=? ORDER BY created_at',
                          (session_id, workspace_id)).fetchall()
    return [dict(row) for row in rows]


def _filing_record(filing_id: str, data_path: str | None = None) -> dict | None:
    import sqlite3
    path = Path(data_path or store.DATA_DB).resolve()
    source = sqlite3.connect('file:' + str(path) + '?mode=ro',
                             uri=True)
    source.row_factory = sqlite3.Row
    try:
        row = source.execute('SELECT * FROM filings WHERE id=?', (filing_id,)).fetchone()
    finally:
        source.close()
    return dict(row) if row else None


# --------------------------------------------------------------------------- #
# Pause / resume
# --------------------------------------------------------------------------- #

def pause_for_supplement(session_id: str, workspace_id: str) -> dict:
    """Persist the pause: the session stops before screening and modelling."""
    review.init()
    init()
    result = refresh_completeness(session_id, workspace_id)
    if result['status'] == completeness.STATUS_COMPLETE:
        return review.get_session(session_id, workspace_id)
    _guarded_update(session_id, workspace_id,
                    (review.STATUS_SCREENED,), status=STATUS_AWAITING_SUPPLEMENT,
                    stage='AWAITING_DOCUMENT_SUPPLEMENT')
    review._event(session_id, workspace_id, 'MODELLING_PAUSED',
                  STATUS_AWAITING_SUPPLEMENT, 'system',
                  {'missing': [item['field'] for item in result['blocking_missing']]})
    return review.get_session(session_id, workspace_id)


def upload_supplement(session_id: str, workspace_id: str, filing_id: str,
                      note: str = '', reviewer: str = 'analyst') -> dict:
    """Link a supplementary filing, re-extract and resume from the paused stage.

    Idempotent: the supplement row is unique per session and filing, and a session
    already resumed is returned unchanged.  Concurrent callers race on a guarded
    status transition, so only one of them performs the re-extraction.
    """
    init()
    session = review.get_session(session_id, workspace_id)
    if session['status'] == STATUS_STOPPED:
        raise ValueError('This review was stopped; open a new supplement session instead')
    existing = [item for item in supplements(session_id, workspace_id)
                if item['filing_id'] == filing_id]
    # Idempotency: the same document attached to a session that already moved on is a
    # no-op, and a second concurrent caller must not re-run the re-extraction.
    if existing and session['status'] in (STATUS_DATA_READY, STATUS_SUPPLEMENT_VALIDATING,
                                          review.STATUS_AWAITING, review.STATUS_ACCEPTED,
                                          review.STATUS_MODEL):
        return session
    if session['status'] not in (STATUS_AWAITING_SUPPLEMENT, STATUS_SUPPLEMENT_VALIDATING,
                                 STATUS_DATA_READY):
        raise ValueError(f'Cannot attach a supplement while the session is {session["status"]}')
    filing = _filing_record(filing_id, review.session_data_path(session))
    if not filing:
        raise ValueError('Unknown filing id')
    if filing['company'] != session['company']:
        raise ValueError('The document belongs to a different company')
    if int(filing['year']) not in session['years']:
        raise ValueError('The document fiscal year is outside this review')
    if str(filing['published_at']) > session['as_of_date']:
        raise ValueError('The document was published after the as-of date')
    validation = [
        {'check': 'company', 'status': 'PASS', 'value': filing['company']},
        {'check': 'fiscal_year', 'status': 'PASS', 'value': filing['year']},
        {'check': 'published_at', 'status': 'PASS', 'value': filing['published_at']},
        {'check': 'sha256', 'status': 'PASS' if filing.get('sha256') else 'WARN',
         'value': filing.get('sha256')},
    ]
    with store.conn() as db:
        db.execute('''INSERT OR IGNORE INTO financial_supplements
            (supplement_id,session_id,workspace_id,filing_id,company,fiscal_year,
             published_at,sha256,note,reviewer,status,validation,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                   (_new_id('sp'), session_id, workspace_id, filing_id, filing['company'],
                    int(filing['year']), filing['published_at'], filing.get('sha256'),
                    note, reviewer, SUPPLEMENT_ACCEPTED,
                    json.dumps(validation, ensure_ascii=False), _now()))
    if not _guarded_update(session_id, workspace_id,
                           (STATUS_AWAITING_SUPPLEMENT,),
                           status=STATUS_SUPPLEMENT_VALIDATING,
                           stage='SUPPLEMENT_VALIDATING'):
        return review.get_session(session_id, workspace_id)
    review._event(session_id, workspace_id, 'SUPPLEMENT_UPLOADED',
                  STATUS_SUPPLEMENT_VALIDATING, reviewer,
                  {'filing_id': filing_id, 'sha256': filing.get('sha256')})
    # The extraction cache must not hide the newly linked document.
    statements._page_texts.cache_clear()
    # Parse the supplement itself so its figures can enter the reviewed data set.
    ingest = ingest_supplement_fields(session_id, workspace_id, filing_id, reviewer)
    review._event(session_id, workspace_id, 'SUPPLEMENT_PARSED',
                  STATUS_SUPPLEMENT_VALIDATING, reviewer,
                  {'added': len(ingest['added']), 'conflicts': len(ingest['conflicts']),
                   'rejected': len(ingest['rejected'])})
    result = refresh_completeness(session_id, workspace_id)
    complete = result['status'] == completeness.STATUS_COMPLETE
    if complete:
        _guarded_update(session_id, workspace_id, (STATUS_SUPPLEMENT_VALIDATING,),
                        status=STATUS_DATA_READY, stage='DATA_READY',
                        resume_checkpoint='AWAITING_FINANCIAL_REVIEW')
        review._rescreen(session_id, workspace_id)
        _guarded_update(session_id, workspace_id, (STATUS_DATA_READY,),
                        status=review.STATUS_AWAITING, stage='AWAITING_FINANCIAL_REVIEW')
        review._event(session_id, workspace_id, 'RESUMED', review.STATUS_AWAITING, 'system',
                      {'resume_checkpoint': 'AWAITING_FINANCIAL_REVIEW',
                       'previous_work_retained': True,
                       'investigation_rerun': False})
    else:
        _guarded_update(session_id, workspace_id, (STATUS_SUPPLEMENT_VALIDATING,),
                        status=STATUS_AWAITING_SUPPLEMENT,
                        stage='AWAITING_DOCUMENT_SUPPLEMENT')
        review._event(session_id, workspace_id, 'SUPPLEMENT_INSUFFICIENT',
                      STATUS_AWAITING_SUPPLEMENT, 'system',
                      {'still_missing': [item['field'] for item in result['blocking_missing']]})
    return review.get_session(session_id, workspace_id)


def _verify_in_filing(filing_id: str, data_path: str, metric: str, value: float,
                     page: int) -> dict:
    """Confirm a value is really present in the cited page of the cited filing."""
    pages = dict(statements._page_texts(filing_id, str(Path(data_path).resolve())))
    text = pages.get(int(page)) if page else None
    if text is None:
        return {'status': 'PENDING_VERIFICATION', 'verified': False,
                'detail': 'Cited page is not part of this filing'}
    labels = statements.FIELDS.get(metric, (None, ()))[1]
    unit_info = statements.report_unit_info(filing_id, str(Path(data_path).resolve()))
    unit_scale = (unit_info.get('scale', 1.0)
                  if unit_info.get('status') == 'FOUND' else 1.0)
    note_column = statements._has_note_column(text)
    for row, _mode in statements._candidate_rows(text.splitlines()):
        matched = statements._match(row, labels, skip_note_ref=note_column)
        if not matched:
            continue
        expected, _flipped = statements._sign_normalize(metric, matched[1][0])
        if statements.unit_for(metric) == statements.UNIT:
            expected *= unit_scale
        if abs(expected - float(value)) < 0.5:
            return {'status': 'VERIFIED', 'verified': True, 'page': int(page),
                    'detail': ('Value %s is the current-year column of %s on page %s of '
                               'the supplement' % ('{:,}'.format(expected), metric, page))}
    return {'status': 'PENDING_VERIFICATION', 'verified': False,
            'detail': 'No %s row on page %s reports %s' % (metric, page, '{:,}'.format(value))}


INSERT_SQL = ('INSERT INTO financial_overrides VALUES'
              '(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)')


def ingest_supplement_fields(session_id: str, workspace_id: str, filing_id: str,
                             reviewer: str = 'analyst') -> dict:
    """Extract the supplement's own figures and add the verified ones to the data set."""
    session = review.get_session(session_id, workspace_id)
    data_path = review.session_data_path(session)
    year = None
    for item in supplements(session_id, workspace_id):
        if item['filing_id'] == filing_id:
            year = int(item['fiscal_year'])
            break
    if year is None:
        raise ValueError('The supplement is not linked to this review')
    extracted = statements.extract_from_filing(filing_id, data_path)
    added, conflicts, rejected = [], [], []
    for metric, found in extracted.items():
        if metric not in statements.FIELDS:
            continue
        verification = _verify_in_filing(filing_id, data_path, metric, found['value'],
                                         found['page'])
        if not verification['verified']:
            rejected.append({'metric': metric, 'value': found['value'],
                             'detail': verification['detail']})
            continue
        entry = statements.load_year(session['company'], year, data_path,
                                     session['as_of_date'])
        current = entry['values'].get(metric)
        if current is not None and abs(float(current) - float(found['value'])) > 0.5:
            conflicts.append({'metric': metric, 'existing': current,
                              'supplement': found['value'], 'page': found['page']})
            continue
        if current is not None:
            continue
        with store.conn() as db:
            db.execute(INSERT_SQL,
                       (_new_id('ov'), session_id, workspace_id, metric, year, None,
                        float(found['value']), review.OVERRIDE_SOURCE,
                        'extracted from supplementary document', filing_id,
                        found['page'], 'VERIFIED', verification['detail'],
                        reviewer, _now()))
        added.append({'metric': metric, 'value': found['value'],
                      'page': found['page'], 'source_id': found['source_id']})
    if added:
        review._update(session_id, workspace_id,
                       data_version=session['data_version'] + 1)
        review._event(session_id, workspace_id, 'SUPPLEMENT_FIELDS_INGESTED', None,
                      reviewer, {'filing_id': filing_id, 'added': added,
                                 'conflicts': conflicts, 'rejected': len(rejected)})
    return {'added': added, 'conflicts': conflicts, 'rejected': rejected,
            'extracted_total': len(extracted)}


def _sync_completeness_status(session_id: str, workspace_id: str, assessed: dict,
                              reviewer: str | None = None, reason: str = '') -> None:
    """Resume only when every required field is complete; otherwise stay paused."""
    states = (STATUS_AWAITING_SUPPLEMENT, STATUS_DATA_READY,
              review.STATUS_CORRECTION, review.STATUS_SCREENED, review.STATUS_AWAITING)
    if assessed['status'] == completeness.STATUS_COMPLETE:
        _guarded_update(session_id, workspace_id, states,
                        status=review.STATUS_AWAITING, stage='AWAITING_FINANCIAL_REVIEW')
        review._event(session_id, workspace_id, 'RESUMED', review.STATUS_AWAITING,
                      reviewer or 'system', {'reason': reason or 'required data complete'})
    else:
        _guarded_update(session_id, workspace_id, states,
                        status=STATUS_AWAITING_SUPPLEMENT,
                        stage='AWAITING_DOCUMENT_SUPPLEMENT')


def manual_entry(session_id: str, workspace_id: str, payload: dict,
                 reviewer: str | None = None) -> dict:
    """Confirmed manual historical data, source-backed correction, or scenario input.

    A historical field that cannot be extracted may be supplied manually once the
    reviewer explicitly confirms it. It is stored as MANUAL_ENTRY with its own
    provenance and never becomes a filing disclosure or an Agent-verified value.
    Future forecast assumptions remain ANALYST_ASSUMPTION and never touch history.
    """
    init()
    session = review.get_session(session_id, workspace_id)
    if session['status'] == STATUS_STOPPED:
        raise ValueError('This review was stopped')
    reviewer = reviewer or payload.get('reviewer') or 'analyst'
    metric = payload.get('metric')
    if not metric:
        raise ValueError('metric is required')
    if metric in review.MODEL_ASSUMPTION_KEYS:
        # Future forecast assumptions are always a separate provenance class.
        return review.add_override(session_id, workspace_id,
                                   {**payload, 'kind': review.OVERRIDE_ANALYST}, reviewer)
    if metric not in set(statements.FIELDS) | {'shares_outstanding'}:
        raise ValueError('Unknown metric')
    if payload.get('manual_confirmed') is True:
        review.add_override(session_id, workspace_id,
                            {**payload, 'kind': review.OVERRIDE_MANUAL,
                             'manual_confirmed': True}, reviewer)
        result = refresh_completeness(session_id, workspace_id)
        _sync_completeness_status(session_id, workspace_id, result, reviewer,
                                  'confirmed manual entry')
        return review.get_session(session_id, workspace_id)
    supported = bool(payload.get('source_page')) and bool(payload.get('source_note'))
    if supported:
        review.add_override(session_id, workspace_id,
                            {**payload, 'kind': review.OVERRIDE_SOURCE}, reviewer)
        result = refresh_completeness(session_id, workspace_id)
        _sync_completeness_status(session_id, workspace_id, result, reviewer,
                                  'source-backed manual entry')
        return review.get_session(session_id, workspace_id)
    # Unconfirmed historical values remain a candidate and cannot unblock.
    with store.conn() as db:
        db.execute('''INSERT INTO financial_overrides VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                   (_new_id('ov'), session_id, workspace_id, metric,
                    payload.get('fiscal_year'), None, float(payload.get('new_value') or 0),
                    OVERRIDE_UNSUPPORTED, payload.get('reason'),
                    payload.get('source_note'), payload.get('source_page'),
                    'UNVERIFIED_CANDIDATE',
                    'No source evidence; cannot be used as a disclosed historical value',
                    reviewer, _now()))
    review._event(session_id, workspace_id, 'UNSUPPORTED_VALUE_RECORDED', session['status'],
                  reviewer, {'metric': metric, 'fiscal_year': payload.get('fiscal_year'),
                             'blocking_cleared': False})
    return review.get_session(session_id, workspace_id)


def decline_supplement(session_id: str, workspace_id: str, reviewer: str,
                       reason: str = '', confirmation: dict | None = None) -> dict:
    """Stop formal modelling. Nothing is generated; completed work is preserved."""
    init()
    session = review.get_session(session_id, workspace_id)
    if session['status'] == STATUS_STOPPED:
        return session
    if not (confirmation or {}).get('confirmed'):
        raise ValueError('Stopping requires explicit confirmation')
    payload = {
        'reviewer': reviewer,
        'reason': reason or 'The user declined to supply the missing financial data',
        'stopped_at': _now(),
        'missing': [item['field'] for item in session.get('missing') or []],
        'issues_preserved': len(session['issues']),
        'modelling_performed': False,
    }
    if not _guarded_update(session_id, workspace_id,
                           (STATUS_AWAITING_SUPPLEMENT, review.STATUS_CORRECTION,
                            review.STATUS_AWAITING, review.STATUS_SCREENED,
                            STATUS_DATA_READY),
                           status=STATUS_STOPPED, stage='STOPPED_INSUFFICIENT_DATA',
                           stopped_reason=json.dumps(payload, ensure_ascii=False),
                           model_payload=None, model_version=None):
        return review.get_session(session_id, workspace_id)
    review._event(session_id, workspace_id, 'STOPPED_INSUFFICIENT_DATA', STATUS_STOPPED,
                  reviewer, payload)
    return review.get_session(session_id, workspace_id)


def stopped_summary(session: dict) -> str:
    stopped = session.get('stopped_reason') or {}
    lines = ['# Incomplete Financial Investigation — Modelling Not Performed', '',
             f"Session {session['session_id']} · status {session['status']}", '']
    if stopped:
        lines += ['## Stop decision',
                  f"- Reviewer: {stopped.get('reviewer')}",
                  f"- Stopped at: {stopped.get('stopped_at')}",
                  f"- Reason: {stopped.get('reason')}", '']
    lines += ['## Missing data that blocked the model']
    for item in session.get('missing') or []:
        lines.append(f"- {item.get('fiscal_year')} {item.get('field')}: {item.get('reason')} "
                     f"({item.get('classification')})")
    lines += ['', '## Preserved work',
              f"- Screening issues preserved: {len(session.get('issues') or [])}",
              '- No three-statement forecast was generated.',
              '- No DCF valuation was generated.',
              '- No missing value was filled with an estimate.', '']
    investigation = [i for i in session.get('issues') or [] if i.get('investigation')]
    if investigation:
        lines += ['## Completed investigation']
        for issue in investigation:
            info = issue['investigation']
            lines.append(f"- {issue['issue_id']}: {info.get('verification_status')} "
                         f"(run {info.get('run_id')})")
    lines += ['', '> This is not a completed valuation and must not be presented as one.']
    return '\n'.join(lines) + '\n'


# --------------------------------------------------------------------------- #
# Model quality and valuation impact
# --------------------------------------------------------------------------- #

def model_quality(session: dict) -> dict:
    """Four transparent dimensions; never a single invented confidence number."""
    assessed = session.get('completeness') or {}
    blocking = assessed.get('blocking_count') or 0
    data_dimension = {
        'dimension': 'DATA_COMPLETENESS',
        'status': 'BLOCKED' if blocking else (
            'PASS' if (assessed.get('score') or 0) >= 1 else 'ATTENTION'),
        'required_total': assessed.get('required_total'),
        'required_present': assessed.get('required_present'),
        'blocking_count': blocking,
        'missing_fields': [item['field'] for item in session.get('missing') or []],
        'data_version': session.get('data_version'),
    }
    reconciliation = (session.get('screening') or {}).get('reconciliation') or {}
    # A mixed PASS / NOT_TESTABLE result is not a pass: the untested part could hide
    # a break, so the dimension reports ATTENTION until every check is testable.
    recon_status = 'NOT_TESTABLE'
    details = {}
    all_statuses = set()
    for key, rows in reconciliation.items():
        statuses = {row.get('status') for row in rows or []}
        details[key] = sorted(statuses)
        all_statuses |= statuses
    if 'FAIL' in all_statuses:
        recon_status = 'FAIL'
    elif all_statuses and all_statuses == {'PASS'}:
        recon_status = 'PASS'
    elif 'PASS' in all_statuses:
        recon_status = 'ATTENTION'
    else:
        recon_status = 'NOT_TESTABLE'
    payload = session.get('model_payload') or {}
    if payload.get('checks') and not payload['checks'].get('balance_sheet_balances'):
        recon_status = 'FAIL'
    unsourced = sum(1 for i in session.get('issues') or []
                    if i.get('confidence') == 'UNSOURCED')
    unverified_candidates = sum(1 for o in session.get('overrides') or []
                                if o.get('status') == 'UNVERIFIED_CANDIDATE')
    pending = sum(1 for o in session.get('overrides') or []
                  if o.get('status') not in ('VERIFIED', 'ANALYST_ASSUMPTION',
                                             'MANUAL_CONFIRMED', 'UNVERIFIED_CANDIDATE'))
    evidence_dimension = {
        'dimension': 'EVIDENCE_VERIFICATION',
        # Unresolved unsourced findings are an attention state, never a clean pass.
        'status': 'ATTENTION' if (unsourced or pending or unverified_candidates)
                  else 'PASS',
        'sourced_issues': sum(1 for i in session.get('issues') or []
                              if i.get('confidence') == 'SOURCED'),
        'unsourced_issues': sum(1 for i in session.get('issues') or []
                                if i.get('confidence') == 'UNSOURCED'),
        'verified_corrections': sum(1 for o in session.get('overrides') or []
                                    if o.get('status') == 'VERIFIED'),
        'manual_entries': sum(1 for o in session.get('overrides') or []
                              if o.get('kind') == review.OVERRIDE_MANUAL
                              and o.get('status') == review.STATUS_MANUAL_CONFIRMED),
        'pending_corrections': sum(1 for o in session.get('overrides') or []
                                   if o.get('status') not in ('VERIFIED', 'ANALYST_ASSUMPTION',
                                                              'MANUAL_CONFIRMED', 'UNVERIFIED_CANDIDATE')),
        'analyst_assumptions': sum(1 for o in session.get('overrides') or []
                                   if o.get('kind') == review.OVERRIDE_ANALYST),
        'unverified_candidates': sum(1 for o in session.get('overrides') or []
                                     if o.get('status') == 'UNVERIFIED_CANDIDATE'),
        'note': ('Agent-verified evidence and human-approved Wiki facts are different '
                 'things and are reported separately.'),
    }
    valuation = payload.get('valuation') or {}
    assumptions = payload.get('assumptions') or {}
    assumption_dimension = {
        'dimension': 'VALUATION_ASSUMPTION_RISK',
        'status': 'NOT_TESTABLE' if not valuation else 'ATTENTION',
        'wacc': valuation.get('wacc'),
        'terminal_growth': valuation.get('terminal_growth'),
        'terminal_value_share': valuation.get('terminal_value_share'),
        'cash_availability_ratio': valuation.get('cash_availability_ratio'),
        'unclassified_liabilities': (payload.get('liability_classification') or {}).get('unclassified'),
        'unclassified_cash_difference': (payload.get('cash_basis') or {}).get('gap'),
        'forecast_horizon_years': len(payload.get('forecast_years') or []),
        'payout_ratio_default_zero': all(
            (assumptions.get('payout_ratio') or {}).get(year) == 0
            for year in payload.get('forecast_years') or []),
        'note': ('WACC and terminal growth are illustrative analyst inputs; the terminal '
                 'value is a large share of EV and the horizon is three years.'),
    }
    dimensions = [data_dimension,
                  {'dimension': 'ACCOUNTING_RECONCILIATION', 'status': recon_status,
                   'details': details, 'note': 'NOT_TESTABLE is not a pass.'},
                  evidence_dimension, assumption_dimension]
    if blocking:
        overall = 'BLOCKED'
    elif recon_status == 'FAIL':
        overall = 'FAIL'
    elif any(dimension['status'] in ('ATTENTION', 'NOT_TESTABLE')
             for dimension in dimensions):
        overall = 'ATTENTION'
    else:
        overall = 'PASS'
    return {'overall': overall, 'dimensions': dimensions,
            'note': 'Overall status is never a single confidence percentage.'}


SUPPORTED_DRIVERS = ('revenue_growth', 'gross_margin', 'opex_ratio', 'capex_ratio',
                     'tax_rate', 'wacc', 'terminal_growth',
                     'q4_revenue_growth', 'q4_gross_margin', 'q4_net_margin',
                     'q4_cfo_margin')


def valuation_impact(session: dict, assumptions: dict | None = None,
                     issue_id: str | None = None) -> dict:
    """Recompute the model with adjusted assumptions and report the deltas."""
    if issue_id:
        known = {issue['issue_id'] for issue in session.get('issues') or []}
        if issue_id not in known:
            raise ValueError('The issue does not belong to this review session')
    for key in (assumptions or {}):
        if key not in SUPPORTED_DRIVERS:
            raise ValueError(f'{key} is not a supported valuation driver')
    if session['status'] not in (review.STATUS_ACCEPTED, review.STATUS_MODEL):
        raise ValueError('Valuation impact requires REVIEW_ACCEPTED data')
    assessed = session.get('completeness') or {}
    if assessed.get('blocking_count'):
        raise ValueError('Valuation impact is unavailable while data is incomplete')
    corrections = {o['metric']: {int(o['fiscal_year']): float(o['new_value'])}
                   for o in session['overrides']
                   if ((o['kind'] == review.OVERRIDE_SOURCE and o['status'] == 'VERIFIED')
                       or (o['kind'] == review.OVERRIDE_MANUAL
                           and o['status'] == review.STATUS_MANUAL_CONFIRMED
                           and o['metric'] in statements.FIELDS))}
    # Deep-merge by metric -> year: editing 2026 and 2027 for the same metric must
    # keep both years, not just the last one written.
    baseline_assumptions: dict[str, dict[int, float]] = {}
    for override in session['overrides']:
        if override['kind'] != review.OVERRIDE_ANALYST or not override['fiscal_year']:
            continue
        baseline_assumptions.setdefault(override['metric'], {})[
            int(override['fiscal_year'])] = float(override['new_value'])
    manual_shares = next((
        override for override in session['overrides']
        if override['kind'] == review.OVERRIDE_MANUAL
        and override['status'] == review.STATUS_MANUAL_CONFIRMED
        and override['metric'] == 'shares_outstanding'), None)
    if manual_shares:
        baseline_assumptions['shares_outstanding'] = float(manual_shares['new_value'])
        baseline_assumptions['shares_outstanding_source'] = {
            'shares': float(manual_shares['new_value']), 'filing_id': None,
            'published_at': None, 'page': None, 'source_id': None,
            'source_type': review.OVERRIDE_MANUAL, 'human_confirmed': True,
            'manual_confirmed': True, 'unit': 'shares',
            'reviewer': manual_shares['reviewer'],
            'fiscal_year': manual_shares['fiscal_year'],
            'as_of_date': session['as_of_date'],
            'reason': 'manually entered and confirmed by the reviewer; no filing source is claimed',
        }
    data_path = review.session_data_path(session)
    baseline = model.run(session['company'], data_path,
                         assumptions=baseline_assumptions or None,
                         overrides=corrections or None, as_of=session['as_of_date'])
    adjusted_input = json.loads(json.dumps(baseline_assumptions))
    for key, series in (assumptions or {}).items():
        if isinstance(series, dict):
            adjusted_input.setdefault(key, {}).update(series)
        else:
            # Q4 drivers are scalars: replacing them must not be treated as a dict.
            adjusted_input[key] = series
    adjusted = model.run(session['company'], data_path,
                         assumptions=adjusted_input or None,
                         overrides=corrections or None, as_of=session['as_of_date'])

    def metrics(payload):
        years = payload['scenarios']['base']['years']
        return {
            'revenue': [year['income_statement']['revenue'] for year in years],
            'net_profit': [year['income_statement']['net_profit'] for year in years],
            'cfo': [year['cash_flow']['cfo'] for year in years],
            'fcff': [row['fcff'] for row in payload['valuation']['forecast']],
            'enterprise_value': payload['valuation']['enterprise_value'],
            'equity_value': payload['valuation']['equity_value'],
            'value_per_share': payload['valuation']['value_per_share_cny'],
        }

    base_metrics, new_metrics = metrics(baseline), metrics(adjusted)
    delta = {}
    for key, base_value in base_metrics.items():
        new_value = new_metrics[key]
        if isinstance(base_value, list):
            delta[key] = [round((n or 0) - (b or 0), 2) for b, n in zip(base_value, new_value)]
        else:
            change = (new_value or 0) - (base_value or 0)
            delta[key] = {'absolute': round(change, 2),
                          'percent': round(change / base_value, 6) if base_value else None}
    return {'baseline': base_metrics, 'adjusted': new_metrics, 'delta': delta,
            'assumptions_applied': assumptions or {},
            'unit': 'CNY_thousand',
            'note': ('Deterministic recomputation by the existing Python model. Historical '
                     'disclosures, the reviewed data version and the Verified Wiki are '
                     'unchanged.'),
            'preview': False}
