"""Information-gain-driven reflection.

Replaces "reflect three times and repeat the same unresolved issue" with a
deterministic accounting of what each round actually produced.  Every quantity
below is a set difference or a status transition -- never a model-invented
confidence percentage:

* new valid evidence (registry ids promoted this round)
* newly resolved issues (claims that reached a terminal status)
* newly discovered contradictions
* hypothesis revisions (a hypothesis version or status changed)
* duplicate tool executions
* failed investigation actions
* verification status changes
* remaining uncertainty
* recommended next action
* an information-gain class and a continue/stop decision with a stated reason
"""
from __future__ import annotations

import json

from . import store
from .schemas import ReflectionRecord

#: Claims in one of these states no longer consume investigation effort.
RESOLVED_STATUSES = frozenset({'SUPPORTED', 'EXPLAINED_DIFFERENCE', 'CONTRADICTED',
                               'NOT_TESTABLE'})
OPEN_STATUSES = frozenset({'INSUFFICIENT', 'UNRESOLVED_DISCLOSURE_CONFLICT'})

WEIGHTS = {
    'new_evidence': 2,
    'resolved': 3,
    'contradiction': 1,
    'hypothesis_revision': 2,
    'status_change': 1,
    'duplicate': -1,
    'failure': -1,
}


def _as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, (set, tuple)):
        return list(value)
    return list(value) if isinstance(value, list) else [value]


class InformationGainEngine:
    """Compute what a round produced and whether to continue."""

    def __init__(self, *, max_rounds: int, adaptive_stop: bool = False,
                 patience: int = 2):
        self.max_rounds = int(max_rounds)
        self.adaptive_stop = bool(adaptive_stop)
        self.patience = max(1, int(patience))
        self._empty_streak = 0

    def assess(self, *, round_no: int, previous: dict, current: dict,
               scheduled_tasks: int, recommended_action: str = '') -> ReflectionRecord:
        previous = previous or {}
        current = current or {}

        before_evidence = set(_as_list(previous.get('evidence_ids')))
        after_evidence = set(_as_list(current.get('evidence_ids')))
        new_evidence = sorted(after_evidence - before_evidence)

        before_claims = dict(previous.get('claim_status') or {})
        after_claims = dict(current.get('claim_status') or {})
        status_changes, resolved, contradictions = [], [], []
        for claim_id in sorted(set(before_claims) | set(after_claims)):
            old = before_claims.get(claim_id)
            new = after_claims.get(claim_id)
            if old == new:
                continue
            status_changes.append({'claim_id': claim_id, 'old': old, 'new': new})
            if new in RESOLVED_STATUSES and (old is None or old not in RESOLVED_STATUSES):
                resolved.append(f'{claim_id}:{new}')
            if new in ('CONTRADICTED', 'UNRESOLVED_DISCLOSURE_CONFLICT') and old != new:
                contradictions.append(f'{claim_id}:{new}')

        before_hyp = dict(previous.get('hypothesis_state') or {})
        after_hyp = dict(current.get('hypothesis_state') or {})
        revisions = []
        for hid in sorted(set(before_hyp) | set(after_hyp)):
            old = before_hyp.get(hid)
            new = after_hyp.get(hid)
            if old != new:
                revisions.append({'hypothesis_id': hid, 'old': old, 'new': new})

        before_calls = {tuple(x) for x in _as_list(previous.get('tool_calls')) if len(x) == 2}
        round_calls = [tuple(x) for x in _as_list(current.get('round_tool_calls')) if len(x) == 2]
        duplicates = sum(1 for call in round_calls if call in before_calls)
        failures = list(current.get('failed_actions') or [])

        remaining = sorted({f'{cid}:{status}' for cid, status in after_claims.items()
                            if status in OPEN_STATUSES})
        # A verified numeric result does not close a causal gap. Open hypothesis
        # questions and non-terminal explanations remain real uncertainty even when
        # every claim has a terminal numeric status.
        for question in _as_list(current.get('open_questions')):
            text = str(question).strip()
            if text:
                remaining.append(f'OPEN_QUESTION:{text}')
        remaining = sorted(set(remaining))

        score = (WEIGHTS['new_evidence'] * len(new_evidence)
                 + WEIGHTS['resolved'] * len(resolved)
                 + WEIGHTS['contradiction'] * len(contradictions)
                 + WEIGHTS['hypothesis_revision'] * len(revisions)
                 + WEIGHTS['status_change'] * len(status_changes)
                 + WEIGHTS['duplicate'] * duplicates
                 + WEIGHTS['failure'] * len(failures))
        score = max(0, score)

        if score >= 3:
            gain_class = 'PRODUCTIVE'
        elif score >= 1:
            gain_class = 'MARGINAL'
        elif previous.get('previous_gain_class') in ('NONE', 'DIMINISHING'):
            gain_class = 'DIMINISHING'
        else:
            gain_class = 'NONE'

        if gain_class in ('NONE', 'DIMINISHING'):
            self._empty_streak += 1
        else:
            self._empty_streak = 0

        if not remaining and not scheduled_tasks:
            decision = 'STOP_OBJECTIVES_MET'
            reason = 'All hypotheses reached a terminal status; no open uncertainty remains.'
        elif scheduled_tasks == 0:
            decision = ('STOP_NO_GAIN' if gain_class in ('NONE', 'DIMINISHING')
                        else 'STOP_NO_ACTION')
            reason = ('No executable investigation path remains and this round added no '
                      'new evidence, resolution or hypothesis revision.'
                      if decision == 'STOP_NO_GAIN' else
                      'No scheduled action can add evidence without repeating an execution.')
        elif self.adaptive_stop and self._empty_streak >= self.patience:
            decision = 'STOP_DIMINISHING'
            reason = (f'{self._empty_streak} consecutive rounds added no new evidence; '
                      f'diminishing information gain, remaining rounds are not spent.')
        elif round_no >= self.max_rounds:
            decision = 'STOP_BUDGET'
            reason = 'User-selected investigation depth reached.'
        else:
            decision = 'CONTINUE'
            reason = (f'{len(new_evidence)} new evidence record(s), '
                      f'{len(resolved)} resolved issue(s), '
                      f'{len(contradictions)} new contradiction(s) this round.')

        return ReflectionRecord(
            round=round_no,
            new_valid_evidence=new_evidence,
            newly_resolved_issues=resolved,
            new_contradictions=contradictions,
            hypothesis_revisions=revisions,
            tool_duplication_count=duplicates,
            failed_investigation_actions=failures,
            verification_status_changes=status_changes,
            remaining_uncertainty=remaining,
            recommended_next_action=recommended_action,
            information_gain_class=gain_class,  # type: ignore[arg-type]
            information_gain_score=score,
            continue_decision=decision,  # type: ignore[arg-type]
            reason=reason,
        )


def empty_snapshot() -> dict:
    return {'evidence_ids': [], 'claim_status': {}, 'hypothesis_state': {},
            'tool_calls': [], 'round_tool_calls': [], 'failed_actions': [],
            'open_questions': [], 'previous_gain_class': None}


def snapshot(*, evidence_ids, claim_status, hypothesis_state, tool_calls,
             round_tool_calls, failed_actions, open_questions=(),
             previous_gain_class=None) -> dict:
    return {
        'evidence_ids': sorted(set(evidence_ids)),
        'claim_status': dict(claim_status),
        'hypothesis_state': dict(hypothesis_state),
        'tool_calls': [list(x) for x in tool_calls],
        'round_tool_calls': [list(x) for x in round_tool_calls],
        'failed_actions': list(failed_actions),
        'open_questions': sorted({str(q) for q in open_questions if str(q).strip()}),
        'previous_gain_class': previous_gain_class,
    }
