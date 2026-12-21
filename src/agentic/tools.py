"""Strict tool allowlist. User/model cannot override server-locked company or as_of_date.

Every call is executed inside the investigation boundary:

* the model supplies only the arguments that the JSON schema declares;
* company, reporting year, cutoff and workspace come from the frozen
  :class:`Context`, never from model output;
* an ordinary call is timed, checked against the tool cache, optionally
  authorised by Gate 1, and recorded as a durable trace row;
* the result object is returned to the caller unchanged so downstream
  deterministic code keeps working on the same shapes.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import cache, company_report, finance, reconciliation, store


@dataclass(frozen=True)
class Context:
    run_id: str
    version: int
    round_no: int
    company: str
    year: int
    as_of_date: str
    actor: str = 'Investigator'
    workspace_id: str = 'default'
    #: When True, Gate 1 must authorise each call before execution.
    authorize: bool = False
    #: Hard cap on executed calls per registry instance.
    tool_budget: int = 30
    cancel_probe: object = field(default=None, compare=False)
    #: Verified review-session corrections used by the reviewed-basis model tools.
    overrides: dict | None = field(default=None, compare=False)


SPECS = [
    {'type': 'function', 'function': {'name': 'get_company_profile', 'description': 'Return multi-year consolidated financial overview, profitability, cash conversion, peer comparisons and a reviewed-basis fundamental summary with original source IDs.',
                                     'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'get_fundamental_analysis', 'description': 'Return the deterministic reviewed-basis fundamental analysis: profitability, DuPont, liquidity, solvency, operating efficiency, cash-flow quality, growth, shareholder returns, ROIC/WACC and market valuation with formulas, source fields and status. Uses verified review-session corrections when available.',
                                     'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'audit_financial_statements', 'description': 'Screen all seven fields for disclosure version conflicts, extraction source mismatches, missing data and unavailable formal reconciliation inputs. These are review candidates, never confirmed accounting errors.',
                                     'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'search_filings', 'description': 'List primary disclosures visible at the investigation cutoff. Never search later publications.',
                                     'parameters': {'type': 'object', 'properties': {'report_year': {'type': 'integer'}, 'kind': {'type': 'string', 'enum': ['annual', 'correction']}}, 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'get_financial_series', 'description': 'Get independently source-linked values for a metric, including report year and financial year.',
                                     'parameters': {'type': 'object', 'properties': {'metric': {'type': 'string', 'enum': finance.METRICS}}, 'required': ['metric'], 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'retrieve_evidence', 'description': 'Search PDF text by query. Return document ID, original page number and snippets. A retrieved text match does not automatically prove a claim.',
                                     'parameters': {'type': 'object', 'properties': {'query': {'type': 'string'}, 'metric': {'type': 'string', 'enum': finance.METRICS}, 'report_year': {'type': 'integer'}, 'top_k': {'type': 'integer', 'minimum': 1, 'maximum': 8}}, 'required': ['query'], 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'calculate_financial_rules', 'description': 'Deterministic re-calculation of financial anomaly rules using source-linked facts, not language model calculations.',
                                     'parameters': {'type': 'object', 'properties': {'threshold': {'type': 'number', 'minimum': 0, 'maximum': 1}}, 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'compare_disclosures', 'description': 'Compare original and subsequent reports for a same financial metric and financial year; identify restatement candidates.',
                                     'parameters': {'type': 'object', 'properties': {'metric': {'type': 'string', 'enum': finance.METRICS}, 'financial_year': {'type': 'integer'}}, 'required': ['metric', 'financial_year'], 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'investigate_restatement', 'description': 'Investigate one cross-report difference: locate restatement or reclassification language in the later filing, match the disclosed adjustment amount to the observed difference and reconcile it arithmetically. Returns EXPLAINED_DIFFERENCE, UNRESOLVED_DISCLOSURE_CONFLICT or INSUFFICIENT.',
                                     'parameters': {'type': 'object', 'properties': {'metric': {'type': 'string', 'enum': finance.METRICS}, 'financial_year': {'type': 'integer'}}, 'required': ['metric', 'financial_year'], 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'reconcile_cash_flow', 'description': 'Parse the indirect-method cash-flow reconciliation from the filing notes, verify that the line items sum to reported operating cash flow, and decompose the year-on-year change into named statement drivers.',
                                     'parameters': {'type': 'object', 'properties': {}, 'additionalProperties': False}}},
    {'type': 'function', 'function': {'name': 'get_evidence_registry', 'description': 'Return the financial evidence registry for this run: each number with its filing hash, PDF page, unit, scope and verification status.',
                                     'parameters': {'type': 'object', 'properties': {'metric': {'type': 'string', 'enum': finance.METRICS}}, 'additionalProperties': False}}},
]
NAMES = {s['function']['name'] for s in SPECS}


def _source_ids(value, acc=None) -> list[str]:
    """Collect every source_id in a nested tool result, for the audit trail."""
    if acc is None:
        acc = []
    if isinstance(value, dict):
        for key, item in value.items():
            if key == 'source_id' and isinstance(item, str) and item not in acc:
                acc.append(item)
            else:
                _source_ids(item, acc)
    elif isinstance(value, list):
        for item in value:
            _source_ids(item, acc)
    return acc


class ToolRegistry:
    def __init__(self, ctx: Context, db_path=None, trace=True, use_cache=True):
        self.ctx = ctx
        self.path = db_path or store.DATA_DB
        self.trace = trace
        self.use_cache = use_cache
        self.count = 0
        self.cache_hits = 0
        self.gate_rejections = 0
        self.executions: list[dict] = []
        self._signature: str | None = None

    # -- helpers ---------------------------------------------------------- #
    def source_signature(self) -> str:
        if self._signature is None:
            from .evidence import source_fingerprint
            self._signature = source_fingerprint(self.ctx.company, self.ctx.as_of_date,
                                                 self.path)
        return self._signature

    def _trace(self, name, args, result=None, *, status='OK', duration_ms=None,
               cache_status='MISS', error=None, sources=None) -> None:
        if not self.trace:
            return
        store.log_tool(self.ctx.run_id, self.ctx.version, self.ctx.round_no,
                       self.ctx.actor, name, args,
                       result if result is not None else {'error': error},
                       duration_ms=duration_ms, cache_status=cache_status,
                       error=error, source_ids=sources or [])
        self.executions.append({
            'round': self.ctx.round_no,
            'actor': self.ctx.actor,
            'tool': name,
            'args': args,
            'status': status,
            'cache_status': cache_status,
            'duration_ms': duration_ms,
            'source_ids': sources or [],
            'error': error,
        })

    # -- main entry point ------------------------------------------------- #
    def call(self, name, args):
        if name not in NAMES:
            raise ValueError('Tool is not allowlisted')
        if not isinstance(args, dict):
            raise ValueError('Tool args must be JSON object')
        if self.count >= self.ctx.tool_budget:
            raise RuntimeError('Tool call budget exceeded')
        specs = next(i['function']['parameters'] for i in SPECS
                     if i['function']['name'] == name)
        extras = set(args) - set(specs['properties'])
        if extras:
            raise ValueError('Forbidden tool arguments: ' + ','.join(sorted(extras)))
        for req in specs.get('required', []):
            if req not in args:
                raise ValueError('Missing argument: ' + req)

        c = self.ctx
        p = self.path
        fp = None
        signature = None
        cached = None
        if self.use_cache:
            signature = self.source_signature()
            fp = cache.fingerprint(tool=name, args=args, company=c.company,
                                   year=c.year, as_of_date=c.as_of_date,
                                   workspace_id=c.workspace_id,
                                   source_signature=signature)
            cached = cache.get(fp, c.workspace_id, path=None)

        # Gate 1: deterministic authorisation BEFORE any evidence is read.
        if c.authorize:
            from .evidence import authorize_investigation
            outcome = authorize_investigation(
                run_id=c.run_id, version=c.version, workspace_id=c.workspace_id,
                company=c.company, year=c.year, as_of_date=c.as_of_date,
                tool=name, args=args, round_no=c.round_no, data_path=p,
                rounds_remaining=max(0, c.tool_budget - self.count),
                tool_calls_used=self.count, tool_call_budget=c.tool_budget,
                cancelled=bool(c.cancel_probe() if callable(c.cancel_probe) else False),
                previous_identical={'cache_status': 'HIT' if cached else 'MISS'})
            if outcome.decision in ('STOP', 'NEED_HUMAN'):
                self.gate_rejections += 1
                self._trace(name, args, status='BLOCKED', cache_status='BYPASS',
                            error='Gate 1: ' + outcome.decision,
                            sources=[])
                raise PermissionError(
                    'Investigation not authorised (' + outcome.decision + '): '
                    + '; '.join(outcome.reasons))

        if cached is not None:
            self.cache_hits += 1
            value = cached['payload']
            self.count += 1
            self._trace(name, args, value, cache_status='HIT', duration_ms=0.0,
                        sources=_source_ids(value))
            return value

        self.count += 1
        started = time.perf_counter()
        try:
            value = self._execute(name, args, c, p)
            elapsed = (time.perf_counter() - started) * 1000.0
            # All results are already PIT filtered at the database access boundary.
            self._trace(name, args, value, duration_ms=round(elapsed, 3),
                        sources=_source_ids(value))
            if fp:
                cache.put(fp, workspace_id=c.workspace_id, tool=name, args=args,
                          company=c.company, year=c.year, as_of_date=c.as_of_date,
                          source_signature=signature or '', payload=value)
            return value
        except Exception as exc:
            elapsed = (time.perf_counter() - started) * 1000.0
            self._trace(name, args, None, status='ERROR',
                        duration_ms=round(elapsed, 3), error=str(exc)[:400])
            raise

    # -- tool bodies ------------------------------------------------------ #
    def _execute(self, name, args, c, p):
        if name == 'get_company_profile':
            profile = company_report.build(c.company, c.year, c.as_of_date, p,
                                           overrides=c.overrides)
            result = {k: profile[k] for k in ('company', 'year', 'as_of_date', 'periods',
                                              'peer_benchmark', 'executive_summary',
                                              'missing_data', 'fundamental_basis')}
            analysis = profile.get('fundamental_analysis') or {}
            result['fundamental_analysis_status'] = analysis.get('status')
            result['fundamental_summary'] = (
                company_report._fundamental_headline(analysis)
                if analysis.get('status') == 'OK' else analysis.get('reason'))
            return result
        if name == 'get_fundamental_analysis':
            profile = company_report.build(c.company, c.year, c.as_of_date, p,
                                           overrides=c.overrides)
            return profile.get('fundamental_analysis') or {
                'status': 'NOT_AVAILABLE', 'reason': 'Fundamental analysis unavailable'}
        if name == 'audit_financial_statements':
            return company_report.build(c.company, c.year, c.as_of_date, p,
                                         overrides=c.overrides,
                                         include_fundamentals=False)['audit']
        if name == 'search_filings':
            y = args.get('report_year')
            kind = args.get('kind')
            if y is not None and (type(y) is not int or not 2020 <= y <= 2030):
                raise ValueError('Invalid report_year')
            if kind is not None and kind not in ('annual', 'correction'):
                raise ValueError('Invalid kind')
            return finance.visible_filings(c.company, c.as_of_date, y, kind, p)
        if name == 'get_financial_series':
            return finance.fact_series(c.company, args['metric'], c.as_of_date, p)[:50]
        if name == 'retrieve_evidence':
            q = args['query']
            if not isinstance(q, str) or not 2 <= len(q) <= 150:
                raise ValueError('Invalid query length')
            k = args.get('top_k', 4)
            if type(k) is not int or not 1 <= k <= 8:
                raise ValueError('Invalid top_k')
            return finance.retrieve(c.company, q, c.as_of_date,
                                    args.get('report_year'), args.get('metric'), k, p)
        if name == 'calculate_financial_rules':
            return finance.screen(c.company, c.year, c.as_of_date,
                                  args.get('threshold', .2), p)
        if name == 'compare_disclosures':
            y = args['financial_year']
            if type(y) is not int or not 1900 <= y <= 2100:
                raise ValueError('Invalid financial_year')
            return finance.compare_versions(c.company, args['metric'], y, c.as_of_date, p)
        if name == 'investigate_restatement':
            y = args['financial_year']
            if type(y) is not int or not 1900 <= y <= 2100:
                raise ValueError('Invalid financial_year')
            return reconciliation.investigate_restatement(
                c.company, args['metric'], y, c.as_of_date, p)
        if name == 'reconcile_cash_flow':
            return reconciliation.cashflow_reconciliation(c.company, c.year, c.as_of_date, p)
        if name == 'get_evidence_registry':
            from . import evidence
            rows = evidence.list_evidence(c.run_id, c.version)
            metric = args.get('metric')
            if metric:
                rows = [r for r in rows if r['metric'] == metric]
            return {'statistics': evidence.evidence_statistics(c.run_id, c.version),
                    'evidence': rows[:60]}
        raise RuntimeError('Tool unreachable')
