"""API and UI contracts for the three-layer knowledge base.

These tests exercise the real FastAPI routes (no fake model, no monkeypatched
responses) against a disposable runtime database.
"""
from __future__ import annotations

import json
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from src.agentic import memory, store

AS_OF = '2026-12-03'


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


def _seed_fact(scope, **overrides):
    kwargs = dict(company='000333', company_name='Midea', metric='cost_of_sales',
                  fiscal_year=2023, statement='Midea FY2023 cost of sales 273,481,373',
                  source_ids=['src-a'], source_file_hashes=['hash-a'], source_pages=[161],
                  source_publication_dates=['2024-03-28'],
                  numeric_value_cny=273481373000.0)
    kwargs.update(overrides)
    approve = kwargs.pop('approve', True)
    fact_id = memory.propose_fact(workspace_id=scope, **kwargs)
    if approve:
        memory.mark_verified(fact_id, gate_passed=True, workspace_id=scope)
        memory.approve_fact(fact_id, approved_by='analyst:test', workspace_id=scope)
    return fact_id


# --------------------------------------------------------------------------- #
# Knowledge API
# --------------------------------------------------------------------------- #

def test_health_endpoint_reports_layers_and_fts(client, workspace):
    response = client.get('/api/memory/health', headers={'X-Workspace-ID': workspace})
    assert response.status_code == 200
    body = response.json()
    # Three trusted memory layers plus the untrusted Historical RAG channel.
    assert body['layers'] == ['FACT', 'PROCEDURE', 'EPISODE', 'RAG_HINT']
    assert body['trust']['verified_wiki'] == 'human-approved only'
    assert 'unverified' in body['trust']['historical_rag']
    assert body['health']['fts']['available'] in (True, False)
    assert body['retrieval']['semantic_reranking'].startswith('optional')


def test_fact_listing_approval_and_revocation_roundtrip(client, workspace):
    headers = {'X-Workspace-ID': workspace}
    fact_id = _seed_fact(workspace, approve=False)
    listed = client.get('/api/memory/facts', headers=headers).json()['facts']
    assert [f['fact_id'] for f in listed] == [fact_id]
    # A pipeline-verified fact must be explicitly verified before it can be approved.
    assert listed[0]['knowledge_status'] == 'CANDIDATE'
    with pytest.raises(ValueError):
        memory.approve_fact(fact_id, approved_by='analyst:test', workspace_id=workspace)
    memory.mark_verified(fact_id, gate_passed=True, workspace_id=workspace)
    approved = client.post(f'/api/memory/facts/{fact_id}/approve', headers=headers,
                           json={'approved_by': 'analyst:ui'})
    assert approved.status_code == 200 and approved.json()['knowledge_status'] == 'APPROVED'
    revoked = client.post(f'/api/memory/facts/{fact_id}/revoke', headers=headers,
                          json={'reason': 'superseded by a correction notice'})
    assert revoked.status_code == 200 and revoked.json()['knowledge_status'] == 'REVOKED'


def test_fact_detail_exposes_relationships(client, workspace):
    headers = {'X-Workspace-ID': workspace}
    fact_id = _seed_fact(workspace)
    detail = client.get(f'/api/memory/facts/{fact_id}', headers=headers).json()
    assert detail['fact']['fact_id'] == fact_id
    assert any(r['relation'] == 'SUPPORTED_BY' and r['from_id'] == fact_id
               for r in detail['relations'])


def test_knowledge_is_workspace_isolated(client):
    scope_a, scope_b = str(uuid.uuid4()), str(uuid.uuid4())
    fact_id = _seed_fact(scope_a)
    assert client.get('/api/memory/facts', headers={'X-Workspace-ID': scope_a}).json()['facts']
    assert client.get('/api/memory/facts', headers={'X-Workspace-ID': scope_b}).json()['facts'] == []
    assert client.get(f'/api/memory/facts/{fact_id}',
                      headers={'X-Workspace-ID': scope_b}).status_code == 404
    # Acting on another workspace's knowledge must fail too.
    assert client.post(f'/api/memory/facts/{fact_id}/approve',
                       headers={'X-Workspace-ID': scope_b},
                       json={'approved_by': 'analyst:ui'}).status_code == 422


def test_retrieve_endpoint_returns_explanations_and_records_trace(client, workspace):
    headers = {'X-Workspace-ID': workspace}
    _seed_fact(workspace)
    result = client.get('/api/memory/retrieve',
                        params={'q': '营业成本 2023', 'as_of_date': AS_OF},
                        headers=headers)
    assert result.status_code == 200
    body = result.json()
    assert body['candidates']
    assert body['reusable']
    assert body['structured_filter']
    assert body['semantic']['verdict'] in ('NOT_REQUIRED', 'MATCH', 'UNCERTAIN', 'NOT_MATCH')
    trace = client.get('/api/memory/reuse-trace', headers=headers).json()['trace']
    assert trace and trace[0]['memory_type'] == 'FACT'


def test_procedure_and_episode_endpoints(client, workspace):
    headers = {'X-Workspace-ID': workspace}
    memory.seed_procedures(workspace_id=workspace)
    procedures = client.get('/api/memory/procedures', headers=headers).json()['procedures']
    assert procedures
    procedure_id = procedures[0]['procedure_id']
    approved = client.post(f'/api/memory/procedures/{procedure_id}/approve',
                           headers=headers, json={'approved_by': 'analyst:ui'})
    assert approved.status_code == 200

    episode_id = memory.record_episode(
        workspace_id=workspace, run_id='run-z', version=1, company='000651', year=2025,
        as_of_date=AS_OF, initial_hypotheses=[], actions=[], failed_tools=[],
        plan_changes=[], effective_strategy='policy-change note first', resolution='ok',
        missing_evidence=[], information_gain=[], tool_calls=3, tokens=0, latency_ms=10.0)
    listed = client.get('/api/memory/episodes', headers=headers).json()['episodes']
    assert [e['episode_id'] for e in listed] == [episode_id]
    reviewed = client.post(f'/api/memory/episodes/{episode_id}/review', headers=headers,
                           json={'decision': 'APPROVED', 'reviewed_by': 'analyst:ui'})
    assert reviewed.status_code == 200
    promoted = client.post(f'/api/memory/episodes/{episode_id}/promote', headers=headers,
                           json={'approved_by': 'analyst:ui'})
    assert promoted.status_code == 200
    assert promoted.json()['review_status'] == 'CANDIDATE'


# --------------------------------------------------------------------------- #
# Bilingual UI
# --------------------------------------------------------------------------- #

def test_page_defaults_to_english_and_exposes_knowledge_views(client):
    page = client.get('/').text
    assert '<html lang="en">' in page
    assert 'data-tab="knowledge"' in page
    assert 'id="tab-knowledge"' in page
    assert 'id="agent-transparency"' in page
    for marker in ('data-i18n="k_facts"', 'data-i18n="k_procedures"',
                   'data-i18n="k_episodes"', 'data-i18n="k_health"',
                   'data-i18n="k_trace"'):
        assert marker in page


def test_translation_overlay_has_key_parity(client):
    js = client.get('/static/i18n-memory.js').text
    # Extract the en/zh object key lists and compare them.
    def keys(block_name):
        start = js.index(f'const {block_name} = {{')
        end = js.index('\n  };', start)
        return set(re.findall(r'^\s{4}([a-z_0-9]+):', js[start:end], re.MULTILINE))

    en, zh = keys('en'), keys('zh')
    assert en and zh
    assert en == zh, sorted(en ^ zh)
    for key in ('nav_knowledge', 'knowledge_note', 'k_facts', 'k_procedures',
                'k_episodes', 'k_health', 'k_trace', 'tr_planner'):
        assert key in en


def test_language_switch_never_changes_financial_payload(client, workspace):
    """The language is a client-side preference; the API payload is identical."""
    headers = {'X-Workspace-ID': workspace}
    params = {'as_of_date': AS_OF, 'year': 2025}
    english = client.get('/api/dashboard', params=params,
                         headers={**headers, 'Accept-Language': 'en'}).json()
    chinese = client.get('/api/dashboard', params=params,
                         headers={**headers, 'Accept-Language': 'zh-CN'}).json()
    assert json.dumps(english, sort_keys=True, ensure_ascii=False) == \
           json.dumps(chinese, sort_keys=True, ensure_ascii=False)
    # Source documents are never translated either.
    assert all(isinstance(c['name'], str) for c in english['companies'])


def test_static_modules_are_self_contained(client):
    memory_js = client.get('/static/memory.js').text
    assert 'ALPHA_RENDER_TRANSPARENCY' in memory_js
    assert '/api/memory/facts' in memory_js
    # The knowledge module must not invent financial numbers client-side.
    assert 'toFixed(' not in memory_js
