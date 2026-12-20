import argparse,csv,json
from src.data_engine import DataEngine
p=argparse.ArgumentParser(); p.add_argument('command',choices=['ingest','search','facts']); p.add_argument('--company');p.add_argument('--as-of');p.add_argument('--query',default='营业收入');p.add_argument('--semantic',action='store_true');p.add_argument('--manifest',default='data/metadata/manifest.csv');p.add_argument('--facts',default='data/metadata/facts.csv');a=p.parse_args(); e=DataEngine()
if a.command=='ingest':
    with open(a.manifest,encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):print(e.ingest(r['path'],r['company'],int(r['year']),r['kind'],r['published_at']))
elif a.command=='facts':
    with open(a.facts,encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):e.add_fact(r['filing_id'],r['source_id'],r['metric'],int(r['year']),r['scope'],float(r['raw_value']),r['unit'])
else:
    if not a.company or not a.as_of:p.error('--company and --as-of required')
    filings=e.search_filings(a.company,a.as_of);print(json.dumps(e.retrieve_evidence(a.query,[r['id'] for r in filings],a.as_of,semantic=a.semantic),ensure_ascii=False,indent=2))
