"""Financial data completeness: what the model actually needs, and what is missing.

The dependency graph below is derived from ``src/finance/model.py`` rather than from a
generic checklist:

* the forecast starts from the base-year balances (cash, cash equivalents,
  receivables, inventory, payables, equity, revenue) and rolls them forward;
* the ratio layer needs the income statement, D&A and CapEx;
* the DCF needs FCFF, which needs EBIT, the tax rate, D&A, CapEx and working capital;
* debt and operating liabilities are explicit buckets, so at least one component of
  each bucket must exist for the split to be meaningful.

Severity is graded, not uniform:

``REQUIRED``                the formula cannot be computed without it — blocking
``CONDITIONALLY_REQUIRED``  a formula degrades without it (a bucket aggregate, a
                            reconciliation input) — not blocking on its own
``OPTIONAL``                only improves disclosure or a secondary check
``NOT_APPLICABLE``          not part of this model at all

A missing value is never filled with zero, an average or a model guess.  It is
reported with the formula it blocks and the document that would resolve it.
"""
from __future__ import annotations

import datetime

from . import statements

YEARS = (2023, 2024, 2025)

#: field -> what breaks without it
REQUIRED_FIELDS: dict[str, list[str]] = {
    'revenue': ['forecast.revenue', 'ratios.gross_margin', 'dcf.fcff',
                'three_statement.income_statement'],
    'cogs': ['forecast.cogs', 'ratios.gross_margin', 'dcf.fcff'],
    'operating_profit': ['ratios.other_operating', 'forecast.ebit_core'],
    'profit_before_tax': ['forecast.pbt', 'ratios.tax_rate'],
    'income_tax': ['ratios.tax_rate', 'forecast.net_profit'],
    'net_profit': ['forecast.net_profit', 'cash_flow.cfo', 'equity.roll_forward'],
    'total_assets': ['balance_sheet.other_assets', 'balance_sheet.balance_check'],
    'total_liabilities': ['balance_sheet.unclassified_liabilities',
                          'balance_sheet.balance_check'],
    'total_equity': ['balance_sheet.equity', 'balance_sheet.balance_check'],
    'cash': ['balance_sheet.monetary_funds', 'dcf.net_debt'],
    'cash_end': ['cash_flow.cash_equivalents', 'cash_basis.difference'],
    'accounts_receivable': ['forecast.working_capital', 'cash_flow.cfo'],
    'inventory': ['forecast.working_capital', 'cash_flow.cfo'],
    'accounts_payable': ['forecast.working_capital', 'cash_flow.cfo'],
    'cfo': ['forecast.cfo', 'quality.cash_flow'],
    'capex': ['dcf.fcff', 'forecast.other_assets'],
    'da': ['dcf.fcff', 'forecast.other_assets'],
}

#: field groups where at least one member must exist
REQUIRED_GROUP: dict[str, tuple[tuple[str, ...], list[str]]] = {
    'debt': (('short_term_debt', 'current_portion_lt_debt', 'long_term_debt',
              'bonds_payable', 'lease_liability'),
             ['balance_sheet.debt', 'dcf.net_debt']),
    'opex': (('selling_expense', 'admin_expense', 'rd_expense'),
             ['ratios.opex_ratio', 'forecast.ebit_core']),
}

#: A reliable disclosed aggregate can substitute for an incomplete split.  The
#: model records the aggregate's field name in `debt_source` / `opex_source`.
GROUP_AGGREGATE_FALLBACKS = {
    'debt': ('total_interest_bearing_debt', 'total_debt', 'total_borrowings'),
    'opex': ('total_operating_expenses', 'operating_expenses'),
}

CONDITIONAL_FIELDS: dict[str, list[str]] = {
    'taxes_surcharges': ['ratios.other_operating'],
    'finance_income': ['ratios.net_finance'],
    'cfi': ['reconciliation.cash_roll_forward'],
    'cff': ['reconciliation.cash_roll_forward'],
    'cash_begin': ['reconciliation.cash_roll_forward'],
    'notes_payable': ['forecast.operating_other_liabilities'],
    'contract_liabilities': ['forecast.operating_other_liabilities'],
    'payroll_payable': ['forecast.operating_other_liabilities'],
    'taxes_payable': ['forecast.operating_other_liabilities'],
    'other_payables': ['forecast.operating_other_liabilities'],
}

OPTIONAL_FIELDS = ('current_assets', 'current_liabilities', 'fx_effect',
                   'deferred_income', 'lt_payroll_payable', 'deposits_taken',
                   'provisions', 'deferred_tax_liability', 'other_noncurrent_liabilities',
                   'trading_fin_liabilities', 'derivative_fin_liabilities',
                   'other_current_liabilities')

#: document that would normally resolve a missing field
SUGGESTED_DOCUMENT = {
    'income': 'Annual report income statement (consolidated) or the related note',
    'balance_sheet': 'Annual report balance sheet (consolidated) or the related note',
    'cashflow': 'Annual report cash-flow statement and its supplementary schedule',
}

MISSING_SOURCE_DOCUMENT = 'MISSING_SOURCE_DOCUMENT'
MISSING_FINANCIAL_FIELD = 'MISSING_FINANCIAL_FIELD'
UNPARSABLE_FIELD = 'UNPARSABLE_FIELD'
CONFLICTING_DISCLOSURES = 'CONFLICTING_DISCLOSURES'
ACCOUNTING_BASIS_UNCLEAR = 'ACCOUNTING_BASIS_UNCLEAR'
EVIDENCE_INSUFFICIENT = 'EVIDENCE_INSUFFICIENT'
MISSING_FORECAST_ASSUMPTION = 'MISSING_FORECAST_ASSUMPTION'

STATUS_COMPLETE = 'COMPLETE'
STATUS_INCOMPLETE = 'INCOMPLETE'


def _statement_for(field: str) -> str:
    return statements.FIELDS.get(field, ('balance_sheet', ()))[0]


def _suggestion(field: str) -> str:
    return SUGGESTED_DOCUMENT.get(_statement_for(field),
                                  'The source filing that discloses this metric')


def _missing_entry(field: str, year: int, classification: str, reason: str,
                   required_for: list[str], blocking: bool, severity: str,
                   available_source=None) -> dict:
    return {
        'field': field,
        'fiscal_year': year,
        'classification': classification,
        'reason': reason,
        'required_for': required_for,
        'affected_formulas': required_for,
        'severity': severity,
        'blocking': blocking,
        'available_source': available_source,
        'suggested_document': _suggestion(field),
    }


def _present(values: dict, field: str) -> bool:
    return values.get(field) is not None


def assess(history: dict[int, dict], years=YEARS, overrides: dict | None = None,
           evidence: dict | None = None) -> dict:
    """Evaluate completeness of a reviewed data set against the model dependencies."""
    years = tuple(int(year) for year in years)
    missing: list[dict] = []
    checks: list[dict] = []
    manual_entries = 0

    for year in years:
        entry = history.get(year)
        if not entry:
            for field, formulas in REQUIRED_FIELDS.items():
                missing.append(_missing_entry(
                    field, year, MISSING_SOURCE_DOCUMENT,
                    'No annual report is available for this fiscal year',
                    formulas, True, 'REQUIRED'))
            continue
        values = entry.get('values') or {}
        fields = entry.get('fields') or {}
        # Values added by a verified correction carry their own provenance, which
        # must satisfy the traceability check just like an extracted value.
        evidence_by_field = (evidence or {}).get(year) or {}
        for field, formulas in REQUIRED_FIELDS.items():
            if _present(values, field):
                meta = fields.get(field) or {}
                override_evidence = evidence_by_field.get(field) or {}
                manual = (override_evidence.get('source_type') == 'MANUAL_ENTRY'
                          and override_evidence.get('human_confirmed'))
                if (manual or override_evidence.get('source_id')
                        or override_evidence.get('filing_id')):
                    meta = {**meta, **{k: v for k, v in override_evidence.items() if v}}
                if manual:
                    manual_entries += 1
                if not meta.get('source_id') and not manual:
                    # A number with no traceable chunk cannot support a reviewed model.
                    missing.append(_missing_entry(
                        field, year, EVIDENCE_INSUFFICIENT,
                        'Value extracted without a traceable source chunk',
                        formulas, True, 'REQUIRED', meta.get('page')))
                if meta.get('alternatives'):
                    missing.append(_missing_entry(
                        field, year, CONFLICTING_DISCLOSURES,
                        'Several values matched this label on the statement pages',
                        formulas, False, 'REQUIRED', meta.get('page')))
                continue
            meta = fields.get(field) or {}
            if field not in statements.FIELDS:
                classification = MISSING_FINANCIAL_FIELD
            elif not meta:
                classification = MISSING_FINANCIAL_FIELD
            elif meta.get('page') and not meta.get('source_id'):
                classification = UNPARSABLE_FIELD
            else:
                classification = UNPARSABLE_FIELD
            reason = ('The label was not found in the consolidated statement'
                      if classification == MISSING_FINANCIAL_FIELD
                      else 'The label was found but no unambiguous number could be parsed')
            missing.append(_missing_entry(field, year, classification, reason,
                                          formulas, True, 'REQUIRED', meta.get('page')))
        for group, (members, formulas) in REQUIRED_GROUP.items():
            missing_members = [member for member in members
                               if not _present(values, member)]
            if not missing_members:
                continue
            aggregate = next((field for field in GROUP_AGGREGATE_FALLBACKS.get(group, ())
                              if _present(values, field)), None)
            if aggregate:
                # The reliable aggregate is a valid substitute for the split; the
                # model records its source instead of silently summing a partial set.
                continue
            missing.append(_missing_entry(
                group, year, MISSING_FINANCIAL_FIELD,
                (f'{group} is incomplete: missing component(s) '
                 + ', '.join(missing_members)
                 + '; no reliable aggregate fallback is disclosed; a partial sum '
                   'is not accepted as a complete aggregate'),
                formulas, True, 'REQUIRED'))
        for field, formulas in CONDITIONAL_FIELDS.items():
            if _present(values, field):
                continue
            missing.append(_missing_entry(
                field, year, MISSING_FINANCIAL_FIELD,
                'Conditional input missing; the related formula degrades but still runs',
                formulas, False, 'CONDITIONALLY_REQUIRED'))
        for field in OPTIONAL_FIELDS:
            if _present(values, field):
                continue
            missing.append(_missing_entry(
                field, year, MISSING_FINANCIAL_FIELD,
                'Optional disclosure; not required by any model formula',
                [], False, 'OPTIONAL'))
        unit = entry.get('unit')
        if unit != statements.UNIT:
            missing.append(_missing_entry(
                'unit', year, ACCOUNTING_BASIS_UNCLEAR,
                f'Unit is {unit!r}; the model expects {statements.UNIT}',
                ['every formula'], True, 'REQUIRED'))

    blocking = [item for item in missing if item['blocking']]
    required_checks = len(REQUIRED_FIELDS) * len(years) + len(REQUIRED_GROUP) * len(years)
    required_failed = len(blocking)
    present_required = max(required_checks - required_failed, 0)
    score = round(present_required / required_checks, 4) if required_checks else 1.0

    checks.append({'check': 'required_fields_present',
                   'status': 'PASS' if not blocking else 'FAIL',
                   'detail': f'{required_failed} blocking requirement(s)'})
    checks.append({'check': 'units_consistent',
                   'status': 'PASS' if not any(item['classification'] == ACCOUNTING_BASIS_UNCLEAR
                                               for item in missing) else 'FAIL'})
    checks.append({'check': 'source_traceable',
                   'status': 'PASS' if not any(item['classification'] == EVIDENCE_INSUFFICIENT
                                               for item in missing) else 'FAIL'})

    return {
        'company': history.get(max(history), {}).get('company') if history else None,
        'years': list(years),
        'status': STATUS_INCOMPLETE if blocking else STATUS_COMPLETE,
        'score': score,
        'required_total': required_checks,
        'required_present': present_required,
        'blocking_count': len(blocking),
        'missing': missing,
        'blocking_missing': blocking,
        'manual_entries': manual_entries,
        'checks': checks,
        'evaluated_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'note': ('Missing values are never filled with zero or an estimate. Blocking '
                 'requirements pause formal modelling until the documents are supplied.'),
    }


def assess_company(company: str, db_path, years=YEARS, overrides: dict | None = None,
                   as_of: str | None = None, evidence: dict | None = None) -> dict:
    from . import model

    history = statements.load_history(company, years, db_path, as_of)
    model._apply_overrides(history, overrides)
    result = assess(history, years, overrides, evidence)
    result['company'] = company
    result['as_of_date'] = as_of
    return result
