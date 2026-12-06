"""Deterministic finance, time-aware evidence, reconciliation and retrieval (no model arithmetic)."""
from __future__ import annotations
import json, math, re, sqlite3
from collections import Counter
from datetime import date
from pathlib import Path
from .store import DATA_DB

COMPANIES={'000333':'美的集团 Midea','000651':'格力电器 Gree','002594':'比亚迪 BYD'}
METRICS=['revenue','operating_cash_flow','accounts_receivable','inventory','cost_of_sales','net_profit','total_assets']
LABELS={'revenue':'营业收入','operating_cash_flow':'经营活动现金流量净额','accounts_receivable':'应收账款','inventory':'存货','cost_of_sales':'营业成本','net_profit':'净利润','total_assets':'资产总计'}
RULES={'revenue_cashflow':'营业收入与经营现金流增长背离','receivables_revenue':'应收账款增长超过营收','inventory_revenue':'存货增长超过营收'}

def dbconn(path=DATA_DB):
    # Read-only access prevents tools from modifying filings/facts, except through explicit upload/ingestion.
    path=Path(path).resolve()
    if not path.is_file():raise FileNotFoundError(f'Research database missing: {path}')
    db=sqlite3.connect('file:'+str(path)+'?mode=ro',uri=True,check_same_thread=False)
    db.row_factory=sqlite3.Row
    return db

def check_date(d):return date.fromisoformat(d).isoformat()
def company_name(company):return COMPANIES.get(company,company)

def visible_filings(company,as_of,year=None,kind=None,path=DATA_DB):
    check_date(as_of)
    with dbconn(path) as db:
        return [dict(r) for r in db.execute('''SELECT id,company,year,kind,published_at,sha256,path FROM filings
         WHERE company=? AND published_at<=? AND (? IS NULL OR year=?) AND (? IS NULL OR kind=?)
         ORDER BY published_at DESC,id DESC''',(company,as_of,year,year,kind,kind))]

def period_facts(company,report_year,as_of,path=DATA_DB):
    """Use ONE original annual report's current and comparative figures, consistent reporting scope.
    An explicit later correction for the same report year overrides the annual filing only if it has facts.
    """
    filings=visible_filings(company,as_of,year=report_year,path=path)
    # An uploaded correction PDF may be indexed with zero or just one manually attested
    # financial field. Never let an incomplete correction silently erase a complete
    # annual consolidated statement. Use a single source filing with the best full
    # current+comparative field coverage; inspect partial corrections separately via
    # compare_versions. This never merges differing scopes or disclosure versions.
    options=[]
    with dbconn(path) as db:
        for candidate in filings:
            if candidate['kind'] not in ('annual','correction'):
                continue
            selected=[dict(r) for r in db.execute('''SELECT a.*, c.page, f.published_at,f.year as report_year
              FROM facts a JOIN chunks c ON a.source_id=c.source_id
              JOIN filings f ON f.id=a.filing_id
              WHERE a.filing_id=? AND a.scope='consolidated' AND a.year IN (?,?)
              ORDER BY a.year DESC,a.metric''',
              (candidate['id'],report_year,report_year-1))]
            present={(r['year'],r['metric']) for r in selected}
            current=sum((report_year,m) in present for m in METRICS)
            comparative=sum((report_year-1,m) in present for m in METRICS)
            # A year-on-year full statement requires both sides. Equal completeness
            # favors later corrected disclosures, but not a text-only correction.
            options.append(((current+comparative,current,comparative,candidate['published_at']),candidate,selected))
    if not options:return {'filing':None,'facts':{},'missing':METRICS}
    _,f,rows=max(options,key=lambda x:x[0])
    if not rows:return {'filing':None,'facts':{},'missing':METRICS}
    facts={}
    for r in rows:
        key=(r['year'],r['metric'])
        if key in facts:raise ValueError(f'Ambiguous fact: {key}')
        facts[key]=r
    return {'filing':f,'facts':facts,'missing':[m for m in METRICS if (report_year,m) not in facts]}

def safe_growth(a,b):
    if a is None or b is None or a<=0:return None
    return (b-a)/a

def round_num(x):
    return round(float(x),8) if x is not None and math.isfinite(float(x)) else None

def _fact_summary(r):
    if r is None:return None
    return {k:r.get(k) for k in ('id','filing_id','source_id','metric','year','scope','raw_value','unit','value','page','published_at','report_year')}

def screen(company,year,as_of,threshold=.2,path=DATA_DB):
    if company not in COMPANIES:raise ValueError('Unsupported company')
    if not 2023<=int(year)<=2025:raise ValueError('Year must be 2023–2025 in current benchmark')
    if not 0<=float(threshold)<=1:raise ValueError('threshold must be 0–1')
    p=period_facts(company,year,as_of,path)
    def rec(metric,y):return p['facts'].get((y,metric))
    def val(metric,y):
        r=rec(metric,y)
        return r['value'] if r else None
    growth={m:safe_growth(val(m,year-1),val(m,year)) for m in METRICS}
    costs=val('cost_of_sales',year);a=val('inventory',year-1);b=val('inventory',year)
    turns=None if None in (costs,a,b) or a+b<=0 else costs/((a+b)/2)
    inv_days=None if not turns or turns<=0 else 365/turns
    revenue=val('revenue',year);cash=val('operating_cash_flow',year)
    receiv=val('accounts_receivable',year)
    ratios={'cash_to_revenue':None if not revenue else round_num(cash/revenue) if cash is not None else None,
      'receivables_to_revenue':None if not revenue else round_num(receiv/revenue) if receiv is not None else None,
      'inventory_turnover':round_num(turns),'inventory_days':round_num(inv_days),
      'net_margin':None if not revenue else round_num(val('net_profit',year)/revenue) if val('net_profit',year) is not None else None}
    defs=[('revenue_cashflow','revenue','operating_cash_flow'),('receivables_revenue','accounts_receivable','revenue'),('inventory_revenue','inventory','revenue')]
    rules=[]
    for key,positive,negative in defs:
        x,y=growth[positive],growth[negative]
        gap=None if None in (x,y) else x-y
        refs=[_fact_summary(rec(m,yr)) for m in (positive,negative) for yr in (year-1,year)]
        rules.append({'rule':key,'label':RULES[key],'status':'INSUFFICIENT' if gap is None else ('REVIEW_REQUIRED' if gap>threshold else 'PASS'),
         'gap':round_num(gap),'threshold':threshold,'formula':f'growth({positive}) - growth({negative})',
         'growth':{positive:round_num(x),negative:round_num(y)},'inputs':refs,
         'scope':'consolidated','financial_value_status':'EXTRACTED_NOT_MANUALLY_VERIFIED'})
    return {'company':company,'company_name':company_name(company),'year':year,'as_of_date':as_of,
       'filing':p['filing'],'rules':rules,'growth':{k:round_num(v) for k,v in growth.items()},
       'ratios':ratios,'values':{m:round_num(val(m,year)) for m in METRICS},
       'facts':[_fact_summary(r) for r in p['facts'].values()],
       'missing_fields':p['missing'],'data_quality_note':'Financial figures are derived from Member 1 extraction; PDF value accuracy has not been independently audited.'}

def fact_series(company,metric,as_of,path=DATA_DB):
    check_date(as_of)
    if metric not in METRICS:raise ValueError('Unsupported metric')
    with dbconn(path) as db:
        return [dict(r) for r in db.execute('''SELECT a.*,c.page,f.published_at,f.year as report_year
         FROM facts a JOIN chunks c ON c.source_id=a.source_id JOIN filings f ON f.id=a.filing_id
         WHERE f.company=? AND a.metric=? AND a.scope='consolidated' AND f.published_at<=?
         ORDER BY a.year,f.published_at''',(company,metric,as_of))]

def source_evidence(source_id,company,as_of,path=DATA_DB):
    if not isinstance(source_id,str) or len(source_id)>200:return None
    with dbconn(path) as db:
        r=db.execute('''SELECT c.source_id,c.filing_id,c.page,c.text,f.company,f.year as report_year,f.kind,f.published_at,f.path
          FROM chunks c JOIN filings f ON f.id=c.filing_id WHERE c.source_id=? AND f.company=? AND f.published_at<=?''',
          (source_id,company,as_of)).fetchone()
        return dict(r) if r else None

def _tokens(s):
    # UTF-8 Chinese bigrams plus words; no remote embedding download required for offline MVP.
    out=[]
    for t in re.findall(r'[\u4e00-\u9fff]+|[a-zA-Z_]+|\d+(?:[.,]\d+)*',s.lower()):
        if re.fullmatch(r'[\u4e00-\u9fff]+',t):out.extend([t[i:i+2] for i in range(max(1,len(t)-1))])
        else:out.append(t)
    return out

def retrieve(company,query,as_of,year=None,metric=None,top_k=5,path=DATA_DB):
    check_date(as_of)
    if not 1<=top_k<=20:raise ValueError('top_k must be 1–20')
    if metric and metric not in METRICS:raise ValueError('Unknown metric')
    if not query.strip():raise ValueError('Empty query')
    # Scope by financial fact pages FIRST; otherwise cap corpus per query to avoid expensive full corpus scans.
    term=LABELS.get(metric,'')+' '+query
    with dbconn(path) as db:
        if metric:
            rows=[dict(r) for r in db.execute('''SELECT DISTINCT c.source_id,c.filing_id,c.page,c.text,f.published_at
              FROM chunks c JOIN filings f ON f.id=c.filing_id
              WHERE f.company=? AND f.published_at<=? AND (? IS NULL OR f.year=?)
                AND EXISTS(SELECT 1 FROM facts a JOIN chunks fc ON fc.source_id=a.source_id
                  WHERE a.filing_id=c.filing_id AND fc.page=c.page AND a.metric=? AND a.scope='consolidated')
              LIMIT 250''',(company,as_of,year,year,metric))]
        else:
            rows=[dict(r) for r in db.execute('''SELECT c.source_id,c.filing_id,c.page,c.text,f.published_at
              FROM chunks c JOIN filings f ON f.id=c.filing_id
              WHERE f.company=? AND f.published_at<=? AND (? IS NULL OR f.year=?)
              ORDER BY f.published_at DESC,c.page LIMIT 1600''',(company,as_of,year,year))]
    if not rows:return []
    q=Counter(_tokens(term))
    scores=[]
    for r in rows:
        tt=Counter(_tokens(r['text'][:1400]));hit=sum(min(tf,3)*idf for t,tf in tt.items() if (idf:=q.get(t)))
        scores.append((hit,r))
    scores.sort(key=lambda x:(x[0],x[1]['published_at']),reverse=True)
    return [dict(r,retrieval_score=round_num(sc)) for sc,r in scores[:top_k] if sc>0]

def compare_versions(company,metric,financial_year,as_of,path=DATA_DB):
    if metric not in METRICS:raise ValueError('Unknown metric')
    rows=fact_series(company,metric,as_of,path)
    rows=[r for r in rows if r['year']==financial_year]
    distinct=[]
    for r in rows:
        if all(s['filing_id']!=r['filing_id'] for s in distinct):distinct.append(r)
    changes=[]
    for i,old in enumerate(distinct):
        for new in distinct[i+1:]:
            if old['published_at']>=new['published_at']:continue
            if old['scope']!=new['scope']:continue
            delta=new['value']-old['value']
            changes.append({'before':_fact_summary(old),'after':_fact_summary(new),
              'difference_cny':round_num(delta),'relative_change':round_num(delta/abs(old['value'])) if old['value'] else None,
              'status':'MATCH' if math.isclose(old['value'],new['value'],rel_tol=1e-9,abs_tol=.01) else 'REVIEW_REQUIRED',
              'interpretation':'Requires checking reporting basis/restatement; difference alone is not wrongdoing.'})
    return {'company':company,'metric':metric,'financial_year':financial_year,'as_of_date':as_of,
      'versions':[_fact_summary(r) for r in distinct],'comparisons':changes}

def cross_company(as_of,year,path=DATA_DB):
    out=[]
    for comp in COMPANIES:
        s=screen(comp,year,as_of,path=path)
        out.append({'company':comp,'name':company_name(comp),'filing_date':s['filing']['published_at'] if s['filing'] else None,
          'ratios':s['ratios'],'growth':s['growth'],'values':s['values'],'alerts':[r for r in s['rules'] if r['status']=='REVIEW_REQUIRED']})
    return out
