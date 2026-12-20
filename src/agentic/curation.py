"""Human-confirmed correction fact entry; immutable original source data and no guessed values."""
import math,sqlite3
from pathlib import Path
from . import finance,store

FACTORS={'元':1,'万元':10000,'亿元':100000000,'千元':1000,
         'CNY':1,'CNY_thousand':1000,'CNY_million':1000000}

def register(filing_id,source_id,metric,financial_year,raw_value,unit,confirmed=False,db_path=None):
    if not confirmed:raise ValueError('Manual analyst confirmation is mandatory')
    if metric not in finance.METRICS or unit not in FACTORS:raise ValueError('Invalid financial indicator/unit')
    if not math.isfinite(raw_value):raise ValueError('Financial value must be finite')
    source=Path(db_path or store.DATA_DB)
    with finance.dbconn(source) as db:
        f=db.execute('SELECT * FROM filings WHERE id=?',(filing_id,)).fetchone()
        if f is None or f['kind']!='correction':raise ValueError('Only newly uploaded correction reports may receive curated facts')
        p=(store.ROOT/f['path']).resolve() if not Path(f['path']).is_absolute() else Path(f['path']).resolve()
        if not p.is_relative_to((store.ROOT/'data/uploads').resolve()):raise ValueError('Original benchmark facts are immutable')
        if not (f['year']-1<=financial_year<=f['year']):raise ValueError('Financial year incompatible with filing year')
        chunk=db.execute('SELECT text,page FROM chunks WHERE source_id=? AND filing_id=?',(source_id,filing_id)).fetchone()
        if chunk is None:raise ValueError('Source ID does not belong to selected filing')
        original=''.join(chunk['text'].replace(',','').split())
        # Test digits are literally present; does not prove number relates to requested row or unit.
        v=str(int(abs(raw_value)))
        if v not in original:raise ValueError('Amount literal not located in linked source text')
    with sqlite3.connect(str(source),timeout=30) as db:
        prev=db.execute('''SELECT id,raw_value,unit FROM facts WHERE filing_id=? AND source_id=?
                        AND metric=? AND year=? AND scope='consolidated' ''',
                        (filing_id,source_id,metric,financial_year)).fetchone()
        if prev:
            if (prev[1],prev[2])!=(raw_value,unit):raise ValueError('Conflict: recorded value is immutable')
            return {'fact_id':prev[0],'status':'ALREADY_REGISTERED','page':chunk['page']}
        record=db.execute('''INSERT INTO facts(filing_id,source_id,metric,year,scope,raw_value,unit,value)
                 VALUES(?,?,?,?,?,?,?,?)''',(filing_id,source_id,metric,financial_year,'consolidated',
                                            raw_value,unit,raw_value*FACTORS[unit]))
        return {'fact_id':record.lastrowid,'status':'OPERATOR_REGISTERED','page':chunk['page'],
                'warning':'A number in the source page is NOT a full accounting audit; second-person review and authentication are needed.'}
