"""The only place the AI forecast investigation calls a language model.

It reuses the existing DeepSeek client and tool registry. It never fabricates a
proposal: without a key the call returns ``AI_NOT_CONFIGURED``, and every returned
proposal is still subject to the verifier in ``ai_assumptions``.

The caller supplies the exact workspace/review scope and, for uploaded data, the
reviewed snapshot filings. Offline replay never reaches this module.
"""
from __future__ import annotations

import json
import os

from . import ai_assumptions, anchor as anchor_module, drivers, fundamentals, model, modes, statements

SYSTEM = '''You are a financial research analyst. Using only the disclosed filings provided,
propose forecast assumptions for the drivers listed. Return one JSON object:
{"proposals":[{"driver":"revenue_growth","year":2025,"proposed":0.05,
"direction":"UP","rationale":"...","evidence_ids":["<filing>#p<page>"],
"filing_id":"...","page":123,"published_at":"YYYY-MM-DD",
"accounting_basis":"CONSOLIDATED","confidence":"MEDIUM"}]}
Rules: cite only evidence ids from the provided list; never invent ids; never use
information published after the research date; if you cannot support a driver, omit it.
Use exactly the driver definitions below. Do not substitute a different numerator,
denominator or unit. In particular da_ratio = D&A / Revenue, NOT D&A / total assets.
Units: revenue_growth, margins, ratios and tax_rate are decimals (0.05 = 5%);
ar_days, inv_days and ap_days are days; net_debt_issue is an absolute CNY thousand
change, not a percentage.'''



def _context(company: str, as_of: str, db_path, *, evidence_filing_ids=None,
             years=None) -> tuple[str, list[str]]:
    evidence = ai_assumptions.evidence_index(
        company, as_of, db_path, filing_ids=evidence_filing_ids, years=years)
    lines = []
    for key, item in sorted(evidence.items())[:120]:
        lines.append(f"{key} | {item['field']} | {item['value']} | "
                     f"published {item['published_at']}")
    return '\n'.join(lines), sorted(evidence)


def run(company: str, mode: str, as_of: str, db_path, max_rounds: int = 2, *,
        workspace_id: str = 'default', execution_mode: str = ai_assumptions.EXECUTION_LIVE,
        source: str = ai_assumptions.SOURCE_LIVE, review_session_id: str | None = None,
        data_version=None, snapshot_hash: str | None = None,
        basis_hash: str | None = None, replay_session_id: str | None = None,
        proposal_db_path=None, source_fingerprint: str | None = None,
        evidence_filing_ids=None, base_payload: dict | None = None,
        base_assumptions: dict | None = None, overrides: dict | None = None) -> dict:
    if execution_mode == ai_assumptions.EXECUTION_REPLAY:
        return {'status': ai_assumptions.STATUS_REPLAY_ONLY, 'proposals': [],
                'reason': ('Offline replay reads the archived real run and never calls '
                           'the provider.')}
    if not (os.environ.get('DEEPSEEK_API_KEY') or '').strip():
        return {'status': ai_assumptions.STATUS_NOT_CONFIGURED,
                'reason': 'No DEEPSEEK_API_KEY is configured; the traditional model '
                          'remains available and no AI proposal was generated'}
    from ..agentic.model import DeepSeek
    if base_payload is None:
        base_payload = model.run(
            company, db_path, assumptions=base_assumptions, overrides=overrides,
            mode=mode, as_of=as_of)
    client = DeepSeek()
    context, evidence_ids = _context(
        company, as_of, db_path, evidence_filing_ids=evidence_filing_ids,
        years=base_payload.get('history_years'))
    projection = list(base_payload.get('forecast_years') or [])
    if not projection:
        resolved = anchor_module.resolve(company, as_of, db_path, mode)
        projection = ([modes.DEMO_TARGET_YEAR, modes.DEMO_TARGET_YEAR + 1,
                       modes.DEMO_TARGET_YEAR + 2] if modes.is_fixed_demo(mode)
                      else modes.forward_years(int(resolved.get('fiscal_year') or 0)))
    definition_lines = []
    for key in ai_assumptions.ALLOWED_DRIVERS:
        item = drivers.definition(key)
        if not item:
            continue
        definition_lines.append(
            f"- {key}: {item['formula']} | unit={item['unit']} | "
            f"range={item['bounds']} | {item['definition_en']}")
    fundamental_context = ''
    try:
        fundamental_analysis = fundamentals.compute(base_payload)
        fundamental_context = fundamentals.summary(
            fundamental_analysis,
            keys=('revenue_growth', 'gross_margin', 'operating_margin', 'ebit_margin',
                  'net_margin', 'roe', 'roic', 'economic_spread', 'current_ratio',
                  'debt_to_equity', 'interest_coverage', 'net_debt', 'fcf', 'fcff',
                  'dividend_payout_ratio', 'basic_eps', 'shares_outstanding', 'pe', 'pb',
                  'market_cap', 'ev_ebitda'))
    except Exception:
        fundamental_context = ''
    prompt = (f'Company {company}. Research date {as_of}. Forecast years: '
              f'{projection}.\nDriver definitions (mandatory):\n'
              + '\n'.join(definition_lines) +
              (f'\nReviewed-basis fundamental metrics (same final reviewed statements; '
               f'amounts CNY thousand unless labelled):\n{fundamental_context}'
               if fundamental_context else '') +
              f'\nEvidence ids:\n{context}')
    try:
        answer = client.json(SYSTEM, prompt)
    except Exception as exc:  # provider failure must not corrupt the traditional model
        return {'status': 'AI_FAILED', 'reason': str(exc)[:300], 'proposals': []}
    if not isinstance(answer, dict):
        return {'status': 'AI_FAILED',
                'reason': 'The provider returned a non-object response', 'proposals': []}
    proposals = answer.get('proposals') or []
    if not isinstance(proposals, list):
        return {'status': 'AI_FAILED',
                'reason': 'The provider returned a non-list proposals field',
                'proposals': []}
    run_id = f'ai-{os.urandom(6).hex()}'
    result = ai_assumptions.build(
        company, as_of, mode, db_path, proposals,
        run_id=run_id, workspace_id=workspace_id,
        execution_mode=execution_mode, source=source,
        review_session_id=review_session_id, data_version=data_version,
        snapshot_hash=snapshot_hash, basis_hash=basis_hash,
        replay_session_id=replay_session_id, proposal_db_path=proposal_db_path,
        source_fingerprint=source_fingerprint, evidence_filing_ids=evidence_filing_ids,
        base_payload=base_payload, base_assumptions=base_assumptions,
        overrides=overrides)
    usage = client.last_usage or {}
    prompt_tokens = usage.get('prompt_tokens') if isinstance(usage, dict) else None
    completion_tokens = usage.get('completion_tokens') if isinstance(usage, dict) else None
    total_tokens = usage.get('total_tokens') if isinstance(usage, dict) else None
    usage_status = ('AVAILABLE' if client.usage_available and not client.usage_missing
                    else 'PARTIAL' if client.usage_available else 'UNKNOWN')
    try:
        ai_assumptions.record_run_usage(
            proposal_db_path or db_path, run_id=run_id, company=company, mode=mode,
            as_of=as_of, workspace_id=workspace_id, execution_mode=execution_mode,
            source=source, model_version=ai_assumptions.PROMPT_VERSION,
            provider_model=client.last_response_model or client.model,
            prompt_version=ai_assumptions.PROMPT_VERSION,
            prompt=client.last_request or prompt, raw_response=client.last_raw_response,
            provider_response_id=client.last_response_id,
            finish_reason=client.last_finish_reason, prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens, total_tokens=total_tokens,
            usage_status=usage_status, requests=client.requests,
            basis_hash=basis_hash, review_session_id=review_session_id,
            data_version=data_version, snapshot_hash=snapshot_hash,
            replay_session_id=replay_session_id,
            source_fingerprint=source_fingerprint)
    except Exception as exc:  # run metadata must not hide a valid proposal response
        result['usage_record_error'] = str(exc)[:200]
    result['tokens'] = total_tokens if usage_status != 'UNKNOWN' else None
    result['requests'] = client.requests
    result['usage_status'] = usage_status
    result['prompt_tokens'] = prompt_tokens
    result['completion_tokens'] = completion_tokens
    result['provider_model'] = client.last_response_model or client.model
    result['evidence_ids_available'] = len(evidence_ids)
    return result
