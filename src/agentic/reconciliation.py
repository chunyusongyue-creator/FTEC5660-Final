"""Deterministic disclosure reconciliation: restatements and cash-flow drivers.

Two investigations live here, both driven only by primary-source text already
indexed from the original PDFs:

``investigate_restatement``
    Explains a cross-report difference in the same metric/fiscal year.  It looks
    for restatement / reclassification language in the *later* filing, tries to
    locate the authoritative note whose disclosed adjustment equals the observed
    difference, and checks the arithmetic (earlier value + disclosed adjustment
    == later value).  Only then is the difference ``EXPLAINED_DIFFERENCE``.

``cashflow_reconciliation``
    Parses the indirect-method reconciliation (``将净利润调节为经营活动现金流量``)
    from the cash-flow-statement notes, verifies that the line items sum to the
    reported operating cash flow, and decomposes the year-on-year change into
    named drivers.

Neither routine infers wrongdoing.  A difference is a reporting signal; an
unexplained difference is reported as ``UNRESOLVED_DISCLOSURE_CONFLICT`` rather
than being labelled an error.
"""
from __future__ import annotations

import re
from typing import Any

from . import finance

# --------------------------------------------------------------------------- #
# Vocabulary
# --------------------------------------------------------------------------- #

#: Language that indicates prior-period figures were re-presented.
RESTATEMENT_TERMS = (
    '经重列', '重列', '重述', '追溯调整', '追溯重述',
    '会计政策变更', '前期差错更正', '重分类',
)

#: Headings that introduce an authoritative adjustment note.
POLICY_NOTE_TERMS = (
    '重要会计政策变更', '会计政策变更', '前期差错更正',
    '追溯调整', '重分类',
)

#: Metric -> the Chinese account label(s) used in the statement notes.
METRIC_ACCOUNT_LABELS = {
    'revenue': ('营业收入', '营业总收入'),
    'cost_of_sales': ('营业成本', '营业总成本'),
    'net_profit': ('净利润',),
    'operating_cash_flow': ('经营活动产生的现金流量净额',),
    'accounts_receivable': ('应收账款',),
    'inventory': ('存货',),
    'total_assets': ('资产总计', '资产合计'),
}

#: Plausible counter-accounts for a reclassification, used only as descriptive
#: context; their presence is reported, never required for the arithmetic test.
COUNTER_ACCOUNTS = {
    'cost_of_sales': ('销售费用', '管理费用', '研发费用'),
    'revenue': ('其他业务收入', '主营业务收入'),
    'net_profit': ('利润总额', '所得税费用'),
}

UNIT_DIVISOR = {'元': 1.0, 'CNY': 1.0, '千元': 1e3, 'CNY_thousand': 1e3,
                '万元': 1e4, 'CNY_million': 1e6, '亿元': 1e8}

_AMOUNT = re.compile(r'[（(]?\s*-?\d[\d,]*(?:\.\d+)?\s*[)）]?')


def _num(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _fmt_units(amount: float) -> list[str]:
    """Comma-grouped and bare renderings of an amount, as filings print them."""
    try:
        whole = int(round(abs(amount)))
    except (OverflowError, ValueError):
        return []
    return [f'{whole:,}', str(whole)]


def _compact(text: str) -> str:
    return (text.replace(' ', '').replace('\u3000', '')
            .replace('\n', '').replace('\t', ''))


# --------------------------------------------------------------------------- #
# Restatement / reclassification investigation
# --------------------------------------------------------------------------- #

def _filing_row(filing_id: str, path) -> dict | None:
    try:
        with finance.dbconn(path) as db:
            row = db.execute('SELECT * FROM filings WHERE id=?', (filing_id,)).fetchone()
            return dict(row) if row else None
    except Exception:
        return None


def _filing_chunks(filing_id: str, path) -> list[dict]:
    try:
        with finance.dbconn(path) as db:
            return [dict(r) for r in db.execute(
                'SELECT source_id,filing_id,page,text FROM chunks WHERE filing_id=? ORDER BY page',
                (filing_id,))]
    except Exception:
        return []


def find_restatement_clues(filing_id: str, path=finance.DATA_DB) -> dict:
    """Locate re-presentation language anywhere in one filing."""
    occurrences = []
    for chunk in _filing_chunks(filing_id, path):
        text = chunk['text']
        found = [term for term in RESTATEMENT_TERMS if term in text]
        if not found:
            continue
        positions = [_compact(text).find(term) for term in found]
        best = min((p for p in positions if p >= 0), default=0)
        start = max(0, best - 120)
        occurrences.append({
            'source_id': chunk['source_id'],
            'filing_id': filing_id,
            'page': chunk['page'],
            'terms': found,
            'excerpt': _compact(text)[start:start + 320],
        })
    terms = sorted({t for o in occurrences for t in o['terms']})
    return {
        'filing_id': filing_id,
        'terms_found': terms,
        'occurrences': occurrences[:12],
        'occurrence_count': len(occurrences),
        'restatement_language_present': bool(occurrences),
    }


def _signed_adjustment(text: str, label: str, literals: list[str]) -> dict | None:
    """Sign of ``label``'s adjustment in a note, honouring accounting parentheses."""
    for line in text.splitlines():
        if label not in line:
            continue
        for literal in sorted(literals, key=len, reverse=True):
            if literal not in line:
                continue
            idx = line.find(literal)
            window = line[max(0, idx - 2): idx + len(literal) + 2]
            negative = ('(' in window and ')' in window) or ('（' in window and '）' in window) \
                or re.search(r'-\s*' + re.escape(literal), line) is not None
            return {'line': line.strip()[:240], 'literal': literal,
                    'signed': -1.0 if negative else 1.0}
    return None


def investigate_restatement(company: str, metric: str, financial_year: int,
                            as_of: str, path=finance.DATA_DB) -> dict:
    """Explain one cross-report difference using authoritative disclosure notes."""
    if metric not in finance.METRICS:
        raise ValueError('Unsupported metric')
    finance.check_date(as_of)
    comparison = finance.compare_versions(company, metric, financial_year, as_of, path)
    pending = [c for c in comparison['comparisons'] if c['status'] == 'REVIEW_REQUIRED']
    base = {
        'company': company,
        'metric': metric,
        'financial_year': financial_year,
        'as_of_date': as_of,
        'comparisons_found': len(comparison['comparisons']),
        'differences_found': len(pending),
        'limitations': [
            'A disclosed adjustment explains the number, not the business rationale '
            'behind it; management reasoning is reported separately.',
            'Detecting re-presentation language is not a finding of error or fraud.',
        ],
    }
    if not pending:
        return {**base, 'status': 'NOT_TESTABLE',
                'detail': 'No cross-report difference is visible at this cutoff.'}

    results = []
    for item in pending:
        before, after = item['before'], item['after']
        delta = _num(item.get('difference_cny'))
        unit = after.get('unit') or before.get('unit')
        divisor = UNIT_DIVISOR.get(unit or '', 0.0)
        delta_units = (delta / divisor) if delta is not None and divisor else None
        literals = _fmt_units(delta_units) if delta_units is not None else []
        later = _filing_row(after['filing_id'], path) or {}
        clues = find_restatement_clues(after['filing_id'], path)
        labels = METRIC_ACCOUNT_LABELS.get(metric, ())

        explanation = None
        for chunk in _filing_chunks(after['filing_id'], path):
            text = chunk['text']
            compact = _compact(text)
            if not any(lit in compact for lit in literals):
                continue
            heading = next((t for t in POLICY_NOTE_TERMS if t in text), None)
            label = next((lbl for lbl in labels if lbl in text), None)
            if not (heading and label):
                continue
            signed = _signed_adjustment(text, label, literals)
            if signed is None:
                continue
            counters = [c for c in COUNTER_ACCOUNTS.get(metric, ()) if c in text]
            explanation = {
                'source_id': chunk['source_id'],
                'filing_id': chunk['filing_id'],
                'page': chunk['page'],
                'published_at': later.get('published_at'),
                'note_heading': heading,
                'account_label': label,
                'matched_literal': signed['literal'],
                'sign': 'INCREASE' if signed['signed'] > 0 else 'DECREASE',
                'adjustment_in_disclosure_unit': signed['signed'] * abs(delta_units),
                'counter_accounts_present': counters,
                'matched_line': signed['line'],
                'excerpt': compact[max(0, compact.find(heading) - 40):][:700],
            }
            break

        arithmetic = None
        if explanation is not None:
            adjustment_cny = explanation['adjustment_in_disclosure_unit'] * divisor
            expected_after = (before['value'] or 0.0) + adjustment_cny
            tolerance = max(1.0, abs(after['value'] or 0.0) * 1e-9)
            arithmetic = {
                'earlier_value_cny': before['value'],
                'disclosed_adjustment_cny': finance.round_num(adjustment_cny),
                'expected_later_value_cny': finance.round_num(expected_after),
                'reported_later_value_cny': after['value'],
                'residual_cny': finance.round_num((after['value'] or 0.0) - expected_after),
                'reconciled': abs((after['value'] or 0.0) - expected_after) <= tolerance,
                'tolerance_cny': tolerance,
            }

        if arithmetic and arithmetic['reconciled']:
            status = 'EXPLAINED_DIFFERENCE'
            reason_status = 'DISCLOSED_AND_RECONCILED'
        elif clues['restatement_language_present']:
            status = 'UNRESOLVED_DISCLOSURE_CONFLICT'
            reason_status = ('DISCLOSED_NOT_RECONCILED' if explanation
                             else 'RESTATEMENT_LANGUAGE_WITHOUT_MATCHING_AMOUNT')
        else:
            status = 'INSUFFICIENT'
            reason_status = 'NOT_DISCLOSED'

        results.append({
            'status': status,
            'reason_status': reason_status,
            'metric': metric,
            'financial_year': financial_year,
            'earlier_filing': {'filing_id': before['filing_id'], 'source_id': before['source_id'],
                               'published_at': before.get('published_at'),
                               'value_cny': before['value'], 'unit': before.get('unit'),
                               'page': before.get('page')},
            'later_filing': {'filing_id': after['filing_id'], 'source_id': after['source_id'],
                             'published_at': later.get('published_at'),
                             'value_cny': after['value'], 'unit': unit,
                             'page': after.get('page')},
            'difference_cny': delta,
            'difference_in_disclosure_unit': finance.round_num(delta_units),
            'relative_difference': item.get('relative_change'),
            'clue': clues,
            'explanation': explanation,
            'arithmetic': arithmetic,
            'counter_evidence': (
                ['The later filing labels prior-period figures as re-presented, which '
                 'is consistent with a lawful restatement or reclassification rather '
                 'than an unexplained change.']
                if clues['restatement_language_present'] else
                ['No re-presentation language was located in the later filing.']),
        })

    worst = 'EXPLAINED_DIFFERENCE'
    order = ['EXPLAINED_DIFFERENCE', 'UNRESOLVED_DISCLOSURE_CONFLICT', 'INSUFFICIENT']
    for item in results:
        if order.index(item['status']) > order.index(worst):
            worst = item['status']
    return {**base, 'status': worst,
            'method': 'search later filing for restatement language, then match the '
                      'disclosed adjustment amount to the observed difference and '
                      'reconcile it arithmetically',
            'differences': results}


# --------------------------------------------------------------------------- #
# Cash-flow reconciliation (indirect method)
# --------------------------------------------------------------------------- #

CF_HEADINGS = ('将净利润调节为经营活动现金流量', '现金流量表补充资料')
CF_TOTAL_LABEL = '经营活动产生的现金流量净额'
CF_NET_PROFIT_LABEL = '净利润'


def _amounts_in_line(line: str) -> list[float]:
    """Right-hand numeric columns of a statement line, parentheses = negative."""
    values: list[float] = []
    for match in _AMOUNT.finditer(line):
        token = match.group(0)
        digits = re.sub(r'\D', '', token)
        # Financial statement amounts carry at least three digits; this filters
        # page numbers and note references such as "四(49)".
        if len(digits) < 3:
            continue
        try:
            value = float(token.replace(',', '').replace('（', '')
                          .replace('）', '').replace('(', '').replace(')', ''))
        except ValueError:
            continue
        if '-' in token or token.strip().startswith(('（', '(')):
            value = -abs(value)
        values.append(value)
    return values


def cashflow_reconciliation(company: str, year: int, as_of: str,
                            path=finance.DATA_DB) -> dict:
    """Parse and verify the indirect-method cash flow reconciliation."""
    finance.check_date(as_of)
    filings = finance.visible_filings(company, as_of, year=year, path=path)
    annual = [f for f in filings if f['kind'] in ('annual', 'correction')]
    if not annual:
        return {'status': 'NOT_TESTABLE', 'company': company, 'year': year,
                'as_of_date': as_of, 'detail': 'No filing visible at this cutoff.'}
    filing = annual[0]
    candidates = [c for c in _filing_chunks(filing['id'], path)
                  if any(h in c['text'] for h in CF_HEADINGS)]
    if not candidates:
        return {'status': 'NOT_TESTABLE', 'company': company, 'year': year,
                'as_of_date': as_of, 'filing_id': filing['id'],
                'detail': 'Cash-flow reconciliation note not found in the indexed text.'}

    for chunk in candidates:
        parsed = _parse_reconciliation(chunk['text'])
        if not parsed:
            continue
        total = parsed['total']
        net_profit = parsed['net_profit']
        adjustments = parsed['adjustments']
        if total is None or net_profit is None or not adjustments:
            continue
        # Column 0 is the current reporting year, column 1 the comparative year.
        current_sum = net_profit[0] + sum(a['values'][0] for a in adjustments
                                          if a['values'])
        prior_sum = (net_profit[1] + sum(a['values'][1] for a in adjustments
                                          if len(a['values']) > 1)
                     if len(net_profit) > 1 else None)
        tolerance = max(2.0, abs(total[0]) * 1e-9)
        identity_ok = abs(current_sum - total[0]) <= tolerance
        prior_ok = (prior_sum is not None and len(total) > 1
                    and abs(prior_sum - total[1]) <= max(2.0, abs(total[1]) * 1e-9))
        drivers = []
        for adj in adjustments:
            values = adj['values']
            delta = values[0] - values[1] if len(values) > 1 else None
            drivers.append({
                'label': adj['label'],
                'current_year': values[0],
                'prior_year': values[1] if len(values) > 1 else None,
                'change': delta,
            })
        drivers.sort(key=lambda d: abs(d['change'] or 0.0), reverse=True)
        ocf_change = total[0] - total[1] if len(total) > 1 else None
        return {
            'status': 'VERIFIED_TABLE' if identity_ok else 'UNVERIFIED_TABLE',
            'company': company,
            'year': year,
            'as_of_date': as_of,
            'filing_id': filing['id'],
            'source_id': chunk['source_id'],
            'page': chunk['page'],
            'published_at': filing['published_at'],
            'unit': 'disclosure unit of the filing (thousands of CNY for A-share annual reports)',
            'net_profit_columns': net_profit,
            'operating_cash_flow_columns': total,
            'adjustment_count': len(adjustments),
            'recomputed_current_year': finance.round_num(current_sum),
            'recomputed_prior_year': finance.round_num(prior_sum),
            'identity_current_year_ok': identity_ok,
            'identity_prior_year_ok': prior_ok,
            'tolerance': tolerance,
            'operating_cash_flow_change': finance.round_num(ocf_change),
            'drivers': drivers,
            'largest_driver': drivers[0] if drivers else None,
            'excerpt': chunk['text'][:1200],
            'limitations': [
                'The reconciliation is management-prepared; this verifies its '
                'internal arithmetic and traceability, not the underlying cash flows.',
                'Driver labels follow the filing text verbatim.',
            ],
        }
    return {'status': 'NOT_TESTABLE', 'company': company, 'year': year,
            'as_of_date': as_of, 'filing_id': filing['id'],
            'detail': 'Reconciliation note found but no line items could be parsed.'}


def _parse_reconciliation(text: str) -> dict | None:
    net_profit = None
    total = None
    adjustments = []
    started = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            continue
        values = _amounts_in_line(line)
        label = re.sub(r'[\d,()（）\s]', '', line)[:40]
        if CF_NET_PROFIT_LABEL in line and net_profit is None and values:
            net_profit = values[-2:] if len(values) >= 2 else values
            started = True
            continue
        if CF_TOTAL_LABEL in line and not total:
            total = values[-2:] if len(values) >= 2 else values
            continue
        if started and total is None and values and label:
            adjustments.append({'label': label, 'values': values[-2:]
                                if len(values) >= 2 else values})
        elif started and values and label and CF_TOTAL_LABEL not in line:
            adjustments.append({'label': label, 'values': values[-2:]
                                if len(values) >= 2 else values})
    if net_profit is None or total is None:
        return None
    return {'net_profit': net_profit, 'total': total, 'adjustments': adjustments}


# --------------------------------------------------------------------------- #
# Cash conversion analysis (regression case A)
# --------------------------------------------------------------------------- #

def cash_conversion_analysis(company: str, year: int, as_of: str,
                             path=finance.DATA_DB) -> dict:
    """Explain an operating-cash-flow divergence with verified statement drivers."""
    screen = finance.screen(company, year, as_of, path=path)
    growth = screen['growth']
    reconciliation = cashflow_reconciliation(company, year, as_of, path)
    revenue_growth = growth.get('revenue')
    cash_growth = growth.get('operating_cash_flow')
    profit_growth = growth.get('net_profit')
    divergence = (None if revenue_growth is None or cash_growth is None
                  else revenue_growth - cash_growth)
    values = screen['values']
    facts = {f['metric']: f for f in screen['facts'] if f['year'] == year}
    prior = {f['metric']: f for f in screen['facts'] if f['year'] == year - 1}
    balance_drivers = []
    for metric in ('accounts_receivable', 'inventory'):
        now, then = values.get(metric), (prior.get(metric) or {}).get('value')
        if now is None or then is None:
            continue
        balance_drivers.append({'metric': metric, 'current': now, 'prior': then,
                                'change': finance.round_num(now - then)})
    missing = [m for m in ('accounts_receivable', 'inventory')
               if values.get(m) is None]

    status = 'INSUFFICIENT'
    drivers = reconciliation.get('drivers') or []
    if reconciliation.get('status') == 'VERIFIED_TABLE' and drivers:
        status = 'PARTIALLY_VERIFIED_DRIVER'
    elif reconciliation.get('status') == 'VERIFIED_TABLE':
        status = 'INSUFFICIENT'
    return {
        'company': company,
        'year': year,
        'as_of_date': as_of,
        'revenue_growth': revenue_growth,
        'net_profit_growth': profit_growth,
        'operating_cash_flow_growth': cash_growth,
        'growth_divergence': finance.round_num(divergence),
        'divergence_detected': bool(divergence is not None and abs(divergence) >= 0.2),
        'numeric_status': 'SUPPORTED' if divergence is not None else 'INSUFFICIENT',
        'causal_status': status,
        'balance_sheet_drivers': balance_drivers,
        'cashflow_reconciliation': reconciliation,
        'top_cashflow_drivers': drivers[:5],
        'unavailable_fields': [
            'cash paid for goods and services (detail)',
            'changes in contract liabilities',
            'changes in operating payables as a balance (only the reconciliation '
            'line item is available)',
        ],
        'untestable_with_current_schema': (
            'A full indirect-method explanation requires the cash-flow statement '
            'supplement schedule; it is available in the filing text but not as '
            'structured fields.'),
        'missing_balance_sheet_metrics': missing,
        'interpretation': (
            'The divergence itself is a deterministic calculation. The named '
            'drivers below are verified only as arithmetic line items of the '
            'disclosed reconciliation; the business reason for the movement is '
            'not established by this analysis.'),
        'limitations': [
            'Driver attribution is an accounting decomposition, not a causal '
            'business explanation.',
            'Only seven structured financial fields exist; movement in payables, '
            'contract liabilities and non-recurring items is read from filing text.',
        ],
    }
