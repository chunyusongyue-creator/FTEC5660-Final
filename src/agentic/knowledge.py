"""Single trusted-knowledge entry point: Verified Wiki only.

Before this module existed the workflow had two independent reuse paths: the
legacy claim cache in ``wiki_entries`` and the newer ``memory_facts`` rows.  Both
were "approved", but they were consulted separately and could disagree.

This facade is now the **only** way trusted knowledge is read.  It merges:

* claim-level exact-source cache (``wiki_entries``, requires a human APPROVE event
  and an unchanged filing fingerprint), and
* fact-level approved knowledge (``memory_facts`` with ``knowledge_status``
  ``APPROVED``, point-in-time and source-hash verified),

into one normalised answer with a single provenance label.  Nothing here can
return an unapproved row: ``VERIFIED_PENDING_APPROVAL`` and ``CANDIDATE`` are
excluded by construction, because a human approval event is required by
:func:`store.wiki_lookup` and ``retrieval.retrieve`` filters on ``APPROVED``.

Trusted knowledge answers *what is true and reusable*.  It never suggests what to
investigate — that is :mod:`hint_rag`'s job, and the two are never merged.
"""
from __future__ import annotations

from typing import Any

from . import memory, retrieval, store

TRUSTED_LABEL = 'Verified in Wiki'
UNTRUSTED_LABEL = 'Unverified RAG Hint — Reference Only'
RUN_VERIFIED_LABEL = 'Independently Verified in This Run'
HUMAN_REVIEW_LABEL = 'Requires Human Review'

#: A candidate is fully covered when a human-approved claim exists for the exact
#: same claim against an identical filing fingerprint.
COVERAGE_FULL = 'FULL'
COVERAGE_PARTIAL = 'PARTIAL'
COVERAGE_NONE = 'NONE'


def _fact_summary(fact: dict) -> dict:
    """Only the fields a trusted answer may expose."""
    return {
        'fact_id': fact.get('fact_id'),
        'company': fact.get('company'),
        'fiscal_year': fact.get('fiscal_year'),
        'metric': fact.get('metric'),
        'accounting_scope': fact.get('accounting_scope'),
        'accounting_basis': fact.get('accounting_basis'),
        'statement': fact.get('statement'),
        'numeric_value_cny': fact.get('numeric_value_cny'),
        'source_ids': fact.get('source_ids') or [],
        'source_file_hashes': fact.get('source_file_hashes') or [],
        'source_pages': fact.get('source_pages') or [],
        'source_publication_dates': fact.get('source_publication_dates') or [],
        'approved_by': fact.get('approved_by'),
        'approved_at': fact.get('approved_at'),
        'verified_at': fact.get('verified_at'),
        'knowledge_status': fact.get('knowledge_status'),
        'run_id': fact.get('run_id'),
        'claim_id': fact.get('claim_id'),
    }


def _wiki_claim_summary(entry: dict) -> dict:
    snapshot = entry.get('snapshot') or {}
    return {
        'wiki_id': entry.get('wiki_id'),
        'claim_id': entry.get('source_claim'),
        'source_run': entry.get('source_run'),
        'source_version': entry.get('source_version'),
        'approved_at': entry.get('approved_at'),
        'valid_as_of': entry.get('valid_as_of'),
        'signature': entry.get('signature'),
        'verification_status': snapshot.get('verification_status'),
        'causal_status': snapshot.get('causal_status'),
        'title': snapshot.get('title'),
        'evidence_count': len(snapshot.get('supporting_evidence') or []),
        # The approved claim itself, so a full-coverage hit can be reported
        # verbatim with its original evidence references.
        'snapshot': snapshot,
    }


def search_trusted_knowledge(*, workspace_id: str, company: str, year: int,
                             as_of_date: str, candidates: list[dict],
                             data_path, reuse_wiki: bool = True,
                             challenge: str = '', path=None) -> dict:
    """Look up human-approved knowledge for every candidate.

    Returns one structure with a per-candidate coverage decision plus the
    aggregate ids.  It never raises for a single failing lookup: a retrieval
    error degrades to ``COVERAGE_NONE`` and is reported.
    """
    results: dict[str, dict] = {}
    reused_claim_ids: list[str] = []
    reused_fact_ids: list[str] = []
    errors: list[dict] = []

    for candidate in candidates:
        claim_id = candidate['claim_id']
        entry: dict[str, Any] = {
            'claim_id': claim_id,
            'metric': candidate.get('metric') or candidate.get('rule'),
            'fiscal_year': candidate.get('financial_year') or year,
            'coverage': COVERAGE_NONE,
            'provenance': TRUSTED_LABEL,
            'wiki_claim': None,
            'facts': [],
            'fact_ids': [],
            'reuse_eligibility': [],
        }

        if reuse_wiki and not challenge:
            try:
                hit = store.wiki_lookup(candidate.get('wiki_signature') or '',
                                        as_of_date, workspace_id, path)
            except Exception as exc:  # pragma: no cover - defensive
                hit = None
                errors.append({'claim_id': claim_id, 'stage': 'wiki_claim',
                               'error': str(exc)[:200]})
            if hit:
                entry['wiki_claim'] = _wiki_claim_summary(hit)
                entry['coverage'] = COVERAGE_FULL
                entry['reuse_reason'] = (
                    'Human-approved claim with an identical visible filing-set '
                    'fingerprint at this cutoff')
                reused_claim_ids.append(claim_id)

        try:
            found = retrieval.retrieve(
                retrieval.RetrievalRequest(
                    query=_trusted_query(candidate), workspace_id=workspace_id,
                    company=company, as_of_date=as_of_date,
                    metric=candidate.get('metric'), top_k=6, use_semantic=False),
                record=False, data_path=data_path)
        except Exception as exc:  # pragma: no cover - defensive
            found = {'reusable': [], 'eligible_candidates': [], 'semantic': {}}
            errors.append({'claim_id': claim_id, 'stage': 'trusted_facts',
                           'error': str(exc)[:200]})
        entry['facts'] = [_fact_summary(c['fact'])
                          for c in (found.get('eligible_candidates') or [])]
        entry['fact_ids'] = list(found.get('reusable') or [])
        entry['reuse_eligibility'] = [
            {'fact_id': c['fact']['fact_id'], 'eligibility': c['eligibility']}
            for c in (found.get('eligible_candidates') or [])]
        entry['retrieval_trace'] = {
            'rejected_for_reuse': found.get('rejected_for_reuse') or [],
            'source_hash_verified': found.get('source_hash_verified'),
        }
        if entry['coverage'] != COVERAGE_FULL and entry['fact_ids']:
            entry['coverage'] = COVERAGE_PARTIAL
            entry['reuse_reason'] = (
                'Approved source-bound facts answer part of this question; the '
                'remaining investigation still runs')
        reused_fact_ids.extend(entry['fact_ids'])
        results[claim_id] = entry

    return {
        'origin': TRUSTED_LABEL,
        'trust_level': 'APPROVED',
        'workspace_id': workspace_id,
        'as_of_date': as_of_date,
        'candidates': results,
        'reused_claim_ids': sorted(set(reused_claim_ids)),
        'reused_fact_ids': sorted(set(reused_fact_ids)),
        'fully_covered_claim_ids': [cid for cid, e in results.items()
                                    if e['coverage'] == COVERAGE_FULL],
        'partially_covered_claim_ids': [cid for cid, e in results.items()
                                        if e['coverage'] == COVERAGE_PARTIAL],
        'uncovered_claim_ids': [cid for cid, e in results.items()
                                if e['coverage'] == COVERAGE_NONE],
        'errors': errors,
        'rules': [
            'Only human-approved knowledge is returned.',
            'A fact-level answer covers the number, not the business cause.',
            'Partial coverage never skips the whole-company analysis.',
        ],
    }


def _trusted_query(candidate: dict) -> str:
    """Readable question used to match approved facts (no model involvement)."""
    from . import finance
    if candidate.get('candidate_type') == 'VERSION_DIFFERENCE':
        metric = candidate.get('metric') or ''
        return (f'{finance.LABELS.get(metric, metric)} '
                f'{candidate.get("financial_year")} 重列 restated comparative')
    rule = candidate.get('rule') or ''
    return {
        'revenue_cashflow': '营业收入 经营现金流 operating cash flow 背离',
        'receivables_revenue': '应收账款 增长 营业收入 receivables',
        'inventory_revenue': '存货 增长 营业收入 inventory',
    }.get(rule, str(candidate.get('title') or rule))


def claim_provenance_label(claim: dict) -> str:
    """One of the four report labels, decided deterministically.

    ``Unverified Investigation Hint`` is never returned for a claim: hints are not
    claims, and treating them as findings is exactly what this design forbids.
    """
    if claim.get('reused_from_wiki') or claim.get('verified_in_wiki'):
        return TRUSTED_LABEL
    if claim.get('reused_fact_ids'):
        # Approved facts answered part of it, but the claim itself was re-verified
        # in this run.
        return RUN_VERIFIED_LABEL
    if claim.get('verification_status') in ('SUPPORTED', 'EXPLAINED_DIFFERENCE'):
        return RUN_VERIFIED_LABEL
    return HUMAN_REVIEW_LABEL


def approved_fact_index(*, workspace_id: str, company: str, as_of_date: str,
                        path=None) -> list[dict]:
    """All approved facts for one company, point-in-time filtered."""
    rows = memory.list_facts(workspace_id=workspace_id, company=company,
                             status='APPROVED', limit=500, path=path)
    out = []
    for fact in rows:
        published = fact.get('latest_source_published_at')
        if published and published > as_of_date:
            continue
        out.append(_fact_summary(fact))
    return out
