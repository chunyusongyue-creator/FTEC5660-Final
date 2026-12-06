"""Regression tests for the C+ correctness review.

Each test targets a defect that was reproduced against the shipped source before
the fix.  They use a disposable runtime database; the research database, the
historical runs, `.env` and the PDFs are never touched.
"""
from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import memory, retrieval, store
from src.agentic.workflow import Investigation

AS_OF = '2026-12-03'
COMPANY = '000333'


@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store, 'RUN_DB', tmp_path / 'runtime.sqlite')
    store.init()
    yield


@pytest.fixture
def client():
    from app import app
    return TestClient(app)


@pytest.fixture
def workspace():
    return str(uuid.uuid4())


def _fact_kwargs(**overrides):
    kwargs = dict(
        company=COMPANY, company_name='Midea', metric='cost_of_sales',
        fiscal_year=2023, statement='Midea FY2023 cost of sales 273,481,373 thousand CNY',
        source_ids=['src-orig'], source_file_hashes=['hash-orig'], source_pages=[161],
        source_publication_dates=['2024-03-28'],
        accounting_basis='as-reported', numeric_value_cny=273481373000.0)
    kwargs.update(overrides)
    return kwargs


def _approved(scope, **overrides):
    fact_id = memory.propose_fact(workspace_id=scope, **_fact_kwargs(**overrides))
    memory.mark_verified(fact_id, gate_passed=True, workspace_id=scope)
    memory.approve_fact(fact_id, approved_by='analyst:test', workspace_id=scope)
    return fact_id


def _request(scope, query, **kw):
    base = dict(query=query, workspace_id=scope, company=COMPANY,
                as_of_date=AS_OF, top_k=5)
    base.update(kw)
    return retrieval.RetrievalRequest(**base)


# --------------------------------------------------------------------------- #
# 1. Approved fact immutability
# --------------------------------------------------------------------------- #

def test_approved_fact_content_cannot_be_rewritten_in_place(workspace):
    fact_id = _approved(workspace)
    before = memory.get_fact(fact_id, workspace_id=workspace)
    # Re-proposing the same key with different content must NOT mutate the row.
    new_id = memory.propose_fact(workspace_id=workspace, **_fact_kwargs(
        statement='Midea FY2023 cost of sales 999,999,999 thousand CNY TAMPERED',
        numeric_value_cny=999999999000.0))
    after = memory.get_fact(fact_id, workspace_id=workspace)
    assert after['statement'] == before['statement']
    assert after['numeric_value_cny'] == before['numeric_value_cny']
    assert after['knowledge_status'] == 'APPROVED'
    # The changed content is a *new* candidate that still needs verification.
    assert new_id != fact_id
    created = memory.get_fact(new_id, workspace_id=workspace)
    assert created['knowledge_status'] == 'CANDIDATE'
    assert created['approved_at'] is None
    assert created['numeric_value_cny'] == 999999999000.0


def test_identical_reproposal_is_idempotent(workspace):
    fact_id = _approved(workspace)
    again = memory.propose_fact(workspace_id=workspace, **_fact_kwargs())
    assert again == fact_id
    assert memory.list_facts(workspace_id=workspace)[0]['knowledge_status'] == 'APPROVED'


def test_new_version_does_not_inherit_approval_eligibility(workspace):
    fact_id = _approved(workspace)
    new_id = memory.propose_fact(workspace_id=workspace, **_fact_kwargs(
        statement='Midea FY2023 cost of sales 276,409,404 thousand CNY 经重列',
        numeric_value_cny=276409404000.0,
        accounting_basis='restated-comparative',
        source_ids=['src-restated'], source_file_hashes=['hash-restated'],
        source_publication_dates=['2025-03-29']))
    result = retrieval.retrieve(_request(workspace, '营业成本 2023'), record=False)
    assert fact_id in result['reusable']
    assert new_id not in result['reusable'], 'unapproved revision must not be reusable'
    # The revision is recorded as superseding the old row for human review.
    assert memory.get_fact(new_id, workspace_id=workspace)['supersedes_fact_id'] == fact_id


# --------------------------------------------------------------------------- #
# 2. Workspace isolation for every knowledge mutation
# --------------------------------------------------------------------------- #

def test_workspace_b_cannot_mutate_workspace_a_memory():
    scope_a, scope_b = str(uuid.uuid4()), str(uuid.uuid4())
    fact_id = _approved(scope_a)
    new_id = memory.propose_fact(workspace_id=scope_a, **_fact_kwargs(
        source_ids=['src-x'], accounting_basis='restated-comparative'))
    memory.mark_verified(new_id, gate_passed=True, workspace_id=scope_a)

    with pytest.raises(ValueError):
        memory.approve_fact(fact_id, approved_by='analyst:b', workspace_id=scope_b)
    with pytest.raises(ValueError):
        memory.revoke_fact(fact_id, 'cross-workspace revoke', workspace_id=scope_b)
    with pytest.raises(ValueError):
        memory.contest_fact(fact_id, 'cross-workspace contest', workspace_id=scope_b)
    with pytest.raises(ValueError):
        memory.supersede_fact(fact_id, new_id, 'cross-workspace supersede',
                              workspace_id=scope_b)
    with pytest.raises(ValueError):
        memory.mark_verified(new_id, gate_passed=True, workspace_id=scope_b)

    still = memory.get_fact(fact_id, workspace_id=scope_a)
    assert still['knowledge_status'] == 'APPROVED'
    assert still['superseded_by'] is None


def test_workspace_b_cannot_write_relations_into_workspace_a():
    scope_a, scope_b = str(uuid.uuid4()), str(uuid.uuid4())
    fact_id = _approved(scope_a)
    with pytest.raises(ValueError):
        memory.add_relation(workspace_id=scope_b, from_type='fact', from_id=fact_id,
                            relation='SUPPORTED_BY', to_type='source',
                            to_id='forged', established_by='cross-workspace write')
    relations_a = memory.relations_for(workspace_id=scope_a, node_id=fact_id)
    assert all(r['to_id'] != 'forged' for r in relations_a)


# --------------------------------------------------------------------------- #
# 3. Relevance before reuse
# --------------------------------------------------------------------------- #

def test_irrelevant_query_returns_zero_reusable_facts(workspace):
    _approved(workspace)
    result = retrieval.retrieve(_request(workspace, 'zzzz qqqq unrelated gibberish'),
                                record=False)
    assert result['reusable'] == []
    assert result['relevant_candidates'] == []
    # Structured retrieval may still surface the row as a *candidate*; it must
    # never be promoted to relevant or reusable without textual support.
    assert result['candidates'] == []


def test_company_and_year_match_alone_is_not_relevance(workspace):
    _approved(workspace)
    result = retrieval.retrieve(
        _request(workspace, 'unrelated text', company=COMPANY, fiscal_year=2023),
        record=False)
    assert result['reusable'] == []


@pytest.mark.parametrize('query,expected_metric', [
    ('cost of sales 2023', 'cost_of_sales'),
    ('revenue 2023', 'revenue'),
    ('net profit 2023', 'net_profit'),
])
def test_financial_concepts_do_not_leak_between_metrics(workspace, query, expected_metric):
    ids = {}
    for metric in ('cost_of_sales', 'revenue', 'net_profit'):
        ids[metric] = _approved(workspace, metric=metric,
                                statement=f'Midea FY2023 {metric} 1,000 thousand CNY',
                                numeric_value_cny=1000.0,
                                source_ids=[f'src-{metric}'],
                                source_file_hashes=[f'hash-{metric}'])
    result = retrieval.retrieve(_request(workspace, query), record=False)
    reusable = set(result['reusable'])
    assert ids[expected_metric] in reusable
    for metric, fact_id in ids.items():
        if metric != expected_metric:
            assert fact_id not in reusable, f'{query} leaked {metric}'


def test_semantic_uncertainty_never_auto_reuses(workspace):
    # Two approved versions of the same period create a genuinely ambiguous
    # ranking, which is the only situation where a semantic call is permitted.
    _approved(workspace)
    _approved(workspace, statement='Midea FY2023 cost of sales 276,409,404 thousand CNY 经重列',
              numeric_value_cny=276409404000.0,
              accounting_basis='restated-comparative',
              source_ids=['src-restated'], source_file_hashes=['hash-restated'],
              source_publication_dates=['2025-03-29'])

    class _Uncertain:
        calls = 0

        def json(self, system, user):
            _Uncertain.calls += 1
            return {'verdict': 'UNCERTAIN', 'relevant_fact_ids': [],
                    'semantic_reason': 'cannot decide'}

    model = _Uncertain()
    result = retrieval.retrieve(_request(workspace, '营业成本 2023 重列'), llm=model,
                                record=False)
    assert _Uncertain.calls <= 1, 'at most one semantic call per retrieval'
    assert result['semantic']['verdict'] == 'UNCERTAIN'
    assert result['reusable'] == [], 'semantic uncertainty must not authorise reuse'


# --------------------------------------------------------------------------- #
# 4. Gate 2 must authorise Wiki approval
# --------------------------------------------------------------------------- #

def _seed_run_with_claim(workspace, gate_decision, status='SUPPORTED'):
    run_id = store.create_run(COMPANY, 2025, AS_OF, 'offline', 1, workspace_id=workspace)
    claim = {
        'claim_id': 'claim-gate-test', 'rule': 'revenue_cashflow',
        'title': 'Gate test claim', 'candidate_type': 'RULE_ALERT',
        'verification_status': status, 'explanation_status': 'INSUFFICIENT',
        'calculation': {'formula': 'test'}, 'missing_evidence': [],
        'wiki_signature': 'sig-gate-test',
        'supporting_evidence': [{
            'source_id': 'src-a', 'filing_id': 'f' * 64, 'page': 1,
            'published_at': '2025-03-29', 'metric': 'revenue', 'fact_year': 2024,
            'raw_value': 1000.0, 'unit': 'CNY_thousand', 'value_cny': 1000000.0,
            'scope': 'consolidated', 'filing_sha256': 'hash-a',
        }],
        'gate_decisions': [{
            'gate': 'CLAIM_VERIFICATION_AUTHORIZATION', 'subject_id': 'claim-gate-test',
            'decision': gate_decision, 'checks': [], 'reasons': ['test'],
        }],
    }
    store.save_report(run_id, 1, {
        'run_id': run_id, 'version': 1, 'company': COMPANY, 'year': 2025,
        'as_of_date': AS_OF, 'mode': 'offline', 'status': 'PENDING_HUMAN_REVIEW',
        'claims': [claim], 'company_analysis': {},
    })
    return run_id, claim['claim_id']


def test_need_human_gate_blocks_wiki_approval(workspace):
    run_id, claim_id = _seed_run_with_claim(workspace, 'NEED_HUMAN')
    with pytest.raises(ValueError, match='gate'):
        store.approve(run_id, claim_id, request_id='evt-need-human')
    assert store.list_wiki(workspace_id=workspace) == []
    assert memory.list_facts(workspace_id=workspace) == []


def test_stop_gate_blocks_wiki_approval(workspace):
    run_id, claim_id = _seed_run_with_claim(workspace, 'STOP')
    with pytest.raises(ValueError, match='gate'):
        store.approve(run_id, claim_id, request_id='evt-stop')


def test_missing_gate_record_blocks_wiki_approval(workspace):
    run_id, claim_id = _seed_run_with_claim(workspace, 'INVESTIGATE')
    report = store.get_report(run_id)
    report['claims'][0]['gate_decisions'] = []
    with store.conn() as db:
        db.execute('UPDATE reports SET payload=? WHERE run_id=?',
                   (store.dumps(report), run_id))
    with pytest.raises(ValueError, match='gate'):
        store.approve(run_id, claim_id, request_id='evt-no-gate')


def test_investigate_gate_allows_approval(workspace):
    run_id, claim_id = _seed_run_with_claim(workspace, 'INVESTIGATE')
    result = store.approve(run_id, claim_id, request_id='evt-investigate')
    assert result['wiki_entry_saved'] is True
    assert result['fact_memory_ids'], 'approval must promote verified facts'


def test_memory_promotion_failure_is_visible_not_swallowed(workspace, monkeypatch):
    run_id, claim_id = _seed_run_with_claim(workspace, 'INVESTIGATE')

    def boom(**kwargs):
        raise RuntimeError('simulated memory failure')

    monkeypatch.setattr(memory, 'approve_fact', boom)
    with pytest.raises(RuntimeError, match='fact memory'):
        store.approve(run_id, claim_id, request_id='evt-failure')


# --------------------------------------------------------------------------- #
# 5. Wiki search endpoint
# --------------------------------------------------------------------------- #

def test_api_memory_facts_search_returns_200(client, workspace):
    _approved(workspace)
    response = client.get('/api/memory/facts',
                          params={'q': 'cost of sales 2023'},
                          headers={'X-Workspace-ID': workspace})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['facts']
    assert body['reusable']


def test_api_memory_facts_search_irrelevant_is_empty(client, workspace):
    _approved(workspace)
    response = client.get('/api/memory/facts', params={'q': 'zzzz unrelated'},
                          headers={'X-Workspace-ID': workspace})
    assert response.status_code == 200
    assert response.json()['facts'] == []


# --------------------------------------------------------------------------- #
# 6. Fact memory used by the real investigation workflow
# --------------------------------------------------------------------------- #

def test_workflow_uses_fact_memory_without_skipping_company_analysis(workspace):
    first = Investigation().run(COMPANY, 2025, AS_OF, max_rounds=1,
                                workspace_id=workspace)
    approvable = [c for c in first['claims']
                  if c['verification_status'] in ('SUPPORTED', 'EXPLAINED_DIFFERENCE')]
    assert approvable
    for claim in approvable:
        store.approve(first['run_id'], claim['claim_id'])
    assert memory.list_facts(workspace_id=workspace)

    second = Investigation().run(COMPANY, 2025, AS_OF, max_rounds=1,
                                 workspace_id=workspace, reuse_wiki=False)
    reuse = second['metadata'].get('fact_memory_reuse') or {}
    assert reuse.get('reused_fact_ids'), 'approved facts must reach the workflow'
    # The full company analysis must still be produced, not short-circuited.
    assert len(second['company_analysis']['periods']) == 3
    assert second['metadata']['rounds_completed'] == 1
    assert second['final_report_markdown'].count('## ') >= 10
    # Reuse is attached to claims with an explicit eligibility reason.
    assert any(c.get('reused_fact_ids') for c in second['claims'])


def test_partial_fact_coverage_does_not_skip_the_rest_of_the_investigation(workspace):
    fact_id = _approved(workspace)
    result = Investigation().run(COMPANY, 2025, AS_OF, max_rounds=2,
                                 workspace_id=workspace, reuse_wiki=False)
    assert 1 <= result['metadata']['rounds_completed'] <= 2
    assert result['metadata']['early_stop_reason']
    reuse = result['metadata']['fact_memory_reuse']
    assert fact_id in reuse['reused_fact_ids'] or reuse['reused_fact_ids'] == []
    # Any claim that only matched part of the knowledge keeps its open questions.
    assert result['company_analysis']['audit']['checks']


# --------------------------------------------------------------------------- #
# 7. Source fingerprint / conflict invalidation
# --------------------------------------------------------------------------- #

def test_reuse_rejected_when_source_hash_is_not_current(workspace):
    fact_id = _approved(workspace, source_file_hashes=['stale-hash-not-in-filings'])
    result = retrieval.retrieve(
        _request(workspace, '营业成本 2023'), record=False,
        data_path=store.DATA_DB)
    assert fact_id not in result['reusable']
    assert any(not c['eligible'] for c in result['candidates'])


def test_new_disclosure_triggers_conflict_review_in_workflow(workspace):
    # A genuine conflict means the SAME accounting basis reports a different value
    # (a correction or a different extraction). A lawful restatement uses a
    # different basis and must not be flagged as a conflict.
    fact_id = _approved(workspace, source_ids=['src-2023-report'],
                        source_file_hashes=['hash-2023'],
                        numeric_value_cny=250000000000.0,
                        statement='Midea FY2023 cost of sales (superseded extraction)')
    result = Investigation().run(COMPANY, 2025, AS_OF, max_rounds=1,
                                 workspace_id=workspace, reuse_wiki=False)
    conflicts = result['metadata'].get('knowledge_conflicts') or []
    assert conflicts, 'a newer annual report must be checked against approved facts'
    contested = [f for f in memory.list_facts(workspace_id=workspace)
                 if f['knowledge_status'] == 'CONTESTED']
    assert contested, 'conflicting approved knowledge must be suspended from reuse'
    # Suspended knowledge is no longer reported as reusable.
    assert fact_id not in retrieval.retrieve(
        _request(workspace, '营业成本 2023'), record=False)['reusable']


def test_conflicts_are_recorded_on_manual_correction_path(client, workspace):
    fact_id = _approved(workspace)
    response = client.post('/api/memory/conflicts/scan', headers={'X-Workspace-ID': workspace},
                           json={'company': COMPANY, 'fiscal_year': 2023,
                                 'metric': 'cost_of_sales', 'new_value_cny': 276409404000.0,
                                 'new_source_ids': ['src-correction'],
                                 'source_publication_date': '2026-01-15'})
    assert response.status_code == 200, response.text
    assert response.json()['conflicts']
    assert memory.get_fact(fact_id, workspace_id=workspace)['knowledge_status'] == 'CONTESTED'


# --------------------------------------------------------------------------- #
# 8. Restatement basis classification
# --------------------------------------------------------------------------- #

def test_basis_is_not_inferred_from_publication_year(workspace):
    first = Investigation().run(COMPANY, 2025, AS_OF, max_rounds=1,
                                workspace_id=workspace)
    approvable = [c for c in first['claims']
                  if c['verification_status'] in ('SUPPORTED', 'EXPLAINED_DIFFERENCE')]
    for claim in approvable:
        store.approve(first['run_id'], claim['claim_id'])
    facts = memory.list_facts(workspace_id=workspace)
    # FY2023 values published in the 2024 annual report are the normal original
    # disclosure for that filing, not a restatement.
    original = [f for f in facts if f['fiscal_year'] == 2023
                and f['metric'] == 'cost_of_sales'
                and f['numeric_value_cny'] == 273481373000.0]
    assert original, [f['statement'] for f in facts]
    assert original[0]['accounting_basis'] == 'as-reported'


def test_explained_restatement_is_marked_restated(workspace):
    first = Investigation().run(COMPANY, 2025, AS_OF, max_rounds=1,
                                workspace_id=workspace)
    explained = [c for c in first['claims']
                 if c['verification_status'] == 'EXPLAINED_DIFFERENCE']
    assert explained, 'the Midea cost-of-sales restatement must be explained'
    for claim in explained:
        store.approve(first['run_id'], claim['claim_id'])
    facts = memory.list_facts(workspace_id=workspace)
    restated = [f for f in facts if f['accounting_basis'] == 'restated-comparative']
    assert restated, 'a disclosed restatement must be tagged restated-comparative'


# --------------------------------------------------------------------------- #
# 9. Optional single semantic call
# --------------------------------------------------------------------------- #

def test_semantic_matching_is_called_at_most_once_and_cannot_approve(workspace):
    class _Matcher:
        calls = 0

        def json(self, system, user):
            _Matcher.calls += 1
            return {'verdict': 'MATCH', 'relevant_fact_ids': [], 'semantic_reason': 'ok'}

    candidate_id = memory.propose_fact(workspace_id=workspace, **_fact_kwargs())
    model = _Matcher()
    result = retrieval.retrieve(_request(workspace, '营业成本 2023'), llm=model,
                                record=False)
    assert _Matcher.calls <= 1
    # A semantic MATCH may rank a candidate but can never approve an unapproved fact.
    assert candidate_id not in result['reusable']


def test_missing_model_degrades_without_error(workspace):
    _approved(workspace)
    result = retrieval.retrieve(_request(workspace, '营业成本 2023'), llm=None,
                                record=False)
    assert result['semantic']['verdict'] in ('NOT_REQUIRED', 'UNCERTAIN')
    assert result['reusable']
