"""Three-layer long-term memory: facts, procedures and episodes.

The Verified Wiki started life as a single approved-claim table.  That is enough
to replay one number, but not enough to run a *knowledge-driven* investigation, so
memory is split into three layers with different trust rules:

``Fact Memory``
    Company-specific, source-bound, independently verified facts.  Only
    ``APPROVED`` facts may be reused, and only while their source publication date
    is inside the investigation's point-in-time cutoff.

``Procedural Memory``
    Transferable investigation methods ("when two annual reports disagree on cost
    of sales, check the policy-change note and the reclassification amount").
    Procedures may be *suggested* to the Planner but never assert a fact.

``Episodic Memory``
    Structured summaries of what happened in a completed run: which hypothesis
    failed, which tool produced nothing, which query finally worked.  Episodes are
    always ``CANDIDATE`` until a human promotes them; they never become trusted
    facts on their own.

Every promotion is a state transition with an explicit actor and audit row.  The
module writes only to the runtime database; the research database stays read-only.
"""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from typing import Any, Iterable

from . import store

# --------------------------------------------------------------------------- #
# Vocabularies
# --------------------------------------------------------------------------- #

FACT_STATUSES = ('CANDIDATE', 'VERIFIED_PENDING_APPROVAL', 'APPROVED',
                 'CONTESTED', 'SUPERSEDED', 'REVOKED')
REUSABLE_STATUSES = ('APPROVED',)
TERMINAL_STATUSES = ('SUPERSEDED', 'REVOKED')
PROCEDURE_STATUSES = ('CANDIDATE', 'TESTED', 'APPROVED', 'REJECTED')
EPISODE_STATUSES = ('CANDIDATE', 'APPROVED', 'REJECTED')

#: Bilingual surface forms per metric.  These are *aliases of the same concept*;
#: genuinely different accounting concepts are deliberately kept apart (see
#: ``NON_EQUIVALENT_METRICS``), so "营业成本" can never resolve to "营业总收入".
METRIC_ALIASES: dict[str, tuple[str, ...]] = {
    'revenue': ('营业收入', '营业总收入', '收入', 'revenue', 'sales', 'turnover',
                'total revenue', 'operating revenue'),
    'operating_cash_flow': ('经营活动现金流量净额', '经营活动产生的现金流量净额',
                            '经营现金流', '经营现金流量', 'ocf',
                            'operating cash flow', 'cash from operations'),
    'accounts_receivable': ('应收账款', '应收款项', 'accounts receivable',
                            'receivables', 'ar'),
    'inventory': ('存货', '库存', 'inventory', 'inventories', 'stock'),
    'cost_of_sales': ('营业成本', '营业总成本', '销售成本', 'cost of sales',
                      'cogs', 'cost of goods sold', 'cost of revenue'),
    'net_profit': ('净利润', '归属于母公司股东的净利润', '净利', 'net profit',
                   'net income', 'profit attributable'),
    'total_assets': ('资产总计', '资产合计', '总资产', 'total assets', 'assets'),
}

#: Metric pairs that are frequently confused but are NOT interchangeable.
NON_EQUIVALENT_METRICS: tuple[tuple[str, str], ...] = (
    ('revenue', 'net_profit'),
    ('revenue', 'cost_of_sales'),
    ('cost_of_sales', 'net_profit'),
    ('operating_cash_flow', 'net_profit'),
    ('total_assets', 'revenue'),
)

#: Investigation scenarios used to match procedural memory.
SCENARIO_KEYWORDS = {
    'cross_report_difference': ('disclosure', 'version', '重列', 'restat', 'reclass',
                                'difference', '差异'),
    'cash_conversion': ('cash flow', 'ocf', '现金流', 'cash conversion', 'divergence'),
    'working_capital': ('receivable', 'inventory', '应收', '存货', 'working capital'),
}


def _dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str)


def _loads(text, default):
    try:
        value = json.loads(text)
        return value if value is not None else default
    except (TypeError, ValueError):
        return default


def _text(value) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


#: Concepts attached to a fact that a later filing explicitly re-presents.
#: Indexing them lets a "re-presented" question find a restated comparative without
#: weakening the metric-alias guard.
RESTATEMENT_KEYWORDS: tuple[str, ...] = (
    '经重列', '重列', '重述', '追溯调整', '前期差错更正', '会计政策变更', '重分类',
    '比较期重列', 'restated', 're-presented', 're-presented comparative',
    'restatement', 'comparative restatement', 'prior period adjustment',
)

_WORD_CHAR = r'a-z0-9'


def _alias_matches(alias: str, lowered: str) -> bool:
    """Match a CJK alias as a substring, a Latin alias as a whole word/phrase.

    Substring matching for Latin aliases is unsafe: the short alias ``ar`` for
    accounts receivable is contained in "comp**ar**ative", which made the query
    "restated comparative" resolve to the wrong metric.
    """
    alias = alias.lower()
    if re.search(r'[\u4e00-\u9fff]', alias):
        return alias in lowered
    pattern = (rf'(?<![{_WORD_CHAR}])'
               + re.escape(alias).replace(r'\ ', r'\s+')
               + rf'(?![{_WORD_CHAR}])')
    return re.search(pattern, lowered) is not None


def resolve_metric(query: str) -> str | None:
    """Resolve free text to exactly one metric, or ``None`` when ambiguous.

    The **longest** matching alias wins, so the specific phrase "cost of sales"
    resolves to ``cost_of_sales`` even though the generic alias "sales" also
    belongs to ``revenue``.  A genuine tie between two concepts of equal
    specificity (e.g. "营业成本 营业收入") returns ``None`` on purpose: silently
    picking one of two similar metrics is exactly the retrieval error this project
    must avoid.
    """
    if not query:
        return None
    lowered = str(query).lower()
    best: dict[str, int] = {}
    for metric, aliases in METRIC_ALIASES.items():
        for alias in aliases:
            if _alias_matches(alias, lowered):
                best[metric] = max(best.get(metric, 0), len(alias))
    if not best:
        return None
    ranked = sorted(best.items(), key=lambda item: -item[1])
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return None
    return ranked[0][0]


def keywords_for(metric: str | None, extra: Iterable[str] = ()) -> list[str]:
    words = list(METRIC_ALIASES.get(metric or '', ()))
    words.extend(str(x) for x in extra)
    return sorted({w.strip() for w in words if str(w).strip()})


# --------------------------------------------------------------------------- #
# Schema (FTS5 is optional and Chinese-aware)
# --------------------------------------------------------------------------- #

FTS_AVAILABLE = False
FTS_TOKENIZER = 'none'


def init_schema(path=None) -> dict:
    """Create the memory tables.  Safe to call repeatedly."""
    global FTS_AVAILABLE, FTS_TOKENIZER
    with store.conn(path) as db:
        db.executescript('''
        CREATE TABLE IF NOT EXISTS memory_facts(
          fact_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL DEFAULT 'default',
          company TEXT NOT NULL, company_name TEXT, fiscal_year INTEGER NOT NULL,
          metric TEXT NOT NULL, statement TEXT NOT NULL,
          accounting_scope TEXT NOT NULL DEFAULT 'consolidated',
          accounting_basis TEXT NOT NULL DEFAULT 'as-reported',
          applicable_period TEXT, source_ids TEXT NOT NULL DEFAULT '[]',
          source_file_hashes TEXT NOT NULL DEFAULT '[]',
          source_pages TEXT NOT NULL DEFAULT '[]',
          source_publication_dates TEXT NOT NULL DEFAULT '[]',
          latest_source_published_at TEXT,
          verified_at TEXT, approved_by TEXT, approved_at TEXT,
          knowledge_status TEXT NOT NULL DEFAULT 'CANDIDATE',
          superseded_by TEXT, superseded_at TEXT, revoked_at TEXT, revoked_reason TEXT,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          keywords TEXT NOT NULL DEFAULT '[]', bilingual_aliases TEXT NOT NULL DEFAULT '[]',
          run_id TEXT, claim_id TEXT, evidence_ids TEXT NOT NULL DEFAULT '[]',
          confidence_basis TEXT, numeric_value_cny REAL,
          content_hash TEXT NOT NULL DEFAULT '',
          supersedes_fact_id TEXT);
        CREATE INDEX IF NOT EXISTS memory_facts_lookup_idx
          ON memory_facts(workspace_id,company,fiscal_year,metric,knowledge_status);
        CREATE TABLE IF NOT EXISTS memory_procedures(
          procedure_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL DEFAULT 'default',
          title TEXT NOT NULL, applicable_scenarios TEXT NOT NULL DEFAULT '[]',
          trigger_conditions TEXT NOT NULL DEFAULT '[]',
          recommended_tools TEXT NOT NULL DEFAULT '[]',
          investigation_steps TEXT NOT NULL DEFAULT '[]',
          expected_evidence TEXT NOT NULL DEFAULT '[]',
          known_failure_modes TEXT NOT NULL DEFAULT '[]',
          validation_cases TEXT NOT NULL DEFAULT '[]',
          review_status TEXT NOT NULL DEFAULT 'CANDIDATE',
          successful_uses INTEGER NOT NULL DEFAULT 0,
          unsuccessful_uses INTEGER NOT NULL DEFAULT 0,
          last_used_at TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
          approved_at TEXT, approved_by TEXT, source_episode_ids TEXT NOT NULL DEFAULT '[]',
          evidence_of_effectiveness TEXT NOT NULL DEFAULT '[]');
        CREATE TABLE IF NOT EXISTS memory_episodes(
          episode_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL DEFAULT 'default',
          run_id TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1,
          company TEXT NOT NULL, year INTEGER, as_of_date TEXT,
          initial_hypotheses TEXT NOT NULL DEFAULT '[]',
          actions TEXT NOT NULL DEFAULT '[]',
          failed_tools TEXT NOT NULL DEFAULT '[]',
          plan_changes TEXT NOT NULL DEFAULT '[]',
          effective_strategy TEXT, resolution TEXT, missing_evidence TEXT NOT NULL DEFAULT '[]',
          information_gain TEXT NOT NULL DEFAULT '[]',
          tool_calls INTEGER NOT NULL DEFAULT 0, tokens INTEGER NOT NULL DEFAULT 0,
          latency_ms REAL, scope_note TEXT,
          review_status TEXT NOT NULL DEFAULT 'CANDIDATE',
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
        CREATE INDEX IF NOT EXISTS memory_episodes_run_idx
          ON memory_episodes(workspace_id,run_id);
        CREATE TABLE IF NOT EXISTS knowledge_relations(
          relation_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL DEFAULT 'default',
          from_type TEXT NOT NULL, from_id TEXT NOT NULL, relation TEXT NOT NULL,
          to_type TEXT NOT NULL, to_id TEXT NOT NULL,
          established_by TEXT NOT NULL, created_at TEXT NOT NULL,
          UNIQUE(workspace_id,from_type,from_id,relation,to_type,to_id));
        CREATE TABLE IF NOT EXISTS knowledge_reuse_trace(
          trace_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL DEFAULT 'default',
          run_id TEXT, query TEXT, memory_type TEXT, retrieved_ids TEXT NOT NULL DEFAULT '[]',
          selection_reason TEXT, applied_strategy TEXT,
          reused_fact_ids TEXT NOT NULL DEFAULT '[]', llm_used INTEGER NOT NULL DEFAULT 0,
          eligibility TEXT, new_evidence TEXT NOT NULL DEFAULT '[]',
          resolved_changes TEXT NOT NULL DEFAULT '[]',
          tool_calls_saved INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        ''')
        # Additive migration for databases created before the immutability fix.
        present = {row['name'] for row in db.execute('PRAGMA table_info(memory_facts)')}
        for name, spec in (('content_hash', "TEXT NOT NULL DEFAULT ''"),
                           ('supersedes_fact_id', 'TEXT')):
            if name not in present:
                db.execute(f'ALTER TABLE memory_facts ADD COLUMN {name} {spec}')
        # Chinese-aware full-text index. The default 'unicode61' tokenizer does not
        # segment Chinese, so 'trigram' is required (SQLite >= 3.34).
        try:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_fts "
                       "USING fts5(fact_id UNINDEXED, statement, keywords, "
                       "tokenize='trigram')")
            FTS_AVAILABLE, FTS_TOKENIZER = True, 'trigram'
        except Exception:
            try:
                db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS memory_facts_fts "
                           "USING fts5(fact_id UNINDEXED, statement, keywords)")
                FTS_AVAILABLE, FTS_TOKENIZER = True, 'unicode61'
            except Exception:
                FTS_AVAILABLE, FTS_TOKENIZER = False, 'none'
    return {'fts_available': FTS_AVAILABLE, 'fts_tokenizer': FTS_TOKENIZER}


# --------------------------------------------------------------------------- #
# Fact Memory
# --------------------------------------------------------------------------- #

_ALLOWED_TRANSITIONS = {
    'CANDIDATE': {'VERIFIED_PENDING_APPROVAL', 'REVOKED'},
    'VERIFIED_PENDING_APPROVAL': {'APPROVED', 'REJECTED', 'REVOKED', 'CONTESTED'},
    'APPROVED': {'CONTESTED', 'SUPERSEDED', 'REVOKED'},
    'CONTESTED': {'APPROVED', 'SUPERSEDED', 'REVOKED'},
    'SUPERSEDED': set(),
    'REVOKED': set(),
}


def _require_transition(current: str, new: str) -> None:
    if new not in _ALLOWED_TRANSITIONS.get(current, set()):
        raise ValueError(f'Illegal memory transition {current} -> {new}')


def _atomic_transition(db, fact_id: str, new_status: str, expected_from: str,
                       assignments: str, params: tuple, *, workspace_id: str) -> None:
    """Compare-and-set the knowledge status in ONE statement.

    Two guards are combined deliberately:

    * ``WHERE knowledge_status=?`` prevents two concurrent approvals from both
      winning (the loser sees ``rowcount == 0``);
    * ``AND workspace_id=?`` prevents a caller in another workspace from moving
      this fact at all, even if it knows the ``fact_id``.
    """
    cur = db.execute(
        f'UPDATE memory_facts SET knowledge_status=?,{assignments} '
        f'WHERE fact_id=? AND knowledge_status=? AND workspace_id=?',
        (new_status, *params, fact_id, expected_from, workspace_id))
    if cur.rowcount != 1:
        owned = db.execute('SELECT 1 FROM memory_facts WHERE fact_id=? AND workspace_id=?',
                           (fact_id, workspace_id)).fetchone()
        if not owned:
            raise ValueError('Unknown fact in this workspace')
        raise ValueError('Knowledge state changed concurrently; reload and retry')


def _current_status(db, fact_id: str, *, workspace_id: str) -> str:
    row = db.execute('SELECT knowledge_status FROM memory_facts '
                     'WHERE fact_id=? AND workspace_id=?',
                     (fact_id, workspace_id)).fetchone()
    if not row:
        raise ValueError('Unknown fact in this workspace')
    return row['knowledge_status']


def _audit(event: str, payload: dict, path=None) -> None:
    """Record knowledge lifecycle events in the append-only gate history."""
    with store.conn(path) as db:
        db.execute("INSERT INTO knowledge_reuse_trace(trace_id,workspace_id,run_id,query,"
                   "memory_type,retrieved_ids,selection_reason,applied_strategy,"
                   "reused_fact_ids,llm_used,eligibility,new_evidence,resolved_changes,"
                   "tool_calls_saved,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                   (uuid.uuid4().hex, payload.get('workspace_id', 'default'),
                    payload.get('run_id'), event, 'AUDIT',
                    _dumps(payload.get('ids', [])), payload.get('reason', ''),
                    payload.get('action', ''), '[]', 0,
                    payload.get('status', ''), '[]', '[]', 0, store.utcnow()))


def _fact_content_hash(*, statement: str, numeric_value_cny: float | None,
                       accounting_scope: str, accounting_basis: str,
                       applicable_period: str | None, source_ids: list[str],
                       source_file_hashes: list[str], source_pages: list[int],
                       source_publication_dates: list[str]) -> str:
    """Hash every field a human approval actually vouches for.

    The fact id is derived from this hash, so changing any approved content
    yields a *different* row instead of mutating the approved one.
    """
    payload = {
        'statement': statement,
        'numeric_value_cny': numeric_value_cny,
        'accounting_scope': accounting_scope,
        'accounting_basis': accounting_basis,
        'applicable_period': applicable_period,
        'source_ids': sorted(source_ids),
        'source_file_hashes': sorted(source_file_hashes),
        'source_pages': sorted(int(p) for p in source_pages),
        'source_publication_dates': sorted(source_publication_dates),
    }
    return hashlib.sha256(_dumps(payload).encode('utf-8')).hexdigest()[:20]


def propose_fact(*, workspace_id: str, company: str, company_name: str,
                 fiscal_year: int, metric: str, statement: str,
                 source_ids: list[str], source_file_hashes: list[str],
                 source_pages: list[int], source_publication_dates: list[str],
                 accounting_scope: str = 'consolidated',
                 accounting_basis: str = 'as-reported',
                 applicable_period: str | None = None,
                 numeric_value_cny: float | None = None,
                 run_id: str | None = None, claim_id: str | None = None,
                 evidence_ids: list[str] | None = None,
                 confidence_basis: str = 'machine-extracted, independently recalculated',
                 path=None) -> str:
    """Create a CANDIDATE fact, or return the existing row for identical content.

    Approved facts are immutable.  Re-proposing the same company/period/metric
    with different content creates a **new versioned CANDIDATE** that must be
    verified and approved again; the approved row is never updated in place, so no
    unreviewed text can inherit a previous approval.
    """
    source_publication_dates = [str(d) for d in source_publication_dates if d]
    applicable_period = applicable_period or f'{int(fiscal_year)}-FY'
    content_hash = _fact_content_hash(
        statement=statement, numeric_value_cny=numeric_value_cny,
        accounting_scope=accounting_scope, accounting_basis=accounting_basis,
        applicable_period=applicable_period, source_ids=source_ids,
        source_file_hashes=source_file_hashes, source_pages=source_pages,
        source_publication_dates=source_publication_dates)
    fact_id = 'F-' + hashlib.sha256(
        f'{workspace_id}|{company}|{fiscal_year}|{metric}|{accounting_basis}|'
        f'{",".join(sorted(source_ids))}|{content_hash}'.encode()).hexdigest()[:16]
    now = store.utcnow()
    keywords = keywords_for(metric)
    if accounting_basis == 'restated-comparative':
        # Index the re-presentation concept so "re-presented" finds the fact
        # without weakening the metric-alias guard.
        keywords = sorted(set(keywords) | set(RESTATEMENT_KEYWORDS))
    with store.conn(path) as db:
        previous = db.execute(
            '''SELECT fact_id FROM memory_facts
               WHERE workspace_id=? AND company=? AND fiscal_year=? AND metric=?
                 AND accounting_scope=? AND fact_id<>?
               ORDER BY created_at DESC,rowid DESC LIMIT 1''',
            (workspace_id, company, int(fiscal_year), metric, accounting_scope,
             fact_id)).fetchone()
        supersedes = previous['fact_id'] if previous else None
        db.execute('''INSERT INTO memory_facts(
          fact_id,workspace_id,company,company_name,fiscal_year,metric,statement,
          accounting_scope,accounting_basis,applicable_period,source_ids,
          source_file_hashes,source_pages,source_publication_dates,
          latest_source_published_at,verified_at,approved_by,approved_at,
          knowledge_status,created_at,updated_at,keywords,bilingual_aliases,
          run_id,claim_id,evidence_ids,confidence_basis,numeric_value_cny,
          content_hash,supersedes_fact_id)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(fact_id) DO NOTHING''',
          (fact_id, workspace_id, company, company_name, int(fiscal_year), metric,
           statement, accounting_scope, accounting_basis, applicable_period,
           _text(source_ids), _text(source_file_hashes), _text(source_pages),
           _text(source_publication_dates),
           max(source_publication_dates) if source_publication_dates else None,
           None, None, None, 'CANDIDATE', now, now,
           _text(keywords), _text(METRIC_ALIASES.get(metric, ())),
           run_id, claim_id, _text(evidence_ids or []), confidence_basis,
           numeric_value_cny, content_hash, supersedes))
        existing = db.execute('SELECT knowledge_status FROM memory_facts WHERE fact_id=?',
                              (fact_id,)).fetchone()
        if existing and existing['knowledge_status'] == 'CANDIDATE':
            # Safe to refresh an unapproved draft's searchable text only.
            _fts_upsert(db, fact_id, statement, keywords)
        for source_id, sha in zip(source_ids, source_file_hashes):
            db.execute('''INSERT OR IGNORE INTO knowledge_relations(
              relation_id,workspace_id,from_type,from_id,relation,to_type,to_id,
              established_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)''',
              (uuid.uuid4().hex, workspace_id, 'fact', fact_id, 'SUPPORTED_BY',
               'source', f'{source_id}|{sha}', 'verifier+registry', now))
        if supersedes:
            db.execute('''INSERT OR IGNORE INTO knowledge_relations(
              relation_id,workspace_id,from_type,from_id,relation,to_type,to_id,
              established_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)''',
              (uuid.uuid4().hex, workspace_id, 'fact', fact_id, 'REVISION_OF',
               'fact', supersedes, 'content-hash versioning', now))
    return fact_id


def _fts_upsert(db, fact_id: str, statement: str, keywords: Iterable[str]) -> None:
    if not FTS_AVAILABLE:
        return
    try:
        db.execute('DELETE FROM memory_facts_fts WHERE fact_id=?', (fact_id,))
        db.execute('INSERT INTO memory_facts_fts(fact_id,statement,keywords) VALUES(?,?,?)',
                   (fact_id, statement, ' '.join(keywords)))
    except Exception:
        pass


def mark_verified(fact_id: str, *, gate_passed: bool, verified_at: str | None = None,
                  workspace_id: str = 'default', path=None) -> str:
    """Move CANDIDATE -> VERIFIED_PENDING_APPROVAL, only after the gates passed."""
    if not gate_passed:
        raise ValueError('Fact cannot be verified: evidence gate did not pass')
    with store.conn(path) as db:
        current = _current_status(db, fact_id, workspace_id=workspace_id)
        _require_transition(current, 'VERIFIED_PENDING_APPROVAL')
        _atomic_transition(db, fact_id, 'VERIFIED_PENDING_APPROVAL', current,
                           'verified_at=?,updated_at=?',
                           (verified_at or store.utcnow(), store.utcnow()),
                           workspace_id=workspace_id)
    _audit('FACT_VERIFIED', {'workspace_id': workspace_id, 'ids': [fact_id],
                             'status': 'VERIFIED_PENDING_APPROVAL'}, path)
    return 'VERIFIED_PENDING_APPROVAL'


def approve_fact(fact_id: str, *, approved_by: str, reason: str = '',
                 workspace_id: str = 'default', path=None) -> dict:
    """Human approval.  The only path to ``APPROVED`` (reusable)."""
    if not approved_by or not str(approved_by).strip():
        raise ValueError('Human approver identity is required')
    if str(approved_by).strip().lower() in ('agent', 'llm', 'model', 'system'):
        raise ValueError('Knowledge can only be approved by a human reviewer')
    now = store.utcnow()
    with store.conn(path) as db:
        current = _current_status(db, fact_id, workspace_id=workspace_id)
        _require_transition(current, 'APPROVED')
        _atomic_transition(db, fact_id, 'APPROVED', current,
                           'approved_by=?,approved_at=?,updated_at=?',
                           (approved_by, now, now), workspace_id=workspace_id)
    _audit('FACT_APPROVED', {'workspace_id': workspace_id, 'ids': [fact_id],
                             'reason': reason, 'status': 'APPROVED'}, path)
    return {'fact_id': fact_id, 'knowledge_status': 'APPROVED', 'approved_by': approved_by,
            'approved_at': now}


def contest_fact(fact_id: str, reason: str, *, workspace_id: str = 'default',
                 path=None) -> str:
    with store.conn(path) as db:
        current = _current_status(db, fact_id, workspace_id=workspace_id)
        _require_transition(current, 'CONTESTED')
        _atomic_transition(db, fact_id, 'CONTESTED', current,
                           'updated_at=?', (store.utcnow(),),
                           workspace_id=workspace_id)
    _audit('FACT_CONTESTED', {'workspace_id': workspace_id, 'ids': [fact_id],
                              'reason': reason, 'status': 'CONTESTED'}, path)
    return 'CONTESTED'


def supersede_fact(old_fact_id: str, new_fact_id: str, reason: str,
                   *, workspace_id: str = 'default', path=None) -> str:
    """Retire an old fact in favour of a newly approved disclosure version."""
    if old_fact_id == new_fact_id:
        raise ValueError('A fact cannot supersede itself')
    now = store.utcnow()
    with store.conn(path) as db:
        current = _current_status(db, old_fact_id, workspace_id=workspace_id)
        new = db.execute('SELECT knowledge_status FROM memory_facts '
                         'WHERE fact_id=? AND workspace_id=?',
                         (new_fact_id, workspace_id)).fetchone()
        if not new:
            raise ValueError('Unknown replacement fact in this workspace')
        if new['knowledge_status'] != 'APPROVED':
            raise ValueError('Replacement fact must be approved first')
        _require_transition(current, 'SUPERSEDED')
        _atomic_transition(db, old_fact_id, 'SUPERSEDED', current,
                           'superseded_by=?,superseded_at=?,updated_at=?',
                           (new_fact_id, now, now), workspace_id=workspace_id)
        db.execute('''INSERT OR IGNORE INTO knowledge_relations(
          relation_id,workspace_id,from_type,from_id,relation,to_type,to_id,
          established_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)''',
          (uuid.uuid4().hex, workspace_id, 'fact', old_fact_id, 'SUPERSEDED_BY',
           'fact', new_fact_id, 'human approval', now))
    _audit('FACT_SUPERSEDED', {'workspace_id': workspace_id,
                               'ids': [old_fact_id, new_fact_id], 'reason': reason,
                               'status': 'SUPERSEDED'}, path)
    return 'SUPERSEDED'


def revoke_fact(fact_id: str, reason: str, *, workspace_id: str = 'default',
                path=None) -> str:
    with store.conn(path) as db:
        current = _current_status(db, fact_id, workspace_id=workspace_id)
        if current in TERMINAL_STATUSES:
            raise ValueError('Fact is already terminal')
        _atomic_transition(db, fact_id, 'REVOKED', current,
                           'revoked_at=?,revoked_reason=?,updated_at=?',
                           (store.utcnow(), str(reason)[:400], store.utcnow()),
                           workspace_id=workspace_id)
    _audit('FACT_REVOKED', {'workspace_id': workspace_id, 'ids': [fact_id],
                            'reason': reason, 'status': 'REVOKED'}, path)
    return 'REVOKED'


def get_fact(fact_id: str, *, workspace_id: str = 'default', path=None) -> dict | None:
    with store.conn(path) as db:
        row = db.execute('SELECT * FROM memory_facts WHERE fact_id=? AND workspace_id=?',
                         (fact_id, workspace_id)).fetchone()
    if not row:
        return None
    return _decode_fact(dict(row))


def _decode_fact(row: dict) -> dict:
    for key in ('source_ids', 'source_file_hashes', 'source_pages',
                'source_publication_dates', 'keywords', 'bilingual_aliases',
                'evidence_ids'):
        row[key] = _loads(row.get(key), [])
    return row


def list_facts(*, workspace_id: str = 'default', company: str | None = None,
               fiscal_year: int | None = None, metric: str | None = None,
               status: str | None = None, limit: int = 100, path=None) -> list[dict]:
    sql = 'SELECT * FROM memory_facts WHERE workspace_id=?'
    args: list[Any] = [workspace_id]
    if company:
        sql += ' AND company=?'
        args.append(company)
    if fiscal_year is not None:
        sql += ' AND fiscal_year=?'
        args.append(int(fiscal_year))
    if metric:
        sql += ' AND metric=?'
        args.append(metric)
    if status:
        sql += ' AND knowledge_status=?'
        args.append(status)
    sql += ' ORDER BY updated_at DESC,fact_id LIMIT ?'
    args.append(min(max(int(limit), 1), 1000))
    with store.conn(path) as db:
        return [_decode_fact(dict(r)) for r in db.execute(sql, args)]


def fact_health(*, workspace_id: str = 'default', path=None) -> dict:
    counts = {status: 0 for status in FACT_STATUSES}
    with store.conn(path) as db:
        for row in db.execute('''SELECT knowledge_status,COUNT(*) n FROM memory_facts
                                 WHERE workspace_id=? GROUP BY knowledge_status''',
                              (workspace_id,)):
            counts[row['knowledge_status']] = row['n']
        procedures = db.execute('''SELECT review_status,COUNT(*) n FROM memory_procedures
                                   WHERE workspace_id=? GROUP BY review_status''',
                                (workspace_id,)).fetchall()
        episodes = db.execute('''SELECT review_status,COUNT(*) n FROM memory_episodes
                                 WHERE workspace_id=? GROUP BY review_status''',
                              (workspace_id,)).fetchall()
    return {'facts': counts,
            'facts_total': sum(counts.values()),
            'procedures': {r['review_status']: r['n'] for r in procedures},
            'episodes': {r['review_status']: r['n'] for r in episodes},
            'fts': {'available': FTS_AVAILABLE, 'tokenizer': FTS_TOKENIZER}}


# --------------------------------------------------------------------------- #
# Contradiction / temporal versioning
# --------------------------------------------------------------------------- #

def detect_conflicts(*, workspace_id: str, company: str, fiscal_year: int,
                     metric: str, new_value_cny: float | None,
                     new_source_ids: list[str], source_publication_date: str,
                     accounting_basis: str = 'as-reported', path=None) -> list[dict]:
    """Compare a new disclosure value with approved facts for the same scope.

    A conflict does not prove the old fact wrong: the same fiscal year can
    legitimately appear as originally reported, restated and re-presented.  The
    difference is therefore recorded, the affected fact is flagged ``CONTESTED``
    (suspended from reuse) and a replacement candidate is created for review.
    """
    conflicts = []
    if new_value_cny is None:
        return conflicts
    facts = list_facts(workspace_id=workspace_id, company=company,
                       fiscal_year=fiscal_year, metric=metric, path=path)
    for fact in facts:
        if fact['knowledge_status'] in TERMINAL_STATUSES:
            continue
        if fact.get('accounting_basis') != accounting_basis:
            continue
        old_value = fact.get('numeric_value_cny')
        if old_value is None:
            continue
        if set(new_source_ids) and set(new_source_ids) <= set(fact.get('source_ids') or []):
            continue  # identical provenance, not a new disclosure
        tolerance = max(1.0, abs(old_value) * 1e-9)
        if abs(new_value_cny - old_value) <= tolerance:
            continue
        conflicts.append({'fact_id': fact['fact_id'], 'old_value_cny': old_value,
                          'new_value_cny': new_value_cny,
                          'difference_cny': round(new_value_cny - old_value, 4),
                          'knowledge_status': fact['knowledge_status'],
                          'source_publication_date': source_publication_date})
        if fact['knowledge_status'] == 'APPROVED':
            try:
                contest_fact(fact['fact_id'],
                             f'New disclosure published {source_publication_date} '
                             f'reports {metric} {fiscal_year} as {new_value_cny}',
                             workspace_id=workspace_id, path=path)
            except ValueError:
                pass
    return conflicts


# --------------------------------------------------------------------------- #
# Procedural Memory
# --------------------------------------------------------------------------- #

CORE_PROCEDURES = (
    {
        'title': 'Cross-report difference: check the policy-change note first',
        'applicable_scenarios': ['cross_report_difference'],
        'trigger_conditions': ['two annual reports disagree on the same metric/fiscal year',
                               'the later filing contains 经重列 / restated language'],
        'recommended_tools': ['investigate_restatement', 'retrieve_evidence',
                              'compare_disclosures'],
        'investigation_steps': [
            'compare_disclosures for the metric and fiscal year',
            'investigate_restatement to locate the disclosed adjustment amount',
            'reconcile earlier value + adjustment against the later value',
            'if no amount matches, search 重要会计政策变更 / 前期差错更正 notes',
        ],
        'expected_evidence': ['policy-change note', 'reclassification amount',
                              'restated comparative page'],
        'known_failure_modes': ['segment notes may say 未经重列 while the primary '
                                'statements are restated',
                                'a term match alone is not an explanation'],
    },
    {
        'title': 'Cash conversion divergence: reconcile the indirect method first',
        'applicable_scenarios': ['cash_conversion'],
        'trigger_conditions': ['operating cash flow growth diverges from revenue growth'],
        'recommended_tools': ['reconcile_cash_flow', 'get_financial_series',
                              'retrieve_evidence'],
        'investigation_steps': [
            'reconcile_cash_flow to decompose the movement into statement lines',
            'get_financial_series for receivables and inventory',
            'retrieve_evidence for the management explanation of the movement',
        ],
        'expected_evidence': ['cash-flow statement supplement', 'working-capital notes'],
        'known_failure_modes': ['driver decomposition is not a business cause',
                                'payables movement is not available as a structured field'],
    },
)


def seed_procedures(*, workspace_id: str = 'default', path=None) -> int:
    """Install the built-in procedures as CANDIDATE methods (never auto-approved)."""
    created = 0
    for item in CORE_PROCEDURES:
        procedure_id = 'P-' + hashlib.sha256(
            f"{workspace_id}|{item['title']}".encode()).hexdigest()[:12]
        now = store.utcnow()
        with store.conn(path) as db:
            cur = db.execute('''INSERT OR IGNORE INTO memory_procedures(
              procedure_id,workspace_id,title,applicable_scenarios,trigger_conditions,
              recommended_tools,investigation_steps,expected_evidence,known_failure_modes,
              validation_cases,review_status,successful_uses,unsuccessful_uses,
              created_at,updated_at,source_episode_ids,evidence_of_effectiveness)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
              (procedure_id, workspace_id, item['title'],
               _text(item['applicable_scenarios']), _text(item['trigger_conditions']),
               _text(item['recommended_tools']), _text(item['investigation_steps']),
               _text(item['expected_evidence']), _text(item['known_failure_modes']),
               _text([]), 'CANDIDATE', 0, 0, now, now, _text([]), _text([])))
            created += cur.rowcount
    return created


def list_procedures(*, workspace_id: str = 'default', status: str | None = None,
                    limit: int = 100, path=None) -> list[dict]:
    sql = 'SELECT * FROM memory_procedures WHERE workspace_id=?'
    args: list[Any] = [workspace_id]
    if status:
        sql += ' AND review_status=?'
        args.append(status)
    sql += ' ORDER BY updated_at DESC LIMIT ?'
    args.append(min(max(int(limit), 1), 1000))
    with store.conn(path) as db:
        rows = [dict(r) for r in db.execute(sql, args)]
    for row in rows:
        for key in ('applicable_scenarios', 'trigger_conditions', 'recommended_tools',
                    'investigation_steps', 'expected_evidence', 'known_failure_modes',
                    'validation_cases', 'source_episode_ids', 'evidence_of_effectiveness'):
            row[key] = _loads(row.get(key), [])
    return rows


def approve_procedure(procedure_id: str, *, approved_by: str,
                      workspace_id: str = 'default', path=None) -> dict:
    if not approved_by or str(approved_by).strip().lower() in ('agent', 'llm', 'model'):
        raise ValueError('Human approver identity is required')
    with store.conn(path) as db:
        row = db.execute('SELECT review_status FROM memory_procedures WHERE procedure_id=? '
                         'AND workspace_id=?', (procedure_id, workspace_id)).fetchone()
        if not row:
            raise ValueError('Unknown procedure')
        db.execute('''UPDATE memory_procedures SET review_status='APPROVED',
          approved_at=?,approved_by=?,updated_at=? WHERE procedure_id=?''',
          (store.utcnow(), approved_by, store.utcnow(), procedure_id))
    return {'procedure_id': procedure_id, 'review_status': 'APPROVED',
            'approved_by': approved_by}


def record_procedure_use(procedure_id: str, *, success: bool,
                         evidence: str = '', workspace_id: str = 'default',
                         path=None) -> None:
    """Count a use only when a deterministic outcome was observed."""
    column = 'successful_uses' if success else 'unsuccessful_uses'
    with store.conn(path) as db:
        db.execute(f'''UPDATE memory_procedures SET {column}={column}+1,
          last_used_at=?,updated_at=? WHERE procedure_id=? AND workspace_id=?''',
          (store.utcnow(), store.utcnow(), procedure_id, workspace_id))
        if evidence:
            row = db.execute('SELECT evidence_of_effectiveness FROM memory_procedures '
                             'WHERE procedure_id=?', (procedure_id,)).fetchone()
            items = _loads(row['evidence_of_effectiveness'], []) if row else []
            items.append({'at': store.utcnow(), 'outcome': 'success' if success else 'failure',
                          'evidence': str(evidence)[:300]})
            db.execute('UPDATE memory_procedures SET evidence_of_effectiveness=? '
                       'WHERE procedure_id=?', (_text(items[-20:]), procedure_id))


def procedures_for(scenarios: Iterable[str], *, workspace_id: str = 'default',
                   approved_only: bool = True, path=None) -> list[dict]:
    wanted = {str(s) for s in scenarios}
    rows = list_procedures(workspace_id=workspace_id,
                           status='APPROVED' if approved_only else None, path=path)
    matched = []
    for row in rows:
        if wanted & set(row.get('applicable_scenarios') or []):
            matched.append(row)
    matched.sort(key=lambda r: (-(r.get('successful_uses') or 0), r.get('title') or ''))
    return matched


# --------------------------------------------------------------------------- #
# Episodic Memory
# --------------------------------------------------------------------------- #

def record_episode(*, workspace_id: str, run_id: str, version: int, company: str,
                   year: int, as_of_date: str, initial_hypotheses: list,
                   actions: list, failed_tools: list, plan_changes: list,
                   effective_strategy: str, resolution: str,
                   missing_evidence: list, information_gain: list,
                   tool_calls: int, tokens: int, latency_ms: float | None,
                   scope_note: str = '', path=None) -> str:
    """Store a structured episode summary.  It is a CANDIDATE, never a fact."""
    episode_id = 'E-' + hashlib.sha256(
        f'{workspace_id}|{run_id}|{version}'.encode()).hexdigest()[:16]
    now = store.utcnow()
    with store.conn(path) as db:
        db.execute('''INSERT INTO memory_episodes(
          episode_id,workspace_id,run_id,version,company,year,as_of_date,
          initial_hypotheses,actions,failed_tools,plan_changes,effective_strategy,
          resolution,missing_evidence,information_gain,tool_calls,tokens,latency_ms,
          scope_note,review_status,created_at,updated_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
          ON CONFLICT(episode_id) DO UPDATE SET actions=excluded.actions,
            failed_tools=excluded.failed_tools,plan_changes=excluded.plan_changes,
            effective_strategy=excluded.effective_strategy,resolution=excluded.resolution,
            missing_evidence=excluded.missing_evidence,information_gain=excluded.information_gain,
            tool_calls=excluded.tool_calls,tokens=excluded.tokens,
            updated_at=excluded.updated_at''',
          (episode_id, workspace_id, run_id, int(version), company, int(year),
           as_of_date, _text(initial_hypotheses), _text(actions), _text(failed_tools),
           _text(plan_changes), effective_strategy, resolution, _text(missing_evidence),
           _text(information_gain), int(tool_calls), int(tokens), latency_ms,
           scope_note[:600], 'CANDIDATE', now, now))
    return episode_id


def list_episodes(*, workspace_id: str = 'default', company: str | None = None,
                  status: str | None = None, limit: int = 100, path=None) -> list[dict]:
    sql = 'SELECT * FROM memory_episodes WHERE workspace_id=?'
    args: list[Any] = [workspace_id]
    if company:
        sql += ' AND company=?'
        args.append(company)
    if status:
        sql += ' AND review_status=?'
        args.append(status)
    sql += ' ORDER BY created_at DESC LIMIT ?'
    args.append(min(max(int(limit), 1), 1000))
    with store.conn(path) as db:
        rows = [dict(r) for r in db.execute(sql, args)]
    for row in rows:
        for key in ('initial_hypotheses', 'actions', 'failed_tools', 'plan_changes',
                    'missing_evidence', 'information_gain'):
            row[key] = _loads(row.get(key), [])
    return rows


def review_episode(episode_id: str, *, decision: str, reviewed_by: str,
                   workspace_id: str = 'default', path=None) -> dict:
    if decision not in ('APPROVED', 'REJECTED'):
        raise ValueError('decision must be APPROVED or REJECTED')
    if not reviewed_by or str(reviewed_by).strip().lower() in ('agent', 'llm', 'model'):
        raise ValueError('Human reviewer identity is required')
    with store.conn(path) as db:
        cur = db.execute('''UPDATE memory_episodes SET review_status=?,updated_at=?
          WHERE episode_id=? AND workspace_id=?''',
          (decision, store.utcnow(), episode_id, workspace_id))
        if not cur.rowcount:
            raise ValueError('Unknown episode')
    return {'episode_id': episode_id, 'review_status': decision}


def promote_episode_to_procedure(episode_id: str, *, approved_by: str,
                                 workspace_id: str = 'default', path=None) -> dict:
    """Turn a *reviewed* episode into a candidate procedure.

    The new procedure still starts as ``CANDIDATE``: an episode is evidence that a
    strategy was used, not proof that it generalises.
    """
    episodes = [e for e in list_episodes(workspace_id=workspace_id, path=path)
                if e['episode_id'] == episode_id]
    if not episodes:
        raise ValueError('Unknown episode')
    episode = episodes[0]
    if episode['review_status'] != 'APPROVED':
        raise ValueError('Episode must be human-approved before promotion')
    title = f"Learned from {episode['company']} {episode['year']}: " \
            f"{str(episode.get('effective_strategy') or 'investigation strategy')[:90]}"
    procedure_id = 'P-' + hashlib.sha256(
        f'{workspace_id}|{title}|{episode_id}'.encode()).hexdigest()[:12]
    now = store.utcnow()
    scenarios = ['cross_report_difference']
    if 'cash' in json.dumps(episode.get('initial_hypotheses') or []).lower():
        scenarios.append('cash_conversion')
    with store.conn(path) as db:
        db.execute('''INSERT OR IGNORE INTO memory_procedures(
          procedure_id,workspace_id,title,applicable_scenarios,trigger_conditions,
          recommended_tools,investigation_steps,expected_evidence,known_failure_modes,
          validation_cases,review_status,successful_uses,unsuccessful_uses,
          created_at,updated_at,source_episode_ids,evidence_of_effectiveness)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
          (procedure_id, workspace_id, title, _text(scenarios),
           _text([f"episode {episode_id}"]),
           _text([a.get('tool') for a in episode.get('actions') or [] if a.get('tool')][:6]),
           _text(episode.get('actions') or []), _text(episode.get('missing_evidence') or []),
           _text([f.get('tool') for f in episode.get('failed_tools') or []]),
           _text([episode_id]), 'CANDIDATE', 0, 0, now, now,
           _text([episode_id]), _text([{'at': now, 'outcome': 'episode',
                                        'evidence': episode.get('resolution') or ''}])))
    return {'procedure_id': procedure_id, 'review_status': 'CANDIDATE',
            'source_episode_ids': [episode_id]}


# --------------------------------------------------------------------------- #
# Relations and reuse trace
# --------------------------------------------------------------------------- #

def add_relation(*, workspace_id: str, from_type: str, from_id: str, relation: str,
                 to_type: str, to_id: str, established_by: str, path=None) -> None:
    """Create a knowledge relation, refusing to reference another workspace's fact."""
    with store.conn(path) as db:
        for node_type, node_id in ((from_type, from_id), (to_type, to_id)):
            if node_type == 'fact':
                owned = db.execute('SELECT 1 FROM memory_facts '
                                   'WHERE fact_id=? AND workspace_id=?',
                                   (node_id, workspace_id)).fetchone()
                if not owned:
                    raise ValueError('Relation references a fact outside this workspace')
        db.execute('''INSERT OR IGNORE INTO knowledge_relations(
          relation_id,workspace_id,from_type,from_id,relation,to_type,to_id,
          established_by,created_at) VALUES(?,?,?,?,?,?,?,?,?)''',
          (uuid.uuid4().hex, workspace_id, from_type, from_id, relation, to_type,
           to_id, established_by, store.utcnow()))


def relations_for(*, workspace_id: str = 'default', node_id: str | None = None,
                  limit: int = 200, path=None) -> list[dict]:
    sql = 'SELECT * FROM knowledge_relations WHERE workspace_id=?'
    args: list[Any] = [workspace_id]
    if node_id:
        sql += ' AND (from_id=? OR to_id=?)'
        args.extend([node_id, node_id])
    sql += ' ORDER BY created_at DESC LIMIT ?'
    args.append(min(max(int(limit), 1), 2000))
    with store.conn(path) as db:
        return [dict(r) for r in db.execute(sql, args)]


def log_reuse(*, workspace_id: str, run_id: str | None, query: str, memory_type: str,
              retrieved_ids: list[str], selection_reason: str,
              applied_strategy: str = '', reused_fact_ids: list[str] | None = None,
              llm_used: bool = False, eligibility: str = '',
              new_evidence: list[str] | None = None,
              resolved_changes: list[str] | None = None,
              tool_calls_saved: int = 0, path=None) -> str:
    trace_id = uuid.uuid4().hex
    with store.conn(path) as db:
        db.execute('''INSERT INTO knowledge_reuse_trace(
          trace_id,workspace_id,run_id,query,memory_type,retrieved_ids,
          selection_reason,applied_strategy,reused_fact_ids,llm_used,eligibility,
          new_evidence,resolved_changes,tool_calls_saved,created_at)
          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
          (trace_id, workspace_id, run_id, str(query)[:400], memory_type,
           _text(retrieved_ids), str(selection_reason)[:800], str(applied_strategy)[:400],
           _text(reused_fact_ids or []), 1 if llm_used else 0, str(eligibility)[:800],
           _text(new_evidence or []), _text(resolved_changes or []),
           int(tool_calls_saved), store.utcnow()))
    return trace_id


def reuse_trace(*, workspace_id: str = 'default', run_id: str | None = None,
                limit: int = 100, path=None) -> list[dict]:
    sql = "SELECT * FROM knowledge_reuse_trace WHERE workspace_id=? AND memory_type<>'AUDIT'"
    args: list[Any] = [workspace_id]
    if run_id:
        sql += ' AND run_id=?'
        args.append(run_id)
    sql += ' ORDER BY created_at DESC LIMIT ?'
    args.append(min(max(int(limit), 1), 1000))
    with store.conn(path) as db:
        rows = [dict(r) for r in db.execute(sql, args)]
    for row in rows:
        for key in ('retrieved_ids', 'reused_fact_ids', 'new_evidence', 'resolved_changes'):
            row[key] = _loads(row.get(key), [])
        row['llm_used'] = bool(row.get('llm_used'))
    return rows
