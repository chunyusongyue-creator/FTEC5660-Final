"""Reproducible COVERAGE & LATENCY benchmark, not accuracy without human gold labels.
Only 9 real-company/year cases x 3 rules (=27 rule evaluations) are grounded here.
"""
from __future__ import annotations
import csv,json,sys,time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from src.agentic import finance
from src.agentic.workflow import Investigation

def run(cutoff='2026-12-03',include_agent=False):
    records=[];start=time.perf_counter()
    for company in finance.COMPANIES:
        for year in (2023,2024,2025):
            t=time.perf_counter();r=finance.screen(company,year,cutoff)
            for rule in r['rules']:
                records.append({'company':company,'year':year,'rule':rule['rule'],
                    'status':rule['status'],'gap':rule['gap'],'threshold':rule['threshold'],
                    'source_links':sum(x is not None and x['source_id'] is not None for x in rule['inputs']),
                    'seconds':round(time.perf_counter()-t,5),'ground_truth':'NOT_HUMAN_LABELLED'})
    out=ROOT/'evaluation/actual_rule_results.csv'
    with out.open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(records[0]));w.writeheader();w.writerows(records)
    summary={'as_of_date':cutoff,'real_case_company_years':9,'rule_evaluations':len(records),
        'review_required':sum(r['status']=='REVIEW_REQUIRED' for r in records),
        'insufficient':sum(r['status']=='INSUFFICIENT' for r in records),
        'source_links_present':sum(r['source_links'] for r in records),
        'duration_seconds':round(time.perf_counter()-start,3),
        'precision':None,'recall':None,'f1':None,
        'reason':'No independently human-labelled anomaly explanations or ground-truth causes; no invented scores.'}
    if include_agent:
        t=time.perf_counter()
        rep=Investigation().run('000333',2025,cutoff,'offline',5)
        summary['offline_agent_demo']={'run_id':rep['run_id'],'status':rep['status'],
          'claims':len(rep['claims']),'reflection_rounds':len(rep['reflection_rounds']),
          'duration_seconds':round(time.perf_counter()-t,3),'llm_calls':0}
    (ROOT/'evaluation/actual_summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--as-of',default='2026-12-03');p.add_argument('--include-agent',action='store_true')
    a=p.parse_args();run(a.as_of,a.include_agent)
