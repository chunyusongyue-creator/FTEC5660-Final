import sqlite3, hashlib, re, math
from pathlib import Path
from datetime import date

class DataEngine:
    def __init__(self, path='data/processed/research.db'):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db=sqlite3.connect(path)
        self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''CREATE TABLE IF NOT EXISTS filings(id TEXT PRIMARY KEY, company TEXT, year INTEGER, kind TEXT, published_at TEXT, path TEXT, sha256 TEXT);
        CREATE TABLE IF NOT EXISTS chunks(source_id TEXT PRIMARY KEY, filing_id TEXT REFERENCES filings(id), page INTEGER, text TEXT);
        CREATE TABLE IF NOT EXISTS facts(id INTEGER PRIMARY KEY, filing_id TEXT REFERENCES filings(id), source_id TEXT REFERENCES chunks(source_id), metric TEXT, year INTEGER, scope TEXT, raw_value REAL, unit TEXT, value REAL, UNIQUE(filing_id,source_id,metric,year,scope));''')
    def ingest(self,path,company,year,kind,published_at):
        import pymupdf
        date.fromisoformat(published_at)
        path=Path(path); digest=hashlib.sha256(path.read_bytes()).hexdigest(); fid=digest
        existing=self.db.execute('SELECT * FROM filings WHERE id=?',(fid,)).fetchone()
        if existing:
            if (existing['company'],existing['year'],existing['kind'],existing['published_at'])!=(company,int(year),kind,published_at): raise ValueError('Conflicting metadata for identical PDF')
            return fid
        with pymupdf.open(path) as doc, self.db:
            self.db.execute('INSERT INTO filings VALUES(?,?,?,?,?,?,?)',(fid,company,year,kind,published_at,str(path),digest))
            for i,p in enumerate(doc,1):
                text=p.get_text(sort=True)
                for j,start in enumerate(range(0,len(text),1000)):
                    self.db.execute('INSERT INTO chunks VALUES(?,?,?,?)',(f'{fid}:{i}:{j}',fid,i,text[start:start+1200]))
        return fid
    def search_filings(self,company,as_of_date,year=None,kind=None):
        date.fromisoformat(as_of_date)
        return [dict(r) for r in self.db.execute('SELECT * FROM filings WHERE company=? AND published_at<=? AND (? IS NULL OR year=?) AND (? IS NULL OR kind=?) ORDER BY published_at',(company,as_of_date,year,year,kind,kind))]
    def retrieve_evidence(self,query,filing_ids,as_of_date,top_k=5,semantic=False,scope=None,metric=None):
        import jieba
        from rank_bm25 import BM25Okapi
        date.fromisoformat(as_of_date)
        if not filing_ids or top_k<=0:return []
        rows=[dict(r) for r in self.db.execute('SELECT c.*,f.published_at FROM chunks c JOIN filings f ON f.id=c.filing_id WHERE f.published_at<=? AND c.filing_id IN ('+','.join('?' for _ in filing_ids)+')',(as_of_date,*filing_ids))]

        if scope is not None or metric is not None:
            conditions = [
                "f.published_at <= ?"
            ]
            params = [as_of_date]

            if scope is not None:
                conditions.append("a.scope = ?")
                params.append(scope)

            if metric is not None:
                conditions.append("a.metric = ?")
                params.append(metric)

            sql = (
                "SELECT DISTINCT a.filing_id, c.page "
                "FROM facts a "
                "JOIN chunks c ON c.source_id = a.source_id "
                "JOIN filings f ON f.id = a.filing_id "
                "WHERE " + " AND ".join(conditions)
            )

            allowed_pages = {
                (r["filing_id"], r["page"])
                for r in self.db.execute(sql, params)
            }

            rows = [
                r for r in rows
                if (r["filing_id"], r["page"])
                in allowed_pages
            ]

        rows.sort(
            key=lambda r: (
                r["filing_id"],
                r["page"],
                r["source_id"]
            )
        )

        if not rows:return []
        tokens=lambda s:[t for t in jieba.lcut(s.lower()) if t.strip()]
        corpus=[tokens(r['text']) for r in rows]; q=tokens(query)
        if not q or not any(corpus):return []
        scores=BM25Okapi(corpus).get_scores(q)
        order=sorted(range(len(rows)),key=lambda i:float(scores[i]),reverse=True)
        semantic_status='DISABLED'
        if semantic:
            # Hybrid retrieval is an optional enhancement: the shipped app
            # requirements deliberately exclude the heavy embedding stack, and a
            # missing package must degrade to lexical BM25 instead of breaking
            # the agent's recommended retrieval entry point. The degradation is
            # reported on every row so it can never be mistaken for a hybrid run.
            order,scores,semantic_status=self._semantic_fuse(rows,query,order)
        return [dict(rows[i],retrieval_score=float(scores[i]),semantic_status=semantic_status) for i in order[:top_k]]

    def _semantic_fuse(self,rows,query,order):
        """Reciprocal-rank fusion of BM25 and bge embeddings, with explicit status."""
        try:
            from sentence_transformers import SentenceTransformer
            import numpy as np
        except Exception:
            return order,self._bm25_scores(rows,query),'UNAVAILABLE_MISSING_SENTENCE_TRANSFORMERS'
        model_name = 'BAAI/bge-small-zh-v1.5'
        try:
            if not hasattr(self, '_embedding_model'):
                self._embedding_model = SentenceTransformer(
                    model_name, device='cpu'
                )
            model = self._embedding_model
        except Exception:
            return order,self._bm25_scores(rows,query),'UNAVAILABLE_MODEL_LOAD_FAILED'

        cache_dir = Path('data/indexes')
        cache_dir.mkdir(parents=True, exist_ok=True)

        signature = model_name + ':v1:' + repr([
            (r['source_id'], r['text']) for r in rows
        ])
        cache_key = hashlib.sha256(
            signature.encode('utf-8')
        ).hexdigest()
        cache_file = cache_dir / f'{cache_key}.npy'
        status='USED_COMPUTED'
        if cache_file.exists():
            doc_emb = np.load(cache_file, allow_pickle=False)
            status='USED_CACHED'
        else:
            doc_emb = model.encode(
                [r['text'] for r in rows],
                normalize_embeddings=True,
                show_progress_bar=True
            )
            np.save(cache_file, doc_emb)

        query_emb = model.encode(
            [query], normalize_embeddings=True
        )[0]
        sem=np.argsort(-(doc_emb@query_emb)); fused={i:1/(60+j+1) for j,i in enumerate(order)}
        for j,i in enumerate(sem):fused[int(i)]+=1/(60+j+1)
        return sorted(fused,key=fused.get,reverse=True),fused,status

    @staticmethod
    def _bm25_scores(rows,query):
        """Recompute the lexical ordering so fusion failure keeps real scores."""
        import jieba
        from rank_bm25 import BM25Okapi
        tokens=lambda s:[t for t in jieba.lcut(s.lower()) if t.strip()]
        return BM25Okapi([tokens(r['text']) for r in rows]).get_scores(tokens(query))
    def add_fact(self,filing_id,source_id,metric,year,scope,raw_value,unit):
        factor={'元':1,'万元':10000,'亿元':100000000,'千元':1000,'CNY':1,'CNY_thousand':1000,'CNY_million':1000000}[unit]
        if not math.isfinite(float(raw_value)):raise ValueError('Invalid amount')
        if not self.db.execute('SELECT 1 FROM chunks WHERE source_id=? AND filing_id=?',(source_id,filing_id)).fetchone():raise ValueError('Source mismatch')
        with self.db:
            self.db.execute('INSERT INTO facts(filing_id,source_id,metric,year,scope,raw_value,unit,value) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(filing_id,source_id,metric,year,scope) DO UPDATE SET raw_value=excluded.raw_value,unit=excluded.unit,value=excluded.value',(filing_id,source_id,metric,year,scope,raw_value,unit,raw_value*factor))
    def get_financial_series(self,company,metric,as_of_date,scope='consolidated'):
        date.fromisoformat(as_of_date)
        return [dict(r) for r in self.db.execute('SELECT a.*,f.published_at,c.page FROM facts a JOIN filings f ON f.id=a.filing_id JOIN chunks c ON c.source_id=a.source_id WHERE f.company=? AND a.metric=? AND a.scope=? AND f.published_at<=? ORDER BY a.year,f.published_at',(company,metric,scope,as_of_date))]
    def compare_disclosures(self,id1,id2,as_of_date):
        date.fromisoformat(as_of_date)
        rows=[self.db.execute('SELECT a.*,f.company,f.published_at FROM facts a JOIN filings f ON f.id=a.filing_id WHERE a.id=? AND f.published_at<=?',(i,as_of_date)).fetchone() for i in (id1,id2)]
        if any(r is None for r in rows):raise ValueError('Missing or future fact')
        a,b=rows
        if any(a[k]!=b[k] for k in ('company','metric','year','scope')):raise ValueError('Incompatible facts')
        return {'before':dict(a),'after':dict(b),'difference':b['value']-a['value'],'status':'REVIEW_REQUIRED' if a['value']!=b['value'] else 'MATCH'}

def calculate_ratios(previous,current,threshold=.2):
    def growth(key):
        a,b=previous.get(key),current.get(key)
        if key == 'accounts_receivable':
            a = previous.get(key, previous.get('receivables'))
            b = current.get(key, current.get('receivables'))
        return None if a is None or b is None or a<=0 else (b-a)/a
    r,c,a,i=map(growth,['revenue','operating_cash_flow','accounts_receivable','inventory'])
    def turnover(d):
        cost,start,end=(d.get(k) for k in ('cost_of_sales','inventory_begin','inventory'))
        return None if None in (cost,start,end) or start+end<=0 else cost/((start+end)/2)
    t0,t1=turnover(previous),turnover(current)
    def rule(name,x,y):
        return {'rule':name,'difference':None if x is None or y is None else x-y,'triggered':None if x is None or y is None else x-y>threshold}
    return [rule('revenue_cashflow',r,c),rule('receivables_revenue',a,r),dict(rule('inventory_revenue',i,r),turnover_previous=t0,turnover_current=t1)]
