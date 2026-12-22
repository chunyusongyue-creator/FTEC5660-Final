"""Append-only investigations, private workspace history and reviewed Wiki.

All run data is scoped by a random workspace bearer ID. The shared source financial
DB is never modified by this module. SQLite WAL + short atomic transactions ensure
multiple workers cannot allocate the same report version.
"""
from __future__ import annotations
import hashlib, json, os, re, sqlite3, uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA_DB = Path(os.getenv('ALPHA_DATA_DB', str(ROOT/'data/processed/research.db')))
RUN_DB = Path(os.getenv('ALPHA_RUN_DB', str(ROOT/'data/processed/agent_runtime.db')))


class ApprovalConflict(ValueError):
    """The claim already has a different, preserved approval decision."""


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def conn(path=None):
    db = sqlite3.connect(str(path or RUN_DB), timeout=30, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA busy_timeout=30000')
    db.execute('PRAGMA foreign_keys=ON')
    return db


def init(path=None):
    path = path or RUN_DB
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with conn(path) as db:
        db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS runs(
          run_id TEXT PRIMARY KEY, company TEXT NOT NULL, year INTEGER NOT NULL,
          as_of_date TEXT NOT NULL, mode TEXT NOT NULL, created_at TEXT NOT NULL,
          status TEXT NOT NULL, max_rounds INTEGER NOT NULL, last_version INTEGER NOT NULL DEFAULT 0,
          api_tokens INTEGER NOT NULL DEFAULT 0, error TEXT);
        CREATE TABLE IF NOT EXISTS reports(
          run_id TEXT NOT NULL REFERENCES runs(run_id), version INTEGER NOT NULL,
          created_at TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(run_id,version));
        CREATE TABLE IF NOT EXISTS tool_traces(
          id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, version INTEGER NOT NULL,
          round INTEGER NOT NULL, actor TEXT NOT NULL, tool TEXT NOT NULL,
          input TEXT NOT NULL, output TEXT NOT NULL, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS reflections(
          run_id TEXT NOT NULL, version INTEGER NOT NULL, round INTEGER NOT NULL,
          payload TEXT NOT NULL, PRIMARY KEY(run_id,version,round));
        CREATE TABLE IF NOT EXISTS human_reviews(
          event_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, claim_id TEXT NOT NULL,
          action TEXT NOT NULL, reason TEXT, previous_version INTEGER NOT NULL,
          next_version INTEGER, created_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS memories(
          memory_id TEXT PRIMARY KEY, anomaly_type TEXT NOT NULL, method TEXT NOT NULL,
          failure_pattern TEXT NOT NULL, source_run TEXT NOT NULL, source_claim TEXT NOT NULL,
          approved_at TEXT NOT NULL, valid_as_of TEXT NOT NULL, UNIQUE(source_run,source_claim));
        CREATE TABLE IF NOT EXISTS wiki_entries(
          wiki_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, kind TEXT NOT NULL,
          anomaly_type TEXT NOT NULL, source_run TEXT NOT NULL, source_claim TEXT NOT NULL,
          source_version INTEGER NOT NULL, signature TEXT NOT NULL, snapshot TEXT NOT NULL,
          method TEXT NOT NULL, approved_at TEXT NOT NULL, valid_as_of TEXT NOT NULL,
          UNIQUE(workspace_id,source_run,source_claim,source_version));
        CREATE INDEX IF NOT EXISTS wiki_lookup_idx
          ON wiki_entries(workspace_id,signature,valid_as_of,approved_at);
        CREATE TABLE IF NOT EXISTS workspace_watchlist(
          workspace_id TEXT NOT NULL, company TEXT NOT NULL, added_at TEXT NOT NULL,
          PRIMARY KEY(workspace_id,company));
        CREATE TABLE IF NOT EXISTS workspace_watch_events(
          workspace_id TEXT NOT NULL, company TEXT NOT NULL, filing_id TEXT NOT NULL,
          detected_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'PENDING',
          affected_run_ids TEXT NOT NULL DEFAULT '[]',
          PRIMARY KEY(workspace_id,company,filing_id));
        CREATE TABLE IF NOT EXISTS watchlist(company TEXT PRIMARY KEY, added_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS watch_events(
          company TEXT NOT NULL, filing_id TEXT NOT NULL, detected_at TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'PENDING', affected_run_ids TEXT NOT NULL DEFAULT '[]',
          PRIMARY KEY(company,filing_id));
        -- Financial Evidence Registry: every promoted number keeps its provenance.
        CREATE TABLE IF NOT EXISTS evidence_registry(
          evidence_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, version INTEGER NOT NULL,
          workspace_id TEXT NOT NULL DEFAULT 'default',
          company TEXT NOT NULL, fiscal_year INTEGER,
          filing_id TEXT, source_id TEXT, filing_sha256 TEXT,
          published_at TEXT, page INTEGER, evidence_text TEXT NOT NULL DEFAULT '',
          metric TEXT, raw_value REAL, normalized_value REAL, unit TEXT,
          accounting_scope TEXT NOT NULL DEFAULT 'consolidated',
          extraction_method TEXT NOT NULL DEFAULT 'MACHINE_EXTRACTED',
          verification_status TEXT NOT NULL, linked_hypotheses TEXT NOT NULL DEFAULT '[]',
          linked_claims TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL,
          UNIQUE(run_id,version,source_id,metric,fiscal_year,accounting_scope));
        CREATE INDEX IF NOT EXISTS evidence_run_idx
          ON evidence_registry(run_id,version,metric);
        -- Deterministic gate audit trail (never written by the model).
        CREATE TABLE IF NOT EXISTS gate_decisions(
          id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, version INTEGER NOT NULL,
          round INTEGER NOT NULL, gate TEXT NOT NULL, subject_id TEXT NOT NULL,
          decision TEXT NOT NULL, checks TEXT NOT NULL, reasons TEXT NOT NULL,
          created_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS gate_run_idx ON gate_decisions(run_id,version,gate);
        -- Versioned hypotheses; append-only per (hypothesis_id, hypothesis_version).
        CREATE TABLE IF NOT EXISTS hypotheses(
          run_id TEXT NOT NULL, version INTEGER NOT NULL, hypothesis_id TEXT NOT NULL,
          hypothesis_version INTEGER NOT NULL, company TEXT NOT NULL, year INTEGER NOT NULL,
          kind TEXT NOT NULL, statement TEXT NOT NULL, status TEXT NOT NULL,
          required_evidence TEXT NOT NULL DEFAULT '[]',
          supporting_evidence TEXT NOT NULL DEFAULT '[]',
          contradicting_evidence TEXT NOT NULL DEFAULT '[]',
          open_questions TEXT NOT NULL DEFAULT '[]', strategy TEXT NOT NULL DEFAULT '',
          rounds_investigated INTEGER NOT NULL DEFAULT 0,
          last_updated_round INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL,
          PRIMARY KEY(run_id,version,hypothesis_id,hypothesis_version));
        -- Immutable read-only tool results, keyed by source fingerprint.
        CREATE TABLE IF NOT EXISTS tool_cache(
          fingerprint TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, tool TEXT NOT NULL,
          args TEXT NOT NULL, company TEXT, year INTEGER, as_of_date TEXT,
          source_signature TEXT NOT NULL, payload TEXT NOT NULL,
          created_at TEXT NOT NULL, last_hit_at TEXT, hit_count INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS tool_cache_source_idx ON tool_cache(source_signature);
        -- Deterministic information-gain accounting per reflection round.
        CREATE TABLE IF NOT EXISTS information_gain(
          run_id TEXT NOT NULL, version INTEGER NOT NULL, round INTEGER NOT NULL,
          payload TEXT NOT NULL, PRIMARY KEY(run_id,version,round));
        -- Explicit, audited recovery of a run from another workspace. The source
        -- row is never modified: the import copies history into the caller's
        -- workspace and records both sides of the transfer.
        CREATE TABLE IF NOT EXISTS workspace_imports(
          import_id TEXT PRIMARY KEY, target_workspace_id TEXT NOT NULL,
          source_workspace_id TEXT NOT NULL, source_run_id TEXT NOT NULL,
          new_run_id TEXT NOT NULL, note TEXT NOT NULL DEFAULT '',
          imported_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS workspace_imports_target_idx
          ON workspace_imports(target_workspace_id,imported_at);
        ''')
        # Non-destructive migration: keep all V1/V2 reports and historical approvals.
        additions = {
            'runs': [('workspace_id',"TEXT NOT NULL DEFAULT 'default'"),
                     ('current_round','INTEGER NOT NULL DEFAULT 0'),
                     ('cancel_requested','INTEGER NOT NULL DEFAULT 0'),
                     ('finished_at','TEXT'),
                     ('imported_from_run','TEXT'),
                     ('imported_from_workspace','TEXT'),
                     ('imported_at','TEXT')],
            'memories': [('workspace_id',"TEXT NOT NULL DEFAULT 'default'")],
            'tool_traces': [('duration_ms','REAL'),
                            ('cache_status',"TEXT NOT NULL DEFAULT 'MISS'"),
                            ('error','TEXT'),
                            ('source_ids',"TEXT NOT NULL DEFAULT '[]'")],
            'wiki_entries': [('status',"TEXT NOT NULL DEFAULT 'ACTIVE'"),
                             ('invalidated_at','TEXT'),
                             ('invalidated_reason','TEXT'),
                             ('company',"TEXT NOT NULL DEFAULT ''"),
                             ('source_signature',"TEXT NOT NULL DEFAULT ''")]
        }
        for table, fields in additions.items():
            present = {r['name'] for r in db.execute(f'PRAGMA table_info({table})')}
            for name, spec in fields:
                if name not in present:
                    db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {spec}')
        db.execute('CREATE INDEX IF NOT EXISTS runs_workspace_idx ON runs(workspace_id,created_at)')
        # Three-layer long-term memory (facts / procedures / episodes), the
        # untrusted Historical Investigation RAG, and their FTS indexes.
        # Imported lazily to avoid an import cycle.
        from . import memory as _memory
        _memory.init_schema(path)
        from . import hint_rag as _hint_rag
        _hint_rag.init_schema(path)
    return path


def create_run(company, year, as_of, mode, max_rounds, path=None, workspace_id='default', status='RUNNING'):
    init(path)
    run_id = uuid.uuid4().hex
    with conn(path) as db:
        db.execute('''INSERT INTO runs(run_id,company,year,as_of_date,mode,created_at,status,
            max_rounds,workspace_id) VALUES(?,?,?,?,?,?,?,?,?)''',
            (run_id,company,year,as_of,mode,utcnow(),status,int(max_rounds),workspace_id))
    return run_id


def load_run(run_id,path=None):
    with conn(path) as db:
        row=db.execute('SELECT * FROM runs WHERE run_id=?',(run_id,)).fetchone()
        return dict(row) if row else None


def list_runs(limit=100,path=None,workspace_id='default'):
    with conn(path) as db:
        # created_at has second precision, so several runs can share a timestamp;
        # rowid (insertion order) is the deterministic tie-break that makes
        # "most recent run" stable for the UI.
        return [dict(r) for r in db.execute('''SELECT * FROM runs WHERE workspace_id=?
            ORDER BY created_at DESC,rowid DESC LIMIT ?''',(workspace_id,min(max(int(limit),1),1000)))]


def update_status(run_id,status,path=None,error=None):
    with conn(path) as db:
        db.execute('UPDATE runs SET status=?,error=? WHERE run_id=?',(status,error,run_id))


def progress(run_id,round_no,path=None):
    with conn(path) as db:
        db.execute('UPDATE runs SET current_round=?,status=? WHERE run_id=?',
                   (round_no,'RUNNING',run_id))
        flag=db.execute('SELECT cancel_requested FROM runs WHERE run_id=?',(run_id,)).fetchone()
        return bool(flag and flag['cancel_requested'])


def cancel(run_id,path=None):
    with conn(path) as db:
        db.execute('UPDATE runs SET cancel_requested=1 WHERE run_id=?',(run_id,))
    return {'run_id':run_id,'cancel_requested':True}


def save_report(run_id,version,payload,tokens=0,path=None):
    with conn(path) as db:
        db.execute('INSERT INTO reports(run_id,version,created_at,payload) VALUES(?,?,?,?)',
                   (run_id,version,utcnow(),dumps(payload)))
        db.execute('''UPDATE runs SET last_version=MAX(last_version,?),status=?,
          api_tokens=api_tokens+?,finished_at=? WHERE run_id=?''',
          (version,payload['status'],tokens,utcnow(),run_id))


def get_report(run_id,version=None,path=None):
    with conn(path) as db:
        if version is None:
            row=db.execute('SELECT payload FROM reports WHERE run_id=? ORDER BY version DESC LIMIT 1',(run_id,)).fetchone()
        else:
            row=db.execute('SELECT payload FROM reports WHERE run_id=? AND version=?',(run_id,version)).fetchone()
        return json.loads(row[0]) if row else None


def log_tool(run_id,version,round_no,actor,name,args,result,path=None,
             duration_ms=None,cache_status='MISS',error=None,source_ids=None):
    with conn(path) as db:
        db.execute('''INSERT INTO tool_traces(run_id,version,round,actor,tool,input,output,
          created_at,duration_ms,cache_status,error,source_ids)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
          (run_id,version,round_no,actor,name,dumps(args)[:10000],dumps(result)[:22000],
           utcnow(),duration_ms,cache_status,error,
           dumps(list(source_ids or []))[:4000]))


def get_traces(run_id,version=None,path=None):
    with conn(path) as db:
        sql='SELECT * FROM tool_traces WHERE run_id=?'
        args=[run_id]
        if version is not None:sql+=' AND version=?';args.append(version)
        out=[]
        for row in db.execute(sql+' ORDER BY id',args):
            item=dict(row)
            try:item['source_ids']=json.loads(item.get('source_ids') or '[]')
            except (TypeError,ValueError):item['source_ids']=[]
            out.append(item)
        return out


def log_reflection(run_id,version,round_no,body,path=None):
    with conn(path) as db:
        db.execute('INSERT INTO reflections VALUES(?,?,?,?)',(run_id,version,round_no,dumps(body)))


def get_reflections(run_id,version=None,path=None):
    with conn(path) as db:
        sql='SELECT * FROM reflections WHERE run_id=?';args=[run_id]
        if version is not None:sql+=' AND version=?';args.append(version)
        return [{**dict(r),'payload':json.loads(r['payload'])} for r in db.execute(sql+' ORDER BY version,round',args)]


def reviews(run_id,path=None):
    with conn(path) as db:
        return [dict(r) for r in db.execute('SELECT * FROM human_reviews WHERE run_id=? ORDER BY created_at,event_id',(run_id,))]


def memories(anomaly_type,as_of,path=None,workspace_id='default'):
    with conn(path) as db:
        return [dict(r) for r in db.execute('''SELECT * FROM memories WHERE anomaly_type=?
          AND valid_as_of<=? AND substr(approved_at,1,10)<=? AND workspace_id=?
          ORDER BY approved_at DESC LIMIT 5''',
          (anomaly_type,as_of,as_of,workspace_id))]


def wiki_signature(candidate,company,year,as_of,data_path=None):
    """Fingerprint the financial candidate AND every visible source file/version.

    The cutoff itself is not hashed; an unchanged set of available primary filings
    can be reused at a later date, never at an earlier date than approval.
    """
    from . import finance
    filings=finance.visible_filings(company,as_of,path=data_path or DATA_DB)
    facts=[(f['id'],f['sha256'],f['published_at']) for f in filings]
    identifying={k:candidate.get(k) for k in ('claim_id','rule','candidate_type','threshold','metric',
                                                 'financial_year','formula','inputs','difference')}
    if candidate.get('comparison'):
        identifying['comparison_versions']=[(v.get('source_id'),v.get('value'),v.get('filing_id'))
                                           for v in candidate['comparison'].get('versions',[])]
    encoded=dumps({'company':company,'year':year,'claim':identifying,'visible_files':facts})
    return hashlib.sha256(encoded.encode('utf-8')).hexdigest()


def log_information_gain(run_id,version,round_no,payload,path=None):
    with conn(path) as db:
        db.execute('INSERT OR REPLACE INTO information_gain VALUES(?,?,?,?)',
                   (run_id,version,round_no,dumps(payload)))


def get_information_gain(run_id,version=None,path=None):
    with conn(path) as db:
        sql='SELECT * FROM information_gain WHERE run_id=?';args=[run_id]
        if version is not None:sql+=' AND version=?';args.append(version)
        return [{**dict(r),'payload':json.loads(r['payload'])}
                for r in db.execute(sql+' ORDER BY version,round',args)]


def suspend_stale_wiki(company,workspace_id,current_signature,path=None):
    """Suspend approved memory whose bound source snapshot no longer matches.

    A new filing, correction or source revision changes the workspace source
    fingerprint.  Entries approved against an older snapshot stay in the audit
    trail but are no longer reusable until they are verified and approved again.
    """
    with conn(path) as db:
        cur=db.execute('''UPDATE wiki_entries SET status='SUSPENDED',
            invalidated_at=?,invalidated_reason=?
            WHERE workspace_id=? AND company=? AND status='ACTIVE'
              AND source_signature<>'' AND source_signature<>?''',
            (utcnow(),'Source fingerprint changed since approval',workspace_id,
             company,current_signature))
        return cur.rowcount


def invalidate_wiki(wiki_id,reason,workspace_id='default',path=None):
    with conn(path) as db:
        cur=db.execute('''UPDATE wiki_entries SET status='INVALIDATED',
            invalidated_at=?,invalidated_reason=?
            WHERE wiki_id=? AND workspace_id=?''',(utcnow(),str(reason)[:400],
            wiki_id,workspace_id))
        return cur.rowcount


def wiki_lookup(signature,as_of,workspace_id='default',path=None):
    with conn(path) as db:
        row=db.execute('''SELECT * FROM wiki_entries WHERE workspace_id=? AND signature=?
           AND COALESCE(status,'ACTIVE')='ACTIVE'
           AND valid_as_of<=? AND approved_at<=? ORDER BY approved_at DESC LIMIT 1''',
           (workspace_id,signature,as_of,as_of+'T23:59:59')).fetchone()
        if not row:return None
        result=dict(row);result['snapshot']=json.loads(result['snapshot'])
        return result


def backfill_approved_history(workspace_id='default',path=None):
    """Expose legacy approvals in Wiki without assuming an unchanged source fingerprint."""
    with conn(path) as db:
        rows=[dict(r) for r in db.execute('''SELECT h.*,r.company,r.year,r.as_of_date
          FROM human_reviews h JOIN runs r ON r.run_id=h.run_id
          WHERE r.workspace_id=? AND h.action='APPROVE' AND NOT EXISTS(
          SELECT 1 FROM wiki_entries w WHERE w.workspace_id=r.workspace_id AND
          w.source_run=h.run_id AND w.source_claim=h.claim_id AND w.source_version=h.previous_version
          )''',(workspace_id,))]
    count=0
    for event in rows:
        report=get_report(event['run_id'],event['previous_version'],path)
        if not report:continue
        claim=next((c for c in report.get('claims',[]) if c['claim_id']==event['claim_id']
                    and c['verification_status']=='SUPPORTED' and c.get('supporting_evidence')),None)
        if not claim:continue
        if any(s.get('published_at','9999-99-99')>event['as_of_date']
               for s in claim['supporting_evidence']):continue
        valid=max(event['as_of_date'],event['created_at'][:10])
        signature='legacy:'+hashlib.sha256(dumps({'run':event['run_id'],
                       'claim':event['claim_id'],'version':event['previous_version']}).encode()).hexdigest()
        with conn(path) as db:
            cur=db.execute('''INSERT OR IGNORE INTO wiki_entries(wiki_id,workspace_id,kind,
              anomaly_type,source_run,source_claim,source_version,signature,snapshot,method,
              approved_at,valid_as_of) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
              (uuid.uuid4().hex,workspace_id,'HISTORICAL_REVIEWED_METHOD',claim['rule'],
              event['run_id'],event['claim_id'],event['previous_version'],signature,
              dumps(claim),'Past reviewed method; re-check source fingerprints before numeric reuse.',
              event['created_at'],valid))
            count+=cur.rowcount
    return count


def list_wiki(limit=100,workspace_id='default',path=None):
    backfill_approved_history(workspace_id,path)
    with conn(path) as db:
        rows=db.execute('''SELECT wiki_id,kind,anomaly_type,source_run,source_claim,source_version,
          signature,method,approved_at,valid_as_of,snapshot,status,company,source_signature
          FROM wiki_entries WHERE workspace_id=? ORDER BY approved_at DESC LIMIT ?''',
          (workspace_id,min(max(int(limit),1),1000)))
        output=[]
        for row in rows:
            entry=dict(row);claim=json.loads(entry.pop('snapshot'))
            entry['title']=claim.get('title');entry['verification_status']=claim.get('verification_status')
            entry['evidence_count']=len(claim.get('supporting_evidence',[]))
            entry['causal_status']=claim.get('causal_status')
            output.append(entry)
        return output


def get_wiki(wiki_id,workspace_id='default',path=None):
    with conn(path) as db:
        row=db.execute('SELECT * FROM wiki_entries WHERE wiki_id=? AND workspace_id=?',
                       (wiki_id,workspace_id)).fetchone()
        if not row:return None
        item=dict(row);item['snapshot']=json.loads(item['snapshot']);return item


def _idempotent_approval_response(db, *, event_id, wiki, workspace_id, run_id,
                                  claim_id, source_signature):
    """Return the already-persisted approval without writing another event."""
    fact_ids = [row['fact_id'] for row in db.execute(
        'SELECT fact_id FROM memory_facts WHERE workspace_id=? AND run_id=? AND claim_id=? '
        'ORDER BY created_at,fact_id', (workspace_id, run_id, claim_id))]
    return {
        'event_id': event_id,
        'approved': True,
        'memory_method_only': True,
        'wiki_entry_saved': bool(wiki),
        'wiki_id': wiki['wiki_id'] if wiki else None,
        'valid_as_of': wiki['valid_as_of'] if wiki else None,
        'source_signature': (wiki['source_signature'] if wiki and wiki['source_signature']
                             else source_signature),
        'fact_memory_ids': fact_ids,
        'idempotent': True,
    }


def _active_claim_wiki(db, workspace_id, run_id, claim_id):
    return db.execute(
        "SELECT * FROM wiki_entries WHERE workspace_id=? AND source_run=? "
        "AND source_claim=? AND status='ACTIVE' "
        "ORDER BY approved_at DESC,rowid DESC LIMIT 1",
        (workspace_id, run_id, claim_id)).fetchone()


def approve(run_id,claim_id,request_id=None,path=None):
    run=load_run(run_id,path);report=get_report(run_id,path=path)
    if not run or not report:raise ValueError('Investigation not found')
    found=next((x for x in report.get('claims',[]) if x['claim_id']==claim_id),None)
    if not found:raise ValueError('Claim not found')
    # EXPLAINED_DIFFERENCE is independently verified too: the numeric difference is
    # reconciled by an authoritative disclosure note.  It may become Wiki memory,
    # but only with the same source binding and human approval requirements.
    if found['verification_status'] not in ('SUPPORTED','EXPLAINED_DIFFERENCE'):
        raise ValueError('Only independently supported claims can be approved')
    if not found.get('supporting_evidence') or not found.get('wiki_signature'):
        raise ValueError('Source-linked verifiable claim required for Wiki approval')
    # Gate 2 is mandatory and deterministic: only an explicit INVESTIGATE decision
    # recorded for THIS report version authorises promotion. NEED_HUMAN, STOP,
    # a missing gate record and an unrecognised decision all block approval.
    gate_results=[g for g in (found.get('gate_decisions') or [])
                  if g.get('gate')=='CLAIM_VERIFICATION_AUTHORIZATION']
    if not gate_results:
        raise ValueError('Claim-verification gate decision is required before Wiki approval')
    latest_gate=gate_results[-1]
    if latest_gate.get('decision')!='INVESTIGATE':
        raise ValueError('Claim-verification gate did not authorise promotion: '
                         + str(latest_gate.get('decision')))
    event_id=request_id or uuid.uuid4().hex
    method=('Check contemporaneous primary filings, recalculate source-linked financial facts, '
            'seek counter-evidence, and defer causality without primary proof.')
    accepted_at=utcnow()
    # Knowledge is valid from the research PIT that produced it, not from the
    # wall-clock approval time; otherwise a historical run could never reuse what
    # it just taught the system, and future runs would see it too early.
    valid_as_of=run['as_of_date'] or accepted_at[:10]
    # Bind the approved memory to the exact visible source snapshot. A later
    # filing makes this signature stale and suspends reuse (see suspend_stale_wiki).
    try:
        from .data_scope import workspace_data_db
        from .evidence import source_fingerprint
        data_path=workspace_data_db(run['workspace_id'])
        signature_of_sources=source_fingerprint(run['company'],run['as_of_date'],data_path)
    except Exception:
        signature_of_sources=''
    memory_existed = False
    existing_fact_ids: set[str] = set()
    with conn(path) as db:
        db.execute('BEGIN IMMEDIATE')
        existing=db.execute('SELECT * FROM human_reviews WHERE event_id=?',(event_id,)).fetchone()
        if existing:
            if (existing['run_id'],existing['claim_id'],existing['action'])!=(run_id,claim_id,'APPROVE'):
                raise ValueError('Idempotency key conflict')
            wiki=_active_claim_wiki(db,run['workspace_id'],run_id,claim_id)
            return _idempotent_approval_response(
                db,event_id=event_id,wiki=wiki,workspace_id=run['workspace_id'],
                run_id=run_id,claim_id=claim_id,source_signature=signature_of_sources)
        active=_active_claim_wiki(db,run['workspace_id'],run_id,claim_id)
        if active:
            if (int(active['source_version'])==int(report['version'])
                    and active['signature']==found['wiki_signature']):
                prior_event=db.execute(
                    "SELECT event_id FROM human_reviews WHERE run_id=? AND claim_id=? "
                    "AND action='APPROVE' ORDER BY created_at DESC,rowid DESC LIMIT 1",
                    (run_id,claim_id)).fetchone()
                return _idempotent_approval_response(
                    db,event_id=(prior_event['event_id'] if prior_event else event_id),
                    wiki=active,workspace_id=run['workspace_id'],run_id=run_id,
                    claim_id=claim_id,source_signature=signature_of_sources)
            raise ApprovalConflict(
                'Claim already has an active approval for report version '
                f"{active['source_version']}; refusing a duplicate approval for version "
                f"{report['version']} without changing the preserved approval history")
        prior_approval=db.execute(
            "SELECT event_id FROM human_reviews WHERE run_id=? AND claim_id=? "
            "AND action='APPROVE' ORDER BY created_at DESC,rowid DESC LIMIT 1",
            (run_id,claim_id)).fetchone()
        if prior_approval:
            raise ApprovalConflict(
                'Claim already has a preserved approval record; refusing a duplicate '
                'approval instead of rolling back the earlier decision')
        memory_existed=db.execute(
            'SELECT 1 FROM memories WHERE source_run=? AND source_claim=?',
            (run_id,claim_id)).fetchone() is not None
        existing_fact_ids={row['fact_id'] for row in db.execute(
            'SELECT fact_id FROM memory_facts WHERE workspace_id=? AND run_id=? AND claim_id=?',
            (run['workspace_id'],run_id,claim_id))}
        db.execute('''INSERT INTO human_reviews(event_id,run_id,claim_id,action,reason,
          previous_version,next_version,created_at) VALUES(?,?,?,?,?,?,?,?)''',
          (event_id,run_id,claim_id,'APPROVE','Analyst accepted numeric verification',report['version'],None,accepted_at))
        db.execute('''INSERT OR IGNORE INTO memories(memory_id,anomaly_type,method,failure_pattern,
          source_run,source_claim,approved_at,valid_as_of,workspace_id)
          VALUES(?,?,?,?,?,?,?,?,?)''',
          (uuid.uuid4().hex,found.get('rule') or 'disclosure_consistency',method,
           'Do not infer fraud or causality from a rule trigger.',
           run_id,claim_id,accepted_at,valid_as_of,run['workspace_id']))
        # The separately tagged source-checked numeric claim may be reused *only*
        # with an identical data-source fingerprint. It does not imply a verified cause.
        wiki_id=uuid.uuid4().hex
        inserted=db.execute('''INSERT OR IGNORE INTO wiki_entries(wiki_id,workspace_id,kind,anomaly_type,
          source_run,source_claim,source_version,signature,snapshot,method,approved_at,valid_as_of,
          company,source_signature,status)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
          (wiki_id,run['workspace_id'],'VERIFIED_NUMERIC_CLAIM',
           found.get('rule') or 'disclosure_consistency',run_id,claim_id,
           report['version'],found['wiki_signature'],dumps(found),method,accepted_at,
           valid_as_of,run['company'],signature_of_sources,'ACTIVE'))
        if inserted.rowcount!=1:
            raise ApprovalConflict(
                'A Wiki approval for this claim and report version already exists')
    # Promote the approved claim into structured Fact Memory. The human approval
    # that just happened is the authority; each *metric* value keeps its own
    # source, page and publication date so point-in-time reuse stays safe and the
    # same fiscal year may legitimately exist as as-reported and restated versions.
    fact_ids = []
    try:
        from . import memory
        sources = found.get('supporting_evidence') or []
        gate_authorised = latest_gate.get('decision') == 'INVESTIGATE'
        for item in sources:
            metric = item.get('metric')
            fiscal_year = item.get('fact_year')
            if not metric or fiscal_year is None or not item.get('source_id'):
                continue
            published = item.get('published_at')
            # The accounting basis comes from the evidence itself (the restatement
            # engine marks only genuinely re-presented comparatives). The calendar
            # year of publication must never be used to infer a restatement.
            basis = item.get('accounting_basis') or 'as-reported'
            statement = (
                f"{run['company']} FY{fiscal_year} {metric} = "
                f"{item.get('raw_value')} {item.get('unit')} "
                f"(normalized {item.get('value_cny')} CNY), "
                f"scope {item.get('scope') or 'consolidated'}, basis {basis}, "
                f"source page {item.get('page')}, published {published}.")
            fact_id = memory.propose_fact(
                workspace_id=run['workspace_id'], company=run['company'],
                company_name=run['company'] or run['company'],
                fiscal_year=int(fiscal_year), metric=metric, statement=statement,
                source_ids=[item['source_id']],
                source_file_hashes=[item['filing_sha256']] if item.get('filing_sha256') else [],
                source_pages=[item['page']] if item.get('page') is not None else [],
                source_publication_dates=[published] if published else [],
                accounting_scope=item.get('scope') or 'consolidated',
                accounting_basis=basis,
                applicable_period=f'{int(fiscal_year)}-FY',
                numeric_value_cny=item.get('value_cny'),
                run_id=run_id, claim_id=claim_id, path=path)
            memory.mark_verified(fact_id, gate_passed=gate_authorised,
                                 workspace_id=run['workspace_id'], path=path)
            memory.approve_fact(fact_id, approved_by=f'analyst:{event_id}',
                                reason='Human approval of an independently verified claim',
                                workspace_id=run['workspace_id'], path=path)
            memory.add_relation(workspace_id=run['workspace_id'], from_type='claim',
                                from_id=claim_id, relation='CONCLUDES_FACT',
                                to_type='fact', to_id=fact_id,
                                established_by='analyst approval', path=path)
            fact_ids.append(fact_id)
    except Exception as exc:
        # Never swallow a promotion failure: roll the approval back so the Wiki and
        # Fact Memory cannot disagree, then surface the error to the caller.
        with conn(path) as db:
            db.execute('DELETE FROM wiki_entries WHERE wiki_id=?',(wiki_id,))
            db.execute('DELETE FROM human_reviews WHERE event_id=?',(event_id,))
            # Never delete a memory row that predated this approval attempt.
            if not memory_existed:
                db.execute('DELETE FROM memories WHERE source_run=? AND source_claim=?',
                           (run_id,claim_id))
        try:
            from . import memory as _memory
            for fid in fact_ids:
                if fid in existing_fact_ids:
                    continue
                _memory.revoke_fact(fid,'promotion rollback',
                                    workspace_id=run['workspace_id'],path=path)
        except Exception:
            pass
        raise RuntimeError('Wiki approval rolled back: fact memory promotion failed: '
                           + str(exc)[:300]) from exc
    # Human approval promotes the corresponding RAG records: the same knowledge
    # must not be offered simultaneously as trusted and as "unverified reference".
    try:
        from . import hint_rag as _hint_rag
        _hint_rag.mark_promoted(workspace_id=run['workspace_id'], source_run_id=run_id,
                                source_claim_id=claim_id,
                                fact_id=fact_ids[0] if fact_ids else None, path=path)
    except Exception:
        pass
    return {'event_id':event_id,'approved':True,'memory_method_only':True,
            'wiki_entry_saved':True,'wiki_id':wiki_id,'valid_as_of':valid_as_of,
            'source_signature':signature_of_sources,'fact_memory_ids':fact_ids}


def reserve_review(run_id,claim_id,reason,event_id,path=None):
    """Allocate Vn exactly once, with SQLite writer locking and a run-level lease."""
    with conn(path) as db:
        db.execute('BEGIN IMMEDIATE')
        existing=db.execute('SELECT * FROM human_reviews WHERE event_id=?',(event_id,)).fetchone()
        if existing:
            if (existing['run_id'],existing['claim_id'],existing['action'])!=(run_id,claim_id,'REJECT'):
                raise ValueError('Idempotency key conflict')
            return dict(existing),False
        run=db.execute('SELECT * FROM runs WHERE run_id=?',(run_id,)).fetchone()
        if not run:raise ValueError('Run not found')
        if run['status']=='REVIEW_RUNNING':raise RuntimeError('Another review for this run is in progress')
        latest=db.execute('SELECT payload,version FROM reports WHERE run_id=? ORDER BY version DESC LIMIT 1',(run_id,)).fetchone()
        if latest is None:raise ValueError('Run does not yet have a report')
        report=json.loads(latest['payload'])
        if not any(c['claim_id']==claim_id for c in report.get('claims',[])):raise ValueError('Claim not found')
        version=latest['version']+1
        now=utcnow()
        db.execute('''INSERT INTO human_reviews VALUES(?,?,?,?,?,?,?,?)''',
          (event_id,run_id,claim_id,'REJECT',reason,latest['version'],version,now))
        db.execute('UPDATE runs SET status=? WHERE run_id=?',('REVIEW_RUNNING',run_id))
        return {'event_id':event_id,'run_id':run_id,'claim_id':claim_id,
                'action':'REJECT','reason':reason,'previous_version':latest['version'],
                'next_version':version,'created_at':now},True


def import_run(source_run_id, target_workspace_id, note='', path=None):
    """Copy one run's history into another workspace, without breaking isolation.

    This is the only supported way to recover a report that was created under a
    different workspace identifier. It is deliberately *copy-only*:

    * the source run, its reports and its traces are never modified;
    * the source ``workspace_id`` is never rewritten;
    * human approvals and Wiki entries are **not** copied, because consent is
      workspace-scoped and must not be transferred silently;
    * the transfer is recorded in ``workspace_imports`` and the new run keeps
      ``imported_from_run`` / ``imported_from_workspace``.

    The caller must already own the target workspace (the API derives it from the
    request header) and must present the exact source run id.
    """
    if not isinstance(source_run_id, str) or not re.fullmatch(r'[0-9a-f]{32}', source_run_id):
        raise ValueError('Run id must be a 32-character hexadecimal identifier')
    if not target_workspace_id:
        raise ValueError('Target workspace is required')
    init(path)
    with conn(path) as db:
        source = db.execute('SELECT * FROM runs WHERE run_id=?', (source_run_id,)).fetchone()
        if not source:
            raise ValueError('Source run not found')
        if source['workspace_id'] == target_workspace_id:
            raise ValueError('Run already belongs to this workspace; open it from history')
        existing = db.execute(
            '''SELECT * FROM runs WHERE workspace_id=? AND imported_from_run=?''',
            (target_workspace_id, source_run_id)).fetchone()
        if existing:
            return {'run_id': existing['run_id'], 'already_imported': True,
                    'source_run_id': source_run_id,
                    'source_workspace_id': source['workspace_id'],
                    'target_workspace_id': target_workspace_id,
                    'mode': existing['mode'], 'status': existing['status']}
        new_run_id = uuid.uuid4().hex
        imported_at = utcnow()
        db.execute('''INSERT INTO runs(run_id,company,year,as_of_date,mode,created_at,
            status,max_rounds,last_version,api_tokens,error,workspace_id,current_round,
            cancel_requested,finished_at,imported_from_run,imported_from_workspace,imported_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (new_run_id, source['company'], source['year'], source['as_of_date'],
             source['mode'], source['created_at'], source['status'], source['max_rounds'],
             source['last_version'], source['api_tokens'], source['error'],
             target_workspace_id, source['current_round'], source['cancel_requested'],
             source['finished_at'], source_run_id, source['workspace_id'], imported_at))
        reports = 0
        for row in db.execute('SELECT version,created_at,payload FROM reports '
                              'WHERE run_id=? ORDER BY version', (source_run_id,)):
            payload = json.loads(row['payload'])
            metadata = dict(payload.get('metadata') or {})
            metadata.update({'imported_from_run': source_run_id,
                             'imported_from_workspace': source['workspace_id'],
                             'imported_at': imported_at,
                             'imported_note': 'Recovered copy; the original run is unchanged'})
            payload['run_id'] = new_run_id
            payload['metadata'] = metadata
            db.execute('INSERT INTO reports(run_id,version,created_at,payload) VALUES(?,?,?,?)',
                       (new_run_id, row['version'], row['created_at'], dumps(payload)))
            reports += 1
        reflections = 0
        for row in db.execute('SELECT version,round,payload FROM reflections WHERE run_id=?',
                              (source_run_id,)):
            db.execute('INSERT OR REPLACE INTO reflections(run_id,version,round,payload) '
                       'VALUES(?,?,?,?)',
                       (new_run_id, row['version'], row['round'], row['payload']))
            reflections += 1
        traces = 0
        for row in db.execute('SELECT * FROM tool_traces WHERE run_id=? ORDER BY id',
                              (source_run_id,)):
            db.execute('''INSERT INTO tool_traces(run_id,version,round,actor,tool,input,
                output,created_at,duration_ms,cache_status,error,source_ids)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                (new_run_id, row['version'], row['round'], row['actor'], row['tool'],
                 row['input'], row['output'], row['created_at'], row['duration_ms'],
                 row['cache_status'], row['error'], row['source_ids']))
            traces += 1
        db.execute('''INSERT INTO workspace_imports(import_id,target_workspace_id,
            source_workspace_id,source_run_id,new_run_id,note,imported_at)
            VALUES(?,?,?,?,?,?,?)''',
            (uuid.uuid4().hex, target_workspace_id, source['workspace_id'],
             source_run_id, new_run_id, str(note)[:400], imported_at))
    return {'run_id': new_run_id, 'already_imported': False,
            'source_run_id': source_run_id,
            'source_workspace_id': source['workspace_id'],
            'target_workspace_id': target_workspace_id,
            'mode': source['mode'], 'status': source['status'],
            'reports_copied': reports, 'reflections_copied': reflections,
            'tool_traces_copied': traces,
            'note': 'Copy-only recovery: source run untouched, approvals not copied'}


def list_imports(workspace_id='default', path=None):
    with conn(path) as db:
        return [dict(r) for r in db.execute(
            'SELECT * FROM workspace_imports WHERE target_workspace_id=? '
            'ORDER BY imported_at DESC', (workspace_id,))]


def export_history(run_id,path=None):
    run=load_run(run_id,path)
    if not run:return None
    with conn(path) as db:
        reports=[json.loads(r['payload']) for r in db.execute(
            'SELECT payload FROM reports WHERE run_id=? ORDER BY version',(run_id,))]
    return {'run':run,'reports':reports,'reviews':reviews(run_id,path),
            'reflections':get_reflections(run_id,path=path),
            'tool_traces':get_traces(run_id,path=path),
            'provenance':'Saved research snapshots, not investment recommendations'}
