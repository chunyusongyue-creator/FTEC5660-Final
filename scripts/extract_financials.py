import argparse
import json
import re
import sqlite3
from pathlib import Path

# Verified layout for BYD's 2024 annual report.
METRICS = {
    'accounts_receivable': (142, '应收账款'),
    'inventory': (142, '存货'),
    'total_assets': (142, '资产总计'),
    'revenue': (145, '营业收入'),
    'cost_of_sales': (145, '营业成本'),
    'net_profit': (145, '净利润'),
    'operating_cash_flow': (149, '经营活动产生的现金流量净额'),
}

def extract(db):
    with sqlite3.connect(db) as conn:
        conn.execute('PRAGMA foreign_keys=ON')
        filings = conn.execute("SELECT id FROM filings WHERE company='002594' AND year=2024 AND kind='annual'").fetchall()
        if len(filings) != 1:
            raise ValueError('Expected exactly one BYD 2024 annual filing')
        filing_id = filings[0][0]
        facts = []
        values = {}
        for metric, (page, label) in METRICS.items():
            pattern = re.compile(r'^\s*(?:[一二三四五六七八九]+、\s*|减：\s*)?' + re.escape(label) + r'\s+(?:\d+\s+)?([\d,]+)\s+([\d,]+)\s*$')
            matches = []
            for source_id, text in conn.execute('SELECT source_id,text FROM chunks WHERE filing_id=? AND page=? ORDER BY source_id', (filing_id,page)):
                for line in text.splitlines():
                    match = pattern.fullmatch(line)
                    if match:
                        matches.append((source_id, tuple(int(v.replace(',','')) for v in match.groups())))
            if not matches or len({m[1] for m in matches}) != 1:
                raise ValueError(f'Missing or conflicting evidence: {metric}')
            source_id, pair = matches[0]
            values[metric] = {}
            for year, raw in zip((2024,2023),pair):
                values[metric][year] = raw*1000
                facts.append((filing_id,source_id,metric,year,'consolidated',raw,'CNY_thousand',raw*1000))
        conn.executemany('INSERT INTO facts(filing_id,source_id,metric,year,scope,raw_value,unit,value) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(filing_id,source_id,metric,year,scope) DO UPDATE SET raw_value=excluded.raw_value,unit=excluded.unit,value=excluded.value',facts)
    return values

def analyze(values):
    growth = {m: (v[2024]/v[2023]-1)*100 for m,v in values.items()}
    revenue = growth['revenue']
    return {'growth_percent': {m:round(v,2) for m,v in growth.items()}, 'screening_flags': {'revenue_cash_flow_divergence': revenue>0 and growth['operating_cash_flow']<0, 'receivables_outpace_revenue': growth['accounts_receivable']>revenue, 'inventory_outpaces_revenue':growth['inventory']>revenue}, 'note':'Screening flags are not findings of misconduct. Inventory turnover requires additional opening balances.'}

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', required=True, type=Path)
    args = parser.parse_args()
    if not args.db.is_file():
        parser.error('Database file not found')
    values = extract(args.db)
    print(json.dumps({'facts_written':sum(map(len,values.values())), **analyze(values)},indent=2))
