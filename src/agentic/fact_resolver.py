"""Unified point-in-time financial fact read layer.

The bundled research database deliberately stores only seven indexed metrics in
``facts``.  The review/modelling pipeline needs the full statement line items, which
are extracted deterministically from the original PDFs by
:mod:`src.finance.statements`.  Historically the two layers were read by different
modules (company research used only the seven metrics; review used the full
statements), which made the company page look incomplete and forced it to declare
balance-sheet and cash-flow reconciliation untestable.

This module is the single read-only adapter over both existing stores.  It does not
create a parallel database and never writes to the research database.  Every fact
carries:

* company, fiscal year, accounting scope, PIT publication date and filing version;
* unit and raw value where the source store has one;
* status ``AVAILABLE`` or ``MISSING`` (never zero for an unknown value);
* value basis: original disclosure, PIT-selected disclosure, or a restated
  comparative published in a later annual report;
* verification status (machine extracted, not manually approved) and source ids.

The three layers are intentionally kept separate:

``original``
    The year's own annual report, i.e. the original disclosure. This is the
    authoritative source for that fiscal year and the only layer used for
    "as originally reported" analysis.
``selected``
    The filing selected by the existing PIT logic for the seven indexed metrics.
    A later correction with complete facts may be selected; this is the effective
    PIT view used by the legacy screening path.
``restatements``
    The comparative column of the *next* annual report. It is recorded next to the
    original value, never overwriting it, because a cross-year trend should use one
    consistent accounting basis and the choice must be visible.
"""
from __future__ import annotations

from . import finance
from ..finance import completeness, statements

SCOPE_CONSOLIDATED = 'CONSOLIDATED'
STATUS_AVAILABLE = 'AVAILABLE'
STATUS_MISSING = 'MISSING'
VALUE_ORIGINAL = 'ORIGINAL_DISCLOSURE'
VALUE_SELECTED = 'PIT_SELECTED_DISCLOSURE'
VALUE_RESTATED = 'RESTATED_COMPARATIVE'
VERIFICATION = 'MACHINE_EXTRACTED_NOT_MANUALLY_VERIFIED'


def _year(value) -> int:
    return int(value)


def _statement_fact(company: str, year: int, field: str, meta: dict | None,
                    value, filing: dict | None) -> dict:
    filing = filing or {}
    meta = meta or {}
    available = value is not None
    return {
        'company_id': company,
        'metric': field,
        'fiscal_year': year,
        'value': value,
        'unit': statements.UNIT,
        'accounting_scope': SCOPE_CONSOLIDATED,
        'status': STATUS_AVAILABLE if available else STATUS_MISSING,
        'value_basis': VALUE_ORIGINAL,
        'verification_status': VERIFICATION,
        'filing_id': meta.get('filing_id') or filing.get('filing_id'),
        'published_at': meta.get('published_at') or filing.get('published_at'),
        'disclosure_version': meta.get('filing_id') or filing.get('filing_id'),
        'data_version': 1,
        'statement': meta.get('statement'),
        'page': meta.get('page'),
        'source_id': meta.get('source_id'),
        'source_row': meta.get('row'),
        'label': meta.get('label'),
        'prior_value': meta.get('prior_value'),
        'match_mode': meta.get('match_mode'),
        'alternatives': list(meta.get('alternatives') or []),
    }


def _selected_fact(company: str, year: int, metric: str, row: dict | None) -> dict:
    row = row or {}
    value = row.get('value')
    available = value is not None
    return {
        'company_id': company,
        'metric': metric,
        'fiscal_year': year,
        'value': value,
        'raw_value': row.get('raw_value'),
        'unit': row.get('unit') or statements.UNIT,
        'accounting_scope': str(row.get('scope') or 'consolidated').upper(),
        'status': STATUS_AVAILABLE if available else STATUS_MISSING,
        'value_basis': VALUE_SELECTED,
        'verification_status': VERIFICATION,
        'filing_id': row.get('filing_id'),
        'published_at': row.get('published_at'),
        'disclosure_version': row.get('filing_id'),
        'data_version': 1,
        'page': row.get('page'),
        'source_id': row.get('source_id'),
        'report_year': row.get('report_year'),
    }


def _restatements(company: str, periods: list[dict]) -> list[dict]:
    """Comparative columns of the next annual report, kept beside the original."""
    by_year = {period['year']: period for period in periods}
    rows: list[dict] = []
    for year in sorted(by_year):
        following = by_year.get(year + 1)
        if not following:
            continue
        current = by_year[year]
        for metric, original in current['facts'].items():
            if original['status'] != STATUS_AVAILABLE:
                continue
            later = following['facts'].get(metric) or {}
            restated = later.get('prior_value')
            if restated is None or later.get('status') != STATUS_AVAILABLE:
                continue
            if float(restated) == float(original['value']):
                continue
            rows.append({
                'company_id': company,
                'metric': metric,
                'fiscal_year': year,
                'original_value': original['value'],
                'restated_value': restated,
                'difference': round(float(restated) - float(original['value']), 6),
                'value_basis': VALUE_RESTATED,
                'original_filing_id': original.get('filing_id'),
                'restating_filing_id': later.get('filing_id'),
                'restating_published_at': later.get('published_at'),
                'original_source_id': original.get('source_id'),
                'restating_source_id': later.get('source_id'),
                'reason': ('Comparative column of the later annual report; the original '
                           'disclosure is preserved and never overwritten.'),
            })
    return rows


def resolve(company: str, as_of_date: str, years, path=None) -> dict:
    """Resolve full statement facts for ``years`` at one explicit PIT.

    ``path`` is the read-only research/workspace database.  Companies, periods,
    scope and publication dates are explicit in the result; nothing is inferred
    from "today".
    """
    finance.check_date(as_of_date)
    path = path or finance.DATA_DB
    wanted = sorted({_year(year) for year in years})
    periods: list[dict] = []
    for year in wanted:
        original = statements.load_year(company, year, path, as_of=as_of_date)
        selected = finance.period_facts(company, year, as_of_date, path=path)
        filing = original.get('filing')
        facts = {
            field: _statement_fact(company, year, field,
                                   (original.get('fields') or {}).get(field),
                                   (original.get('values') or {}).get(field), filing)
            for field in statements.FIELDS
        }
        selected_facts = {
            metric: _selected_fact(company, year, metric,
                                   (selected.get('facts') or {}).get((year, metric)))
            for metric in finance.METRICS
        }
        missing = [field for field, fact in facts.items()
                   if fact['status'] == STATUS_MISSING]
        periods.append({
            'year': year,
            'filing': filing,
            'filing_id': (filing or {}).get('filing_id'),
            'published_at': (filing or {}).get('published_at'),
            'selected_filing': selected.get('filing'),
            'facts': facts,
            'selected_facts': selected_facts,
            'missing': missing,
            'available': len(facts) - len(missing),
            'total': len(facts),
            'errors': list(original.get('errors') or []),
        })
    restatements = _restatements(company, periods)
    missing_anywhere = sorted({field for period in periods for field in period['missing']})
    required_model = set(completeness.REQUIRED_FIELDS)
    required_missing = sorted(set(missing_anywhere) & required_model)
    optional_missing = sorted(set(missing_anywhere) - required_model)
    return {
        'company_id': company,
        'company_name': finance.company_name(company),
        'as_of_date': as_of_date,
        'accounting_scope': SCOPE_CONSOLIDATED,
        'years': wanted,
        'periods': periods,
        'restatements': restatements,
        'field_count': len(statements.FIELDS),
        'missing_anywhere': missing_anywhere,
        'coverage': {
            'field_count': len(statements.FIELDS),
            'available': {str(period['year']): period['available'] for period in periods},
            'total': {str(period['year']): period['total'] for period in periods},
            'all_available': not required_missing,
            'all_fields_available': not missing_anywhere,
            'required_missing_anywhere': required_missing,
            'optional_missing_anywhere': optional_missing,
        },
        'rules': [
            'Only filings published on or before as_of_date are visible.',
            'Missing values are MISSING; they are never replaced with zero.',
            'Original disclosure values are never overwritten by a later restatement.',
            'Restated comparatives are recorded separately with both filing ids.',
            'Machine-extracted facts are not manually approved and cannot be used as '
            'Verified Wiki knowledge.',
            'Formal modelling must use a human-accepted review snapshot instead of this '
            'research read path.',
        ],
    }


def reconciliation(company: str, as_of_date: str, years, path=None) -> list[dict]:
    """Deterministic identity checks over the full statement layer.

    Returns one row per testable/not-testable identity.  A missing required field is
    ``NOT_TESTABLE``; a present but non-tying set is ``FAIL`` and is never silently
    balanced by a plug.
    """
    return reconciliation_from_resolved(resolve(company, as_of_date, years, path=path))


def _average(begin, end):
    if begin is None or end is None:
        return None
    return (float(begin) + float(end)) / 2.0


def _ratio(value, formula: str, inputs: dict, *, unit='ratio', note=None) -> dict:
    if value is None:
        return {'value': None, 'status': 'NOT_TESTABLE', 'unit': unit,
                'formula': formula, 'inputs': inputs, 'note': note}
    return {'value': value, 'status': 'PASS', 'unit': unit, 'formula': formula,
            'inputs': inputs, 'note': note}


def financial_ratios(company: str, as_of_date: str, years, path=None) -> dict:
    """PIT-aware ratios over the full statement layer.

    Average-balance ratios require the opening balance from the prior fiscal year.
    When it is not visible at the PIT, the ratio is ``NOT_TESTABLE`` rather than
    silently using the closing balance as if it were an average.
    """
    wanted = sorted({int(year) for year in years})
    if not wanted:
        return {'as_of_date': as_of_date, 'years': [], 'periods': []}
    extended = resolve(company, as_of_date, [min(wanted) - 1, *wanted], path=path)
    by_year = {period['year']: period for period in extended['periods']}

    def fact(year, metric):
        row = (by_year.get(year, {}).get('facts') or {}).get(metric) or {}
        return row.get('value') if row.get('status') == STATUS_AVAILABLE else None

    periods = []
    for year in wanted:
        values = {metric: fact(year, metric) for metric in statements.FIELDS}
        prior = {metric: fact(year - 1, metric) for metric in statements.FIELDS}
        revenue = values.get('revenue')
        cogs = values.get('cogs')
        cogs_abs = -cogs if cogs is not None else None
        net_profit = values.get('net_profit')
        net_profit_parent = values.get('net_profit_parent')
        cfo = values.get('cfo')
        capex = values.get('capex')
        capex_abs = -capex if capex is not None and capex < 0 else capex
        assets = values.get('total_assets')
        equity_parent = values.get('equity_parent')
        liabilities = values.get('total_liabilities')
        current_assets = values.get('current_assets')
        current_liabilities = values.get('current_liabilities')
        inventory = values.get('inventory')
        ar = values.get('accounts_receivable')
        ap = values.get('accounts_payable')
        avg_assets = _average(prior.get('total_assets'), assets)
        avg_equity_parent = _average(prior.get('equity_parent'), equity_parent)
        avg_ar = _average(prior.get('accounts_receivable'), ar)
        avg_inventory = _average(prior.get('inventory'), inventory)
        avg_ap = _average(prior.get('accounts_payable'), ap)

        def div(numerator, denominator):
            if numerator is None or denominator in (None, 0):
                return None
            return numerator / denominator

        roa = div(net_profit, avg_assets)
        roe = div(net_profit_parent, avg_equity_parent)
        op_margin = div(values.get('operating_profit'), revenue)
        debt_ratio = div(liabilities, assets)
        current_ratio = div(current_assets, current_liabilities)
        quick_ratio = (div((current_assets - inventory)
                           if None not in (current_assets, inventory) else None,
                           current_liabilities))
        ar_turn = div(revenue, avg_ar)
        inv_turn = div(cogs_abs, avg_inventory)
        ap_turn = div(cogs_abs, avg_ap)
        ar_days = div(365.0, ar_turn)
        inv_days = div(365.0, inv_turn)
        ap_days = div(365.0, ap_turn)
        ccc = (ar_days + inv_days - ap_days
               if None not in (ar_days, inv_days, ap_days) else None)
        fcf = (cfo - capex_abs if None not in (cfo, capex_abs) else None)
        capex_ratio = div(capex_abs, revenue)
        missing = [metric for metric, value in values.items() if value is None]

        periods.append({
            'year': year,
            'filing_id': (by_year.get(year) or {}).get('filing_id'),
            'published_at': (by_year.get(year) or {}).get('published_at'),
            'missing_fields': missing,
            'ratios': {
                'roa': _ratio(roa, 'net_profit / average(total_assets)',
                              {'net_profit': net_profit,
                               'average_total_assets': avg_assets},
                              note='Average uses the prior visible year-end and current year-end.'),
                'roe': _ratio(roe, 'net_profit_parent / average(equity_parent)',
                              {'net_profit_parent': net_profit_parent,
                               'average_equity_parent': avg_equity_parent},
                              note='Parent net profit matches parent equity, avoiding NCI mix.'),
                'operating_margin': _ratio(op_margin, 'operating_profit / revenue',
                                           {'operating_profit': values.get('operating_profit'),
                                            'revenue': revenue}),
                'debt_ratio': _ratio(debt_ratio, 'total_liabilities / total_assets',
                                     {'total_liabilities': liabilities,
                                      'total_assets': assets}),
                'current_ratio': _ratio(current_ratio,
                                        'current_assets / current_liabilities',
                                        {'current_assets': current_assets,
                                         'current_liabilities': current_liabilities}),
                'quick_ratio': _ratio(
                    quick_ratio, '(current_assets - inventory) / current_liabilities',
                    {'current_assets': current_assets, 'inventory': inventory,
                     'current_liabilities': current_liabilities},
                    note='Quick assets exclude inventory only; no other adjustments.'),
                'receivable_turnover': _ratio(
                    ar_turn, 'revenue / average(accounts_receivable)',
                    {'revenue': revenue, 'average_accounts_receivable': avg_ar},
                    unit='times'),
                'receivable_days': _ratio(ar_days, '365 / receivable_turnover',
                                          {'receivable_turnover': ar_turn}, unit='days'),
                'inventory_turnover': _ratio(
                    inv_turn, 'abs(cogs) / average(inventory)',
                    {'cogs': cogs, 'average_inventory': avg_inventory}, unit='times'),
                'inventory_days': _ratio(inv_days, '365 / inventory_turnover',
                                         {'inventory_turnover': inv_turn}, unit='days'),
                'payable_turnover': _ratio(
                    ap_turn, 'abs(cogs) / average(accounts_payable)',
                    {'cogs': cogs, 'average_accounts_payable': avg_ap}, unit='times',
                    note='APPROXIMATE_PURCHASES_COGS: purchases are proxied by cost of sales.'),
                'payable_days': _ratio(ap_days, '365 / payable_turnover',
                                       {'payable_turnover': ap_turn}, unit='days',
                                       note='APPROXIMATE_PURCHASES_COGS.'),
                'cash_conversion_cycle': _ratio(
                    ccc, 'receivable_days + inventory_days - payable_days',
                    {'receivable_days': ar_days, 'inventory_days': inv_days,
                     'payable_days': ap_days}, unit='days'),
                'free_cash_flow': _ratio(
                    fcf, 'operating_cash_flow - abs(capex)',
                    {'operating_cash_flow': cfo, 'capex': capex}),
                'capex_to_revenue': _ratio(capex_ratio, 'abs(capex) / revenue',
                                           {'capex': capex, 'revenue': revenue}),
            },
        })
    return {'company_id': company, 'as_of_date': as_of_date, 'years': wanted,
            'periods': periods,
            'rules': [
                'Average-balance ratios require the prior visible year-end; otherwise NOT_TESTABLE.',
                'Payable turnover uses cost of sales as a purchases proxy and is labelled approximate.',
                'No missing input is replaced by zero.',
            ]}



def reconciliation_from_resolved(resolved: dict) -> list[dict]:
    """Reconciliation over an already-resolved fact payload (no second PDF read)."""
    results: list[dict] = []
    for period in resolved['periods']:
        year = period['year']
        facts = period['facts']

        def value(metric):
            fact = facts.get(metric) or {}
            return fact.get('value') if fact.get('status') == STATUS_AVAILABLE else None

        def sources(*metrics):
            return [facts[m]['source_id'] for m in metrics
                    if (facts.get(m) or {}).get('source_id')]

        assets, liabilities, equity = (value('total_assets'),
                                       value('total_liabilities'), value('total_equity'))
        if None in (assets, liabilities, equity):
            results.append({
                'id': f'balance_sheet_{year}', 'category': 'FORMAL_RECONCILIATION', 'dimension': 'ACCOUNTING_RECONCILIATION',
                'year': year, 'status': 'NOT_TESTABLE',
                'description': 'Assets = liabilities + equity',
                'required_additional_fields': [m for m, v in
                    (('total_assets', assets), ('total_liabilities', liabilities),
                     ('total_equity', equity)) if v is None],
                'source_ids': [], 'assessment': 'Missing statement fields; no conclusion.'})
        else:
            residual = float(assets) - float(liabilities) - float(equity)
            results.append({
                'id': f'balance_sheet_{year}', 'category': 'FORMAL_RECONCILIATION', 'dimension': 'ACCOUNTING_RECONCILIATION',
                'year': year, 'status': 'PASS' if abs(residual) < 1 else 'FAIL',
                'description': 'Assets = liabilities + equity',
                'residual': residual, 'source_ids': sources(
                    'total_assets', 'total_liabilities', 'total_equity'),
                'assessment': ('The consolidated statement ties exactly.'
                               if abs(residual) < 1 else
                               'The statement does not tie; do not plug the difference.')})

        begin, end, cfo, cfi, cff = (value('cash_begin'), value('cash_end'),
                                     value('cfo'), value('cfi'), value('cff'))
        fx = value('fx_effect') or 0.0
        required = {'cash_begin': begin, 'cash_end': end, 'cfo': cfo,
                    'cfi': cfi, 'cff': cff}
        if any(item is None for item in required.values()):
            results.append({
                'id': f'cash_roll_forward_{year}', 'category': 'FORMAL_RECONCILIATION', 'dimension': 'ACCOUNTING_RECONCILIATION',
                'year': year, 'status': 'NOT_TESTABLE',
                'description': 'Beginning cash + net cash change = ending cash',
                'required_additional_fields': [name for name, item in required.items()
                                                if item is None],
                'source_ids': [], 'assessment': 'Missing statement fields; no conclusion.'})
        else:
            residual = (float(end) - float(begin)) - (
                float(cfo) + float(cfi) + float(cff) + float(fx))
            results.append({
                'id': f'cash_roll_forward_{year}', 'category': 'FORMAL_RECONCILIATION', 'dimension': 'ACCOUNTING_RECONCILIATION',
                'year': year, 'status': 'PASS' if abs(residual) < 1 else 'FAIL',
                'description': 'Beginning cash + net cash change = ending cash',
                'residual': residual,
                'source_ids': sources('cash_begin', 'cash_end', 'cfo', 'cfi', 'cff',
                                      'fx_effect'),
                'assessment': ('The cash-flow statement ties to the cash balances.'
                               if abs(residual) < 1 else
                               'Cash does not tie; inspect scope and FX treatment.')})

        results.append({
            'id': f'profit_to_equity_{year}', 'category': 'FORMAL_RECONCILIATION', 'dimension': 'ACCOUNTING_RECONCILIATION',
            'year': year, 'status': 'NOT_TESTABLE',
            'description': 'Profit-to-equity / retained earnings rollforward',
            'required_additional_fields': ['retained_earnings', 'dividends'],
            'source_ids': [],
            'assessment': ('Retained earnings and dividends are not extracted; this is '
                           'a data-completeness limit, not a failed reconciliation.')})
    return results

