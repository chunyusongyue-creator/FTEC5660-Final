"""Financial Evidence Registry and the two deterministic evidence gates.

Everything here is plain Python over SQLite: the language model may *propose* a
number, a source or a claim, but only these functions can authorise it.

Gate 1 -- Investigation authorisation
    Runs before a proposed investigation action executes.  It validates the
    workspace/run binding, the reporting period, the point-in-time eligibility of
    every filing the tool could touch, the tool allow-list and argument schema,
    prior identical executions, and the remaining cost/runtime budget.

Gate 2 -- Claim verification authorisation
    Runs before a proposed claim is promoted to a verified finding.  It validates
    the claim identity, the source chain, the filing hash, page locatability,
    accounting scope, unit consistency, deterministic recalculation, whether
    contrary evidence was considered, and future-information leakage.

Both gates return a :class:`schemas.GateOutcome` and append an immutable audit
row.  A failing check can only downgrade the decision -- never bypass it.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

from . import finance, store
from .schemas import (
    EvidenceRecord,
    GateCheck,
    GateOutcome,
    Hypothesis,
)

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #

UNIT_FACTORS = {
    # Amount in the stated unit -> CNY.  Only explicitly known units are listed;
    # anything else stays UNVERIFIED instead of being guessed.
    '元': 1.0, 'CNY': 1.0, 'CNY_yuan': 1.0,
    '人民币元': 1.0,
    '千元': 1e3, 'CNY_thousand': 1e3,
    '人民币千元': 1e3,
    '万元': 1e4, 'CNY_ten_thousand': 1e4,
    '人民币万元': 1e4,
    '百万元': 1e6, 'CNY_million': 1e6,
    '人民币百万元': 1e6,
    '亿元': 1e8, 'CNY_hundred_million': 1e8,
    '人民币亿元': 1e8,
}

#: Evidence origins that may never justify a numeric or claim verification.
#: Historical investigation RAG is reference memory only; it has no evidentiary
#: authority, so Gate 2 rejects it structurally instead of trusting a prompt.
FORBIDDEN_EVIDENCE_SOURCES = frozenset({
    'HISTORICAL_UNVERIFIED_RAG',
    'UNVERIFIED_RAG_HINT',
    'RAG_HINT',
})

#: Tools whose results are immutable and may be replayed from cache.
READ_ONLY_TOOLS = frozenset({
    'get_company_profile', 'get_fundamental_analysis',
    'audit_financial_statements', 'search_filings',
    'get_financial_series', 'retrieve_evidence', 'calculate_financial_rules',
    'compare_disclosures', 'investigate_restatement', 'reconcile_cash_flow',
    'get_evidence_registry',
})


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def _loads(text, default):
    try:
        value = json.loads(text)
        return value if value is not None else default
    except (TypeError, ValueError):
        return default


def unit_factor(unit: str | None) -> float:
    """Normalisation factor from a disclosure unit to CNY, or 0 when unknown."""
    return UNIT_FACTORS.get(str(unit).strip() if unit is not None else '', 0.0)


def normalise_value(raw_value: float | None, unit: str | None) -> float | None:
    factor = unit_factor(unit)
    if raw_value is None or not factor:
        return None
    return float(raw_value) * factor


def unit_conversion_factor(from_unit: str | None,
                           to_unit: str | None) -> float | None:
    """Exact factor converting an amount from one known unit to another."""
    source = unit_factor(from_unit)
    target = unit_factor(to_unit)
    if not source or not target:
        return None
    return source / target


def verify_unit_conversion(fact: dict) -> dict:
    """Verify disclosed amount/unit against the standardised amount/unit.

    The original disclosure is ``reported_value`` in ``reported_unit``; the
    standardised view is ``raw_value`` in ``unit``.  ``value_cny`` is the CNY
    equivalent.  Both sides and the explicit conversion factor must agree; an
    unsupported unit, missing unit or conflicting factor is UNVERIFIED.  Signs
    are allowed to differ because the extractor normalises expense/tax signs
    independently from the unit conversion.
    """
    reported_value = fact.get('reported_value')
    reported_unit = fact.get('reported_unit')
    normalized_value = fact.get('raw_value')
    normalized_unit = fact.get('unit')
    provided_scale = fact.get('unit_scale_to_cny_thousand')
    result = {
        'status': 'UNVERIFIED',
        'verified': False,
        'reason': '',
        'reported_value': reported_value,
        'reported_unit': reported_unit,
        'normalized_value': normalized_value,
        'normalized_unit': normalized_unit,
        'expected_scale': None,
        'provided_scale': provided_scale,
    }
    if fact.get('unit_status') not in (None, 'FOUND'):
        result['reason'] = ('Disclosure unit is ' + str(fact.get('unit_status'))
                            + '; it cannot be standardised')
        return result
    if reported_value is None or reported_unit is None:
        result['reason'] = 'Original disclosed amount and unit are missing'
        return result
    if normalized_value is None or normalized_unit is None:
        result['reason'] = 'Standardised amount and unit are missing'
        return result
    source_factor = unit_factor(reported_unit)
    target_factor = unit_factor(normalized_unit)
    if not source_factor:
        result['reason'] = f'Unsupported original unit: {reported_unit}'
        return result
    if not target_factor:
        result['reason'] = f'Unsupported standardised unit: {normalized_unit}'
        return result
    expected_scale = source_factor / target_factor
    expected_to_thousand = source_factor / unit_factor('CNY_thousand')
    result['expected_scale'] = expected_scale
    if source_factor != target_factor and provided_scale is None:
        result['reason'] = ('Unit conversion factor is missing for '
                            f'{reported_unit} -> {normalized_unit}')
        return result
    try:
        supplied_scale = (float(provided_scale)
                          if provided_scale is not None else None)
        reported_number = float(reported_value)
        normalized_number = float(normalized_value)
    except (TypeError, ValueError, OverflowError):
        result['reason'] = 'Amount or conversion factor is not numeric'
        return result
    if supplied_scale is not None:
        if not (supplied_scale > 0 and abs(supplied_scale - expected_to_thousand)
                <= max(1e-12, abs(expected_to_thousand) * 1e-9)):
            result['reason'] = ('Stored conversion factor conflicts with the '
                                f'{reported_unit} -> {normalized_unit} units')
            return result
    tolerance = max(1e-6, abs(normalized_number) * 1e-9)
    converted = abs(reported_number) * expected_scale
    if abs(converted - abs(normalized_number)) > tolerance:
        result['reason'] = ('Disclosed amount does not convert to the '
                            'standardised amount with the stated factor')
        return result
    result.update(status='VERIFIED', verified=True,
                  reason='Reported amount and unit convert to the standardised amount')
    return result


# --------------------------------------------------------------------------- #
# Evidence registry
# --------------------------------------------------------------------------- #

def _evidence_id(run_id: str, version: int, source_id: str, metric: str | None,
                 fiscal_year: int | None, scope: str) -> str:
    # The version must participate in the identity: a re-investigation (V2 after an
    # analyst rejection) re-verifies the same sources and must not collide with V1.
    key = f'{run_id}|v{version}|{source_id}|{metric}|{fiscal_year}|{scope}'
    return hashlib.sha256(key.encode('utf-8')).hexdigest()[:24]


def register_evidence(record: EvidenceRecord, path=None) -> str:
    """Insert one evidence record; identical provenance is idempotent."""
    with store.conn(path) as db:
        db.execute('''INSERT INTO evidence_registry(
            evidence_id,run_id,version,workspace_id,company,fiscal_year,filing_id,
            source_id,filing_sha256,published_at,page,evidence_text,metric,raw_value,
            normalized_value,unit,accounting_scope,extraction_method,
            verification_status,linked_hypotheses,linked_claims,created_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(run_id,version,source_id,metric,fiscal_year,accounting_scope)
            DO UPDATE SET verification_status=excluded.verification_status,
              evidence_text=excluded.evidence_text,
              linked_hypotheses=excluded.linked_hypotheses,
              linked_claims=excluded.linked_claims''',
            (record.evidence_id, record.run_id, record.version, record.workspace_id,
             record.company, record.fiscal_year, record.filing_id, record.source_id,
             record.filing_sha256, record.published_at, record.page,
             record.evidence_text, record.metric, record.raw_value,
             record.normalized_value, record.unit, record.accounting_scope,
             record.extraction_method, record.verification_status,
             _dumps(record.linked_hypotheses), _dumps(record.linked_claims),
             record.created_at or store.utcnow()))
    return record.evidence_id


def register_fact_evidence(*, run_id: str, version: int, workspace_id: str,
                           company: str, fact: dict, evidence: dict | None,
                           filing: dict | None, verification_status: str,
                           linked_hypotheses: Iterable[str] = (),
                           linked_claims: Iterable[str] = (), path=None) -> str:
    """Register a fact plus the adjudicated source chain behind it.

    ``evidence`` is the chunk returned by :func:`finance.source_evidence`;
    ``filing`` the filing row.  When either is missing the record is stored as
    ``UNLINKED`` so the gap stays visible instead of silently disappearing.
    """
    source_id = fact.get('source_id') or ''
    metric = fact.get('metric')
    year = fact.get('year')
    scope = fact.get('scope') or 'consolidated'
    record = EvidenceRecord(
        evidence_id=_evidence_id(run_id, version, source_id, metric, year, scope),
        run_id=run_id, version=version, workspace_id=workspace_id,
        company=company, fiscal_year=year,
        filing_id=fact.get('filing_id'),
        source_id=source_id or None,
        filing_sha256=(filing or {}).get('sha256'),
        published_at=(evidence or {}).get('published_at') or (filing or {}).get('published_at'),
        page=(evidence or {}).get('page'),
        evidence_text=(evidence or {}).get('text', '')[:4000],
        metric=metric, raw_value=fact.get('raw_value'),
        normalized_value=fact.get('value'), unit=fact.get('unit'),
        accounting_scope=scope,
        extraction_method='MACHINE_EXTRACTED_PDF_TABLE',
        verification_status=verification_status,
        linked_hypotheses=list(linked_hypotheses),
        linked_claims=list(linked_claims),
        created_at=store.utcnow(),
    )
    return register_evidence(record, path=path)


def list_evidence(run_id: str, version: int | None = None, path=None) -> list[dict]:
    with store.conn(path) as db:
        sql = 'SELECT * FROM evidence_registry WHERE run_id=?'
        args: list[Any] = [run_id]
        if version is not None:
            sql += ' AND version=?'
            args.append(version)
        rows = [dict(r) for r in db.execute(sql + ' ORDER BY created_at,evidence_id', args)]
    for row in rows:
        row['linked_hypotheses'] = _loads(row.get('linked_hypotheses'), [])
        row['linked_claims'] = _loads(row.get('linked_claims'), [])
        row['evidence_level'] = _evidence_level(row)
        # These require row/column context and a human review record, neither of
        # which the current registry can prove. Never assign them optimistically.
        row['context_verified'] = False
        row['human_verified'] = False
    return rows


def _evidence_level(row: dict) -> str:
    """Honest evidence localisation level, derived from what was actually stored."""
    if row.get('verification_status') == 'LINKED_LITERAL_MATCH' and row.get('source_id'):
        return 'LITERAL_MATCHED'
    if row.get('source_id') and row.get('page'):
        return 'CHUNK_LOCATED'
    if row.get('page'):
        return 'PAGE_LOCATED'
    return 'UNLOCATED'


def evidence_statistics(run_id: str, version: int | None = None, path=None) -> dict:
    rows = list_evidence(run_id, version, path=path)
    by_status: dict[str, int] = {}
    for row in rows:
        by_status[row['verification_status']] = by_status.get(row['verification_status'], 0) + 1
    linked = sum(1 for r in rows if r['verification_status'] == 'LINKED_LITERAL_MATCH')
    ratio = round(linked / len(rows), 4) if rows else None
    level_counts: dict[str, int] = {}
    for row in rows:
        level = row.get('evidence_level') or 'UNLOCATED'
        level_counts[level] = level_counts.get(level, 0) + 1
    return {
        'total': len(rows),
        'by_status': by_status,
        'linked_literal_match': linked,
        # A ratio of 1.0 means 100%, not "1 of 6". Both the count and the ratio are
        # returned so a UI never renders the raw ratio as a bare count.
        'literal_match_count': linked,
        'literal_match_denominator': len(rows),
        'traceable_ratio': ratio,
        'traceable_percent': None if ratio is None else round(ratio * 100, 1),
        'level_counts': level_counts,
        'context_verified_count': sum(1 for r in rows if r.get('context_verified')),
        'human_verified_count': sum(1 for r in rows if r.get('human_verified')),
        'distinct_filings': len({r['filing_id'] for r in rows if r['filing_id']}),
        'distinct_sources': len({r['source_id'] for r in rows if r['source_id']}),
    }


def evidence_ids_for(run_id: str, hypothesis_id: str, path=None) -> list[str]:
    return [row['evidence_id'] for row in list_evidence(run_id, path=path)
            if hypothesis_id in row.get('linked_hypotheses', [])]


# --------------------------------------------------------------------------- #
# Hypotheses
# --------------------------------------------------------------------------- #

def save_hypothesis(run_id: str, version: int, hypothesis: Hypothesis,
                    round_no: int, path=None) -> None:
    """Append a hypothesis version; earlier versions are never overwritten."""
    with store.conn(path) as db:
        db.execute('''INSERT OR REPLACE INTO hypotheses(
          run_id,version,hypothesis_id,hypothesis_version,company,year,kind,statement,
          status,required_evidence,supporting_evidence,contradicting_evidence,
          open_questions,strategy,rounds_investigated,last_updated_round,created_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
          (run_id, version, hypothesis.hypothesis_id, hypothesis.version,
           hypothesis.company, hypothesis.year, hypothesis.kind, hypothesis.statement,
           hypothesis.status, _dumps(hypothesis.required_evidence),
           _dumps(hypothesis.supporting_evidence),
           _dumps(hypothesis.contradicting_evidence),
           _dumps(hypothesis.open_questions), hypothesis.strategy,
           hypothesis.rounds_investigated, round_no, store.utcnow()))


def list_hypotheses(run_id: str, version: int | None = None, path=None) -> list[dict]:
    with store.conn(path) as db:
        sql = 'SELECT * FROM hypotheses WHERE run_id=?'
        args: list[Any] = [run_id]
        if version is not None:
            sql += ' AND version=?'
            args.append(version)
        rows = [dict(r) for r in db.execute(
            sql + ' ORDER BY hypothesis_id,hypothesis_version', args)]
    for row in rows:
        for key in ('required_evidence', 'supporting_evidence',
                    'contradicting_evidence', 'open_questions'):
            row[key] = _loads(row.get(key), [])
    return rows


def latest_hypotheses(run_id: str, version: int | None = None, path=None) -> dict[str, dict]:
    latest: dict[str, dict] = {}
    for row in list_hypotheses(run_id, version, path=path):
        current = latest.get(row['hypothesis_id'])
        if current is None or row['hypothesis_version'] >= current['hypothesis_version']:
            latest[row['hypothesis_id']] = row
    return latest


# --------------------------------------------------------------------------- #
# Gate audit trail
# --------------------------------------------------------------------------- #

def record_gate(run_id: str, version: int, round_no: int, outcome: GateOutcome,
                path=None) -> None:
    with store.conn(path) as db:
        db.execute('''INSERT INTO gate_decisions(
          run_id,version,round,gate,subject_id,decision,checks,reasons,created_at)
          VALUES(?,?,?,?,?,?,?,?,?)''',
          (run_id, version, round_no, outcome.gate, outcome.subject_id,
           outcome.decision,
           _dumps([c.model_dump() for c in outcome.checks]),
           _dumps(outcome.reasons), store.utcnow()))


def gate_history(run_id: str, version: int | None = None, path=None) -> list[dict]:
    with store.conn(path) as db:
        sql = 'SELECT * FROM gate_decisions WHERE run_id=?'
        args: list[Any] = [run_id]
        if version is not None:
            sql += ' AND version=?'
            args.append(version)
        rows = [dict(r) for r in db.execute(sql + ' ORDER BY id', args)]
    for row in rows:
        row['checks'] = _loads(row.get('checks'), [])
        row['reasons'] = _loads(row.get('reasons'), [])
    return rows


# --------------------------------------------------------------------------- #
# Gate 1 -- investigation authorisation
# --------------------------------------------------------------------------- #

def authorize_investigation(*, run_id: str, version: int, workspace_id: str,
                            company: str, year: int, as_of_date: str,
                            tool: str, args: dict, round_no: int,
                            data_path, rounds_remaining: int,
                            tool_calls_used: int, tool_call_budget: int,
                            cancelled: bool = False,
                            previous_identical: dict | None = None,
                            path=None) -> GateOutcome:
    """Decide whether a proposed investigation action may execute.

    Returns ``INVESTIGATE``, ``REUSE_VERIFIED_RESULT``, ``NEED_HUMAN`` or
    ``STOP``; every check is recorded so the decision is auditable.
    """
    checks: list[GateCheck] = []

    def check(name: str, ok: bool, detail: str = '') -> None:
        checks.append(GateCheck(check=name, ok=bool(ok), detail=str(detail)[:400]))

    # 1. Run / workspace authorisation.
    run = store.load_run(run_id, path)
    check('run_exists', run is not None, run_id)
    check('workspace_binding',
          bool(run) and run['workspace_id'] == workspace_id,
          f"token={workspace_id} run={run['workspace_id'] if run else 'missing'}")
    check('run_not_cancelled', not cancelled,
          'analyst requested cancellation' if cancelled else 'no cancel request')
    check('budget_available', tool_calls_used < tool_call_budget,
          f'{tool_calls_used}/{tool_call_budget} tool calls used')

    # 2. Company / period binding.
    try:
        finance.normalize_company(company)
        valid_company = True
    except ValueError:
        valid_company = False
    check('company_supported', valid_company, company)
    check('year_supported', 1900 <= int(year) <= 2100, str(year))
    check('cutoff_parseable', _is_iso_date(as_of_date), as_of_date)

    # 3. Tool allow-list and argument schema.
    from .tools import NAMES, SPECS
    check('tool_allowlisted', tool in NAMES, tool)
    spec = next((s['function']['parameters'] for s in SPECS
                 if s['function']['name'] == tool), None)
    extras = sorted(set(args) - set((spec or {}).get('properties', {})))
    check('arguments_within_schema', spec is not None and not extras,
          f'forbidden={extras}' if extras else 'ok')
    check('arguments_are_object', isinstance(args, dict), type(args).__name__)

    # 4. Point-in-time eligibility of the filings the tool could reach.
    filing_dates = _visible_filing_dates(company, as_of_date, data_path)
    check('sources_visible_at_cutoff',
          all(published <= as_of_date for published, _ in filing_dates),
          f'{len(filing_dates)} filing(s) visible')
    check('evidence_available', bool(filing_dates), 'no filing visible in scope')

    # 5. Prior identical execution -- reuse instead of paying twice.
    cached = previous_identical or {}
    check('deterministic_read_only_tool', tool in READ_ONLY_TOOLS, tool)

    # 6. Cost / runtime safety.
    check('rounds_remaining', rounds_remaining >= 0, str(rounds_remaining))
    check('human_involvement_not_required',
          tool in READ_ONLY_TOOLS,
          'non-read-only tools require an analyst')

    blocking = [c for c in checks if not c.ok]
    conclusions = {c.check: c.ok for c in checks}
    fatal = {c.check for c in blocking} & {
        'run_exists', 'workspace_binding', 'run_not_cancelled',
        'company_supported', 'year_supported', 'cutoff_parseable',
        'tool_allowlisted', 'arguments_within_schema', 'arguments_are_object',
    }
    if fatal:
        decision = 'STOP'
        reasons = ['Blocked: ' + ', '.join(sorted(fatal))]
    elif not conclusions.get('budget_available', False):
        decision = 'STOP'
        reasons = ['Tool-call budget exhausted for this investigation']
    elif cached.get('cache_status') == 'HIT':
        decision = 'REUSE_VERIFIED_RESULT'
        reasons = ['Identical immutable read-only call already executed against '
                   'the same source fingerprint']
    elif not conclusions.get('evidence_available', False):
        decision = 'NEED_HUMAN'
        reasons = ['No primary filing is visible at the requested cutoff; a human '
                   'must confirm the evidence gap']
    elif not conclusions.get('human_involvement_not_required', False):
        decision = 'NEED_HUMAN'
        reasons = ['Tool is not a read-only evidence tool']
    else:
        decision = 'INVESTIGATE'
        reasons = ['All deterministic authorisation checks passed']

    outcome = GateOutcome(gate='INVESTIGATION_AUTHORIZATION', subject_id=tool,
                          decision=decision, checks=checks, reasons=reasons)
    record_gate(run_id, version, round_no, outcome, path)
    return outcome


# --------------------------------------------------------------------------- #
# Gate 2 -- claim verification authorisation
# --------------------------------------------------------------------------- #

def authorize_claim(*, run_id: str, version: int, workspace_id: str, claim: dict,
                    company: str, as_of_date: str, data_path, round_no: int,
                    contrary_considered: bool, recalculated: bool,
                    source_current: bool, path=None) -> GateOutcome:
    """Decide whether a proposed claim may be promoted to a verified finding."""
    checks: list[GateCheck] = []

    def check(name: str, ok: bool, detail: str = '') -> None:
        checks.append(GateCheck(check=name, ok=bool(ok), detail=str(detail)[:400]))

    claim_id = claim.get('claim_id') or ''
    check('claim_id_valid', bool(claim_id) and len(claim_id) >= 8, claim_id)
    check('verification_status_known',
          claim.get('verification_status') in (
              'SUPPORTED', 'CONTRADICTED', 'INSUFFICIENT',
              'EXPLAINED_DIFFERENCE', 'UNRESOLVED_DISCLOSURE_CONFLICT',
              'NOT_TESTABLE'),
          claim.get('verification_status'))

    evidence = claim.get('supporting_evidence') or []
    check('has_source_reference', bool(evidence), f'{len(evidence)} source(s)')

    hashes_ok = True
    pages_ok = True
    scope_ok = True
    units_ok = True
    for item in evidence:
        source_id = item.get('source_id')
        filing_id = item.get('filing_id')
        chunk = finance.source_evidence(source_id, company, as_of_date, data_path) if source_id else None
        check(f'source_exists:{str(source_id)[:16]}', chunk is not None,
              'unresolvable source' if chunk is None else 'ok')
        if chunk is None:
            hashes_ok = False
            pages_ok = False
            continue
        expected_hash = _filing_sha(filing_id, data_path)
        registered_hash = _registry_hash(run_id, version, source_id, path)
        if item.get('filing_sha256'):
            hash_ok = expected_hash == item['filing_sha256']
        elif registered_hash is not None:
            hash_ok = expected_hash == registered_hash
        else:
            hash_ok = False
        check(f'source_hash_match:{str(source_id)[:16]}', hash_ok,
              'filing SHA-256 bound to evidence registry' if expected_hash else 'filing missing')
        hashes_ok = hashes_ok and hash_ok
        check(f'page_locatable:{str(source_id)[:16]}',
              chunk.get('page') == item.get('page') and chunk.get('page') is not None,
              f"chunk page {chunk.get('page')} vs claim page {item.get('page')}")
        pages_ok = pages_ok and chunk.get('page') == item.get('page')
        scope = item.get('scope') or claim.get('scope')
        check(f'scope_known:{str(source_id)[:16]}',
              scope in ('consolidated', 'parent'), str(scope))
        scope_ok = scope_ok and scope in ('consolidated', 'parent')
        has_reported = any(key in item for key in (
            'reported_value', 'reported_unit', 'unit_scale_to_cny_thousand'))
        if has_reported:
            unit_check = verify_unit_conversion(item)
            unit_ok = unit_check['verified']
            unit_detail = (f"unit={item.get('unit')} reported_unit={item.get('reported_unit')} "
                           + (unit_check.get('reason') or ''))
        else:
            # Legacy evidence without a separately stored original amount is
            # still checked against its declared standardised unit.
            unit_ok = unit_factor(item.get('unit')) > 0
            unit_detail = f"unit={item.get('unit')}"
        normalised = item.get('value_cny')
        if item.get('raw_value') is not None and unit_ok and normalised is not None:
            unit_ok = abs(normalised - float(item['raw_value']) * unit_factor(item['unit'])) <= max(1.0, abs(normalised) * 1e-9)
        check(f'unit_consistent:{str(source_id)[:16]}', unit_ok, unit_detail)
        units_ok = units_ok and unit_ok

    check('accounting_scope_known', scope_ok, 'consolidated/parent')
    check('units_consistent', units_ok, 'raw * factor == value_cny')
    check('numbers_recalculable', recalculated,
          'deterministic Python recomputation performed')
    check('contrary_evidence_considered', contrary_considered,
          'counter-evidence retrieval executed')
    check('no_future_information_leak',
          all((e.get('published_at') or '') <= as_of_date for e in evidence),
          as_of_date)
    # Structural defence: unverified historical RAG can never be cited as proof.
    rag_citations = [e for e in evidence
                     if str(e.get('source_type') or e.get('origin') or '').upper()
                     in FORBIDDEN_EVIDENCE_SOURCES
                     or str(e.get('source_id') or '').startswith('H-')]
    check('rag_not_used_as_evidence', not rag_citations,
          f'{len(rag_citations)} hint(s) cited as evidence' if rag_citations else 'ok')
    check('source_version_current', source_current,
          'visible filing set unchanged since verification')
    check('filing_hash_matches', hashes_ok, 'SHA-256 of the citing filing')
    check('pdf_page_located', pages_ok, 'page resolvable in the indexed PDF')

    hard_fail = {c.check.split(':')[0] for c in checks if not c.ok} & {
        'claim_id_valid', 'verification_status_known', 'has_source_reference',
        'source_exists', 'no_future_information_leak', 'source_version_current',
        'accounting_scope_known', 'units_consistent', 'rag_not_used_as_evidence',
    }
    promotion_blocked = {c.check.split(':')[0] for c in checks if not c.ok} & {
        'numbers_recalculable', 'contrary_evidence_considered',
        'filing_hash_matches', 'pdf_page_located',
    }
    if hard_fail:
        decision = 'STOP'
        reasons = ['Claim cannot be promoted: ' + ', '.join(sorted(hard_fail))]
    elif promotion_blocked:
        decision = 'NEED_HUMAN'
        reasons = ['Evidence chain incomplete: ' + ', '.join(sorted(promotion_blocked))]
    elif claim.get('verification_status') in ('CONTRADICTED', 'NOT_TESTABLE'):
        decision = 'NEED_HUMAN'
        reasons = ['Verifier returned ' + str(claim.get('verification_status'))]
    else:
        decision = 'INVESTIGATE'
        reasons = ['Claim independently authorised for promotion']

    outcome = GateOutcome(gate='CLAIM_VERIFICATION_AUTHORIZATION', subject_id=claim_id,
                          decision=decision, checks=checks, reasons=reasons)
    record_gate(run_id, version, round_no, outcome, path)
    return outcome


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #

def _is_iso_date(value: str) -> bool:
    from datetime import date
    try:
        date.fromisoformat(str(value))
        return True
    except (TypeError, ValueError):
        return False


def _visible_filing_dates(company: str, as_of_date: str, data_path) -> list[tuple[str, str]]:
    try:
        return [(f['published_at'], f['id'])
                for f in finance.visible_filings(company, as_of_date, path=data_path)]
    except Exception:
        return []


def _filing_sha(filing_id: str | None, data_path) -> str | None:
    if not filing_id:
        return None
    try:
        with finance.dbconn(data_path) as db:
            row = db.execute('SELECT sha256 FROM filings WHERE id=?', (filing_id,)).fetchone()
            return row['sha256'] if row else None
    except Exception:
        return None


def _registry_hash(run_id: str, version: int, source_id: str, path=None) -> str | None:
    try:
        with store.conn(path) as db:
            row = db.execute('''SELECT filing_sha256 FROM evidence_registry
              WHERE run_id=? AND version=? AND source_id=?
              ORDER BY created_at DESC LIMIT 1''', (run_id, version, source_id)).fetchone()
            return row['filing_sha256'] if row else None
    except Exception:
        return None


def source_fingerprint(company: str, as_of_date: str, data_path) -> str:
    """SHA-256 over every visible filing (id, hash, publication date)."""
    try:
        filings = finance.visible_filings(company, as_of_date, path=data_path)
    except Exception:
        filings = []
    payload = [(f['id'], f['sha256'], f['published_at']) for f in filings]
    return hashlib.sha256(_dumps(payload).encode('utf-8')).hexdigest()
