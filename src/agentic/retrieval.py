"""Hybrid, point-in-time-safe knowledge retrieval for the three memory layers.

Four stages, each with a distinct responsibility:

``A. Structured filtering``
    Pure Python/SQL: workspace, company, fiscal year, metric, accounting scope,
    approval status, applicable period and -- the safety-critical one -- the
    publication date of every source behind the knowledge relative to the
    investigation's as-of cutoff.  A language model can never widen these filters.

``B. Candidate retrieval``
    Exact structured match, keyword/alias match, then SQLite FTS5 BM25.  Chinese
    text requires the ``trigram`` tokenizer; if FTS5 is unavailable the keyword
    path still works, so retrieval degrades instead of failing.

``C. Semantic matching``
    At most **one** model call, used only when the deterministic signals are
    ambiguous.  It may answer MATCH / NOT_MATCH / UNCERTAIN about *relevance*; it
    can never approve a fact or bypass stages A, B or the approval state.

``D. Safe knowledge reuse``
    Reuse is authorised by deterministic Python: the fact must be APPROVED, not
    contested/superseded/revoked, matching company + fiscal year + metric +
    accounting scope, and published on or before the cutoff.  Everything reused
    keeps its original source references.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from . import memory, store

#: Metrics whose surface forms overlap enough to warrant an explicit guard.
_AMBIGUOUS_PAIRS = set(memory.NON_EQUIVALENT_METRICS) | {
    (b, a) for a, b in memory.NON_EQUIVALENT_METRICS}


@dataclass
class RetrievalRequest:
    query: str
    workspace_id: str = 'default'
    company: str | None = None
    fiscal_year: int | None = None
    metric: str | None = None
    accounting_scope: str | None = None
    as_of_date: str | None = None
    knowledge_status: str = 'APPROVED'
    top_k: int = 8
    include_ambiguous: bool = False
    #: Retrieval ablations. Both default to True; turning them off isolates the
    #: keyword-only path (Experiment A) without changing production behaviour.
    use_fts: bool = True
    use_semantic: bool = True
    #: Read-only research database used to re-verify that a fact's recorded source
    #: hashes still exist in the filings visible at the cutoff.
    data_path: Any = None
    path: Any = None


@dataclass
class RetrievedFact:
    fact: dict
    score: float
    reasons: list[str] = field(default_factory=list)
    #: True only when the *question* is answered by this fact, not merely because
    #: the company, fiscal year or metric filter matched.
    relevant: bool = False
    eligible: bool = False
    eligibility: str = ''

    def as_dict(self) -> dict:
        return {'fact': self.fact, 'score': round(self.score, 6),
                'reasons': self.reasons, 'relevant': self.relevant,
                'eligible': self.eligible, 'eligibility': self.eligibility}


def _tokens(text: str) -> set[str]:
    """Cheap bilingual tokenisation: words, CJK bigrams and the raw string."""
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


def _keyword_score(query_tokens: set[str], fact: dict) -> float:
    if not query_tokens:
        return 0.0
    haystack = ' '.join(str(fact.get(key) or '') for key in
                        ('statement', 'metric', 'company_name', 'bilingual_aliases',
                         'keywords'))
    doc_tokens = _tokens(haystack)
    if not doc_tokens:
        return 0.0
    overlap = query_tokens & doc_tokens
    if not overlap:
        return 0.0
    return len(overlap) / math.sqrt(len(query_tokens) * len(doc_tokens))


def _fts_scores(query: str, fact_ids: list[str], path) -> dict[str, float]:
    """BM25 scores from the trigram index; empty dict when unavailable."""
    if not memory.FTS_AVAILABLE or not fact_ids or not query.strip():
        return {}
    safe = ' '.join(t for t in query.split() if t)
    if len(safe) < 3:
        return {}
    sql = ('SELECT fact_id, bm25(memory_facts_fts) AS score FROM memory_facts_fts '
           'WHERE memory_facts_fts MATCH ? ORDER BY score LIMIT 100')
    try:
        with store.conn(path) as db:
            rows = db.execute(sql, (safe,)).fetchall()
    except Exception:
        return {}
    wanted = set(fact_ids)
    return {row['fact_id']: 1.0 / (1.0 + abs(float(row['score'])))
            for row in rows if row['fact_id'] in wanted}


# --------------------------------------------------------------------------- #
# Stage A -- structured filtering
# --------------------------------------------------------------------------- #

def stage_a_filter(request: RetrievalRequest) -> tuple[list[dict], list[str]]:
    reasons: list[str] = []
    facts = memory.list_facts(workspace_id=request.workspace_id,
                              company=request.company,
                              fiscal_year=request.fiscal_year,
                              metric=request.metric,
                              status=request.knowledge_status,
                              limit=500, path=request.path)
    reasons.append(f'status={request.knowledge_status}')
    kept = []
    for fact in facts:
        if request.accounting_scope and fact.get('accounting_scope') != request.accounting_scope:
            continue
        if request.as_of_date:
            published = fact.get('latest_source_published_at')
            if not published or published > request.as_of_date:
                # Point-in-time isolation: knowledge whose sources were not yet
                # public at the cutoff must never enter a historical investigation.
                continue
        kept.append(fact)
    reasons.append(f'pit<= {request.as_of_date or "none"}')
    reasons.append(f'{len(kept)}/{len(facts)} facts survive structured filtering')
    return kept, reasons


# --------------------------------------------------------------------------- #
# Stage B -- candidate retrieval
# --------------------------------------------------------------------------- #

def stage_b_rank(request: RetrievalRequest, facts: list[dict]) -> list[RetrievedFact]:
    """Rank candidates and record whether each one is actually *relevant*.

    Structured filters (company, fiscal year, metric) are eligibility constraints,
    not relevance evidence: a query about something else must never become
    reusable merely because it shares a company and year with a stored fact.
    """
    query = request.query or ''
    query_metric = memory.resolve_metric(query)
    query_tokens = _tokens(query)
    fts = (_fts_scores(query, [f['fact_id'] for f in facts], request.path)
           if request.use_fts else {})
    ranked: list[RetrievedFact] = []
    for fact in facts:
        reasons: list[str] = []
        # A question about one accounting concept must never return another one.
        if query_metric and fact.get('metric') and query_metric != fact.get('metric'):
            continue
        structured = 0.0
        if request.metric and fact.get('metric') == request.metric:
            structured += 2.0
            reasons.append('structured_metric_match')
        if request.company and fact.get('company') == request.company:
            structured += 1.0
            reasons.append('structured_company_match')
        if request.fiscal_year is not None and fact.get('fiscal_year') == request.fiscal_year:
            structured += 1.0
            reasons.append('structured_fiscal_year_match')

        relevant = False
        textual = 0.0
        keyword = _keyword_score(query_tokens, fact)
        if keyword > 0:
            textual += keyword
            relevant = True
            reasons.append(f'keyword_overlap={keyword:.3f}')
        if fact['fact_id'] in fts:
            textual += fts[fact['fact_id']]
            relevant = True
            reasons.append(f'fts_bm25={fts[fact["fact_id"]]:.3f}')
        if query_metric and fact.get('metric') == query_metric:
            textual += 0.5
            relevant = True
            reasons.append('query_metric_alias_match')
        score = structured + textual
        if score <= 0:
            continue
        if not relevant:
            reasons.append('structured_only_not_relevant')
        ranked.append(RetrievedFact(fact=fact, score=score, reasons=reasons,
                                    relevant=relevant))
    ranked.sort(key=lambda r: (-r.score, r.fact['fact_id']))
    return ranked


# --------------------------------------------------------------------------- #
# Stage C -- at most one semantic relevance judgement
# --------------------------------------------------------------------------- #

def stage_c_ambiguous(ranked: list[RetrievedFact]) -> bool:
    """True when the deterministic ranking cannot separate the top candidates."""
    if len(ranked) < 2:
        return False
    top, second = ranked[0].score, ranked[1].score
    if top <= 0:
        return False
    return (top - second) / top < 0.15


def stage_c_semantic(llm, request: RetrievalRequest,
                     ranked: list[RetrievedFact]) -> dict:
    """One bounded model call.  Relevance only -- never approval."""
    if llm is None:
        return {'verdict': 'UNCERTAIN', 'relevant_fact_ids': [],
                'semantic_reason': 'no model configured; deterministic ranking only',
                'llm_used': False}
    payload = {
        'query': request.query,
        'candidates': [{'fact_id': r.fact['fact_id'], 'metric': r.fact['metric'],
                        'fiscal_year': r.fact['fiscal_year'],
                        'statement': r.fact['statement'][:220]} for r in ranked[:5]],
    }
    import json
    try:
        reply = llm.json(
            'You judge RELEVANCE ONLY between a financial question and stored facts. '
            'Return JSON {"verdict":"MATCH"|"NOT_MATCH"|"UNCERTAIN",'
            '"relevant_fact_ids":[...],"semantic_reason":"..."}. You may not approve '
            'facts, invent ids, or override source, time or permission checks.',
            json.dumps(payload, ensure_ascii=False)[:6000])
    except Exception as exc:
        return {'verdict': 'UNCERTAIN', 'relevant_fact_ids': [],
                'semantic_reason': f'model unavailable: {exc}', 'llm_used': False}
    verdict = str(reply.get('verdict') or 'UNCERTAIN').upper()
    if verdict not in ('MATCH', 'NOT_MATCH', 'UNCERTAIN'):
        verdict = 'UNCERTAIN'
    allowed = {r.fact['fact_id'] for r in ranked[:5]}
    ids = [i for i in (reply.get('relevant_fact_ids') or []) if i in allowed]
    return {'verdict': verdict, 'relevant_fact_ids': ids,
            'semantic_reason': str(reply.get('semantic_reason') or '')[:400],
            'llm_used': True}


# --------------------------------------------------------------------------- #
# Stage D -- safe reuse
# --------------------------------------------------------------------------- #

def _current_source_hashes(company: str | None, as_of_date: str | None,
                           data_path) -> set[str] | None:
    """Hashes of the filings visible at the cutoff, or None when unverifiable."""
    if not data_path or not company:
        return None
    try:
        from . import finance
        filings = finance.visible_filings(company, as_of_date or '9999-12-31',
                                          path=data_path)
    except Exception:
        return None
    return {f['sha256'] for f in filings if f.get('sha256')}


def eligibility(fact: dict, request: RetrievalRequest,
                current_hashes: set[str] | None = None) -> tuple[bool, str]:
    checks: list[tuple[str, bool]] = []
    checks.append(('status_approved', fact.get('knowledge_status') == 'APPROVED'))
    checks.append(('not_superseded', not fact.get('superseded_by')))
    checks.append(('has_sources', bool(fact.get('source_ids'))))
    checks.append(('has_publication_dates',
                   bool(fact.get('source_publication_dates'))))
    if request.as_of_date:
        published = fact.get('latest_source_published_at')
        checks.append(('pit_eligible', bool(published) and published <= request.as_of_date))
    if request.company:
        checks.append(('company_match', fact.get('company') == request.company))
    if request.fiscal_year is not None:
        checks.append(('fiscal_year_match', fact.get('fiscal_year') == request.fiscal_year))
    if request.metric:
        checks.append(('metric_match', fact.get('metric') == request.metric))
    if request.accounting_scope:
        checks.append(('scope_match',
                       fact.get('accounting_scope') == request.accounting_scope))
    if current_hashes is not None:
        recorded = set(fact.get('source_file_hashes') or [])
        # The cited source must still exist among the filings visible at the
        # cutoff; a rewritten or withdrawn filing invalidates the fact.
        checks.append(('source_hash_current', bool(recorded) and recorded <= current_hashes))
    failed = [name for name, ok in checks if not ok]
    if failed:
        return False, 'not eligible: ' + ', '.join(failed)
    return True, 'eligible: approved, source-bound and point-in-time safe'


def retrieve(request: RetrievalRequest, *, llm=None,
             record: bool = True, data_path=None) -> dict:
    """Run stages A-D and return a fully explained retrieval result.

    Three result sets are reported separately and must not be conflated:

    ``candidates``          what structured/keyword/FTS retrieval surfaced
    ``relevant_candidates`` the subset whose *question* is actually answered
    ``reusable``            the subset a human approved and whose sources are
                            still current, point-in-time safe and on-topic
    """
    facts, filter_reasons = stage_a_filter(request)
    ranked = stage_b_rank(request, facts)

    semantic = {'verdict': 'NOT_REQUIRED', 'relevant_fact_ids': [],
                'semantic_reason': 'deterministic ranking is decisive', 'llm_used': False}
    if request.use_semantic and ranked and stage_c_ambiguous(ranked):
        semantic = stage_c_semantic(llm, request, ranked)
        if semantic['verdict'] == 'NOT_MATCH':
            ranked = []
        elif semantic['verdict'] == 'MATCH':
            matched = set(semantic['relevant_fact_ids'])
            for item in ranked:
                if item.fact['fact_id'] in matched:
                    item.relevant = True
                    item.reasons.append('semantic_match')

    # Relevance gate: structured-only matches are never promoted.
    relevant = [item for item in ranked if item.relevant]
    if semantic['verdict'] == 'UNCERTAIN':
        # "Semantically uncertain" must not be treated as approval to reuse.
        reuse_pool: list[RetrievedFact] = []
    else:
        reuse_pool = relevant

    source_hashes = _current_source_hashes(request.company, request.as_of_date,
                                           data_path or request.data_path)
    top = relevant[:max(1, int(request.top_k))]
    for item in top:
        item.eligible, item.eligibility = eligibility(item.fact, request, source_hashes)

    published = [item for item in top if item.eligible and item in reuse_pool]
    result = {
        'query': request.query,
        'workspace_id': request.workspace_id,
        'as_of_date': request.as_of_date,
        'structured_filter': filter_reasons,
        'fts': {'available': memory.FTS_AVAILABLE, 'tokenizer': memory.FTS_TOKENIZER},
        'semantic': semantic,
        'candidates': [item.as_dict() for item in top],
        'relevant_candidates': [item.as_dict() for item in top if item.relevant],
        'reusable': [item.fact['fact_id'] for item in published],
        'eligible_candidates': [item.as_dict() for item in published],
        'rejected_for_reuse': [
            {'fact_id': item.fact['fact_id'], 'eligibility': item.eligibility}
            for item in top if not item.eligible],
        'source_hash_verified': source_hashes is not None,
        'notes': [
            'Structured filters are applied in Python before any model involvement.',
            'Company/year/metric agreement is an eligibility constraint, not relevance.',
            'A semantic MATCH only ranks relevance; it never approves a fact.',
            'An UNCERTAIN semantic verdict never authorises automatic reuse.',
        ],
    }
    if record:
        memory.log_reuse(
            workspace_id=request.workspace_id, run_id=getattr(request, 'run_id', None),
            query=request.query, memory_type='FACT',
            retrieved_ids=[r.fact['fact_id'] for r in relevant],
            selection_reason='; '.join(filter_reasons) + ' | ' + str(semantic.get('semantic_reason')),
            applied_strategy='hybrid retrieval (structured -> keyword/FTS -> optional semantic)',
            reused_fact_ids=result['reusable'], llm_used=bool(semantic.get('llm_used')),
            eligibility='; '.join(f"{r.fact['fact_id']}: {r.eligibility}" for r in top),
            path=request.path)
    return result


# --------------------------------------------------------------------------- #
# Procedural / episodic retrieval used by the Planner
# --------------------------------------------------------------------------- #

def scenarios_for_candidates(candidates: list[dict]) -> list[str]:
    scenarios: set[str] = set()
    for candidate in candidates:
        if candidate.get('candidate_type') == 'VERSION_DIFFERENCE':
            scenarios.add('cross_report_difference')
        rule = candidate.get('rule')
        if rule == 'revenue_cashflow':
            scenarios.add('cash_conversion')
        if rule in ('receivables_revenue', 'inventory_revenue'):
            scenarios.add('working_capital')
    return sorted(scenarios)


def procedures_for_investigation(*, workspace_id: str, candidates: list[dict],
                                 path=None, approved_only: bool = True) -> dict:
    scenarios = scenarios_for_candidates(candidates)
    rows = memory.procedures_for(scenarios, workspace_id=workspace_id,
                                 approved_only=approved_only, path=path)
    return {'scenarios': scenarios, 'procedures': rows,
            'recommended_tool_order': _merge_tool_order(rows),
            'source': 'procedural memory (approved)' if approved_only else
                      'procedural memory (all statuses)'}


def _merge_tool_order(procedures: list[dict]) -> list[str]:
    order: list[str] = []
    for procedure in procedures:
        for tool in procedure.get('recommended_tools') or []:
            if tool not in order:
                order.append(tool)
    return order


def episodes_for_investigation(*, workspace_id: str, company: str | None = None,
                               path=None, limit: int = 5) -> list[dict]:
    """Approved experience only; candidate episodes are advisory for humans."""
    return memory.list_episodes(workspace_id=workspace_id, company=company,
                                status='APPROVED', limit=limit, path=path)
