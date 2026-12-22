"""Independent verifier: re-derives every claim from primary data.

The verifier deliberately ignores the Investigator's narrative.  It reopens the
read-only source database, recalculates the numbers in Python, re-matches each
cited value against the indexed original page, looks for contrary evidence with
its own private tool trace, and only then assigns a status.

Numeric support and explanatory support are separate dimensions:

``numeric_status``
    Is the arithmetic difference real and source-linked?

``causal_status``
    Is the *reason* for the difference established by an authoritative filing?
    ``PARTIALLY_VERIFIED_DRIVER`` (a named statement line item is verified) is
    strictly weaker than ``VERIFIED_CAUSAL`` (the disclosed adjustment
    reconciles the difference exactly).

``explanation_status`` keeps the historical vocabulary used by stored reports and
the Wiki: it stays ``INSUFFICIENT`` unless the business cause itself is proven.
"""
from __future__ import annotations

from typing import Any

from . import evidence, finance, reconciliation
from .schemas import EvidenceRecord

UNIT_DIVISOR = reconciliation.UNIT_DIVISOR


def _literal_matches(raw_value, text: str) -> bool:
    if raw_value is None:
        return False
    try:
        literal = str(int(raw_value)) if float(raw_value).is_integer() else str(raw_value)
    except (TypeError, ValueError, OverflowError):
        return False
    compact = text.replace(',', '').replace(' ', '').replace('\n', '').replace('\u3000', '')
    if literal in compact:
        return True
    if float(raw_value) < 0:
        magnitude = literal.lstrip('-')
        if f'({magnitude})' in compact or f'（{magnitude}）' in compact:
            return True
    return False


def _source_match(fact: dict, text: str) -> dict:
    """Match the original disclosed value and verify its unit conversion.

    Matching the standardised amount alone is not enough: the verifier must
    find the originally disclosed amount in the PDF and independently confirm
    the disclosed unit converts to the standardised unit with an explicit
    factor.  Unsupported/unknown/conflicting units are UNVERIFIED.
    """
    unit_check = evidence.verify_unit_conversion(fact)
    literal = bool(text is not None and
                   _literal_matches(fact.get('reported_value'), text))
    if not unit_check['verified']:
        status = 'UNVERIFIED'
    elif not literal:
        status = 'LINKED_LITERAL_MISMATCH'
    else:
        status = 'LINKED_LITERAL_MATCH'
    return {
        'status': status,
        'matched': status == 'LINKED_LITERAL_MATCH',
        'literal_verified': literal,
        'unit_verified': unit_check['verified'],
        'unit_reason': unit_check['reason'],
        'unit_check': unit_check,
    }


def _evidence_entry(fact: dict, chunk: dict | None, matched: bool,
                    filing_sha: str | None = None,
                    accounting_basis: str = 'as-reported',
                    match: dict | None = None) -> dict:
    match = match or {}
    unit_check = match.get('unit_check') or {}
    return {
        'machine_raw_value_literal_match': matched,
        'machine_reported_value_literal_match': bool(
            match.get('literal_verified',
                      _literal_matches(fact.get('reported_value'), (chunk or {}).get('text') or ''))),
        'unit_conversion_verified': bool(unit_check.get('verified', False)),
        'unit_verification_status': unit_check.get('status', 'UNVERIFIED'),
        'unit_conversion_reason': unit_check.get('reason') or '',
        # Original disclosure and standardised view are kept separately.
        'reported_value': fact.get('reported_value'),
        'reported_unit': fact.get('reported_unit'),
        'normalized_value': fact.get('raw_value'),
        'normalized_unit': fact.get('unit'),
        'unit_scale_to_cny_thousand': fact.get('unit_scale_to_cny_thousand'),
        'source_id': fact.get('source_id'),
        'filing_id': fact.get('filing_id'),
        'filing_sha256': filing_sha,
        'page': (chunk or {}).get('page'),
        'published_at': (chunk or {}).get('published_at') or fact.get('published_at'),
        'fact_year': fact.get('year'),
        'metric': fact.get('metric'),
        'raw_value': fact.get('raw_value'),
        'unit': fact.get('unit'),
        'value_cny': fact.get('value'),
        'scope': fact.get('scope'),
        # 'as-reported' for the filing that first disclosed the period;
        # 'restated-comparative' only when a later filing explicitly re-presents it.
        'accounting_basis': accounting_basis,
        'excerpt': ((chunk or {}).get('text') or '')[:450],
    }


def _register_claim_evidence(*, run_id: str, version: int, workspace_id: str,
                             company: str, as_of: str, claim_id: str,
                             hypothesis_id: str | None, facts: list[dict],
                             data_path) -> None:
    """Persist each cited fact into the runtime Evidence Registry.

    ``data_path`` is the read-only research database that resolves the original
    chunk; the registry itself always lives in the runtime database.
    """
    for fact in facts:
        chunk = finance.source_evidence(fact.get('source_id'), company, as_of, data_path) \
            if fact.get('source_id') else None
        match = _source_match(fact, chunk['text']) if chunk else {
            'status': 'UNLINKED', 'matched': False}
        status = match['status']
        filing = _filing(fact.get('filing_id'), data_path)
        evidence.register_fact_evidence(
            run_id=run_id, version=version, workspace_id=workspace_id,
            company=company, fact=fact, evidence=chunk, filing=filing,
            verification_status=status,
            linked_hypotheses=[hypothesis_id] if hypothesis_id else [],
            linked_claims=[claim_id])


def _filing(filing_id, path) -> dict | None:
    if not filing_id:
        return None
    try:
        with finance.dbconn(path) as db:
            row = db.execute('SELECT * FROM filings WHERE id=?', (filing_id,)).fetchone()
            return dict(row) if row else None
    except Exception:
        return None


def _base_outcome(candidate: dict) -> dict:
    return {
        'claim_id': candidate['claim_id'],
        'hypothesis_id': candidate.get('hypothesis_id'),
        'rule': candidate.get('rule'),
        'title': candidate.get('title'),
        'candidate_type': candidate.get('candidate_type'),
        'scope': candidate.get('scope', 'consolidated'),
        'financial_value_status': 'EXTRACTED_NOT_MANUALLY_VERIFIED',
    }


def _rule_alert(candidate: dict, company: str, year: int, as_of: str, path) -> dict:
    """Recalculate a screening rule from the raw database, not from the plan."""
    threshold = candidate.get('threshold', 0.2)
    fresh = finance.screen(company, year, as_of, threshold, path)
    rule = next((r for r in fresh['rules'] if r['rule'] == candidate.get('rule')), None)
    sources, counter, missing = [], [], []
    numeric = 'INSUFFICIENT'
    if not rule or rule['gap'] is None:
        missing.append('Required comparison-year financial facts missing')
    elif rule['gap'] <= threshold:
        numeric = 'CONTRADICTED'
        counter.append('Independent recomputation no longer meets the original threshold')
    else:
        numeric = 'SUPPORTED'
    facts = []
    for fact in (rule or {}).get('inputs', []):
        if not fact:
            missing.append('Missing required original source')
            continue
        facts.append(fact)
        chunk = finance.source_evidence(fact['source_id'], company, as_of, path)
        if not chunk:
            missing.append('Unresolvable or future source ' + str(fact['source_id']))
            continue
        match = _source_match(fact, chunk['text'])
        if not match['unit_verified']:
            missing.append('Unit conversion not verified for source '
                           + str(fact['source_id']) + ': ' + match['unit_reason'])
        elif not match['literal_verified']:
            missing.append('Original disclosed literal not found in linked source chunk: '
                           + str(fact['source_id']))
        sources.append(_evidence_entry(
            fact, chunk, match['matched'],
            filing_sha=(_filing(fact.get('filing_id'), path) or {}).get('sha256'),
            match=match))
    if missing and numeric == 'SUPPORTED':
        numeric = 'INSUFFICIENT'
    return {
        'numeric_status': numeric,
        'causal_status': 'INSUFFICIENT',
        'explanation_status': 'INSUFFICIENT',
        'calculation': {
            'formula': (rule or {}).get('formula') or candidate.get('formula'),
            'growth': (rule or {}).get('growth', {}),
            'difference': (rule or {}).get('gap'),
            'threshold': threshold,
            'recomputed_independently': True,
        },
        'supporting_evidence': sources,
        'counter_evidence': counter,
        'missing_evidence': missing,
        'facts_used': facts,
        'finding': ('Numeric screening difference independently verified; no fraud or '
                    'causal conclusion.' if numeric == 'SUPPORTED'
                    else 'No independently verifiable affirmative finding.'),
    }


def _version_difference(candidate: dict, company: str, year: int, as_of: str,
                        path) -> dict:
    """Investigate a cross-report difference using the restatement engine."""
    metric = candidate['metric']
    financial_year = candidate['financial_year']
    investigation = reconciliation.investigate_restatement(
        company, metric, financial_year, as_of, path)
    comparison = finance.compare_versions(company, metric, financial_year, as_of, path)
    sources, missing, facts = [], [], []
    sources_verified = True
    # A later filing only carries a restated comparative when the restatement engine
    # actually matched an authoritative disclosure for this difference.
    restatement_confirmed = investigation.get('status') == 'EXPLAINED_DIFFERENCE'
    for fact in comparison['versions']:
        facts.append(fact)
        chunk = finance.source_evidence(fact['source_id'], company, as_of, path)
        sha = (_filing(fact['filing_id'], path) or {}).get('sha256')
        if not chunk:
            missing.append('Unresolvable or future original page')
            sources_verified = False
            continue
        match = _source_match(fact, chunk['text'])
        if not match['unit_verified']:
            missing.append('Unit conversion not verified for source '
                           + str(fact['source_id']) + ': ' + match['unit_reason'])
            sources_verified = False
        elif not match['literal_verified']:
            missing.append('Original disclosed literal not found in linked source chunk: '
                           + str(fact['source_id']))
            sources_verified = False
        # The earliest published version is the original disclosure; a later one is
        # a restated comparative only when the disclosure says so.
        published = [f.get('published_at') or '' for f in comparison['versions']
                     if f.get('published_at')]
        is_later = bool(published) and fact.get('published_at') == max(published)
        basis = ('restated-comparative'
                 if (is_later and restatement_confirmed) else 'as-reported')
        sources.append(_evidence_entry(fact, chunk, match['matched'], filing_sha=sha,
                                       accounting_basis=basis, match=match))

    differences = investigation.get('differences') or []
    explanation = next((d for d in differences if d.get('explanation')), None)
    if explanation:
        note = explanation['explanation']
        later = explanation['later_filing']
        unit = later.get('unit') or 'CNY_thousand'
        factor = reconciliation.UNIT_DIVISOR.get(unit, 0.0)
        adjustment_units = note.get('adjustment_in_disclosure_unit') or 0.0
        scale_to_thousand = evidence.unit_conversion_factor(unit, 'CNY_thousand')
        sources.append({
            'machine_raw_value_literal_match': bool(note.get('matched_literal')),
            'machine_reported_value_literal_match': bool(note.get('matched_literal')),
            'unit_conversion_verified': bool(scale_to_thousand),
            'unit_verification_status': ('VERIFIED' if scale_to_thousand else 'UNVERIFIED'),
            'unit_conversion_reason': ('' if scale_to_thousand
                                       else f'Unsupported later-filing unit: {unit}'),
            'reported_value': adjustment_units,
            'reported_unit': unit,
            'normalized_value': adjustment_units,
            'normalized_unit': unit,
            'unit_scale_to_cny_thousand': scale_to_thousand,
            'source_id': note['source_id'],
            'filing_id': note['filing_id'],
            'filing_sha256': (_filing(note['filing_id'], path) or {}).get('sha256'),
            'page': note['page'],
            'published_at': note['published_at'],
            'fact_year': financial_year,
            'metric': metric,
            'raw_value': adjustment_units,
            'unit': unit,
            'value_cny': finance.round_num(adjustment_units * factor) if factor else None,
            'scope': 'consolidated',
            'accounting_basis': 'restated-comparative',
            'excerpt': note['excerpt'][:450],
            'evidence_role': 'RESTATEMENT_DISCLOSURE',
        })

    status = investigation.get('status', 'INSUFFICIENT')
    if status == 'EXPLAINED_DIFFERENCE':
        causal = 'VERIFIED_CAUSAL'
        explanation_status = 'EXPLAINED_DIFFERENCE'
        finding = ('The numeric difference is reconciled by an authoritative '
                   'disclosure note; the adjustment matches to the unit of the filing.')
        counter = ['A disclosed re-presentation or reclassification is a lawful '
                   'reporting change; it is not evidence of an accounting error.']
        missing = [m for m in missing if 'original page' not in m]
    elif status == 'UNRESOLVED_DISCLOSURE_CONFLICT':
        causal = 'MANAGEMENT_DISCLOSED_UNVERIFIED'
        explanation_status = 'INSUFFICIENT'
        finding = ('The later filing contains re-presentation language, but no '
                   'disclosed adjustment reconciles the observed difference.')
        counter = ['Do not treat the difference as an error; the disclosure gap is '
                   'the finding.']
    else:
        causal = 'INSUFFICIENT'
        explanation_status = 'INSUFFICIENT'
        finding = 'No authoritative explanation for the cross-report difference was found.'
        counter = ['Discrepancy may reflect lawful restatement, definition, unit or '
                   'scope; original disclosures remain the authority.']

    return {
        'numeric_status': ('SUPPORTED' if sources_verified and
                           (abs(candidate.get('difference') or 0) > 0 or differences)
                           else 'INSUFFICIENT'),
        'causal_status': causal,
        'explanation_status': explanation_status,
        'calculation': {
            'formula': candidate.get('formula'),
            'comparisons': (comparison.get('comparisons') or [])[:6],
            'difference_cny': (differences[0]['difference_cny'] if differences else None),
            'disclosed_adjustment_cny': (explanation['arithmetic']['disclosed_adjustment_cny']
                                         if explanation and explanation.get('arithmetic') else None),
            'reconciliation_residual_cny': (explanation['arithmetic']['residual_cny']
                                            if explanation and explanation.get('arithmetic') else None),
            'recomputed_independently': True,
        },
        'supporting_evidence': sources,
        'counter_evidence': counter,
        'missing_evidence': missing,
        'facts_used': facts,
        'restatement': investigation,
        'finding': finding,
    }


def verify_candidate(candidate: dict, company: str, year: int, as_of: str, path,
                     *, run_id: str = '', version: int = 1,
                     workspace_id: str = 'default', round_no: int = 1,
                     contrary_evidence: list[dict] | None = None,
                     source_current: bool = True,
                     authorize: bool = True) -> dict:
    """Re-derive one claim and return a structured, gate-audited outcome."""
    outcome = _base_outcome(candidate)
    if candidate.get('candidate_type') == 'VERSION_DIFFERENCE':
        result = _version_difference(candidate, company, year, as_of, path)
    else:
        result = _rule_alert(candidate, company, year, as_of, path)

    # Cash-conversion claims additionally get a verified driver decomposition.
    causal_analysis = None
    if candidate.get('rule') == 'revenue_cashflow' or candidate.get('kind') == 'CASH_CONVERSION':
        causal_analysis = reconciliation.cash_conversion_analysis(company, year, as_of, path)
        if causal_analysis.get('causal_status') == 'PARTIALLY_VERIFIED_DRIVER':
            result['causal_status'] = 'PARTIALLY_VERIFIED_DRIVER'
            # The business cause is still unproven, so the legacy explanation
            # status intentionally stays INSUFFICIENT.
            if result['explanation_status'] == 'INSUFFICIENT':
                result['missing_evidence'] = list(result['missing_evidence']) + [
                    'Independent primary-source explanation of the business cause, '
                    'including management disclosures and accounting basis']

    counter = list(result['counter_evidence'])
    for item in (contrary_evidence or []):
        counter.append(
            f"Retrieved counter-evidence candidate: {item.get('source_id')} "
            f"(PDF p.{item.get('page')}): {str(item.get('excerpt', ''))[:160]}")
    result['counter_evidence'] = counter

    numeric = result['numeric_status']
    if numeric == 'SUPPORTED' and result['causal_status'] == 'VERIFIED_CAUSAL':
        aggregate = 'EXPLAINED_DIFFERENCE'
    elif result['causal_status'] == 'MANAGEMENT_DISCLOSED_UNVERIFIED':
        aggregate = 'UNRESOLVED_DISCLOSURE_CONFLICT'
    else:
        aggregate = numeric

    claim = {
        **outcome,
        'verification_status': aggregate,
        'numeric_status': numeric,
        'causal_status': result['causal_status'],
        'explanation_status': result['explanation_status'],
        'finding': result['finding'],
        'calculation': result['calculation'],
        'supporting_evidence': result['supporting_evidence'],
        'counter_evidence': result['counter_evidence'],
        'missing_evidence': result['missing_evidence'],
        'causal_analysis': causal_analysis,
        'restatement': result.get('restatement'),
    }

    if run_id:
        _register_claim_evidence(
            run_id=run_id, version=version, workspace_id=workspace_id,
            company=company, as_of=as_of, claim_id=candidate['claim_id'],
            hypothesis_id=candidate.get('hypothesis_id'),
            facts=result.get('facts_used') or [], data_path=path)

    if authorize and run_id:
        gate = evidence.authorize_claim(
            run_id=run_id, version=version, workspace_id=workspace_id,
            claim=claim, company=company, as_of_date=as_of, data_path=path,
            round_no=round_no,
            contrary_considered=bool(counter),
            recalculated=bool(claim['calculation'].get('recomputed_independently')),
            source_current=source_current)
        claim['gate_decisions'] = [gate.model_dump()]
        if gate.decision == 'STOP':
            claim['verification_status'] = 'INSUFFICIENT'
            claim['missing_evidence'] = list(claim['missing_evidence']) + [
                'Claim-verification gate blocked promotion: ' + ', '.join(gate.failed_checks)]
    return claim
