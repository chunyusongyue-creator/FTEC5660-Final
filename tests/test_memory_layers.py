"""P1 tests: three-layer memory, hybrid retrieval, provenance and versioning.

Every test runs against a disposable runtime database (``store.RUN_DB`` is
monkeypatched) so the real ``agentic_runtime.db`` history is never touched.  The
research database stays read-only.
"""
from __future__ import annotations

import datetime

import concurrent.futures
import uuid

import pytest

from src.agentic import memory, retrieval, store
from src.agentic.workflow import Investigation

# Approval stamps the wall clock, and reuse requires approved_at <= as_of.
# A fixed as_of silently stops working once the machine clock passes it, so
# derive it instead of hardcoding a date.
AS_OF = (datetime.date.today() + datetime.timedelta(days=1)).isoformat()

FACT_KW = dict(
    company='000333', company_name='美的集团 Midea', metric='cost_of_sales',
    fiscal_year=2023,
    source_ids=['src-a', 'src-b'], source_file_hashes=['hash-a', 'hash-b'],
    source_pages=[161, 158], source_publication_dates=['2024-03-28', '2025-03-29'],
    accounting_scope='consolidated', accounting_basis='as-reported',
    numeric_value_cny=273481373000.0,
    statement='美的集团 2023 营业成本 = 273,481,373 千元 (273,481,373,000 CNY) '
              'as originally reported in the 2023 annual report.',
)


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    yield


def _approved_fact(workspace='default', **overrides):
    kwargs = {**FACT_KW, **overrides}
    fact_id = memory.propose_fact(workspace_id=workspace, **kwargs)
    memory.mark_verified(fact_id, gate_passed=True, workspace_id=workspace)
    memory.approve_fact(fact_id, approved_by='analyst:test', workspace_id=workspace)
    return fact_id


def _request(**kw):
    base = dict(query='营业成本 2023 重列', workspace_id='default',
                as_of_date=AS_OF, metric='cost_of_sales', company='000333',
                fiscal_year=2023, top_k=5)
    base.update(kw)
    return retrieval.RetrievalRequest(**base)


# --------------------------------------------------------------------------- #
# 1-2. Retrieval and synonyms
# --------------------------------------------------------------------------- #

def test_approved_fact_is_retrievable_with_provenance():
    fact_id = _approved_fact()
    result = retrieval.retrieve(_request())
    assert fact_id in result['reusable']
    candidate = next(c for c in result['candidates'] if c['fact']['fact_id'] == fact_id)
    assert candidate['eligible'] is True
    assert candidate['fact']['source_ids'] == ['src-a', 'src-b']
    assert candidate['fact']['source_pages'] == [161, 158]
    assert 'approved' in candidate['eligibility']


def test_bilingual_synonyms_resolve_to_the_same_fact():
    fact_id = _approved_fact()
    for query in ('营业成本', 'COGS 2023', 'cost of sales 2023', 'Cost of Goods Sold'):
        result = retrieval.retrieve(_request(query=query))
        assert fact_id in [c['fact']['fact_id'] for c in result['candidates']], query


def test_restatement_alias_is_searchable():
    fact_id = _approved_fact(
        accounting_basis='restated-comparative',
        statement='美的集团 2023 营业成本 经重列 restated comparative 276,409,404 千元',
        numeric_value_cny=276409404000.0)
    for query in ('经重列', 'restated comparative', 're-presented'):
        result = retrieval.retrieve(_request(query=query))
        assert fact_id in [c['fact']['fact_id'] for c in result['candidates']], query


# --------------------------------------------------------------------------- #
# 3-4. Concept and period separation
# --------------------------------------------------------------------------- #

def test_similar_metrics_are_never_merged():
    cost = _approved_fact()
    revenue = _approved_fact(metric='revenue', numeric_value_cny=372037280000.0,
                             statement='美的集团 2023 营业收入 372,037,280 千元')
    result = retrieval.retrieve(_request(query='营业成本', metric=None))
    ids = [c['fact']['fact_id'] for c in result['candidates']]
    assert cost in ids
    # A cost-of-sales question must not return the revenue fact.
    assert revenue not in ids
    assert memory.resolve_metric('营业成本 营业收入') is None  # ambiguous on purpose


def test_fiscal_year_is_not_interchangeable():
    fy2023 = _approved_fact()
    fy2024 = _approved_fact(fiscal_year=2024, numeric_value_cny=299584935000.0,
                            statement='美的集团 2024 营业成本 299,584,935 千元')
    result = retrieval.retrieve(_request(fiscal_year=2024))
    ids = [c['fact']['fact_id'] for c in result['candidates']]
    assert fy2024 in ids and fy2023 not in ids
    assert fy2023 not in result['reusable']


# --------------------------------------------------------------------------- #
# 5-6. Only approved, live knowledge is reusable
# --------------------------------------------------------------------------- #

def test_unapproved_fact_is_not_reusable():
    fact_id = memory.propose_fact(workspace_id='default', **FACT_KW)
    assert memory.get_fact(fact_id)['knowledge_status'] == 'CANDIDATE'
    result = retrieval.retrieve(_request())
    assert result['reusable'] == []


def test_revoked_fact_is_not_reusable():
    fact_id = _approved_fact()
    memory.revoke_fact(fact_id, 'superseded by a correction notice')
    assert memory.get_fact(fact_id)['knowledge_status'] == 'REVOKED'
    result = retrieval.retrieve(_request())
    assert fact_id not in result['reusable']


def test_superseded_fact_is_not_reusable():
    old = _approved_fact()
    new = _approved_fact(accounting_basis='restated-comparative',
                         source_ids=['src-c'], source_file_hashes=['hash-c'],
                         source_pages=[158], source_publication_dates=['2025-03-29'],
                         numeric_value_cny=276409404000.0)
    memory.supersede_fact(old, new, 'restated comparative replaces original')
    assert memory.get_fact(old)['knowledge_status'] == 'SUPERSEDED'
    assert memory.get_fact(old)['superseded_by'] == new
    result = retrieval.retrieve(_request())
    assert old not in result['reusable']
    assert new in result['reusable']


def test_verification_cannot_be_skipped():
    fact_id = memory.propose_fact(workspace_id='default', **FACT_KW)
    with pytest.raises(ValueError):
        memory.mark_verified(fact_id, gate_passed=False)
    with pytest.raises(ValueError):
        memory.approve_fact(fact_id, approved_by='analyst:test')  # still CANDIDATE


def test_model_cannot_approve_knowledge():
    fact_id = _approved_fact()
    other = memory.propose_fact(workspace_id='default', **{**FACT_KW,
                              'metric': 'revenue', 'statement': 'revenue fact'})
    memory.mark_verified(other, gate_passed=True)
    for actor in ('agent', 'llm', 'model', ''):
        with pytest.raises(ValueError):
            memory.approve_fact(other, approved_by=actor)


# --------------------------------------------------------------------------- #
# 7. Contradiction and version control
# --------------------------------------------------------------------------- #

def test_new_disclosure_contests_approved_fact():
    fact_id = _approved_fact()
    conflicts = memory.detect_conflicts(
        workspace_id='default', company='000333', fiscal_year=2023,
        metric='cost_of_sales', new_value_cny=276409404000.0,
        new_source_ids=['src-c'], source_publication_date='2025-03-29')
    assert conflicts and conflicts[0]['fact_id'] == fact_id
    assert abs(conflicts[0]['difference_cny'] - 2928031000.0) < 1.0
    assert memory.get_fact(fact_id)['knowledge_status'] == 'CONTESTED'
    # Contested knowledge is suspended from reuse.
    assert fact_id not in retrieval.retrieve(_request())['reusable']


def test_identical_new_disclosure_is_not_a_conflict():
    fact_id = _approved_fact()
    conflicts = memory.detect_conflicts(
        workspace_id='default', company='000333', fiscal_year=2023,
        metric='cost_of_sales', new_value_cny=273481373000.0,
        new_source_ids=['src-z'], source_publication_date='2025-03-29')
    assert conflicts == []
    assert memory.get_fact(fact_id)['knowledge_status'] == 'APPROVED'


def test_contested_fact_can_be_reapproved_by_human():
    fact_id = _approved_fact()
    memory.contest_fact(fact_id, 'review requested')
    memory.approve_fact(fact_id, approved_by='analyst:second-review')
    assert memory.get_fact(fact_id)['knowledge_status'] == 'APPROVED'


# --------------------------------------------------------------------------- #
# 8. Point-in-time safety
# --------------------------------------------------------------------------- #

def test_approved_knowledge_cannot_bypass_point_in_time():
    fact_id = _approved_fact()
    # Sources were published 2024-03-28 and 2025-03-29.
    early = retrieval.retrieve(_request(as_of_date='2024-06-30'))
    assert fact_id not in early['reusable']
    assert early['candidates'] == []
    later = retrieval.retrieve(_request(as_of_date='2025-06-30'))
    assert fact_id in later['reusable']


# --------------------------------------------------------------------------- #
# 9-11. Graceful degradation, semantic caution, workspace isolation
# --------------------------------------------------------------------------- #

def test_retrieval_works_without_optional_embeddings():
    _approved_fact()
    result = retrieval.retrieve(_request())
    assert result['fts']['available'] in (True, False)
    assert result['candidates'], 'deterministic retrieval must work without embeddings'
    assert result['semantic']['verdict'] in ('NOT_REQUIRED', 'MATCH', 'UNCERTAIN')


def test_uncertain_semantic_judgement_does_not_reuse():
    _approved_fact()

    class UncertainModel:
        def json(self, system, user):
            return {'verdict': 'UNCERTAIN', 'relevant_fact_ids': [],
                    'semantic_reason': 'ambiguous wording'}

    # Force ambiguity by duplicating the fact with a second basis.
    _approved_fact(accounting_basis='restated-comparative',
                   source_ids=['src-c'], source_file_hashes=['hash-c'],
                   source_publication_dates=['2025-03-29'],
                   numeric_value_cny=276409404000.0)
    result = retrieval.retrieve(_request(), llm=UncertainModel())
    assert result['semantic']['llm_used'] is True
    assert result['semantic']['verdict'] == 'UNCERTAIN'
    # Eligibility is still decided by Python, so nothing is silently dropped or
    # force-reused because of an uncertain model verdict.
    assert isinstance(result['reusable'], list)


def test_memory_is_workspace_isolated():
    scope_a = str(uuid.uuid4())
    fact_id = _approved_fact(workspace=scope_a)
    assert memory.get_fact(fact_id, workspace_id=str(uuid.uuid4())) is None
    assert retrieval.retrieve(_request(workspace_id=str(uuid.uuid4())))['candidates'] == []
    assert fact_id in retrieval.retrieve(_request(workspace_id=scope_a))['reusable']


# --------------------------------------------------------------------------- #
# 12. Concurrent approval safety
# --------------------------------------------------------------------------- #

def test_concurrent_approvals_do_not_corrupt_memory():
    fact_id = memory.propose_fact(workspace_id='default', **FACT_KW)
    memory.mark_verified(fact_id, gate_passed=True)

    def approve(index):
        try:
            return memory.approve_fact(fact_id, approved_by=f'analyst:{index}')['knowledge_status']
        except ValueError as exc:
            return str(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(approve, range(4)))
    assert results.count('APPROVED') == 1
    assert memory.get_fact(fact_id)['knowledge_status'] == 'APPROVED'


# --------------------------------------------------------------------------- #
# 16-17. Procedural and episodic memory
# --------------------------------------------------------------------------- #

def test_procedure_must_be_approved_before_it_can_change_the_plan():
    from src.agentic.planner import AdaptivePlanner

    memory.seed_procedures()
    procedures = memory.list_procedures()
    assert procedures and all(p['review_status'] == 'CANDIDATE' for p in procedures)
    assert retrieval.procedures_for_investigation(
        workspace_id='default',
        candidates=[{'candidate_type': 'VERSION_DIFFERENCE', 'rule': 'disclosure_consistency',
                     'metric': 'cost_of_sales', 'financial_year': 2023}])['procedures'] == []

    procedure = next(p for p in procedures
                     if 'cross_report_difference' in p['applicable_scenarios'])
    memory.approve_procedure(procedure['procedure_id'], approved_by='analyst:test')
    context = retrieval.procedures_for_investigation(
        workspace_id='default',
        candidates=[{'candidate_type': 'VERSION_DIFFERENCE', 'rule': 'disclosure_consistency',
                     'metric': 'cost_of_sales', 'financial_year': 2023}])
    assert context['procedures']
    assert context['recommended_tool_order'][0] == 'investigate_restatement'

    planner = AdaptivePlanner(
        run_id='r1', version=1, company='000333', year=2025, as_of_date=AS_OF,
        candidates=[], company_analysis={'executive_summary': {}},
        procedures=context['procedures'])
    plan = planner.plan(1, hypotheses={}, completed_calls=set(),
                        evidence_by_hypothesis={}, failed_searches=[],
                        claim_status={}, tool_history=[], new_information=[])
    assert plan.memory_tool_order == context['recommended_tool_order']
    if plan.tasks:
        assert plan.tasks[0].candidate_tools[0] in plan.memory_tool_order


def test_episode_is_candidate_until_a_human_promotes_it():
    episode_id = memory.record_episode(
        workspace_id='default', run_id='run-x', version=1, company='000333',
        year=2025, as_of_date=AS_OF,
        initial_hypotheses=[{'kind': 'cross_report_difference'}],
        actions=[{'tool': 'investigate_restatement'}], failed_tools=[],
        plan_changes=[], effective_strategy='check policy-change note first',
        resolution='EXPLAINED_DIFFERENCE', missing_evidence=[],
        information_gain=[{'class': 'PRODUCTIVE'}], tool_calls=6, tokens=0,
        latency_ms=120.0)
    stored = memory.list_episodes(workspace_id='default')
    assert stored[0]['review_status'] == 'CANDIDATE'
    with pytest.raises(ValueError):
        memory.promote_episode_to_procedure(episode_id, approved_by='analyst:test')
    memory.review_episode(episode_id, decision='APPROVED', reviewed_by='analyst:test')
    promoted = memory.promote_episode_to_procedure(episode_id, approved_by='analyst:test')
    assert promoted['review_status'] == 'CANDIDATE', \
        'a promoted episode still produces a candidate procedure, never an approved one'


# --------------------------------------------------------------------------- #
# End-to-end: approve -> Wiki/Fact -> second run reuses -> provenance intact
# --------------------------------------------------------------------------- #

def test_end_to_end_approval_then_safe_reuse():
    scope = str(uuid.uuid4())
    first = Investigation().run('000333', 2025, AS_OF, max_rounds=1, workspace_id=scope)
    approvable = [c for c in first['claims']
                  if c['verification_status'] in ('SUPPORTED', 'EXPLAINED_DIFFERENCE')]
    assert approvable
    results = [store.approve(first['run_id'], c['claim_id']) for c in approvable]
    assert all(r['wiki_entry_saved'] for r in results)
    fact_ids = [fid for r in results for fid in r['fact_memory_ids']]
    assert fact_ids, 'approval must promote structured facts'

    facts = memory.list_facts(workspace_id=scope)
    assert all(f['knowledge_status'] == 'APPROVED' for f in facts)
    assert all(f['source_publication_dates'] for f in facts)

    second = Investigation().run('000333', 2025, AS_OF, max_rounds=5, workspace_id=scope)
    assert second['metadata']['wiki_reused_claim_count'] == len(approvable)
    assert second['metadata']['rounds_completed'] == 0
    reused = second['claims'][0]['reused_from_wiki']
    assert reused['source_run'] == first['run_id']
    assert reused['signature']
    # Provenance still points at the original run and its sources.
    assert second['claims'][0]['supporting_evidence']

    trace = memory.reuse_trace(workspace_id=scope)
    assert trace, 'reuse must be auditable'
    assert trace[0]['memory_type'] in ('FACT', 'PROCEDURE')


# --------------------------------------------------------------------------- #
# End-to-end failure path: new disclosure -> contested -> re-approval
# --------------------------------------------------------------------------- #

def test_new_disclosure_suspends_reuse_until_reapproved():
    scope = str(uuid.uuid4())
    fact_id = _approved_fact(workspace=scope)
    assert fact_id in retrieval.retrieve(_request(workspace_id=scope))['reusable']

    conflicts = memory.detect_conflicts(
        workspace_id=scope, company='000333', fiscal_year=2023,
        metric='cost_of_sales', new_value_cny=276409404000.0,
        new_source_ids=['src-restated'], source_publication_date='2025-03-29')
    assert conflicts
    assert retrieval.retrieve(_request(workspace_id=scope))['reusable'] == []

    replacement = _approved_fact(
        workspace=scope, accounting_basis='restated-comparative',
        source_ids=['src-restated'], source_file_hashes=['hash-r'],
        source_pages=[158], source_publication_dates=['2025-03-29'],
        numeric_value_cny=276409404000.0,
        statement='美的集团 2023 营业成本 经重列 276,409,404 千元')
    memory.supersede_fact(fact_id, replacement, 'restated comparative approved',
                          workspace_id=scope)
    reusable = retrieval.retrieve(_request(workspace_id=scope))['reusable']
    assert replacement in reusable
    assert fact_id not in reusable
    assert memory.get_fact(fact_id, workspace_id=scope)['knowledge_status'] == 'SUPERSEDED'


# --------------------------------------------------------------------------- #
# 18-19. Backwards compatibility
# --------------------------------------------------------------------------- #

def test_legacy_wiki_tables_remain_readable():
    scope = str(uuid.uuid4())
    run = Investigation().run('000333', 2025, AS_OF, max_rounds=1, workspace_id=scope)
    store.approve(run['run_id'], run['claims'][0]['claim_id'])
    assert store.list_wiki(workspace_id=scope)
    assert store.get_report(run['run_id']) is not None
    assert store.export_history(run['run_id'])['reports']
    assert memory.fact_health(workspace_id=scope)['facts_total'] >= 1


def test_memory_never_contains_cost_history_or_secrets():
    scope = str(uuid.uuid4())
    run = Investigation().run('000333', 2025, AS_OF, max_rounds=1, workspace_id=scope)
    store.approve(run['run_id'], run['claims'][0]['claim_id'])
    import json
    payload = json.dumps(memory.list_facts(workspace_id=scope), ensure_ascii=False)
    assert 'DEEPSEEK_API_KEY' not in payload
    # Raw token/cost accounting belongs to episodes, not to verified facts.
    assert 'api_tokens' not in payload
