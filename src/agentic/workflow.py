"""Evidence-governed three-agent investigation.

Planner -> Investigator -> Independent Verifier -> Reflection -> Replanning

The executor below is a caller-bounded finite-state machine.  Each round is a
complete, auditable cycle:

1. **Plan** -- :class:`planner.AdaptivePlanner` reads the *evidence state* of the
   previous round (hypotheses, linked evidence, failed searches, tool history) and
   schedules the next executable actions.  The plan changes when evidence changes.
2. **Investigate** -- the Investigator executes the scheduled actions through
   :class:`tools.ToolRegistry`, which enforces Gate 1, the tool allow-list, the
   source-fingerprint cache and a durable per-call trace.
3. **Verify** -- the Verifier ignores the Investigator narrative, reopens the
   read-only source database, recalculates in Python, searches contrary evidence
   with its own private tool trace, and authorises promotion through Gate 2.
4. **Reflect** -- :class:`reflection.InformationGainEngine` accounts for what the
   round actually produced and decides whether continuing can add evidence.

State is per-run: no mutable module-level investigation state is shared between
concurrent runs, and every durable write is run/version scoped.

The previous optional LangGraph checkpointer was removed from the execution path;
the Evidence Registry, hypotheses, gate decisions and information-gain records now
provide the durable, resumable audit trail directly in SQLite.  See
``docs/UPGRADE_NOTES.md``.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import date

from . import (cache, company_report, evidence, finance, hint_rag, knowledge,
               memory, planner, reconciliation, retrieval, store, verifier)
from .data_scope import workspace_data_db
from .model import DeepSeek
from .reflection import InformationGainEngine, empty_snapshot, snapshot
from .schemas import Hypothesis
from .tools import Context, ToolRegistry


class InvestigationCancelled(RuntimeError):
    """Cooperative cancellation after the current graph node."""


def _claim_id(rule, company, year):
    return hashlib.sha256(f'{company}:{year}:{rule}'.encode()).hexdigest()[:16]


def _candidates(summary, path):
    candidates = []
    for rule in summary['rules']:
        if rule['status'] == 'REVIEW_REQUIRED':
            candidates.append({'claim_id': _claim_id(rule['rule'], summary['company'], summary['year']),
                               'rule': rule['rule'], 'title': rule['label'], 'candidate_type': 'RULE_ALERT',
                               'triggered': True, 'inputs': rule['inputs'], 'formula': rule['formula'],
                               'difference': rule['gap'], 'threshold': rule['threshold']})
    # Enhance with disclosure consistency, but never call an unexplained difference a fraud finding.
    # Every fiscal year visible in the filings is scanned, not only the two most
    # recent ones: a prior year's comparative re-presented in a later annual report
    # is exactly the cross-report difference that needs investigating.
    visible_years = sorted({int(f['year']) for f in finance.visible_filings(
        summary['company'], summary['as_of_date'], path=path)})
    if int(summary['year']) not in visible_years and visible_years:
        visible_years = sorted(set(visible_years) | {int(summary['year'])})
    for metric in finance.METRICS:
        for fy in visible_years:
            comp = finance.compare_versions(summary['company'], metric, fy,
                                            summary['as_of_date'], path)
            if any(x['status'] == 'REVIEW_REQUIRED' for x in comp['comparisons']):
                candidates.append({'claim_id': _claim_id(f'disclosure:{metric}:{fy}', summary['company'], summary['year']),
                                   'rule': 'disclosure_consistency', 'title': f'{finance.LABELS[metric]} {fy} 跨披露版本数值差异',
                                   'candidate_type': 'VERSION_DIFFERENCE', 'triggered': True,
                                   'metric': metric, 'financial_year': fy,
                                   'comparison': comp, 'formula': 'new disclosure normalized value - old disclosure normalized value'})
    signature = evidence.source_fingerprint(summary['company'], summary['as_of_date'], path)
    for candidate in candidates[:12]:
        candidate['source_signature'] = signature
    return candidates[:12]


def _verify_claim(candidate, company, year, as_of, path, ctx=None):
    """Backwards-compatible wrapper around the independent verifier.

    ``ctx`` may be a :class:`tools.Context`; when omitted the claim is verified
    without persisting to a run (used by contract tests and by report rebuilds).
    """
    if ctx is None:
        return verifier.verify_candidate(
            candidate, company, year, as_of, path, run_id='', authorize=False)
    return verifier.verify_candidate(
        candidate, company, year, as_of, path,
        run_id=ctx.run_id, version=ctx.version, workspace_id=ctx.workspace_id,
        round_no=ctx.round_no, authorize=False)


def _memory_query(candidate: dict) -> str:
    """Natural-language question used to retrieve approved Fact Memory."""
    if candidate.get('candidate_type') == 'VERSION_DIFFERENCE':
        metric = candidate.get('metric') or ''
        label = finance.LABELS.get(metric, metric)
        return (f'{label} {candidate.get("financial_year")} '
                f'跨披露版本差异 restated comparative 经重列')
    rule = candidate.get('rule') or ''
    if rule == 'revenue_cashflow':
        return '营业收入 经营现金流 背离 operating cash flow 变动原因'
    if rule == 'receivables_revenue':
        return '应收账款 增长 快于 营业收入 receivables'
    if rule == 'inventory_revenue':
        return '存货 增长 快于 营业收入 inventory'
    return str(candidate.get('title') or rule)


def _approved_wiki_facts(trusted: dict, candidates: list[dict]) -> list[dict]:
    """Flatten trusted answers into the shape the Planner may reuse verbatim."""
    facts: list[dict] = []
    seen: set[str] = set()
    for candidate in candidates:
        entry = (trusted.get('candidates') or {}).get(candidate['claim_id']) or {}
        for fact in entry.get('facts') or []:
            fact_id = fact.get('fact_id')
            if fact_id and fact_id not in seen:
                seen.add(fact_id)
                facts.append({**fact,
                              'origin': 'Verified Wiki',
                              'trust_level': 'APPROVED',
                              'reuse_eligibility': entry.get('reuse_reason')})
        wiki_claim = entry.get('wiki_claim')
        if wiki_claim:
            facts.append({'wiki_id': wiki_claim.get('wiki_id'),
                          'claim_id': wiki_claim.get('claim_id'),
                          'origin': 'Verified Wiki', 'trust_level': 'APPROVED',
                          'verification_status': wiki_claim.get('verification_status'),
                          'approved_at': wiki_claim.get('approved_at'),
                          'source_run': wiki_claim.get('source_run'),
                          'reuse_eligibility': entry.get('reuse_reason')})
    return facts


def _hypothesis_status(claim: dict) -> str:
    status = claim.get('verification_status')
    if status == 'EXPLAINED_DIFFERENCE':
        return 'EXPLAINED'
    if status == 'UNRESOLVED_DISCLOSURE_CONFLICT':
        return 'UNRESOLVED_DISCLOSURE_CONFLICT'
    if status == 'CONTRADICTED':
        return 'CONTRADICTED'
    if status == 'NOT_TESTABLE':
        return 'NOT_TESTABLE'
    if status == 'SUPPORTED':
        return 'SUPPORTED'
    return 'INSUFFICIENT'


def _graph_from(claims, hypotheses) -> dict:
    nodes, edges, seen = [], [], set()

    def node(item):
        if item['id'] not in seen:
            nodes.append(item)
            seen.add(item['id'])

    for claim in claims:
        cid = 'claim:' + claim['claim_id']
        calc = 'calculation:' + claim['claim_id']
        unresolved = 'unresolved:' + claim['claim_id']
        node({'id': cid, 'type': 'claim', 'label': claim['title'],
              'status': claim['verification_status']})
        node({'id': calc, 'type': 'calculation',
              'label': claim['calculation'].get('formula', '')})
        node({'id': unresolved, 'type': 'unresolved',
              'label': 'Causal explanation is unverified'
              if claim.get('causal_status') in (None, 'INSUFFICIENT') else
              claim.get('causal_status')})
        edges.extend([{'from': cid, 'to': calc, 'relation': 'RECALCULATED_BY'},
                      {'from': cid, 'to': unresolved, 'relation': 'REQUIRES_EVIDENCE'}])
        hypothesis_id = claim.get('hypothesis_id')
        if hypothesis_id:
            node({'id': 'hypothesis:' + hypothesis_id, 'type': 'hypothesis',
                  'label': hypothesis_id})
            edges.append({'from': cid, 'to': 'hypothesis:' + hypothesis_id,
                          'relation': 'TESTS_HYPOTHESIS'})
        for item in claim.get('supporting_evidence', []):
            eid = 'source:' + str(item['source_id'])
            node({'id': eid, 'type': 'source',
                  'label': f"PDF p.{item['page']} · {item['published_at']}",
                  'source_id': item['source_id'], 'page': item['page'],
                  'published_at': item['published_at']})
            edges.append({'from': cid, 'to': eid,
                          'relation': 'SUPPORTED_BY_PRIMARY_SOURCE'})
    for hypothesis_id, item in (hypotheses or {}).items():
        node({'id': 'hypothesis:' + hypothesis_id, 'type': 'hypothesis',
              'label': item.get('kind', 'HYPOTHESIS'),
              'status': item.get('status')})
    return {'nodes': nodes, 'edges': edges}


class Investigation:
    def __init__(self, db_path=None):
        self.path = db_path or store.DATA_DB
        self.explicit_data_path = db_path is not None
        store.init()

    # ------------------------------------------------------------------ #
    def run(self, company, year, as_of_date, mode='offline', max_rounds=5,
            run_id=None, version=None, challenge='', workspace_id='default',
            reuse_wiki=True, adaptive_stop=False, patience=2, tool_budget=30,
            rag_hint_limit=5, rag_enabled=True, overrides=None):
        date.fromisoformat(as_of_date)
        data_path = self.path if self.explicit_data_path else workspace_data_db(workspace_id)
        company = finance.normalize_company(company)
        if not 1900 <= int(year) <= 2100:
            raise ValueError('Reporting year is outside the supported range')
        if isinstance(max_rounds, bool) or int(max_rounds) < 1:
            raise ValueError('Reflection cycles must be a positive integer')
        max_rounds = int(max_rounds)
        if mode not in ('offline', 'deepseek'):
            raise ValueError('mode must be offline or deepseek')

        llm = None  # Initialise only when the Wiki cache did not resolve everything.
        if run_id is None:
            run_id = store.create_run(company, year, as_of_date, mode, max_rounds,
                                      workspace_id=workspace_id)
            version = 1
        else:
            original = store.load_run(run_id)
            if not original or (original['company'], original['year'],
                                original['as_of_date'],
                                original['workspace_id']) != (company, year, as_of_date,
                                                              workspace_id):
                raise ValueError('Run mismatch')
            version = version or original['last_version'] + 1

        summary = finance.screen(company, year, as_of_date, path=data_path)
        full_analysis = company_report.build(company, int(year), as_of_date, path=data_path,
                                             overrides=overrides)
        candidates = _candidates(summary, data_path)

        # Cache signatures bind claims to all actually visible primary source versions.
        for candidate in candidates:
            candidate['wiki_signature'] = store.wiki_signature(
                candidate, company, year, as_of_date, data_path)
        source_signature = evidence.source_fingerprint(company, as_of_date, data_path)
        # A new filing/correction changes the fingerprint; approved memory bound to
        # an older snapshot is suspended (kept for audit, no longer reusable).
        if reuse_wiki and not challenge:
            store.suspend_stale_wiki(company, workspace_id, source_signature)
        methods = {c['rule']: store.memories(c['rule'], as_of_date, workspace_id=workspace_id)
                   for c in candidates}
        # ================= STEP 1: Verified Wiki (trusted) ================= #
        # One facade over the legacy claim cache and approved Fact Memory.  Only
        # human-approved rows can appear here; nothing is inferred from the model.
        all_candidates = candidates
        trusted = knowledge.search_trusted_knowledge(
            workspace_id=workspace_id, company=company, year=int(year),
            as_of_date=as_of_date, candidates=all_candidates,
            data_path=data_path, reuse_wiki=reuse_wiki, challenge=challenge)
        cached = {}
        for claim_id in trusted['fully_covered_claim_ids']:
            entry = trusted['candidates'][claim_id]
            wiki_claim = entry.get('wiki_claim') or {}
            item = dict(wiki_claim.get('snapshot') or {})
            if not item:
                continue
            item['reused_from_wiki'] = {
                'wiki_id': wiki_claim.get('wiki_id'),
                'source_run': wiki_claim.get('source_run'),
                'approved_at': wiki_claim.get('approved_at'),
                'signature': wiki_claim.get('signature'),
                'reason': entry.get('reuse_reason')}
            item['verified_in_wiki'] = True
            item['provenance_label'] = knowledge.TRUSTED_LABEL
            item['reuse_eligibility'] = entry.get('reuse_reason')
            item['reused_fact_ids'] = list(entry.get('fact_ids') or [])
            cached[claim_id] = item
        pending = [c for c in all_candidates if c['claim_id'] not in cached]
        candidates = pending
        if (candidates or not all_candidates) and mode == 'deepseek':
            llm = DeepSeek()

        # ================= STEP 2: Historical RAG (untrusted) ============== #
        # Runs on EVERY investigation, including a full Wiki hit.  A hit may skip
        # redundant re-verification, but it must never skip knowledge retrieval.
        rag_scenarios = retrieval.scenarios_for_candidates(all_candidates)
        try:
            rag_context = hint_rag.retrieve_hints(
                workspace_id=workspace_id, company=company,
                investigation_type=(rag_scenarios[0] if rag_scenarios else None),
                as_of_date=as_of_date, top_k=rag_hint_limit, path=None)
        except Exception as exc:  # pragma: no cover - defensive
            rag_context = {'hints': [], 'warnings': [], 'counts': {
                'positive': 0, 'negative': 0, 'scanned': 0},
                'error': str(exc)[:200], 'trust_level': 'UNVERIFIED'}
        if not rag_enabled:
            # Evaluation ablation only: production defaults to enabled.
            rag_context = {'hints': [], 'warnings': [], 'disabled': True,
                           'counts': {'positive': 0, 'negative': 0, 'scanned': 0},
                           'trust_level': 'UNVERIFIED',
                           'origin': 'Historical Investigation RAG'}
        rag_hints = rag_context.get('hints') or []
        rag_warnings = rag_context.get('warnings') or []

        result = {
            'run_id': run_id, 'version': version, 'company': company,
            'company_name': finance.company_name(company), 'year': year,
            'as_of_date': as_of_date, 'mode': mode, 'status': 'RUNNING',
            'challenge': challenge, 'screening': summary,
            'company_analysis': full_analysis,
            'investigation_objectives': [
                'Whole-company financial analysis',
                'Independent source reconciliation',
                'Potential reporting error and extraction-quality detection'],
            'candidates': candidates, 'claims': [], 'reflection_rounds': [],
            'metadata': {
                'llm_enabled': bool(llm), 'max_reflection_rounds': max_rounds,
                'adaptive_stop': bool(adaptive_stop),
                'verified_method_memories': sum(map(len, methods.values())),
                'raw_pdf_values_manually_audited': False,
                'safety': 'No trading/fraud recommendation',
                'wiki_reused_claim_count': len(cached),
                'wiki_reused_claim_ids': list(cached),
                'tool_budget_per_round': int(tool_budget),
                'source_signature': source_signature,
            },
        }

        # ---- Fact Memory view of the same trusted result (no second query) -- #
        fact_memory: dict[str, dict] = {}
        knowledge_conflicts: list[dict] = []
        for candidate in all_candidates:
            entry = trusted['candidates'].get(candidate['claim_id'], {})
            candidates_by_id = entry.get('facts') or []
            ids = list(entry.get('fact_ids') or [])
            candidate['approved_fact_ids'] = ids
            candidate['fact_memory'] = {
                'reusable': ids,
                'relevant': [f['fact_id'] for f in candidates_by_id],
                'semantic': 'NOT_REQUIRED',
                'coverage': entry.get('coverage'),
            }
            fact_memory[candidate['claim_id']] = {
                'reusable': ids,
                'eligible_candidates': [{'fact': f,
                                         'eligible': True,
                                         'eligibility': 'approved + relevant + '
                                                        'source current + PIT eligible'}
                                        for f in candidates_by_id],
                'semantic': {'verdict': 'NOT_REQUIRED', 'llm_used': False},
                'coverage': entry.get('coverage'),
            }
            # Conflict detection runs AFTER verification, where each evidence item
            # carries its adjudicated accounting basis.  Comparing across bases would
            # wrongly flag a lawful restatement as a conflict with the original.
        result['trusted_knowledge'] = trusted
        result['rag_context'] = rag_context
        result['rag_hints'] = rag_hints
        result['rag_warnings'] = rag_warnings
        result['metadata'].update({
            'wiki_full_coverage_claim_ids': trusted['fully_covered_claim_ids'],
            'wiki_partial_coverage_claim_ids': trusted['partially_covered_claim_ids'],
            'rag_hints_retrieved': len(rag_hints),
            'rag_warnings_retrieved': len(rag_warnings),
            'rag_trust_level': 'UNVERIFIED',
            'knowledge_retrieval_order': ['VERIFIED_WIKI', 'HISTORICAL_RAG'],
        })

        # ---- Full Wiki hit: skip redundant re-verification, never the report -- #
        if not candidates and all_candidates and cached:
            result['claims'] = [cached[c['claim_id']] for c in all_candidates
                                if c['claim_id'] in cached]
            for claim in result['claims']:
                claim['provenance_label'] = knowledge.TRUSTED_LABEL
            result['status'] = 'PENDING_HUMAN_REVIEW'
            result['summary'] = (
                'Matching human-approved findings were loaded from the Verified Wiki; '
                'the source fingerprint is unchanged. Historical RAG was still '
                'consulted for investigation context.')
            result['metadata'].update({
                'rounds_completed': 0,
                'graph_backend': 'wiki_verified_cache',
                'api_tokens': 0, 'api_requests': 0,
                'api_tokens_status': 'NOT_APPLICABLE',
                'early_stop_reason': 'Full coverage from the Verified Wiki; '
                                     'RAG retrieval still executed'})
            result['final_report_markdown'] = company_report.markdown(
                full_analysis, result['claims'],
                {'status': result['status'],
                 'reflection_rounds': [],
                 'evidence_registry': {'statistics': {}, 'evidence': []},
                 'rag_hints': rag_hints, 'rag_warnings': rag_warnings,
                 'trusted_knowledge': trusted})
            store.save_report(run_id, version, result)
            try:
                hint_rag.ingest_from_investigation(
                    workspace_id=workspace_id, result=result)
            except Exception:
                pass
            # Return the exact JSON-normalised report that was stored: the review
            # API, exports and the return value must be the same durable version.
            saved = store.get_report(run_id, version)
            return saved if saved is not None else result

        # ---- investigation state (run-scoped, never module-level) ---------- #
        engine = InformationGainEngine(max_rounds=max_rounds,
                                       adaptive_stop=adaptive_stop,
                                       patience=patience)
        # Knowledge-driven planning: approved procedures may reorder the plan and
        # approved episodes may inform it. Neither can assert a financial fact.
        memory_note = ''
        try:
            memory.seed_procedures(workspace_id=workspace_id)
            procedure_context = retrieval.procedures_for_investigation(
                workspace_id=workspace_id, candidates=candidates)
            approved_episodes = retrieval.episodes_for_investigation(
                workspace_id=workspace_id, company=company)
            memory.log_reuse(
                workspace_id=workspace_id, run_id=run_id,
                query=f'procedures for {",".join(procedure_context["scenarios"])}',
                memory_type='PROCEDURE',
                retrieved_ids=[p['procedure_id'] for p in procedure_context['procedures']],
                selection_reason='approved procedures matching the candidate scenarios',
                applied_strategy=','.join(procedure_context['recommended_tool_order']),
                path=None)
        except Exception as exc:
            procedure_context = {'scenarios': [], 'procedures': [],
                                 'recommended_tool_order': []}
            approved_episodes = []
            memory_note = f'memory unavailable: {exc}'
        else:
            memory_note = ''
        adaptive = planner.AdaptivePlanner(
            run_id=run_id, version=version, company=company, year=int(year),
            as_of_date=as_of_date, candidates=candidates,
            company_analysis=full_analysis, llm=llm,
            procedures=procedure_context['procedures'],
            episodes=approved_episodes,
            fact_memory={c.get('hypothesis_id'): c.get('approved_fact_ids') or []
                         for c in candidates},
            approved_wiki_facts=_approved_wiki_facts(trusted, all_candidates),
            unverified_rag_hints=rag_hints)
        hypotheses: dict[str, Hypothesis] = {h.hypothesis_id: h
                                             for h in adaptive.seed_hypotheses()}
        for hypothesis in hypotheses.values():
            evidence.save_hypothesis(run_id, version, hypothesis, 0)

        completed_calls: set[tuple[str, str, str]] = set()
        failed_calls: set[tuple[str, str, str]] = set()
        failed_searches: list[dict] = []
        tool_history: list[dict] = []
        all_rounds: list[dict] = []
        plans: list[dict] = []
        latest_claims: dict[str, dict] = {}
        previous = empty_snapshot()
        cancelled = False
        early_stop_reason = ''
        rounds_run = 0
        source_signature = evidence.source_fingerprint(company, as_of_date, data_path)

        for round_no in range(1, max_rounds + 1):
            if store.progress(run_id, round_no):
                cancelled = True
                early_stop_reason = 'Cancelled by analyst'
                break

            # ---------------- 1. PLAN ------------------------------------- #
            evidence_by_hypothesis: dict[str, list[str]] = {}
            for row in evidence.list_evidence(run_id, version):
                for hid in row.get('linked_hypotheses', []):
                    evidence_by_hypothesis.setdefault(hid, []).append(row['evidence_id'])
            claim_status = {c['claim_id']: latest_claims[c['claim_id']]['verification_status']
                            for c in candidates if c['claim_id'] in latest_claims}
            plan = adaptive.plan(
                round_no, hypotheses=hypotheses, completed_calls=completed_calls,
                evidence_by_hypothesis=evidence_by_hypothesis,
                failed_searches=failed_searches, claim_status=claim_status,
                tool_history=tool_history,
                new_information=previous.get('evidence_ids', [])[-5:])
            plans.append(plan.model_dump())

            # ---------------- 2. INVESTIGATE ------------------------------ #
            registry = ToolRegistry(
                Context(run_id, version, round_no, company, int(year), as_of_date,
                        'Investigator', workspace_id=workspace_id,
                        authorize=True, tool_budget=int(tool_budget),
                        overrides=overrides),
                data_path)
            used: list[dict] = []
            notes: list[str] = []
            if round_no == 1:
                # Mandatory reproducible analyses, independent of model choices.
                for required_tool in ('get_company_profile', 'audit_financial_statements'):
                    try:
                        registry.call(required_tool, {})
                        used.append({'name': required_tool, 'args': {}, 'status': 'OK',
                                     'mandatory': True})
                    except Exception as exc:
                        used.append({'name': required_tool, 'args': {}, 'status': 'ERROR',
                                     'error': str(exc)[:200], 'mandatory': True})
                        failed_searches.append({'tool': required_tool,
                                                'hypothesis_id': None,
                                                'error': str(exc)[:200],
                                                'round': round_no})
            for task in plan.tasks:
                for call in task.tool_calls:
                    name, args = call['tool'], call.get('args') or {}
                    key = (name, json.dumps(args, sort_keys=True, ensure_ascii=False),
                           source_signature)
                    # The same call against the same source version cannot add new
                    # evidence. A failed call is not retried unchanged either; the
                    # planner must propose an alternative query.
                    if key in completed_calls or key in failed_calls:
                        continue
                    try:
                        registry.call(name, args)
                        used.append({'name': name, 'args': args, 'status': 'OK',
                                     'task_id': task.task_id})
                        completed_calls.add(key)
                        tool_history.append({'round': round_no, 'tool': name,
                                             'args': args, 'status': 'OK'})
                    except Exception as exc:
                        failed_calls.add(key)
                        used.append({'name': name, 'args': args, 'status': 'ERROR',
                                     'error': str(exc)[:200], 'task_id': task.task_id})
                        failed_searches.append({'tool': name, 'args': args,
                                                'hypothesis_id': task.hypothesis_id,
                                                'error': str(exc)[:200],
                                                'round': round_no})
                        tool_history.append({'round': round_no, 'tool': name,
                                             'args': args, 'status': 'ERROR'})
            if llm and registry.count < int(tool_budget):
                try:
                    instruction = (
                        'You are a WHOLE-COMPANY financial INVESTIGATOR and possible '
                        'financial-reporting-error analyst. The deterministic plan has '
                        'already executed. You may call additional allow-listed tools to '
                        'gather supporting and disconfirming evidence. Never invent page '
                        'IDs or values; company/date are server-locked. Your role is '
                        'gathering, NOT final verification.')
                    prompt = json.dumps({
                        'company': company, 'year': year, 'as_of_date': as_of_date,
                        'round': round_no,
                        'plan': {'rationale': plan.rationale,
                                 'open_questions': plan.open_questions,
                                 'tasks': [t.investigation_goal for t in plan.tasks]},
                        'hypotheses': [{'id': h.hypothesis_id, 'status': h.status}
                                       for h in hypotheses.values()],
                        'new_information': plan.new_information,
                        'challenge': challenge,
                    }, ensure_ascii=False, default=str)[:9000]
                    response = llm.tool_investigate(instruction, prompt, registry, max_calls=4)
                    used.extend(response['calls'])
                    notes = response['notes']
                except Exception as exc:
                    notes = [f'LLM investigator unavailable: {exc}']
            if not llm:
                notes = ['Deterministic plan execution only; no LLM inference in offline mode']

            # ---------------- 3. VERIFY ----------------------------------- #
            contrary = []
            verify_registry = ToolRegistry(
                Context(run_id, version, round_no, company, int(year), as_of_date,
                        'Verifier', workspace_id=workspace_id,
                        authorize=True, tool_budget=int(tool_budget),
                        overrides=overrides),
                data_path)
            try:
                refs = verify_registry.call(
                    'retrieve_evidence',
                    {'query': '更正 追溯调整 会计政策 变更 重分类', 'top_k': 3})
                contrary = [{'source_id': r['source_id'], 'filing_id': r['filing_id'],
                             'page': r['page'], 'excerpt': r['text'][:250]}
                            for r in refs]
            except Exception:
                contrary = []
            current_signature = evidence.source_fingerprint(company, as_of_date, data_path)
            ver: list[dict] = []
            for candidate in candidates:
                claim = verifier.verify_candidate(
                    candidate, company, int(year), as_of_date, data_path,
                    run_id=run_id, version=version, workspace_id=workspace_id,
                    round_no=round_no, contrary_evidence=contrary,
                    source_current=(current_signature == candidate.get('source_signature')))
                ver.append(claim)
            independently_built = company_report.build(company, int(year), as_of_date,
                                                       path=data_path, overrides=overrides)
            profile_matches = (
                independently_built['current']['values_cny'] == full_analysis['current']['values_cny']
                and independently_built['audit']['checks'] == full_analysis['audit']['checks'])
            for claim in ver:
                latest_claims[claim['claim_id']] = claim
            # Bind every verified claim to the exact visible source snapshot so the
            # Wiki can only reuse it when the fingerprint is unchanged.
            signatures = {c['claim_id']: c['wiki_signature'] for c in candidates}
            for claim in ver:
                claim['wiki_signature'] = signatures.get(claim['claim_id'], '')
                candidate = next((c for c in candidates
                                 if c['claim_id'] == claim['claim_id']), None)
                fact_ids = list((candidate or {}).get('approved_fact_ids') or [])
                if fact_ids:
                    claim['reused_fact_ids'] = fact_ids
                    claim['knowledge_reuse'] = {
                        'fact_ids': fact_ids,
                        'source': 'Verified Wiki',
                        'eligibility': 'approved + relevant + source hash current + '
                                       'point-in-time eligible',
                        'complete_answer': False,
                        'note': 'Verified numbers are reused; the business cause and '
                                'the remaining evidence gaps stay open.',
                    }
                claim['provenance_label'] = knowledge.claim_provenance_label(claim)
                # Hints are recorded as *considered*, never as supporting evidence.
                if rag_hints:
                    claim['rag_hints_considered'] = [h.get('hint_id') for h in rag_hints][:5]

            # ---- knowledge conflicts: only within the SAME accounting basis ----
            if round_no == 1:
                for claim in ver:
                    for item in claim.get('supporting_evidence') or []:
                        metric = item.get('metric')
                        fiscal_year = item.get('fact_year')
                        value = item.get('value_cny')
                        if not metric or fiscal_year is None or value is None:
                            continue
                        try:
                            conflicts = memory.detect_conflicts(
                                workspace_id=workspace_id, company=company,
                                fiscal_year=int(fiscal_year), metric=metric,
                                new_value_cny=value,
                                new_source_ids=[item.get('source_id') or ''],
                                source_publication_date=str(
                                    item.get('published_at') or ''),
                                accounting_basis=item.get('accounting_basis')
                                                 or 'as-reported')
                        except Exception as exc:  # pragma: no cover - defensive
                            conflicts = [{'error': str(exc)[:200]}]
                        for conflict in conflicts:
                            conflict['claim_id'] = claim['claim_id']
                            conflict['metric'] = metric
                            conflict['fiscal_year'] = fiscal_year
                        knowledge_conflicts.extend(conflicts)
            # hypothesis state advances with the verified outcome
            for claim in ver:
                hid = claim.get('hypothesis_id')
                hypothesis = hypotheses.get(hid)
                if hypothesis is None:
                    continue
                new_status = _hypothesis_status(claim)
                hypothesis.rounds_investigated += 1
                if new_status != hypothesis.status or hypothesis.version == 1:
                    hypothesis.version += 1
                    hypothesis.status = new_status  # type: ignore[assignment]
                    hypothesis.supporting_evidence = sorted(
                        {e['source_id'] for e in claim.get('supporting_evidence', [])})
                    hypothesis.contradicting_evidence = list(claim.get('counter_evidence') or [])[:4]
                    hypothesis.open_questions = list(claim.get('missing_evidence') or [])[:4]
                    evidence.save_hypothesis(run_id, version, hypothesis, round_no)

            # ---------------- 4. REFLECT ---------------------------------- #
            round_traces = [t for t in store.get_traces(run_id, version)
                            if t['round'] == round_no]
            # The verifier's mandatory source check is not an Investigator action;
            # counting it as a duplicate would flip a productive round to NONE.
            investigator_traces = [t for t in store.get_traces(run_id, version)
                                   if (t.get('actor') or '') != 'Verifier']
            investigator_round_traces = [t for t in round_traces
                                         if (t.get('actor') or '') != 'Verifier']

            def _trace_key(trace):
                return (trace['tool'],
                        json.dumps(json.loads(trace['input'] or '{}'),
                                   sort_keys=True, ensure_ascii=False),
                        source_signature)

            executable_tasks = 0
            for task in plan.tasks:
                calls = task.tool_calls or []
                if any(_trace_key({'tool': call['tool'],
                                   'input': json.dumps(call.get('args') or {},
                                                       ensure_ascii=False)})
                       not in completed_calls | failed_calls
                       for call in calls):
                    executable_tasks += 1
            current_snapshot = snapshot(
                evidence_ids=[r['evidence_id'] for r in evidence.list_evidence(run_id, version)],
                claim_status={c['claim_id']: c['verification_status'] for c in ver},
                hypothesis_state={hid: [h.version, h.status]
                                  for hid, h in hypotheses.items()},
                tool_calls=sorted({_trace_key(t) for t in investigator_traces}),
                round_tool_calls=sorted({_trace_key(t) for t in investigator_round_traces}),
                failed_actions=[{'tool': u['name'], 'error': u.get('error')}
                                for u in used if u['status'] != 'OK'],
                open_questions=sorted({q for h in hypotheses.values()
                                       for q in (h.open_questions or [])}),
                previous_gain_class=previous.get('previous_gain_class'))
            record = engine.assess(
                round_no=round_no, previous=previous, current=current_snapshot,
                scheduled_tasks=executable_tasks,
                recommended_action=(plan.tasks[0].investigation_goal if plan.tasks else ''))
            current_snapshot['previous_gain_class'] = record.information_gain_class
            previous = current_snapshot

            reflection = {
                'round': round_no,
                'issues': sorted({f'{c["claim_id"]}:{c["verification_status"]}'
                                  for c in ver
                                  if c['verification_status'] in (
                                      'INSUFFICIENT', 'UNRESOLVED_DISCLOSURE_CONFLICT')}),
                'tool_failures': [u for u in used if u['status'] != 'OK'],
                'missing_or_next': '; '.join(record.remaining_uncertainty)[:900],
                'self_critique': {
                    'information_gain': record.model_dump(),
                    'verifier_states': {c['claim_id']: c['verification_status'] for c in ver},
                    'planner_rationale': plan.rationale,
                },
                'information_gain': record.model_dump(),
                'memory_promoted': False,
                'reason': 'Only analyst-approved verified methods may be persisted',
                'tool_calls': used,
                'notes': notes,
            }
            store.log_reflection(run_id, version, round_no, reflection)
            store.log_information_gain(run_id, version, round_no, record.model_dump())
            all_rounds.append(record.model_dump())
            rounds_run = round_no

            if record.continue_decision in (
                    'STOP_OBJECTIVES_MET', 'STOP_NO_ACTION', 'STOP_NO_GAIN',
                    'STOP_DIMINISHING', 'STOP_BUDGET'):
                early_stop_reason = record.reason
                break

        if not early_stop_reason and rounds_run >= int(max_rounds):
            early_stop_reason = ('STOP_BUDGET: user-selected investigation depth '
                                 'reached after the final allowed round.')

        # ---- assemble ---------------------------------------------------- #
        checked = {c['claim_id']: c for c in latest_claims.values()}
        checked.update(cached)
        result['claims'] = [checked[c['claim_id']] for c in all_candidates
                            if c['claim_id'] in checked]
        final_hypotheses = evidence.latest_hypotheses(run_id, version)
        result['evidence_graph'] = _graph_from(result['claims'], final_hypotheses)
        result['hypotheses'] = list(final_hypotheses.values())
        result['plans'] = plans
        result['evidence_registry'] = {
            'statistics': evidence.evidence_statistics(run_id, version),
            'evidence': evidence.list_evidence(run_id, version),
        }
        result['gate_decisions'] = evidence.gate_history(run_id, version)
        result['reflection_rounds'] = all_rounds
        unresolved = [c for c in result['claims']
                      if c['verification_status'] in ('INSUFFICIENT',
                                                      'UNRESOLVED_DISCLOSURE_CONFLICT')]
        result['status'] = ('CANCELLED' if cancelled else
                            ('WAITING_FOR_EVIDENCE' if unresolved
                             else 'PENDING_HUMAN_REVIEW'))
        result['summary'] = (
            'Investigation stopped by analyst; partial financial analysis and all '
            'completed traces were saved.' if cancelled else
            f'Full company analysis generated for {company}; '
            f'{len(result["claims"])} independently checked anomaly candidate(s), '
            f'{full_analysis["audit"]["review_required_count"]} disclosure/economic '
            f'review item(s); no confirmed reporting error established. '
            f'{len(unresolved)} candidate(s) retain open evidence questions.')
        result['final_report_markdown'] = company_report.markdown(
            full_analysis, result['claims'],
            {'status': result['status'], 'plans': plans,
             'hypotheses': result['hypotheses'],
             'reflection_rounds': result['reflection_rounds'],
             'evidence_registry': result['evidence_registry'],
             'reviews': store.reviews(run_id),
             'rag_hints': rag_hints, 'rag_warnings': rag_warnings,
             'trusted_knowledge': trusted})

        # ---- episodic memory: a structured summary, always a CANDIDATE ----- #
        episode_id = None
        try:
            failed_actions = [f for r in result['reflection_rounds']
                              for f in (r.get('failed_investigation_actions') or [])]
            effective = ''
            for record in result['reflection_rounds']:
                if record.get('newly_resolved_issues'):
                    effective = record.get('recommended_next_action') or ''
                    break
            episode_id = memory.record_episode(
                workspace_id=workspace_id, run_id=run_id, version=version,
                company=company, year=int(year), as_of_date=as_of_date,
                initial_hypotheses=[{'id': h['hypothesis_id'], 'kind': h['kind'],
                                     'statement': h['statement'][:200]}
                                    for h in result['hypotheses']],
                actions=[{'round': p['round'], 'task': t['investigation_goal'],
                          'tool': (t.get('candidate_tools') or [None])[0]}
                         for p in plans for t in p.get('tasks', [])],
                failed_tools=failed_actions,
                plan_changes=[{'round': r['round'],
                               'revisions': len(r.get('hypothesis_revisions') or [])}
                              for r in result['reflection_rounds']],
                effective_strategy=effective,
                resolution='; '.join(f'{c["claim_id"]}:{c["verification_status"]}'
                                     for c in result['claims'])[:600],
                missing_evidence=sorted({m for c in result['claims']
                                         for m in (c.get('missing_evidence') or [])})[:12],
                information_gain=[{'round': r['round'],
                                   'class': r['information_gain_class'],
                                   'score': r['information_gain_score']}
                                  for r in result['reflection_rounds']],
                tool_calls=len(traces := store.get_traces(run_id, version)),
                tokens=llm.tokens if llm else 0,
                latency_ms=None,
                scope_note='Candidate experience generated automatically; requires '
                           'human approval before it can influence planning.')
            # Deterministic feedback: a procedure counts as used only when the run
            # observed a measurable outcome, never from model self-report.
            for procedure in procedure_context['procedures']:
                used_tools = {t['tool'] for t in traces}
                recommended = set(procedure.get('recommended_tools') or [])
                success = bool(recommended & used_tools) and not unresolved
                memory.record_procedure_use(
                    procedure['procedure_id'], success=success,
                    evidence=f'run {run_id}: {len(result["claims"])} claim(s), '
                             f'{len(unresolved)} open',
                    workspace_id=workspace_id)
        except Exception:
            episode_id = None
        result['metadata']['episode_id'] = episode_id
        result['metadata']['procedures_applied'] = [
            p['procedure_id'] for p in procedure_context['procedures']]
        result['metadata']['memory_scenarios'] = procedure_context['scenarios']
        reused_fact_ids = sorted({fid for c in result['claims']
                                  for fid in (c.get('reused_fact_ids') or [])})
        result['metadata']['fact_memory_reuse'] = {
            'reused_fact_ids': reused_fact_ids,
            'claims_with_reuse': sum(1 for c in result['claims']
                                     if c.get('reused_fact_ids')),
            'queries': len(fact_memory),
            'semantic_calls': sum(1 for f in fact_memory.values()
                                  if (f.get('semantic') or {}).get('llm_used')),
            'note': 'Approved facts annotate the plan and claims; the full company '
                    'analysis and independent verification always run.',
        }
        result['metadata']['knowledge_conflicts'] = knowledge_conflicts
        result['metadata']['rag_influenced_plan'] = any(
            bool(p.get('rag_influenced')) for p in plans)
        result['metadata']['rag_hint_ids_used'] = sorted({
            hid for p in plans for hid in (p.get('rag_hint_ids') or [])})
        result['fact_memory'] = fact_memory

        # ---- archive this investigation as untrusted historical experience -- #
        try:
            archive = hint_rag.ingest_from_investigation(
                workspace_id=workspace_id, result=result)
        except Exception as exc:  # pragma: no cover - defensive
            archive = {'counts': {}, 'error': str(exc)[:200]}
        result['metadata']['rag_archived'] = archive
        for claim in result['claims']:
            claim.setdefault('provenance_label',
                             knowledge.claim_provenance_label(claim))
        if memory_note:
            result['metadata']['memory_note'] = memory_note
        traces = store.get_traces(run_id, version)
        result['metadata'].update({
            'graph_backend': 'finite_state_sqlite',
            'rounds_completed': len(all_rounds),
            'api_tokens': llm.tokens if llm else 0,
            'api_requests': llm.requests if llm else 0,
            'api_tokens_status': (
                'AVAILABLE' if llm and llm.usage_available and not llm.usage_missing else
                'PARTIAL' if llm and llm.usage_available and llm.usage_missing else
                'UNKNOWN' if llm else 'NOT_APPLICABLE'),
            'api_usage_records': llm.usage_records if llm else 0,
            'early_stop_reason': early_stop_reason,
            'tool_calls': len(traces),
            'cache_hits': sum(1 for t in traces if t.get('cache_status') == 'HIT'),
            'tool_failures': sum(1 for t in traces if t.get('error')),
            'gate_blocks': sum(1 for g in result['gate_decisions']
                               if g['decision'] in ('STOP', 'NEED_HUMAN')),
            'hypotheses': len(final_hypotheses),
            'information_gain_classes': [r['information_gain_class']
                                         for r in result['reflection_rounds']],
            'evidence_records': result['evidence_registry']['statistics']['total'],
            'evidence_literal_match_count': result['evidence_registry']['statistics']['literal_match_count'],
            'evidence_traceable_ratio': result['evidence_registry']['statistics']['traceable_ratio'],
            'evidence_traceable_percent': result['evidence_registry']['statistics']['traceable_percent'],
            'runtime_kind': ('DEEPSEEK_LIVE' if llm else 'OFFLINE_DETERMINISTIC'),
            'offline_is_not_llm': not bool(llm),
            'workflow': 'planner+investigator+independent_verifier+reflection',
        })
        store.save_report(run_id, version, result, tokens=llm.tokens if llm else 0)
        saved = store.get_report(run_id, version)
        return saved if saved is not None else result


def reject(run_id, claim_id, reason='', event_id=None, engine=None):
    """Run-level atomic review reservation prevents concurrent V2 collisions."""
    engine = engine or Investigation()
    event_id = event_id or uuid.uuid4().hex
    if not isinstance(reason, str) or len(reason) > 1000:
        raise ValueError('Reason too long')
    record, is_new = store.reserve_review(run_id, claim_id, reason, event_id)
    if not is_new:
        report = store.get_report(run_id, record['next_version'])
        if report is None:
            raise RuntimeError('Review is already underway or was interrupted; '
                               'no duplicate run started')
        return {'event_id': event_id, 'report': report}
    orig = store.load_run(run_id)
    # A human rejection is negative experience: it must never become a positive
    # Wiki fact, but future investigations should avoid repeating the mistake.
    try:
        previous_report = store.get_report(run_id, record['previous_version'])
        rejected = next((c for c in (previous_report or {}).get('claims', [])
                         if c['claim_id'] == claim_id), None)
        if rejected:
            hint_rag.ingest_human_rejection(
                workspace_id=orig['workspace_id'], run_id=run_id, claim=rejected,
                reason=reason, version=record['previous_version'],
                as_of_date=orig['as_of_date'])
    except Exception:
        pass
    try:
        result = engine.run(orig['company'], orig['year'], orig['as_of_date'],
                            orig['mode'], orig['max_rounds'], run_id=run_id,
                            version=record['next_version'],
                            challenge=f'Analyst rejected {claim_id}. {reason}. '
                                      'Re-investigate independently.',
                            workspace_id=orig['workspace_id'], reuse_wiki=False)
        return {'event_id': event_id, 'report': result}
    except Exception as exc:
        store.update_status(run_id, 'REVIEW_FAILED', error=str(exc)[:500])
        raise
