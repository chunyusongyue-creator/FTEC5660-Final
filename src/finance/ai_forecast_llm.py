"""The only place the AI forecast investigation calls a language model.

It reuses the existing DeepSeek client and tool registry. It never fabricates a
proposal: without a key the call returns ``AI_NOT_CONFIGURED``, and every returned
proposal is still subject to the verifier in ``ai_assumptions``.
"""
from __future__ import annotations

import json
import os

from . import ai_assumptions, anchor as anchor_module, modes, statements

SYSTEM = '''You are a financial research analyst. Using only the disclosed filings provided,
propose forecast assumptions for the drivers listed. Return one JSON object:
{"proposals":[{"driver":"revenue_growth","year":2025,"proposed":0.05,
"direction":"UP","rationale":"...","evidence_ids":["<filing>#p<page>"],
"filing_id":"...","page":123,"published_at":"YYYY-MM-DD",
"accounting_basis":"CONSOLIDATED","confidence":"MEDIUM"}]}
Rules: cite only evidence ids from the provided list; never invent ids; never use
information published after the research date; if you cannot support a driver, omit it.
'''


def _context(company: str, as_of: str, db_path) -> tuple[str, list[str]]:
    evidence = ai_assumptions.evidence_index(company, as_of, db_path)
    lines = []
    for key, item in sorted(evidence.items())[:120]:
        lines.append(f"{key} | {item['field']} | {item['value']} | "
                     f"published {item['published_at']}")
    return '\n'.join(lines), sorted(evidence)


def run(company: str, mode: str, as_of: str, db_path, max_rounds: int = 2) -> dict:
    if not (os.environ.get('DEEPSEEK_API_KEY') or '').strip():
        return {'status': ai_assumptions.STATUS_NOT_CONFIGURED,
                'reason': 'No DEEPSEEK_API_KEY is configured; the traditional model '
                          'remains available and no AI proposal was generated'}
    from ..agentic.model import DeepSeek
    client = DeepSeek()
    context, evidence_ids = _context(company, as_of, db_path)
    resolved = anchor_module.resolve(company, as_of, db_path, mode)
    projection = ([modes.DEMO_TARGET_YEAR, modes.DEMO_TARGET_YEAR + 1,
                   modes.DEMO_TARGET_YEAR + 2] if modes.is_fixed_demo(mode)
                  else modes.forward_years(int(resolved.get('fiscal_year') or 0)))
    prompt = (f'Company {company}. Research date {as_of}. Drivers allowed: '
              f'{", ".join(ai_assumptions.ALLOWED_DRIVERS)}. Forecast years: '
              f'{projection}.\nEvidence ids:\n{context}')
    try:
        answer = client.json(SYSTEM, prompt)
    except Exception as exc:  # provider failure must not corrupt the traditional model
        return {'status': 'AI_FAILED', 'reason': str(exc)[:300], 'proposals': []}
    proposals = answer.get('proposals') or []
    result = ai_assumptions.build(company, as_of, mode, db_path, proposals,
                                  run_id=f'ai-{os.urandom(6).hex()}')
    result['tokens'] = client.tokens
    result['requests'] = client.requests
    result['evidence_ids_available'] = len(evidence_ids)
    return result
