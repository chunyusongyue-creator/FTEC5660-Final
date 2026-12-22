"""Structured agent-to-agent contracts for the AlphaResearch investigation graph.

Every hand-off between Planner -> Investigator -> Verifier -> Reflection is a
validated pydantic object, not free-form prose.  The same vocabulary is used by
the deterministic gates, so a language model can never invent a status that the
Python layer does not understand.

Design rules encoded here
-------------------------
* A numeric difference and its business *cause* are separate statuses.  A
  verified divergence never implies a verified explanation.
* ``EXPLAINED_DIFFERENCE`` requires an authoritative disclosure that reconciles
  the numbers; it is not a synonym for "looks plausible".
* ``UNRESOLVED_DISCLOSURE_CONFLICT`` is the honest resting state when a
  restatement clue exists but the filing does not account for the amount.
* Nothing in this module may say "fraud", "misstatement" or "error" as a
  conclusion: detected differences are reporting-quality signals only.
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

# --------------------------------------------------------------------------- #
# Controlled vocabularies
# --------------------------------------------------------------------------- #

HypothesisKind = Literal[
    'NUMERIC_DIVERGENCE',          # e.g. revenue growth vs operating cash flow
    'DISCLOSURE_VERSION_DIFFERENCE',
    'RESTATEMENT',
    'RECLASSIFICATION',
    'CASH_CONVERSION',
    'WORKING_CAPITAL',
    'EXTRACTION_PROVENANCE',
]

HypothesisStatus = Literal[
    'OPEN',
    'INVESTIGATING',
    'SUPPORTED',                    # numeric pattern verified
    'CONTRADICTED',
    'EXPLAINED',                    # authoritative disclosure reconciles it
    'INSUFFICIENT',
    'UNRESOLVED_DISCLOSURE_CONFLICT',
    'NOT_TESTABLE',
    'CLOSED',
]

VerificationStatus = Literal[
    'SUPPORTED',
    'CONTRADICTED',
    'INSUFFICIENT',
    'EXPLAINED_DIFFERENCE',
    'UNRESOLVED_DISCLOSURE_CONFLICT',
    'NOT_TESTABLE',
]

CausalStatus = Literal[
    'VERIFIED_CAUSAL',              # deterministically reconciled to source
    'PARTIALLY_VERIFIED_DRIVER',    # a named, quantified driver is verified
    'MANAGEMENT_DISCLOSED_UNVERIFIED',
    'CONTRADICTED',
    'INSUFFICIENT',
    'NOT_TESTABLE',
]

GateDecision = Literal['INVESTIGATE', 'REUSE_VERIFIED_RESULT', 'NEED_HUMAN', 'STOP']

InformationGainClass = Literal['PRODUCTIVE', 'MARGINAL', 'DIMINISHING', 'NONE']

EvidenceStatus = Literal[
    'LINKED_LITERAL_MATCH',      # original disclosed value and unit conversion verified
    'LINKED_LITERAL_MISMATCH',   # citation exists, original number does not re-match
    'UNVERIFIED',                # unit/conversion missing, unsupported or conflicting
    'UNLINKED',                  # source_id/filing/page cannot be resolved
    'FUTURE_SOURCE',             # published after the point-in-time cutoff
    'NOT_MANUALLY_VERIFIED',
]


# --------------------------------------------------------------------------- #
# Evidence
# --------------------------------------------------------------------------- #

class EvidenceRecord(BaseModel):
    """One traceable financial fact with its provenance chain."""

    model_config = ConfigDict(extra='forbid')

    evidence_id: str
    run_id: str
    version: int
    workspace_id: str
    company: str
    fiscal_year: int | None = None
    filing_id: str | None = None
    source_id: str | None = None
    filing_sha256: str | None = None
    published_at: str | None = None
    page: int | None = None
    evidence_text: str = ''
    metric: str | None = None
    raw_value: float | None = None
    normalized_value: float | None = None
    unit: str | None = None
    accounting_scope: str = 'consolidated'
    extraction_method: str = 'MACHINE_EXTRACTED'
    verification_status: EvidenceStatus = 'NOT_MANUALLY_VERIFIED'
    linked_hypotheses: list[str] = Field(default_factory=list)
    linked_claims: list[str] = Field(default_factory=list)
    created_at: str = ''

    @field_validator('evidence_text')
    @classmethod
    def _bound_text(cls, value: str) -> str:
        # Keep the original excerpt verbatim; only cap pathological sizes.
        return value[:4000]


# --------------------------------------------------------------------------- #
# Hypotheses and planning
# --------------------------------------------------------------------------- #

class Hypothesis(BaseModel):
    """A versioned investigation hypothesis with explicit evidence bookkeeping."""

    model_config = ConfigDict(extra='forbid')

    hypothesis_id: str
    version: int = 1
    company: str
    year: int
    kind: HypothesisKind
    statement: str
    status: HypothesisStatus = 'OPEN'
    required_evidence: list[str] = Field(default_factory=list)
    supporting_evidence: list[str] = Field(default_factory=list)
    contradicting_evidence: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    strategy: str = ''
    rounds_investigated: int = 0
    last_updated_round: int = 0


class PlanningTask(BaseModel):
    """One executable, individually justifiable unit of investigation work."""

    model_config = ConfigDict(extra='forbid')

    task_id: str
    hypothesis_id: str
    investigation_goal: str
    required_evidence: list[str] = Field(default_factory=list)
    candidate_tools: list[str] = Field(default_factory=list)
    expected_information_gain: Literal['HIGH', 'MEDIUM', 'LOW', 'NONE'] = 'MEDIUM'
    stop_condition: str = 'Evidence found, contradicted, or tool returns nothing new'
    reason_for_action: str = ''
    tool_calls: list[dict[str, Any]] = Field(default_factory=list)
    priority: int = 50


class InvestigationPlan(BaseModel):
    """Planner output for one round; deterministically reproducible when no LLM."""

    model_config = ConfigDict(extra='forbid')

    plan_id: str
    run_id: str
    round: int
    company: str
    year: int
    as_of_date: str
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    tasks: list[PlanningTask] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    failed_searches: list[dict[str, Any]] = Field(default_factory=list)
    tool_history: list[dict[str, Any]] = Field(default_factory=list)
    alternative_strategies: list[str] = Field(default_factory=list)
    new_information: list[str] = Field(default_factory=list)
    stop_conditions: list[str] = Field(default_factory=list)
    rationale: str = ''
    planner_mode: Literal['DETERMINISTIC', 'DETERMINISTIC+LLM'] = 'DETERMINISTIC'
    llm_notes: str = ''
    #: Approved procedures consulted before planning (they reorder; they never
    #: assert a fact or skip verification).
    procedural_memory: list[dict[str, Any]] = Field(default_factory=list)
    #: Human-approved episodes that informed this plan.
    episodic_memory: list[dict[str, Any]] = Field(default_factory=list)
    #: Tool order recommended by procedural memory, for auditability.
    memory_tool_order: list[str] = Field(default_factory=list)
    #: Approved Fact Memory that already answers part of the investigation.
    fact_memory: list[dict[str, Any]] = Field(default_factory=list)
    #: Human-approved knowledge (Verified Wiki).  Trusted: may be reused verbatim.
    approved_wiki_facts: list[dict[str, Any]] = Field(default_factory=list)
    #: Untrusted historical experience (Historical Investigation RAG).
    #: May only suggest what to investigate; never authorises a fact.
    unverified_rag_hints: list[dict[str, Any]] = Field(default_factory=list)
    #: Audit: whether the untrusted hints changed the planned actions.
    rag_influenced: bool = False
    rag_hint_ids: list[str] = Field(default_factory=list)


# --------------------------------------------------------------------------- #
# Verification
# --------------------------------------------------------------------------- #

class VerificationOutcome(BaseModel):
    """Independent verifier result.

    ``verification_status`` is the aggregate, backwards-compatible status used by
    the report and the Wiki.  ``numeric_status`` and ``causal_status`` keep the
    two dimensions separate so a supported calculation is never read as a
    supported explanation.
    """

    model_config = ConfigDict(extra='forbid')

    claim_id: str
    hypothesis_id: str | None = None
    title: str
    candidate_type: str
    verification_status: VerificationStatus
    numeric_status: VerificationStatus
    causal_status: CausalStatus
    explanation_status: Literal['INSUFFICIENT', 'VERIFIED_CAUSAL', 'EXPLAINED_DIFFERENCE',
                                'PARTIALLY_VERIFIED', 'CONTRADICTED'] = 'INSUFFICIENT'
    finding: str
    calculation: dict[str, Any] = Field(default_factory=dict)
    supporting_evidence: list[dict[str, Any]] = Field(default_factory=list)
    counter_evidence: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)
    scope: str = 'consolidated'
    financial_value_status: str = 'EXTRACTED_NOT_MANUALLY_VERIFIED'
    independent_recalculation: dict[str, Any] = Field(default_factory=dict)
    gate_decisions: list[dict[str, Any]] = Field(default_factory=list)
    verifier_tool_trace: list[dict[str, Any]] = Field(default_factory=list)
    restatement: dict[str, Any] | None = None
    causal_analysis: dict[str, Any] | None = None


# --------------------------------------------------------------------------- #
# Gates and reflection
# --------------------------------------------------------------------------- #

class GateCheck(BaseModel):
    model_config = ConfigDict(extra='forbid')

    check: str
    ok: bool
    detail: str = ''


class GateOutcome(BaseModel):
    model_config = ConfigDict(extra='forbid')

    gate: Literal['INVESTIGATION_AUTHORIZATION', 'CLAIM_VERIFICATION_AUTHORIZATION']
    subject_id: str
    decision: GateDecision
    checks: list[GateCheck] = Field(default_factory=list)
    reasons: list[str] = Field(default_factory=list)

    @property
    def failed_checks(self) -> list[str]:
        return [c.check for c in self.checks if not c.ok]


class ReflectionRecord(BaseModel):
    """Deterministic information-gain accounting for one reflection round."""

    model_config = ConfigDict(extra='forbid')

    round: int
    new_valid_evidence: list[str] = Field(default_factory=list)
    newly_resolved_issues: list[str] = Field(default_factory=list)
    new_contradictions: list[str] = Field(default_factory=list)
    hypothesis_revisions: list[dict[str, Any]] = Field(default_factory=list)
    tool_duplication_count: int = 0
    failed_investigation_actions: list[dict[str, Any]] = Field(default_factory=list)
    verification_status_changes: list[dict[str, Any]] = Field(default_factory=list)
    remaining_uncertainty: list[str] = Field(default_factory=list)
    recommended_next_action: str = ''
    information_gain_class: InformationGainClass = 'NONE'
    information_gain_score: int = 0
    continue_decision: Literal['CONTINUE', 'STOP_OBJECTIVES_MET', 'STOP_DIMINISHING',
                               'STOP_NO_ACTION', 'STOP_NO_GAIN',
                               'STOP_BUDGET'] = 'CONTINUE'
    reason: str = ''
