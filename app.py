"""AlphaResearch FastAPI dashboard: local-first, transparent offline/DeepSeek modes."""
from __future__ import annotations
import csv,io,json,os,hashlib,shutil,uuid,re,zipfile,datetime,math,copy
from concurrent.futures import ThreadPoolExecutor
import math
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
from src.finance import comparison as financial_comparison
from src.finance import modes as financial_modes
from src.finance import wacc as financial_wacc
from src.finance import model_context as financial_model_context
from src.finance import model_export as financial_model_export
from src.finance import fundamentals as financial_fundamentals
from src.finance import statements as financial_statements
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

def _company_code(value):
    """Accept any valid company identifier; the three demo codes are not a whitelist."""
    try:return finance.normalize_company(value)
    except ValueError as exc:raise HTTPException(422,str(exc))

def _optional_company(value):
    return _company_code(value) if value else None

def _download_slug(company):
    return financial_modes.company_slug(company).lower()

def _path_company(request:Request):
    """Company segment of /api/model/<company>; the legacy Midea route keeps 000333."""
    parts=[part for part in request.url.path.split('/') if part]
    if len(parts)>=3 and parts[0]=='api' and parts[1]=='model':
        return _company_code(parts[2])
    return financial_modes.DEMO_COMPANY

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
    company:str=Field(min_length=1,max_length=32)
    year:int=Field(ge=1900,le=2100)
    as_of_date:date
    mode:Literal['offline','deepseek']='offline'
    max_rounds:int=Field(default=5,ge=1)
    #: Stop before the requested depth when a round can add no further evidence.
    adaptive_stop:bool=False
    #: Consecutive unproductive rounds tolerated before stopping.
    patience:int=Field(default=2,ge=1,le=20)
class ThresholdInput(BaseModel):
    company:str=Field(min_length=1,max_length=32)
    year:int=Field(ge=1900,le=2100)
    as_of_date:date
    threshold:float=Field(default=.2,ge=0,le=1)
class ChallengeInput(BaseModel):
    reason:str=Field(default='',max_length=1000)
    event_id:str|None=Field(default=None,max_length=100)
class ApprovalInput(BaseModel):
    event_id:str|None=Field(default=None,max_length=100)
class WatchInput(BaseModel):
    company:str=Field(min_length=1,max_length=32)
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
def dashboard(request:Request,as_of_date:date,year:int=Query(default=2025,ge=1900,le=2100)):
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
def compare(request:Request,company:str,metric:str,financial_year:int,as_of_date:date):
    try:return finance.compare_versions(_company_code(company),metric,financial_year,str(as_of_date),path=workspace_data_db(workspace(request)))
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
# Human-governed financial review pipeline (dynamic company and PIT)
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
def review_data(request:Request,company:str='000333',as_of_date:str|None=None,
                session_id:str|None=None):
    """Stage 1 data review table: every extracted field with its source."""
    try:
        workspace_id=workspace(request)
        if session_id:
            session=financial_review.get_session(session_id,workspace_id)
            company=session['company']
            years=session['years']
            as_of=session['as_of_date']
            data_path=financial_review.session_data_path(session)
        else:
            company=_company_code(company)
            as_of=as_of_date or date.today().isoformat()
            data_path=str(workspace_data_db(workspace_id))
            years=tuple(financial_statements.visible_annual_years(
                company,data_path,as_of)[-3:])
        return financial_screening.data_review(company,data_path,years,as_of)
    except Exception as exc:raise _review_error(exc)

@app.get('/api/review/sessions')
def review_sessions(request:Request,company:str|None=None,as_of_date:str|None=None):
    sessions=financial_review.list_sessions(workspace(request))
    if company:
        company=_company_code(company)
        sessions=[item for item in sessions if item.get('company')==company]
    if as_of_date:
        sessions=[item for item in sessions if item.get('as_of_date')==as_of_date]
    return {'sessions':sessions}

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
        headers={'Content-Disposition':f'attachment; filename="{_download_slug(session["company"])}-review-report.md"'})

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
    unit:str|None=None
    manual_confirmed:bool=False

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
        headers={'Content-Disposition':f'attachment; filename="{_download_slug(session["company"])}-incomplete-review.md"'})

@app.get('/api/review/filings')
def review_filings(request:Request,company:str|None=None,as_of_date:str|None=None,
                   session_id:str|None=None):
    import sqlite3
    workspace_id=workspace(request)
    if session_id:
        session=financial_review.get_session(session_id,workspace_id)
        company=session['company']
        as_of_date=session['as_of_date']
        data_path=financial_review.session_data_path(session)
    else:
        company=_company_code(company) if company else None
        data_path=str(workspace_data_db(workspace_id))
    source=sqlite3.connect('file:'+str(Path(data_path).resolve())+'?mode=ro',uri=True)
    source.row_factory=sqlite3.Row
    try:
        clauses=[];params=[]
        if company:
            clauses.append('company=?');params.append(company)
        if as_of_date:
            clauses.append('published_at<=?');params.append(as_of_date)
        where=(' WHERE '+' AND '.join(clauses)) if clauses else ''
        rows=source.execute('SELECT id,company,year,kind,published_at,sha256 FROM filings'
                            +where+' ORDER BY year DESC,published_at DESC',params).fetchall()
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
    execution:Literal['live_api','offline_replay']='live_api'
    session_id:str|None=None

class AiDecideInput(BaseModel):
    mode:Literal['fixed_demo','uploaded']='fixed_demo'
    as_of:str|None=None
    decisions:dict[str,Literal['APPROVED','REJECTED']]
    execution:Literal['live_api','offline_replay']='live_api'
    session_id:str|None=None

class AiReplayImportInput(BaseModel):
    mode:Literal['fixed_demo','uploaded']='fixed_demo'
    as_of:str|None=None
    session_id:str|None=None

class AiArchiveExportInput(BaseModel):
    mode:Literal['fixed_demo','uploaded']='fixed_demo'
    as_of:str|None=None
    session_id:str|None=None
    run_id:str|None=None
    label:str|None=None
    confirm:bool=False

def _ai_storage_db(workspace_id:str,write:bool=False):
    """Workspace-scoped proposal storage; the fixed demo model data stays shared."""
    if workspace_id=='default':
        return store.DATA_DB
    return workspace_data_db(workspace_id,create=write)


def _ai_model_context_hash(context:dict)->str|None:
    """Compute the same model-context hash used by the Traditional model page.

    The AI run is bound to the immutable base payload, not to the derived AI-assisted
    model. The returned value is archived alongside the run for Replay verification.
    """
    base=context.get('proposal_base_payload')
    if not base:
        return None
    try:
        annotated=_annotate_model(copy.deepcopy(base),context,
            model_source='TRADITIONAL',what_if=False,
            base_model_source='TRADITIONAL',wacc_basis=_base_wacc_basis(base))
        return (annotated.get('model_context') or {}).get('context_hash')
    except Exception:
        return None

def _ai_context(request:Request,mode:str,as_of:str|None=None,session_id:str|None=None,
                execution:str='live_api',write:bool=False)->dict:
    """Resolve data mode, AI execution mode and the exact reviewed data scope.

    fixed_demo always reads the bundled research database at its immutable PIT. An
    uploaded AI request must name a REVIEW_ACCEPTED/MODEL_GENERATED session from the
    same workspace and pass the frozen snapshot check. The returned context is the
    only source of the model basis, workspace storage and review binding.
    """
    requested_company=_path_company(request)
    workspace_id=workspace(request)
    execution=execution or financial_ai.EXECUTION_LIVE
    context={
        'company':requested_company,'data_mode':mode,'execution_mode':execution,
        'workspace_id':workspace_id,'status':'OK','reason':None,
        'is_live_call':execution==financial_ai.EXECUTION_LIVE,
        'review_session_id':None,'data_version':None,'snapshot_hash':None,
        'review_session_status':None,'has_traditional_model':False,
        'source_fingerprint':None,'evidence_filing_ids':None,
        'proposal_base_payload':None,'traditional_payload':None,
        'base_assumptions':{},'overrides':None,'review_basis':None,
        'basis_hash':None,'archive':None,'replay_session_id':None,
        'legacy_visible':False,'forecast_years':[],'history_years':[],
        'context_hash':None,'data_basis':None,'formal':True,'preview':False,
        'reviewed':False,
    }
    if mode=='fixed_demo':
        if requested_company!=MODEL_COMPANY:
            raise HTTPException(422,'Fixed Demo is available for Midea 000333 only')
        pit=financial_modes.DEMO_PIT
        base_payload=finance_model.run(MODEL_COMPANY,store.DATA_DB,mode='fixed_demo')
        storage_db=_ai_storage_db(workspace_id,write=write)
        context.update({
            'research_pit':pit,'data_db':store.DATA_DB,'proposal_db':storage_db,
            'data_basis':'FIXED_DEMO_FROZEN_SEED','formal':True,
            'preview':False,'reviewed':False,
            'proposal_base_payload':base_payload,'traditional_payload':base_payload,
            'has_traditional_model':True,
            'base_assumptions':finance_model.assumption_inputs(
                base_payload.get('assumptions') or {}),
            'forecast_years':list(base_payload.get('forecast_years') or []),
            'history_years':list(base_payload.get('history_years') or []),
            # Legacy global rows are read-only and deliberately not mixed into the
            # workspace list; the committed archive is the replay surface.
            'legacy_visible':False,
        })
        context['basis_hash']=financial_ai.basis_fingerprint(
            base_payload,company=MODEL_COMPANY,mode=mode,research_pit=pit)
        context['context_hash']=_ai_model_context_hash(context)
        archive=financial_ai.archive_metadata(company=MODEL_COMPANY,mode=mode,
                                              as_of=pit)
        if archive.get('status')=='AVAILABLE':
            context['archive']={key:archive.get(key) for key in
                                ('status','source_path','source_sha256','archive_id',
                                 'archive_label','archive_status','source_environment')}
            context['replay_session_id']=financial_ai.replay_session_id(
                workspace_id,mode,pit,archive['source_sha256'],context['basis_hash'])
        elif execution==financial_ai.EXECUTION_REPLAY:
            context.update(status=financial_ai.STATUS_REPLAY_NOT_AVAILABLE,
                           reason=archive.get('reason') or
                           'The archived real AI run is unavailable.')
        return context
    # Uploaded mode: the reviewed session is the data scope.
    context['research_pit']=as_of
    if not session_id:
        context.update(status=financial_ai.STATUS_REVIEW_REQUIRED,
                       reason=('Uploaded AI Assist requires a MODEL_READY review session. '
                               'The traditional model remains available.'),
                       proposal_db=_ai_storage_db(workspace_id,write=False))
        return context
    try:
        session=financial_review.get_session(session_id,workspace_id)
    except KeyError:
        raise HTTPException(404,'Review session not found in this workspace')
    if session.get('company')!=requested_company:
        raise HTTPException(422,'Company does not match the review session')
    if as_of and as_of!=session['as_of_date']:
        raise HTTPException(422,'as_of does not match the review session PIT')
    pit=session['as_of_date']
    context.update({
        'company':session['company'],
        'research_pit':pit,'review_session_status':session['status'],
        'review_session_id':session['session_id'],
        'data_basis':'REVIEWED_SESSION','formal':True,
        'preview':False,'reviewed':True,
        'proposal_db':session.get('data_path') or _ai_storage_db(workspace_id,write=False),
    })
    if session['status'] not in (financial_review.STATUS_ACCEPTED,
                                 financial_review.STATUS_MODEL):
        context.update(status=financial_ai.STATUS_REVIEW_REQUIRED,
                       reason=('The reviewed session must be REVIEW_ACCEPTED or '
                               'MODEL_GENERATED before AI-assisted forecasting.'))
        return context
    try:
        review_basis=financial_review.session_model_basis(session,allow_generated=True)
    except ValueError as exc:
        context.update(status=financial_ai.STATUS_REVIEW_REQUIRED,reason=str(exc))
        return context
    stored_payload=session.get('model_payload')
    if stored_payload:
        proposal_base=stored_payload
        traditional=stored_payload
        has_traditional=True
    else:
        proposal_base=finance_model.run(
            session['company'],review_basis['data_path'],
            assumptions=review_basis['assumptions'],
            overrides=review_basis['corrections'],as_of=pit,
            history_years=session['years'])
        traditional=None
        has_traditional=False
    context.update({
        'data_db':review_basis['data_path'],'proposal_db':review_basis['data_path'],
        'review_session_id':review_basis['review_session_id'],
        'data_version':review_basis['data_version'],
        'snapshot_hash':review_basis['snapshot_hash'],
        'source_fingerprint':review_basis.get('source_fingerprint'),
        'evidence_filing_ids':review_basis.get('evidence_filing_ids'),
        'review_basis':review_basis,'proposal_base_payload':proposal_base,
        'traditional_payload':traditional,'has_traditional_model':has_traditional,
        'base_assumptions':finance_model.assumption_inputs(
            proposal_base.get('assumptions') or {}),
        'overrides':review_basis.get('corrections'),
        'forecast_years':list(proposal_base.get('forecast_years') or []),
        'history_years':list(proposal_base.get('history_years') or []),
    })
    context['basis_hash']=financial_ai.basis_fingerprint(
        proposal_base,company=context['company'],mode=mode,research_pit=pit,
        review_session_id=context['review_session_id'],
        data_version=context['data_version'],snapshot_hash=context['snapshot_hash'],
        evidence_filing_ids=context['evidence_filing_ids'],
        source_fingerprint=context['source_fingerprint'])
    context['context_hash']=_ai_model_context_hash(context)
    if execution==financial_ai.EXECUTION_REPLAY:
        try:
            archive=financial_ai.load_replay_archive(
                company=context['company'],mode='uploaded',as_of=pit,
                evidence_db_path=context['data_db'],
                evidence_filing_ids=context.get('evidence_filing_ids'),
                base_payload=proposal_base)
        except Exception as exc:
            archive={'status':financial_ai.STATUS_REPLAY_NOT_AVAILABLE,
                     'reason':str(exc)[:300]}
        if (archive.get('status')=='AVAILABLE'
                and archive.get('basis_hash')==context.get('basis_hash')
                and archive.get('review_session_id')==context.get('review_session_id')):
            context['replay_archive']=archive
            context['archive']={key:archive.get(key) for key in
                                ('status','source_path','source_sha256','archive_id',
                                 'archive_label','archive_status','source_environment')}
            context['replay_session_id']=financial_ai.replay_session_id(
                workspace_id,'uploaded',pit,archive['source_sha256'],
                context['basis_hash'])
        else:
            context.update(
                status=financial_ai.STATUS_REPLAY_NOT_AVAILABLE,
                reason=('No offline Replay archive matches this reviewed session, data '
                        'version and snapshot. Nothing is substituted from another '
                        'company or PIT.'))
    return context

def _ai_context_meta(context:dict)->dict:
    return {key:context.get(key) for key in (
        'company','data_mode','research_pit','execution_mode','workspace_id',
        'is_live_call','review_session_id','data_version','snapshot_hash','basis_hash',
        'forecast_years','status','reason','review_session_status',
        'has_traditional_model','replay_session_id','legacy_visible',
        'context_hash')} | {
        'mode':context.get('data_mode')}

def _ai_scope_kwargs(context:dict)->dict:
    scope={'workspace_id':context['workspace_id'],
           'execution_mode':context['execution_mode'],
           'basis_hash':context.get('basis_hash')}
    if context['data_mode']=='uploaded':
        scope['review_session_id']=context.get('review_session_id')
        scope['data_version']=context.get('data_version')
    if context['execution_mode']==financial_ai.EXECUTION_REPLAY:
        scope['replay_session_id']=context.get('replay_session_id')
    return scope

def _ai_scope_rows(context:dict,include_legacy:bool=False)->list[dict]:
    if context.get('status')!='OK' or not context.get('basis_hash'):
        return []
    # Legacy rows in the old global table are inherently cross-workspace data. They
    # stay on disk untouched and are exposed only through the read-only Offline
    # Replay archive, never through a workspace's live approval list.
    include=bool(include_legacy and context['data_mode']=='fixed_demo'
                 and context['execution_mode']==financial_ai.EXECUTION_LIVE)
    rows=financial_ai.stored(
        context['company'],context['data_mode'],context['research_pit'],
        context['proposal_db'],include_legacy=include,**_ai_scope_kwargs(context))
    if include and any(row.get('legacy') for row in rows):
        # The old global table is historical evidence. Revalidate those rows against
        # the committed legacy archive while preserving their stored status fields;
        # an old da_ratio proposal that used assets as the denominator must show the
        # current semantic rejection and must never be approvable in the live scope.
        try:
            archive=financial_ai.load_replay_archive(
                company=context['company'],mode='fixed_demo',
                as_of=context['research_pit'],evidence_db_path=store.DATA_DB,
                base_payload=(context.get('proposal_base_payload')
                              or context.get('traditional_payload')
                              or context.get('base_payload')),
                archive_path=financial_ai.REPLAY_ARCHIVE)
        except Exception:
            archive={}
        revalidated={row.get('proposal_id'):row
                     for row in (archive.get('proposals') or [])}
        for row in rows:
            if not row.get('legacy'):
                continue
            current=revalidated.get(row.get('proposal_id'))
            if not current:
                continue
            row['archived_validation_status']=current.get('archived_validation_status')
            row['archived_approval_status']=current.get('archived_approval_status')
            row['current_validation_status']=current.get('current_validation_status')
            row['current_validation_reasons']=current.get('current_validation_reasons') or []
            row['current_semantic_issues']=current.get('current_semantic_issues') or []
            row['validation_status']=(current.get('current_validation_status')
                                      or row.get('validation_status'))
            row['approval_status']=(current.get('archived_approval_status')
                                    or row.get('approval_status'))
            row['validation_reasons']=row['current_validation_reasons']
            row['semantic_issues']=row['current_semantic_issues']
            row['driver_definition']=(current.get('driver_definition')
                                      or row.get('driver_definition'))
    return rows

def _ai_scope_approved_rows(context:dict)->list[dict]:
    if context.get('status')!='OK' or not context.get('basis_hash'):
        return []
    return financial_ai.approved_proposal_rows(
        context['company'],context['data_mode'],context['research_pit'],
        context['proposal_db'],**_ai_scope_kwargs(context))

def _ai_overlay(rows:list[dict])->dict:
    overlay={}
    for row in rows:
        driver=str(row['driver'])
        if driver.startswith('q4_'):
            overlay[driver]=float(row['proposed'])
        else:
            overlay.setdefault(driver,{})[int(row['year'])]=float(row['proposed'])
    return overlay

def _ai_merge_assumptions(base:dict,overlay:dict)->dict:
    merged={key:(dict(value) if isinstance(value,dict) else value)
            for key,value in (base or {}).items()}
    for key,value in overlay.items():
        if isinstance(value,dict) and isinstance(merged.get(key),dict):
            merged[key]={**merged[key],**value}
        else:
            merged[key]=value
    return merged

def _ai_model_version(payload:dict,mode:str)->str:
    payload=payload or {}
    review=payload.get('review') or {}
    base=(payload.get('model_version') or review.get('base_model_version')
          or finance_model.MODEL_VERSION)
    parts=[str(base)]
    if review.get('model_version'):
        parts.append(str(review['model_version']))
    if payload.get('assumptions_source')=='AI_ASSISTED':
        parts.append('approved-ai')
    return '+'.join(parts)

def _ai_apply_overlay(context:dict,approved_rows:list[dict])->tuple[dict,dict]:
    overlay=_ai_overlay(approved_rows)
    assumptions=_ai_merge_assumptions(context.get('base_assumptions') or {},overlay)
    if 'payout_ratio' in overlay:
        assumptions['payout_ratio_source']='AI_APPROVED_ASSUMPTION'
    assisted=finance_model.run(
        context['company'],context['data_db'],assumptions=assumptions,
        overrides=context.get('overrides'),as_of=context.get('research_pit'),
        mode=context['data_mode'],history_years=context.get('history_years') or None)
    traditional=context.get('traditional_payload')
    if traditional:
        # AI may change only approved future assumptions. The reviewed historical
        # section (including MANUAL_ENTRY provenance and value status) is carried
        # verbatim from the traditional payload; recomputing it from a numeric
        # override map would drop source metadata and make the comparison basis
        # diverge even though the historical values are identical.
        if traditional.get('historical') is not None:
            assisted['historical']=copy.deepcopy(traditional['historical'])
        if context['data_mode']=='uploaded':
            if traditional.get('review') is not None:
                assisted['review']=json.loads(json.dumps(traditional['review'],default=str))
            if traditional.get('input_manifest') is not None:
                assisted['input_manifest']=json.loads(json.dumps(
                    traditional['input_manifest'],default=str))
    assisted['assumptions_source']='AI_ASSISTED'
    assisted['approved_assumptions']=overlay
    _copy_review_metadata(assisted,traditional,approved_assumptions=overlay,
                          what_if=False)
    assisted['ai_assisted']={
        'execution_mode':context['execution_mode'],
        'review_session_id':context.get('review_session_id'),
        'replay_session_id':context.get('replay_session_id'),
        'data_version':context.get('data_version'),
        'snapshot_hash':context.get('snapshot_hash'),
        'basis_hash':context.get('basis_hash'),
        'approved_proposal_ids':[row['proposal_id'] for row in approved_rows],
        'traditional_model_version':_ai_model_version(traditional,context['data_mode']),
        'model_version':_ai_model_version(assisted,context['data_mode']),
        'note':('Recomputed by the existing Python model from APPROVED + VERIFIED '
                'proposals only. The traditional model and the frozen snapshot are '
                'not modified.'),
    }
    return assisted,overlay

def _ai_replay_view(context:dict)->dict:
    response={
        **_ai_context_meta(context),
        'status':financial_ai.STATUS_REPLAY_NOT_AVAILABLE,
        'execution_mode':financial_ai.EXECUTION_REPLAY,
        'is_live_call':False,
        'proposals':[],'count':0,
        'replay':{'session_id':context.get('replay_session_id'),'proposals':[],
                  'count':0,'approved':[],'exists':False},
        'note':('Offline replay reads the archived real AI run. It is not a new live '
                'API call.'),
    }
    if context.get('status')!='OK':
        response.update(status=context.get('status') or financial_ai.STATUS_REPLAY_NOT_AVAILABLE,
                        reason=context.get('reason'))
        return response
    archive=context.get('replay_archive')
    if not archive:
        archive=financial_ai.load_replay_archive(
            company=context['company'],mode=context['data_mode'],
            as_of=context['research_pit'],
            evidence_db_path=context.get('data_db') or store.DATA_DB,
            evidence_filing_ids=context.get('evidence_filing_ids'),
            base_payload=context.get('proposal_base_payload'))
    response.update({
        'status':archive.get('status'),
        'reason':archive.get('reason'),
        'proposals':archive.get('proposals') or [],
        'count':archive.get('count') or 0,
        'evidence_validation':archive.get('evidence_validation'),
        'source_path':archive.get('source_path'),
        'source_sha256':archive.get('source_sha256'),
        'archive_id':archive.get('archive_id'),
        'archive_label':archive.get('archive_label'),
        'archive_status':archive.get('archive_status'),
        'source_environment':archive.get('source_environment'),
        'context_hash':archive.get('context_hash'),
        'source_run_ids':archive.get('source_run_ids') or [],
        'model_versions':archive.get('model_versions') or [],
        'engine_model_version':archive.get('engine_model_version'),
        'prompt_versions':archive.get('prompt_versions') or [],
        'usage_status':archive.get('usage_status'),
        'tokens':archive.get('tokens'),
        'archive_complete':archive.get('archive_complete',False),
        'limitation_codes':archive.get('limitation_codes') or [],
        'note':archive.get('note') or response['note'],
    })
    if archive.get('status')=='AVAILABLE' and context.get('basis_hash'):
        replay_id=context.get('replay_session_id') or financial_ai.replay_session_id(
            context['workspace_id'],context['data_mode'],context['research_pit'],
            archive['source_sha256'],context['basis_hash'])
        context['replay_session_id']=replay_id
        replay_rows=financial_ai.stored(
            context['company'],context['data_mode'],context['research_pit'],
            context['proposal_db'],**_ai_scope_kwargs(context))
        response['replay_session_id']=replay_id
        response['replay']={
            'session_id':replay_id,
            'proposals':replay_rows,
            'count':len(replay_rows),
            'approved':[row['proposal_id'] for row in replay_rows
                        if row.get('approval_status')==financial_ai.STATUS_APPROVED],
            'exists':bool(replay_rows),
            'note':('Independent replay session. Original archived proposals and their '
                    'approval records are unchanged.'),
        }
    return response

def _ai_comparison(context:dict)->dict:
    response={
        **_ai_context_meta(context),
        'proposals':[],'approved_proposals':[],
        'traditional_assumptions':context.get('base_assumptions') or {},
        'approved_assumptions':{},
        'comparison':None,'basis':{},
        'traditional_model_version':_ai_model_version(
            context.get('traditional_payload'),context['data_mode']),
        'ai_model_version':None,
    }
    if context.get('status')!='OK':
        response['status']=context.get('status')
        response['reason']=context.get('reason')
        return response
    if context['data_mode']=='uploaded' and not context.get('has_traditional_model'):
        response.update(status='NOT_RUN',
                        reason=('Generate the reviewed Traditional Model first. The '
                                'AI-assisted model is compared only against the formal '
                                'reviewed model.'))
        return response
    rows=_ai_scope_rows(context)
    approved_rows=_ai_scope_approved_rows(context)
    archive_available=bool((context.get('archive') or {}).get('source_sha256'))
    response['proposals']=rows
    response['legacy_count']=sum(1 for row in rows if row.get('legacy'))
    response['archive_available']=archive_available
    has_ai_run=bool(rows) or (
        context['execution_mode']==financial_ai.EXECUTION_REPLAY and archive_available)
    if not approved_rows:
        status='NOT_APPROVED' if has_ai_run else 'NOT_RUN'
        if has_ai_run:
            reason=('AI proposals exist for this scope, but none are both APPROVED and '
                    'VERIFIED. No AI-assisted figures were computed.')
            if context['data_mode']=='fixed_demo':
                if context['execution_mode']==financial_ai.EXECUTION_REPLAY \
                        and archive_available and not rows:
                    reason=('The archived proposals are unapproved in this independent '
                            'demo session. Import the archive and approve copies before '
                            'comparing.')
        else:
            reason=('No AI proposals exist for this scope. Run live_api or use the '
                    'archived offline replay first.')
            if context['data_mode']=='fixed_demo' and archive_available \
                    and context['execution_mode']==financial_ai.EXECUTION_LIVE:
                reason+=(' A historical real run is available in Offline Replay.')
        response.update(status=status,reason=reason,approved_assumptions={})
        response['basis']={
            'company':context['company'],'mode':context['data_mode'],
            'research_pit':context['research_pit'],
            'forecast_years':context.get('forecast_years') or [],
            'workspace_id':context['workspace_id'],
            'review_session_id':context.get('review_session_id'),
            'data_version':context.get('data_version'),
            'snapshot_hash':context.get('snapshot_hash'),
            'basis_hash':context.get('basis_hash'),
            'execution_mode':context['execution_mode'],
            'same_company':True,'same_pit':True,'same_forecast_window':True,
            'same_historical_inputs':None,
            'comparison_computed':False,
        }
        return response
    if not context.get('traditional_payload'):
        response.update(status='NOT_RUN',
                        reason='The traditional model payload is unavailable.')
        return response
    try:
        assisted,overlay=_ai_apply_overlay(context,approved_rows)
    except ValueError as exc:
        response.update(status='AI_REJECTED',reason=str(exc))
        return response
    comparison=financial_comparison.compare_payloads(
        context['traditional_payload'],assisted,overlay=overlay)
    response.update({
        'status':comparison.get('status'),
        'reason':comparison.get('reason'),
        'approved_assumptions':overlay,
        'approved_proposals':approved_rows,
        'comparison':comparison,
        'ai_model_version':_ai_model_version(assisted,context['data_mode']),
        'basis':{
            'company':context['company'],'mode':context['data_mode'],
            'research_pit':context['research_pit'],
            'forecast_years':comparison.get('forecast_years') or [],
            'workspace_id':context['workspace_id'],
            'review_session_id':context.get('review_session_id'),
            'data_version':context.get('data_version'),
            'snapshot_hash':context.get('snapshot_hash'),
            'basis_hash':context.get('basis_hash'),
            'execution_mode':context['execution_mode'],
            'model_version':comparison.get('model_version'),
            'same_company':(comparison.get('basis') or {}).get('same_company'),
            'same_pit':(comparison.get('basis') or {}).get('same_pit'),
            'same_forecast_window':(comparison.get('basis') or {}).get('same_forecast_window'),
            'same_historical_inputs':(comparison.get('basis') or {}).get(
                'same_historical_inputs'),
            'base_assumptions_equal_except_approved_ai':(
                comparison.get('basis') or {}).get(
                    'base_assumptions_equal_except_approved_ai'),
            'wacc_equal':(comparison.get('basis') or {}).get('wacc_equal'),
            'terminal_growth_equal':(comparison.get('basis') or {}).get(
                'terminal_growth_equal'),
            'comparison_computed':comparison.get('status')=='OK',
        },
    })
    return response

def _actual_comparison_view(request:Request,mode:str,as_of:str|None,
                            session_id:str|None,execution:str)->dict:
    if mode!='fixed_demo':
        result={
            'status':'NOT_AVAILABLE','mode':mode,'rows':[],
            'reason':('Forecast-vs-actual evaluation is available only for the Fixed '
                      'Demo. Uploaded/reviewed data does not have a certified future '
                      'actual, so only Traditional vs AI-assisted is shown.'),
            'dcf_per_share':None,'execution_mode':execution,
            'is_live_call':execution==financial_ai.EXECUTION_LIVE,
        }
        try:
            context=_model_context(request,mode,as_of,session_id,require_model=True)
            result.update({
                'company':context['company'],'data_mode':context['data_mode'],
                'research_pit':context['research_pit'],
                'workspace_id':context['workspace_id'],
                'review_session_id':(context.get('review_session') or {}).get('session_id'),
                'data_version':context.get('data_version'),
                'snapshot_hash':context.get('snapshot_hash'),
            })
        except Exception:
            pass
        return result
    try:
        context=_ai_context(request,'fixed_demo',as_of,None,execution,write=False)
    except HTTPException:
        raise
    except Exception as exc:
        return {'status':'ERROR','mode':mode,'rows':[],
                'reason':f'AI scope could not be resolved for the evaluation: {exc}'}
    rows=_ai_scope_rows(context) if context.get('status')=='OK' else []
    approved=_ai_scope_approved_rows(context) if context.get('status')=='OK' else []
    assisted=None; overlay=None; ai_error=None
    if approved:
        try:
            assisted,overlay=_ai_apply_overlay(context,approved)
        except ValueError as exc:
            ai_error=str(exc)
    archive_available=bool((context.get('archive') or {}).get('source_sha256'))
    ai_present=bool(rows) or (execution==financial_ai.EXECUTION_REPLAY and archive_available)
    result=financial_comparison.compare_actual(
        context.get('traditional_payload'),assisted,overlay=overlay,
        db_path=store.DATA_DB,ai_present=ai_present)
    meta=_ai_context_meta(context)
    meta.pop('status',None); meta.pop('reason',None)
    result.update({
        **meta,
        'execution_mode':execution,
        'is_live_call':execution==financial_ai.EXECUTION_LIVE,
        'proposal_count':len(rows),
        'approved_count':len(approved),
        'approved_proposal_ids':[row['proposal_id'] for row in approved],
        'ai_error':ai_error,
    })
    if ai_error:
        result['status']='AI_REJECTED'
        result['reason']=ai_error
    return result


@app.get('/api/model/{company}/actual-comparison')
@app.get('/api/model/000333/actual-comparison')
def actual_comparison(request:Request,mode:Literal['fixed_demo','uploaded']='fixed_demo',
                      as_of:str|None=None,session_id:str|None=None,
                      execution:Literal['live_api','offline_replay']='live_api'):
    return _actual_comparison_view(request,mode,as_of,session_id,execution)


@app.get('/api/model/{company}/ai-proposals')
@app.get('/api/model/000333/ai-proposals')
def ai_proposals(request:Request,mode:Literal['fixed_demo','uploaded']='fixed_demo',
                 as_of:str|None=None,session_id:str|None=None,
                 execution:Literal['live_api','offline_replay']='live_api'):
    context=_ai_context(request,mode,as_of,session_id,execution,write=False)
    if execution==financial_ai.EXECUTION_REPLAY:
        return _ai_replay_view(context)
    if context.get('status')!='OK':
        return {**_ai_context_meta(context),'proposals':[],'count':0,'approved':[],
                'note':context.get('reason')}
    rows=_ai_scope_rows(context)
    approved_rows=_ai_scope_approved_rows(context)
    approved_ids={row['proposal_id'] for row in approved_rows}
    for row in rows:
        row['approved_applicable']=row['proposal_id'] in approved_ids
    legacy_count=sum(1 for row in rows if row.get('legacy'))
    note=('Live API proposals in this workspace. Only APPROVED + VERIFIED rows enter '
          'the model.')
    if legacy_count and context['data_mode']=='fixed_demo':
        note+=(f' {legacy_count} legacy row(s) are read-only historical evidence; use '
               'Offline Replay to approve independent copies.')
    usage=_sanitized_usage(financial_ai.run_usage(
        context['company'],context['data_mode'],context['research_pit'],
        context['proposal_db'],**_ai_scope_kwargs(context)))
    return {**_ai_context_meta(context),'proposals':rows,'count':len(rows),
            'approved':approved_rows,'legacy_count':legacy_count,'note':note,
            'usage':usage,'latest_usage':usage[0] if usage else None}

@app.post('/api/model/{company}/ai-investigate')
@app.post('/api/model/000333/ai-investigate')
def ai_investigate(request:Request,body:AiInvestigateInput):
    if body.execution==financial_ai.EXECUTION_REPLAY:
        return {'status':financial_ai.STATUS_REPLAY_ONLY,
                'execution_mode':financial_ai.EXECUTION_REPLAY,
                'is_live_call':False,'assumptions_unchanged':True,'proposals':[],
                'reason':('Offline replay reads the archived real run and never calls '
                          'the provider. Use the AI Replay endpoint.')}
    context=_ai_context(request,body.mode,body.as_of,body.session_id,
                        financial_ai.EXECUTION_LIVE,write=True)
    if context.get('status')!='OK':
        raise HTTPException(409,{
            'status':context.get('status'),'reason':context.get('reason'),
            'proposals':[],'assumptions_unchanged':True})
    try:
        result=financial_ai.investigate(
            context['company'],body.mode,context['research_pit'],context['data_db'],
            confirm_paid=body.confirm_paid,max_rounds=body.max_rounds,
            proposal_db_path=context['proposal_db'],
            base_payload=context.get('proposal_base_payload'),
            base_assumptions=context.get('base_assumptions'),
            overrides=context.get('overrides'),
            source_fingerprint=context.get('source_fingerprint'),
            evidence_filing_ids=context.get('evidence_filing_ids'),
            context_hash=context.get('context_hash'),
            **_ai_scope_kwargs(context))
        if result.get('status') in financial_ai.AI_FAILURE_STATUSES:
            # A synchronous provider failure is not a successful prediction. Do not
            # let the UI treat a 200 response as a usable proposal set.
            raise HTTPException(502,{
                'status':result.get('status') or financial_ai.STATUS_AI_FAILED,
                'failure_code':result.get('failure_code'),
                'reason':result.get('reason','AI provider call failed'),
                'proposals':[],
                'assumptions_unchanged':True,
                'run_id':result.get('run_id'),
                'attempts':result.get('attempts') or [],
                'attempt_count':result.get('attempt_count',0),
                'finish_reason':result.get('finish_reason'),
                'tokens':result.get('tokens'),
                'requests':result.get('requests'),
                'elapsed_ms':result.get('elapsed_ms'),
                'context_hash':result.get('context_hash'),
            })
        result.setdefault('execution_mode',financial_ai.EXECUTION_LIVE)
        result['is_live_call']=result.get('status') not in (
            financial_ai.STATUS_NOT_CONFIGURED,financial_ai.STATUS_NOT_AUTHORISED)
        return result
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(422,str(exc))
    except Exception as exc:
        raise HTTPException(502,'AI investigation failed: '+str(exc)[:300])

@app.post('/api/model/{company}/ai-decide')
@app.post('/api/model/000333/ai-decide')
def ai_decide(request:Request,body:AiDecideInput):
    context=_ai_context(request,body.mode,body.as_of,body.session_id,body.execution,
                        write=False)
    if context.get('status')!='OK':
        raise HTTPException(409,{'status':context.get('status'),
                                 'reason':context.get('reason')})
    try:
        result=financial_ai.decide(
            context['company'],body.mode,context['research_pit'],
            context['proposal_db'],body.decisions,**_ai_scope_kwargs(context))
    except KeyError as exc:
        raise HTTPException(404,str(exc))
    except ValueError as exc:
        raise HTTPException(422,str(exc))
    return {**result,**_ai_context_meta(context)}

@app.get('/api/model/{company}/ai-replay')
@app.get('/api/model/000333/ai-replay')
def ai_replay(request:Request,mode:Literal['fixed_demo','uploaded']='fixed_demo',
              as_of:str|None=None,session_id:str|None=None):
    context=_ai_context(request,mode,as_of,session_id,
                        financial_ai.EXECUTION_REPLAY,write=False)
    return _ai_replay_view(context)

@app.post('/api/model/{company}/ai-replay/import')
@app.post('/api/model/000333/ai-replay/import')
def ai_replay_import(request:Request,body:AiReplayImportInput):
    context=_ai_context(request,body.mode,body.as_of,body.session_id,
                        financial_ai.EXECUTION_REPLAY,write=True)
    if context.get('status')!='OK':
        return {**_ai_context_meta(context),'status':context.get('status'),
                'reason':context.get('reason'),'proposals':[],'count':0}
    try:
        imported=financial_ai.import_replay(
            context['company'],body.mode,context['research_pit'],
            context['proposal_db'],workspace_id=context['workspace_id'],
            evidence_db_path=context.get('data_db') or store.DATA_DB,
            evidence_filing_ids=context.get('evidence_filing_ids'),
            base_payload=context.get('proposal_base_payload'),
            review_session_id=context.get('review_session_id'),
            data_version=context.get('data_version'),
            snapshot_hash=context.get('snapshot_hash'),
            source_fingerprint=context.get('source_fingerprint'),
            basis_hash=context.get('basis_hash'))
    except ValueError as exc:
        raise HTTPException(422,str(exc))
    if imported.get('status')!='OK':
        return imported
    return _ai_replay_view(context)

@app.post('/api/model/{company}/ai-replay/export')
@app.post('/api/model/000333/ai-replay/export')
def ai_replay_export(request:Request,body:AiArchiveExportInput):
    """Write a versioned Offline Replay archive from a real live run.

    This endpoint makes no provider call. It copies the live proposals and their
    stored prompt/response/usage metadata into a new read-only archive and updates
    the manifest current pointer; previous archives remain historical.
    """
    if not body.confirm:
        raise HTTPException(409,{'status':'CONFIRMATION_REQUIRED',
            'reason':'Confirm that the current live run should be written to a new '
                     'Offline Replay archive. No paid API call is made by this action.'})
    context=_ai_context(request,body.mode,body.as_of,body.session_id,
                        financial_ai.EXECUTION_LIVE,write=False)
    if context.get('status')!='OK':
        raise HTTPException(409,{'status':context.get('status'),
                                 'reason':context.get('reason')})
    try:
        result=financial_ai.build_replay_archive(
            context['company'],body.mode,context['research_pit'],
            context.get('traditional_payload') or {},context['proposal_db'],
            workspace_id=context['workspace_id'],execution_mode=financial_ai.EXECUTION_LIVE,
            review_session_id=context.get('review_session_id'),
            data_version=context.get('data_version'),
            snapshot_hash=context.get('snapshot_hash'),
            basis_hash=context.get('basis_hash'),
            context_hash=context.get('context_hash'),
            source_fingerprint=context.get('source_fingerprint'),
            run_id=body.run_id,label=body.label)
        result.update({'data_mode':body.mode,'company':context['company'],
                       'research_pit':context['research_pit'],
                       'replay_supported_mode':True,
                       'note':('New versioned Offline Replay archive written. Previous '
                               'archives remain unchanged as history.')})
        return result
    except ValueError as exc:
        raise HTTPException(409,str(exc))
    except Exception as exc:
        raise HTTPException(500,'Archive export failed: '+str(exc)[:300])


@app.get('/api/model/{company}/ai-model')
@app.get('/api/model/000333/ai-model')
def ai_model(request:Request,mode:Literal['fixed_demo','uploaded']='fixed_demo',
             as_of:str|None=None,session_id:str|None=None,
             execution:Literal['live_api','offline_replay']='live_api'):
    model_ctx=_model_context(request,mode,as_of,session_id,require_model=True)
    if model_ctx.get('preview') or not model_ctx.get('formal'):
        raise HTTPException(409,{'status':'AI_REVIEW_REQUIRED',
            'reason':'The AI-assisted model requires a reviewed or fixed-demo basis.'})
    resolved=_resolve_ai_base(request,model_ctx,mode=mode,as_of=as_of,
        session_id=session_id,execution=execution)
    assisted=resolved['assisted']; overlay=resolved['overlay']
    comparison=financial_comparison.compare_payloads(
        model_ctx['base_payload'],assisted,overlay=overlay)
    if comparison.get('status')!='OK':
        raise HTTPException(409,{'status':comparison.get('status') or 'NOT_COMPARABLE',
                                 'reason':comparison.get('reason')})
    _copy_review_metadata(assisted,model_ctx['base_payload'],
                          approved_assumptions=overlay,what_if=False)
    _annotate_model(assisted,model_ctx,model_source='AI_ASSISTED',what_if=False,
                    base_model_source='TRADITIONAL',
                    wacc_basis=_base_wacc_basis(model_ctx['base_payload']),
                    ai_info=_ai_info(resolved,what_if=False))
    assisted['comparison']=comparison
    return assisted

@app.get('/api/model/{company}/comparison')
@app.get('/api/model/000333/comparison')
def ai_comparison(request:Request,mode:Literal['fixed_demo','uploaded']='fixed_demo',
                  as_of:str|None=None,session_id:str|None=None,
                  execution:Literal['live_api','offline_replay']='live_api'):
    context=_ai_context(request,mode,as_of,session_id,execution,write=False)
    return _ai_comparison(context)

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
    workspace_id=workspace(request)
    company,year,as_of,data_path=body.company,body.year,body.as_of_date,None
    if body.session_id:
        try:
            session=financial_review.get_session(body.session_id,workspace_id)
        except KeyError:
            raise HTTPException(404,'Review session not found in this workspace')
        if session['status'] in (financial_review.STATUS_AWAITING_SUPPLEMENT,
                                 financial_review.STATUS_STOPPED):
            raise HTTPException(409,'Review data is incomplete; supply the missing '
                                     'documents before running the investigation')
        if body.company and body.company!=session['company']:
            raise HTTPException(422,'Company does not match the review session')
        company=session['company']
        year=max(session['years'])
        as_of=session['as_of_date']
        data_path=financial_review.session_data_path(session)
    if data_path is None:
        data_path=str(workspace_data_db(workspace_id))
    try:
        return financial_live.start_live_investigation(
            workspace_id,company,year,as_of,body.max_rounds,body.confirm_paid,
            body.challenge,body.session_id,data_path=data_path)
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
# Financial modelling (Fixed Demo stays Midea; uploaded follows the reviewed company)
# --------------------------------------------------------------------------- #

MODEL_COMPANY = '000333'
MODEL_SCENARIOS = ('base', 'bull', 'bear')


def _fixed_demo_payload():
    return finance_model.run(MODEL_COMPANY, store.DATA_DB, mode='fixed_demo')


def _model_context(request:Request, mode:str, as_of:str|None=None,
                   session_id:str|None=None, require_model:bool=True)->dict:
    """Resolve the exact model data basis without silently falling back.

    Fixed Demo is the immutable bundled seed. Uploaded with a session_id is the
    reviewed workspace snapshot (and requires a generated model); Uploaded without
    a session is explicitly an unreviewed preview. The context is the only source
    of the model's data path, PIT, corrections, analyst assumptions and data version.
    """
    requested_company=_path_company(request)
    workspace_id=workspace(request)
    if mode=='fixed_demo':
        if requested_company!=MODEL_COMPANY:
            raise HTTPException(422,'Fixed Demo is available for Midea 000333 only')
        payload=_fixed_demo_payload()
        return {
            'status':'OK','data_mode':'fixed_demo','data_basis':'FIXED_DEMO_FROZEN_SEED',
            'formal':True,'preview':False,'reviewed':False,'workspace_id':workspace_id,
            'company':MODEL_COMPANY,'research_pit':financial_modes.DEMO_PIT,
            'data_db':store.DATA_DB,'base_payload':payload,'traditional_payload':payload,
            'base_assumptions':finance_model.assumption_inputs(payload.get('assumptions') or {}),
            'overrides':None,'analyst_assumptions':{},
            'review_session':None,'review_basis':None,'data_version':None,
            'snapshot_hash':None,'source_fingerprint':None,'evidence_filing_ids':None,
            'model_version':payload.get('model_version'),
            'forecast_years':list(payload.get('forecast_years') or []),
            'history_years':list(payload.get('history_years') or []),
        }
    if session_id:
        try:
            session=financial_review.get_session(session_id,workspace_id)
        except KeyError:
            raise HTTPException(404,'Review session not found in this workspace')
        if session.get('company')!=requested_company:
            raise HTTPException(422,'Company does not match the review session')
        if as_of and as_of!=session['as_of_date']:
            raise HTTPException(422,'as_of does not match the review session PIT')
        if session['status'] not in (financial_review.STATUS_ACCEPTED,
                                     financial_review.STATUS_MODEL):
            raise HTTPException(409,{'status':'REVIEW_REQUIRED',
                'reason':('The review session must be REVIEW_ACCEPTED or '
                          'MODEL_GENERATED before formal modelling.')})
        try:
            basis=financial_review.session_model_basis(session,allow_generated=True)
        except ValueError as exc:
            raise HTTPException(409,{'status':'REVIEW_REQUIRED','reason':str(exc)})
        payload=session.get('model_payload')
        if require_model and not payload:
            raise HTTPException(409,{'status':'TRADITIONAL_NOT_GENERATED',
                'reason':('Generate the reviewed Traditional Model first. The model '
                          'page cannot silently use an unreviewed default.')})
        if not payload:
            payload=finance_model.run(
                session['company'],basis['data_path'],assumptions=basis['assumptions'],
                overrides=basis['corrections'],as_of=basis['as_of'],
                history_years=session['years'])
        return {
            'status':'OK','data_mode':'uploaded','data_basis':'REVIEWED_SESSION',
            'formal':True,'preview':False,'reviewed':True,'workspace_id':workspace_id,
            'company':session['company'],'research_pit':session['as_of_date'],
            'data_db':basis['data_path'],'base_payload':payload,
            'traditional_payload':payload,
            'base_assumptions':finance_model.assumption_inputs(payload.get('assumptions') or {}),
            'overrides':basis.get('corrections'),'analyst_assumptions':basis.get('analyst_assumptions') or {},
            'review_session':session,'review_basis':basis,
            'data_version':session['data_version'],
            'snapshot_hash':basis.get('snapshot_hash'),
            'source_fingerprint':session.get('source_fingerprint'),
            'evidence_filing_ids':basis.get('evidence_filing_ids'),
            'model_version':payload.get('model_version'),
            'forecast_years':list(payload.get('forecast_years') or []),
            'history_years':list(payload.get('history_years') or []),
        }
    # Uploaded without a review session is a clearly-marked unreviewed preview.
    preview_path=workspace_data_db(workspace_id,create=False)
    bundled=Path(preview_path).resolve()==Path(store.DATA_DB).resolve()
    payload=finance_model.run(requested_company,preview_path,as_of=as_of,mode='uploaded')
    return {
        'status':'OK','data_mode':'uploaded',
        'data_basis':('PREVIEW_UNREVIEWED_BUNDLED' if bundled
                      else 'PREVIEW_UNREVIEWED_WORKSPACE'),
        'formal':False,'preview':True,'reviewed':False,'workspace_id':workspace_id,
        'company':requested_company,'research_pit':as_of or date.today().isoformat(),
        'data_db':preview_path,'base_payload':payload,'traditional_payload':payload,
        'base_assumptions':finance_model.assumption_inputs(payload.get('assumptions') or {}),
        'overrides':None,'analyst_assumptions':{},
        'review_session':None,'review_basis':None,'data_version':None,
        'snapshot_hash':None,'source_fingerprint':None,'evidence_filing_ids':None,
        'model_version':payload.get('model_version'),
        'forecast_years':list(payload.get('forecast_years') or []),
        'history_years':list(payload.get('history_years') or []),
    }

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
    session_id:str|None=None
    execution:Literal['live_api','offline_replay']='live_api'
    what_if:bool=True
    base_model_source:Literal['TRADITIONAL','AI_ASSISTED']|None=None
    wacc_basis:dict|None=None
    expected_context_hash:str|None=None

Q4_ASSUMPTIONS=('q4_revenue_growth','q4_gross_margin','q4_net_margin','q4_cfo_margin')


def _annotate_model(payload:dict, context:dict, *, model_source:str='TRADITIONAL',
                    what_if:bool=False, base_model_source:str|None=None,
                    wacc_basis:dict|None=None, ai_info:dict|None=None,
                    formal:bool|None=None) -> dict:
    if formal is None:
        formal=bool(context.get('formal')) and not what_if
    model_context=financial_model_context.build_context(
        payload,data_mode=context['data_mode'],data_basis=context['data_basis'],
        formal=formal and not what_if,preview=bool(context.get('preview')),
        reviewed=bool(context.get('reviewed')),
        workspace_id=context['workspace_id'],research_pit=context['research_pit'],
        review_session_id=context.get('review_session_id') or
            ((context.get('review_session') or {}).get('session_id')),
        data_version=context.get('data_version'),
        snapshot_hash=context.get('snapshot_hash'),
        source_fingerprint=context.get('source_fingerprint'),
        model_source=model_source,what_if=what_if,
        base_model_source=base_model_source,wacc_basis=wacc_basis,ai_info=ai_info)
    payload['model_context']=model_context
    payload['wacc_calculation']=model_context.get('wacc_basis')
    return payload


def _model_payload(assumptions:dict|None=None,scenarios=MODEL_SCENARIOS,as_of:str|None=None,
                   mode:str='uploaded',company:str=MODEL_COMPANY) -> dict:
    """Legacy internal helper retained for review-impact callers that have no request."""
    if mode=='fixed_demo':
        return finance_model.run(MODEL_COMPANY,store.DATA_DB,assumptions=assumptions,
                                 scenarios=scenarios,as_of=financial_modes.DEMO_PIT,mode=mode)
    return finance_model.run(_company_code(company),store.DATA_DB,assumptions=assumptions,
                             scenarios=scenarios,as_of=as_of,mode=mode)


def _validate_assumptions(raw:dict)->dict:
    clean:dict={}
    for key,value in (raw or {}).items():
        # base_year and tax_rate_defaulted are payload metadata, not editable API
        # assumptions. Applied-state exports may include the engine input snapshot,
        # so ignore these two without letting a client move the base year.
        if key in ('base_year','tax_rate_defaulted'):
            continue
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

def _year_get(mapping,year):
    if not isinstance(mapping,dict):
        return None
    if year in mapping:
        return mapping[year]
    return mapping.get(str(year))


def _assumption_inputs(payload:dict)->dict:
    return (payload.get('assumption_inputs') or
            finance_model.assumption_inputs(payload.get('assumptions') or {}))


def _assumption_close(left,right,tolerance:float=1e-9)->bool:
    if isinstance(left,dict) and isinstance(right,dict):
        if set(left)!=set(right):
            return False
        return all(_assumption_close(left[key],right[key],tolerance) for key in left)
    if isinstance(left,(int,float)) and isinstance(right,(int,float)) \
            and not isinstance(left,bool) and not isinstance(right,bool):
        return abs(float(left)-float(right))<=tolerance
    return left==right


def _merge_assumption_inputs(base:dict|None,provided:dict|None)->dict:
    base=dict(base or {})
    for key,value in (provided or {}).items():
        if isinstance(value,dict) and isinstance(base.get(key),dict):
            base[key]={**base[key],**value}
        else:
            base[key]=value
    return base


def _run_context_model(context:dict,assumptions:dict,scenarios=MODEL_SCENARIOS)->dict:
    return finance_model.run(
        context['company'],context['data_db'],assumptions=assumptions,scenarios=scenarios,
        overrides=(context.get('overrides') or None),as_of=context['research_pit'],
        mode=context['data_mode'],history_years=context.get('history_years') or None)


def _reviewed_wacc_data(payload:dict,context:dict)->dict:
    base_year=(payload.get('assumptions') or {}).get('base_year')
    ratios=(payload.get('historical') or {}).get('ratios') or {}
    statements_payload=(payload.get('historical') or {}).get('statements') or {}
    base_ratio=_year_get(ratios,base_year) or {}
    base_statement=_year_get(statements_payload,base_year) or {}
    filing=base_statement.get('filing') or {}
    published=filing.get('published_at') or context.get('research_pit')
    share_source=(payload.get('assumptions') or {}).get('shares_outstanding_source') or {}
    published_share=share_source.get('published_at') or published
    formal=bool(context.get('formal'))
    verified=formal and (bool(context.get('reviewed')) or context.get('data_mode')=='fixed_demo')
    prefix=('FIXED_DEMO_FROZEN_SEED' if context.get('data_mode')=='fixed_demo'
            else 'REVIEWED_SESSION' if context.get('reviewed') else 'PREVIEW_UNREVIEWED')
    tax=_year_get(base_ratio,'tax_rate')
    debt_thousand=_year_get(base_ratio,'debt')
    debt=(float(debt_thousand)/1000.0 if debt_thousand is not None else None)
    shares=(payload.get('assumptions') or {}).get('shares_outstanding')
    share_disclosed=bool(share_source.get('shares'))
    data={
        'data_basis':context.get('data_basis'),
        'formal':formal,
        'reviewed':bool(context.get('reviewed')),
        'available':verified,
        'reason':None if verified else 'Only a fixed-demo seed or a reviewed session may auto-fill reviewed financial inputs.',
        'tax_rate':{
            'value':tax,'available':bool(verified and tax is not None),
            'fiscal_year':base_year,'date':published,'unit':'decimal',
            'source':('FIXED_DEMO_FROZEN_SEED_EFFECTIVE_TAX_RATE'
                      if context.get('data_mode')=='fixed_demo'
                      else 'REVIEWED_SESSION_EFFECTIVE_TAX_RATE' if context.get('reviewed')
                      else 'PREVIEW_UNREVIEWED'),
            'abnormal':(tax is not None and not 0.0<=float(tax)<=0.5),
        },
        'interest_bearing_debt':{
            'value':debt,'available':bool(verified and debt is not None),'fiscal_year':base_year,
            'date':published,'unit':'CNY_million','source_value':debt_thousand,
            'source_unit':'CNY_thousand',
            'source':('FIXED_DEMO_FROZEN_SEED_INTEREST_BEARING_DEBT_BOOK_VALUE_PROXY'
                      if context.get('data_mode')=='fixed_demo'
                      else 'REVIEWED_SESSION_INTEREST_BEARING_DEBT_BOOK_VALUE_PROXY'
                      if context.get('reviewed') else 'PREVIEW_UNREVIEWED'),
        },
        'shares_outstanding':{
            'value':shares,'available':bool(verified and shares and share_disclosed),
            'date':published_share,'unit':'shares',
            'source':('FIXED_DEMO_FROZEN_SEED_SHARE_CAPITAL'
                      if context.get('data_mode')=='fixed_demo'
                      else 'REVIEWED_SESSION_SHARE_CAPITAL' if context.get('reviewed')
                      else 'PREVIEW_UNREVIEWED'),
        },
        'market_value_unit':'CNY_million',
        'prefix':prefix,
    }
    return data


def _validate_wacc_basis(basis:dict,payload:dict,context:dict,wacc:float,
                         terminal_growth:float)->dict:
    reviewed=_reviewed_wacc_data(payload,context)
    valuation_date=((payload.get('valuation') or {}).get('valuation_date')
                    or context.get('research_pit'))
    return financial_wacc.validate_wacc_basis(
        basis,expected_wacc=wacc,expected_terminal_growth=terminal_growth,
        reviewed=reviewed,research_pit=context['research_pit'],
        valuation_date=valuation_date)


def _base_wacc_basis(payload:dict)->dict:
    return (((payload.get('model_context') or {}).get('wacc_basis'))
            or financial_model_context.default_wacc_basis(payload))


def _canonical(value):
    if isinstance(value,dict):
        return {str(key):_canonical(item) for key,item in sorted(value.items(),
                                                                 key=lambda pair:str(pair[0]))}
    if isinstance(value,list):
        return [_canonical(item) for item in value]
    if isinstance(value,float):
        return round(value,10)
    return value


def _wacc_basis_signature(basis:dict|None):
    if not basis:
        return None
    mode=basis.get('mode') or basis.get('method')
    if mode=='manual':
        return ('manual',_canonical(basis.get('wacc')),
                _canonical(basis.get('terminal_growth')),
                _canonical((basis.get('inputs') or {}).get('manual_wacc')))
    if mode=='capm':
        return ('capm',_canonical(basis.get('wacc')),
                _canonical(basis.get('terminal_growth')),
                _canonical(basis.get('inputs') or {}),
                _canonical(basis.get('sources') or {}),
                _canonical(basis.get('dates') or {}))
    return (mode,_canonical(basis))


def _ai_info(resolved:dict,*,what_if:bool=False)->dict:
    return {
        'execution_mode':resolved['context'].get('execution_mode'),
        'review_session_id':resolved['context'].get('review_session_id'),
        'data_version':resolved['context'].get('data_version'),
        'snapshot_hash':resolved['context'].get('snapshot_hash'),
        'basis_hash':resolved['basis_hash'],
        'replay_session_id':resolved['context'].get('replay_session_id'),
        'approved_proposal_ids':[row['proposal_id'] for row in resolved['approved']],
        'approved_assumptions':resolved['overlay'],
        'approved_prompt_versions':sorted({str(row.get('model_version'))
                                           for row in resolved['approved']
                                           if row.get('model_version')}),
        'what_if':what_if,
    }


def _resolve_ai_base(request:Request,context:dict,*,mode:str,as_of:str|None,
                     session_id:str|None,execution:str)->dict:
    ai_context=_ai_context(request,mode,as_of,session_id,execution,write=False)
    if ai_context.get('status')!='OK':
        raise HTTPException(409,{'status':ai_context.get('status'),
            'reason':ai_context.get('reason')})
    if (ai_context.get('data_mode')!=context.get('data_mode')
            or ai_context.get('research_pit')!=context.get('research_pit')):
        raise HTTPException(409,{'status':'AI_REVALIDATION_REQUIRED',
            'reason':'The AI scope does not match the current model data/PIT basis.'})
    review_session_id=context.get('review_session_id') or \
        ((context.get('review_session') or {}).get('session_id'))
    uploaded=context['data_mode']=='uploaded'
    expected=financial_ai.basis_fingerprint(
        context['base_payload'],company=context['company'],mode=context['data_mode'],
        research_pit=context['research_pit'],
        review_session_id=review_session_id if uploaded else None,
        data_version=context.get('data_version') if uploaded else None,
        snapshot_hash=context.get('snapshot_hash') if uploaded else None,
        evidence_filing_ids=context.get('evidence_filing_ids') if uploaded else None,
        source_fingerprint=context.get('source_fingerprint') if uploaded else None)
    if expected!=ai_context.get('basis_hash'):
        raise HTTPException(409,{'status':'AI_REVALIDATION_REQUIRED',
            'reason':('The approved AI assumptions were validated on another model '
                      'version, data version or basis. Re-run validation and human '
                      'approval before using the AI-assisted model.')})
    approved=_ai_scope_approved_rows(ai_context)
    if not approved:
        raise HTTPException(409,{'status':'NOT_APPROVED',
            'reason':('No APPROVED + VERIFIED AI assumptions exist for the current '
                      'model basis. The traditional model is unchanged.')})
    assisted,overlay=_ai_apply_overlay(ai_context,approved)
    return {'context':ai_context,'approved':approved,'assisted':assisted,
            'overlay':overlay,'basis_hash':expected}


def _copy_review_metadata(payload:dict,source:dict|None,*,approved_assumptions=None,
                          what_if:bool=False)->dict:
    if not source:
        return payload
    if source.get('review') is not None:
        payload['review']=json.loads(json.dumps(source['review'],default=str))
    if source.get('input_manifest') is not None:
        payload['input_manifest']=json.loads(json.dumps(source['input_manifest'],default=str))
    manifest=payload.get('input_manifest')
    if isinstance(manifest,dict):
        manifest['assumptions']=payload.get('assumptions') or {}
        manifest['assumption_inputs']=payload.get('assumption_inputs') or {}
        manifest['valuation_basis']=payload.get('valuation_basis') or {}
        valuation=payload.get('valuation') or {}
        manifest['dcf_parameters']={
            'wacc':(payload.get('assumptions') or {}).get('wacc'),
            'terminal_growth':(payload.get('assumptions') or {}).get('terminal_growth'),
            'cash_availability_ratio':(payload.get('assumptions') or {}).get('cash_availability_ratio'),
            'shares_outstanding':(payload.get('assumptions') or {}).get('shares_outstanding'),
            'base_year':(payload.get('assumptions') or {}).get('base_year'),
            'tax_rates':valuation.get('tax_rates'),
            'valuation_date':valuation.get('valuation_date'),
            'net_debt_date':valuation.get('net_debt_date'),
            'discount_start_date':valuation.get('discount_start_date'),
            'forecast_start_year':valuation.get('forecast_start_year'),
            'terminal_base_year':valuation.get('terminal_base_year'),
        }
        if approved_assumptions is not None:
            manifest['approved_ai_assumptions']=approved_assumptions
        manifest['what_if']=bool(what_if)
    return payload


def _build_model_state(request:Request,*,mode:str,as_of:str|None,session_id:str|None,
                       execution:str,base_model_source:str|None,
                       assumptions:dict,scenarios,
                       wacc_basis:dict|None=None,
                       explicit_model_source:str|None=None,
                       expected_context_hash:str|None=None,
                       enforce_hash:bool=False)->dict:
    context=_model_context(request,mode,as_of,session_id,require_model=True)
    base_source=('AI_ASSISTED' if explicit_model_source=='AI_ASSISTED' else
                 'TRADITIONAL' if explicit_model_source=='TRADITIONAL' else
                 (base_model_source or 'TRADITIONAL'))
    resolved=None
    if base_source=='AI_ASSISTED':
        if context.get('preview') or not context.get('formal'):
            raise HTTPException(409,{'status':'AI_REVIEW_REQUIRED',
                'reason':'AI-assisted calculation requires a reviewed or fixed-demo basis.'})
        resolved=_resolve_ai_base(request,context,mode=mode,as_of=as_of,
            session_id=session_id,execution=execution)
        base_payload=resolved['assisted']
    else:
        base_payload=context['base_payload']
    provided=_validate_assumptions(assumptions or {})
    base_inputs=_assumption_inputs(base_payload)
    merged=_merge_assumption_inputs(base_inputs,provided)
    assumption_changed=bool(provided) and not _assumption_close(merged,base_inputs,1e-9)
    # AI only changes the approved forecast drivers; the WACC basis stays the
    # traditional formal model's basis. The extra page/what-if context must carry
    # that same basis so the context hash is stable.
    base_basis=_base_wacc_basis(
        context['base_payload'] if base_source=='AI_ASSISTED' else base_payload)
    if wacc_basis:
        wacc_calc=_validate_wacc_basis(
            wacc_basis,context['base_payload'],context,
            merged.get('wacc'),merged.get('terminal_growth'))
        basis_changed=(_wacc_basis_signature(wacc_calc)
                       !=_wacc_basis_signature(base_basis))
    else:
        wacc_calc=base_basis
        basis_changed=False
    changed=assumption_changed or basis_changed
    if explicit_model_source in ('TRADITIONAL','AI_ASSISTED'):
        if changed:
            raise HTTPException(409,{'status':'MODEL_CONTEXT_CHANGED',
                'reason':'The supplied assumptions differ from the formal model representation.'})
        if explicit_model_source=='TRADITIONAL' and base_source!='TRADITIONAL':
            raise HTTPException(409,{'status':'MODEL_CONTEXT_CHANGED',
                'reason':'A traditional export cannot use an AI-assisted base.'})
        if explicit_model_source=='AI_ASSISTED' and base_source!='AI_ASSISTED':
            raise HTTPException(409,{'status':'MODEL_CONTEXT_CHANGED',
                'reason':'An AI-assisted export requires the approved AI base.'})
        target_source=explicit_model_source
    elif explicit_model_source=='WHAT_IF':
        if not changed:
            raise HTTPException(409,{'status':'MODEL_CONTEXT_CHANGED',
                'reason':'The supplied What-if assumptions do not differ from its base.'})
        target_source='WHAT_IF'
    elif explicit_model_source:
        raise HTTPException(422,'Unknown model source')
    else:
        target_source=('WHAT_IF' if changed else
                       'AI_ASSISTED' if base_source=='AI_ASSISTED' else 'TRADITIONAL')
    if target_source=='WHAT_IF':
        if base_source=='AI_ASSISTED' and 'payout_ratio' in (resolved or {}).get('overlay',{}):
            merged['payout_ratio_source']='AI_APPROVED_ASSUMPTION'
        payload=_run_context_model(context,merged,scenarios or MODEL_SCENARIOS)
        payload['assumptions_source']='WHAT_IF'
        payload['base_assumptions_source']=base_source
        if base_source=='AI_ASSISTED':
            payload['approved_assumptions']=resolved['overlay']
            if resolved['assisted'].get('ai_assisted'):
                payload['ai_assisted']=json.loads(json.dumps(
                    resolved['assisted']['ai_assisted'],default=str))
                payload['ai_assisted']['what_if']=True
            _copy_review_metadata(payload,resolved['assisted'],
                                  approved_assumptions=resolved['overlay'],what_if=True)
        else:
            _copy_review_metadata(payload,context['base_payload'],what_if=True)
        base_for_context=base_source
        model_source='WHAT_IF'
        what_if=True
    else:
        payload=base_payload
        model_source=target_source
        base_for_context='TRADITIONAL'
        what_if=False
        if base_source=='AI_ASSISTED':
            _copy_review_metadata(payload,resolved['assisted'],
                                  approved_assumptions=resolved['overlay'],what_if=False)
    ai_info=None
    if base_source=='AI_ASSISTED':
        ai_info=_ai_info(resolved,what_if=what_if)
    _annotate_model(payload,context,model_source=model_source,what_if=what_if,
                    base_model_source=base_for_context,wacc_basis=wacc_calc,
                    ai_info=ai_info)
    actual_hash=(payload.get('model_context') or {}).get('context_hash')
    if enforce_hash and expected_context_hash and expected_context_hash!=actual_hash:
        raise HTTPException(409,{'status':'MODEL_CONTEXT_CHANGED',
            'reason':'The model basis/inputs changed after this page was rendered. '
                     'Reload the model before exporting.',
            'expected_context_hash':expected_context_hash,
            'current_context_hash':actual_hash})
    return {'payload':payload,'context':context,'model_source':model_source,
            'what_if':what_if,'base_model_source':base_for_context,
            'ai_resolved':resolved,'wacc_calc':wacc_calc,'base_payload':base_payload}


class WaccInput(BaseModel):
    mode:Literal['manual','capm']='manual'
    manual_wacc:float|None=None
    risk_free_rate:float|None=None
    risk_free_rate_date:str|None=None
    risk_free_rate_source:str|None=None
    beta:float|None=None
    beta_date:str|None=None
    beta_source:str|None=None
    equity_risk_premium:float|None=None
    equity_risk_premium_date:str|None=None
    equity_risk_premium_source:str|None=None
    pre_tax_cost_of_debt:float|None=None
    pre_tax_cost_of_debt_date:str|None=None
    pre_tax_cost_of_debt_source:str|None=None
    market_data_source:str=''
    use_reviewed_tax_rate:bool=True
    tax_rate:float|None=None
    tax_rate_date:str|None=None
    use_reviewed_debt:bool=True
    interest_bearing_debt:float|None=None
    debt_date:str|None=None
    use_reviewed_shares:bool=True
    shares_outstanding:float|None=None
    shares_date:str|None=None
    share_price:float|None=None
    share_price_date:str|None=None
    share_price_source:str|None=None
    equity_value_mode:Literal['price_times_shares','direct']='price_times_shares'
    equity_value:float|None=None
    equity_value_date:str|None=None
    equity_value_source:str|None=None
    weight_mode:Literal['calculated','manual']='calculated'
    equity_weight:float|None=None
    debt_weight:float|None=None
    terminal_growth:float|None=None


class ExportInput(BaseModel):
    assumptions:dict[str,float|dict[str,float]]=Field(default_factory=dict)
    as_of_date:str|None=None
    mode:Literal['fixed_demo','uploaded']='uploaded'
    scenarios:list[Literal['base','bull','bear']]=Field(
        default_factory=lambda:['base','bull','bear'],max_length=3)
    session_id:str|None=None
    execution:Literal['live_api','offline_replay']='live_api'
    model_source:Literal['TRADITIONAL','AI_ASSISTED','WHAT_IF']='TRADITIONAL'
    base_model_source:Literal['TRADITIONAL','AI_ASSISTED']|None=None
    wacc_basis:dict|None=None
    expected_context_hash:str|None=None
    scenario:Literal['base','bull','bear']='base'
    language:Literal['en','zh']='en'
    format:Literal['json','markdown','xlsx']='xlsx'
    share_price:float|None=None
    share_price_date:str|None=None
    shares_outstanding:float|None=None
    market_cap:float|None=None


class FundamentalsInput(ExportInput):
    pass


def _page_state_from_input(request:Request,body:ExportInput)->dict:
    base_source=body.base_model_source
    if body.model_source=='AI_ASSISTED':
        base_source='AI_ASSISTED'
    elif body.model_source=='TRADITIONAL':
        base_source='TRADITIONAL'
    return _build_model_state(
        request,mode=body.mode,as_of=body.as_of_date,session_id=body.session_id,
        execution=body.execution,base_model_source=base_source,
        assumptions=body.assumptions,scenarios=body.scenarios or MODEL_SCENARIOS,
        wacc_basis=body.wacc_basis,explicit_model_source=body.model_source,
        expected_context_hash=body.expected_context_hash,enforce_hash=True)


def _validate_fundamental_market_inputs(body:ExportInput)->None:
    for value,label in ((body.share_price,'share_price'),
                        (body.shares_outstanding,'shares_outstanding'),
                        (body.market_cap,'market_cap')):
        if value is not None and (not math.isfinite(value) or value<=0):
            raise HTTPException(422,{'code':'MARKET_INPUT_INVALID','field':label,
                                     'message':f'{label} must be positive and finite'})
    if body.share_price is not None and not body.share_price_date:
        raise HTTPException(422,{'code':'MARKET_DATE_REQUIRED','field':'share_price_date',
                                 'message':'A user-provided share price requires a price date'})
    if body.share_price_date:
        try:
            date.fromisoformat(body.share_price_date)
        except ValueError:
            raise HTTPException(422,{'code':'MARKET_DATE_INVALID','field':'share_price_date',
                                     'message':'share_price_date must be an ISO date (YYYY-MM-DD)'})


@app.post('/api/model/{company}/fundamentals')
@app.post('/api/model/000333/fundamentals')
def model_fundamentals(request:Request,body:FundamentalsInput):
    """Deterministic fundamental analysis on the exact current page state."""
    try:
        _validate_fundamental_market_inputs(body)
        state=_page_state_from_input(request,body)
        payload=state['payload']
        analysis=financial_fundamentals.compute(
            payload,share_price=body.share_price,
            share_price_date=body.share_price_date,
            shares_outstanding=body.shares_outstanding,
            market_cap=body.market_cap)
        analysis['model_source']=state['model_source']
        analysis['what_if']=state['what_if']
        analysis['base_model_source']=state['base_model_source']
        analysis['page_context_hash']=(payload.get('model_context') or {}).get('context_hash')
        return analysis
    except HTTPException:raise
    except financial_wacc.WaccInputError as exc:
        raise HTTPException(422,{'code':'WACC_INPUT_INVALID','message':str(exc),
                                 'reason':str(exc)})
    except Exception as exc:
        raise HTTPException(500,'Fundamental analysis failed: '+str(exc)[:300])


@app.get('/api/model/{company}')
@app.get('/api/model/000333')
def model_defaults(request:Request,as_of:str|None=None,
                   mode:Literal['fixed_demo','uploaded']='uploaded',
                   session_id:str|None=None):
    """Historical statements, forecast, DCF and checks for the resolved company."""
    try:
        context=_model_context(request,mode,as_of,session_id,require_model=True)
        payload=context['base_payload']
        _annotate_model(payload,context,model_source='TRADITIONAL',what_if=False,
                        base_model_source='TRADITIONAL',
                        wacc_basis=_base_wacc_basis(payload))
        return payload
    except HTTPException:raise
    except Exception as exc:
        raise HTTPException(500,'Model failed: '+str(exc)[:300])

@app.post('/api/model/{company}')
@app.post('/api/model/000333')
def model_recalculate(request:Request,body:ModelAssumptionsInput,mode:str|None=None):
    """Deterministic recalculation on the resolved model basis.

    Changed assumptions are always a What-if of the current traditional/AI view;
    they never rewrite the reviewed snapshot or a formal reviewed model.
    """
    selected_mode=mode or body.mode
    try:
        state=_build_model_state(
            request,mode=selected_mode,as_of=body.as_of_date,session_id=body.session_id,
            execution=body.execution,base_model_source=body.base_model_source,
            assumptions=body.assumptions,scenarios=body.scenarios or MODEL_SCENARIOS,
            wacc_basis=body.wacc_basis)
        return state['payload']
    except HTTPException:raise
    except financial_wacc.WaccInputError as exc:
        raise HTTPException(422,str(exc))
    except ValueError as exc:
        message=str(exc)
        if 'INVALID_FORECAST_PERIOD' in message or 'MODEL_BLOCKED' in message:
            raise HTTPException(422,message)
        raise HTTPException(500,'Model failed: '+message[:300])
    except Exception as exc:
        raise HTTPException(500,'Model failed: '+str(exc)[:300])

@app.post('/api/model/{company}/wacc/calculate')
@app.post('/api/model/000333/wacc/calculate')
def wacc_calculate(request:Request,body:WaccInput,
                   mode:Literal['fixed_demo','uploaded']='uploaded',
                   as_of:str|None=None,session_id:str|None=None):
    """Manual/CAPM WACC calculation on the current reviewed model basis."""
    try:
        context=_model_context(request,mode,as_of,session_id,require_model=True)
        base=context['base_payload']
        assumptions=base.get('assumptions') or {}
        growth=body.terminal_growth
        if growth is None:
            growth=assumptions.get('terminal_growth')
        reviewed=_reviewed_wacc_data(base,context)
        valuation_date=((base.get('valuation') or {}).get('valuation_date')
                        or context['research_pit'])
        if body.mode=='manual':
            calc=financial_wacc.calculate_manual(body.manual_wacc,growth)
        else:
            calc=financial_wacc.calculate_capm(
                body.model_dump(),reviewed,research_pit=context['research_pit'],
                valuation_date=valuation_date,terminal_growth=growth)
        calc.update({
            'data_mode':context['data_mode'],'data_basis':context['data_basis'],
            'research_pit':context['research_pit'],'valuation_date':valuation_date,
            'review_session_id':context.get('review_session_id') or
                ((context.get('review_session') or {}).get('session_id')),
            'data_version':context.get('data_version'),
            'snapshot_hash':context.get('snapshot_hash'),
            'model_version':base.get('model_version'),
            'reviewed_data':reviewed,
        })
        return calc
    except HTTPException:raise
    except financial_wacc.WaccInputError as exc:
        raise HTTPException(422,{'code':'WACC_INPUT_INVALID','message':str(exc),
                                 'reason':str(exc)})
    except Exception as exc:
        raise HTTPException(500,'WACC calculation failed: '+str(exc)[:300])


@app.get('/api/model/{company}/wacc/context')
@app.get('/api/model/000333/wacc/context')
def wacc_context(request:Request,
                 mode:Literal['fixed_demo','uploaded']='uploaded',
                 as_of:str|None=None,session_id:str|None=None):
    """Reviewed inputs, dates and sources for the WACC calculator auto-fill."""
    try:
        context=_model_context(request,mode,as_of,session_id,require_model=True)
        base=context['base_payload']
        reviewed=_reviewed_wacc_data(base,context)
        basis=((base.get('model_context') or {}).get('wacc_basis')
               or financial_model_context.default_wacc_basis(base))
        return {
            'company':context['company'],'data_mode':context['data_mode'],
            'data_basis':context['data_basis'],'formal':context['formal'],
            'reviewed':context['reviewed'],'preview':context['preview'],
            'research_pit':context['research_pit'],
            'valuation_date':((base.get('valuation') or {}).get('valuation_date')
                              or context['research_pit']),
            'model_version':base.get('model_version'),
            'review_session_id':((context.get('review_session') or {}).get('session_id')
                                 or context.get('review_session_id')),
            'data_version':context.get('data_version'),
            'snapshot_hash':context.get('snapshot_hash'),
            'base_context_hash':((base.get('model_context') or {}).get('context_hash')),
            'reviewed_data':reviewed,
            'base_wacc_basis':basis,
            'current_wacc':(base.get('valuation') or {}).get('wacc'),
            'current_terminal_growth':(base.get('assumptions') or {}).get('terminal_growth'),
        }
    except HTTPException:raise
    except Exception as exc:
        raise HTTPException(500,'WACC context failed: '+str(exc)[:300])


def _sanitized_usage(rows:list[dict])->list[dict]:
    keep=('run_id','company','data_mode','research_pit','workspace_id',
          'execution_mode','source','model_version','provider_model','prompt_version',
          'provider_response_id','finish_reason','prompt_tokens','completion_tokens',
          'total_tokens','usage_status','requests','created_at','review_session_id',
          'data_version','snapshot_hash','basis_hash','replay_session_id',
          'source_fingerprint','context_hash','attempts','final_status','elapsed_ms')
    return [{key:item.get(key) for key in keep} for item in (rows or [])]


def _export_ai_bundle(request:Request,mode:str,as_of:str|None,session_id:str|None,
                      execution:str)->dict:
    try:
        context=_ai_context(request,mode,as_of,session_id,execution,write=False)
    except HTTPException as exc:
        return {'comparison':{'status':'ERROR','reason':str(exc.detail)},
                'replay':None,'usage':[]}
    comparison=_ai_comparison(context)
    # Exports always include the read-only historical archive for the fixed demo so
    # the current revalidation and the preserved original archive status are visible.
    replay=(_ai_replay_view(context) if mode=='fixed_demo' else None)
    usage=[]
    if context.get('status')=='OK':
        try:
            usage=_sanitized_usage(financial_ai.run_usage(
                context['company'],context['data_mode'],context['research_pit'],
                context['proposal_db'],**_ai_scope_kwargs(context)))
        except Exception:
            usage=[]
    return {'comparison':comparison,'replay':replay,'usage':usage}


@app.post('/api/model/{company}/export')
@app.post('/api/model/000333/export')
def model_export_current(request:Request,body:ExportInput):
    """Export exactly the page's current model state: Traditional, AI or What-if."""
    try:
        _validate_fundamental_market_inputs(body)
        state=_page_state_from_input(request,body)
        payload=state['payload']
        fundamentals=financial_fundamentals.compute(
            payload,share_price=body.share_price,
            share_price_date=body.share_price_date,
            shares_outstanding=body.shares_outstanding,
            market_cap=body.market_cap)
        ai_bundle=_export_ai_bundle(request,body.mode,body.as_of_date,
                                     body.session_id,body.execution)
        comparison=ai_bundle.get('comparison')
        actual=_actual_comparison_view(request,body.mode,body.as_of_date,
                                       body.session_id,body.execution)
        extension={'xlsx':'.xlsx','json':'.json','markdown':'.md'}[body.format]
        filename=financial_model_export.export_filename(payload,extension)
        if body.format=='json':
            data=financial_model_export.json_export(
                payload,comparison=comparison,actual=actual,ai_bundle=ai_bundle,
                fundamentals=fundamentals,scenario=body.scenario,language=body.language)
            text=json.dumps(data,ensure_ascii=False,indent=1,default=str)
            return StreamingResponse(iter([text]),media_type='application/json',
                headers={'Content-Disposition':f'attachment; filename="{filename}"'})
        if body.format=='markdown':
            text=financial_model_export.markdown_export(
                payload,comparison=comparison,actual=actual,ai_bundle=ai_bundle,
                fundamentals=fundamentals,scenario=body.scenario,language=body.language)
            return StreamingResponse(iter([text]),media_type='text/markdown',
                headers={'Content-Disposition':f'attachment; filename="{filename}"'})
        content=financial_model_export.workbook_bytes(
            payload,comparison=comparison,actual=actual,ai_bundle=ai_bundle,
            fundamentals=fundamentals,scenario=body.scenario,language=body.language)
        return StreamingResponse(iter([content]),
            media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            headers={'Content-Disposition':f'attachment; filename="{filename}"'})
    except HTTPException:raise
    except financial_wacc.WaccInputError as exc:
        raise HTTPException(422,{'code':'WACC_INPUT_INVALID','message':str(exc),
                                 'reason':str(exc)})
    except Exception as exc:
        raise HTTPException(500,'Export failed: '+str(exc)[:300])


@app.get('/api/model/{company}/export')
@app.get('/api/model/000333/export')
def model_export(request:Request,format:Literal['json','markdown']='markdown',
                 mode:Literal['fixed_demo','uploaded']='uploaded',
                 as_of:str|None=None,session_id:str|None=None):
    # Compatibility endpoint for the standalone page. The current page uses the
    # state-aware POST export so What-if/AI/reviewed results cannot drift.
    try:
        context=_model_context(request,mode,as_of,session_id,require_model=True)
        payload=_annotate_model(context['base_payload'],context,
                                model_source='TRADITIONAL',what_if=False,
                                base_model_source='TRADITIONAL')
    except HTTPException:raise
    except Exception as exc:
        raise HTTPException(500,'Model export failed: '+str(exc)[:300])
    if format=='json':
        body=json.dumps(payload,ensure_ascii=False,indent=1,default=str)
        return StreamingResponse(iter([body]),media_type='application/json',
            headers={'Content-Disposition':f'attachment; filename="{_download_slug(context["company"])}-model.json"'})
    text=_model_markdown(payload)
    return StreamingResponse(iter([text]),media_type='text/markdown',
        headers={'Content-Disposition':f'attachment; filename="{_download_slug(context["company"])}-model.md"'})

def _model_markdown(payload:dict)->str:
    bn=lambda v:'n/a' if v is None else f'{v/1e6:,.1f}'
    # The in-process payload keys the history by int year; the JSON API renders
    # them as strings, so normalise before formatting either way.
    statements_by_year={int(k):v for k,v in payload['historical']['statements'].items()}
    company=payload.get('company','')
    company_name=payload.get('company_name') or financial_modes.company_name(company)
    heading=company if company_name==company else f'{company_name} {company}'.strip()
    lines=[f'# {heading} — Three-Statement Model & DCF','',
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
    forecast_years=list(payload.get('forecast_years') or [])
    lines+=['','## Forecast (Base)',
            '| Item | '+' | '.join(str(year) for year in forecast_years)+' |',
            '|---|'+'---:|'*len(forecast_years)]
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
    lines+=['','## Valuation (illustrative assumptions)']
    valuation=payload.get('valuation') or {}
    if valuation.get('error'):
        terminal=valuation.get('terminal_fcff')
        terminal_text='n/a' if terminal is None else f'{terminal:,.0f} CNY thousand'
        lines.append(f"- DCF unavailable: {valuation['error']} "
                     f"(terminal FCFF {terminal_text})")
        for name in MODEL_SCENARIOS:
            val=(payload.get('scenario_valuations') or {}).get(name) or {}
            if val.get('error'):
                item_terminal=val.get('terminal_fcff')
                item_text=('n/a' if item_terminal is None
                           else f'{item_terminal:,.0f} CNY thousand')
                lines.append(f"- {name.title()}: unavailable — {val['error']} "
                             f"(terminal FCFF {item_text})")
            else:
                lines.append(f"- {name.title()}: EV {bn(val.get('enterprise_value'))} CNY bn, "
                             f"equity {bn(val.get('equity_value'))} CNY bn, per share "
                             f"{val.get('value_per_share_cny')} CNY")
        lines.append('- The three-statement forecast remains available; no DCF value is '
                     'reported when terminal FCFF is non-positive.')
    else:
        lines+=['| Scenario | EV (CNY bn) | Equity (CNY bn) | Per share (CNY) |','|---|---:|---:|---:|']
        for name in MODEL_SCENARIOS:
            val=(payload.get('scenario_valuations') or {}).get(name) or {}
            lines.append(f"| {name.title()} | {bn(val.get('enterprise_value'))} | "
                         f"{bn(val.get('equity_value'))} | {val.get('value_per_share_cny')} |")
        lines+=['',f"WACC {valuation.get('wacc'):.4f}, terminal growth "
                   f"{valuation.get('terminal_growth'):.4f}.",'']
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
    except store.ApprovalConflict as e:
        raise HTTPException(409,{'status':'ALREADY_APPROVED','reason':str(e)})
    except ValueError as e:raise HTTPException(422,str(e))
@app.get('/api/evidence')
def evidence(request:Request,source_id:str,company:str,as_of_date:date):
    r=finance.source_evidence(source_id,_company_code(company),str(as_of_date),path=workspace_data_db(workspace(request)))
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
    store.init();scope=workspace(request);company=_company_code(body.company)
    with store.conn() as db:
        db.execute('INSERT OR IGNORE INTO workspace_watchlist VALUES(?,?,?)',
                   (scope,company,str(body.added_at)))
    return {'company':company,'added_at':str(body.added_at),'status':'WATCHING'}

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
def watch_review(company:str,filing_id:str,request:Request):
    company=_company_code(company)
    with store.conn() as db:
        cur=db.execute('''UPDATE workspace_watch_events SET status='REVIEWED'
            WHERE workspace_id=? AND company=? AND filing_id=?''',
            (workspace(request),company,filing_id))
        if not cur.rowcount:raise HTTPException(404,'Event not found')
    return {'reviewed':True}
@app.post('/api/filings/upload')
async def upload_filing(file:UploadFile=File(...),company:str=Form(...),report_year:int=Form(...),
                        kind:str=Form(...),published_at:str=Form(...),request:Request=None):
    company=_company_code(company)
    if kind not in ('annual','correction') or not 1900<=report_year<=2100:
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
    financial_year:int=Field(ge=1900,le=2100)
    raw_value:float
    unit:Literal['元','万元','亿元','千元','CNY','CNY_thousand','CNY_million']
    analyst_confirmed:bool

@app.get('/api/filings/{filing_id}/search-chunks')
def filing_chunks(filing_id:str,company:str,as_of_date:date,
                  query:str=Query(min_length=2,max_length=100),top_k:int=Query(default=8,ge=1,le=20),request:Request=None):
    company=_company_code(company)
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
                    company:str|None=None,
                    limit:int=Query(default=100,ge=1,le=500)):
    """Untrusted Historical Investigation RAG view (never a fact source)."""
    from src.agentic import hint_rag
    company=_optional_company(company)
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
def memory_facts(request:Request,company:str|None=None,
                 year:int|None=Query(default=None,ge=1900,le=2100),
                 metric:str|None=None,status:str|None=None,q:str|None=Query(default=None,max_length=150),
                 limit:int=Query(default=100,ge=1,le=500)):
    company=_optional_company(company)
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
def memory_episodes(request:Request,company:str|None=None,
                    status:str|None=None,limit:int=Query(default=100,ge=1,le=500)):
    company=_optional_company(company)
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
                    company:str|None=None,
                    year:int|None=Query(default=None,ge=1900,le=2100),
                    metric:str|None=None,as_of_date:date|None=None,
                    semantic:Literal['auto','off']='auto',
                    top_k:int=Query(default=8,ge=1,le=50)):
    company=_optional_company(company)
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
    company:str=Field(min_length=1,max_length=32)
    fiscal_year:int=Field(ge=1900,le=2100)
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
        workspace_id=workspace(request),company=_company_code(body.company),
        fiscal_year=body.fiscal_year,metric=body.metric,
        new_value_cny=body.new_value_cny,new_source_ids=body.new_source_ids,
        source_publication_date=body.source_publication_date,
        accounting_basis=body.accounting_basis)
    return {'conflicts':conflicts,'suspended_fact_ids':[c['fact_id'] for c in conflicts],
            'note':'Conflicting knowledge is marked CONTESTED and suspended from reuse '
                   'until a human re-approves a verified replacement.'}
