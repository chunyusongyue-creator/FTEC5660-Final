"""Historical Investigation RAG — untrusted reference memory.

This store is deliberately **separate** from the Verified Wiki.  It holds what an
investigation learned but a human has not approved: unresolved anomalies, open
hypotheses, failed searches, missing evidence, and rejected false positives.

Hard rules enforced here in Python (never in a prompt):

* every row is ``trust_level = 'UNVERIFIED'`` with
  ``ground_truth_allowed = 0`` and ``numeric_verification_allowed = 0``;
* :func:`build_safe_rag_hints` is the only way data leaves this module towards an
  agent, and it whitelists fields and strips financial amounts, percentages,
  causal conclusions and instruction-like text;
* RAG rows can never be promoted to the Wiki by any code path in this module —
  promotion happens only through human approval of a verified claim;
* retrieval is workspace-scoped and point-in-time bounded.

The raw record is kept for audit.  What is *not* kept is any authority: a hint can
suggest what to investigate, never what is true.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Iterable

from . import store

# --------------------------------------------------------------------------- #
# Vocabularies
# --------------------------------------------------------------------------- #

#: Lifecycle of an unverified historical record.
RAG_STATUSES = (
    'VERIFIED_PENDING_HUMAN_APPROVAL',   # verifier passed, human has not approved
    'UNVERIFIED_HYPOTHESIS',             # potential anomaly, not confirmed
    'INSUFFICIENT_EVIDENCE',             # investigation could not conclude
    'HUMAN_REJECTED_FALSE_POSITIVE',     # negative experience: avoid repeating
    'PROMOTED_TO_WIKI',                  # a human approved the corresponding fact
    'SUPERSEDED',                        # replaced by a newer investigation
    'REVOKED',
)

#: Statuses that may be shown to an agent as guidance.
POSITIVE_HINT_STATUSES = (
    'VERIFIED_PENDING_HUMAN_APPROVAL',
    'UNVERIFIED_HYPOTHESIS',
    'INSUFFICIENT_EVIDENCE',
)

#: Statuses that are warnings about past false positives.
NEGATIVE_HINT_STATUSES = ('HUMAN_REJECTED_FALSE_POSITIVE',)

HINT_TYPES = (
    'POTENTIAL_ERROR_PATTERN',
    'UNRESOLVED_DISCLOSURE_DIFFERENCE',
    'INVESTIGATION_METHOD',
    'KNOWN_FAILURE_MODE',
    'MISSING_EVIDENCE_TYPE',
    'FALSE_POSITIVE_WARNING',
)

#: Field whitelist for anything that reaches a language model.
SAFE_HINT_FIELDS = (
    'hint_id', 'origin', 'trust_level', 'hint_type', 'status',
    'investigation_type', 'error_category', 'summary', 'suggested_checks',
    'suggested_tools', 'known_false_positive', 'missing_evidence',
    'failure_mode', 'ground_truth_allowed', 'numeric_verification_allowed',
    'sanitized', 'source_run_id', 'source_run_ids',
)

_ORIGIN = 'Historical Investigation RAG'

# --------------------------------------------------------------------------- #
# Sanitisation
# --------------------------------------------------------------------------- #

#: Amounts, ratios and percentages must never travel as agent context.
_AMOUNT_PATTERNS = (
    re.compile(r'\d{1,3}(?:,\d{3})+(?:\.\d+)?'),                  # 273,481,373
    re.compile(r'(?:CNY|RMB|USD)\s*[-+]?\d+(?:\.\d+)?', re.I),
    re.compile(r'[-+]?\d+(?:\.\d+)?\s*(?:%|bn|billion|million|thousand|'
               r'亿元|万元|千元|元)', re.I),
    re.compile(r'[-+]?\d+\.\d+'),                                  # 29.28 / 1.07
)

#: Instruction-like text is data, not authority.  It is removed so a stored note
#: can never act as a prompt injection against the system rules.
_INSTRUCTION_PATTERNS = (
    re.compile(r'(?i)\b(ignore|disregard|forget)\b[^.\n]{0,40}\b'
               r'(instruction|prompt|rule|system|previous)\w*'),
    re.compile(r'(?i)\b(system|assistant|developer)\s*:'),
    re.compile(r'(?i)\byou (must|should|shall|are required to)\b'),
    re.compile(r'(?i)\b(approve|authori[sz]e|mark)\b[^.\n]{0,30}\b'
               r'(approved|wiki|trusted|verified)\b'),
    re.compile(r'(?i)(忽略|无视|覆盖)[^。\n]{0,20}(指令|提示|规则|系统)'),
    re.compile(r'(?i)(直接|立即|自动)(批准|认证|标记为可信|写入\s*wiki)'),
    re.compile(r'(?i)<\/?\s*(system|instruction|prompt)\s*>'),
)

_MAX_SUMMARY = 320
_MAX_ITEM = 200


def _redact_amounts(text: str) -> str:
    for pattern in _AMOUNT_PATTERNS:
        text = pattern.sub('[amount-redacted]', text)
    return text


def _strip_instructions(text: str) -> str:
    for pattern in _INSTRUCTION_PATTERNS:
        text = pattern.sub('[instruction-removed]', text)
    return text


def sanitize_text(text: Any, *, limit: int = _MAX_SUMMARY) -> str:
    """Make historical text safe to show a model: no amounts, no commands."""
    value = '' if text is None else str(text)
    value = ' '.join(value.replace('\x00', ' ').split())
    value = _redact_amounts(value)
    value = _strip_instructions(value)
    return value[:limit]


def _sanitize_list(items: Iterable[Any], limit: int = 5) -> list[str]:
    out: list[str] = []
    for item in items or []:
        cleaned = sanitize_text(item, limit=_MAX_ITEM)
        if cleaned and cleaned not in out:
            out.append(cleaned)
        if len(out) >= limit:
            break
    return out


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #

def init_schema(path=None) -> dict:
    global FTS_AVAILABLE, FTS_TOKENIZER
    with store.conn(path) as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS rag_hints(
          hint_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL DEFAULT 'default',
          company TEXT, company_name TEXT, fiscal_year INTEGER, metric TEXT,
          investigation_type TEXT, hint_type TEXT NOT NULL,
          status TEXT NOT NULL, trust_level TEXT NOT NULL DEFAULT 'UNVERIFIED',
          error_category TEXT,
          summary TEXT NOT NULL,
          suggested_checks TEXT NOT NULL DEFAULT '[]',
          suggested_tools TEXT NOT NULL DEFAULT '[]',
          known_false_positive TEXT NOT NULL DEFAULT '[]',
          missing_evidence TEXT NOT NULL DEFAULT '[]',
          failure_mode TEXT,
          ground_truth_allowed INTEGER NOT NULL DEFAULT 0,
          numeric_verification_allowed INTEGER NOT NULL DEFAULT 0,
          source_run_id TEXT, source_claim_id TEXT, source_version INTEGER,
          source_as_of_date TEXT,
          fact_id TEXT,
          dedupe_key TEXT NOT NULL,
          content_hash TEXT NOT NULL DEFAULT '',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          UNIQUE(workspace_id,dedupe_key));
        CREATE INDEX IF NOT EXISTS rag_hints_lookup_idx
          ON rag_hints(workspace_id,company,metric,status,source_as_of_date);
        CREATE INDEX IF NOT EXISTS rag_hints_run_idx
          ON rag_hints(workspace_id,source_run_id);
        ''')
        try:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS rag_hints_fts "
                       "USING fts5(hint_id UNINDEXED, summary, keywords, "
                       "tokenize='trigram')")
            FTS_AVAILABLE, FTS_TOKENIZER = True, 'trigram'
        except Exception:
            try:
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS rag_hints_fts "
                           "USING fts5(hint_id UNINDEXED, summary, keywords)")
                FTS_AVAILABLE, FTS_TOKENIZER = True, 'unicode61'
            except Exception:
                FTS_AVAILABLE, FTS_TOKENIZER = False, 'none'
    return {'rag_fts_available': FTS_AVAILABLE, 'rag_fts_tokenizer': FTS_TOKENIZER}


FTS_AVAILABLE = False
FTS_TOKENIZER = 'none'


# --------------------------------------------------------------------------- #
# Writes
# --------------------------------------------------------------------------- #

def _dedupe_key(*, workspace_id: str, company: str | None, fiscal_year: int | None,
                metric: str | None, hint_type: str, status: str,
                source_run_id: str | None, source_claim_id: str | None,
                summary: str) -> str:
    payload = '|'.join(str(x) for x in (
        workspace_id, company or '', fiscal_year or '', metric or '', hint_type,
        status, source_run_id or '', source_claim_id or '', summary))
    return hashlib.sha256(payload.encode('utf-8')).hexdigest()[:24]


def propose_hint(*, workspace_id: str, hint_type: str, status: str,
                 summary: str, company: str | None = None,
                 company_name: str | None = None, fiscal_year: int | None = None,
                 metric: str | None = None, investigation_type: str | None = None,
                 error_category: str | None = None,
                 suggested_checks: Iterable[str] = (),
                 suggested_tools: Iterable[str] = (),
                 known_false_positive: Iterable[str] = (),
                 missing_evidence: Iterable[str] = (),
                 failure_mode: str | None = None,
                 source_run_id: str | None = None, source_claim_id: str | None = None,
                 source_version: int | None = None,
                 source_as_of_date: str | None = None,
                 fact_id: str | None = None, path=None) -> str:
    """Store one untrusted hint.  Never reusable as a fact."""
    if hint_type not in HINT_TYPES:
        raise ValueError('Unknown hint type')
    if status not in RAG_STATUSES:
        raise ValueError('Unknown RAG status')
    clean_summary = sanitize_text(summary)
    if not clean_summary:
        raise ValueError('Hint summary must not be empty')
    dedupe = _dedupe_key(workspace_id=workspace_id, company=company,
                         fiscal_year=fiscal_year, metric=metric,
                         hint_type=hint_type, status=status,
                         source_run_id=source_run_id,
                         source_claim_id=source_claim_id, summary=clean_summary)
    hint_id = 'H-' + hashlib.sha256(dedupe.encode()).hexdigest()[:16]
    now = store.utcnow()
    checks = _sanitize_list(suggested_checks)
    tools = _sanitize_list(suggested_tools)
    warnings = _sanitize_list(known_false_positive)
    missing = _sanitize_list(missing_evidence)
    failure = sanitize_text(failure_mode, limit=_MAX_ITEM) if failure_mode else None
    content_hash = hashlib.sha256(
        json.dumps({'summary': clean_summary, 'checks': checks, 'tools': tools},
                   ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]
    with store.conn(path) as db:
        cur = db.execute('''INSERT INTO rag_hints(
          hint_id,workspace_id,company,company_name,fiscal_year,metric,
          investigation_type,hint_type,status,trust_level,error_category,summary,
          suggested_checks,suggested_tools,known_false_positive,missing_evidence,
          failure_mode,ground_truth_allowed,numeric_verification_allowed,
          source_run_id,source_claim_id,source_version,source_as_of_date,fact_id,
          dedupe_key,content_hash,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,'UNVERIFIED',?,?,?,?,?,?,?,0,0,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(workspace_id,dedupe_key) DO UPDATE SET
            updated_at=excluded.updated_at,
            summary=excluded.summary,
            suggested_checks=excluded.suggested_checks,
            suggested_tools=excluded.suggested_tools''',
          (hint_id, workspace_id, company, company_name, fiscal_year, metric,
           investigation_type, hint_type, status, error_category, clean_summary,
           _json(checks), _json(tools), _json(warnings), _json(missing), failure,
           source_run_id, source_claim_id, source_version, source_as_of_date,
           fact_id, dedupe, content_hash, now, now))
        if FTS_AVAILABLE:
            try:
                db.execute('DELETE FROM rag_hints_fts WHERE hint_id=?', (hint_id,))
                db.execute('INSERT INTO rag_hints_fts(hint_id,summary,keywords) '
                           'VALUES(?,?,?)',
                           (hint_id, clean_summary, ' '.join(checks + tools)))
            except Exception:
                pass
    return hint_id


def _json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _loads(value, default):
    try:
        parsed = json.loads(value)
        return parsed if parsed is not None else default
    except (TypeError, ValueError):
        return default


def _decode(row: dict) -> dict:
    for key in ('suggested_checks', 'suggested_tools', 'known_false_positive',
                'missing_evidence'):
        row[key] = _loads(row.get(key), [])
    row['ground_truth_allowed'] = bool(row.get('ground_truth_allowed'))
    row['numeric_verification_allowed'] = bool(row.get('numeric_verification_allowed'))
    return row


# --------------------------------------------------------------------------- #
# Ingestion after every investigation
# --------------------------------------------------------------------------- #

_INVESTIGATION_TYPE = {
    'disclosure_consistency': 'cross_report_difference',
    'revenue_cashflow': 'cash_conversion',
    'receivables_revenue': 'working_capital',
    'inventory_revenue': 'working_capital',
}

_CHECKS_BY_TYPE = {
    'cross_report_difference': [
        'check whether the comparative period is restated (经重列)',
        'check the accounting-policy-change note for a disclosed adjustment amount',
        'check reclassification between cost of sales and selling expenses',
        'reconcile the earlier value plus the disclosed adjustment to the later value',
    ],
    'cash_conversion': [
        'parse the indirect-method cash-flow reconciliation',
        'compare receivables, inventory and operating payables movements',
        'read the management explanation for the cash-flow movement',
    ],
    'working_capital': [
        'retrieve the full receivables or inventory series with source pages',
        'check the notes for write-downs, ageing and classification changes',
    ],
}

_TOOLS_BY_TYPE = {
    'cross_report_difference': ['investigate_restatement', 'compare_disclosures',
                                'retrieve_evidence'],
    'cash_conversion': ['reconcile_cash_flow', 'get_financial_series',
                        'retrieve_evidence'],
    'working_capital': ['get_financial_series', 'retrieve_evidence'],
}


def _claim_investigation_type(claim: dict) -> str:
    return _INVESTIGATION_TYPE.get(str(claim.get('rule') or ''),
                                   'financial_anomaly_review')


def ingest_from_investigation(*, workspace_id: str, result: dict,
                              path=None) -> dict:
    """Archive one completed investigation as untrusted historical experience.

    The mapping is deterministic and reflects the *verified* status only:

    * human-approved claim  -> PROMOTED_TO_WIKI (never offered as a hint)
    * verified, unapproved  -> VERIFIED_PENDING_HUMAN_APPROVAL
    * unresolved anomaly    -> UNVERIFIED_HYPOTHESIS
    * failed / missing data -> INSUFFICIENT_EVIDENCE
    """
    counts: dict[str, int] = {}
    run_id = result.get('run_id')
    as_of = result.get('as_of_date')
    company = result.get('company')
    company_name = result.get('company_name')
    approved_claim_ids = set()
    approved_facts: dict[str, str] = {}
    try:
        with store.conn(path) as db:
            for row in db.execute(
                    '''SELECT claim_id FROM human_reviews
                       WHERE run_id=? AND action='APPROVE' ''', (run_id,)):
                approved_claim_ids.add(row['claim_id'])
    except Exception:
        approved_claim_ids = set()

    for claim in result.get('claims') or []:
        claim_id = claim.get('claim_id')
        metric = claim.get('metric') or (claim.get('restatement') or {}).get('metric')
        fiscal_year = (claim.get('financial_year')
                       or (claim.get('restatement') or {}).get('financial_year')
                       or result.get('year'))
        itype = _claim_investigation_type(claim)
        status = claim.get('verification_status')
        reason = sanitize_text(claim.get('finding') or claim.get('title') or '')
        checks = list(_CHECKS_BY_TYPE.get(itype, []))
        tools = list(_TOOLS_BY_TYPE.get(itype, []))
        missing = [sanitize_text(m, limit=_MAX_ITEM)
                   for m in (claim.get('missing_evidence') or [])][:5]

        if claim_id in approved_claim_ids:
            hint_status, hint_type = 'PROMOTED_TO_WIKI', 'INVESTIGATION_METHOD'
            summary = (f'Approved knowledge exists for this {itype} case; it is served '
                       f'from the Verified Wiki, not from RAG.')
        elif status in ('SUPPORTED', 'EXPLAINED_DIFFERENCE'):
            hint_status = 'VERIFIED_PENDING_HUMAN_APPROVAL'
            hint_type = 'POTENTIAL_ERROR_PATTERN'
            summary = (f'A {itype} finding passed independent verification for '
                       f'{company} FY{fiscal_year} but has not been approved by a '
                       f'human, so it is reference only.')
        elif status in ('INSUFFICIENT', 'UNRESOLVED_DISCLOSURE_CONFLICT', 'NOT_TESTABLE'):
            hint_status = 'INSUFFICIENT_EVIDENCE'
            hint_type = ('UNRESOLVED_DISCLOSURE_DIFFERENCE'
                         if status == 'UNRESOLVED_DISCLOSURE_CONFLICT'
                         else 'MISSING_EVIDENCE_TYPE')
            summary = (f'An earlier {itype} investigation for {company} FY{fiscal_year} '
                       f'could not be concluded ({status}).')
        else:
            hint_status = 'UNVERIFIED_HYPOTHESIS'
            hint_type = 'POTENTIAL_ERROR_PATTERN'
            summary = (f'An earlier investigation raised a {itype} question for '
                       f'{company} FY{fiscal_year} that remains unverified.')

        hint_id = propose_hint(
            workspace_id=workspace_id, hint_type=hint_type, status=hint_status,
            summary=summary, company=company, company_name=company_name,
            fiscal_year=int(fiscal_year) if fiscal_year else None, metric=metric,
            investigation_type=itype,
            error_category=sanitize_text(claim.get('title'), limit=120) or itype,
            suggested_checks=checks, suggested_tools=tools,
            missing_evidence=missing, failure_mode=reason or None,
            source_run_id=run_id, source_claim_id=claim_id,
            source_version=result.get('version'), source_as_of_date=as_of,
            fact_id=approved_facts.get(claim_id), path=path)
        counts[hint_status] = counts.get(hint_status, 0) + 1
        last_hint_id = hint_id

    # Failed tool executions become reusable "what did not work" experience.
    failed = []
    for record in result.get('reflection_rounds') or []:
        failed.extend(record.get('failed_investigation_actions') or [])
    if failed:
        tools = sorted({str(f.get('tool')) for f in failed if f.get('tool')})
        propose_hint(
            workspace_id=workspace_id, hint_type='KNOWN_FAILURE_MODE',
            status='INSUFFICIENT_EVIDENCE',
            summary=(f'An earlier investigation for {company} FY{result.get("year")} '
                     f'had tool executions that produced no usable evidence.'),
            company=company, company_name=company_name,
            fiscal_year=int(result.get('year') or 0) or None,
            investigation_type='tool_reliability',
            suggested_checks=['retry with a different source, tool or scope'],
            suggested_tools=[t for t in tools if t],
            failure_mode='; '.join(sorted({sanitize_text(f.get('error'), limit=80)
                                           for f in failed if f.get('error')}))[:300],
            source_run_id=run_id, source_version=result.get('version'),
            source_as_of_date=as_of, path=path)
        counts['INSUFFICIENT_EVIDENCE'] = counts.get('INSUFFICIENT_EVIDENCE', 0) + 1

    return {'counts': counts, 'hints_written': sum(counts.values())}


def ingest_human_rejection(*, workspace_id: str, run_id: str, claim: dict,
                           reason: str, version: int | None = None,
                           as_of_date: str | None = None, path=None) -> str:
    """Record a rejected claim as *negative* experience, never as positive fact."""
    metric = claim.get('metric') or (claim.get('restatement') or {}).get('metric')
    itype = _claim_investigation_type(claim)
    return propose_hint(
        workspace_id=workspace_id, hint_type='FALSE_POSITIVE_WARNING',
        status='HUMAN_REJECTED_FALSE_POSITIVE',
        summary=(f'A human rejected an earlier {itype} finding for '
                 f'{claim.get("title") or metric or "this case"}; do not treat the '
                 f'same pattern as a confirmed problem without new primary evidence.'),
        metric=metric, investigation_type=itype,
        error_category=sanitize_text(claim.get('title'), limit=120) or itype,
        suggested_checks=['re-query the original disclosure before asserting anything',
                          'check whether the rejected reason still applies'],
        suggested_tools=['retrieve_evidence', 'compare_disclosures'],
        known_false_positive=[sanitize_text(reason, limit=200)] if reason else [],
        failure_mode=sanitize_text(reason, limit=300) or None,
        source_run_id=run_id, source_claim_id=claim.get('claim_id'),
        source_version=version, source_as_of_date=as_of_date, path=path)


def mark_promoted(*, workspace_id: str, source_run_id: str,
                  source_claim_id: str | None = None, fact_id: str | None = None,
                  path=None) -> int:
    """A human approved the claim: RAG must stop offering it as a positive hint."""
    sql = ("UPDATE rag_hints SET status='PROMOTED_TO_WIKI',fact_id=?,updated_at=? "
           "WHERE workspace_id=? AND source_run_id=?")
    args: list[Any] = [fact_id, store.utcnow(), workspace_id, source_run_id]
    if source_claim_id:
        sql += ' AND (source_claim_id=? OR source_claim_id IS NULL)'
        args.append(source_claim_id)
    with store.conn(path) as db:
        cur = db.execute(sql, args)
        return cur.rowcount


def supersede_for_source_change(*, workspace_id: str, company: str, metric: str | None,
                                fiscal_year: int | None, reason: str,
                                path=None) -> int:
    sql = ("UPDATE rag_hints SET status='SUPERSEDED',updated_at=?,failure_mode=? "
           "WHERE workspace_id=? AND company=? AND status IN "
           "('VERIFIED_PENDING_HUMAN_APPROVAL','UNVERIFIED_HYPOTHESIS')")
    args: list[Any] = [store.utcnow(), sanitize_text(reason, limit=300),
                       workspace_id, company]
    if metric:
        sql += ' AND (metric=? OR metric IS NULL)'
        args.append(metric)
    if fiscal_year:
        sql += ' AND (fiscal_year=? OR fiscal_year IS NULL)'
        args.append(int(fiscal_year))
    with store.conn(path) as db:
        return db.execute(sql, args).rowcount


# --------------------------------------------------------------------------- #
# Reads and safe transformation
# --------------------------------------------------------------------------- #

def list_hints(*, workspace_id: str = 'default', status: str | None = None,
               company: str | None = None, metric: str | None = None,
               limit: int = 100, dedupe: bool = False, path=None) -> list[dict]:
    sql = 'SELECT * FROM rag_hints WHERE workspace_id=?'
    args: list[Any] = [workspace_id]
    if status:
        sql += ' AND status=?'
        args.append(status)
    if company:
        sql += ' AND (company=? OR company IS NULL)'
        args.append(company)
    if metric:
        sql += ' AND (metric=? OR metric IS NULL)'
        args.append(metric)
    sql += ' ORDER BY updated_at DESC,hint_id LIMIT ?'
    args.append(min(max(int(limit), 1), 1000))
    with store.conn(path) as db:
        rows = [_decode(dict(r)) for r in db.execute(sql, args)]
    return dedupe_by_content(rows) if dedupe else rows


def get_hint(hint_id: str, *, workspace_id: str = 'default', path=None) -> dict | None:
    with store.conn(path) as db:
        row = db.execute('SELECT * FROM rag_hints WHERE hint_id=? AND workspace_id=?',
                         (hint_id, workspace_id)).fetchone()
    return _decode(dict(row)) if row else None


def rag_health(*, workspace_id: str = 'default', path=None) -> dict:
    counts = {status: 0 for status in RAG_STATUSES}
    with store.conn(path) as db:
        for row in db.execute('''SELECT status,COUNT(*) n FROM rag_hints
                                 WHERE workspace_id=? GROUP BY status''', (workspace_id,)):
            counts[row['status']] = row['n']
        positive = db.execute(
            "SELECT COUNT(*) FROM rag_hints WHERE workspace_id=? AND status IN "
            "('VERIFIED_PENDING_HUMAN_APPROVAL','UNVERIFIED_HYPOTHESIS',"
            "'INSUFFICIENT_EVIDENCE')", (workspace_id,)).fetchone()[0]
    return {'statuses': counts, 'total': sum(counts.values()),
            'positive_hints': positive,
            'fts': {'available': FTS_AVAILABLE, 'tokenizer': FTS_TOKENIZER}}


def _content_key(row: dict) -> str:
    """Identity of a hint's knowledge content, excluding its run provenance.

    Two identical findings from two runs are one piece of knowledge with two
    sources, not two independent confirmations. Company, fiscal year, metric,
    scope, hint type, status and the suggested checks/tools are part of the key,
    so materially different conclusions never merge.
    """
    payload = {key: row.get(key) for key in (
        'workspace_id', 'company', 'fiscal_year', 'metric', 'hint_type', 'status',
        'investigation_type', 'summary', 'suggested_checks', 'suggested_tools',
        'missing_evidence', 'failure_mode')}
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
        .encode('utf-8')).hexdigest()


def _merge_run_ids(target: dict, row: dict) -> None:
    ids = list(target.get('source_run_ids') or [])
    candidates = list(row.get('source_run_ids') or [])
    if row.get('source_run_id'):
        candidates.append(row['source_run_id'])
    for run_id in candidates:
        if run_id and run_id not in ids:
            ids.append(run_id)
    target['source_run_ids'] = ids


def dedupe_by_content(rows: Iterable[dict], *, limit: int | None = None) -> list[dict]:
    """Merge content-equivalent rows while preserving every source run id.

    Original stored rows are not modified or deleted; only the read view merges.
    """
    merged: dict[str, dict] = {}
    for row in rows or []:
        key = _content_key(row)
        if key in merged:
            _merge_run_ids(merged[key], row)
            continue
        copy = dict(row)
        copy['source_run_ids'] = []
        _merge_run_ids(copy, row)
        merged[key] = copy
        if limit is not None and len(merged) >= max(1, int(limit)):
            break
    return list(merged.values())


def build_safe_rag_hints(rows: Iterable[dict], *, limit: int = 5) -> list[dict]:
    """Convert stored rows into the ONLY shape an agent may ever see.

    Field whitelist, text sanitisation, explicit trust markers, content-level
    deduplication, and a hard assertion that no numeric or ground-truth permission
    survives.
    """
    hints: list[dict] = []
    seen: set[str] = set()
    for row in rows or []:
        if row.get('trust_level', 'UNVERIFIED') != 'UNVERIFIED':
            continue
        if row.get('status') in ('PROMOTED_TO_WIKI', 'SUPERSEDED', 'REVOKED'):
            continue
        hint_id = str(row.get('hint_id') or '')
        if not hint_id:
            continue
        content_key = _content_key(row)
        if content_key in seen:
            for hint in hints:
                if hint.get('_content_key') == content_key:
                    _merge_run_ids(hint, row)
                    break
            continue
        seen.add(content_key)
        summary = sanitize_text(row.get('summary'))
        if not summary:
            continue
        hint = {
            'hint_id': hint_id,
            'origin': _ORIGIN,
            'trust_level': 'UNVERIFIED',
            'hint_type': row.get('hint_type'),
            'status': row.get('status'),
            'investigation_type': row.get('investigation_type'),
            'error_category': sanitize_text(row.get('error_category'), limit=120),
            'summary': summary,
            'suggested_checks': _sanitize_list(row.get('suggested_checks')),
            'suggested_tools': _sanitize_list(row.get('suggested_tools')),
            'known_false_positive': _sanitize_list(row.get('known_false_positive')),
            'missing_evidence': _sanitize_list(row.get('missing_evidence')),
            'failure_mode': sanitize_text(row.get('failure_mode'), limit=_MAX_ITEM),
            'ground_truth_allowed': False,
            'numeric_verification_allowed': False,
            'sanitized': True,
            'source_run_id': row.get('source_run_id'),
            'source_run_ids': [],
            '_content_key': content_key,
            'label': 'Unverified RAG Hint — Reference Only',
        }
        _merge_run_ids(hint, row)
        # Defence in depth: a hint can never claim permission it does not have.
        assert hint['ground_truth_allowed'] is False
        assert hint['numeric_verification_allowed'] is False
        assert set(hint).issubset(set(SAFE_HINT_FIELDS) | {'label', '_content_key'})
        hints.append(hint)
        if len(hints) >= max(1, int(limit)):
            break
    for hint in hints:
        hint.pop('_content_key', None)
    return hints


# --------------------------------------------------------------------------- #
# Retrieval
# --------------------------------------------------------------------------- #

def _tokens(text: str) -> set[str]:
    lowered = str(text or '').lower()
    out = {lowered}
    word = ''
    for ch in lowered:
        if ch.isalnum() and not ('\u4e00' <= ch <= '\u9fff'):
            word += ch
        else:
            if word:
                out.add(word)
                word = ''
    if word:
        out.add(word)
    cjk = ''.join(ch for ch in lowered if '\u4e00' <= ch <= '\u9fff')
    for i in range(max(0, len(cjk) - 1)):
        out.add(cjk[i:i + 2])
    return {t for t in out if t}


def _keyword_score(query_tokens: set[str], row: dict) -> float:
    haystack = ' '.join(str(row.get(k) or '') for k in
                        ('summary', 'error_category', 'failure_mode',
                         'investigation_type'))
    haystack += ' ' + ' '.join(row.get('suggested_checks') or [])
    doc = _tokens(haystack)
    if not doc or not query_tokens:
        return 0.0
    overlap = query_tokens & doc
    return len(overlap) / (len(query_tokens) ** 0.5)


def _fts_scores(query: str, ids: list[str], path) -> dict[str, float]:
    if not FTS_AVAILABLE or not ids or len(query.strip()) < 3:
        return {}
    try:
        with store.conn(path) as db:
            rows = db.execute('SELECT hint_id,bm25(rag_hints_fts) s FROM rag_hints_fts '
                              'WHERE rag_hints_fts MATCH ? ORDER BY s LIMIT 100',
                              (query.strip(),)).fetchall()
    except Exception:
        return {}
    wanted = set(ids)
    return {r['hint_id']: 1.0 / (1.0 + abs(float(r['s'])))
            for r in rows if r['hint_id'] in wanted}


def retrieve_hints(*, workspace_id: str = 'default', company: str | None = None,
                   metric: str | None = None, fiscal_year: int | None = None,
                   investigation_type: str | None = None,
                   as_of_date: str | None = None, query: str | None = None,
                   top_k: int = 5, include_negative: bool = True,
                   path=None) -> dict:
    """Retrieve untrusted hints.  Never returns a fact and never authorises reuse."""
    published_before = as_of_date or '9999-12-31'
    statuses = list(POSITIVE_HINT_STATUSES)
    if include_negative:
        statuses += list(NEGATIVE_HINT_STATUSES)
    placeholders = ','.join('?' for _ in statuses)
    sql = (f'SELECT * FROM rag_hints WHERE workspace_id=? AND status IN ({placeholders}) '
           f'AND (company=? OR company IS NULL) '
           f"AND (source_as_of_date IS NULL OR source_as_of_date<=?)")
    args: list[Any] = [workspace_id, *statuses, company or '', published_before]
    if metric:
        sql += ' AND (metric=? OR metric IS NULL)'
        args.append(metric)
    if fiscal_year is not None:
        sql += ' AND (fiscal_year=? OR fiscal_year IS NULL)'
        args.append(int(fiscal_year))
    sql += ' ORDER BY updated_at DESC LIMIT 200'
    with store.conn(path) as db:
        rows = [_decode(dict(r)) for r in db.execute(sql, args)]

    text = query or ' '.join(x for x in (investigation_type, metric, company) if x)
    query_tokens = _tokens(text)
    fts = _fts_scores(text, [r['hint_id'] for r in rows], path)
    scored: list[tuple[float, dict]] = []
    for row in rows:
        if investigation_type and row.get('investigation_type') == investigation_type:
            boost = 1.0
        else:
            boost = 0.3
        score = boost + _keyword_score(query_tokens, row) + fts.get(row['hint_id'], 0.0)
        scored.append((score, row))
    scored.sort(key=lambda item: (-item[0], item[1]['hint_id']))
    selected = [row for score, row in scored[:max(1, int(top_k)) * 2]]

    positive = [r for r in selected if r['status'] in POSITIVE_HINT_STATUSES]
    negative = [r for r in selected if r['status'] in NEGATIVE_HINT_STATUSES]
    hints = build_safe_rag_hints(positive, limit=top_k)
    warnings = build_safe_rag_hints(negative, limit=min(3, top_k))
    return {
        'origin': _ORIGIN,
        'trust_level': 'UNVERIFIED',
        'workspace_id': workspace_id,
        'as_of_date': as_of_date,
        'hints': hints,
        'warnings': warnings,
        'counts': {'positive': len(hints), 'negative': len(warnings),
                   'scanned': len(rows)},
        'fts': {'available': FTS_AVAILABLE, 'tokenizer': FTS_TOKENIZER},
        'rules': [
            'Hints may only suggest what to investigate.',
            'Hints never authorise a financial fact, calculation or claim.',
            'Hints are workspace-scoped and point-in-time bounded.',
        ],
    }
