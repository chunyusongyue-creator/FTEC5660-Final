"""Immutable read-only tool cache with source-fingerprint invalidation.

A cache key binds the tool, the normalised arguments, the investigation universe
(company, reporting year, point-in-time cutoff) and -- critically -- the SHA-256
of every filing visible at that cutoff.  When a new filing, an approved
correction or any source revision changes the visible set, the fingerprint
changes, so stale results can never be replayed silently.

The cache never stores anything that depends on a specific run's narrative, and
it is scoped by workspace, so private workspace data cannot leak between
sessions.  A cached *source* may be shown to the Verifier, but verification and
recalculation always run again in Python.
"""
from __future__ import annotations

import hashlib
import json

from . import store


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def normalise_args(args: dict | None) -> dict:
    """Order-independent, type-stable argument normalisation."""
    if not args:
        return {}
    out = {}
    for key in sorted(args):
        value = args[key]
        if isinstance(value, str):
            out[key] = value.strip()
        elif isinstance(value, float) and value.is_integer():
            out[key] = int(value)
        else:
            out[key] = value
    return out


def fingerprint(*, tool: str, args: dict | None, company: str, year: int,
                as_of_date: str, workspace_id: str, source_signature: str) -> str:
    payload = {
        'tool': tool,
        'args': normalise_args(args),
        'company': company,
        'year': int(year),
        'as_of_date': as_of_date,
        'workspace_id': workspace_id,
        'source_signature': source_signature,
    }
    return hashlib.sha256(_dumps(payload).encode('utf-8')).hexdigest()


def get(fp: str, workspace_id: str, path=None) -> dict | None:
    with store.conn(path) as db:
        row = db.execute('SELECT * FROM tool_cache WHERE fingerprint=? AND workspace_id=?',
                         (fp, workspace_id)).fetchone()
        if not row:
            return None
        db.execute('''UPDATE tool_cache SET hit_count=hit_count+1,last_hit_at=?
                      WHERE fingerprint=?''', (store.utcnow(), fp))
    item = dict(row)
    try:
        item['payload'] = json.loads(item['payload'])
    except (TypeError, ValueError):
        return None
    return item


def put(fp: str, *, workspace_id: str, tool: str, args: dict | None, company: str,
        year: int, as_of_date: str, source_signature: str, payload,
        path=None) -> None:
    with store.conn(path) as db:
        db.execute('''INSERT INTO tool_cache(fingerprint,workspace_id,tool,args,company,
          year,as_of_date,source_signature,payload,created_at,last_hit_at,hit_count)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,0)
          ON CONFLICT(fingerprint) DO UPDATE SET payload=excluded.payload,
            created_at=excluded.created_at''',
          (fp, workspace_id, tool, _dumps(normalise_args(args)), company, int(year),
           as_of_date, source_signature, _dumps(payload), store.utcnow(),
           store.utcnow()))


def invalidate_source_signature(source_signature: str, path=None) -> int:
    """Drop every entry produced from a superseded source snapshot."""
    with store.conn(path) as db:
        cur = db.execute('DELETE FROM tool_cache WHERE source_signature=?',
                         (source_signature,))
        return cur.rowcount


def invalidate_company(company: str, path=None) -> int:
    with store.conn(path) as db:
        cur = db.execute('DELETE FROM tool_cache WHERE company=?', (company,))
        return cur.rowcount


def statistics(path=None, workspace_id: str | None = None) -> dict:
    with store.conn(path) as db:
        if workspace_id is None:
            rows = db.execute('''SELECT workspace_id,COUNT(*) n,SUM(hit_count) hits
                                 FROM tool_cache GROUP BY workspace_id''').fetchall()
        else:
            rows = db.execute('''SELECT workspace_id,COUNT(*) n,SUM(hit_count) hits
                                 FROM tool_cache WHERE workspace_id=? GROUP BY workspace_id''',
                              (workspace_id,)).fetchall()
    return {'entries': sum(r['n'] for r in rows),
            'hits': sum(r['hits'] or 0 for r in rows),
            'by_workspace': {r['workspace_id']: r['n'] for r in rows}}
