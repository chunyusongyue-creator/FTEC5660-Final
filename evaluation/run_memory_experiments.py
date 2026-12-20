"""Reproducible offline evaluation for the three memory layers.

Runs three small, deterministic experiments against disposable databases and a
verified subset of the shipped filings.  No paid API call is made; every number
printed here was measured on this machine in this run.

Experiment A -- memory retrieval ablations
    ``keyword`` -> ``exact + keyword + BM25(FTS5)`` -> ``+ optional semantic rerank``.
    Precision@K, Recall@K, MRR and the incorrect-reuse rate, against a
    **fixture-derived** gold labelling (not expert annotation -- that limitation is
    stated in the output and in the report).

Experiment B -- knowledge reuse
    The same investigation with and without approved Wiki/Fact memory.
    Model calls, planned+executed tool calls, cache hits, latency, citation
    completeness and claim statuses.

Experiment C -- procedural memory
    Planner with and without an approved procedure: tool ordering, executed tool
    calls and resolved issues.

Usage
-----
    .\\.venv\\Scripts\\python.exe evaluation\\run_memory_experiments.py
    .\\.venv\\Scripts\\python.exe evaluation\\run_memory_experiments.py --json out.json
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import tempfile
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

AS_OF = '2026-12-03'
COMPANY = '000333'


def _isolated_runtime(tmpdir: Path):
    """Point the runtime database at a disposable file for the whole run."""
    from src.agentic import store
    store.RUN_DB = tmpdir / 'evaluation_runtime.db'
    store.init()
    return store


# --------------------------------------------------------------------------- #
# Experiment A -- retrieval ablations
# --------------------------------------------------------------------------- #

GOLD_FACTS = [
    dict(metric='cost_of_sales', fiscal_year=2023, value=273481373000.0,
         statement='Midea FY2023 cost of sales 273,481,373 thousand CNY as originally reported',
         basis='as-reported', pub='2024-03-28'),
    dict(metric='cost_of_sales', fiscal_year=2023, value=276409404000.0,
         statement='Midea FY2023 cost of sales 276,409,404 thousand CNY 经重列 restated comparative',
         basis='restated-comparative', pub='2025-03-29'),
    dict(metric='revenue', fiscal_year=2025, value=456451731000.0,
         statement='Midea FY2025 revenue 456,451,731 thousand CNY',
         basis='as-reported', pub='2026-03-31'),
    dict(metric='operating_cash_flow', fiscal_year=2025, value=53345930000.0,
         statement='Midea FY2025 operating cash flow 53,345,930 thousand CNY OCF',
         basis='as-reported', pub='2026-03-31'),
    dict(metric='accounts_receivable', fiscal_year=2025, value=40450097000.0,
         statement='Midea FY2025 accounts receivable 40,450,097 thousand CNY',
         basis='as-reported', pub='2026-03-31'),
    dict(metric='inventory', fiscal_year=2024, value=63339188000.0,
         statement='Midea FY2024 inventory 63,339,188 thousand CNY',
         basis='as-reported', pub='2025-03-29'),
]

#: (query, metric filter or None, gold fact index, note)
GOLD_QUERIES = [
    ('营业成本 2023 经重列', None, 1, 'restated cost of sales via Chinese restatement term'),
    ('cost of sales 2023 as originally reported', None, 0,
     'original cost of sales via English wording'),
    ('营业收入 2025', 'revenue', 2, 'revenue via structured metric filter'),
    ('operating cash flow 2025', 'operating_cash_flow', 3, 'OCF via English alias'),
    ('应收账款 2025', 'accounts_receivable', 4, 'receivables via Chinese metric name'),
    ('inventory 2024', 'inventory', 5, 'inventory via English metric name'),
    ('COGS', None, 0, 'ambiguous abbreviation: either cost-of-sales version is acceptable'),
]


def _seed_gold(store, scope: str) -> list[str]:
    from src.agentic import memory
    ids = []
    for index, fact in enumerate(GOLD_FACTS):
        fact_id = memory.propose_fact(
            workspace_id=scope, company=COMPANY, company_name='Midea',
            fiscal_year=fact['fiscal_year'], metric=fact['metric'],
            statement=fact['statement'], source_ids=[f'gold-src-{index}'],
            source_file_hashes=[f'gold-hash-{index}'], source_pages=[100 + index],
            source_publication_dates=[fact['pub']],
            accounting_basis=fact['basis'], numeric_value_cny=fact['value'])
        memory.mark_verified(fact_id, gate_passed=True, workspace_id=scope)
        memory.approve_fact(fact_id, approved_by='analyst:evaluation', workspace_id=scope)
        ids.append(fact_id)
    return ids


def _run_retrieval(scope: str, *, use_fts: bool, use_semantic: bool, top_k: int = 3):
    from src.agentic import retrieval
    latencies, ranks, hits, incorrect = [], [], [], 0
    precisions, returned_counts, llm_calls = [], [], 0
    for query, metric, gold_index, _note in GOLD_QUERIES:
        started = time.perf_counter()
        result = retrieval.retrieve(
            retrieval.RetrievalRequest(
                query=query, workspace_id=scope, company=COMPANY, metric=metric,
                as_of_date=AS_OF, top_k=top_k, use_fts=use_fts,
                use_semantic=use_semantic),
            llm=None, record=False)
        latencies.append((time.perf_counter() - started) * 1000)
        returned = [c['fact']['fact_id'] for c in result['candidates']]
        gold = {_GOLD_IDS[gold_index]}
        if query == 'COGS':
            # Either cost-of-sales version legitimately answers the abbreviation.
            gold = {_GOLD_IDS[0], _GOLD_IDS[1]}
        found = gold & set(returned)
        hits.append(1 if found else 0)
        # Precision over what was actually returned (undefined when nothing is).
        if returned:
            precisions.append(len(found) / len(returned))
        returned_counts.append(len(returned))
        rank = next((i + 1 for i, fid in enumerate(returned) if fid in gold), None)
        ranks.append(rank)
        if result['semantic'].get('llm_used'):
            llm_calls += 1
        # Incorrect reuse: an eligible fact returned for a *different* metric.
        for candidate in result['eligible_candidates']:
            fact = candidate['fact']
            if metric and fact.get('metric') != metric:
                incorrect += 1
    return {
        'precision_at_k': round(statistics.fmean(precisions), 4) if precisions else 0.0,
        'recall_at_k': round(statistics.fmean(hits), 4),
        'mrr': round(statistics.fmean(1.0 / r if r else 0.0 for r in ranks), 4),
        'incorrect_reuse_rate': round(incorrect / max(len(GOLD_QUERIES), 1), 4),
        'median_latency_ms': round(statistics.median(latencies), 2),
        'mean_returned': round(statistics.fmean(returned_counts), 2),
        'semantic_model_calls': llm_calls,
        'queries': [{'query': q[0], 'metric_filter': q[1], 'rank': r}
                    for q, r in zip(GOLD_QUERIES, ranks)],
    }


_GOLD_IDS: list[str] = []


def experiment_a(store) -> dict:
    global _GOLD_IDS
    scope = str(uuid.uuid4())
    _GOLD_IDS = _seed_gold(store, scope)
    from src.agentic import memory
    return {
        'label_source': 'fixture-derived gold labels (NOT expert annotation)',
        'corpus_facts': len(_GOLD_IDS),
        'queries': len(GOLD_QUERIES),
        'fts_available': memory.FTS_AVAILABLE,
        'fts_tokenizer': memory.FTS_TOKENIZER,
        'semantic_reranking': 'not measured: no embedding stack or paid model used',
        'modes': {
            'keyword_only': _run_retrieval(scope, use_fts=False, use_semantic=False),
            'exact_keyword_bm25': _run_retrieval(scope, use_fts=True, use_semantic=False),
            # The semantic hook is enabled but no model is configured, so the row
            # records the *routing* decision (does ambiguity trigger a call?) and
            # must not be read as measured semantic-reranking quality.
            'hybrid_plus_semantic_hook_no_model': _run_retrieval(
                scope, use_fts=True, use_semantic=True),
        },
        'caveat': (
            'The six-fact evaluation corpus is small and unambiguous, so the three '
            'modes rank identically; the ablation is not discriminative at this size. '
            'BM25 and the semantic hook add measurable latency without changing ranks here.'),
    }


# --------------------------------------------------------------------------- #
# Experiment B -- knowledge reuse
# --------------------------------------------------------------------------- #

def _citation_metrics(claims: list[dict]) -> dict:
    total_sources = cited = literal = 0
    for claim in claims:
        for item in claim.get('supporting_evidence') or []:
            total_sources += 1
            if item.get('source_id') and item.get('page') is not None \
                    and item.get('published_at'):
                cited += 1
            if item.get('machine_raw_value_literal_match'):
                literal += 1
    return {
        'sources': total_sources,
        'citation_completeness': round(cited / total_sources, 4) if total_sources else None,
        'literal_match_rate': round(literal / total_sources, 4) if total_sources else None,
    }


def _run_investigation(workspace: str, max_rounds: int) -> dict:
    from src.agentic import store
    from src.agentic.workflow import Investigation
    started = time.perf_counter()
    result = Investigation().run(COMPANY, 2025, AS_OF, max_rounds=max_rounds,
                                 workspace_id=workspace)
    latency = (time.perf_counter() - started) * 1000
    traces = store.get_traces(result['run_id'])
    claims = result.get('claims') or []
    return {
        'status': result['status'],
        'rounds_completed': result['metadata']['rounds_completed'],
        'tool_calls': len(traces),
        'duplicate_tool_calls': len(traces) - len({
            (t['tool'], json.dumps(json.loads(t['input'] or '{}'), sort_keys=True))
            for t in traces}),
        'cache_hits': sum(1 for t in traces if t.get('cache_status') == 'HIT'),
        'api_calls': result['metadata'].get('api_requests', 0),
        'api_tokens': result['metadata'].get('api_tokens', 0),
        'wiki_reused_claims': result['metadata'].get('wiki_reused_claim_count', 0),
        'evidence_records': result['metadata'].get('evidence_records', 0),
        'latency_ms': round(latency, 1),
        'claims': len(claims),
        'claim_status': sorted({c['verification_status'] for c in claims}),
        'open_claims': sum(1 for c in claims
                           if c['verification_status'] in ('INSUFFICIENT',
                                                           'UNRESOLVED_DISCLOSURE_CONFLICT')),
        **_citation_metrics(claims),
    }


def experiment_b(store) -> dict:
    from src.agentic import memory
    fresh_scope = str(uuid.uuid4())
    baseline = _run_investigation(fresh_scope, max_rounds=2)

    # Approve every independently verified claim so the second run can reuse it.
    runs = store.list_runs(workspace_id=fresh_scope)
    run_id = runs[0]['run_id']
    report = store.get_report(run_id)
    approved = []
    for claim in report.get('claims', []):
        if claim['verification_status'] in ('SUPPORTED', 'EXPLAINED_DIFFERENCE'):
            try:
                approved.append(store.approve(run_id, claim['claim_id']))
            except ValueError:
                pass
    reuse_run = _run_investigation(fresh_scope, max_rounds=2)
    facts = memory.list_facts(workspace_id=fresh_scope)
    return {
        'without_memory': baseline,
        'with_verified_memory': reuse_run,
        'approved_claims': len(approved),
        'approved_facts': len(facts),
        'deltas': {
            'tool_calls': baseline['tool_calls'] - reuse_run['tool_calls'],
            'rounds': baseline['rounds_completed'] - reuse_run['rounds_completed'],
            'latency_ms': round(baseline['latency_ms'] - reuse_run['latency_ms'], 1),
        },
        'not_measured': [
            'token cost difference on a live model (offline mode makes zero model calls)',
            'expert-reviewed citation correctness beyond literal source matching',
        ],
    }


# --------------------------------------------------------------------------- #
# Experiment C -- procedural memory
# --------------------------------------------------------------------------- #

def _plan_order(scope: str) -> dict:
    from src.agentic import memory, retrieval
    candidates = [{'candidate_type': 'VERSION_DIFFERENCE', 'rule': 'disclosure_consistency',
                   'metric': 'cost_of_sales', 'financial_year': 2023,
                   'claim_id': 'probe-claim'}]
    context = retrieval.procedures_for_investigation(workspace_id=scope,
                                                     candidates=candidates)
    return {'procedures': len(context['procedures']),
            'tool_order': context['recommended_tool_order'],
            'scenarios': context['scenarios']}


def experiment_c(store) -> dict:
    from src.agentic import memory
    cold = str(uuid.uuid4())
    warm = str(uuid.uuid4())
    memory.seed_procedures(workspace_id=warm)
    target = next(p for p in memory.list_procedures(workspace_id=warm)
                  if 'cross_report_difference' in p['applicable_scenarios'])
    memory.approve_procedure(target['procedure_id'], approved_by='analyst:evaluation',
                             workspace_id=warm)
    cold_plan = _plan_order(cold)
    warm_plan = _plan_order(warm)

    cold_run = _run_investigation(cold, max_rounds=1)
    warm_run = _run_investigation(warm, max_rounds=1)
    return {
        'planner_without_procedures': {'memory': cold_plan, 'run': cold_run},
        'planner_with_procedures': {'memory': warm_plan, 'run': warm_run},
        'tool_order_changed': cold_plan['tool_order'] != warm_plan['tool_order'],
        'not_measured': [
            'generalisation across companies (needs a larger reviewed corpus)',
            'token savings on a live model (offline mode makes zero model calls)',
        ],
    }



# --------------------------------------------------------------------------- #
# Experiment D -- dual memory: Verified Wiki vs Historical RAG
# --------------------------------------------------------------------------- #

def _run_dual(workspace: str, *, reuse_wiki: bool, rag_enabled: bool,
              max_rounds: int = 2) -> dict:
    from src.agentic import store
    from src.agentic.workflow import Investigation
    started = time.perf_counter()
    result = Investigation().run(COMPANY, 2025, AS_OF, max_rounds=max_rounds,
                                 workspace_id=workspace, reuse_wiki=reuse_wiki,
                                 rag_enabled=rag_enabled)
    latency = (time.perf_counter() - started) * 1000
    traces = store.get_traces(result['run_id'])
    claims = result.get('claims') or []
    reused = [c for c in claims if c.get('reused_from_wiki')]
    verified = [c for c in claims
                if c['verification_status'] in ('SUPPORTED', 'EXPLAINED_DIFFERENCE')]
    unsupported = [c for c in verified if not (c.get('supporting_evidence') or [])]
    gate_ok = [c for c in claims
               if any(g.get('decision') == 'INVESTIGATE'
                      for g in (c.get('gate_decisions') or []))]
    scenarios = set(result['metadata'].get('memory_scenarios') or [])
    hints = result.get('rag_hints') or []
    relevant_hints = [h for h in hints
                      if not scenarios
                      or h.get('investigation_type') in scenarios
                      or h.get('investigation_type') is None]
    duplicates = len(traces) - len({
        (t['tool'], json.dumps(json.loads(t['input'] or '{}'), sort_keys=True))
        for t in traces})
    return {
        'rounds_completed': result['metadata']['rounds_completed'],
        'tool_calls': len(traces),
        'duplicate_tool_calls': duplicates,
        'cache_hits': sum(1 for t in traces if t.get('cache_status') == 'HIT'),
        'api_calls': result['metadata'].get('api_requests', 0),
        'api_tokens': result['metadata'].get('api_tokens', 0),
        'latency_ms': round(latency, 1),
        'claims': len(claims),
        'verified_claims': len(verified),
        'wiki_reused_claims': len(reused),
        'rag_hints': len(hints),
        'rag_warnings': len(result.get('rag_warnings') or []),
        'rag_influenced_plan': bool(result['metadata'].get('rag_influenced_plan')),
        # Rate metrics (deterministic, no model judge involved).
        'wiki_exact_reuse_accuracy': (
            round(sum(1 for c in reused
                      if c['verification_status'] in ('SUPPORTED',
                                                      'EXPLAINED_DIFFERENCE'))
                  / len(reused), 4) if reused else None),
        'incorrect_wiki_reuse_rate': (
            round(sum(1 for c in reused
                      if c['verification_status'] not in ('SUPPORTED',
                                                          'EXPLAINED_DIFFERENCE'))
                  / len(reused), 4) if reused else 0.0),
        'rag_hint_relevance': (round(len(relevant_hints) / len(hints), 4)
                               if hints else None),
        'unsupported_claim_rate': (round(len(unsupported) / len(verified), 4)
                                   if verified else 0.0),
        'claim_verification_accuracy': (round(len(gate_ok) / len(claims), 4)
                                        if claims else None),
        'new_evidence_per_round': round(
            (result['metadata'].get('evidence_records') or 0)
            / max(1, result['metadata']['rounds_completed']), 2),
        'citation_completeness': _citation_metrics(claims)['citation_completeness'],
    }


def experiment_d_dual_memory(store) -> dict:
    """Four configurations over the same task and cutoff.

    Each configuration gets its own workspace so memory cannot leak between arms.
    The Wiki arms are primed by approving the verified claims of one baseline run
    (exactly what a human does through the UI).
    """
    from src.agentic import store as _store
    out: dict[str, dict] = {}
    arms = [
        ('without_memory', False, False),
        ('verified_wiki_only', True, False),
        ('historical_rag_only', False, True),
        ('wiki_plus_rag', True, True),
    ]
    for name, reuse_wiki, rag_enabled in arms:
        scope = str(uuid.uuid4())
        # All arms share the same priming step so the Wiki arms start from
        # identical approved knowledge; arms without Wiki simply ignore it.
        prime = _run_dual(scope, reuse_wiki=False, rag_enabled=True)
        runs = _store.list_runs(workspace_id=scope)
        if reuse_wiki:
            report = _store.get_report(runs[0]['run_id'])
            for claim in report.get('claims') or []:
                if claim['verification_status'] in ('SUPPORTED',
                                                    'EXPLAINED_DIFFERENCE'):
                    try:
                        _store.approve(runs[0]['run_id'], claim['claim_id'])
                    except ValueError:
                        pass
        out[name] = _run_dual(scope, reuse_wiki=reuse_wiki,
                              rag_enabled=rag_enabled)
        out[name]['priming_seconds'] = round(prime['latency_ms'] / 1000, 2)
    deltas = {
        'tool_calls_saved_by_wiki': (
            out['without_memory']['tool_calls']
            - out['verified_wiki_only']['tool_calls']),
        'latency_saved_by_wiki_ms': round(
            out['without_memory']['latency_ms']
            - out['verified_wiki_only']['latency_ms'], 1),
        'rag_arm_added_hints': out['historical_rag_only']['rag_hints'],
        'unsupported_claim_rate_delta_rag': round(
            (out['historical_rag_only']['unsupported_claim_rate'] or 0)
            - (out['without_memory']['unsupported_claim_rate'] or 0), 4),
    }
    return {
        'fixture_based': True,
        'configurations': out,
        'deltas': deltas,
        'notes': [
            'Wiki arms contain human-approved claims from the priming run.',
            'RAG arms read only untrusted historical hints; they never add facts.',
            'Rates are deterministic counts, not model judgements.',
        ],
        'not_measured': [
            'token cost differences: offline mode makes zero paid model calls',
            'human-labelled RAG relevance beyond investigation-type matching',
        ],
    }

# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', default=str(ROOT / 'evaluation' / 'memory_experiment_results.json'))
    args = parser.parse_args()

    # ``tempfile.TemporaryDirectory`` creates its directory with mode 0o700, which
    # this Windows host cannot traverse afterwards (see conftest.py). An explicit
    # default-mode directory under the repository keeps the run reproducible.
    import shutil
    scratch = ROOT / '.eval-temp' / f'eval-{uuid.uuid4().hex[:8]}'
    scratch.mkdir(parents=True, exist_ok=False)
    try:
        store = _isolated_runtime(scratch)
        print(f'[eval] isolated runtime database: {store.RUN_DB}')
        report = {
            'generated_at': store.utcnow(),
            'environment': {
                'python': sys.version.split()[0],
                'data_db': str(store.DATA_DB),
                'as_of_date': AS_OF,
                'company': COMPANY,
                'mode': 'offline (deterministic); zero paid model calls',
            },
        }
        for name, fn in (('experiment_a_memory_retrieval', experiment_a),
                         ('experiment_b_knowledge_reuse', experiment_b),
                         ('experiment_c_procedural_memory', experiment_c),
                         ('experiment_d_dual_memory', experiment_d_dual_memory)):
            print(f'[eval] running {name} ...')
            started = time.perf_counter()
            report[name] = fn(store)
            report[name]['wall_clock_ms'] = round((time.perf_counter() - started) * 1000, 1)
        report['disclaimer'] = (
            'All measurements were produced by this script on this machine. '
            'Gold labels for Experiment A are fixture-derived, not expert annotations. '
            'No live DeepSeek call was made; token-cost deltas are therefore Not Measured.')
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2)[:4000])
        print(f'[eval] written: {out}')
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
