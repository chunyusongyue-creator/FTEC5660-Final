"""Regression coverage for revised workspace, Wiki, UI and unbounded round controls."""
import concurrent.futures,datetime as dt,io,os,threading,time,uuid,zipfile
from pathlib import Path
from datetime import datetime,timezone
import pytest
from fastapi.testclient import TestClient
from src.agentic import store
from src.agentic.workflow import Investigation,reject

# Approval stamps the wall clock, and reuse requires approved_at <= as_of.
# A fixed as_of silently stops working once the machine clock passes it, so
# derive it instead of hardcoding a date.
AS_OF = (dt.date.today() + dt.timedelta(days=1)).isoformat()

@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path,monkeypatch):
    monkeypatch.setattr(store,'RUN_DB',tmp_path/'runtime.db')
    store.init()
    yield

@pytest.fixture
def client():
    from app import app
    return TestClient(app)


def test_caller_can_request_more_than_five_rounds():
    report=Investigation().run('000333',2025,AS_OF,max_rounds=7)
    # Seven is a permitted budget; the run is allowed to stop earlier.
    assert 1 <= report['metadata']['rounds_completed'] <= 7
    assert report['metadata']['early_stop_reason']
    assert len(report['reflection_rounds'])==report['metadata']['rounds_completed']
    assert len(store.get_reflections(report['run_id']))==report['metadata']['rounds_completed']


def test_approved_wiki_reused_only_with_exact_sources_and_pit():
    scope=str(uuid.uuid4());engine=Investigation()
    first=engine.run('000333',2025,AS_OF,max_rounds=1,workspace_id=scope)
    primary=first['claims'][0]
    assert primary['verification_status']=='SUPPORTED'
    assert store.wiki_lookup(primary['wiki_signature'],AS_OF,scope) is None
    # Every independently verified claim (numeric support *or* an explained
    # difference) must be approved for the whole candidate set to be reusable,
    # so reuse still requires explicit human approval per claim.
    approved=[store.approve(first['run_id'],c['claim_id'])
              for c in first['claims']
              if c['verification_status'] in ('SUPPORTED','EXPLAINED_DIFFERENCE')]
    assert approved and all(a['wiki_entry_saved'] for a in approved)
    assert len(store.list_wiki(workspace_id=scope))==len(approved)
    assert store.wiki_lookup(primary['wiki_signature'],'2024-12-31',scope) is None
    assert store.wiki_lookup(primary['wiki_signature'],AS_OF,str(uuid.uuid4())) is None
    reused=engine.run('000333',2025,AS_OF,max_rounds=19,workspace_id=scope)
    assert reused['metadata']['wiki_reused_claim_count']==len(approved)
    assert reused['metadata']['rounds_completed']==0
    assert reused['claims'][0]['reused_from_wiki']['source_run']==first['run_id']
    assert reused['claims'][0]['explanation_status']=='INSUFFICIENT'
    assert engine.run('000333',2025,AS_OF,max_rounds=1,workspace_id=str(uuid.uuid4()))['metadata']['wiki_reused_claim_count']==0


def test_two_parallel_sessions_have_private_history_and_download(client):
    a,b=str(uuid.uuid4()),str(uuid.uuid4())
    def do_run(scope):
        return client.post('/api/investigate',headers={'X-Workspace-ID':scope},json={
           'company':'000333','year':2025,'as_of_date':AS_OF,'mode':'offline','max_rounds':1})
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(do_run,(a,b)))
    assert all(x.status_code==200 for x in responses)
    ar,br=(r.json()['run_id'] for r in responses)
    assert ar!=br
    runs_a=client.get('/api/runs',headers={'X-Workspace-ID':a}).json()['runs']
    runs_b=client.get('/api/runs',headers={'X-Workspace-ID':b}).json()['runs']
    assert {x['run_id'] for x in runs_a}=={ar}
    assert {x['run_id'] for x in runs_b}=={br}
    assert client.get('/api/runs/'+br,headers={'X-Workspace-ID':a}).status_code==404
    assert client.get('/api/runs/'+br+'/export',headers={'X-Workspace-ID':a}).status_code==404
    assert client.get('/api/runs/'+br+'/traces',headers={'X-Workspace-ID':a}).status_code==404
    assert client.get('/api/runs/'+br+'/download',headers={'X-Workspace-ID':a}).status_code==404
    archive=client.get('/api/history/download',headers={'X-Workspace-ID':a})
    assert archive.status_code==200
    with zipfile.ZipFile(io.BytesIO(archive.content)) as z:
        assert 'runs/'+ar+'.json' in z.namelist()
        assert 'runs/'+br+'.json' not in z.namelist()


def test_wiki_approval_visible_only_in_owner_workspace(client):
    a,b=str(uuid.uuid4()),str(uuid.uuid4())
    first=client.post('/api/investigate',headers={'X-Workspace-ID':a},json={
        'company':'000333','year':2025,'as_of_date':AS_OF,'mode':'offline','max_rounds':1}).json()
    claim=first['claims'][0]['claim_id']
    res=client.post(f'/api/runs/{first["run_id"]}/claims/{claim}/approve',
       headers={'X-Workspace-ID':a},json={})
    assert res.status_code==200,res.text
    wiki_id=res.json()['wiki_id']
    assert len(client.get('/api/wiki',headers={'X-Workspace-ID':a}).json()['entries'])==1
    assert client.get('/api/wiki',headers={'X-Workspace-ID':b}).json()['entries']==[]
    assert client.get('/api/wiki/'+wiki_id,headers={'X-Workspace-ID':b}).status_code==404
    assert client.get('/api/wiki/'+wiki_id+'/download',headers={'X-Workspace-ID':a}).status_code==200


def test_async_job_progress_and_stop_when_requested(client):
    scope=str(uuid.uuid4())
    result=client.post('/api/investigations/start',headers={'X-Workspace-ID':scope},json={
       'company':'000333','year':2025,'as_of_date':AS_OF,'mode':'offline','max_rounds':6})
    assert result.status_code==202,result.text
    run_id=result.json()['run_id']
    for _ in range(300):
        status=client.get('/api/runs/'+run_id+'/status',headers={'X-Workspace-ID':scope}).json()
        if status['status'] not in ('QUEUED','RUNNING'):break
        time.sleep(.025)
    assert status['status']=='PENDING_HUMAN_REVIEW',status
    report=client.get('/api/runs/'+run_id,headers={'X-Workspace-ID':scope}).json()
    assert 1 <= report['metadata']['rounds_completed'] <= 6
    assert report['metadata']['early_stop_reason']
    assert status['current_round']>=1


def test_atomic_review_version_reservation_prevents_collision():
    r=Investigation().run('000333',2025,AS_OF,max_rounds=1)
    run_id=r['run_id'];claim_id=r['claims'][0]['claim_id']
    def do_reject(event_id):
        try:
            return reject(run_id,claim_id,'Second source check',event_id)['report']['version']
        except RuntimeError:return 'BUSY'
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        result=list(pool.map(do_reject,('review-a','review-b')))
    versions=[x for x in result if isinstance(x,int)]
    assert versions and len(versions)==len(set(versions))
    assert store.get_report(run_id,1)==r


def test_default_english_and_ui_translation_dictionary(client):
    page=client.get('/').text
    assert '<html lang="en">' in page
    assert 'Company Research' in page
    assert 'data-i18n="nav_investigation"' in page
    assert 'data-label-zh="公司研究"' in page
    js=client.get('/static/i18n.js').text
    assert "nav_overview:'Financial Overview'" in js
    assert "nav_overview:'财务总览'" in js
    assert "metric_revenue:'营业收入'" in js
    assert 'language' in js


def test_upload_database_snapshot_is_workspace_scoped(tmp_path,monkeypatch):
    # Avoid keeping temporary 13MB copied databases in the distributed original.
    from src.agentic import data_scope
    monkeypatch.setattr(store,'ROOT',tmp_path)
    monkeypatch.setattr(data_scope.store,'DATA_DB',Path(__file__).resolve().parents[1]/'data/processed/research.db')
    a,b=str(uuid.uuid4()),str(uuid.uuid4())
    pa=data_scope.workspace_data_db(a,create=True)
    pb=data_scope.workspace_data_db(b,create=True)
    assert pa!=pb and pa.is_file() and pb.is_file()
    assert data_scope.workspace_data_db(a)==pa
    import sqlite3
    with sqlite3.connect(pa) as db:
        db.execute('CREATE TABLE IF NOT EXISTS workspace_only(value TEXT)')
        db.execute('INSERT INTO workspace_only VALUES (?)',('A',))
    with sqlite3.connect(pb) as db:
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE name='workspace_only'").fetchone()[0]==0


def test_existing_approvals_are_readable_as_legacy_method_only():
    original=Investigation().run('000333',2025,AS_OF,max_rounds=1)
    store.approve(original['run_id'],original['claims'][0]['claim_id'])
    with store.conn() as db:
        db.execute('DELETE FROM wiki_entries')
    imported=store.list_wiki()
    assert len(imported)==1
    assert imported[0]['kind']=='HISTORICAL_REVIEWED_METHOD'
    assert imported[0]['signature'].startswith('legacy:')
    assert store.wiki_lookup(original['claims'][0]['wiki_signature'],AS_OF) is None


def test_user_cancel_preserves_a_stopped_report():
    run_id=store.create_run('000333',2025,AS_OF,'offline',35)
    store.cancel(run_id)
    report=Investigation().run('000333',2025,AS_OF,max_rounds=35,run_id=run_id,version=1)
    assert report['status']=='CANCELLED'
    assert report['metadata']['rounds_completed']==0
    assert store.get_report(run_id,1)['status']=='CANCELLED'
