"""Evidence-grounded AI forecast assumptions.

The AI never computes a financial figure. It may only propose values for the drivers
the existing Python model already exposes. Every proposal must cite evidence that
really exists in the filings under the point-in-time boundary; the verifier below
rejects anything else, and the model is only recomputed after a human approval.

Two dimensions stay separate:

* data mode: ``fixed_demo`` (immutable 2025-03-30 PIT) or ``uploaded`` (a reviewed
  workspace snapshot);
* AI execution: ``live_api`` (a real paid DeepSeek call) or ``offline_replay`` (read a
  real archived run without any provider call).

Stored proposals are workspace-scoped. Uploaded live proposals additionally bind to a
review session, its data version, snapshot hash and a basis fingerprint of the exact
historical model inputs. Legacy rows in the old global table are preserved as
read-only history and are never approved or applied by the new endpoints.
"""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import sqlite3
import uuid
from pathlib import Path

from . import anchor as anchor_module
from . import drivers, model, modes, statements

#: Bumped when prompt, driver semantics or validation rules change. Historical
#: archive rows keep their original model_version('ai-forecast-1').
PROMPT_VERSION = 'ai-forecast-3'

#: Canonical driver contract shared by the prompt, verifier and web UI.
ALLOWED_DRIVERS = drivers.ALLOWED_DRIVERS
RATE_DRIVERS = drivers.RATE_DRIVERS
DAY_DRIVERS = drivers.DAY_DRIVERS
ABSOLUTE_DRIVERS = drivers.ABSOLUTE_DRIVERS
STATUS_PROPOSED = 'PROPOSED'
STATUS_APPROVED = 'APPROVED'
STATUS_REJECTED = 'REJECTED'
STATUS_INVALID = 'INVALID'
STATUS_NOT_CONFIGURED = 'AI_NOT_CONFIGURED'
STATUS_NOT_AUTHORISED = 'AI_NOT_AUTHORISED'
STATUS_INSUFFICIENT = 'INSUFFICIENT_EVIDENCE'
STATUS_NOT_RUN = 'NOT_RUN'
STATUS_REVIEW_REQUIRED = 'AI_REVIEW_REQUIRED'
STATUS_REPLAY_NOT_AVAILABLE = 'AI_REPLAY_NOT_AVAILABLE'
STATUS_REPLAY_ONLY = 'AI_OFFLINE_REPLAY_ONLY'
STATUS_NO_PROPOSALS = 'NO_PROPOSALS'
STATUS_AI_FAILED = 'AI_FAILED'
STATUS_OUTPUT_TRUNCATED = 'AI_OUTPUT_TRUNCATED'
STATUS_INVALID_JSON = 'AI_INVALID_JSON'
STATUS_EMPTY_RESPONSE = 'AI_EMPTY_RESPONSE'
STATUS_INVALID_SCHEMA = 'AI_INVALID_SCHEMA'
STATUS_API_TIMEOUT = 'AI_TIMEOUT'
STATUS_RATE_LIMITED = 'AI_RATE_LIMITED'
STATUS_PROVIDER_ERROR = 'AI_PROVIDER_ERROR'
AI_FAILURE_STATUSES = frozenset({
    STATUS_AI_FAILED, STATUS_OUTPUT_TRUNCATED, STATUS_INVALID_JSON,
    STATUS_EMPTY_RESPONSE, STATUS_INVALID_SCHEMA, STATUS_API_TIMEOUT,
    STATUS_RATE_LIMITED, STATUS_PROVIDER_ERROR,
})

EXECUTION_LIVE = 'live_api'
EXECUTION_REPLAY = 'offline_replay'
SOURCE_LIVE = 'live_api'
SOURCE_REPLAY = 'offline_replay_archive'
SOURCE_LEGACY = 'legacy_ai_proposals'

#: The real historical AI run committed with the release. It is read-only evidence.
REPLAY_ARCHIVE = (Path(__file__).resolve().parents[2] / 'docs' / 'acceptance_artifacts'
                  / 'G_ai_proposals.json')
ARCHIVE_MISSING_SECTIONS = (
    'RAW_MODEL_RESPONSE_NOT_ARCHIVED',
    'PROMPT_NOT_ARCHIVED',
    'TOKEN_USAGE_NOT_ARCHIVED',
    'ORIGINAL_SNAPSHOT_HASH_NOT_ARCHIVED',
)
REPLAY_DIR_DEFAULT = REPLAY_ARCHIVE.parent / 'ai_replay'
REPLAY_MANIFEST_DEFAULT = REPLAY_ARCHIVE.parent / 'replay_manifest.json'


def _replay_dir(path=None) -> Path:
    if path:
        return Path(path)
    return Path(os.getenv('ALPHA_REPLAY_DIR', str(REPLAY_DIR_DEFAULT)))


def _replay_manifest_path(path=None) -> Path:
    if path:
        return Path(path)
    return Path(os.getenv('ALPHA_REPLAY_MANIFEST', str(REPLAY_MANIFEST_DEFAULT)))


def _replay_environment() -> str:
    return (os.getenv('ALPHA_REPLAY_SOURCE_ENV') or 'production').strip() or 'production'

PROPOSAL_FIELDS = ('proposal_id', 'driver', 'year', 'traditional', 'proposed',
                   'direction', 'rationale', 'evidence_ids', 'filing_id', 'page',
                   'published_at', 'accounting_basis', 'confidence',
                   'validation_status', 'approval_status', 'model_version')


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #

_LEGACY_DDL = '''CREATE TABLE IF NOT EXISTS ai_proposals(
    proposal_id TEXT PRIMARY KEY, company TEXT NOT NULL, mode TEXT NOT NULL,
    research_pit TEXT NOT NULL, year INTEGER NOT NULL, driver TEXT NOT NULL,
    traditional REAL, proposed REAL, rationale TEXT, evidence_ids TEXT,
    filing_id TEXT, page INTEGER, published_at TEXT, accounting_basis TEXT,
    confidence TEXT, validation_status TEXT, approval_status TEXT,
    model_version TEXT, run_id TEXT, created_at TEXT NOT NULL,
    UNIQUE(company, mode, research_pit, year, driver))'''

_SCOPED_DDL = '''CREATE TABLE IF NOT EXISTS ai_forecast_proposals(
    proposal_id TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    data_mode TEXT NOT NULL,
    research_pit TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    execution_mode TEXT NOT NULL DEFAULT 'live_api',
    source TEXT NOT NULL DEFAULT 'live_api',
    scope_key TEXT NOT NULL,
    review_session_id TEXT,
    data_version INTEGER,
    snapshot_hash TEXT,
    basis_hash TEXT,
    replay_session_id TEXT,
    original_proposal_id TEXT,
    original_run_id TEXT,
    original_approval_status TEXT,
    original_validation_status TEXT,
    year INTEGER NOT NULL,
    driver TEXT NOT NULL,
    traditional REAL,
    proposed REAL,
    rationale TEXT,
    evidence_ids TEXT,
    filing_id TEXT,
    page INTEGER,
    published_at TEXT,
    accounting_basis TEXT,
    confidence TEXT,
    validation_status TEXT,
    approval_status TEXT,
    model_version TEXT,
    run_id TEXT,
    created_at TEXT NOT NULL,
    evidence_validation TEXT,
    UNIQUE(scope_key, year, driver))'''

_AI_RUN_DDL = '''CREATE TABLE IF NOT EXISTS ai_forecast_runs(
    run_id TEXT PRIMARY KEY,
    company TEXT NOT NULL,
    data_mode TEXT NOT NULL,
    research_pit TEXT NOT NULL,
    workspace_id TEXT NOT NULL DEFAULT 'default',
    execution_mode TEXT NOT NULL DEFAULT 'live_api',
    source TEXT NOT NULL DEFAULT 'live_api',
    model_version TEXT,
    provider_model TEXT,
    prompt_version TEXT,
    prompt TEXT,
    raw_response TEXT,
    provider_response_id TEXT,
    finish_reason TEXT,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    usage_status TEXT,
    requests INTEGER,
    created_at TEXT NOT NULL,
    scope_key TEXT,
    review_session_id TEXT,
    data_version INTEGER,
    snapshot_hash TEXT,
    basis_hash TEXT,
    replay_session_id TEXT,
    source_fingerprint TEXT,
    attempts TEXT,
    final_status TEXT,
    elapsed_ms INTEGER,
    context_hash TEXT)'''

_AI_RUN_COLUMNS = (
    ('attempts', 'TEXT'),
    ('final_status', 'TEXT'),
    ('elapsed_ms', 'INTEGER'),
    ('context_hash', 'TEXT'),
)


def _connect(db_path, *, create: bool = True) -> sqlite3.Connection:
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    if create:
        connection.execute(_LEGACY_DDL)
        connection.execute(_SCOPED_DDL)
        connection.execute(_AI_RUN_DDL)
        present = {row['name'] for row in connection.execute(
            'PRAGMA table_info(ai_forecast_runs)')}
        for name, spec in _AI_RUN_COLUMNS:
            if name not in present:
                connection.execute(
                    f'ALTER TABLE ai_forecast_runs ADD COLUMN {name} {spec}')
    return connection


def _has_table(connection: sqlite3.Connection, name: str) -> bool:
    return bool(connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone())


def _scope_key(workspace_id: str, mode: str, as_of: str, execution_mode: str,
               review_session_id: str | None, replay_session_id: str | None,
               data_version, basis_hash: str | None) -> str:
    return '|'.join((
        str(workspace_id or 'default'), str(mode or ''), str(as_of or ''),
        str(execution_mode or ''), str(review_session_id or ''),
        str(replay_session_id or ''),
        '' if data_version is None else str(data_version),
        str(basis_hash or ''),
    ))


def _json_list(value) -> list:
    if isinstance(value, list):
        return list(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except Exception:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


# --------------------------------------------------------------------------- #
# Evidence and verification
# --------------------------------------------------------------------------- #

def evidence_index(company: str, as_of: str, db_path, *, filing_ids=None,
                   years=None) -> dict:
    """Real, PIT-filtered evidence keyed by ``filing_id#page``.

    ``filing_ids`` restricts the index to the filings frozen by a reviewed session.
    ``years`` overrides the annual/quarterly scan window; otherwise the annual years
    visible at the PIT are used.
    """
    allowed = set(str(item) for item in filing_ids) if filing_ids is not None else None
    if not years:
        years = statements.visible_annual_years(company, db_path, as_of)
    scan_years = sorted({int(year) for year in years} | {int(as_of[:4])})
    index: dict[str, dict] = {}
    for kind, quarter in (('annual', None), ('q1', 1), ('q2', 2), ('q3', 3)):
        for year in scan_years:
            payload = (statements.load_quarter(company, year, quarter, db_path, as_of)
                       if quarter else
                       statements.load_year(company, year, db_path, as_of))
            filing = payload.get('filing') or {}
            if not filing.get('filing_id'):
                continue
            if allowed is not None and str(filing['filing_id']) not in allowed:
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
               projection_years: list[int], evidence: dict,
               base_payload: dict | None = None) -> tuple[list[dict], list[dict]]:
    """Split proposals into verified and rejected, with explicit reasons.

    Besides evidence/PIT/range checks, a proposal must use the same finance
    semantics as the Python driver it targets.  The real historical archive uses
    D&A / total assets for `da_ratio`; it remains untouched as history, but the
    current revalidation must not let that denominator enter the model.
    """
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
        elif (driver in RATE_DRIVERS or driver in DAY_DRIVERS
              or driver in ABSOLUTE_DRIVERS):
            bounds = (RATE_DRIVERS.get(driver) or DAY_DRIVERS.get(driver)
                      or ABSOLUTE_DRIVERS.get(driver))
            low, high = bounds
            if not low <= float(proposed) <= high:
                reasons.append('VALUE_OUT_OF_RANGE')
        ids = _json_list(proposal.get('evidence_ids'))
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
        semantic = drivers.semantic_issues(proposal, base_payload)
        for issue in semantic:
            reasons.append(issue['code'])
        proposal = dict(proposal)
        proposal['evidence_ids'] = ids
        proposal['driver_definition'] = drivers.definition(driver)
        proposal['semantic_issues'] = semantic
        proposal['validation_status'] = 'VERIFIED' if not reasons else 'REJECTED'
        proposal['reasons'] = sorted(set(reasons))
        proposal.setdefault('approval_status', STATUS_PROPOSED)
        (valid if not reasons else rejected).append(proposal)
    return valid, rejected


# --------------------------------------------------------------------------- #
# Basis binding
# --------------------------------------------------------------------------- #

def basis_fingerprint(payload: dict, *, company: str, mode: str, research_pit: str,
                      review_session_id: str | None = None, data_version=None,
                      snapshot_hash: str | None = None, evidence_filing_ids=None,
                      source_fingerprint: str | None = None) -> str:
    """Fingerprint the exact historical inputs and forecast window of a base model.

    A proposal approval is only valid for this basis. The fingerprint covers the
    historical values/filings actually used, the model assumption inputs, the share
    count source, and (for uploaded data) the reviewed session, data version and
    frozen snapshot hash.
    """
    statements_payload = (payload.get('historical') or {}).get('statements') or {}
    history = {}
    for year, item in statements_payload.items():
        history[str(year)] = {
            'filing_id': ((item.get('filing') or {}).get('filing_id')),
            'published_at': ((item.get('filing') or {}).get('published_at')),
            'values': item.get('values') or {},
            'missing': sorted(item.get('missing') or []),
        }
    assumptions = payload.get('assumptions') or {}
    canonical = {
        'schema': 'ai-basis-2',
        'company': company,
        'mode': payload.get('mode') or mode,
        'research_pit': research_pit,
        'model_version': payload.get('model_version'),
        'validation_version': PROMPT_VERSION,
        'history_years': [int(year) for year in payload.get('history_years') or []],
        'forecast_years': [int(year) for year in payload.get('forecast_years') or []],
        'assumption_inputs': model.assumption_inputs(assumptions),
        'share_capital_source': assumptions.get('shares_outstanding_source'),
        'historical': history,
        'review_overrides': payload.get('review_overrides') or [],
        'review_session_id': review_session_id,
        'data_version': data_version,
        'snapshot_hash': snapshot_hash,
        'evidence_filing_ids': sorted(str(item) for item in
                                      (evidence_filing_ids or [])),
        'source_fingerprint': source_fingerprint,
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True, default=str,
                                     ensure_ascii=False).encode('utf-8')).hexdigest()


def _traditional_value(assumptions: dict, driver: str, year) -> float | None:
    value = assumptions.get(driver)
    if isinstance(value, dict):
        if year in value:
            return value.get(year)
        return value.get(str(year))
    return value


# --------------------------------------------------------------------------- #
# Build and persist live proposals
# --------------------------------------------------------------------------- #

def build(company: str, as_of: str, mode: str, db_path, proposals: list[dict],
          run_id: str | None = None, *, workspace_id: str = 'default',
          execution_mode: str = EXECUTION_LIVE, source: str = SOURCE_LIVE,
          review_session_id: str | None = None, data_version=None,
          snapshot_hash: str | None = None, basis_hash: str | None = None,
          replay_session_id: str | None = None, proposal_db_path=None,
          source_fingerprint: str | None = None, evidence_filing_ids=None,
          base_payload: dict | None = None, base_assumptions: dict | None = None,
          overrides: dict | None = None, replay_meta: list[dict] | None = None,
          empty_status: str = STATUS_INSUFFICIENT) -> dict:
    """Validate and persist proposals; nothing is applied to the model here."""
    if base_payload is None:
        base_payload = model.run(company, db_path, assumptions=base_assumptions,
                                 overrides=overrides, mode=mode, as_of=as_of)
    projection_years = list(base_payload.get('forecast_years') or [])
    if not projection_years:
        if modes.is_fixed_demo(mode):
            projection_years = [modes.DEMO_TARGET_YEAR, modes.DEMO_TARGET_YEAR + 1,
                                modes.DEMO_TARGET_YEAR + 2]
        else:
            resolved = anchor_module.resolve(company, as_of, db_path, mode)
            projection_years = modes.forward_years(int(resolved.get('fiscal_year') or 0))
    evidence = evidence_index(company, as_of, db_path, filing_ids=evidence_filing_ids,
                              years=base_payload.get('history_years'))
    traditional = base_payload.get('assumptions') or {}
    if basis_hash is None:
        basis_hash = basis_fingerprint(
            base_payload, company=company, mode=mode, research_pit=as_of,
            review_session_id=review_session_id, data_version=data_version,
            snapshot_hash=snapshot_hash, evidence_filing_ids=evidence_filing_ids,
            source_fingerprint=source_fingerprint)
    prepared = []
    for index, proposal in enumerate(proposals):
        item = dict(proposal)
        item.setdefault('proposal_id', uuid.uuid4().hex[:16])
        item['traditional'] = _traditional_value(
            traditional, item.get('driver'), item.get('year'))
        item['model_version'] = item.get('model_version') or PROMPT_VERSION
        item['evidence_ids'] = _json_list(item.get('evidence_ids'))
        if replay_meta and index < len(replay_meta):
            item.update(replay_meta[index])
        prepared.append(item)
    valid, rejected = validation(prepared, company=company, as_of=as_of,
                                 projection_years=projection_years, evidence=evidence,
                                 base_payload=base_payload)
    _persist(company, mode, as_of, valid + rejected, run_id,
             proposal_db_path or db_path, workspace_id=workspace_id,
             execution_mode=execution_mode, source=source,
             review_session_id=review_session_id, data_version=data_version,
             snapshot_hash=snapshot_hash, basis_hash=basis_hash,
             replay_session_id=replay_session_id)
    return {'company': company, 'mode': mode, 'research_pit': as_of,
            'forecast_years': projection_years, 'run_id': run_id,
            'proposals': valid + rejected, 'count': len(valid) + len(rejected),
            'valid_count': len(valid), 'rejected_count': len(rejected),
            'evidence_count': len(evidence),
            'workspace_id': workspace_id, 'execution_mode': execution_mode,
            'review_session_id': review_session_id, 'data_version': data_version,
            'snapshot_hash': snapshot_hash, 'basis_hash': basis_hash,
            'source': source, 'replay_session_id': replay_session_id,
            'status': 'OK' if valid else (empty_status if not proposals else 'ALL_REJECTED')}


_PERSIST_COLUMNS = (
    'proposal_id', 'company', 'data_mode', 'research_pit', 'workspace_id',
    'execution_mode', 'source', 'scope_key', 'review_session_id', 'data_version',
    'snapshot_hash', 'basis_hash', 'replay_session_id', 'original_proposal_id',
    'original_run_id', 'original_approval_status', 'original_validation_status',
    'year', 'driver', 'traditional', 'proposed', 'rationale', 'evidence_ids',
    'filing_id', 'page', 'published_at', 'accounting_basis', 'confidence',
    'validation_status', 'approval_status', 'model_version', 'run_id', 'created_at',
    'evidence_validation',
)


def _persist(company: str, mode: str, as_of: str, proposals: list[dict],
             run_id: str | None, db_path, *, workspace_id: str = 'default',
             execution_mode: str = EXECUTION_LIVE, source: str = SOURCE_LIVE,
             review_session_id: str | None = None, data_version=None,
             snapshot_hash: str | None = None, basis_hash: str | None = None,
             replay_session_id: str | None = None) -> None:
    connection = _connect(db_path, create=True)
    try:
        scope_key = _scope_key(workspace_id, mode, as_of, execution_mode,
                               review_session_id, replay_session_id, data_version,
                               basis_hash)
        with connection:
            for item in proposals:
                created_at = item.get('created_at') or datetime.datetime.now(
                    datetime.timezone.utc).isoformat()
                evidence_validation = item.get('evidence_validation')
                if not isinstance(evidence_validation, str):
                    evidence_validation = json.dumps({
                        'reasons': item.get('reasons') or [],
                        'direction': item.get('direction'),
                        'traditional_match': item.get('traditional_match'),
                        'archive_sha256': item.get('archive_sha256'),
                        'semantic_issues': item.get('semantic_issues') or [],
                        'driver_definition': item.get('driver_definition'),
                    }, ensure_ascii=False)
                values = (
                    item['proposal_id'], company, mode, as_of, workspace_id,
                    execution_mode, source, scope_key, review_session_id,
                    data_version, snapshot_hash, basis_hash, replay_session_id,
                    item.get('original_proposal_id'), item.get('original_run_id'),
                    item.get('original_approval_status'),
                    item.get('original_validation_status'), int(item['year']),
                    item['driver'], item.get('traditional'), item.get('proposed'),
                    item.get('rationale'), json.dumps(item.get('evidence_ids') or [],
                                                      ensure_ascii=False),
                    item.get('filing_id'), item.get('page'), item.get('published_at'),
                    item.get('accounting_basis'), item.get('confidence'),
                    item.get('validation_status'),
                    item.get('approval_status', STATUS_PROPOSED),
                    item.get('model_version'), item.get('run_id', run_id),
                    created_at, evidence_validation,
                )
                connection.execute(
                    'INSERT OR REPLACE INTO ai_forecast_proposals('
                    + ','.join(_PERSIST_COLUMNS) + ') VALUES('
                    + ','.join('?' for _ in _PERSIST_COLUMNS) + ')', values)
    finally:
        connection.close()


def record_run_usage(connection_or_path, *, run_id: str, company: str, mode: str,
                     as_of: str, workspace_id: str = 'default',
                     execution_mode: str = EXECUTION_LIVE, source: str = SOURCE_LIVE,
                     model_version: str | None = None, provider_model: str | None = None,
                     prompt_version: str = PROMPT_VERSION, prompt=None,
                     raw_response: str | None = None, provider_response_id: str | None = None,
                     finish_reason: str | None = None, prompt_tokens: int | None = None,
                     completion_tokens: int | None = None, total_tokens: int | None = None,
                     usage_status: str = 'UNKNOWN', requests: int = 0,
                     scope_key: str | None = None, review_session_id: str | None = None,
                     data_version=None, snapshot_hash: str | None = None,
                     basis_hash: str | None = None, replay_session_id: str | None = None,
                     source_fingerprint: str | None = None,
                     context_hash: str | None = None, attempts=None,
                     final_status: str | None = None,
                     elapsed_ms: int | None = None) -> dict:
    """Persist provider usage and raw response for a live AI forecast run.

    The run row is separate from the proposal rows so an unapproved or failed run
    still has an auditable prompt/response/usage record.  Attempt metadata includes
    each model call's output budget, tokens, finish reason, retry reason and elapsed
    time.  A missing provider usage block is stored as usage_status=UNKNOWN with
    NULL token fields rather than as a fake 0.
    """
    prompt_text = prompt if isinstance(prompt, str) else json.dumps(
        prompt or [], ensure_ascii=False, default=str)
    attempts_text = (attempts if isinstance(attempts, str) else
                     json.dumps(attempts, ensure_ascii=False) if attempts is not None
                     else None)
    values = (
        run_id, company, mode, as_of, workspace_id, execution_mode, source,
        model_version, provider_model, prompt_version, prompt_text,
        raw_response, provider_response_id, finish_reason, prompt_tokens,
        completion_tokens, total_tokens, usage_status, int(requests or 0),
        datetime.datetime.now(datetime.timezone.utc).isoformat(), scope_key,
        review_session_id, data_version, snapshot_hash, basis_hash,
        replay_session_id, source_fingerprint, context_hash, attempts_text,
        final_status, elapsed_ms)
    connection = (connection_or_path if isinstance(connection_or_path, sqlite3.Connection)
                  else _connect(connection_or_path, create=True))
    try:
        with connection:
            connection.execute(
                'INSERT OR REPLACE INTO ai_forecast_runs('
                'run_id,company,data_mode,research_pit,workspace_id,execution_mode,'
                'source,model_version,provider_model,prompt_version,prompt,raw_response,'
                'provider_response_id,finish_reason,prompt_tokens,completion_tokens,'
                'total_tokens,usage_status,requests,created_at,scope_key,'
                'review_session_id,data_version,snapshot_hash,basis_hash,'
                'replay_session_id,source_fingerprint,context_hash,attempts,'
                'final_status,elapsed_ms) VALUES('
                + ','.join('?' for _ in values) + ')', values)
    finally:
        if not isinstance(connection_or_path, sqlite3.Connection):
            connection.close()
    return {'run_id': run_id, 'usage_status': usage_status,
            'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens,
            'total_tokens': total_tokens, 'requests': int(requests or 0),
            'provider_model': provider_model, 'model_version': model_version,
            'final_status': final_status, 'elapsed_ms': elapsed_ms,
            'context_hash': context_hash, 'attempts': attempts}


def run_usage(company: str, mode: str, as_of: str, db_path, *, workspace_id: str = 'default',
              execution_mode: str = EXECUTION_LIVE,
              review_session_id: str | None = None, replay_session_id: str | None = None,
              data_version=None, basis_hash: str | None = None,
              limit: int = 20) -> list[dict]:
    """Return recorded run-level provider usage for one explicit scope."""
    connection = _connect(db_path, create=False)
    try:
        if not _has_table(connection, 'ai_forecast_runs'):
            return []
        clauses = ['company=?', 'data_mode=?', 'research_pit=?', 'workspace_id=?',
                   'execution_mode=?']
        params: list = [company, mode, as_of, workspace_id, execution_mode]
        if review_session_id is not None:
            clauses.append('review_session_id=?')
            params.append(review_session_id)
        if replay_session_id is not None:
            clauses.append('replay_session_id=?')
            params.append(replay_session_id)
        if data_version is not None:
            clauses.append('data_version=?')
            params.append(data_version)
        if basis_hash is not None:
            clauses.append('basis_hash=?')
            params.append(basis_hash)
        rows = connection.execute(
            'SELECT * FROM ai_forecast_runs WHERE ' + ' AND '.join(clauses) +
            ' ORDER BY created_at DESC LIMIT ?', params + [int(limit)]).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def _proposal_direction(item: dict) -> str | None:
    """Restore a proposal's direction from its persisted validation metadata.

    Direction is part of the evidence-use contract (the same evidence cannot be
    cited for opposing directions in one run). It is stored inside the
    evidence_validation JSON, not as a separate column, so both live listings and
    archive revalidation must restore it before running validation().
    """
    if item.get('direction'):
        return item['direction']
    detail = item.get('evidence_validation_data')
    if not isinstance(detail, dict):
        raw = item.get('evidence_validation')
        if isinstance(raw, str):
            try:
                detail = json.loads(raw)
            except Exception:
                detail = None
        elif isinstance(raw, dict):
            detail = raw
        else:
            detail = None
    return (detail or {}).get('direction') if isinstance(detail, dict) else None


def _row_payload(row, *, legacy: bool = False) -> dict:
    item = dict(row)
    item['evidence_ids_list'] = _json_list(item.get('evidence_ids'))
    if isinstance(item.get('evidence_ids'), list):
        item['evidence_ids'] = json.dumps(item['evidence_ids'], ensure_ascii=False)
    item.setdefault('evidence_validation', None)
    validation_detail = None
    if isinstance(item.get('evidence_validation'), str):
        try:
            validation_detail = json.loads(item['evidence_validation'])
        except Exception:
            validation_detail = None
    elif isinstance(item.get('evidence_validation'), dict):
        validation_detail = item['evidence_validation']
    item['evidence_validation_data'] = validation_detail
    # Direction is part of the evidence-use contract (the same evidence cannot be
    # cited for opposing directions in one run). It is persisted inside the
    # evidence_validation JSON, so revalidation must restore it before calling
    # validation(); otherwise Replay would silently lose the contradiction check.
    item['direction'] = _proposal_direction(item)
    item['validation_reasons'] = (
        (validation_detail or {}).get('reasons')
        or (validation_detail or {}).get('current_validation_reasons')
        or [])
    item['semantic_issues'] = ((validation_detail or {}).get('semantic_issues')
                               or (validation_detail or {}).get('current_semantic_issues')
                               or [])
    item['driver_definition'] = (item.get('driver_definition')
                                 or (validation_detail or {}).get('driver_definition'))
    item['legacy'] = bool(legacy)
    item['read_only'] = bool(legacy)
    item['record_origin'] = SOURCE_LEGACY if legacy else (
        SOURCE_REPLAY if item.get('execution_mode') == EXECUTION_REPLAY
        else item.get('source') or SOURCE_LIVE)
    if legacy:
        item['execution_mode'] = EXECUTION_LIVE
        item['source'] = SOURCE_LEGACY
        item['basis_hash'] = item.get('basis_hash') or None
        item['review_session_id'] = item.get('review_session_id') or None
        item['data_version'] = item.get('data_version')
        item['workspace_id'] = item.get('workspace_id') or 'default'
        item['is_live_call'] = False
    else:
        item['is_live_call'] = item.get('execution_mode') == EXECUTION_LIVE
    return item


def stored(company: str, mode: str, as_of: str, db_path, *,
           workspace_id: str = 'default', execution_mode: str = EXECUTION_LIVE,
           review_session_id: str | None = None,
           replay_session_id: str | None = None, data_version=None,
           basis_hash: str | None = None, include_legacy: bool = False) -> list[dict]:
    """Return proposals for one explicit data/AI scope.

    Legacy rows are included only on request; they are marked read-only and are never
    eligible for approval through the scoped table.
    """
    rows: list[dict] = []
    connection = _connect(db_path, create=False)
    try:
        if _has_table(connection, 'ai_forecast_proposals'):
            clauses = ['company=?', 'data_mode=?', 'research_pit=?',
                       'workspace_id=?', 'execution_mode=?']
            params: list = [company, mode, as_of, workspace_id, execution_mode]
            if review_session_id is not None:
                clauses.append('review_session_id=?')
                params.append(review_session_id)
            if replay_session_id is not None:
                clauses.append('replay_session_id=?')
                params.append(replay_session_id)
            if data_version is not None:
                clauses.append('data_version=?')
                params.append(data_version)
            if basis_hash is not None:
                clauses.append('basis_hash=?')
                params.append(basis_hash)
            query = ('SELECT * FROM ai_forecast_proposals WHERE ' + ' AND '.join(clauses)
                     + ' ORDER BY year, driver, created_at')
            rows.extend(_row_payload(row) for row in connection.execute(query, params))
        if (include_legacy and mode == 'fixed_demo' and execution_mode == EXECUTION_LIVE
                and review_session_id is None and replay_session_id is None
                and _has_table(connection, 'ai_proposals')):
            query = ('SELECT * FROM ai_proposals WHERE company=? AND mode=? '
                     'AND research_pit=? ORDER BY year, driver')
            for row in connection.execute(query, (company, mode, as_of)):
                item = dict(row)
                item['data_mode'] = mode
                item['workspace_id'] = workspace_id
                item['execution_mode'] = EXECUTION_LIVE
                item['source'] = SOURCE_LEGACY
                item['scope_key'] = None
                item['review_session_id'] = None
                item['data_version'] = None
                item['snapshot_hash'] = None
                item['basis_hash'] = None
                item['replay_session_id'] = None
                item['original_proposal_id'] = None
                item['original_run_id'] = None
                item['original_approval_status'] = None
                item['original_validation_status'] = None
                item['evidence_validation'] = None
                rows.append(_row_payload(item, legacy=True))
    finally:
        connection.close()
    rows.sort(key=lambda item: (int(item.get('year') or 0), str(item.get('driver') or ''),
                                str(item.get('created_at') or '')))
    return rows


def decide(company: str, mode: str, as_of: str, db_path,
           decisions: dict[str, str], *, workspace_id: str = 'default',
           execution_mode: str = EXECUTION_LIVE,
           review_session_id: str | None = None,
           replay_session_id: str | None = None, data_version=None,
           basis_hash: str | None = None) -> dict:
    """Approve or reject proposals inside their exact workspace/data/AI scope."""
    connection = _connect(db_path, create=False)
    try:
        if not _has_table(connection, 'ai_forecast_proposals'):
            if _has_table(connection, 'ai_proposals'):
                legacy_id = next(iter(decisions), None)
                legacy = connection.execute(
                    'SELECT proposal_id FROM ai_proposals WHERE proposal_id=?',
                    (legacy_id,)).fetchone() if legacy_id else None
                if legacy is not None:
                    raise ValueError('This proposal is a legacy global archive entry; '
                                     'it is read-only. Use the independent offline '
                                     'replay session to approve a copy.')
            raise KeyError('No scoped AI proposal store exists')
        with connection:
            for proposal_id, decision in decisions.items():
                row = connection.execute(
                    '''SELECT * FROM ai_forecast_proposals WHERE proposal_id=?
                       AND company=? AND data_mode=? AND research_pit=?
                       AND workspace_id=? AND execution_mode=?''',
                    (proposal_id, company, mode, as_of, workspace_id,
                     execution_mode)).fetchone()
                if row is None:
                    legacy = None
                    if _has_table(connection, 'ai_proposals'):
                        legacy = connection.execute(
                            'SELECT proposal_id FROM ai_proposals WHERE proposal_id=?',
                            (proposal_id,)).fetchone()
                    if legacy is not None:
                        raise ValueError('This proposal is a legacy global archive entry; '
                                         'it is read-only. Use the independent offline '
                                         'replay session to approve a copy.')
                    raise KeyError(f'Proposal is not in this workspace/data scope: '
                                   f'{proposal_id}')
                if review_session_id is not None and \
                        row['review_session_id'] != review_session_id:
                    raise KeyError(f'Proposal belongs to another review session: '
                                   f'{proposal_id}')
                if replay_session_id is not None and \
                        row['replay_session_id'] != replay_session_id:
                    raise KeyError(f'Proposal belongs to another replay session: '
                                   f'{proposal_id}')
                if data_version is not None and row['data_version'] != data_version:
                    raise KeyError('Proposal belongs to another data version')
                if basis_hash is not None and row['basis_hash'] != basis_hash:
                    raise KeyError('Proposal belongs to another model basis')
                if decision == STATUS_APPROVED and row['validation_status'] != 'VERIFIED':
                    raise ValueError('An unverified proposal cannot be approved')
                if decision not in (STATUS_APPROVED, STATUS_REJECTED):
                    raise ValueError('Decision must be APPROVED or REJECTED')
                connection.execute(
                    'UPDATE ai_forecast_proposals SET approval_status=? '
                    'WHERE proposal_id=? AND workspace_id=?',
                    (decision, proposal_id, workspace_id))
    finally:
        connection.close()
    return {'approved': sorted(k for k, v in decisions.items() if v == STATUS_APPROVED),
            'rejected': sorted(k for k, v in decisions.items() if v == STATUS_REJECTED)}


def approved_proposal_rows(company: str, mode: str, as_of: str, db_path, *,
                           workspace_id: str = 'default',
                           execution_mode: str = EXECUTION_LIVE,
                           review_session_id: str | None = None,
                           replay_session_id: str | None = None,
                           data_version=None, basis_hash: str | None = None) -> list[dict]:
    """Approved + verified scoped rows only; legacy rows never enter a model."""
    return [row for row in stored(
        company, mode, as_of, db_path, workspace_id=workspace_id,
        execution_mode=execution_mode, review_session_id=review_session_id,
        replay_session_id=replay_session_id, data_version=data_version,
        basis_hash=basis_hash) if row.get('approval_status') == STATUS_APPROVED
        and row.get('validation_status') == 'VERIFIED']


def approved_assumptions(company: str, mode: str, as_of: str, db_path, *,
                         workspace_id: str = 'default',
                         execution_mode: str = EXECUTION_LIVE,
                         review_session_id: str | None = None,
                         replay_session_id: str | None = None,
                         data_version=None, basis_hash: str | None = None) -> dict:
    """The assumption overlay that may be applied to the Python model."""
    overlay: dict = {}
    for row in approved_proposal_rows(
            company, mode, as_of, db_path, workspace_id=workspace_id,
            execution_mode=execution_mode, review_session_id=review_session_id,
            replay_session_id=replay_session_id, data_version=data_version,
            basis_hash=basis_hash):
        driver, year = row['driver'], int(row['year'])
        if driver.startswith('q4_'):
            overlay[driver] = float(row['proposed'])
        else:
            overlay.setdefault(driver, {})[year] = float(row['proposed'])
    return overlay


# --------------------------------------------------------------------------- #
# Paid live investigation
# --------------------------------------------------------------------------- #

def investigate(company: str, mode: str, as_of: str, db_path, *,
                confirm_paid: bool, max_rounds: int = 2, **scope) -> dict:
    """Run the real AI investigation; refuses instead of fabricating results."""
    if not confirm_paid:
        return {'status': STATUS_NOT_AUTHORISED,
                'reason': 'A paid AI investigation requires explicit confirmation'}
    if scope.get('execution_mode') == EXECUTION_REPLAY:
        return {'status': STATUS_REPLAY_ONLY,
                'reason': 'Offline replay reads the archived real run and never calls '
                          'the provider.',
                'proposals': []}
    from . import ai_forecast_llm
    return ai_forecast_llm.run(company, mode, as_of, db_path,
                               max_rounds=max_rounds, **scope)


# --------------------------------------------------------------------------- #
# Offline replay of the real archived run
# --------------------------------------------------------------------------- #

def _scope_manifest_key(company: str, mode: str, as_of: str) -> str:
    return f'{company}|{mode}|{as_of}'


def _relative_file(path: Path, manifest_path: Path) -> str:
    try:
        return path.resolve().relative_to(manifest_path.parent.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


def _resolve_file(file: str, manifest_path: Path) -> Path:
    candidate = Path(file)
    if candidate.is_absolute():
        return candidate
    return (manifest_path.parent / candidate).resolve()


def _legacy_manifest_entry(manifest_path: Path) -> dict:
    path = REPLAY_ARCHIVE.resolve()
    raw = path.read_bytes() if path.exists() else b''
    try:
        payload = json.loads(raw.decode('utf-8')) if raw else {}
    except Exception:
        payload = {}
    rows = [item for item in (payload.get('proposals') or []) if isinstance(item, dict)]
    return {
        'archive_id': 'legacy-ai-99c2ccb392f4',
        'file': _relative_file(path, manifest_path),
        'sha256': hashlib.sha256(raw).hexdigest() if raw else None,
        'company': '000333', 'mode': 'fixed_demo',
        'research_pit': '2025-03-30',
        'model_version': 'ai-forecast-1',
        'prompt_version': 'ai-forecast-1',
        'run_ids': sorted({str(item.get('run_id')) for item in rows
                           if item.get('run_id')}),
        'created_at': '2026-12-06T00:00:00+00:00',
        'label': 'Historical real run (incomplete archive)',
        'source_environment': 'historical',
        'proposal_count': len(rows),
        'approved_count': sum(1 for item in rows
                              if item.get('approval_status') == STATUS_APPROVED),
        'status': 'HISTORICAL',
        'archive_complete': False,
        'limitation_codes': list(ARCHIVE_MISSING_SECTIONS),
    }


def _load_manifest(manifest_path: Path | None = None) -> dict | None:
    path = _replay_manifest_path(manifest_path)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get('archives'), list):
        return None
    payload.setdefault('current', {})
    return payload


def _save_manifest(manifest: dict, manifest_path: Path | None = None) -> Path:
    path = _replay_manifest_path(manifest_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest['updated_at'] = datetime.datetime.now(datetime.timezone.utc).isoformat()
    temporary = path.with_suffix(path.suffix + f'.tmp-{uuid.uuid4().hex}')
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=1),
                         encoding='utf-8')
    os.replace(temporary, path)
    return path


def _select_archive(company: str | None, mode: str | None, as_of: str | None,
                    manifest_path: Path | None = None) -> tuple[Path, dict, dict | None]:
    manifest = _load_manifest(manifest_path)
    entries = list((manifest or {}).get('archives') or [])
    legacy = _legacy_manifest_entry(_replay_manifest_path(manifest_path))
    if not entries:
        entries = [legacy]
    matches = []
    for entry in entries:
        if company is not None and entry.get('company') != company:
            continue
        if mode is not None and entry.get('mode') != mode:
            continue
        if as_of is not None and entry.get('research_pit') != as_of:
            continue
        matches.append(entry)
    if not matches:
        matches = [legacy]
    selected = None
    if manifest and company is not None and mode is not None and as_of is not None:
        current_id = (manifest.get('current') or {}).get(_scope_manifest_key(company, mode, as_of))
        selected = next((entry for entry in matches
                         if entry.get('archive_id') == current_id), None)
    if selected is None:
        selected = sorted(matches, key=lambda entry: str(entry.get('created_at') or ''),
                          reverse=True)[0]
    path = _resolve_file(selected.get('file') or '', _replay_manifest_path(manifest_path))
    return path, selected, manifest


def _archive_metadata_payload(path: Path, raw: bytes, payload: dict,
                              entry: dict | None = None) -> dict:
    return {'status': 'AVAILABLE', 'execution_mode': EXECUTION_REPLAY,
            'is_live_call': False, 'source_path': str(path),
            'source_sha256': hashlib.sha256(raw).hexdigest(), 'raw': payload,
            'archive_id': (entry or {}).get('archive_id'),
            'archive_label': (entry or {}).get('label'),
            'archive_status': (entry or {}).get('status'),
            'source_environment': (entry or {}).get('source_environment'),
            'run_ids': (entry or {}).get('run_ids') or [],
            'context_hash': payload.get('context_hash'),
            'archive_complete': bool((entry or {}).get('archive_complete', False)),
            'limitation_codes': (entry or {}).get('limitation_codes') or [],
            'manifest_entry': entry or {}}


def archive_metadata(archive_path=None, *, company: str | None = None,
                     mode: str | None = None, as_of: str | None = None,
                     manifest_path=None) -> dict:
    if archive_path:
        path = Path(archive_path)
        entry = None
    else:
        path, entry, _ = _select_archive(company, mode, as_of, manifest_path)
    try:
        raw = path.read_bytes()
        payload = json.loads(raw.decode('utf-8'))
    except Exception as exc:
        return {'status': STATUS_REPLAY_NOT_AVAILABLE, 'execution_mode': EXECUTION_REPLAY,
                'is_live_call': False, 'source_path': str(path), 'reason':
                    f'Archive is unavailable or not valid JSON: {exc}', 'proposals': [],
                'archive_complete': False,
                'limitation_codes': list(ARCHIVE_MISSING_SECTIONS),
                'manifest_entry': entry or {}}
    return _archive_metadata_payload(path, raw, payload, entry)


def _archive_rows(payload: dict, company: str, mode: str, as_of: str) -> list[dict]:
    rows = []
    for item in payload.get('proposals') or []:
        if not isinstance(item, dict):
            continue
        if (str(item.get('company')) == company and item.get('mode') == mode
                and item.get('research_pit') == as_of):
            rows.append(dict(item))
    return rows


def replay_limitations(payload: dict) -> list[str]:
    codes = []
    if not payload.get('prompt'):
        codes.append('PROMPT_NOT_ARCHIVED')
    if not payload.get('raw_response') and not payload.get('raw_model_response'):
        codes.append('RAW_MODEL_RESPONSE_NOT_ARCHIVED')
    tokens = payload.get('tokens')
    if not isinstance(tokens, (int, float)) or isinstance(tokens, bool):
        codes.append('TOKEN_USAGE_NOT_ARCHIVED')
    if not payload.get('snapshot_hash') and not any(
            isinstance(item, dict) and item.get('snapshot_hash')
            for item in payload.get('proposals') or []):
        codes.append('ORIGINAL_SNAPSHOT_HASH_NOT_ARCHIVED')
    return codes


def load_replay_archive(*, company: str, mode: str, as_of: str,
                        evidence_db_path=None, evidence_filing_ids=None,
                        base_payload: dict | None = None, archive_path=None) -> dict:
    """Read the archived real run without calling a provider or modifying it."""
    meta = archive_metadata(archive_path, company=company, mode=mode, as_of=as_of)
    if meta.get('status') != 'AVAILABLE':
        return meta
    raw = meta.pop('raw')
    rows = _archive_rows(raw, company, mode, as_of)
    for item in rows:
        item['direction'] = _proposal_direction(item)
    limitation_codes = replay_limitations(raw)
    result = {
        'status': 'AVAILABLE' if rows else STATUS_REPLAY_NOT_AVAILABLE,
        'execution_mode': EXECUTION_REPLAY,
        'is_live_call': False,
        'data_mode': mode,
        'company': company,
        'research_pit': as_of,
        'workspace_id': raw.get('workspace_id'),
        'review_session_id': raw.get('review_session_id'),
        'data_version': raw.get('data_version'),
        'snapshot_hash': raw.get('snapshot_hash'),
        'basis_hash': raw.get('basis_hash'),
        'source_fingerprint': raw.get('source_fingerprint'),
        'history_years': raw.get('history_years') or [],
        'forecast_years': raw.get('forecast_years') or [],
        'source_path': meta.get('source_path'),
        'source_sha256': meta.get('source_sha256'),
        'archive_id': meta.get('archive_id'),
        'archive_label': meta.get('archive_label'),
        'archive_status': meta.get('archive_status'),
        'source_environment': meta.get('source_environment'),
        'context_hash': raw.get('context_hash'),
        'manifest_entry': meta.get('manifest_entry'),
        'source_run_ids': sorted({str(item.get('run_id')) for item in rows
                                  if item.get('run_id')}),
        'model_versions': sorted({str(item.get('model_version')) for item in rows
                                  if item.get('model_version')}),
        'engine_model_version': (raw.get('model_version')
                                 or (meta.get('manifest_entry') or {}).get('model_version')),
        'prompt_versions': raw.get('prompt_versions') or [],
        'usage_status': raw.get('usage_status'),
        'tokens': raw.get('tokens'),
        'archive_complete': not limitation_codes,
        'limitation_codes': limitation_codes,
        'proposals': [],
        'count': 0,
    }
    if not rows:
        result['reason'] = ('No archived real AI run exists for this data mode and PIT. '
                            'Nothing is fabricated.')
        return result
    projection_years = ((base_payload or {}).get('forecast_years') or
                        ([modes.DEMO_TARGET_YEAR, modes.DEMO_TARGET_YEAR + 1,
                          modes.DEMO_TARGET_YEAR + 2] if modes.is_fixed_demo(mode)
                         else []))
    evidence = {}
    evidence_ok = False
    if evidence_db_path:
        evidence = evidence_index(company, as_of, evidence_db_path,
                                  filing_ids=evidence_filing_ids,
                                  years=(base_payload or {}).get('history_years'))
        evidence_ok = True
    valid, rejected = ([], [])
    if evidence_ok and projection_years:
        normalized = []
        for item in rows:
            copy = dict(item)
            copy['evidence_ids'] = _json_list(copy.get('evidence_ids'))
            normalized.append(copy)
        valid, rejected = validation(normalized, company=company, as_of=as_of,
                                     projection_years=projection_years, evidence=evidence,
                                     base_payload=base_payload)
    verdicts = {item['proposal_id']: item for item in valid + rejected}
    assumptions = (base_payload or {}).get('assumptions') or {}
    verified_count = 0
    traditional_matches = 0
    for item in rows:
        row = dict(item)
        ids = _json_list(row.get('evidence_ids'))
        row['evidence_ids'] = ids
        row['evidence_ids_list'] = ids
        row['record_origin'] = 'HISTORICAL_ARCHIVE'
        row['read_only'] = True
        row['archived_approval_status'] = row.get('approval_status')
        row['archived_validation_status'] = row.get('validation_status')
        verdict = verdicts.get(row.get('proposal_id'))
        if verdict:
            row['current_validation_status'] = verdict.get('validation_status')
            row['current_validation_reasons'] = verdict.get('reasons') or []
            row['current_semantic_issues'] = verdict.get('semantic_issues') or []
            row['driver_definition'] = (verdict.get('driver_definition')
                                        or drivers.definition(row.get('driver')))
        else:
            row['current_validation_status'] = 'NOT_EVALUATED'
            row['current_validation_reasons'] = (
                ['EVIDENCE_NOT_CHECKED'] if not evidence_ok else
                ['PERIOD_NOT_FORECASTABLE'] if not projection_years else [])
            row['current_semantic_issues'] = []
            row['driver_definition'] = drivers.definition(row.get('driver'))
        if row['current_validation_status'] == 'VERIFIED':
            verified_count += 1
        current = _traditional_value(assumptions, row.get('driver'), row.get('year'))
        row['traditional_current'] = current
        if current is not None and isinstance(row.get('traditional'), (int, float)) \
                and not isinstance(row.get('traditional'), bool):
            match = abs(float(row['traditional']) - float(current)) <= max(
                1e-9, abs(float(current)) * 1e-6)
        else:
            match = False
        row['traditional_match'] = match
        if match:
            traditional_matches += 1
        row['basis_verified'] = bool(match and evidence_ok
                                     and row['current_validation_status'] == 'VERIFIED')
        result['proposals'].append(row)
    result['count'] = len(result['proposals'])
    result['evidence_validation'] = {
        'checked': bool(evidence_ok),
        'verified_proposals': verified_count,
        'total_proposals': len(result['proposals']),
        'traditional_matches': traditional_matches,
        'evidence_ids_checked': sum(len(item.get('evidence_ids_list') or [])
                                    for item in result['proposals']),
        'missing_evidence_ids': sorted({
            evidence_id for item in result['proposals']
            for evidence_id in (item.get('evidence_ids_list') or [])
            if evidence_ok and evidence_id not in evidence}),
    }
    result['note'] = ('Historical archive replay. This is not a new live API call and it '
                      'does not change the original approval record.')
    return result


def build_replay_archive(company: str, mode: str, as_of: str, base_payload: dict,
                         proposal_db, *, workspace_id: str = 'default',
                         execution_mode: str = EXECUTION_LIVE,
                         review_session_id: str | None = None,
                         replay_session_id: str | None = None, data_version=None,
                         snapshot_hash: str | None = None,
                         basis_hash: str | None = None,
                         source_fingerprint: str | None = None,
                         context_hash: str | None = None,
                         run_id: str | None = None, label: str | None = None,
                         source_environment: str | None = None,
                         archive_path=None, archive_dir=None, manifest_path=None,
                         created_at: str | None = None) -> dict:
    """Export the current real live-API proposals as a versioned replay archive.

    The original live rows are never modified. A new file is created and a manifest
    pointer is updated; previous archives remain readable as history.
    """
    if execution_mode != EXECUTION_LIVE:
        raise ValueError('Only a live API run can be exported to Offline Replay')
    rows = stored(company, mode, as_of, proposal_db, workspace_id=workspace_id,
                  execution_mode=EXECUTION_LIVE,
                  review_session_id=review_session_id, data_version=data_version,
                  basis_hash=basis_hash)
    rows = [row for row in rows
            if not row.get('legacy') and row.get('execution_mode') == EXECUTION_LIVE
            and row.get('source') == SOURCE_LIVE]
    if run_id:
        rows = [row for row in rows if row.get('run_id') == run_id]
    if not rows:
        raise ValueError('No live AI forecast proposals exist for this exact scope')
    run_ids = sorted({str(row.get('run_id')) for row in rows if row.get('run_id')})
    statuses = [row.get('approval_status') for row in rows]
    validations = [row.get('validation_status') for row in rows]
    connections = _connect(proposal_db, create=False)
    try:
        if _has_table(connections, 'ai_forecast_runs'):
            placeholders = ','.join('?' for _ in run_ids) if run_ids else "'__none__'"
            usage_rows = [dict(row) for row in connections.execute(
                f'SELECT * FROM ai_forecast_runs WHERE run_id IN ({placeholders}) '
                f'ORDER BY created_at', run_ids).fetchall()] if run_ids else []
        else:
            usage_rows = []
    finally:
        connections.close()
    usage_by_run = {str(item.get('run_id')): item for item in usage_rows}
    runs = []
    for run in run_ids:
        item = usage_by_run.get(run) or {}
        runs.append({
            'run_id': run,
            'provider_model': item.get('provider_model'),
            'model_version': item.get('model_version'),
            'prompt_version': item.get('prompt_version'),
            'prompt': item.get('prompt'),
            'raw_response': item.get('raw_response'),
            'provider_response_id': item.get('provider_response_id'),
            'finish_reason': item.get('finish_reason'),
            'prompt_tokens': item.get('prompt_tokens'),
            'completion_tokens': item.get('completion_tokens'),
            'total_tokens': item.get('total_tokens'),
            'usage_status': item.get('usage_status') or 'UNKNOWN',
            'requests': item.get('requests'),
            'created_at': item.get('created_at'),
            'context_hash': item.get('context_hash'),
            'attempts': _json_list(item.get('attempts')),
            'final_status': item.get('final_status'),
            'elapsed_ms': item.get('elapsed_ms'),
        })
    all_prompts = all(item.get('prompt') for item in runs)
    all_raw = all(item.get('raw_response') for item in runs)
    all_usage = all(item.get('usage_status') == 'AVAILABLE'
                    and isinstance(item.get('total_tokens'), (int, float))
                    for item in runs) if runs else False
    prompt = runs[-1].get('prompt') if runs and all_prompts else None
    raw_response = runs[-1].get('raw_response') if runs and all_raw else None
    tokens = (sum(int(item.get('total_tokens') or 0) for item in runs)
              if all_usage else 'UNKNOWN')
    snapshot_present = bool(snapshot_hash) or any(
        isinstance(row.get('snapshot_hash'), str) and row.get('snapshot_hash')
        for row in rows)
    limitation_codes = []
    if not all_prompts:
        limitation_codes.append('PROMPT_NOT_ARCHIVED')
    if not all_raw:
        limitation_codes.append('RAW_MODEL_RESPONSE_NOT_ARCHIVED')
    if not all_usage:
        limitation_codes.append('TOKEN_USAGE_NOT_ARCHIVED')
    if not snapshot_present:
        limitation_codes.append('ORIGINAL_SNAPSHOT_HASH_NOT_ARCHIVED')
    archive_id = 'replay-' + uuid.uuid4().hex[:16]
    created = created_at or datetime.datetime.now(datetime.timezone.utc).isoformat()
    archive_rows = []
    for row in rows:
        item = dict(row)
        evidence_ids = _json_list(row.get('evidence_ids'))
        item['company'] = company
        item['mode'] = mode
        item['research_pit'] = as_of
        item['evidence_ids'] = evidence_ids
        item['evidence_ids_list'] = evidence_ids
        item['driver_definition'] = (row.get('driver_definition')
                                     or drivers.definition(row.get('driver')))
        item['semantic_issues'] = row.get('semantic_issues') or []
        item['validation_reasons'] = row.get('validation_reasons') or []
        item['original_validation_status'] = row.get('validation_status')
        item['original_approval_status'] = row.get('approval_status')
        archive_rows.append(item)
    usage_status = ('AVAILABLE' if all_usage else
                    'PARTIAL' if any(item.get('usage_status') in
                                     ('AVAILABLE', 'PARTIAL') for item in runs)
                    else 'UNKNOWN')
    context_hash = (context_hash
                    or ((base_payload.get('model_context') or {}).get('context_hash'))
                    or next((row.get('context_hash') for row in rows
                             if row.get('context_hash')), None))
    payload = {
        'schema': 'alpha-ai-replay-2',
        'archive_id': archive_id,
        'created_at': created,
        'label': label or f'Live run {", ".join(run_ids) or "unknown"}',
        'company': company, 'mode': mode, 'research_pit': as_of,
        'model_version': base_payload.get('model_version') or model.MODEL_VERSION,
        'prompt_version': PROMPT_VERSION,
        'prompt_versions': sorted({str(row.get('model_version')) for row in archive_rows
                                   if row.get('model_version')}),
        'run_id': runs[-1].get('run_id') if runs else (run_ids[-1] if run_ids else None),
        'run_ids': run_ids,
        'source': SOURCE_LIVE,
        'execution_mode': EXECUTION_LIVE,
        'source_environment': source_environment or _replay_environment(),
        'workspace_id': workspace_id,
        'review_session_id': review_session_id,
        'data_version': data_version,
        'snapshot_hash': snapshot_hash or next(
            (row.get('snapshot_hash') for row in archive_rows if row.get('snapshot_hash')), None),
        'basis_hash': basis_hash,
        'context_hash': context_hash,
        'source_fingerprint': source_fingerprint,
        'history_years': base_payload.get('history_years') or [],
        'forecast_years': base_payload.get('forecast_years') or [],
        'assumptions': base_payload.get('assumption_inputs')
        or model.assumption_inputs(base_payload.get('assumptions') or {}),
        'review': base_payload.get('review'),
        'input_manifest': base_payload.get('input_manifest'),
        'proposals': archive_rows,
        'runs': runs,
        'prompt': prompt,
        'raw_response': raw_response,
        'tokens': tokens,
        'usage_status': usage_status,
        'request_count': sum(int(item.get('requests') or 0) for item in runs),
        'limitation_codes': limitation_codes,
        'archive_complete': not limitation_codes,
        'approval_summary': {status: statuses.count(status)
                             for status in sorted(set(statuses))},
        'validation_summary': {status: validations.count(status)
                               for status in sorted(set(validations))},
    }
    manifest_path = _replay_manifest_path(manifest_path)
    archive_dir = _replay_dir(archive_dir)
    if archive_path:
        path = Path(archive_path)
    else:
        archive_dir.mkdir(parents=True, exist_ok=True)
        safe_mode = mode.replace('/', '_')
        safe_date = as_of.replace(':', '_')
        path = archive_dir / f'replay_{company}_{safe_mode}_{safe_date}_{archive_id}.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + f'.tmp-{uuid.uuid4().hex}')
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=1),
                         encoding='utf-8')
    os.replace(temporary, path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = _load_manifest(manifest_path) or {
        'schema': 'alpha-ai-replay-manifest-1', 'archives': [], 'current': {}}
    manifest.setdefault('archives', [])
    manifest.setdefault('current', {})
    legacy = _legacy_manifest_entry(manifest_path)
    if not any(entry.get('archive_id') == legacy.get('archive_id')
               for entry in manifest['archives']):
        manifest['archives'].append(legacy)
    for entry in manifest['archives']:
        if (entry.get('company') == company and entry.get('mode') == mode
                and entry.get('research_pit') == as_of):
            entry['status'] = 'HISTORICAL'
    entry = {
        'archive_id': archive_id,
        'file': _relative_file(path, manifest_path),
        'sha256': sha,
        'company': company, 'mode': mode, 'research_pit': as_of,
        'model_version': payload['model_version'],
        'prompt_version': PROMPT_VERSION,
        'prompt_versions': payload['prompt_versions'],
        'run_ids': run_ids,
        'created_at': created,
        'label': payload['label'],
        'source_environment': payload['source_environment'],
        'proposal_count': len(archive_rows),
        'approved_count': statuses.count(STATUS_APPROVED),
        'status': 'CURRENT',
        'archive_complete': payload['archive_complete'],
        'limitation_codes': limitation_codes,
        'context_hash': payload.get('context_hash'),
    }
    manifest['archives'].append(entry)
    manifest['current'][_scope_manifest_key(company, mode, as_of)] = archive_id
    _save_manifest(manifest, manifest_path)
    return {
        'status': 'OK', 'archive_id': archive_id, 'path': str(path),
        'source_sha256': sha, 'manifest_path': str(manifest_path),
        'entry': entry, 'archive_complete': payload['archive_complete'],
        'limitation_codes': limitation_codes, 'context_hash': payload.get('context_hash'),
        'proposal_count': len(archive_rows),
        'approved_count': statuses.count(STATUS_APPROVED),
        'run_ids': run_ids, 'model_version': payload['model_version'],
        'usage_status': usage_status, 'token_usage': tokens,
        'source_environment': payload['source_environment'],
    }


def replay_copy_validation(archived_status: str | None,
                           current_status: str | None,
                           basis_verified: bool) -> str:
    """Effective status for a replay copy.

    A copy may be verified only when both the archived original validation and the
    current evidence/basis revalidation are VERIFIED. This is deliberately
    conservative: an originally rejected proposal must never become approvable just
    because revalidation order or a later evidence check differs.
    """
    return ('VERIFIED' if archived_status == 'VERIFIED'
            and current_status == 'VERIFIED' and basis_verified else 'REJECTED')


def replay_session_id(workspace_id: str, mode: str, as_of: str, archive_sha256: str,
                      basis_hash: str) -> str:
    digest = hashlib.sha256(json.dumps(
        [workspace_id, mode, as_of, archive_sha256, basis_hash],
        ensure_ascii=False).encode('utf-8')).hexdigest()
    return 'replay-' + digest[:20]


def import_replay(company: str, mode: str, as_of: str, proposal_db_path, *,
                  workspace_id: str = 'default', evidence_db_path=None,
                  evidence_filing_ids=None, base_payload: dict | None = None,
                  archive_path=None, review_session_id: str | None = None,
                  data_version=None, snapshot_hash: str | None = None,
                  source_fingerprint: str | None = None,
                  basis_hash: str | None = None) -> dict:
    """Copy archived real proposals into an independent, workspace-scoped session.

    The archive file and the legacy table are never modified. Re-approval happens on
    the copied rows only, and they are recomputed by the same Python model. Uploaded
    archives are accepted only when their frozen reviewed basis matches the caller.
    """
    if base_payload is None:
        if evidence_db_path is None:
            raise ValueError('A base model is required to import the archive')
        base_payload = model.run(company, evidence_db_path, mode=mode, as_of=as_of)
    view = load_replay_archive(company=company, mode=mode, as_of=as_of,
                               evidence_db_path=evidence_db_path,
                               evidence_filing_ids=evidence_filing_ids,
                               base_payload=base_payload, archive_path=archive_path)
    if view.get('status') != 'AVAILABLE':
        return view
    basis = basis_hash or basis_fingerprint(
        base_payload, company=company, mode=mode, research_pit=as_of,
        review_session_id=review_session_id, data_version=data_version,
        snapshot_hash=snapshot_hash, evidence_filing_ids=evidence_filing_ids,
        source_fingerprint=source_fingerprint)
    if mode != 'fixed_demo':
        if view.get('basis_hash') != basis:
            return {'status': STATUS_REPLAY_NOT_AVAILABLE,
                    'execution_mode': EXECUTION_REPLAY, 'is_live_call': False,
                    'proposals': [], 'count': 0,
                    'reason': ('The archived AI run belongs to another reviewed data '
                               'basis or workspace snapshot; nothing was imported.')}
    replay_id = replay_session_id(workspace_id, mode, as_of,
                                  view['source_sha256'], basis)
    scope_key = _scope_key(workspace_id, mode, as_of, EXECUTION_REPLAY,
                           review_session_id, replay_id, data_version, basis)
    connection = _connect(proposal_db_path, create=True)
    try:
        with connection:
            for row in view['proposals']:
                validation_status = replay_copy_validation(
                    row.get('archived_validation_status') or row.get('validation_status'),
                    row.get('current_validation_status'),
                    bool(row.get('basis_verified')))
                evidence_validation = json.dumps({
                    'archive_sha256': view['source_sha256'],
                    'direction': row.get('direction'),
                    'original_approval_status': row.get('archived_approval_status'),
                    'original_validation_status': row.get('archived_validation_status'),
                    'current_validation_reasons': row.get('current_validation_reasons') or [],
                    'effective_import_validation': validation_status,
                    'semantic_issues': row.get('current_semantic_issues') or [],
                    'driver_definition': row.get('driver_definition'),
                    'traditional_current': row.get('traditional_current'),
                    'traditional_match': row.get('traditional_match'),
                    'archive_complete': False,
                    'limitation_codes': view.get('limitation_codes') or [],
                }, ensure_ascii=False)
                values = (
                    uuid.uuid4().hex[:16], company, mode, as_of, workspace_id,
                    EXECUTION_REPLAY, SOURCE_REPLAY, scope_key, review_session_id,
                    data_version, snapshot_hash, basis, replay_id,
                    row.get('proposal_id'), row.get('run_id'),
                    row.get('archived_approval_status'),
                    row.get('archived_validation_status'), int(row['year']),
                    row['driver'], row.get('traditional'), row.get('proposed'),
                    row.get('rationale'), json.dumps(row.get('evidence_ids_list') or [],
                                                     ensure_ascii=False),
                    row.get('filing_id'), row.get('page'), row.get('published_at'),
                    row.get('accounting_basis'), row.get('confidence'),
                    validation_status, STATUS_PROPOSED, row.get('model_version'),
                    row.get('run_id'), row.get('created_at') or datetime.datetime.now(
                        datetime.timezone.utc).isoformat(), evidence_validation,
                )
                connection.execute('INSERT OR IGNORE INTO ai_forecast_proposals('
                                   + ','.join(_PERSIST_COLUMNS) + ') VALUES('
                                   + ','.join('?' for _ in _PERSIST_COLUMNS) + ')',
                                   values)
    finally:
        connection.close()
    rows = stored(company, mode, as_of, proposal_db_path, workspace_id=workspace_id,
                  execution_mode=EXECUTION_REPLAY, review_session_id=review_session_id,
                  replay_session_id=replay_id, data_version=data_version,
                  basis_hash=basis)
    return {'status': 'OK', 'execution_mode': EXECUTION_REPLAY, 'is_live_call': False,
            'data_mode': mode, 'company': company, 'research_pit': as_of,
            'workspace_id': workspace_id, 'review_session_id': review_session_id,
            'replay_session_id': replay_id, 'basis_hash': basis,
            'source_sha256': view['source_sha256'],
            'archive_complete': view.get('archive_complete', False),
            'limitation_codes': view.get('limitation_codes') or [],
            'proposals': rows, 'count': len(rows),
            'note': ('Independent demo session. Original archived proposals and their '
                     'approval records are unchanged.')}
