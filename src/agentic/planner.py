"""Adaptive planner: turns evidence state into the next executable investigation.

The planner is deterministic first.  Given the same evidence state it produces
the same plan, which keeps the investigation reproducible and testable.  When a
DeepSeek client is supplied the model may add *focus* and *alternative
strategies*, but it cannot invent tools, evidence or statuses: every proposed
tool is validated against the allow-list and every proposed hypothesis against
:mod:`schemas`.

The important property is that the plan changes when the evidence changes:

* an unresolved cross-report difference schedules a restatement investigation;
* a restatement investigation that returns ``UNRESOLVED_DISCLOSURE_CONFLICT``
  schedules a *different* retrieval query instead of repeating the same call;
* a resolved difference stops being scheduled at all;
* a failed search records a strategy change for the next round;
* a cash-flow divergence schedules the indirect-method reconciliation before
  any note-level retrieval;
* once every hypothesis is terminal the plan reports that objectives are met.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from . import finance
from .schemas import Hypothesis, InvestigationPlan, PlanningTask

#: Tools the planner is allowed to schedule.
PLANNER_TOOLS = frozenset({
    'get_company_profile', 'get_fundamental_analysis',
    'audit_financial_statements', 'search_filings',
    'get_financial_series', 'retrieve_evidence', 'calculate_financial_rules',
    'compare_disclosures', 'investigate_restatement', 'reconcile_cash_flow',
    'get_evidence_registry',
})

PLANNER_METRICS = frozenset(finance.METRICS)

TERMINAL_STATUSES = frozenset({'EXPLAINED', 'CONTRADICTED', 'NOT_TESTABLE', 'CLOSED',
                               'INSUFFICIENT', 'UNRESOLVED_DISCLOSURE_CONFLICT',
                               'SUPPORTED'})

#: Retrieval strategies for a disclosure difference, tried in order.  A failed
#: query moves to the next one instead of being repeated.
RESTATEMENT_QUERIES = (
    ('重要会计政策变更 前期差错更正 追溯调整', 'authoritative policy-change note'),
    ('会计政策变更 实施问答 解释 影响金额', 'standards-interpretation impact disclosure'),
    ('重分类 营业成本 销售费用 影响金额', 'reclassification amount disclosure'),
    ('分部信息 重列 比较数据 调整', 'segment comparative re-presentation'),
)


def _task_id(round_no: int, hypothesis_id: str, tool: str, args: dict) -> str:
    payload = json.dumps({'r': round_no, 'h': hypothesis_id, 't': tool,
                          'a': args}, sort_keys=True, ensure_ascii=False)
    return 'task-' + hashlib.sha256(payload.encode('utf-8')).hexdigest()[:12]


def _hypothesis_id(claim_id: str, kind: str) -> str:
    return 'H-' + hashlib.sha256(f'{claim_id}:{kind}'.encode()).hexdigest()[:10]


class AdaptivePlanner:
    """Deterministic, evidence-reactive planner with optional LLM enrichment."""

    def __init__(self, *, run_id: str, version: int, company: str, year: int,
                 as_of_date: str, candidates: list[dict], company_analysis: dict,
                 llm=None, procedures: list[dict] | None = None,
                 episodes: list[dict] | None = None,
                 fact_memory: dict[str, list[str]] | None = None,
                 approved_wiki_facts: list[dict] | None = None,
                 unverified_rag_hints: list[dict] | None = None):
        self.run_id = run_id
        self.version = version
        self.company = company
        self.year = year
        self.as_of_date = as_of_date
        self.candidates = candidates
        self.analysis = company_analysis
        self.llm = llm
        # Procedural memory only reorders/annotates the deterministic plan.
        self.procedures = procedures or []
        self.episodes = episodes or []
        # Approved facts already covering part of the investigation, by hypothesis.
        self.fact_memory = fact_memory or {}
        # Two knowledge channels, kept deliberately separate.
        self.approved_wiki_facts = approved_wiki_facts or []
        self.unverified_rag_hints = [h for h in (unverified_rag_hints or [])
                                     if h.get('trust_level') == 'UNVERIFIED']
        self.rag_influenced = False
        self.rag_hint_ids: list[str] = []
        self.tool_order: list[str] = []
        for procedure in self.procedures:
            for tool in procedure.get('recommended_tools') or []:
                if tool not in self.tool_order:
                    self.tool_order.append(tool)

    # -- hypotheses ------------------------------------------------------- #
    def seed_hypotheses(self) -> list[Hypothesis]:
        hypotheses: list[Hypothesis] = []
        for candidate in self.candidates:
            if candidate.get('candidate_type') == 'VERSION_DIFFERENCE':
                metric = candidate['metric']
                fy = candidate['financial_year']
                hypotheses.append(Hypothesis(
                    hypothesis_id=_hypothesis_id(candidate['claim_id'], 'DISCLOSURE'),
                    company=self.company, year=self.year,
                    kind='DISCLOSURE_VERSION_DIFFERENCE',
                    statement=(f'The {metric} value for fiscal {fy} differs between '
                               f'published filings; the later filing may disclose a '
                               f'restatement, reclassification or scope change.'),
                    required_evidence=[
                        'both original filing pages carrying the two values',
                        'restatement or reclassification language in the later filing',
                        'the disclosed adjustment amount and its accounting basis',
                    ],
                    open_questions=[
                        'Does the later filing label the comparative as restated?',
                        'Is a disclosed adjustment amount equal to the difference?',
                        'Does earlier + adjustment reconcile to the later value?',
                    ],
                    strategy='investigate_restatement then, if unresolved, search the '
                             'policy-change notes with a different query',
                ))
                candidate['hypothesis_id'] = hypotheses[-1].hypothesis_id
                hypotheses[-1].version = 1
            else:
                rule = candidate.get('rule')
                kind = 'CASH_CONVERSION' if rule == 'revenue_cashflow' else (
                    'WORKING_CAPITAL' if rule in ('receivables_revenue',
                                                  'inventory_revenue')
                    else 'NUMERIC_DIVERGENCE')
                statement = {
                    'CASH_CONVERSION': 'Revenue and profit growth diverge from operating '
                                       'cash flow; the cause must be located in the '
                                       'cash-flow statement and working-capital notes.',
                    'WORKING_CAPITAL': 'A working-capital line grows faster than revenue; '
                                       'the driver must be located in the notes.',
                }.get(kind, f'Screening rule {rule} exceeded its configured threshold.')
                hypotheses.append(Hypothesis(
                    hypothesis_id=_hypothesis_id(candidate['claim_id'], kind),
                    company=self.company, year=self.year, kind=kind,
                    statement=statement,
                    required_evidence=[
                        'source-linked values for the compared metrics',
                        'cash-flow statement reconciliation or note explanation',
                        'contradictory evidence considered',
                    ],
                    open_questions=['Is the divergence confirmed by independent '
                                    'recalculation?',
                                    'Which disclosed statement line items explain it?'],
                    strategy='verify numerics, then reconcile the statement before '
                             'reading narrative notes',
                ))
                candidate['hypothesis_id'] = hypotheses[-1].hypothesis_id
        return hypotheses

    # -- planning --------------------------------------------------------- #
    def plan(self, round_no: int, *, hypotheses: dict[str, Hypothesis],
             completed_calls: set[tuple[str, str]], evidence_by_hypothesis: dict[str, list[str]],
             failed_searches: list[dict], claim_status: dict[str, str],
             tool_history: list[dict], new_information: list[str]) -> InvestigationPlan:
        tasks: list[PlanningTask] = []
        open_questions: list[str] = []
        strategies: list[str] = []

        def add(hid: str, tool: str, args: dict, goal: str, reason: str,
                gain: str, priority: int, required: list[str] | None = None,
                stop: str = 'Evidence found, contradicted, or tool returns nothing new') -> None:
            key = (tool, json.dumps(args, sort_keys=True, ensure_ascii=False))
            if key in completed_calls:
                return
            tasks.append(PlanningTask(
                task_id=_task_id(round_no, hid, tool, args),
                hypothesis_id=hid,
                investigation_goal=goal,
                required_evidence=required or [],
                candidate_tools=[tool, ],
                expected_information_gain=gain,  # type: ignore[arg-type]
                stop_condition=stop,
                reason_for_action=reason,
                tool_calls=[{'tool': tool, 'args': args}],
                priority=priority,
            ))

        for candidate in self.candidates:
            hid = candidate.get('hypothesis_id') or ''
            hypothesis = hypotheses.get(hid)
            if hypothesis is None:
                continue
            if hypothesis.status in ('EXPLAINED', 'CONTRADICTED', 'CLOSED'):
                continue
            evidence_count = len(evidence_by_hypothesis.get(hid, []))

            if candidate.get('candidate_type') == 'VERSION_DIFFERENCE':
                metric, fy = candidate['metric'], candidate['financial_year']
                add(hid, 'investigate_restatement',
                    {'metric': metric, 'financial_year': fy},
                    goal=f'Find the authoritative disclosure that explains the '
                         f'{metric} difference for fiscal {fy}',
                    reason=('Cross-report difference without an established cause; the '
                            'later filing may label the comparative as restated or '
                            'reclassified.'),
                    gain='HIGH' if evidence_count == 0 else 'MEDIUM',
                    priority=10,
                    required=['later-filing re-presentation language',
                              'disclosed adjustment amount'])
                if hypothesis.status == 'UNRESOLVED_DISCLOSURE_CONFLICT':
                    used = {(h.get('args') or {}).get('query')
                            for h in failed_searches if h.get('hypothesis_id') == hid}
                    for query, why in RESTATEMENT_QUERIES:
                        if query in used:
                            continue
                        add(hid, 'retrieve_evidence',
                            {'query': query, 'top_k': 4, 'report_year': self.year},
                            goal=f'Search the policy-change notes for {why}',
                            reason=('Restatement language exists but no amount matched; '
                                    'a different query targets the adjustment table.'),
                            gain='MEDIUM', priority=20,
                            required=['note text with a matching adjustment amount'])
                        strategies.append(
                            f'Alternative retrieval strategy for {hid}: {why}')
                        break
                if not tasks:
                    open_questions.append(
                        f'{metric} {fy}: no disclosed adjustment yet reconciles the '
                        f'difference.')
                continue

            # Rule alerts ----------------------------------------------------
            rule = candidate.get('rule')
            if rule == 'revenue_cashflow':
                add(hid, 'reconcile_cash_flow', {},
                    goal='Decompose the operating-cash-flow movement into disclosed '
                         'statement drivers',
                    reason='A cash conversion divergence needs the indirect-method '
                           'reconciliation before narrative notes.',
                    gain='HIGH' if evidence_count == 0 else 'MEDIUM', priority=10,
                    required=['cash-flow reconciliation note lines'])
                if evidence_count:
                    add(hid, 'retrieve_evidence',
                        {'query': '经营活动现金流量净额 变动 原因 说明', 'top_k': 4,
                         'report_year': self.year},
                        goal='Look for management disclosure of the cash-flow movement',
                        reason=('Statement drivers are verified; the business reason '
                                'still requires a management disclosure.'),
                        gain='MEDIUM' if evidence_count < 3 else 'LOW', priority=30,
                        required=['management explanation with source page'])
            elif rule == 'receivables_revenue':
                add(hid, 'get_financial_series', {'metric': 'accounts_receivable'},
                    goal='Retrieve the full receivables series with source pages',
                    reason='Receivables growth exceeds revenue growth.', gain='HIGH',
                    priority=15)
            elif rule == 'inventory_revenue':
                add(hid, 'get_financial_series', {'metric': 'inventory'},
                    goal='Retrieve the full inventory series with source pages',
                    reason='Inventory growth exceeds revenue growth.', gain='HIGH',
                    priority=15)

        # Retry failed actions with a different tool/scope rather than repeating.
        for failure in failed_searches[-3:]:
            tool = failure.get('tool')
            if tool == 'retrieve_evidence':
                alt = ('get_financial_series', {'metric': 'operating_cash_flow'},
                       'Fall back to source-linked series after a failed text search')
            elif tool == 'reconcile_cash_flow':
                alt = ('retrieve_evidence',
                       {'query': '现金流量表补充资料 净利润调节', 'top_k': 4},
                       'Fall back to text retrieval after an unparsed reconciliation')
            else:
                alt = ('audit_financial_statements', {},
                       'Re-run the deterministic disclosure audit after a failure')
            hid = failure.get('hypothesis_id') or (
                next(iter(hypotheses), 'H-monitor'))
            add(hid, alt[0], alt[1], goal=alt[2], reason=(
                f'Previous {tool} attempt failed: '
                f'{str(failure.get("error"))[:120]}'),
                gain='LOW', priority=60)
            strategies.append(f'Retry strategy after {tool} failure: {alt[0]}')

        # Keep monitoring deterministic coverage even with no candidates.
        if not self.candidates:
            add('H-monitor', 'reconcile_cash_flow', {},
                goal='Verify the cash-flow reconciliation for the reporting year',
                reason='Whole-company review runs regardless of screening alerts.',
                gain='MEDIUM' if round_no == 1 else 'LOW', priority=40)
            for metric in ('revenue', 'cost_of_sales'):
                add('H-monitor', 'compare_disclosures',
                    {'metric': metric, 'financial_year': self.year - 1},
                    goal=f'Check {metric} disclosure consistency across filings',
                    reason='Disclosure-version differences are review candidates.',
                    gain='MEDIUM' if round_no == 1 else 'LOW', priority=45)

        tasks.sort(key=lambda t: t.priority)
        # Procedural memory reorders the queue: a tool sequence that previously
        # produced verified evidence is tried earlier. It never removes a task and
        # never changes a status.
        if self.tool_order:
            def memory_rank(task: PlanningTask) -> tuple[int, int]:
                tool = task.candidate_tools[0] if task.candidate_tools else ''
                rank = (self.tool_order.index(tool)
                        if tool in self.tool_order else len(self.tool_order) + task.priority)
                return (0 if tool in self.tool_order else 1, rank)
            tasks.sort(key=memory_rank)
            for index, task in enumerate(tasks):
                task.priority = 10 + index
        # ---- untrusted RAG hints: only "what to check", never "what is true" --
        if self.unverified_rag_hints:
            hint_tools: list[str] = []
            for hint in self.unverified_rag_hints[:5]:
                if hint.get('hint_id'):
                    self.rag_hint_ids.append(hint['hint_id'])
                for tool in hint.get('suggested_tools') or []:
                    if tool in PLANNER_TOOLS and tool not in hint_tools:
                        hint_tools.append(tool)
                for check in hint.get('suggested_checks') or []:
                    note = f'RAG hint {hint.get("hint_id")}: {check}'
                    if note not in open_questions:
                        open_questions.append(note)
                strategies.append(
                    f'RAG hint {hint.get("hint_id")} ({hint.get("status")}): '
                    f'investigate, do not conclude — re-read the primary disclosure.')
            before_order = [(t.candidate_tools or [None])[0] for t in tasks]
            if hint_tools:
                rank = {tool: index for index, tool in enumerate(hint_tools)}
                tasks.sort(key=lambda task: (
                    0 if (task.candidate_tools and task.candidate_tools[0] in rank) else 1,
                    rank.get((task.candidate_tools or [''])[0], 99),
                    task.priority))
                after_order = [(t.candidate_tools or [None])[0] for t in tasks]
                if after_order != before_order:
                    self.rag_influenced = True
                scheduled = {t.candidate_tools[0] for t in tasks if t.candidate_tools}
                for tool in hint_tools:
                    if tool in scheduled:
                        continue
                    args = self._rag_default_args(tool)
                    if args is None:
                        continue
                    hid = next(iter(hypotheses), 'H-monitor')
                    tasks.append(PlanningTask(
                        task_id=_task_id(round_no, hid, tool, args),
                        hypothesis_id=hid,
                        investigation_goal=(
                            'Follow a historical investigation hint: '
                            f'{str(self.unverified_rag_hints[0].get("summary", ""))[:160]}'),
                        required_evidence=['current primary disclosure'],
                        candidate_tools=[tool],
                        expected_information_gain='LOW',
                        stop_condition='Primary evidence contradicts the hint, or the '
                                       'tool returns nothing new',
                        reason_for_action=('RAG hint suggests this check; the hint is '
                                           'unverified and cannot be cited as evidence'),
                        tool_calls=[{'tool': tool, 'args': args}],
                        priority=70,
                    ))
                    scheduled.add(tool)
                    self.rag_influenced = True

        terminal = [h for h in hypotheses.values() if h.status in TERMINAL_STATUSES]
        stop_conditions = [
            'Every hypothesis reached a terminal status',
            'No scheduled action can produce new evidence',
            'The user-selected reflection budget is exhausted',
        ]
        rationale = self._rationale(tasks, hypotheses, evidence_by_hypothesis)
        if self.procedures:
            rationale += (f' Procedural memory applied: '
                          f'{len(self.procedures)} approved procedure(s), tool order '
                          f'{", ".join(self.tool_order[:5])}.')

        plan = InvestigationPlan(
            plan_id='plan-' + hashlib.sha256(
                f'{self.run_id}:{self.version}:{round_no}'.encode()).hexdigest()[:12],
            run_id=self.run_id, round=round_no, company=self.company,
            year=self.year, as_of_date=self.as_of_date,
            hypotheses=list(hypotheses.values()), tasks=tasks,
            open_questions=open_questions, failed_searches=failed_searches[-8:],
            tool_history=tool_history[-12:], alternative_strategies=strategies,
            new_information=new_information[-12:],
            stop_conditions=stop_conditions, rationale=rationale,
            procedural_memory=[{'procedure_id': p.get('procedure_id'),
                                'title': p.get('title'),
                                'successful_uses': p.get('successful_uses', 0),
                                'recommended_tools': p.get('recommended_tools', [])}
                               for p in self.procedures[:5]],
            episodic_memory=[{'episode_id': e.get('episode_id'),
                              'company': e.get('company'), 'year': e.get('year'),
                              'effective_strategy': (e.get('effective_strategy') or '')[:200]}
                             for e in self.episodes[:3]],
            memory_tool_order=self.tool_order,
            fact_memory=[{'hypothesis_id': hid, 'fact_ids': list(ids)}
                         for hid, ids in self.fact_memory.items() if ids],
            approved_wiki_facts=self.approved_wiki_facts[:10],
            unverified_rag_hints=self.unverified_rag_hints[:5],
            rag_influenced=self.rag_influenced,
            rag_hint_ids=self.rag_hint_ids[:10],
        )
        if self.llm is not None and (self.candidates or tasks):
            plan = self._enrich_with_llm(plan)
        return plan

    # -- helpers ---------------------------------------------------------- #
    def _rag_default_args(self, tool: str) -> dict | None:
        """Deterministic arguments for a hint-suggested tool, or None to skip it.

        Only allow-listed tools with safe, fully specified arguments are eligible;
        a hint can never introduce free-form arguments into the tool layer.
        """
        metric = None
        fiscal_year = None
        for candidate in self.candidates:
            metric = candidate.get('metric') or metric
            fiscal_year = candidate.get('financial_year') or fiscal_year
        metric = metric or 'cost_of_sales'
        fiscal_year = int(fiscal_year or (self.year - 1))
        if tool == 'reconcile_cash_flow':
            return {}
        if tool == 'audit_financial_statements':
            return {}
        if tool in ('compare_disclosures', 'investigate_restatement'):
            return {'metric': metric, 'financial_year': fiscal_year}
        if tool == 'get_financial_series':
            return {'metric': metric if metric in PLANNER_METRICS else 'revenue'}
        if tool == 'retrieve_evidence':
            query = str(self.unverified_rag_hints[0].get('summary') or '')[:120]
            return {'query': query or '历史调查线索 核查', 'top_k': 4}
        if tool == 'search_filings':
            return {'report_year': self.year}
        return None

    def _rationale(self, tasks: list[PlanningTask], hypotheses: dict[str, Hypothesis],
                   evidence_by_hypothesis: dict[str, list[str]]) -> str:
        if not tasks:
            return ('No further action can add evidence: every hypothesis is '
                    'terminal or already investigated.')
        strongest = tasks[0]
        open_count = sum(1 for h in hypotheses.values()
                         if h.status not in TERMINAL_STATUSES)
        return (f'{len(tasks)} action(s) scheduled across {open_count} open '
                f'hypothesis(es); next: {strongest.investigation_goal} '
                f'({strongest.expected_information_gain} expected gain). '
                f'Evidence so far: '
                f'{sum(len(v) for v in evidence_by_hypothesis.values())} linked record(s).')

    def _enrich_with_llm(self, plan: InvestigationPlan) -> InvestigationPlan:
        payload = {
            'company': self.company, 'year': self.year,
            'as_of_date': self.as_of_date, 'round': plan.round,
            'hypotheses': [{'id': h.hypothesis_id, 'kind': h.kind,
                            'status': h.status, 'statement': h.statement,
                            'open_questions': h.open_questions}
                           for h in plan.hypotheses],
            'scheduled_tasks': [{'tool': t.candidate_tools, 'goal': t.investigation_goal}
                                for t in plan.tasks],
            'failed_searches': plan.failed_searches,
            'new_information': plan.new_information,
            'allowed_tools': sorted(PLANNER_TOOLS),
        }
        try:
            reply = self.llm.json(
                'You are the PLANNER of an evidence-governed financial investigation. '
                'Review the scheduled deterministic tasks. Return JSON with keys '
                '"rationale" (string), "focus" (string) and "alternative_strategies" '
                '(array of strings). You may NOT invent tools, evidence, page numbers '
                'or conclusions. Do not claim an accounting error or fraud.',
                json.dumps(payload, ensure_ascii=False, default=str)[:9000])
        except Exception as exc:  # network/parse failures must not break the plan
            plan.llm_notes = f'planner LLM unavailable: {exc}'
            return plan
        if not isinstance(reply, dict):
            return plan
        strategies = reply.get('alternative_strategies')
        if isinstance(strategies, list):
            plan.alternative_strategies.extend(
                str(s)[:300] for s in strategies[:4])
        focus = reply.get('focus')
        if isinstance(focus, str) and focus.strip():
            plan.open_questions.append('LLM focus: ' + focus.strip()[:300])
        plan.rationale = str(reply.get('rationale') or plan.rationale)[:1200]
        plan.planner_mode = 'DETERMINISTIC+LLM'
        return plan
