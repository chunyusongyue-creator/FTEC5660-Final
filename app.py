"""AlphaResearch FastAPI dashboard: local-first, transparent offline/DeepSeek modes."""
from __future__ import annotations
import csv,io,json,os,hashlib,shutil,uuid,re,zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Literal
from fastapi import FastAPI,HTTPException,UploadFile,File,Form,Query
from fastapi.responses import FileResponse,StreamingResponse,HTMLResponse,JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi import Request
from pydantic import BaseModel,Field
from dotenv import load_dotenv
# Apply local configuration before importing modules that resolve database paths.
load_dotenv(Path(__file__).resolve().parent / ".env")
from src.agentic import finance,store,company_report,memory,retrieval
from src.finance import model as finance_model
from src.finance import screening as financial_screening
from src.agentic import review as financial_review
from src.agentic import supplement as financial_supplement
from src.agentic import live_runs as financial_live
from src.finance import external_source as financial_external
from src.finance import ai_assumptions as financial_ai
from src.finance import modes as financial_modes
from src.agentic.data_scope import workspace_data_db
from src.agentic.workflow import Investigation,reject

ROOT=Path(__file__).resolve().parent
app=FastAPI(title='AlphaResearch AI',description='Evidence-first A-share financial investigation and human review',version='1.1.0')
app.mount('/static',StaticFiles(directory=str(ROOT/'web/static')),name='static')
templates=Jinja2Templates(directory=str(ROOT/'web/templates'))
store.init()
# Each job has private in-memory state plus run_id-scoped SQLite persistence.
# The pool bounds simultaneous workers, NOT the number of reflection rounds.
JOBS = ThreadPoolExecutor(max_workers=4,thread_name_prefix='alpha-investigation')

def workspace(request:Request):
    identifier=request.headers.get('X-Workspace-ID','default')
    if identifier!='default' and not re.fullmatch(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}',identifier):
        raise HTTPException(400,'Invalid workspace ID')
    return identifier

def require_run(run_id:str,request:Request):
    row=store.load_run(run_id)
    if not row or row['workspace_id']!=workspace(request):
        raise HTTPException(404,'Investigation not found in this workspace')
    return row

def submit_job(run_id:str,body):
    try:
        store.update_status(run_id,'RUNNING')
        Investigation().run(body.company,body.year,str(body.as_of_date),body.mode,
             body.max_rounds,run_id=run_id,version=1,
             workspace_id=store.load_run(run_id)['workspace_id'],
             adaptive_stop=getattr(body,'adaptive_stop',False),
             patience=getattr(body,'patience',2))
    except Exception as exc:
        store.update_status(run_id,'FAILED',error=str(exc)[:500])

class InvestigationInput(BaseModel):
    company: Literal['000333','000651','002594']
    year:int=Field(ge=2023,le=2025)
    as_of_date:date
    mode:Literal['offline','deepseek']='offline'
    max_rounds:int=Field(default=5,ge=1)
    #: Stop before the requested depth when a round can add no further evidence.
    adaptive_stop:bool=False
    #: Consecutive unproductive rounds tolerated before stopping.
    patience:int=Field(default=2,ge=1,le=20)
class ThresholdInput(BaseModel):
    company:Literal['000333','000651','002594']
    year:int=Field(ge=2023,le=2025)
    as_of_date:date
    threshold:float=Field(default=.2,ge=0,le=1)
class ChallengeInput(BaseModel):
    reason:str=Field(default='',max_length=1000)
    event_id:str|None=Field(default=None,max_length=100)
class ApprovalInput(BaseModel):
    event_id:str|None=Field(default=None,max_length=100)
class WatchInput(BaseModel):
    company:Literal['000333','000651','002594']
    added_at:date

@app.get('/',response_class=HTMLResponse)
def home(request:Request):return templates.TemplateResponse(request,'index.html',{'companies':finance.COMPANIES})
@app.get('/api/health')
def health():
    with finance.dbconn() as db:
        n=db.execute('SELECT count(*) FROM filings').fetchone()[0]
    return {'status':'ok','filings':n,'deepseek_configured':bool(os.getenv('DEEPSEEK_API_KEY')),
            'offline_mode_is_not_llm':True,'max_reflection_rounds':None}
@app.get('/api/companies')
def companies():return {'companies':[{'code':c,'name':n} for c,n in finance.COMPANIES.items()]}
@app.get('/api/dashboard')
def dashboard(request:Request,as_of_date:date,year:int=Query(default=2025,ge=2023,le=2025)):
    return {'as_of_date':str(as_of_date),'year':year,'companies':finance.cross_company(str(as_of_date),year,path=workspace_data_db(workspace(request))),
      'notes':['Annual comparisons use one reporting scope per filing.','Values extracted from source PDFs remain subject to independent value audit.',
               'Alerts indicate screening thresholds, not fraud or investment decisions.']}
@app.post('/api/screen')
def screen(body:ThresholdInput,request:Request):
    try:return finance.screen(body.company,body.year,str(body.as_of_date),body.threshold,path=workspace_data_db(workspace(request)))
    except ValueError as e:raise HTTPException(422,str(e))
@app.post('/api/whatif')
def whatif(body:ThresholdInput,request:Request):
    try:
        db_path=workspace_data_db(workspace(request))
        base=finance.screen(body.company,body.year,str(body.as_of_date),.2,path=db_path)
        alternative=finance.screen(body.company,body.year,str(body.as_of_date),body.threshold,path=db_path)
        return {'simulation':True,'persisted_to_facts':False,'baseline':base['rules'],'scenario':alternative['rules'],
                'scenario_threshold':body.threshold,'as_of_date':str(body.as_of_date),
                'warning':'Threshold-only scenario. Original financial facts are not altered.'}
    except ValueError as e:raise HTTPException(422,str(e))
@app.get('/api/compare')
def compare(request:Request,company:Literal['000333','000651','002594'],metric:str,financial_year:int,as_of_date:date):
    try:return finance.compare_versions(company,metric,financial_year,str(as_of_date),path=workspace_data_db(workspace(request)))
    except ValueError as e:raise HTTPException(422,str(e))
@app.post('/api/investigate')
def investigate(body:InvestigationInput,request:Request):
    try:return Investigation().run(body.company,body.year,str(body.as_of_date),body.mode,
                                   body.max_rounds,workspace_id=workspace(request),
                                   adaptive_stop=body.adaptive_stop,patience=body.patience)
    except (ValueError,RuntimeError) as e:raise HTTPException(422,str(e))
    except Exception as e:
        # Live request failures must be visible; no pretending an LLM completed a run.
        raise HTTPException(502,'Agent request failed: '+str(e)[:350])
@app.post('/api/investigations/start',status_code=202)
def start_investigation(body:InvestigationInput,request:Request):
    if body.mode=='deepseek' and not os.getenv('DEEPSEEK_API_KEY'):
        raise HTTPException(422,'DeepSeek API key has not been configured')
    run_id=store.create_run(body.company,body.year,str(body.as_of_date),body.mode,
                            body.max_rounds,workspace_id=workspace(request),status='QUEUED')
    JOBS.submit(submit_job,run_id,body)
    return {'run_id':run_id,'status':'QUEUED','max_rounds':body.max_rounds}

@app.get('/api/runs/{run_id}/status')
def investigation_status(run_id:str,request:Request):
    r=require_run(run_id,request)
    return {'run_id':run_id,'status':r['status'],'current_round':r['current_round'],
            'requested_rounds':r['max_rounds'],'cancel_requested':bool(r['cancel_requested']),
            'last_version':r['last_version'],'error':r['error']}

@app.post('/api/runs/{run_id}/cancel')
def cancel_investigation(run_id:str,request:Request):
    r=require_run(run_id,request)
    if r['status'] not in ('QUEUED','RUNNING'):
        raise HTTPException(409,'Only queued/running investigations can be cancelled')
    return store.cancel(run_id)

@app.get('/api/wiki')
def get_wiki(request:Request,limit:int=Query(default=100,ge=1,le=1000)):
    return {'entries':store.list_wiki(limit,workspace_id=workspace(request))}

@app.get('/api/wiki/{wiki_id}')
def wiki_detail(wiki_id:str,request:Request):
    item=store.get_wiki(wiki_id,workspace_id=workspace(request))
    if not item:raise HTTPException(404,'Wiki entry not found in workspace')
    return item

@app.get('/api/wiki/{wiki_id}/download')
def download_wiki(wiki_id:str,request:Request):
    item=wiki_detail(wiki_id,request)
    return StreamingResponse(iter([json.dumps(item,ensure_ascii=False,indent=2).encode('utf-8-sig')]),
         media_type='application/json',headers={'Content-Disposition':f'attachment; filename="wiki-{wiki_id}.json"'})

@app.get('/api/history/download')
def download_history(request:Request):
    # Include all stored report versions and evidence/traces, scoped to this workspace.
    items=store.list_runs(1000,workspace_id=workspace(request))
    file=io.BytesIO()
    with zipfile.ZipFile(file,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('manifest.json',json.dumps({'count':len(items),'runs':[r['run_id'] for r in items]},indent=2))
        for item in items:
            history=store.export_history(item['run_id'])
            archive.writestr('runs/'+item['run_id']+'.json',json.dumps(history,ensure_ascii=False,indent=2))
        wiki=store.list_wiki(1000,workspace_id=workspace(request))
        archive.writestr('wiki/index.json',json.dumps(wiki,ensure_ascii=False,indent=2))
    file.seek(0)
    return StreamingResponse(file,media_type='application/zip',
       headers={'Content-Disposition':'attachment; filename="alpharesearch-workspace-history.zip"'})

@app.get('/api/runs/{run_id}/download')
def download_run(run_id:str,request:Request):
    require_run(run_id,request)
    history=store.export_history(run_id)
    return StreamingResponse(iter([json.dumps(history,ensure_ascii=False,indent=2).encode('utf-8-sig')]),
      media_type='application/json',headers={'Content-Disposition':f'attachment; filename="run-{run_id}-full.json"'})

@app.get('/api/runs')
def runs(request:Request):return {'runs':store.list_runs(workspace_id=workspace(request))}

# --------------------------------------------------------------------------- #
# Human-governed financial review pipeline (Midea 000333 only)
# --------------------------------------------------------------------------- #

class ReviewCreateInput(BaseModel):
    company:str='000333'
    as_of_date:str|None=None
    years:list[int]|None=None
    run_id:str|None=None

class ReviewInvestigateInput(BaseModel):
    mode:Literal['offline','deepseek']='offline'
    confirm_paid:bool=False
    max_rounds:int=Field(default=2,ge=1,le=6)
    challenge:str=''

class ReviewOverrideInput(BaseModel):
    kind:Literal['SOURCE_BACKED','ANALYST_ASSUMPTION']
    metric:str
    fiscal_year:int|None=None
    new_value:float
    reason:str
    source_page:int|None=None
    source_note:str|None=None
    reviewer:str

class ReviewDecisionInput(BaseModel):
    decision:Literal['ACCEPT','CORRECT','FURTHER']
    reviewer:str
    confirmation:dict=Field(default_factory=dict)

class ReviewModelInput(BaseModel):
    assumptions:dict[str,float|dict[str,float]]=Field(default_factory=dict)

def _review_error(exc:Exception)->HTTPException:
    if isinstance(exc,KeyError):return HTTPException(404,str(exc.args[0] if exc.args else exc))
    if isinstance(exc,PermissionError):return HTTPException(403,str(exc))
    if isinstance(exc,ValueError):return HTTPException(422,str(exc))
    return HTTPException(500,str(exc)[:300])

@app.get('/api/review/data')
def review_data(request:Request):
    """Stage 1 data review table: every extracted field with its source."""
    try:return financial_screening.data_review('000333',store.DATA_DB)
    except Exception as exc:raise _review_error(exc)

@app.get('/api/review/sessions')
def review_sessions(request:Request):
    return {'sessions':financial_review.list_sessions(workspace(request))}

@app.post('/api/review/sessions')
def review_create(request:Request,body:ReviewCreateInput):
    run=None
    if body.run_id:
        run=require_run(body.run_id,request)
    try:
        return financial_review.create_session(
            workspace(request),
            company=(run['company'] if run else body.company),
            as_of_date=(run['as_of_date'] if run else body.as_of_date),
            years=body.years,
            data_path=str(workspace_data_db(workspace(request),create=True)),
            run_id=body.run_id)
    except Exception as exc:raise _review_error(exc)

@app.get('/api/review/datasets')
def review_datasets(request:Request):
    """Reviewed sessions plus the sample, with an explicit model-readiness verdict."""
    workspace_id=workspace(request)
    datasets=financial_review.datasets(workspace_id)
    return {'workspace_id':workspace_id,'datasets':datasets,
            'note':('Only MODEL_READY datasets contain a complete, human-accepted '
                    'financial input. A session that is still under review cannot be '
                    'used as formal model input.')}

@app.get('/api/review/sessions/{session_id}')
def review_get(request:Request,session_id:str):
    try:
        session=financial_review.get_session(session_id,workspace(request))
        # The quality scorecard travels with the session so a single request renders
        # the whole page, including after a restart.
        session['quality']=financial_supplement.model_quality(session)
        return session
    except Exception as exc:raise _review_error(exc)

@app.post('/api/review/sessions/{session_id}/investigate')
def review_investigate(request:Request,session_id:str,body:ReviewInvestigateInput):
    try:
        return financial_review.start_investigation(session_id,workspace(request),
            body.mode,body.confirm_paid,body.max_rounds,body.challenge)
    except Exception as exc:raise _review_error(exc)

@app.post('/api/review/sessions/{session_id}/overrides')
def review_override(request:Request,session_id:str,body:ReviewOverrideInput):
    try:
        return financial_review.add_override(session_id,workspace(request),
            body.model_dump(),body.reviewer)
    except Exception as exc:raise _review_error(exc)

@app.post('/api/review/sessions/{session_id}/verify')
def review_verify(request:Request,session_id:str,body:ReviewDecisionInput):
    try:
        result=financial_review.verify_overrides(session_id,workspace(request),body.reviewer)
        return result['session']
    except Exception as exc:raise _review_error(exc)

@app.post('/api/review/sessions/{session_id}/decision')
def review_decide(request:Request,session_id:str,body:ReviewDecisionInput):
    try:
        return financial_review.decide(session_id,workspace(request),body.decision,
            body.reviewer,body.confirmation)
    except Exception as exc:raise _review_error(exc)

@app.post('/api/review/sessions/{session_id}/model')
def review_model(request:Request,session_id:str,body:ReviewModelInput):
    try:
        assumptions=_validate_assumptions(body.assumptions)
        return financial_review.generate_model(session_id,workspace(request),
            assumptions or None,
            require_ai_review=(os.environ.get('ALPHA_REQUIRE_AI_REVIEW','1')!='0'))
    except PermissionError as exc:
        try:info=json.loads(str(exc))
        except Exception:info={'code':'AI_REVIEW_REQUIRED','reasons':[str(exc)]}
        raise HTTPException(409,info)
    except HTTPException:raise
    except Exception as exc:raise _review_error(exc)

@app.get('/api/review/sessions/{session_id}/report')
def review_report(request:Request,session_id:str):
    try:
        session=financial_review.get_session(session_id,workspace(request))
        text=financial_review.report_markdown(session)
    except Exception as exc:raise _review_error(exc)
    return StreamingResponse(iter([text]),media_type='text/markdown',
        headers={'Content-Disposition':'attachment; filename="midea-review-report.md"'})

class SupplementUploadInput(BaseModel):
    filing_id:str
    note:str=''
    reviewer:str='analyst'

class ManualEntryInput(BaseModel):
    metric:str
    fiscal_year:int|None=None
    new_value:float
    reason:str
    source_page:int|None=None
    source_note:str|None=None
    reviewer:str='analyst'

class DeclineInput(BaseModel):
    reviewer:str
    reason:str=''
    confirmation:dict=Field(default_factory=dict)

class ImpactInput(BaseModel):
    issue_id:str|None=None
    assumptions:dict[str,float|dict[str,float]]=Field(default_factory=dict)

@app.post('/api/review/sessions/{session_id}/supplements')
def review_supplement(request:Request,session_id:str,body:SupplementUploadInput):
    try:
        return financial_supplement.upload_supplement(session_id,workspace(request),
            body.filing_id,body.note,body.reviewer)
    except Exception as exc:raise _review_error(exc)

@app.post('/api/review/sessions/{session_id}/manual-entry')
def review_manual_entry(request:Request,session_id:str,body:ManualEntryInput):
    try:
        return financial_supplement.manual_entry(session_id,workspace(request),
            body.model_dump(),body.reviewer)
    except Exception as exc:raise _review_error(exc)

@app.post('/api/review/sessions/{session_id}/decline')
def review_decline(request:Request,session_id:str,body:DeclineInput):
    try:
        return financial_supplement.decline_supplement(session_id,workspace(request),
            body.reviewer,body.reason,body.confirmation)
    except Exception as exc:raise _review_error(exc)

@app.get('/api/review/sessions/{session_id}/quality')
def review_quality(request:Request,session_id:str):
    try:
        session=financial_review.get_session(session_id,workspace(request))
        return financial_supplement.model_quality(session)
    except Exception as exc:raise _review_error(exc)

@app.post('/api/review/sessions/{session_id}/impact')
def review_impact(request:Request,session_id:str,body:ImpactInput):
    try:
        session=financial_review.get_session(session_id,workspace(request))
        assumptions=_validate_assumptions(body.assumptions)
        result=financial_supplement.valuation_impact(session,assumptions or None)
        result['issue_id']=body.issue_id
        return result
    except HTTPException:raise
    except Exception as exc:raise _review_error(exc)

@app.get('/api/review/sessions/{session_id}/incomplete-report')
def review_incomplete_report(request:Request,session_id:str):
    try:
        session=financial_review.get_session(session_id,workspace(request))
        if session['status']!='STOPPED_INSUFFICIENT_DATA':
            raise ValueError('The review is not in a stopped state')
        text=financial_supplement.stopped_summary(session)
    except Exception as exc:raise _review_error(exc)
    return StreamingResponse(iter([text]),media_type='text/markdown',
        headers={'Content-Disposition':'attachment; filename="midea-incomplete-review.md"'})

@app.get('/api/review/filings')
def review_filings(request:Request):
    import sqlite3
    source=sqlite3.connect('file:'+str(store.DATA_DB.resolve())+'?mode=ro',uri=True)
    source.row_factory=sqlite3.Row
    try:
        rows=source.execute("SELECT id,company,year,kind,published_at,sha256 FROM filings WHERE company='000333' ORDER BY year DESC").fetchall()
    finally:source.close()
    return {'filings':[dict(row) for row in rows]}

# --------------------------------------------------------------------------- #
# AI forecast assumptions (proposals only; the Python model stays authoritative)
# --------------------------------------------------------------------------- #

class AiInvestigateInput(BaseModel):
    mode:Literal['fixed_demo','uploaded']='fixed_demo'
    as_of:str|None=None
    confirm_paid:bool=False
    max_rounds:int=Field(default=2,ge=1,le=3)

class AiDecideInput(BaseModel):
    mode:Literal['fixed_demo','uploaded']='fixed_demo'
    as_of:str|None=None
    decisions:dict[str,Literal['APPROVED','REJECTED']]

def _ai_context(mode:str,as_of:str|None)->tuple[str,str]:
    company=MODEL_COMPANY
    pit=(financial_modes.DEMO_PIT if mode=='fixed_demo' else (as_of or '2026-12-03'))
    return company,pit

@app.get('/api/model/000333/ai-proposals')
def ai_proposals(mode:Literal['fixed_demo','uploaded']='fixed_demo',as_of:str|None=None):
    company,pit=_ai_context(mode,as_of)
    rows=financial_ai.stored(company,mode,pit,store.DATA_DB)
    return {'company':company,'mode':mode,'research_pit':pit,
            'proposals':rows,'count':len(rows),
            'approved':[row for row in rows if row['approval_status']=='APPROVED'],
            'note':('No AI proposal has been generated yet.' if not rows else
                    'Proposals are not applied until approved.')}

@app.post('/api/model/000333/ai-investigate')
def ai_investigate(body:AiInvestigateInput):
    company,pit=_ai_context(body.mode,body.as_of)
    try:
        result=financial_ai.investigate(company,body.mode,pit,store.DATA_DB,
                                        confirm_paid=body.confirm_paid,
                                        max_rounds=body.max_rounds)
        if result.get('status')=='AI_FAILED':
            # A synchronous provider failure is not a successful prediction. Do not
            # let the UI treat a 200 response as a usable proposal set.
            raise HTTPException(502,{
                'status':'AI_FAILED',
                'reason':result.get('reason','AI provider call failed'),
                'proposals':[],
                'assumptions_unchanged':True,
            })
        return result
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(422,str(exc))
    except Exception as exc:
        raise HTTPException(502,'AI investigation failed: '+str(exc)[:300])

@app.post('/api/model/000333/ai-decide')
def ai_decide(body:AiDecideInput):
    company,pit=_ai_context(body.mode,body.as_of)
    try:
        return financial_ai.decide(company,body.mode,pit,store.DATA_DB,body.decisions)
    except KeyError as exc:
        raise HTTPException(404,str(exc))
    except ValueError as exc:
        raise HTTPException(422,str(exc))

@app.get('/api/model/000333/ai-model')
def ai_model(mode:Literal['fixed_demo','uploaded']='fixed_demo',as_of:str|None=None):
    company,pit=_ai_context(mode,as_of)
    overlay=financial_ai.approved_assumptions(company,mode,pit,store.DATA_DB)
    if not overlay:
        raise HTTPException(409,'No approved AI assumptions for this mode and as-of date')
    try:
        payload=_model_payload(overlay,['base','bull','bear'],pit,mode)
    except ValueError as exc:
        raise HTTPException(422,str(exc))
    payload['assumptions_source']='AI_ASSISTED'
    payload['approved_assumptions']=overlay
    return payload

# --------------------------------------------------------------------------- #
# Live DeepSeek runs and the single external disclosure provider
# --------------------------------------------------------------------------- #

class LiveRunInput(BaseModel):
    company:str='000333'
    year:int=2025
    as_of_date:str|None=None
    max_rounds:int=Field(default=3,ge=1,le=6)
    confirm_paid:bool=False
    challenge:str=''
    session_id:str|None=None

class ExternalSearchInput(BaseModel):
    company:str
    year:int
    kind:Literal['annual','correction']='annual'

class ExternalFetchInput(BaseModel):
    url:str
    company:str
    year:int
    kind:Literal['annual','correction']='annual'
    published_at:str
    confirm_ingest:bool=False

@app.get('/api/live/status')
def live_status():
    return financial_live.api_status()

@app.post('/api/live/investigations')
def live_start(request:Request,body:LiveRunInput):
    try:
        return financial_live.start_live_investigation(
            workspace(request),body.company,body.year,body.as_of_date,
            body.max_rounds,body.confirm_paid,body.challenge,body.session_id,
            data_path=str(workspace_data_db(workspace(request))))
    except PermissionError as exc:raise HTTPException(403,str(exc))
    except RuntimeError as exc:raise HTTPException(409,str(exc))
    except Exception as exc:raise HTTPException(500,str(exc)[:300])

@app.get('/api/live/runs/{run_id}/metrics')
def live_metrics(request:Request,run_id:str):
    try:return financial_live.run_metrics(run_id,workspace(request))
    except KeyError as exc:raise HTTPException(404,str(exc))
    except Exception as exc:raise HTTPException(500,str(exc)[:300])

@app.get('/api/live/compare')
def live_compare(request:Request,run_a:str,run_b:str):
    try:return financial_live.compare_runs(run_a,run_b,workspace(request))
    except KeyError as exc:raise HTTPException(404,str(exc))
    except Exception as exc:raise HTTPException(500,str(exc)[:300])

@app.get('/api/external/provider')
def external_provider():
    return financial_external.status()

@app.post('/api/external/search')
def external_search(body:ExternalSearchInput):
    result=financial_external.search(body.company,body.year,body.kind)
    if result.get('announcements'):
        for item in result['announcements']:
            item['url_checked']=bool(item.get('url'))
    return result

@app.post('/api/external/fetch')
def external_fetch(request:Request,body:ExternalFetchInput):
    if not body.confirm_ingest:
        raise HTTPException(422,'Confirm the ingest before downloading the document')
    fetched=financial_external.fetch_document(body.url)
    if fetched.get('status')!=financial_external.STATUS_DOWNLOADED:
        raise HTTPException(409,fetched.get('error') or 'Download rejected')
    data=fetched['content']
    if not data.startswith(b'%PDF'):
        raise HTTPException(422,'The downloaded file is not a PDF')
    import pymupdf
    try:
        with pymupdf.open(stream=data,filetype='pdf') as document:
            if document.page_count<1 or document.page_count>1500:
                raise ValueError('Invalid page count')
    except Exception:
        raise HTTPException(422,'Damaged or unsupported PDF')
    scope=workspace(request)
    folder=ROOT/'data/uploads'/scope
    folder.mkdir(parents=True,exist_ok=True)
    target=folder/(fetched['sha256']+'.pdf')
    if not target.exists():
        target.write_bytes(data)
    from src.data_engine import DataEngine
    engine=DataEngine(str(workspace_data_db(scope,create=True)))
    try:
        filing_id=engine.ingest(target,body.company,body.year,body.kind,
                                body.published_at)
        engine.db.close()
    except ValueError as exc:
        raise HTTPException(422,str(exc))
    return {'provider':financial_external.PROVIDER_ID,'status':'DOWNLOADED',
            'filing_id':filing_id,'sha256':fetched['sha256'],'bytes':fetched['bytes'],
            'source_url':body.url,
            'warning':'Text indexed only; financial fields still require extraction, '
                      'verification and human review.'}

# --------------------------------------------------------------------------- #
# Financial modelling demo (Midea 000333 only)
# --------------------------------------------------------------------------- #

MODEL_COMPANY = '000333'
MODEL_SCENARIOS = ('base', 'bull', 'bear')

NUMERIC_ASSUMPTIONS = {
    'revenue_growth': (-0.5, 1.0), 'gross_margin': (-0.5, 1.0),
    'opex_ratio': (0.0, 1.0), 'taxes_ratio': (0.0, 0.5),
    'other_operating_ratio': (-0.5, 0.5), 'net_finance_ratio': (-0.5, 0.5),
    'nonop_ratio': (-0.5, 0.5), 'tax_rate': (0.0, 0.6),
    'ar_days': (0.0, 365.0), 'inv_days': (0.0, 365.0), 'ap_days': (0.0, 365.0),
    'capex_ratio': (0.0, 0.5), 'da_ratio': (0.0, 0.5), 'payout_ratio': (0.0, 1.0),
    'net_debt_issue': (-1e9, 1e9),
}
SCALAR_ASSUMPTIONS = {
    'wacc': (0.01, 0.5),
    'terminal_growth': (-0.1, 0.1), 'shares_outstanding': (1e6, 1e12),
    'cash_availability_ratio': (0.0, 1.0),
}


class ModelAssumptionsInput(BaseModel):
    assumptions:dict[str,float|dict[str,float]]=Field(default_factory=dict)
    as_of_date:str|None=None
    mode:Literal['fixed_demo','uploaded']='uploaded'
    scenarios:list[Literal['base','bull','bear']]=Field(
        default_factory=lambda:['base','bull','bear'],max_length=3)

Q4_ASSUMPTIONS=('q4_revenue_growth','q4_gross_margin','q4_net_margin','q4_cfo_margin')


def _validate_assumptions(raw:dict)->dict:
    clean:dict={}
    for key,value in (raw or {}).items():
        if key in Q4_ASSUMPTIONS:
            # Q4 drivers are scalars that act on the anchor year's fourth quarter.
            if not isinstance(value,(int,float)) or isinstance(value,bool):
                raise HTTPException(422,f'{key} must be numeric')
            if not -1.0<=float(value)<=1.0:
                raise HTTPException(422,f'{key} must be between -1 and 1')
            clean[key]=float(value)
            continue
        if key in NUMERIC_ASSUMPTIONS:
            low,high=NUMERIC_ASSUMPTIONS[key]
            if not isinstance(value,dict):
                raise HTTPException(422,f'{key} must be an object of year -> value')
            series={}
            for year,number in value.items():
                if not re.fullmatch(r'20\d{2}',str(year)):
                    raise HTTPException(422,f'{key}: invalid year {year}')
                if not isinstance(number,(int,float)) or isinstance(number,bool):
                    raise HTTPException(422,f'{key}[{year}] must be numeric')
                if not low<=float(number)<=high:
                    raise HTTPException(422,f'{key}[{year}] must be between {low} and {high}')
                series[int(year)]=float(number)
            clean[key]=series
        elif key in SCALAR_ASSUMPTIONS:
            low,high=SCALAR_ASSUMPTIONS[key]
            if not isinstance(value,(int,float)) or isinstance(value,bool):
                raise HTTPException(422,f'{key} must be numeric')
            if not low<=float(value)<=high:
                raise HTTPException(422,f'{key} must be between {low} and {high}')
            clean[key]=float(value)
        else:
            raise HTTPException(422,f'Unknown assumption: {key}')
    return clean

def _model_payload(assumptions:dict|None=None,scenarios=MODEL_SCENARIOS,as_of:str|None=None,
                   mode:str='uploaded')->dict:
    data_path=store.DATA_DB
    return finance_model.run(MODEL_COMPANY,data_path,assumptions=assumptions,
                             scenarios=scenarios,as_of=as_of,mode=mode)

@app.get('/api/model/000333')
def model_defaults(as_of:str|None=None,mode:Literal['fixed_demo','uploaded']='uploaded'):
    """Historical three statements, forecast, DCF and checks for Midea 000333."""
    try:return _model_payload(as_of=as_of,mode=mode)
    except Exception as exc:
        raise HTTPException(500,'Model failed: '+str(exc)[:300])

@app.post('/api/model/000333')
def model_recalculate(body:ModelAssumptionsInput,mode:str|None=None):
    """Deterministic recomputation with user assumptions. No model call, no writes."""
    assumptions=_validate_assumptions(body.assumptions)
    try:return _model_payload(assumptions,body.scenarios or MODEL_SCENARIOS,
                              body.as_of_date,mode or body.mode)
    except HTTPException:raise
    except ValueError as exc:
        # An illegal forecast period is a client error, never a server fault.
        if 'INVALID_FORECAST_PERIOD' in str(exc):raise HTTPException(422,str(exc))
        raise HTTPException(500,'Model failed: '+str(exc)[:300])
    except Exception as exc:
        raise HTTPException(500,'Model failed: '+str(exc)[:300])

@app.get('/api/model/000333/export')
def model_export(format:Literal['json','markdown']='markdown',
                 mode:Literal['fixed_demo','uploaded']='uploaded',
                 as_of:str|None=None):
    # The export must be the same PIT/mode as the page it was requested from.
    payload=_model_payload(as_of=as_of,mode=mode)
    if format=='json':
        body=json.dumps(payload,ensure_ascii=False,indent=1,default=str)
        return StreamingResponse(iter([body]),media_type='application/json',
            headers={'Content-Disposition':'attachment; filename="midea-model.json"'})
    text=_model_markdown(payload)
    return StreamingResponse(iter([text]),media_type='text/markdown',
        headers={'Content-Disposition':'attachment; filename="midea-model.md"'})

def _model_markdown(payload:dict)->str:
    bn=lambda v:'n/a' if v is None else f'{v/1e6:,.1f}'
    # The in-process payload keys the history by int year; the JSON API renders
    # them as strings, so normalise before formatting either way.
    statements_by_year={int(k):v for k,v in payload['historical']['statements'].items()}
    lines=['# 美的集团 000333 — Three-Statement Model & DCF','',
           f"Unit: {payload['unit']} (amounts shown in CNY bn unless stated)",'']
    checks=payload['checks']
    lines+=['## Model checks',
            f"- Balance sheet balances: {checks['balance_sheet_balances']} "
            f"(max residual {checks['max_balance_residual']})",
            f"- Cash flow ties: {checks['cash_flow_ties']} "
            f"(max residual {checks['max_cash_flow_residual']})",'']
    lines+=['## Historical statements','| Item | '+' | '.join(str(y) for y in payload['history_years'])+' |',
            '|---|'+'---:|'*len(payload['history_years'])]
    for field in ('revenue','cogs','operating_profit','net_profit','cash','accounts_receivable',
                  'inventory','accounts_payable','total_assets','total_liabilities','total_equity',
                  'cfo','cfi','cff','capex','da'):
        row=[f"{statements_by_year[y]['values'].get(field)}"
             if statements_by_year[y]['values'].get(field) is not None else 'n/a'
             for y in payload['history_years']]
        lines.append(f'| {field} | '+' | '.join(row)+' |')
    basis=payload['cash_basis']
    lines+=['','## Cash basis (???? vs ????????)','| Year | Monetary funds | Cash equivalents | Difference |','|---|---:|---:|---:|']
    for row in basis['rows']:
        lines.append(f"| {row['year']} | {row['monetary_funds']/1e6:,.1f} | "
                     f"{row['cash_equivalents']/1e6:,.1f} | "
                     f"{(row['difference'] or 0)/1e6:,.1f} |")
    lines+=['',basis['note'],'']
    info=payload['liability_classification']
    lines+=['## Liability classification',
            f"- Operating other liabilities: {info['operating_other']/1e6:,.1f} bn",
            f"- Debt (incl. leases): {info['debt']/1e6:,.1f} bn",
            f"- Unclassified (held constant): {info['unclassified']/1e6:,.1f} bn",'',
            info['note'],'']
    lines+=['','## Forecast (Base)','| Item | 2026 | 2027 | 2028 |','|---|---:|---:|---:|']
    for label,key,section in (('Revenue','revenue','income_statement'),
                              ('EBIT (core)','ebit_core','income_statement'),
                              ('Net profit','net_profit','income_statement'),
                              ('CFO','cfo','cash_flow'),('CapEx','capex','cash_flow'),
                              ('D&A','da','cash_flow'),
                              ('Change in operating other liabilities',
                               'delta_operating_other_liabilities','cash_flow'),
                              ('Monetary funds','monetary_funds','balance_sheet'),
                              ('Cash equivalents','cash_equivalents','balance_sheet'),
                              ('Operating other liabilities',
                               'operating_other_liabilities','balance_sheet'),
                              ('Total assets','total_assets','balance_sheet'),
                              ('Equity','equity','balance_sheet')):
        cells=[]
        for year in payload['scenarios']['base']['years']:
            value=year[section].get(key)
            cells.append('n/a' if value is None else f'{value/1e6:,.1f}')
        lines.append(f'| {label} | '+' | '.join(cells)+' |')
    lines+=['','## Valuation (illustrative assumptions)','| Scenario | EV (CNY bn) | Equity (CNY bn) | Per share (CNY) |','|---|---:|---:|---:|']
    for name in MODEL_SCENARIOS:
        val=payload['scenario_valuations'][name]
        lines.append(f"| {name.title()} | {bn(val['enterprise_value'])} | "
                     f"{bn(val['equity_value'])} | {val['value_per_share_cny']} |")
    lines+=['',f"WACC {payload['valuation']['wacc']:.4f}, terminal growth "
               f"{payload['valuation']['terminal_growth']:.4f}.",'']
    lines+=['## Limitations']
    lines+=[f'- {item}' for item in payload['limitations']]
    lines+=['',
            '> WACC, terminal growth and every forecast driver are editable '
            'assumptions, not market data.', '',
            '> Forecast and valuation outputs are never written to the Verified Wiki.']
    return '\n'.join(lines)+'\n'



class RunImportInput(BaseModel):
    confirm:bool=False
    note:str=Field(default='',max_length=400)

@app.post('/api/runs/{run_id}/import')
def import_run(run_id:str,body:RunImportInput,request:Request):
    """Recover a run created under another workspace identifier.

    Copy-only, audited, and never rewrites the source workspace: the original run
    stays exactly where it is. Human approvals and Wiki entries are not copied.
    The target is always the caller's current workspace.
    """
    scope=workspace(request)
    if not body.confirm:
        raise HTTPException(422,'Confirmation is required: this copies another '
                                'workspace\'s run into the current workspace')
    try:
        return store.import_run(run_id,scope,note=body.note)
    except ValueError as e:raise HTTPException(422,str(e))

@app.get('/api/runs/imported')
def imported_runs(request:Request):
    return {'imports':store.list_imports(workspace(request))}
@app.get('/api/runs/{run_id}')
def getrun(run_id:str,request:Request,version:int|None=None):
    require_run(run_id,request)
    item=store.get_report(run_id,version)
    if not item:raise HTTPException(404,'Investigation report/version not found')
    item=dict(item);item['reviews']=store.reviews(run_id)
    return item
@app.get('/api/runs/{run_id}/graph')
def get_graph(run_id:str,request:Request,version:int|None=None):
    require_run(run_id,request)
    r=store.get_report(run_id,version)
    if not r:raise HTTPException(404,'Investigation not found')
    return r.get('evidence_graph',{'nodes':[],'edges':[]})
@app.get('/api/runs/{run_id}/diff')
def compare_reviews(run_id:str,request:Request,from_version:int=1,to_version:int=2):
    require_run(run_id,request)
    a,b=store.get_report(run_id,from_version),store.get_report(run_id,to_version)
    if not a or not b:raise HTTPException(404,'One or both report versions missing')
    x={c['claim_id']:c for c in a['claims']};y={c['claim_id']:c for c in b['claims']}
    return {'run_id':run_id,'from_version':from_version,'to_version':to_version,
      'status_changes':[{'claim_id':i,'old':x.get(i,{}).get('verification_status'),
           'new':y.get(i,{}).get('verification_status'),'old_evidence_count':len(x.get(i,{}).get('supporting_evidence',[])),
           'new_evidence_count':len(y.get(i,{}).get('supporting_evidence',[]))}
           for i in sorted(set(x)|set(y))],
      'same_cutoff':a['as_of_date']==b['as_of_date'],
      'warning':'Human rejection asks for new evidence, not a forced reversal'}
@app.get('/api/runs/{run_id}/traces')
def traces(run_id:str,request:Request,version:int|None=None):
    require_run(run_id,request)
    return {'traces':store.get_traces(run_id,version)}
@app.get('/api/runs/{run_id}/reflections')
def reflections(run_id:str,request:Request,version:int|None=None):
    require_run(run_id,request)
    return {'reflections':store.get_reflections(run_id,version)}
@app.post('/api/runs/{run_id}/claims/{claim_id}/reject')
def deny(run_id:str,claim_id:str,body:ChallengeInput,request:Request):
    require_run(run_id,request)
    try:return reject(run_id,claim_id,body.reason,body.event_id)
    except (ValueError,RuntimeError) as e:raise HTTPException(422,str(e))
    except Exception as e:raise HTTPException(502,'Reinvestigation failed: '+str(e)[:350])
@app.post('/api/runs/{run_id}/claims/{claim_id}/approve')
def accept(run_id:str,claim_id:str,body:ApprovalInput,request:Request):
    require_run(run_id,request)
    try:return store.approve(run_id,claim_id,body.event_id)
    except ValueError as e:raise HTTPException(422,str(e))
@app.get('/api/evidence')
def evidence(request:Request,source_id:str,company:Literal['000333','000651','002594'],as_of_date:date):
    r=finance.source_evidence(source_id,company,str(as_of_date),path=workspace_data_db(workspace(request)))
    if not r:raise HTTPException(404,'Source missing or not yet visible at cutoff')
    return r
@app.get('/api/filings/{filing_id}/pdf')
def filing_pdf(filing_id:str,as_of_date:date,request:Request):
    if len(filing_id)!=64 or any(c not in '0123456789abcdef' for c in filing_id):raise HTTPException(400,'Invalid filing ID')
    with finance.dbconn(workspace_data_db(workspace(request))) as db:
        r=db.execute('SELECT * FROM filings WHERE id=? AND published_at<=?',(filing_id,str(as_of_date))).fetchone()
    if not r:raise HTTPException(404,'Filing not visible at specified cutoff')
    p=(ROOT/r['path']).resolve() if not Path(r['path']).is_absolute() else Path(r['path']).resolve()
    if p.suffix.lower()!='.pdf' or not any(p.is_relative_to((ROOT/'data'/x).resolve()) for x in ('raw','uploads')):
        raise HTTPException(403,'PDF path is not an allowed local resource')
    if not p.is_file():raise HTTPException(404,'Original PDF is not available')
    return FileResponse(p,media_type='application/pdf',filename=f"{r['company']}_{r['year']}.pdf",content_disposition_type='inline')
@app.get('/api/runs/{run_id}/comprehensive-report')
def comprehensive_report(run_id:str,request:Request,version:int|None=None):
    require_run(run_id,request)
    r=store.get_report(run_id,version)
    if not r:raise HTTPException(404,'Run or report version not found')
    analysis=r.get('company_analysis')
    if not analysis:
        # Older version: compute from historical PIT + workspace facts without mutating report.
        run=store.load_run(run_id)
        analysis=company_report.build(run['company'],run['year'],run['as_of_date'],
                                      path=workspace_data_db(run['workspace_id']))
    return {'run_id':run_id,'version':r['version'],'company_analysis':analysis,
            'final_report_markdown':r.get('final_report_markdown') or company_report.markdown(analysis,r.get('claims',[]))}

@app.get('/api/runs/{run_id}/export')
def export_report(run_id:str,request:Request,version:int|None=None,format:Literal['json','csv','markdown']='json'):
    require_run(run_id,request)
    r=store.get_report(run_id,version)
    if r is None:raise HTTPException(404,'Run not found')
    if format=='json':content=json.dumps(r,ensure_ascii=False,indent=2);media='application/json';ext='json'
    elif format=='csv':
        # One source-linked export for whole-company facts, error checks and Agent claims.
        buf=io.StringIO();w=csv.writer(buf)
        w.writerow(['section','year','metric_or_rule','value_cny','ratio','status',
                    'source_id','filing_id','page','claim_id','detail'])
        analysis=r.get('company_analysis')
        if analysis is None:
            run=store.load_run(run_id)
            analysis=company_report.build(run['company'],run['year'],run['as_of_date'],
                                           path=workspace_data_db(run['workspace_id']))
        for yearrow in analysis['periods']:
            for metric,amount in yearrow['values_cny'].items():
                src=yearrow['sources'].get(metric) or {}
                w.writerow(['financial_fact',yearrow['year'],metric,amount,'','EXTRACTED',
                    src.get('source_id'),src.get('filing_id'),src.get('page'),'','Consolidated, machine extracted'])
            for ratio,value in yearrow['ratios'].items():
                w.writerow(['financial_ratio',yearrow['year'],ratio,'',value,'CALCULATED','','','','','Reproducible formula'])
        for check in analysis['audit']['checks']:
            w.writerow(['error_review',check.get('year'),check['category'],'','',check['status'],
                ';'.join(check.get('source_ids',[])),'','','',check['description']])
        for c in r['claims']:
            w.writerow(['agent_claim',r['year'],c['rule'],'','',c['verification_status'],
                ';'.join(s['source_id'] for s in c.get('supporting_evidence',[])),
                ';'.join(s['filing_id'] for s in c.get('supporting_evidence',[])),
                ';'.join(str(s['page']) for s in c.get('supporting_evidence',[])),
                c['claim_id'],c['calculation'].get('formula')])
        content=buf.getvalue();media='text/csv';ext='csv'
    else:
        # Every report exports the full company research, including zero-alert cases.
        analysis=r.get('company_analysis')
        if analysis is None:
            run=store.load_run(run_id)
            analysis=company_report.build(run['company'],run['year'],run['as_of_date'],
                                           path=workspace_data_db(run['workspace_id']))
        content=r.get('final_report_markdown') or company_report.markdown(analysis,r.get('claims',[]))
        media='text/markdown';ext='md'
    return StreamingResponse(iter([content.encode('utf-8-sig')]),media_type=media,
       headers={'Content-Disposition':f'attachment; filename="alpharesearch_{run_id[:8]}_v{r["version"]}.{ext}"'})
@app.post('/api/watchlist')
def watch_add(body:WatchInput,request:Request):
    store.init();scope=workspace(request)
    with store.conn() as db:
        db.execute('INSERT OR IGNORE INTO workspace_watchlist VALUES(?,?,?)',
                   (scope,body.company,str(body.added_at)))
    return {'company':body.company,'added_at':str(body.added_at),'status':'WATCHING'}

@app.post('/api/watchlist/scan')
def watch_scan(as_of_date:date,request:Request):
    store.init();cutoff=str(as_of_date);scope=workspace(request)
    with store.conn() as rdb:
        watch=[dict(r) for r in rdb.execute(
           'SELECT * FROM workspace_watchlist WHERE workspace_id=?',(scope,))]
        new=0
        for w in watch:
            filings=finance.visible_filings(w['company'],cutoff,path=workspace_data_db(scope))
            for f in filings:
                if f['published_at']<w['added_at']:continue
                impacted=[r['run_id'] for r in rdb.execute('''SELECT run_id FROM runs
                  WHERE workspace_id=? AND company=? AND as_of_date>=?''',
                  (scope,w['company'],f['published_at']))]
                cur=rdb.execute('''INSERT OR IGNORE INTO workspace_watch_events(
                  workspace_id,company,filing_id,detected_at,status,affected_run_ids)
                  VALUES(?,?,?,?,?,?)''',
                  (scope,w['company'],f['id'],store.utcnow(),'PENDING',json.dumps(impacted)))
                new+=cur.rowcount
        events=[dict(r) for r in rdb.execute('''SELECT * FROM workspace_watch_events
          WHERE workspace_id=? ORDER BY detected_at DESC LIMIT 100''',(scope,))]
    return {'new_events':new,'events':events,
      'note':'Scoped manual scans. Alerts request review rather than automatic reclassification.'}

@app.post('/api/watchlist/events/{company}/{filing_id}/review')
def watch_review(company:Literal['000333','000651','002594'],filing_id:str,request:Request):
    with store.conn() as db:
        cur=db.execute('''UPDATE workspace_watch_events SET status='REVIEWED'
            WHERE workspace_id=? AND company=? AND filing_id=?''',
            (workspace(request),company,filing_id))
        if not cur.rowcount:raise HTTPException(404,'Event not found')
    return {'reviewed':True}
@app.post('/api/filings/upload')
async def upload_filing(file:UploadFile=File(...),company:str=Form(...),report_year:int=Form(...),
                        kind:str=Form(...),published_at:str=Form(...),request:Request=None):
    if company not in finance.COMPANIES or kind not in ('annual','correction') or not 2020<=report_year<=2030:
        raise HTTPException(422,'Invalid filing metadata')
    try:date.fromisoformat(published_at)
    except ValueError:raise HTTPException(422,'Invalid publication date')
    if not file.filename or not file.filename.lower().endswith('.pdf'):raise HTTPException(415,'PDF only')
    data=await file.read(20*1024*1024+1)
    if len(data)>20*1024*1024:raise HTTPException(413,'Max 20 MB per new PDF')
    if not data.startswith(b'%PDF'):raise HTTPException(415,'Invalid PDF header')
    import pymupdf
    try:
        with pymupdf.open(stream=data,filetype='pdf') as document:
            if document.page_count<1 or document.page_count>1500:raise ValueError('Invalid page count')
    except Exception:raise HTTPException(422,'Damaged or unsupported PDF')
    scope=workspace(request)
    folder=ROOT/'data/uploads'/scope;folder.mkdir(parents=True,exist_ok=True)
    digest=hashlib.sha256(data).hexdigest()
    path=folder/(digest+'.pdf')
    if not path.exists():path.write_bytes(data)
    from src.data_engine import DataEngine
    engine=DataEngine(str(workspace_data_db(scope,create=True)))
    try:
        # DataEngine stores provided path; intake requires operator validation of metadata.
        fid=engine.ingest(path,company,report_year,kind,published_at)
        engine.db.close()
    except ValueError as e:raise HTTPException(422,str(e))
    return {'filing_id':fid,'sha256':digest,'published_at':published_at,
      'status':'INGESTED_TEXT_ONLY','warning':'Financial facts not automatically extracted or verified from this new filing; human review required.',
      'next_action':'Run watchlist scan; fact extraction/approval before recomputing discrepancy claims.'}

# Manual completion path for approved source-linked facts from uploaded correction PDFs.
class CuratedFactInput(BaseModel):
    source_id:str=Field(min_length=5,max_length=200)
    metric:Literal['revenue','operating_cash_flow','accounts_receivable','inventory','cost_of_sales','net_profit','total_assets']
    financial_year:int=Field(ge=2020,le=2030)
    raw_value:float
    unit:Literal['元','万元','亿元','千元','CNY','CNY_thousand','CNY_million']
    analyst_confirmed:bool

@app.get('/api/filings/{filing_id}/search-chunks')
def filing_chunks(filing_id:str,company:Literal['000333','000651','002594'],as_of_date:date,
                  query:str=Query(min_length=2,max_length=100),top_k:int=Query(default=8,ge=1,le=20),request:Request=None):
    with finance.dbconn(workspace_data_db(workspace(request))) as db:
        f=db.execute('SELECT id FROM filings WHERE id=? AND company=? AND published_at<=?',
                     (filing_id,company,str(as_of_date))).fetchone()
        if not f:raise HTTPException(404,'Filing not visible at chosen PIT cutoff')
        rows=db.execute('SELECT source_id,page,text FROM chunks WHERE filing_id=? AND text LIKE ? ORDER BY page LIMIT ?',
                        (filing_id,'%'+query+'%',top_k)).fetchall()
        return {'filing_id':filing_id,'hits':[dict(r) for r in rows]}

@app.post('/api/filings/{filing_id}/facts')
def curated_correction_fact(filing_id:str,body:CuratedFactInput,request:Request):
    from src.agentic.curation import register
    try:
        return register(filing_id,body.source_id,body.metric,body.financial_year,
                        body.raw_value,body.unit,body.analyst_confirmed,db_path=workspace_data_db(workspace(request)))
    except ValueError as e:raise HTTPException(422,str(e))


# --------------------------------------------------------------------------- #
# Three-layer memory: facts, procedures, episodes, relationships, reuse trace
# --------------------------------------------------------------------------- #

class KnowledgeActionInput(BaseModel):
    reason:str=Field(default='',max_length=1000)
    event_id:str|None=Field(default=None,max_length=100)
    approved_by:str=Field(default='analyst:ui',min_length=2,max_length=120)

class SupersedeInput(BaseModel):
    replacement_fact_id:str=Field(min_length=4,max_length=64)
    reason:str=Field(default='',max_length=1000)

class EpisodeReviewInput(BaseModel):
    decision:Literal['APPROVED','REJECTED']
    reviewed_by:str=Field(default='analyst:ui',min_length=2,max_length=120)

@app.get('/api/memory/health')
def memory_health(request:Request):
    scope=workspace(request)
    from src.agentic import hint_rag
    return {'health':memory.fact_health(workspace_id=scope),
            'rag_health':hint_rag.rag_health(workspace_id=scope),
            'layers':['FACT','PROCEDURE','EPISODE','RAG_HINT'],
            'trust':{'verified_wiki':'human-approved only',
                     'historical_rag':'unverified reference only; never evidence'},
            'retrieval':{'fts':{'available':memory.FTS_AVAILABLE,
                                'tokenizer':memory.FTS_TOKENIZER},
                         'semantic_reranking':'optional, single call, never approves knowledge'}}

@app.get('/api/memory/rag')
def memory_rag_list(request:Request,status:str|None=None,
                    company:Literal['000333','000651','002594']|None=None,
                    limit:int=Query(default=100,ge=1,le=500)):
    """Untrusted Historical Investigation RAG view (never a fact source)."""
    from src.agentic import hint_rag
    scope=workspace(request)
    rows=hint_rag.list_hints(workspace_id=scope,status=status,company=company,limit=limit,
                             dedupe=True)
    return {'origin':'Historical Investigation RAG','trust_level':'UNVERIFIED',
            'hints':rows,'health':hint_rag.rag_health(workspace_id=scope),
            'note':'Reference only. These records are not approved facts and cannot be '
                   'cited as evidence for a financial conclusion.'}

@app.get('/api/memory/rag/{hint_id}')
def memory_rag_detail(hint_id:str,request:Request):
    from src.agentic import hint_rag
    scope=workspace(request)
    hint=hint_rag.get_hint(hint_id,workspace_id=scope)
    if not hint:raise HTTPException(404,'RAG hint not found in this workspace')
    return {'hint':hint,'trust_level':'UNVERIFIED','ground_truth_allowed':False,
            'numeric_verification_allowed':False}

@app.get('/api/memory/facts')
def memory_facts(request:Request,company:Literal['000333','000651','002594']|None=None,
                 year:int|None=Query(default=None,ge=2020,le=2035),
                 metric:str|None=None,status:str|None=None,q:str|None=Query(default=None,max_length=150),
                 limit:int=Query(default=100,ge=1,le=500)):
    scope=workspace(request)
    if q:
        found=retrieval.retrieve(
            retrieval.RetrievalRequest(
                query=q,workspace_id=scope,company=company,fiscal_year=year,metric=metric,
                as_of_date=None,knowledge_status=status or 'APPROVED',
                top_k=min(limit,50)),
            record=False,data_path=workspace_data_db(scope))
        return {'query':q,'facts':[c['fact'] for c in found['candidates']],
                'reusable':found['reusable'],'retrieval':found}
    return {'facts':memory.list_facts(workspace_id=scope,company=company,fiscal_year=year,
                                      metric=metric,status=status,limit=limit)}

@app.get('/api/memory/facts/{fact_id}')
def memory_fact_detail(fact_id:str,request:Request):
    scope=workspace(request)
    fact=memory.get_fact(fact_id,workspace_id=scope)
    if not fact:raise HTTPException(404,'Fact not found in this workspace')
    return {'fact':fact,'relations':memory.relations_for(workspace_id=scope,node_id=fact_id)}

@app.post('/api/memory/facts/{fact_id}/approve')
def memory_fact_approve(fact_id:str,body:KnowledgeActionInput,request:Request):
    try:
        result=memory.approve_fact(fact_id,approved_by=body.approved_by,reason=body.reason,
                                   workspace_id=workspace(request))
    except ValueError as e:raise HTTPException(422,str(e))
    return result

@app.post('/api/memory/facts/{fact_id}/revoke')
def memory_fact_revoke(fact_id:str,body:KnowledgeActionInput,request:Request):
    try:status=memory.revoke_fact(fact_id,body.reason,workspace_id=workspace(request))
    except ValueError as e:raise HTTPException(422,str(e))
    return {'fact_id':fact_id,'knowledge_status':status}

@app.post('/api/memory/facts/{fact_id}/supersede')
def memory_fact_supersede(fact_id:str,body:SupersedeInput,request:Request):
    try:status=memory.supersede_fact(fact_id,body.replacement_fact_id,body.reason,
                                     workspace_id=workspace(request))
    except ValueError as e:raise HTTPException(422,str(e))
    return {'fact_id':fact_id,'knowledge_status':status,
            'superseded_by':body.replacement_fact_id}

@app.get('/api/memory/procedures')
def memory_procedures(request:Request,status:str|None=None,
                      limit:int=Query(default=100,ge=1,le=500)):
    return {'procedures':memory.list_procedures(workspace_id=workspace(request),
                                                status=status,limit=limit)}

@app.post('/api/memory/procedures/{procedure_id}/approve')
def memory_procedure_approve(procedure_id:str,body:KnowledgeActionInput,request:Request):
    try:return memory.approve_procedure(procedure_id,approved_by=body.approved_by,
                                        workspace_id=workspace(request))
    except ValueError as e:raise HTTPException(422,str(e))

@app.get('/api/memory/episodes')
def memory_episodes(request:Request,company:Literal['000333','000651','002594']|None=None,
                    status:str|None=None,limit:int=Query(default=100,ge=1,le=500)):
    return {'episodes':memory.list_episodes(workspace_id=workspace(request),company=company,
                                            status=status,limit=limit)}

@app.post('/api/memory/episodes/{episode_id}/review')
def memory_episode_review(episode_id:str,body:EpisodeReviewInput,request:Request):
    try:return memory.review_episode(episode_id,decision=body.decision,
                                     reviewed_by=body.reviewed_by,workspace_id=workspace(request))
    except ValueError as e:raise HTTPException(422,str(e))

@app.post('/api/memory/episodes/{episode_id}/promote')
def memory_episode_promote(episode_id:str,body:KnowledgeActionInput,request:Request):
    try:return memory.promote_episode_to_procedure(episode_id,approved_by=body.approved_by,
                                                   workspace_id=workspace(request))
    except ValueError as e:raise HTTPException(422,str(e))

@app.get('/api/memory/reuse-trace')
def memory_reuse_trace(request:Request,run_id:str|None=None,
                       limit:int=Query(default=100,ge=1,le=500)):
    return {'trace':memory.reuse_trace(workspace_id=workspace(request),run_id=run_id,limit=limit)}

@app.get('/api/memory/relations')
def memory_relations(request:Request,node_id:str|None=None,
                     limit:int=Query(default=200,ge=1,le=2000)):
    return {'relations':memory.relations_for(workspace_id=workspace(request),node_id=node_id,
                                             limit=limit)}

@app.get('/api/memory/retrieve')
def memory_retrieve(request:Request,q:str=Query(min_length=2,max_length=150),
                    company:Literal['000333','000651','002594']|None=None,
                    year:int|None=Query(default=None,ge=2020,le=2035),
                    metric:str|None=None,as_of_date:date|None=None,
                    semantic:Literal['auto','off']='auto',
                    top_k:int=Query(default=8,ge=1,le=50)):
    scope=workspace(request)
    # At most one DeepSeek relevance judgement, and only when the deterministic
    # ranking is ambiguous. No key / timeout / uncertain result degrades safely and
    # can never approve knowledge.
    llm=None
    if semantic=='auto' and os.getenv('DEEPSEEK_API_KEY'):
        try:
            from src.agentic.model import DeepSeek
            llm=DeepSeek()
        except Exception:
            llm=None
    return retrieval.retrieve(
        retrieval.RetrievalRequest(
            query=q,workspace_id=scope,company=company,fiscal_year=year,
            metric=metric,as_of_date=str(as_of_date) if as_of_date else None,
            top_k=top_k,use_semantic=semantic=='auto'),
        llm=llm,record=True,data_path=workspace_data_db(scope))


class ConflictScanInput(BaseModel):
    company:Literal['000333','000651','002594']
    fiscal_year:int=Field(ge=2020,le=2035)
    metric:Literal['revenue','operating_cash_flow','accounts_receivable','inventory',
                   'cost_of_sales','net_profit','total_assets']
    new_value_cny:float
    new_source_ids:list[str]=Field(default_factory=list,max_length=20)
    source_publication_date:str
    accounting_basis:Literal['as-reported','restated-comparative']='as-reported'

@app.post('/api/memory/conflicts/scan')
def memory_conflicts_scan(body:ConflictScanInput,request:Request):
    """Check new or corrected disclosure data against approved knowledge.

    Used by the manual-correction and upload flows: a material difference suspends
    the affected facts from reuse and keeps the original version for review.
    """
    try:date.fromisoformat(body.source_publication_date)
    except ValueError:raise HTTPException(422,'Invalid publication date')
    conflicts=memory.detect_conflicts(
        workspace_id=workspace(request),company=body.company,
        fiscal_year=body.fiscal_year,metric=body.metric,
        new_value_cny=body.new_value_cny,new_source_ids=body.new_source_ids,
        source_publication_date=body.source_publication_date,
        accounting_basis=body.accounting_basis)
    return {'conflicts':conflicts,'suspended_fact_ids':[c['fact_id'] for c in conflicts],
            'note':'Conflicting knowledge is marked CONTESTED and suspended from reuse '
                   'until a human re-approves a verified replacement.'}
