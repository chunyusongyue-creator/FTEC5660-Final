# Evidence Ledger Integration

## Owner

Member 1 supplies data and evidence.
Member 3 implements the evidence ledger and UI.

## Evidence Provenance

Preserve the following information when available:

- Company identifier
- Filing identifier
- Source identifier
- Publication date
- Report year
- Financial fact year
- Page number
- Original evidence text
- Financial metric
- Reporting scope
- Original financial value
- Original unit
- Normalized value
- Retrieval score
- Research cutoff date

These are logical ledger fields, not a guarantee
that every tool returns all fields directly.

## Integration Rules

- Use source_id to link evidence to financial facts.
- Use filing_id to identify the original disclosure.
- Keep report year separate from financial fact year.
- Preserve original units and normalized values.
- Preserve before/after evidence for disclosure changes.
- Never display future evidence relative to as_of_date.
- Do not treat retrieval scores as verification confidence.
- Distinguish REVIEW_REQUIRED from confirmed errors.
- Missing evidence must remain explicitly missing.

## Evidence Flow

Data Engine
  -> Financial Tools
  -> Research Agent
  -> Claim Verifier
  -> Evidence Ledger
  -> Research Report / UI

## Integration Status

Financial tool JSON serialization has been tested.
Actual UI and verifier integration remain pending.
