"""End-to-end assertions use actual shipped financial facts, without claiming human ground truth."""
import io,json,os,sqlite3,uuid
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from src.agentic import finance,store
from src.agentic.workflow import Investigation,reject,_verify_claim
from src.agentic.tools import Context,ToolRegistry

CUTOFF='2026-12-03'

@pytest.fixture(autouse=True)
def isolate_runs(tmp_path,monkeypatch):
    # Runtime DB becomes disposable for each test. Actual source DB remains read-only.
    path=tmp_path/'runtime.sqlite'
    monkeypatch.setattr(store,'RUN_DB',path)
    store.init(path)
    yield

@pytest.fixture
def client():
    from app import app
    return TestClient(app)

def test_original_data_is_present():
    with finance.dbconn() as db:
        assert db.execute('SELECT count(*) FROM filings').fetchone()[0]==11
        assert db.execute('SELECT count(*) FROM facts').fetchone()[0]==126
        assert db.execute('SELECT count(*) FROM chunks').fetchone()[0]==5939

def test_all_facts_source_link_back_to_visible_pdf_chunk():
    with finance.dbconn() as db:
        facts=[dict(x) for x in db.execute('SELECT a.*,f.company,f.published_at FROM facts a JOIN filings f ON f.id=a.filing_id')]
    for f in facts:
        e=finance.source_evidence(f['source_id'],f['company'],f['published_at'])
        assert e is not None
        assert e['filing_id']==f['filing_id']
        assert str(int(f['raw_value'])) in e['text'].replace(',','').replace(' ','').replace('\n','')

def test_as_of_blocks_future_source_filing_and_fact():
    assert finance.visible_filings('000333','2024-03-27')==[]
    assert finance.fact_series('000333','revenue','2024-03-27')==[]
    assert finance.screen('000333',2025,'2025-12-31')['filing'] is None
    assert finance.compare_versions('000333','revenue',2025,'2025-12-31')['versions']==[]

def test_financial_growth_is_stable_and_provenance_complete():
    result=finance.screen('000333',2025,CUTOFF)
    assert result['rules'][0]['status']=='REVIEW_REQUIRED'
    assert 0.23<result['rules'][0]['gap']<0.25
    assert all(x and x['source_id'] and x['page'] for x in result['rules'][0]['inputs'])
    assert result['ratios']['cash_to_revenue']>0

def test_retrieval_pit_and_source_link():
    q=finance.retrieve('000333','营业收入',CUTOFF,metric='revenue',top_k=3)
    assert len(q)>=1
    assert all(r['published_at']<=CUTOFF for r in q)
    assert finance.retrieve('000333','营业收入','2024-03-27')==[]

def test_tool_rejects_model_attempt_to_override_context():
    r=ToolRegistry(Context('test',1,1,'000333',2025,CUTOFF),trace=False)
    with pytest.raises(ValueError):r.call('search_filings',{'company':'002594'})
    with pytest.raises(ValueError):r.call('get_financial_series',{'metric':'nonexistent'})
    with pytest.raises(ValueError):r.call('retrieve_evidence',{'query':'x'})

def test_agent_five_rounds_and_independent_verification():
    report=Investigation().run('000333',2025,CUTOFF,max_rounds=5)
    # max_rounds is a budget, not a required count: the run stops when no new
    # executable investigation path remains.
    assert 1 <= report['metadata']['rounds_completed'] <= 5
    assert report['metadata']['early_stop_reason']
    assert len(report['reflection_rounds'])==report['metadata']['rounds_completed']
    assert report['claims']
    assert report['claims'][0]['verification_status']=='SUPPORTED'
    assert report['claims'][0]['explanation_status']=='INSUFFICIENT'
    assert store.get_report(report['run_id'])['version']==1
    traces=store.get_traces(report['run_id'])
    assert {t['actor'] for t in traces}=={'Investigator','Verifier'}
    assert len(store.get_reflections(report['run_id']))==report['metadata']['rounds_completed']
    stats=report['evidence_registry']['statistics']
    assert stats['literal_match_count']==stats['total']
    assert stats['traceable_percent']==100.0
    assert f"{stats['literal_match_count']}/{stats['total']}" in report['final_report_markdown']
    assert 'digit-literal source match' in report['final_report_markdown']
    unresolved_section = report['final_report_markdown'].split('## Unresolved issues')[1]\
        .split('## Analyst review')[0]
    # A numeric SUPPORTED result with an insufficient causal explanation stays open.
    assert report['claims'][0]['claim_id'] in unresolved_section
    assert 'causal' in unresolved_section

def test_verifier_recalculates_even_if_investigator_hint_corrupted():
    summary=finance.screen('000333',2025,CUTOFF)
    rule=summary['rules'][0]
    cand={'claim_id':'fake-claim','rule':rule['rule'],'title':rule['label'],'candidate_type':'RULE_ALERT',
          'threshold':.99,'formula':'tampered formula', 'inputs':[]}
    checked=_verify_claim(cand,'000333',2025,CUTOFF,store.DATA_DB)
    assert checked['verification_status']=='CONTRADICTED'
    assert len(checked['supporting_evidence'])==4

def test_report_versioning_and_idempotent_rejection():
    e=Investigation();old=e.run('000333',2025,CUTOFF,max_rounds=1)
    run_id=old['run_id'];claim=old['claims'][0]['claim_id'];event='review-test-001'
    newer=reject(run_id,claim,'re-check normalization',event,e)['report']
    assert newer['version']==2
    assert store.get_report(run_id,1)==old
    assert store.get_report(run_id,2)==newer
    repeated=reject(run_id,claim,'ignored repeated event',event,e)['report']
    assert repeated==newer
    assert len(store.reviews(run_id))==1
    assert newer['as_of_date']==old['as_of_date']

def test_memory_needs_approval_and_contains_only_method():
    report=Investigation().run('000333',2025,CUTOFF,max_rounds=1)
    claim=report['claims'][0]
    assert store.memories(claim['rule'],CUTOFF)==[]
    res=store.approve(report['run_id'],claim['claim_id'],request_id='approved-1')
    assert res['memory_method_only']
    assert store.approve(report['run_id'],claim['claim_id'],request_id='approved-1')['event_id']=='approved-1'
    with store.conn() as db:
        mem=[dict(x) for x in db.execute('SELECT * FROM memories')]
    assert len(mem)==1
    assert '456451731' not in json.dumps(mem)
    # A memory approved today must never be used in an older hypothetical PIT run.
    assert store.memories(claim['rule'],'2024-12-31')==[]

def test_no_key_no_fake_deepseek(monkeypatch,tmp_path):
    """A missing key must fail loudly; no offline fallback may impersonate DeepSeek.

    The check is made hermetic: ``DeepSeek`` loads ``ROOT/.env`` itself, so a
    developer machine that legitimately has a key configured would otherwise
    defeat the test. Pointing ROOT at an empty directory reproduces a machine
    with no configuration at all.
    """
    monkeypatch.delenv('DEEPSEEK_API_KEY',raising=False)
    monkeypatch.setattr(store,'ROOT',tmp_path)
    with pytest.raises(RuntimeError,match='DEEPSEEK_API_KEY'):
        Investigation().run('000333',2025,CUTOFF,mode='deepseek')

def test_fastapi_health_dashboard_html(client):
    h=client.get('/api/health');assert h.status_code==200
    assert h.json()['filings']==11
    page=client.get('/');assert page.status_code==200
    assert 'Company Research' in page.text
    assert 'data-tab="investigation"' in page.text
    r=client.get('/api/dashboard',params={'as_of_date':CUTOFF,'year':2025});assert r.status_code==200
    assert len(r.json()['companies'])==3

def test_api_investigate_and_claim_export(client):
    r=client.post('/api/investigate',json={'company':'000333','year':2025,'as_of_date':CUTOFF,'mode':'offline','max_rounds':1})
    assert r.status_code==200,r.text
    item=r.json();claim=item['claims'][0]
    get=client.get('/api/runs/'+item['run_id']);assert get.status_code==200
    assert get.json()['claims'][0]['claim_id']==claim['claim_id']
    exported=client.get('/api/runs/'+item['run_id']+'/export?format=csv')
    assert exported.status_code==200 and 'claim_id' in exported.text
    ev=client.get('/api/evidence',params={'source_id':claim['supporting_evidence'][0]['source_id'],'company':'000333','as_of_date':CUTOFF})
    assert ev.status_code==200
    pdf=client.get('/api/filings/'+claim['supporting_evidence'][0]['filing_id']+'/pdf',params={'as_of_date':CUTOFF})
    assert pdf.status_code==200 and pdf.content.startswith(b'%PDF')

def test_whatif_does_not_mutate_source_db(client):
    with finance.dbconn() as db:n=db.execute('SELECT count(*) FROM facts').fetchone()[0]
    r=client.post('/api/whatif',json={'company':'000333','year':2025,'as_of_date':CUTOFF,'threshold':1.0})
    assert r.status_code==200
    j=r.json();assert j['simulation'] and not j['persisted_to_facts']
    assert j['baseline'][0]['status']=='REVIEW_REQUIRED'
    assert j['scenario'][0]['status']=='PASS'
    with finance.dbconn() as db:assert db.execute('SELECT count(*) FROM facts').fetchone()[0]==n

def test_watchlist_idempotent_and_no_unexpected_history(client):
    assert client.post('/api/watchlist',json={'company':'000333','added_at':CUTOFF}).status_code==200
    x=client.post('/api/watchlist/scan?as_of_date='+CUTOFF).json()
    assert x['new_events']==0
    y=client.post('/api/watchlist/scan?as_of_date='+CUTOFF).json()
    assert y['new_events']==0

def test_upload_rejects_invalid_pdf(client):
    r=client.post('/api/filings/upload',files={'file':('bad.pdf',b'not a pdf','application/pdf')},
      data={'company':'000333','report_year':'2025','kind':'correction','published_at':CUTOFF})
    assert r.status_code==415

def test_compare_results_have_real_sources():
    c=finance.compare_versions('000333','revenue',2024,CUTOFF)
    assert len(c['versions'])>=2
    assert c['comparisons']
    assert all(x['before']['source_id'] and x['after']['source_id'] for x in c['comparisons'])

def test_evidence_graph_and_version_diff_api(client):
    first=client.post('/api/investigate',json={'company':'000333','year':2025,
          'as_of_date':CUTOFF,'mode':'offline','max_rounds':1}).json()
    claim=first['claims'][0]
    graph=client.get('/api/runs/'+first['run_id']+'/graph').json()
    assert any(x['relation']=='SUPPORTED_BY_PRIMARY_SOURCE' for x in graph['edges'])
    assert all(x['from'] and x['to'] for x in graph['edges'])
    resp=client.post('/api/runs/'+first['run_id']+'/claims/'+claim['claim_id']+'/reject',json={
        'reason':'Recheck original reporting scope','event_id':'repeat-001'})
    assert resp.status_code==200,resp.text
    assert resp.json()['report']['version']==2
    diff=client.get('/api/runs/'+first['run_id']+'/diff?from_version=1&to_version=2')
    assert diff.status_code==200 and diff.json()['same_cutoff']
    changes={c['claim_id']:c for c in diff.json()['status_changes']}
    revenue=next(c for c in first['claims'] if c['rule']=='revenue_cashflow')
    assert changes[revenue['claim_id']]['old_evidence_count']>=4


def test_curated_fact_cannot_mutate_original_annual_facts():
    from src.agentic.curation import register
    with finance.dbconn() as db:
        row=db.execute('''SELECT f.id,a.source_id FROM facts a JOIN filings f ON f.id=a.filing_id
                    WHERE f.company='000333' LIMIT 1''').fetchone()
    with pytest.raises(ValueError,match='Only newly uploaded correction'):
        register(row['id'],row['source_id'],'revenue',2025,1000,'CNY_thousand',confirmed=True)
    with pytest.raises(ValueError,match='Manual analyst confirmation'):
        register(row['id'],row['source_id'],'revenue',2025,1000,'CNY_thousand',confirmed=False)


def test_deepseek_function_call_protocol_simulator(monkeypatch):
    """Test function message pairing with fake provider messages; NOT evidence of live paid API."""
    from types import SimpleNamespace as N
    from src.agentic.model import DeepSeek
    agent=DeepSeek.__new__(DeepSeek)
    request_history=[]
    def fake(messages,tools=None,response_format=None):
        request_history.append(messages)
        if len(request_history)==1:
            return N(content='',tool_calls=[N(id='toolcall-1',function=N(name='search_filings',arguments='{"report_year":2025}'))])
        return N(content='Checked the available contemporaneous filings.',tool_calls=[])
    monkeypatch.setattr(agent,'call',fake)
    reg=ToolRegistry(Context('mock-run',1,1,'000333',2025,CUTOFF),trace=False)
    outcome=agent.tool_investigate('Gather contemporaneous evidence','Find latest filing',reg,max_calls=3)
    assert outcome['calls'][0]['status']=='OK'
    second=request_history[1]
    assert second[-2]['tool_calls'][0]['id']=='toolcall-1'
    assert second[-1]['role']=='tool' and second[-1]['tool_call_id']=='toolcall-1'
