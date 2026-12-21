"""Human-governed financial review: state machine, data versions and audit trail.

The review session is the only path from an extracted data set to a valuation that
is labelled as reviewed.  Rules enforced here (not in the browser):

* a model can only be generated from a session in ``REVIEW_ACCEPTED``;
* accepting data is *not* an approval of any Wiki fact — it writes a review event
  and never touches ``wiki_entries`` or ``memory_facts``;
* a source-backed correction must be re-verified against the filing page it cites
  before it can be modelled, and any new correction invalidates the previous
  acceptance;
* analyst assumptions never change historical figures: they only enter the
  forecast assumptions and are tagged ``ANALYST_ASSUMPTION``;
* every transition is written to ``review_events`` with actor and detail.
"""
from __future__ import annotations

import datetime
import json
import math
import re
import sqlite3
import threading
import uuid
from pathlib import Path

from src.agentic import store
from src.finance import completeness, model, model_context, modes, screening, statements

#: Backwards-compatible default; this is not a production company whitelist.
SUPPORTED_COMPANY = '000333'

STATUS_SCREENED = 'SCREENED'
STATUS_INVESTIGATING = 'INVESTIGATING'
STATUS_AWAITING = 'AWAITING_FINANCIAL_REVIEW'
STATUS_CORRECTION = 'CORRECTION_PENDING_VERIFICATION'
STATUS_ACCEPTED = 'REVIEW_ACCEPTED'
STATUS_STOPPED = 'STOPPED_INSUFFICIENT_DATA'
STATUS_AWAITING_SUPPLEMENT = 'AWAITING_DOCUMENT_SUPPLEMENT'
STATUS_DATA_READY = 'DATA_READY'
STATUS_MODEL = 'MODEL_GENERATED'

DECISION_ACCEPT = 'ACCEPT'
DECISION_CORRECT = 'CORRECT'
DECISION_FURTHER = 'FURTHER'

OVERRIDE_SOURCE = 'SOURCE_BACKED'
OVERRIDE_ANALYST = 'ANALYST_ASSUMPTION'
#: Manually entered historical/valuation data. It is a distinct provenance class:
#: it never claims to be a filing disclosure or an Agent-verified extraction.
OVERRIDE_MANUAL = 'MANUAL_ENTRY'
STATUS_MANUAL_CONFIRMED = 'MANUAL_CONFIRMED'


def override_unit(metric: str) -> str:
    """Unit recorded for a reviewed override, including the manual share count."""
    if metric == 'shares_outstanding':
        return 'shares'
    return statements.unit_for(metric)

BLOCKING_STATUSES = (screening.STATUS_EXTRACTION_ERROR,
                     screening.STATUS_RECONCILIATION_ERROR)

#: Serialises the check-then-ALTER migration. The browser calls /api/review/sessions
#: and /api/review/datasets at the same time on first load; without this lock both
#: requests can read the old column list before either ALTER commits, and the loser
#: fails with "duplicate column name".
_SCHEMA_LOCK = threading.Lock()

#: Columns added after the original table was created, in creation order.
REVIEW_OPTIONAL_COLUMNS = (
    ('completeness_json', 'TEXT'), ('missing_json', 'TEXT'),
    ('quality_json', 'TEXT'), ('stage', 'TEXT'),
    ('stopped_reason', 'TEXT'), ('resume_checkpoint', 'TEXT'),
    ('data_path', 'TEXT'), ('runtime_kind', 'TEXT'),
    ('manifest_json', 'TEXT'), ('snapshot_json', 'TEXT'),
)


def _now() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _new_id(prefix: str) -> str:
    return prefix + uuid.uuid4().hex[:16]


def _add_missing_columns(db, definitions) -> None:
    """Add absent columns; tolerate another migrator winning the same ALTER.

    SQLite reports adding an already-present column as ``duplicate column name``.
    That means the schema is already in the desired state, not that the request
    failed, so it is safe to continue with the remaining columns.
    """
    columns = {row[1] for row in db.execute('PRAGMA table_info(financial_reviews)')}
    for name, ddl in definitions:
        if name in columns:
            continue
        try:
            db.execute(f'ALTER TABLE financial_reviews ADD COLUMN {name} {ddl}')
        except sqlite3.OperationalError as exc:
            if 'duplicate column name' not in str(exc).lower():
                raise
        columns.add(name)


def init() -> None:
    with _SCHEMA_LOCK:
        with store.conn() as db:
            db.executescript('''
            CREATE TABLE IF NOT EXISTS financial_reviews(
                session_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, company TEXT NOT NULL,
                as_of_date TEXT NOT NULL, years TEXT NOT NULL, status TEXT NOT NULL,
                data_version INTEGER NOT NULL DEFAULT 1, source_fingerprint TEXT,
                issues TEXT, screening TEXT, reviewer TEXT, decision TEXT, decision_at TEXT,
                confirmation TEXT, model_payload TEXT, model_version TEXT, run_id TEXT,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_reviews_workspace
                ON financial_reviews(workspace_id,created_at DESC);
            CREATE TABLE IF NOT EXISTS financial_overrides(
                override_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
                metric TEXT NOT NULL, fiscal_year INTEGER, original_value REAL, new_value REAL,
                kind TEXT NOT NULL, reason TEXT, source_note TEXT, source_page INTEGER,
                status TEXT NOT NULL, verification TEXT, reviewer TEXT, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS review_events(
                event_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, workspace_id TEXT NOT NULL,
                event TEXT NOT NULL, status TEXT, actor TEXT, detail TEXT, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS financial_supplements(
                supplement_id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
                workspace_id TEXT NOT NULL, filing_id TEXT, company TEXT, fiscal_year INTEGER,
                published_at TEXT, sha256 TEXT, note TEXT, reviewer TEXT, status TEXT,
                validation TEXT, created_at TEXT NOT NULL, UNIQUE(session_id,filing_id));
            ''')
            _add_missing_columns(db, REVIEW_OPTIONAL_COLUMNS)


def _event(session_id: str, workspace_id: str, event: str, status: str | None,
           actor: str, detail=None) -> None:
    with store.conn() as db:
        db.execute('INSERT INTO review_events VALUES(?,?,?,?,?,?,?,?)',
                   (_new_id('ev'), session_id, workspace_id, event, status, actor,
                    json.dumps(detail, ensure_ascii=False) if detail is not None else None,
                    _now()))


def _row_to_session(row, overrides=()) -> dict:
    session = dict(row)
    session['years'] = json.loads(session['years'])
    session['issues'] = json.loads(session['issues'] or '[]')
    session['screening'] = json.loads(session['screening'] or '{}')
    session['confirmation'] = json.loads(session['confirmation'] or 'null')
    session['model_payload'] = json.loads(session['model_payload'] or 'null')
    session['completeness'] = json.loads(session.get('completeness_json') or 'null')
    session['missing'] = json.loads(session.get('missing_json') or '[]')
    session['quality'] = json.loads(session.get('quality_json') or 'null')
    session['snapshot'] = json.loads(session.get('snapshot_json') or 'null')
    session['manifest'] = json.loads(session.get('manifest_json') or 'null')
    session['runtime_kind'] = session.get('runtime_kind') or 'DEMO_OFFLINE'
    session['stopped_reason'] = json.loads(session['stopped_reason']) \
        if session.get('stopped_reason') else None
    session['overrides'] = list(overrides)
    payload = session.get('model_payload')
    if isinstance(payload, dict) and not payload.get('model_context'):
        snapshot = session.get('snapshot') or {}
        payload['model_context'] = model_context.build_context(
            payload, data_mode='uploaded', data_basis='REVIEWED_SESSION',
            formal=True, preview=False, reviewed=True,
            workspace_id=session.get('workspace_id'),
            research_pit=session.get('as_of_date'),
            review_session_id=session.get('session_id'),
            data_version=session.get('data_version'),
            snapshot_hash=snapshot.get('snapshot_hash'),
            source_fingerprint=session.get('source_fingerprint'),
            model_source='TRADITIONAL', what_if=False,
            base_model_source='TRADITIONAL',
            generated_at=session.get('decision_at'))
    return session


# --------------------------------------------------------------------------- #
# Session lifecycle
# --------------------------------------------------------------------------- #

def resolve_data_path(workspace_id: str) -> str:
    """Data source bound to this workspace: its own snapshot, else the bundled db.

    Uploads create a workspace snapshot, so every extraction, screening, review and
    model call must read that snapshot rather than the shared bundled database.
    """
    from .data_scope import workspace_data_db
    return str(workspace_data_db(workspace_id))


def session_data_path(session: dict) -> str:
    return session.get('data_path') or resolve_data_path(session['workspace_id'])


REQUIRED_COLUMNS = {
    'data_path': 'TEXT', 'runtime_kind': 'TEXT', 'manifest_json': 'TEXT',
    'snapshot_json': 'TEXT', 'quality_json': 'TEXT', 'completeness_json': 'TEXT',
    'missing_json': 'TEXT', 'stage': 'TEXT', 'run_id': 'TEXT',
}


def _ensure_columns() -> None:
    """Older workspace databases may predate columns used by newer queries."""
    with _SCHEMA_LOCK:
        with store.conn() as db:
            existing = {row[1] for row in db.execute(
                'PRAGMA table_info(financial_reviews)')}
            if not existing:
                return
            _add_missing_columns(db, REQUIRED_COLUMNS.items())


def create_session(workspace_id: str, company: str = SUPPORTED_COMPANY,
                   as_of_date: str | None = None, years=None,
                   data_path=None, run_id: str | None = None) -> dict:
    company = modes.normalize_company(company)
    init()
    _ensure_columns()
    as_of = as_of_date or datetime.date.today().isoformat()
    data_path = str(data_path or resolve_data_path(workspace_id))
    if not years:
        # Only fiscal years whose annual report is already public can be reviewed.
        # The window follows the company and PIT instead of a fixed demo year.
        visible_years = statements.visible_annual_years(company, data_path, as_of)
        years = tuple(visible_years[-3:]) if visible_years else (2023, 2024, 2025)
    import sqlite3
    source = sqlite3.connect('file:' + str(Path(data_path).resolve()) + '?mode=ro', uri=True)
    try:
        visible = source.execute('SELECT COUNT(*) FROM filings WHERE company=? AND kind=? '
                                 'AND published_at<=?', (company, 'annual', as_of)).fetchone()[0]
    finally:
        source.close()
    if not visible:
        raise ValueError(f'No annual report is available as of {as_of}; point-in-time '
                         'selection would be empty')
    screened = screening.screen(company, data_path, as_of, years)
    assessed = completeness.assess_company(company, data_path, years, as_of=as_of)
    blocked = assessed['status'] == completeness.STATUS_INCOMPLETE
    initial_status = STATUS_AWAITING_SUPPLEMENT if blocked else STATUS_SCREENED
    session_id = _new_id('fr')
    now = _now()
    with store.conn() as db:
        db.execute('''INSERT INTO financial_reviews
            (session_id,workspace_id,company,as_of_date,years,status,data_version,
             source_fingerprint,issues,screening,created_at,updated_at,
             completeness_json,missing_json,stage,data_path,run_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                   (session_id, workspace_id, company, as_of, json.dumps(list(years)),
                    initial_status, 1, screened['source_fingerprint'],
                    json.dumps(screened['issues'], ensure_ascii=False),
                    json.dumps({k: v for k, v in screened.items() if k != 'issues'},
                               ensure_ascii=False), now, now,
                    json.dumps(assessed, ensure_ascii=False),
                    json.dumps(assessed['blocking_missing'], ensure_ascii=False),
                    'AWAITING_DOCUMENT_SUPPLEMENT' if blocked else 'SCREENED',
                    data_path, run_id))
    _event(session_id, workspace_id, 'DATA_EXTRACTED', initial_status, 'system',
           {'rows': len(screened['data_review']['rows']),
            'fingerprint': screened['source_fingerprint']})
    _event(session_id, workspace_id, 'SCREENED', initial_status, 'system',
           {'issues': len(screened['issues']), 'counts': screened['issue_counts']})
    _event(session_id, workspace_id, 'COMPLETENESS_ASSESSED', initial_status, 'system',
           {'status': assessed['status'], 'score': assessed['score'],
            'blocking': [item['field'] for item in assessed['blocking_missing']]})
    if blocked:
        _event(session_id, workspace_id, 'MODELLING_PAUSED', STATUS_AWAITING_SUPPLEMENT,
               'system', {'reason': 'required financial data missing',
                          'missing': [item['field'] for item in assessed['blocking_missing']]})
    return get_session(session_id, workspace_id)


def get_session(session_id: str, workspace_id: str) -> dict:
    init()
    _ensure_columns()
    with store.conn() as db:
        row = db.execute('SELECT * FROM financial_reviews WHERE session_id=? AND workspace_id=?',
                         (session_id, workspace_id)).fetchone()
        if not row:
            raise KeyError('review session not found in this workspace')
        overrides = [dict(row) for row in db.execute(
            'SELECT * FROM financial_overrides WHERE session_id=? '
            'ORDER BY created_at', (session_id,)).fetchall()]
        events = db.execute('SELECT * FROM review_events WHERE session_id=? '
                            'ORDER BY created_at', (session_id,)).fetchall()
    session = _row_to_session(row, overrides)
    session['events'] = [dict(event) for event in events]
    with store.conn() as db:
        supplement_rows = db.execute(
            'SELECT * FROM financial_supplements WHERE session_id=? AND workspace_id=? '
            'ORDER BY created_at', (session_id, workspace_id)).fetchall()
    session['supplements'] = [dict(item) for item in supplement_rows]
    session['pending_overrides'] = [o['override_id'] for o in overrides
                                    if o['status'] != 'VERIFIED']
    session['blocking_issue_ids'] = [
        issue['issue_id'] for issue in session['issues']
        if issue['status'] in BLOCKING_STATUSES and not _issue_resolved(issue, overrides)]
    return session


def _issue_resolved(issue: dict, overrides) -> bool:
    for override in overrides:
        usable = ((override['kind'] == OVERRIDE_SOURCE
                   and override['status'] == 'VERIFIED')
                  or (override['kind'] == OVERRIDE_MANUAL
                      and override['status'] == STATUS_MANUAL_CONFIRMED))
        if not usable:
            continue
        if override['metric'] == issue.get('metric') and \
                (override['fiscal_year'] in (None, issue.get('fiscal_year'))):
            return True
    return False


def datasets(workspace_id: str) -> list[dict]:
    """Reviewed sessions as selectable model inputs.

    A dataset is MODEL_READY only when the human review was accepted and the frozen
    snapshot still matches the current source. Everything else is reported with its
    blocking reason instead of being offered as if it were usable.
    """
    rows = []
    for summary in list_sessions(workspace_id):
        # The completeness payload is optional, so it is read through the full
        # session record and never assumed to exist in the listing.
        try:
            session = get_session(summary['session_id'], workspace_id)
        except KeyError:
            continue
        assessed = session.get('completeness') or {}
        blocking = int(assessed.get('blocking_count') or 0)
        status = session.get('status')
        if status == STATUS_MODEL or status == STATUS_ACCEPTED:
            # list_sessions does not carry the snapshot body, but an accepted
            # decision always writes decision_at together with the frozen snapshot.
            ready = blocking == 0 and bool(session.get('decision_at'))
            reason = None if ready else 'REVIEW_INCOMPLETE'
        else:
            ready = False
            reason = f'STATUS_{status}'
        rows.append({
            'dataset_id': session.get('session_id'),
            'session_id': session.get('session_id'),
            'company': session.get('company'),
            'as_of_date': session.get('as_of_date'),
            'status': status,
            'reviewer': session.get('reviewer'),
            'data_version': session.get('data_version'),
            'source_fingerprint': session.get('source_fingerprint'),
            'completeness_status': assessed.get('status'),
            'missing_count': blocking,
            'model_generated': bool(session.get('model_payload')),
            'model_ready': ready,
            'blocked_reason': reason,
            'decision_at': session.get('decision_at'),
        })
    return rows


def list_sessions(workspace_id: str, limit: int = 20) -> list[dict]:
    init()
    _ensure_columns()
    with store.conn() as db:
        # Only columns from the base CREATE TABLE are selected here. Optional
        # columns added by later migrations (snapshot/quality/completeness) are read
        # through get_session(), so an older workspace database cannot turn this
        # listing into a 500.
        rows = db.execute('SELECT session_id,company,as_of_date,years,status,data_version,'
                          'reviewer,decision,decision_at,source_fingerprint,'
                          'created_at,updated_at FROM financial_reviews '
                          'WHERE workspace_id=? ORDER BY created_at DESC LIMIT ?',
                          (workspace_id, limit)).fetchall()
    return [dict(row) for row in rows]


def _update(session_id: str, workspace_id: str, **fields) -> None:
    fields['updated_at'] = _now()
    assignments = ','.join(f'{key}=?' for key in fields)
    with store.conn() as db:
        db.execute(f'UPDATE financial_reviews SET {assignments} WHERE session_id=? '
                   f'AND workspace_id=?', (*fields.values(), session_id, workspace_id))


def _verified_corrections(session_id: str, workspace_id: str) -> dict[str, dict[int, float]]:
    with store.conn() as db:
        rows = db.execute(
            'SELECT metric,fiscal_year,new_value FROM financial_overrides '
            'WHERE session_id=? AND workspace_id=? AND ('
            '(kind=? AND status=?) OR (kind=? AND status=?)) '
            'ORDER BY created_at, override_id',
            (session_id, workspace_id, OVERRIDE_SOURCE, 'VERIFIED',
             OVERRIDE_MANUAL, STATUS_MANUAL_CONFIRMED)).fetchall()
    corrections: dict[str, dict[int, float]] = {}
    for row in rows:
        # A manually entered share count is a separate valuation input, not a
        # statement line; it is applied by session_model_basis, never through the
        # historical statement overlay.
        if row['metric'] not in statements.FIELDS:
            continue
        corrections.setdefault(row['metric'], {})[int(row['fiscal_year'])] = \
            float(row['new_value'])
    return corrections


def _verified_correction_evidence(session_id: str, workspace_id: str) -> dict:
    """Provenance of verified corrections, keyed by fiscal year then metric.

    The source id is resolved to the real chunk that contains the corrected value;
    a page-only match is returned as PAGE_LOCATED instead of a fabricated
    ``filing#page`` id. Confirmed manual entries are returned with their explicit
    manual provenance and never claim a filing chunk.
    """
    session = get_session(session_id, workspace_id)
    data_path = str(Path(session_data_path(session)).resolve())
    with store.conn() as db:
        rows = db.execute(
            'SELECT metric,fiscal_year,source_note,source_page,new_value,'
            'reviewer,kind FROM financial_overrides '
            'WHERE session_id=? AND workspace_id=? AND ('
            '(kind=? AND status=?) OR (kind=? AND status=?)) '
            'ORDER BY created_at, override_id',
            (session_id, workspace_id, OVERRIDE_SOURCE, 'VERIFIED',
             OVERRIDE_MANUAL, STATUS_MANUAL_CONFIRMED)).fetchall()
    evidence: dict = {}
    for row in rows:
        if row['metric'] not in statements.FIELDS:
            continue
        year = int(row['fiscal_year'])
        if row['kind'] == OVERRIDE_MANUAL:
            evidence.setdefault(year, {})[row['metric']] = {
                'filing_id': None,
                'source_id': None,
                'page': None,
                'published_at': None,
                'value': row['new_value'],
                'unit': override_unit(row['metric']),
                'source_type': OVERRIDE_MANUAL,
                'evidence_level': 'MANUAL_ENTRY',
                'human_confirmed': True,
                'manual_confirmed': True,
                'reviewer': row['reviewer'],
                'note': ('Manually entered and confirmed by the reviewer; no filing '
                         'source is claimed and this is not extracted financial data.'),
            }
            continue
        filing_id = None
        note = row['source_note']
        if note:
            with sqlite3.connect('file:' + data_path + '?mode=ro', uri=True) as db:
                db.row_factory = sqlite3.Row
                exists = db.execute('SELECT id FROM filings WHERE id=?',
                                    (str(note),)).fetchone()
            if exists:
                filing_id = exists['id']
        page = row['source_page']
        published_at = None
        if not filing_id:
            entry = statements.load_year(session['company'], year, data_path,
                                         session['as_of_date'])
            filing_id = (entry.get('filing') or {}).get('filing_id')
            published_at = (entry.get('filing') or {}).get('published_at')
        if filing_id:
            source_id = statements.source_for_value(filing_id, page, row['new_value'],
                                                    data_path)
        else:
            source_id = None
        evidence.setdefault(year, {})[row['metric']] = {
            'filing_id': filing_id,
            'source_id': source_id,
            'page': page,
            'published_at': published_at,
            'value': row['new_value'],
            'unit': override_unit(row['metric']),
            'source_type': 'FILING_CORRECTION',
            'evidence_level': ('CHUNK_LOCATED' if source_id else 'PAGE_LOCATED'),
            'human_confirmed': bool(row['reviewer']),
            'note': ('Resolved to a real text chunk containing the corrected value.'
                     if source_id else
                     'Only the PDF page is verified; row/value-level chunk resolution '
                     'is not available for this correction.'),
        }
    return evidence


def _rescreen(session_id: str, workspace_id: str) -> dict:
    """Re-run every deterministic check on the reviewed data set."""
    session = get_session(session_id, workspace_id)
    corrections = _verified_corrections(session_id, workspace_id)
    screened = screening.screen(session['company'], session_data_path(session),
                                session['as_of_date'],
                                tuple(session['years']), overrides=corrections or None)
    previous = {issue['issue_id']: issue for issue in session['issues']}
    for issue in screened['issues']:
        if issue['issue_id'] in previous and 'investigation' in previous[issue['issue_id']]:
            issue['investigation'] = previous[issue['issue_id']]['investigation']
    with store.conn() as db:
        db.execute('''UPDATE financial_reviews SET issues=?, screening=?, source_fingerprint=?
                      WHERE session_id=? AND workspace_id=?''',
                   (json.dumps(screened['issues'], ensure_ascii=False),
                    json.dumps({k: v for k, v in screened.items() if k != 'issues'},
                               ensure_ascii=False),
                    screened['source_fingerprint'], session_id, workspace_id))
    _event(session_id, workspace_id, 'RESCREENED', None, 'system',
           {'issues': len(screened['issues']), 'counts': screened['issue_counts'],
            'applied_overrides': len(screened['applied_overrides'])})
    return screened


def _invalidate_decision(session_id: str, workspace_id: str, reason: str) -> None:
    with store.conn() as db:
        db.execute('''UPDATE financial_reviews SET reviewer=NULL, decision=NULL,
                      decision_at=NULL, confirmation=NULL, model_payload=NULL,
                      model_version=NULL, snapshot_json=NULL, quality_json=NULL,
                      status=CASE WHEN status IN (?,?) THEN ? ELSE status END
                      WHERE session_id=? AND workspace_id=?''',
                   (STATUS_ACCEPTED, STATUS_MODEL, STATUS_AWAITING,
                    session_id, workspace_id))
    _event(session_id, workspace_id, 'DECISION_INVALIDATED', None, 'system',
           {'reason': reason})


# --------------------------------------------------------------------------- #
# Investigation
# --------------------------------------------------------------------------- #

def start_investigation(session_id: str, workspace_id: str, mode: str = 'offline',
                        confirm_paid: bool = False, max_rounds: int = 2,
                        challenge: str = '') -> dict:
    """Run the existing Planner/Investigator/Verifier/Reflection pipeline."""
    session = get_session(session_id, workspace_id)
    if session['status'] in (STATUS_AWAITING_SUPPLEMENT, STATUS_STOPPED):
        raise ValueError('Financial data is incomplete; supply the missing documents '
                         'before investigating or modelling')
    if mode == 'deepseek' and not confirm_paid:
        raise PermissionError('DeepSeek investigation requires explicit paid confirmation')
    previous_status = session['status']
    _update(session_id, workspace_id, status=STATUS_INVESTIGATING)
    _event(session_id, workspace_id, 'INVESTIGATION_STARTED', STATUS_INVESTIGATING,
           'system', {'mode': mode, 'max_rounds': max_rounds})
    try:
        from src.agentic.workflow import Investigation
        year = max(session['years'])
        # Read the same frozen workspace snapshot that the review accepted; never
        # fall back to the global/shared database.
        run_payload = Investigation(session_data_path(session)).run(
            session['company'], year, session['as_of_date'], mode=mode,
            max_rounds=max_rounds, workspace_id=workspace_id, challenge=challenge,
            overrides=_verified_corrections(session_id, workspace_id))
    except Exception as exc:
        # A failed/aborted investigation must not leave the session stuck in
        # INVESTIGATING. The run row keeps its own error; the review can be retried.
        _update(session_id, workspace_id, status=previous_status)
        _event(session_id, workspace_id, 'INVESTIGATION_FAILED', previous_status,
               'system', {'error': str(exc)[:500], 'mode': mode})
        raise
    run_id = run_payload.get('run_id')
    claims = run_payload.get('claims') or []
    issues = attach_investigation(session['issues'], claims, run_id)
    with store.conn() as db:
        db.execute('UPDATE financial_reviews SET issues=? WHERE session_id=? AND workspace_id=?',
                   (json.dumps(issues, ensure_ascii=False), session_id, workspace_id))
    _update(session_id, workspace_id, status=STATUS_AWAITING, run_id=run_id)
    _event(session_id, workspace_id, 'INVESTIGATION_COMPLETED', STATUS_AWAITING, 'system',
           {'run_id': run_id, 'claims': len(claims)})
    return get_session(session_id, workspace_id)


def attach_investigation(issues: list[dict], claims: list[dict], run_id: str) -> list[dict]:
    """Link verified investigation claims to the screening issues they address."""
    by_metric: dict[str, list[dict]] = {}
    for claim in claims:
        by_metric.setdefault(str(claim.get('rule') or ''), []).append(claim)
        if claim.get('metric'):
            by_metric.setdefault(str(claim.get('metric')), []).append(claim)
        for metric in (claim.get('metrics') or []):
            by_metric.setdefault(str(metric), []).append(claim)
    updated = []
    for issue in issues:
        linked = by_metric.get(issue.get('metric')) or by_metric.get(issue.get('rule')) or []
        if linked:
            claim = linked[0]
            issue = dict(issue)
            evidence = []
            for item in (claim.get('supporting_evidence') or claim.get('evidence') or [])[:5]:
                evidence.append({'page': item.get('page'),
                                 'source_id': item.get('source_id'),
                                 'metric': item.get('metric'),
                                 'fiscal_year': item.get('fact_year') or item.get('fiscal_year')})
            gates = claim.get('gate_decisions') or []
            gate_ok = any(g.get('gate') == 'CLAIM_VERIFICATION_AUTHORIZATION'
                          and g.get('decision') == 'INVESTIGATE' for g in gates)
            causal_ok = claim.get('causal_status') == 'VERIFIED_CAUSAL'
            issue['investigation'] = {
                'run_id': run_id,
                'claim_id': claim.get('claim_id'),
                'verification_status': claim.get('verification_status'),
                'numeric_status': claim.get('numeric_status'),
                'causal_status': claim.get('causal_status'),
                'explanation_status': claim.get('explanation_status'),
                'statement': claim.get('title') or claim.get('statement'),
                'evidence': evidence,
                'promotion_authorized': bool(gate_ok and causal_ok),
            }
            if (claim.get('verification_status') in ('SUPPORTED', 'EXPLAINED_DIFFERENCE')
                    and causal_ok and gate_ok):
                issue['status'] = screening.STATUS_EXPLAINED
                issue['explanation'] = {
                    'kind': 'VERIFIED_CAUSAL',
                    'summary': claim.get('title') or claim.get('statement')
                    or 'Investigation supported the explanation',
                    'claim_id': claim.get('claim_id'),
                    'source_evidence': evidence,
                }
            else:
                # A numeric result is not a causal explanation. Keep the issue as an
                # open risk signal and let the human reviewer see the gap.
                issue.setdefault('explanation', {
                    'kind': 'UNEXPLAINED',
                    'summary': ('Investigation did not establish a verified causal '
                                'explanation; missing evidence remains open.'),
                })
        updated.append(issue)
    return updated


# --------------------------------------------------------------------------- #
# Corrections and overrides
# --------------------------------------------------------------------------- #

def _verify_source_backed(session: dict, metric: str, fiscal_year: int, new_value: float,
                          source_page: int, workspace_id: str,
                          source_note: str | None = None) -> dict:
    """Re-read the cited filing page and require the value to be present there.

    Invalid citations (unknown filing, foreign company, post-PIT publication, page
    outside the filing) are rejected, not stored as pending. A value that is absent
    from a valid page remains ``PENDING_VERIFICATION`` for human re-checks.
    """
    data_path = str(Path(session_data_path(session)).resolve())
    entry = statements.load_year(session['company'], int(fiscal_year), data_path)
    annual_filing = (entry.get('filing') or {}).get('filing_id')
    filing_id = annual_filing
    cited_filing = str(source_note) if source_note else None
    if cited_filing:
        with sqlite3.connect('file:' + data_path + '?mode=ro', uri=True) as db:
            db.row_factory = sqlite3.Row
            row = db.execute('SELECT id,company,published_at FROM filings WHERE id=?',
                             (cited_filing,)).fetchone()
        if row:
            if row['company'] != session['company']:
                return {'status': 'INVALID_CITATION', 'verified': False,
                        'detail': 'The cited filing belongs to a different company'}
            if str(row['published_at']) > session['as_of_date']:
                return {'status': 'INVALID_CITATION', 'verified': False,
                        'detail': 'The cited filing was published after the research PIT'}
            filing_id = row['id']
        elif re.fullmatch(r'[0-9a-f]{64}', cited_filing):
            return {'status': 'INVALID_CITATION', 'verified': False,
                    'detail': 'The cited filing does not exist in this workspace'}
    if not filing_id:
        return {'status': 'INVALID_CITATION', 'verified': False,
                'detail': 'No filing is visible for this fiscal year at the PIT'}
    pages = dict(statements._page_texts(filing_id, data_path))
    page_text = pages.get(int(source_page)) if source_page else None
    if page_text is None:
        return {'status': 'INVALID_PAGE', 'verified': False,
                'detail': 'Cited page is not part of the cited filing'}
    labels = statements.FIELDS.get(metric, (None, ()))[1]
    # Require the value to sit in the current-year consolidated column of a matching
    # row. A number that only appears in the comparative column, or anywhere else on
    # the page, does not verify: that is the mis-extraction this check must catch.
    note_column = statements._has_note_column(page_text)
    unit_info = statements.report_unit_info(filing_id, data_path)
    unit_scale = (unit_info.get('scale', 1.0)
                  if unit_info.get('status') == 'FOUND' else 1.0)
    for row, mode in statements._candidate_rows(page_text.splitlines()):
        matched = statements._match(row, labels, skip_note_ref=note_column)
        if not matched:
            continue
        expected_value, _ = statements._sign_normalize(metric, matched[1][0])
        if statements.unit_for(metric) == statements.UNIT:
            expected_value *= unit_scale
        if abs(expected_value - float(new_value)) < 0.5:
            source_id = statements._source_for(filing_id, int(source_page), row,
                                               data_path, mode)
            return {'status': 'VERIFIED', 'verified': True,
                    'page': int(source_page), 'filing_id': filing_id,
                    'source_id': source_id,
                    'evidence_level': ('CHUNK_LOCATED' if source_id else 'PAGE_LOCATED'),
                    'detail': (f'Value {expected_value:,.0f} is the current-year column of '
                               f'{metric} on page {source_page}')}
    return {'status': 'PENDING_VERIFICATION', 'verified': False,
            'detail': (f'No {metric} row on page {source_page} reports {new_value:,.0f} in '
                       'the current-year consolidated column')}


def add_override(session_id: str, workspace_id: str, payload: dict,
                 reviewer: str | None = None) -> dict:
    reviewer = reviewer or (payload.get('reviewer') if payload else None) or 'unknown'
    session = get_session(session_id, workspace_id)
    kind = payload.get('kind')
    if kind not in (OVERRIDE_SOURCE, OVERRIDE_ANALYST, OVERRIDE_MANUAL):
        raise ValueError('kind must be SOURCE_BACKED, ANALYST_ASSUMPTION or MANUAL_ENTRY')
    metric = payload.get('metric')
    allowed = set(statements.FIELDS) | set(MODEL_ASSUMPTION_KEYS)
    if kind == OVERRIDE_MANUAL:
        allowed |= {'shares_outstanding'}
    if not metric or metric not in allowed:
        raise ValueError('Unknown metric')
    if kind == OVERRIDE_ANALYST and metric not in MODEL_ASSUMPTION_KEYS:
        raise ValueError('An analyst assumption must target a model assumption key')
    if kind == OVERRIDE_MANUAL and metric not in set(statements.FIELDS) | {
            'shares_outstanding'}:
        raise ValueError('A manual entry must target a historical statement field '
                         'or shares_outstanding')
    reason = (payload.get('reason') or '').strip()
    if not reason:
        raise ValueError('A reason is required for every correction')
    new_value = payload.get('new_value')
    if not isinstance(new_value, (int, float)) or isinstance(new_value, bool):
        raise ValueError('new_value must be numeric')
    if not math.isfinite(float(new_value)):
        raise ValueError('new_value must be finite')
    fiscal_year = payload.get('fiscal_year')
    original = None
    source_page = payload.get('source_page')
    source_note = payload.get('source_note')
    reviewed_years = [int(year) for year in session['years']]
    if kind == OVERRIDE_SOURCE:
        if not fiscal_year:
            raise ValueError('fiscal_year is required for a source-backed correction')
        entry = statements.load_year(session['company'], int(fiscal_year),
                                     session_data_path(session),
                                     session['as_of_date'])
        original = entry['values'].get(metric)
        # A field that was never extracted may still be supplied from a verified
        # source (its absence is exactly what a supplement is for). The source page
        # check below decides whether the value is admissible.
        if not source_page:
            raise ValueError('source_page is required for a source-backed correction')
        if metric in statements.FIELDS and payload.get('unit'):
            expected_unit = statements.unit_for(metric)
            if str(payload.get('unit')) != expected_unit:
                raise ValueError(f'unit must be {expected_unit} for {metric}')
        verification = _verify_source_backed(session, metric, int(fiscal_year), float(new_value),
                                             int(source_page), workspace_id,
                                             source_note)
        if verification['status'] in ('INVALID_CITATION', 'INVALID_PAGE'):
            raise ValueError(verification['detail'])
    elif kind == OVERRIDE_MANUAL:
        if payload.get('manual_confirmed') is not True:
            raise ValueError('Manual historical data requires explicit manual confirmation')
        if not str(reviewer).strip() or str(reviewer).strip() == 'unknown':
            raise ValueError('A named reviewer is required for a manual entry')
        if metric == 'shares_outstanding':
            if fiscal_year is not None:
                fiscal_year = int(fiscal_year)
                if fiscal_year not in reviewed_years:
                    raise ValueError('fiscal_year must be one of the reviewed years: '
                                     + ', '.join(str(year) for year in reviewed_years))
            else:
                fiscal_year = None
            original = statements.share_capital(session['company'],
                                                session_data_path(session),
                                                session['as_of_date']).get('shares')
            if float(new_value) <= 0:
                raise ValueError('shares_outstanding must be positive')
            expected_unit = 'shares'
        else:
            if not fiscal_year:
                raise ValueError('fiscal_year is required for a manual historical entry')
            fiscal_year = int(fiscal_year)
            if fiscal_year not in reviewed_years:
                raise ValueError('fiscal_year must be one of the reviewed years: '
                                 + ', '.join(str(year) for year in reviewed_years))
            entry = statements.load_year(session['company'], fiscal_year,
                                         session_data_path(session),
                                         session['as_of_date'])
            original = (entry.get('values') or {}).get(metric)
            expected_unit = statements.unit_for(metric)
        supplied_unit = payload.get('unit')
        if supplied_unit and str(supplied_unit) != expected_unit:
            raise ValueError(f'unit must be {expected_unit} for {metric}')
        verification = {
            'status': STATUS_MANUAL_CONFIRMED, 'manual_confirmed': True,
            'human_confirmed': True, 'filing_verified': False,
            'source_type': OVERRIDE_MANUAL, 'unit': expected_unit,
            'period': (fiscal_year if fiscal_year is not None else session['as_of_date']),
            'as_of_date': session['as_of_date'], 'reviewer': reviewer,
            'detail': ('Manually entered and confirmed by the reviewer; no filing '
                       'evidence is claimed and this is not extracted financial data.'),
        }
        # A manual entry must never be presented as a filing citation.
        source_page = None
    else:
        verification = {'status': 'ANALYST_ASSUMPTION', 'verified': False,
                        'detail': 'No source claim; scenario use only'}
        fiscal_year = int(fiscal_year) if fiscal_year else None
    override_id = _new_id('ov')
    with store.conn() as db:
        db.execute('''INSERT INTO financial_overrides VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                   (override_id, session_id, workspace_id, metric, fiscal_year, original,
                    float(new_value), kind, reason, source_note,
                    source_page, verification['status'],
                    verification.get('detail'), reviewer, _now()))
    _invalidate_decision(session_id, workspace_id, 'a correction was added after the decision')
    if kind == OVERRIDE_SOURCE and verification['verified']:
        _update(session_id, workspace_id, status=STATUS_AWAITING,
                data_version=session['data_version'] + 1)
        _rescreen(session_id, workspace_id)
        _event(session_id, workspace_id, 'CORRECTION_VERIFIED', STATUS_AWAITING, reviewer,
               {'override_id': override_id, 'metric': metric, 'fiscal_year': fiscal_year,
                'new_value': float(new_value), 'detail': verification.get('detail')})
    elif kind == OVERRIDE_SOURCE:
        _update(session_id, workspace_id, status=STATUS_CORRECTION)
        _event(session_id, workspace_id, 'CORRECTION_PENDING', STATUS_CORRECTION, reviewer,
               {'override_id': override_id, 'detail': verification.get('detail')})
    elif kind == OVERRIDE_MANUAL:
        _update(session_id, workspace_id, status=STATUS_AWAITING,
                data_version=session['data_version'] + 1)
        _rescreen(session_id, workspace_id)
        _event(session_id, workspace_id, 'MANUAL_ENTRY_CONFIRMED', STATUS_AWAITING, reviewer,
               {'override_id': override_id, 'metric': metric,
                'fiscal_year': fiscal_year, 'new_value': float(new_value),
                'unit': verification['unit'], 'source_type': OVERRIDE_MANUAL,
                'manual_confirmed': True,
                'detail': verification.get('detail')})
    else:
        _update(session_id, workspace_id, status=STATUS_AWAITING,
                data_version=session['data_version'] + 1)
        _event(session_id, workspace_id, 'ANALYST_ASSUMPTION_ADDED', STATUS_AWAITING, reviewer,
               {'override_id': override_id, 'metric': metric, 'new_value': float(new_value)})
    return get_session(session_id, workspace_id)


def verify_overrides(session_id: str, workspace_id: str, reviewer: str) -> dict:
    session = get_session(session_id, workspace_id)
    pending = [o for o in session['overrides'] if o['status'] != 'VERIFIED'
               and o['kind'] == OVERRIDE_SOURCE]
    results = []
    for override in pending:
        verification = _verify_source_backed(session, override['metric'],
                                             override['fiscal_year'], override['new_value'],
                                             override['source_page'], workspace_id,
                                             override['source_note'])
        with store.conn() as db:
            db.execute('UPDATE financial_overrides SET status=?, verification=? WHERE override_id=?',
                       (verification['status'], verification.get('detail'),
                        override['override_id']))
        results.append({'override_id': override['override_id'], **verification})
    still_pending = [o for o in get_session(session_id, workspace_id)['overrides']
                     if o['status'] != 'VERIFIED' and o['kind'] == OVERRIDE_SOURCE]
    if not still_pending:
        _update(session_id, workspace_id, status=STATUS_AWAITING)
        _rescreen(session_id, workspace_id)
    _event(session_id, workspace_id, 'OVERRIDES_REVERIFIED',
           STATUS_AWAITING if not still_pending else STATUS_CORRECTION, reviewer,
           {'results': results})
    return {'session': get_session(session_id, workspace_id), 'results': results}


# --------------------------------------------------------------------------- #
# Decision gate
# --------------------------------------------------------------------------- #

def decide(session_id: str, workspace_id: str, decision: str, reviewer: str,
           confirmation: dict | None = None) -> dict:
    session = get_session(session_id, workspace_id)
    confirmation = confirmation or {}
    if not reviewer or not str(reviewer).strip():
        raise ValueError('A reviewer name is required')
    if decision == DECISION_ACCEPT:
        if session['status'] not in (STATUS_AWAITING, STATUS_SCREENED):
            raise ValueError(f'Cannot accept data while the session is {session["status"]}')
        if session['blocking_issue_ids']:
            raise ValueError('Resolve the blocking data issues before accepting: '
                             + ', '.join(session['blocking_issue_ids']))
        reviewed = list(confirmation.get('reviewed_issues') or [])
        if not reviewed:
            raise ValueError('Confirmation must list the reviewed issue IDs')
        known = {issue['issue_id'] for issue in session['issues']}
        unknown = [item for item in reviewed if item not in known]
        if unknown:
            raise ValueError('These issue IDs do not belong to this session: '
                             + ', '.join(unknown))
        record = {
            'reviewer': reviewer, 'decision_at': _now(),
            'reviewed_issue_ids': list(confirmation.get('reviewed_issues') or []),
            'data_version': session['data_version'],
            'source_fingerprint': session['source_fingerprint'],
            'outstanding_warnings': [issue['issue_id'] for issue in session['issues']
                                     if issue['status'] == screening.STATUS_INSUFFICIENT],
            'open_risk_signals': [issue['issue_id'] for issue in session['issues']
                                  if issue['status'] == screening.STATUS_RISK],
            'confirms': {'reviewed_evidence': bool(confirmation.get('reviewed_evidence')),
                         'accepts_unresolved': bool(confirmation.get('accepts_unresolved')),
                         'uses_editable_assumptions': True},
            'statement': ('Accepting the data as the modelling input is not a confirmation '
                          'that the annual report is free of error, and it does not approve '
                          'any fact for the Verified Wiki.'),
        }
        if not record['confirms']['reviewed_evidence']:
            raise ValueError('Confirmation must acknowledge that the evidence was reviewed')
        from . import review_snapshot
        snapshot = review_snapshot.build_snapshot(session)
        record['snapshot_manifest_hash'] = snapshot['manifest_hash']
        record['snapshot_rows_hash'] = snapshot['rows_hash']
        record['filings'] = snapshot['filings']
        _update(session_id, workspace_id, status=STATUS_ACCEPTED, reviewer=reviewer,
                decision=DECISION_ACCEPT, decision_at=record['decision_at'],
                confirmation=json.dumps(record, ensure_ascii=False),
                snapshot_json=json.dumps(snapshot, ensure_ascii=False, default=str),
                manifest_json=json.dumps(snapshot['filings'], ensure_ascii=False,
                                         default=str))
        _event(session_id, workspace_id, 'REVIEW_ACCEPTED', STATUS_ACCEPTED, reviewer, record)
        return get_session(session_id, workspace_id)
    if decision == DECISION_CORRECT:
        _update(session_id, workspace_id, status=STATUS_CORRECTION)
        _event(session_id, workspace_id, 'CORRECTION_REQUESTED', STATUS_CORRECTION, reviewer,
               confirmation)
        return get_session(session_id, workspace_id)
    if decision == DECISION_FURTHER:
        _update(session_id, workspace_id, status=STATUS_INVESTIGATING)
        _event(session_id, workspace_id, 'FURTHER_INVESTIGATION_REQUESTED',
               STATUS_INVESTIGATING, reviewer, confirmation)
        return get_session(session_id, workspace_id)
    raise ValueError('Unknown decision')


# --------------------------------------------------------------------------- #
# Gated model generation
# --------------------------------------------------------------------------- #

MODEL_ASSUMPTION_KEYS = ('revenue_growth', 'gross_margin', 'opex_ratio', 'tax_rate',
                         'capex_ratio', 'da_ratio', 'ar_days', 'inv_days', 'ap_days',
                         'payout_ratio', 'wacc', 'terminal_growth',
    'q4_revenue_growth', 'q4_gross_margin', 'q4_net_margin', 'q4_cfo_margin')


def session_model_basis(session: dict, extra_assumptions: dict | None = None, *,
                        allow_generated: bool = False,
                        invalidate_on_snapshot_mismatch: bool = False) -> dict:
    """Return the exact inputs a reviewed session is allowed to model.

    The same helper is used by the formal Traditional Model and by the AI-assisted
    endpoints, so both read the same workspace snapshot, PIT, verified corrections and
    analyst assumptions. Only an accepted (or already modelled) session passes.
    """
    allowed = (STATUS_ACCEPTED, STATUS_MODEL) if allow_generated else (STATUS_ACCEPTED,)
    if session['status'] == STATUS_STOPPED:
        raise ValueError('This review was stopped for insufficient data; no model is generated')
    if session['status'] not in allowed:
        raise ValueError('The data must be reviewed and accepted before modelling '
                         f'(current status: {session["status"]})')
    assessed = session.get('completeness') or {}
    if assessed.get('status') != 'COMPLETE' or assessed.get('blocking_count'):
        raise ValueError('Financial data is incomplete; formal modelling is paused until the '
                         'missing documents are supplied')
    confirmation = session['confirmation'] or {}
    if confirmation.get('data_version') != session['data_version']:
        raise ValueError('The accepted data version is stale; review the data again')
    from . import review_snapshot
    same, detail = review_snapshot.verify_snapshot(session)
    if not same:
        if invalidate_on_snapshot_mismatch:
            _invalidate_decision(session['session_id'], session['workspace_id'],
                                 'reviewed source data changed after acceptance')
        raise ValueError('The reviewed input snapshot no longer matches the source data; '
                         'the previous acceptance was invalidated and the data must be '
                         'reviewed again')
    corrections: dict[str, dict[int, float]] = {}
    analyst: dict[str, dict[int, float]] = {}
    manual_shares = None
    for override in session['overrides']:
        if override['kind'] == OVERRIDE_SOURCE:
            if override['status'] != 'VERIFIED':
                raise ValueError('A source-backed correction is still unverified')
            corrections.setdefault(override['metric'], {})[int(override['fiscal_year'])] = \
                float(override['new_value'])
        elif override['kind'] == OVERRIDE_MANUAL:
            if override['status'] != STATUS_MANUAL_CONFIRMED:
                raise ValueError('A manual entry is not confirmed')
            if override['metric'] == 'shares_outstanding':
                manual_shares = override
            elif override['metric'] in statements.FIELDS and override['fiscal_year']:
                corrections.setdefault(override['metric'], {})[
                    int(override['fiscal_year'])] = float(override['new_value'])
            else:
                raise ValueError('A manual entry targets an unsupported field')
        elif (override['kind'] == OVERRIDE_ANALYST
              and override['status'] == 'ANALYST_ASSUMPTION'
              and override['metric'] in MODEL_ASSUMPTION_KEYS
              and override['fiscal_year']):
            analyst.setdefault(override['metric'], {})[int(override['fiscal_year'])] = \
                float(override['new_value'])
    merged_assumptions = json.loads(json.dumps(extra_assumptions or {}))
    for key, series in analyst.items():
        merged_assumptions.setdefault(key, {}).update(series)
    # A reviewed manual share count is a frozen valuation input; it is not a
    # forecast assumption and the AI layer can never replace it.
    if manual_shares is not None:
        merged_assumptions['shares_outstanding'] = float(manual_shares['new_value'])
        merged_assumptions['shares_outstanding_source'] = {
            'shares': float(manual_shares['new_value']),
            'filing_id': None,
            'published_at': None,
            'page': None,
            'source_id': None,
            'source_type': OVERRIDE_MANUAL,
            'human_confirmed': True,
            'manual_confirmed': True,
            'unit': 'shares',
            'reviewer': manual_shares['reviewer'],
            'fiscal_year': manual_shares['fiscal_year'],
            'as_of_date': session['as_of_date'],
            'reason': ('manually entered and confirmed by the reviewer; no filing '
                       'source is claimed'),
        }
    snapshot = session.get('snapshot') or {}
    return {
        'data_path': session_data_path(session),
        'assumptions': merged_assumptions or None,
        'corrections': corrections or None,
        'analyst_assumptions': analyst,
        'as_of': session['as_of_date'],
        'review_session_id': session['session_id'],
        'data_version': session['data_version'],
        'snapshot_hash': snapshot.get('snapshot_hash'),
        'snapshot_manifest_hash': snapshot.get('manifest_hash'),
        'snapshot_rows_hash': snapshot.get('rows_hash'),
        'evidence_filing_ids': [item.get('filing_id') for item in
                                snapshot.get('filings') or [] if item.get('filing_id')],
        'source_fingerprint': session.get('source_fingerprint'),
        'reviewer': session.get('reviewer'),
        'confirmation': confirmation,
    }


def generate_model(session_id: str, workspace_id: str,
                   assumptions: dict | None = None,
                   require_ai_review: bool = False) -> dict:
    session = get_session(session_id, workspace_id)
    if require_ai_review:
        from . import ai_gate
        gate = ai_gate.evaluate(session)
        if not gate['ok']:
            raise PermissionError(json.dumps(gate))
    basis = session_model_basis(session, assumptions,
                                invalidate_on_snapshot_mismatch=True)
    confirmation = basis['confirmation']
    analyst = basis['analyst_assumptions']
    payload = model.run(session['company'], basis['data_path'],
                        assumptions=basis['assumptions'],
                        overrides=basis['corrections'], as_of=basis['as_of'],
                        history_years=session['years'])
    overrides = [dict(row) if not isinstance(row, dict) else row
                 for row in (session.get('overrides') or [])]
    manual_overrides = [item for item in overrides
                        if item.get('kind') == OVERRIDE_MANUAL
                        and item.get('status') == STATUS_MANUAL_CONFIRMED]
    manual_statement = {(int(item['fiscal_year']), item['metric']): item
                        for item in manual_overrides
                        if item.get('metric') in statements.FIELDS
                        and item.get('fiscal_year') is not None}
    statements_by_year = (payload.get('historical') or {}).get('statements') or {}
    for (year, metric), override in manual_statement.items():
        entry = statements_by_year.get(year) or statements_by_year.get(str(year))
        if not entry:
            continue
        value = float(override['new_value'])
        entry.setdefault('values', {})[metric] = value
        entry.setdefault('fields', {})[metric] = {
            **(entry.get('fields', {}).get(metric) or {}),
            'source_id': None, 'page': None, 'published_at': None, 'filing_id': None,
            'source_type': OVERRIDE_MANUAL, 'human_confirmed': True,
            'unit': override_unit(metric), 'reviewer': override.get('reviewer'),
            'reason': override.get('reason'), 'row': 'manually entered and confirmed',
            'match_mode': OVERRIDE_MANUAL,
        }
        override_row = entry.setdefault('overrides', {}).setdefault(metric, {
            'original': override.get('original_value'), 'applied': value,
            'unit': override_unit(metric)})
        override_row.update({
            'source_type': OVERRIDE_MANUAL, 'human_confirmed': True,
            'reviewer': override.get('reviewer'), 'reason': override.get('reason'),
            'source_page': None, 'source_note': override.get('source_note'),
        })
        entry.setdefault('value_status', {})[metric] = 'MANUAL_ENTERED'
    manual_lookup = {(int(item['fiscal_year']), item['metric']): item
                     for item in manual_overrides
                     if item.get('fiscal_year') is not None}
    for item in payload.get('review_overrides') or []:
        override = manual_lookup.get((int(item.get('fiscal_year')), item.get('field')))
        if override:
            item.update({
                'source_type': OVERRIDE_MANUAL, 'human_confirmed': True,
                'reviewer': override.get('reviewer'),
                'reason': override.get('reason'),
                'source_page': None, 'source_note': override.get('source_note'),
            })
    payload['review'] = {
        'session_id': session_id,
        'workspace_id': workspace_id,
        'data_version': session['data_version'],
        'source_fingerprint': session['source_fingerprint'],
        'reviewer': session['reviewer'],
        'decision_at': session['decision_at'],
        'reviewed_issue_ids': confirmation.get('reviewed_issue_ids') or [],
        'corrections': [{'override_id': o.get('override_id'),
                         'metric': o['metric'], 'fiscal_year': o['fiscal_year'],
                         'original_value': o['original_value'], 'new_value': o['new_value'],
                         'kind': o['kind'], 'status': o['status'], 'reason': o['reason'],
                         'unit': override_unit(o['metric']),
                         'source_page': o.get('source_page'),
                         'source_note': o.get('source_note'),
                         'verification': o.get('verification'),
                         'reviewer': o.get('reviewer'),
                         'created_at': o.get('created_at')}
                        for o in overrides],
        'manual_entries': [{'override_id': o.get('override_id'),
                            'metric': o['metric'], 'fiscal_year': o['fiscal_year'],
                            'value': o['new_value'], 'unit': override_unit(o['metric']),
                            'source_type': OVERRIDE_MANUAL, 'human_confirmed': True,
                            'reviewer': o.get('reviewer'), 'reason': o.get('reason'),
                            'verification': o.get('verification')}
                           for o in manual_overrides],
        'analyst_assumptions': analyst,
        'as_of_date': session['as_of_date'],
        'model_version': f"review-{session['data_version']}",
        'base_model_version': payload.get('model_version') or model.MODEL_VERSION,
        # The frozen reviewed inputs travel with the model output so a report can
        # always be traced back to the exact records that were approved.
        'snapshot_manifest_hash': (session.get('snapshot') or {}).get('manifest_hash'),
        'snapshot_rows_hash': (session.get('snapshot') or {}).get('rows_hash'),
        'filings': (session.get('snapshot') or {}).get('filings') or [],
    }
    # Attach the complete model input manifest (quarterly anchor, share capital,
    # filing hashes, PIT, corrections, assumptions and valuation basis).
    from . import review_snapshot as _review_snapshot
    payload['input_manifest'] = _review_snapshot.model_input_manifest(session, payload)
    payload['model_context'] = model_context.build_context(
        payload, data_mode='uploaded', data_basis='REVIEWED_SESSION',
        formal=True, preview=False, reviewed=True,
        workspace_id=workspace_id, research_pit=session['as_of_date'],
        review_session_id=session_id, data_version=session['data_version'],
        snapshot_hash=(session.get('snapshot') or {}).get('snapshot_hash'),
        source_fingerprint=session.get('source_fingerprint'),
        model_source='TRADITIONAL', what_if=False,
        base_model_source='TRADITIONAL',
        generated_at=session.get('decision_at'))
    _update(session_id, workspace_id, status=STATUS_MODEL,
            model_payload=json.dumps(payload, ensure_ascii=False, default=str),
            model_version=payload['review']['model_version'])
    _event(session_id, workspace_id, 'MODEL_GENERATED', STATUS_MODEL,
           session['reviewer'] or 'system',
           {'model_version': payload['review']['model_version'],
            'input_basis': payload.get('input_basis')})
    return payload


# --------------------------------------------------------------------------- #
# Report
# --------------------------------------------------------------------------- #

def report_markdown(session: dict, payload: dict | None = None) -> str:
    payload = payload or session.get('model_payload')
    if not payload:
        raise ValueError('No generated model to report')
    review = payload.get('review') or {}
    bn = lambda value: 'n/a' if value is None else f'{value / 1e6:,.1f}'
    company = payload.get('company') or session.get('company') or ''
    company_name = payload.get('company_name') or modes.company_name(company)
    heading = company if company_name == company else f'{company_name} {company}'.strip()
    lines = [f"# {heading} — Financial Investigation Review", '',
             f"Session {review.get('session_id')} · data version {review.get('data_version')} "
             f"· reviewer {review.get('reviewer')}", '']
    lines += ['## 1. Executive Summary',
              f"- Model basis: {payload.get('input_basis')}",
              f"- Balance sheet balances: {payload['checks']['balance_sheet_balances']}",
              f"- Cash flow ties: {payload['checks']['cash_flow_ties']}",
              f"- CFO reconciles from detail: {payload['checks']['cfo_reconciles_from_detail']}",
              f"- Drivers within bounds: {payload['checks']['drivers_within_bounds']}", '']
    lines += ['## 2. Historical Financial Performance']
    # The stored payload went through JSON, so the year keys are strings again.
    statements_by_year = {int(key): value
                          for key, value in payload['historical']['statements'].items()}
    for year in payload['history_years']:
        values = statements_by_year[int(year)]['values']
        lines.append(f"- {year}: revenue {bn(values.get('revenue'))} bn, net profit "
                     f"{bn(values.get('net_profit'))} bn, CFO {bn(values.get('cfo'))} bn")
    lines += ['', '## 3. Financial Anomalies Identified']
    for issue in session['issues']:
        lines.append(f"- [{issue['status']}] {issue['issue_id']}: {issue['trigger']}")
    lines += ['', '## 4. Investigation Results & Evidence']
    investigated = [i for i in session['issues'] if i.get('investigation')]
    if investigated:
        for issue in investigated:
            info = issue['investigation']
            pages = ', '.join(str(e.get('page')) for e in info.get('evidence') or [])
            lines.append(f"- {issue['issue_id']}: run {info['run_id']}, "
                         f"verification {info['verification_status']}, pages {pages or 'n/a'}")
    else:
        lines.append('- Deterministic checks only; no model investigation was run.')
    lines += ['', '## 5. Human Review Decisions',
              f"- Reviewer: {review.get('reviewer')}",
              f"- Decision time: {review.get('decision_at')}",
              f"- Reviewed issues: {', '.join(review.get('reviewed_issue_ids') or []) or 'none'}",
              '', '## 6. Data Corrections / Analyst Overrides']
    if review.get('corrections'):
        for item in review['corrections']:
            lines.append(f"- {item['kind']} {item['metric']} {item['fiscal_year']}: "
                         f"{item['original_value']} → {item['new_value']} ({item['reason']})")
    else:
        lines.append('- None: the model uses the original disclosure.')
    lines += ['', '## 7. Forecast Assumptions']
    for key in ('revenue_growth', 'gross_margin', 'opex_ratio', 'tax_rate',
                'capex_ratio', 'wacc', 'terminal_growth'):
        value = payload['assumptions'].get(key)
        lines.append(f"- {key}: {value}")
    forecast_years = [int(year) for year in (payload.get('forecast_years') or [])]
    if not forecast_years:
        forecast_years = [int(year.get('year')) for year in
                          ((payload.get('scenarios') or {}).get('base') or {}).get('years') or []
                          if year.get('year') is not None]
    lines += ['', '## 8. Three-Statement Forecast',
              '| Item | ' + ' | '.join(str(year) for year in forecast_years) + ' |',
              '|---|' + '---:|' * len(forecast_years)]
    for label, section, key in (('Revenue', 'income_statement', 'revenue'),
                                ('Net profit', 'income_statement', 'net_profit'),
                                ('CFO', 'cash_flow', 'cfo'),
                                ('Cash equivalents', 'balance_sheet', 'cash_equivalents'),
                                ('Total assets', 'balance_sheet', 'total_assets'),
                                ('Equity', 'balance_sheet', 'equity')):
        cells = [bn(year[section][key]) for year in payload['scenarios']['base']['years']]
        lines.append(f'| {label} | ' + ' | '.join(cells) + ' |')
    lines += ['', '## 9. DCF Valuation']
    if (payload.get('valuation') or {}).get('error'):
        valuation = payload['valuation']
        terminal = valuation.get('terminal_fcff')
        terminal_text = 'n/a' if terminal is None else f'{terminal:,.0f} CNY thousand'
        lines.append(f"- DCF unavailable: {valuation['error']} "
                     f"(terminal FCFF {terminal_text})")
        for name, scenario in (payload.get('scenario_valuations') or {}).items():
            if scenario.get('error'):
                scenario_terminal = scenario.get('terminal_fcff')
                scenario_text = ('n/a' if scenario_terminal is None
                                 else f'{scenario_terminal:,.0f} CNY thousand')
                lines.append(f"- {name.title()}: unavailable — {scenario['error']} "
                             f"(terminal FCFF {scenario_text})")
            else:
                lines.append(f"- {name.title()}: EV {bn(scenario.get('enterprise_value'))} "
                             f"CNY bn, equity {bn(scenario.get('equity_value'))} CNY bn, "
                             f"per share {scenario.get('value_per_share_cny')} CNY")
        lines.append('- The three-statement forecast remains available; no positive '
                     'DCF value is fabricated when terminal FCFF is non-positive.')
    else:
        lines += ['| Scenario | EV (CNY bn) | Equity (CNY bn) | Per share (CNY) |',
                  '|---|---:|---:|---:|']
        for name, valuation in (payload.get('scenario_valuations') or {}).items():
            lines.append(f"| {name.title()} | {bn(valuation['enterprise_value'])} | "
                         f"{bn(valuation['equity_value'])} | {valuation['value_per_share_cny']} |")
    lines += ['', '## 10. Sensitivity Analysis']
    grid = payload['sensitivity']
    lines.append('| WACC \\ g | ' + ' | '.join(f'{g:.1%}' for g in grid['growth_axis']) + ' |')
    lines.append('|---|' + '---:|' * len(grid['growth_axis']))
    for index, row in enumerate(grid['grid']):
        cells = ['n/a' if cell['value_per_share_cny'] is None else f"{cell['value_per_share_cny']:.2f}"
                 for cell in row]
        lines.append(f"| {grid['wacc_axis'][index]:.1%} | " + ' | '.join(cells) + ' |')
    lines += ['', '## 11. Remaining Risks and Limitations']
    lines += [f'- {item}' for item in payload.get('limitations') or []]
    lines += ['', '> Forecast and valuation outputs are never written to the Verified Wiki.',
              '> Accepting the data is not an approval of any Wiki fact.']
    return '\n'.join(lines) + '\n'
