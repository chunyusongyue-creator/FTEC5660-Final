"""The only place the AI forecast investigation calls a language model.

It reuses the existing DeepSeek client and tool registry. It never fabricates a
proposal: without a key the call returns ``AI_NOT_CONFIGURED``, and every returned
proposal is still subject to the verifier in ``ai_assumptions``.

The caller supplies the exact workspace/review scope and, for uploaded data, the
reviewed snapshot filings. Offline replay never reaches this module.

AI-Assisted forecasting has its own completion budget and bounded retry policy.
Other callers of :class:`src.agentic.model.DeepSeek` keep their existing defaults.
"""
from __future__ import annotations

import json
import os
import re
import time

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


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(minimum, int(str(raw).strip()))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float, minimum: float = 0.0) -> float:
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return max(minimum, float(str(raw).strip()))
    except (TypeError, ValueError):
        return default


def forecast_budget_settings() -> dict:
    """Return the independent AI-Assisted forecast budget/retry configuration.

    Defaults are intentionally much larger than the shared 1,250-token investigation
    budget.  A deployment can lower/raise them for the selected provider model, but
    the logical attempts are capped at three as a safety invariant.
    """
    base = _env_int('DEEPSEEK_AI_FORECAST_MAX_TOKENS', 16384)
    retry = max(base, _env_int('DEEPSEEK_AI_FORECAST_RETRY_MAX_TOKENS', 32768))
    attempts = min(3, _env_int('DEEPSEEK_AI_FORECAST_MAX_ATTEMPTS', 3))
    backoff = _env_float('DEEPSEEK_AI_FORECAST_BACKOFF_SECONDS', 1.0)
    return {'max_tokens': base, 'retry_max_tokens': retry,
            'max_attempts': attempts, 'backoff_seconds': backoff}


def _safe_error(exc: BaseException) -> str:
    """Keep provider diagnostics useful without copying credentials into logs."""
    text = str(exc)
    text = re.sub(r'(?i)(authorization|api[_-]?key|bearer|token)\s*[:=]\s*\S+',
                  r'\1=[REDACTED]', text)
    text = re.sub(r'\bsk-[A-Za-z0-9_-]+\b', '[REDACTED]', text)
    message = f'{type(exc).__name__}: {text}'.strip()
    return message[:400]


def _failure(status: str, code: str, reason: str, *, retryable: bool,
             escalate: bool = False, backoff: bool = False) -> dict:
    return {'status': status, 'failure_code': code, 'reason': reason,
            'retryable': retryable, 'escalate': escalate, 'backoff': backoff}


def _usage_fields(client) -> dict:
    usage = getattr(client, 'last_usage', None)
    if not isinstance(usage, dict):
        return {'prompt_tokens': None, 'completion_tokens': None,
                'total_tokens': None, 'reasoning_tokens': None,
                'usage_available': False}
    prompt_tokens = usage.get('prompt_tokens')
    completion_tokens = usage.get('completion_tokens')
    total_tokens = usage.get('total_tokens')
    if total_tokens is None and prompt_tokens is not None and completion_tokens is not None:
        total_tokens = int(prompt_tokens or 0) + int(completion_tokens or 0)
    details = usage.get('completion_tokens_details') or {}
    reasoning_tokens = (details.get('reasoning_tokens')
                        if isinstance(details, dict) else None)
    if reasoning_tokens is None:
        reasoning_tokens = usage.get('reasoning_tokens')
    return {'prompt_tokens': prompt_tokens, 'completion_tokens': completion_tokens,
            'total_tokens': total_tokens, 'reasoning_tokens': reasoning_tokens,
            'usage_available': total_tokens is not None}


def _response_failure(answer, raw, finish_reason: str | None) -> dict | None:
    if finish_reason == 'length':
        return _failure(ai_assumptions.STATUS_OUTPUT_TRUNCATED,
                        'FINISH_REASON_LENGTH',
                        'The model stopped because the completion budget was exhausted '
                        '(finish_reason=length).',
                        retryable=True, escalate=True)
    if not isinstance(raw, str) or not raw.strip():
        return _failure(ai_assumptions.STATUS_EMPTY_RESPONSE, 'EMPTY_CONTENT',
                        'The provider returned no final answer content.', retryable=True)
    if not isinstance(answer, dict) or answer.get('parse_warning'):
        return _failure(ai_assumptions.STATUS_INVALID_JSON, 'INVALID_JSON',
                        'The provider response was not a complete valid JSON object.',
                        retryable=True)
    if finish_reason not in (None, 'stop'):
        return _failure(ai_assumptions.STATUS_AI_FAILED,
                        f'UNEXPECTED_FINISH_REASON_{finish_reason}',
                        f'The provider ended with finish_reason={finish_reason!r} '
                        'instead of a complete answer.', retryable=False)
    proposals = answer.get('proposals')
    if not isinstance(proposals, list):
        return _failure(ai_assumptions.STATUS_INVALID_SCHEMA, 'PROPOSALS_NOT_A_LIST',
                        'The structured answer is missing a proposals list.',
                        retryable=True)
    if any(not isinstance(item, dict) for item in proposals):
        return _failure(ai_assumptions.STATUS_INVALID_SCHEMA,
                        'PROPOSAL_ITEM_NOT_OBJECT',
                        'The proposals list contains a non-object item.', retryable=True)
    return None


def _exception_failure(exc: BaseException) -> dict:
    status_code = getattr(exc, 'status_code', None)
    name = type(exc).__name__
    text = f'{name} {_safe_error(exc)}'.lower()
    try:
        import openai
        if isinstance(exc, openai.APITimeoutError):
            return _failure(ai_assumptions.STATUS_API_TIMEOUT, 'API_TIMEOUT',
                            'The provider request timed out.', retryable=True,
                            backoff=True)
        if isinstance(exc, openai.APIConnectionError):
            return _failure(ai_assumptions.STATUS_PROVIDER_ERROR,
                            'API_CONNECTION_ERROR',
                            'The provider connection failed.', retryable=True,
                            backoff=True)
        if isinstance(exc, openai.RateLimitError):
            return _failure(ai_assumptions.STATUS_RATE_LIMITED, 'RATE_LIMITED',
                            'The provider rate-limited the request.', retryable=True,
                            backoff=True)
        if isinstance(exc, openai.InternalServerError):
            return _failure(ai_assumptions.STATUS_PROVIDER_ERROR,
                            'PROVIDER_SERVER_ERROR',
                            'The provider returned a recoverable server error.',
                            retryable=True, backoff=True)
        if isinstance(exc, (openai.AuthenticationError,
                            openai.PermissionDeniedError,
                            openai.BadRequestError,
                            openai.NotFoundError)):
            return _failure(ai_assumptions.STATUS_AI_FAILED,
                            'PROVIDER_REQUEST_REJECTED', _safe_error(exc),
                            retryable=False)
    except Exception:
        pass
    if isinstance(exc, TimeoutError) or 'timeout' in text:
        return _failure(ai_assumptions.STATUS_API_TIMEOUT, 'API_TIMEOUT',
                        'The provider request timed out.', retryable=True,
                        backoff=True)
    if status_code == 429 or 'ratelimit' in name.lower():
        return _failure(ai_assumptions.STATUS_RATE_LIMITED, 'RATE_LIMITED',
                        'The provider rate-limited the request.', retryable=True,
                        backoff=True)
    if status_code and 500 <= int(status_code) < 600:
        return _failure(ai_assumptions.STATUS_PROVIDER_ERROR,
                        'PROVIDER_SERVER_ERROR',
                        'The provider returned a recoverable server error.',
                        retryable=True, backoff=True)
    if 'connection' in name.lower() or 'connection' in text:
        return _failure(ai_assumptions.STATUS_PROVIDER_ERROR,
                        'API_CONNECTION_ERROR', 'The provider connection failed.',
                        retryable=True, backoff=True)
    return _failure(ai_assumptions.STATUS_AI_FAILED, 'AI_FAILED', _safe_error(exc),
                    retryable=False)


def _aggregate_usage(attempts: list[dict]) -> dict:
    def total(field):
        values = [item.get(field) for item in attempts
                  if isinstance(item.get(field), (int, float))
                  and not isinstance(item.get(field), bool)]
        return int(sum(values)) if values else None
    complete = bool(attempts) and all(item.get('usage_available') for item in attempts)
    known = any(isinstance(item.get('total_tokens'), (int, float))
                and not isinstance(item.get('total_tokens'), bool)
                for item in attempts)
    return {'usage_status': 'AVAILABLE' if complete else
            ('PARTIAL' if known else 'UNKNOWN'),
            'prompt_tokens': total('prompt_tokens'),
            'completion_tokens': total('completion_tokens'),
            'total_tokens': total('total_tokens')}


def run(company: str, mode: str, as_of: str, db_path, max_rounds: int = 2, *,
        workspace_id: str = 'default', execution_mode: str = ai_assumptions.EXECUTION_LIVE,
        source: str = ai_assumptions.SOURCE_LIVE, review_session_id: str | None = None,
        data_version=None, snapshot_hash: str | None = None,
        basis_hash: str | None = None, replay_session_id: str | None = None,
        proposal_db_path=None, source_fingerprint: str | None = None,
        evidence_filing_ids=None, base_payload: dict | None = None,
        base_assumptions: dict | None = None, overrides: dict | None = None,
        context_hash: str | None = None) -> dict:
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
    evidence_context, evidence_ids = _context(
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
              f'\nEvidence ids:\n{evidence_context}')

    settings = forecast_budget_settings()
    run_id = f'ai-{os.urandom(6).hex()}'
    attempts: list[dict] = []
    final_failure: dict | None = None
    success = None
    final_raw_response = None
    final_finish_reason = None
    final_provider_response_id = None
    final_provider_model = os.getenv('DEEPSEEK_MODEL', 'deepseek-flash')
    started = time.monotonic()
    budget = settings['max_tokens']
    client = None
    try:
        client = DeepSeek(max_retries=0)
    except Exception as exc:
        final_failure = _exception_failure(exc)
        final_failure = {**final_failure, 'status': ai_assumptions.STATUS_AI_FAILED}

    if client is not None:
        for attempt_number in range(1, settings['max_attempts'] + 1):
            attempt_started = time.monotonic()
            attempt = {'attempt': attempt_number, 'max_tokens': budget,
                       'finish_reason': None, 'prompt_tokens': None,
                       'completion_tokens': None, 'total_tokens': None,
                       'usage_status': 'UNKNOWN', 'reasoning_tokens': None,
                       'reasoning_present': False, 'elapsed_ms': 0,
                       'failure_code': None, 'retry_reason': None,
                       'provider_response_id': None, 'parse_ok': False}
            failure = None
            answer = None
            raw = None
            response_id = None
            try:
                answer = client.json(SYSTEM, prompt, max_tokens=budget)
                raw = getattr(client, 'last_raw_response', None)
                finish_reason = getattr(client, 'last_finish_reason', None)
                attempt.update({
                    'finish_reason': finish_reason,
                    'provider_response_id': getattr(client, 'last_response_id', None),
                    **_usage_fields(client),
                    'reasoning_present': bool(
                        getattr(client, 'last_reasoning_chars', 0) or
                        (_usage_fields(client).get('reasoning_tokens') or 0)),
                })
                if attempt.get('usage_available'):
                    attempt['usage_status'] = 'AVAILABLE'
                response_id = getattr(client, 'last_response_id', None)
                failure = _response_failure(answer, raw, finish_reason)
                if failure is None:
                    attempt['parse_ok'] = True
                final_finish_reason = finish_reason
                final_raw_response = raw
                final_provider_response_id = response_id
                final_provider_model = (getattr(client, 'last_response_model', None)
                                        or getattr(client, 'model', None)
                                        or final_provider_model)
            except Exception as exc:
                failure = _exception_failure(exc)
                attempt['finish_reason'] = None
            attempt['elapsed_ms'] = max(0, int((time.monotonic() - attempt_started) * 1000))
            if failure is not None:
                attempt['failure_code'] = failure['failure_code']
            attempts.append(attempt)
            if failure is None:
                success = answer
                final_failure = None
                break
            final_failure = failure
            if not failure.get('retryable') or attempt_number >= settings['max_attempts']:
                break
            attempt['retry_reason'] = failure['failure_code']
            if failure.get('escalate'):
                budget = max(budget, settings['retry_max_tokens'])
            if failure.get('backoff'):
                delay = min(8.0, settings['backoff_seconds'] * (2 ** (attempt_number - 1)))
                if delay > 0:
                    time.sleep(delay)

    elapsed_total_ms = max(0, int((time.monotonic() - started) * 1000))
    usage = _aggregate_usage(attempts)
    if success is not None:
        try:
            result = ai_assumptions.build(
                company, as_of, mode, db_path, success['proposals'],
                run_id=run_id, workspace_id=workspace_id,
                execution_mode=execution_mode, source=source,
                review_session_id=review_session_id, data_version=data_version,
                snapshot_hash=snapshot_hash, basis_hash=basis_hash,
                replay_session_id=replay_session_id, proposal_db_path=proposal_db_path,
                source_fingerprint=source_fingerprint,
                evidence_filing_ids=evidence_filing_ids, base_payload=base_payload,
                base_assumptions=base_assumptions, overrides=overrides,
                empty_status=ai_assumptions.STATUS_NO_PROPOSALS)
            if result.get('status') == ai_assumptions.STATUS_NO_PROPOSALS:
                result['reason'] = ('The model returned a complete response with no '
                                    'forecast-assumption proposals.')
            elif result.get('status') == 'ALL_REJECTED':
                result['reason'] = ('All proposed assumptions were rejected by structural '
                                    'or evidence validation.')
        except Exception as exc:
            final_failure = _failure(ai_assumptions.STATUS_AI_FAILED,
                                     'PROPOSAL_VALIDATION_FAILED',
                                     'The structured answer could not be validated: '
                                     + _safe_error(exc), retryable=False)
            result = {'status': final_failure['status'],
                      'reason': final_failure['reason'], 'proposals': []}
    else:
        if final_failure is None:
            final_failure = _failure(ai_assumptions.STATUS_AI_FAILED, 'NO_ATTEMPT',
                                     'No AI forecast attempt was executed.', retryable=False)
        result = {'status': final_failure['status'],
                  'reason': final_failure['reason'], 'proposals': []}

    provider_model = (getattr(client, 'last_response_model', None)
                      if client is not None else None) or final_provider_model
    prompt_record = (getattr(client, 'last_request', None) if client is not None else None) or prompt
    try:
        ai_assumptions.record_run_usage(
            proposal_db_path or db_path, run_id=run_id, company=company, mode=mode,
            as_of=as_of, workspace_id=workspace_id, execution_mode=execution_mode,
            source=source, model_version=ai_assumptions.PROMPT_VERSION,
            provider_model=provider_model,
            prompt_version=ai_assumptions.PROMPT_VERSION,
            prompt=prompt_record, raw_response=final_raw_response,
            provider_response_id=final_provider_response_id,
            finish_reason=final_finish_reason, prompt_tokens=usage['prompt_tokens'],
            completion_tokens=usage['completion_tokens'],
            total_tokens=usage['total_tokens'], usage_status=usage['usage_status'],
            requests=len(attempts), basis_hash=basis_hash,
            review_session_id=review_session_id, data_version=data_version,
            snapshot_hash=snapshot_hash, replay_session_id=replay_session_id,
            source_fingerprint=source_fingerprint, context_hash=context_hash,
            attempts=attempts, final_status=result.get('status'),
            elapsed_ms=elapsed_total_ms)
    except Exception as exc:  # run metadata must not hide a valid proposal response
        result['usage_record_error'] = str(exc)[:200]

    result.update({
        'run_id': run_id,
        'tokens': usage['total_tokens'] if usage['usage_status'] != 'UNKNOWN' else None,
        'requests': len(attempts),
        'usage_status': usage['usage_status'],
        'prompt_tokens': usage['prompt_tokens'],
        'completion_tokens': usage['completion_tokens'],
        'provider_model': provider_model,
        'evidence_ids_available': len(evidence_ids),
        'finish_reason': final_finish_reason,
        'attempts': attempts,
        'attempt_count': len(attempts),
        'elapsed_ms': elapsed_total_ms,
        'context_hash': context_hash,
        'failure_code': (final_failure or {}).get('failure_code'),
    })
    return result
