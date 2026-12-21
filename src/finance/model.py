"""Integrated three-statement forecast and DCF valuation.

Everything here is deterministic Python over the extracted historical statements.
No language model is involved, and no number is invented.

Measurement rules enforced by this module
-----------------------------------------
1. **Cash basis.**  The balance sheet line ``货币资金`` (monetary funds) is *not*
   the same accounting item as ``现金及现金等价物`` (cash and cash equivalents)
   reported in the cash-flow statement.  The forecast rolls cash equivalents
   forward with the cash-flow statement and reports monetary funds separately as
   ``cash equivalents + gap``, where ``gap`` is the historical difference held
   constant.  The gap is labelled unclassified: the filings do not let us assert
   which part is restricted.
2. **Liability classification.**  ``Other liabilities`` used to be a single
   residual (total liabilities minus payables minus some borrowings) and its whole
   change was pushed through operating cash flow.  Only balances whose nature is
   evident from the balance sheet are treated as operating working capital; debt
   is separated explicitly; everything else is held constant in nominal terms and
   never claimed as an operating cash inflow.
3. **No plug.**  Every balance-sheet line is rolled forward from a stated driver,
   so ``Assets = Liabilities + Equity`` and ``Δcash = CFO + CFI + CFF`` hold by
   construction.  A failed check is reported, never silently balanced.
4. **Per-year tax.**  DCF discounts each year's NOPAT at that year's own effective
   tax rate.

Forecast logic (CNY thousand, matching the filings)::

    Revenue_t      = Revenue_{t-1} * (1 + growth_t)
    COGS_t         = Revenue_t * (1 - gross_margin_t)
    EBIT_core_t    = Revenue_t - COGS_t - Opex_t - Taxes_t + OtherOp_t
    PBT_t          = EBIT_core_t + NetFinance_t + NonOp_t
    Tax_t          = PBT_t * tax_rate_t
    NI_t           = PBT_t - Tax_t

    AR_t, Inventory_t, AP_t  from days / COGS / revenue
    OpOtherLiab_t  = Revenue_t * (base-year operating other liabilities / base-year revenue)
    UnclassLiab_t  = UnclassLiab_base_year     (held constant, no nature assumed)
    Debt_t         = Debt_{t-1} + net issue
    OtherAssets_t  = OtherAssets_{t-1} + CapEx_t - D&A_t
    Equity_t       = Equity_{t-1} + NI_t - Dividends_t

    CFO_t = NI_t + D&A_t - ΔAR_t - ΔInventory_t + ΔAP_t + ΔOpOtherLiab_t
    CFI_t = -CapEx_t
    CFF_t = ΔDebt_t - Dividends_t
    CCE_t = CCE_{t-1} + CFO_t + CFI_t + CFF_t
    MonetaryFunds_t = CCE_t + cash_basis_gap
"""
from __future__ import annotations

import datetime
import math
from typing import Iterable

from . import anchor as anchor_module
from . import drivers
from . import modes
from . import quarterly
from . import statements

#: Version of the deterministic finance engine and its valuation conventions.
#: Historical snapshots retain their own model_version; this version identifies
#: newly generated models and invalidates old AI approvals that used a different
#: valuation basis.
MODEL_VERSION = 'three-statement-dcf-5'

#: Shown in the UI next to every editable assumption.
ASSUMPTION_NOTE = (
    'Example assumptions derived from the company\'s own historical statements. '
    'They are not market data, not broker forecasts and not investment advice; '
    'edit them to run your own scenario.'
)

#: Where the editable inputs come from (for the provenance panel).
PARAMETER_SOURCES = {
    'shares_outstanding': 'parsed from the latest annual report share-capital note '
                          'visible at the research PIT (filing id and page are '
                          'returned in assumptions.shares_outstanding_source)',
    'wacc': 'analyst input — illustrative, not a sourced market parameter',
    'terminal_growth': 'analyst input — illustrative, not a sourced market parameter',
    'historical_ratios': 'derived from the consolidated statements of each annual report',
    'revenue_growth': 'historical derived: prior-year consolidated revenue growth; '
                      'if unavailable, a visible 5% default is flagged by '
                      'revenue_growth_defaulted',
    'cash_basis_gap': 'monetary funds (balance sheet) minus cash and cash equivalents '
                      '(cash-flow statement) for the base year, held constant',
    'ar_days': 'historical derived: accounts receivable / revenue × 365',
    'inv_days': 'historical derived: inventory / cost of sales × 365',
    'ap_days': 'historical derived: accounts payable / cost of sales × 365',
    'capex_ratio': 'historical derived: CapEx / revenue from the cash-flow statement',
    'da_ratio': 'historical derived: D&A / revenue; for a quarterly anchor, estimated '
                'from the prior-year ratio and flagged',
    'tax_rate': 'historical derived: income tax / profit before tax; if missing, the '
                'visible default is flagged by tax_rate_defaulted',
    'payout_ratio': 'disclosed cash dividends / consolidated net profit from the '
                    'annual report profit-distribution section; if unavailable, '
                    'defaults to 0 and is flagged',
    'net_debt_issue': 'not extracted from the bundled filings; defaults to 0',
    'cash_availability_ratio': 'analyst input — illustrative share of the unclassified '
                               'monetary-funds gap credited in the equity bridge',
    'net_debt': 'interest-bearing debt from the PIT balance sheet less cash equivalents '
                'and the credited share of the monetary-funds gap (see equity_bridge)',
}

#: The model inputs that may be replayed from a validated/stored payload. Provenance
#: keys (shares_outstanding_source, note, scenario flags) must not be fed back to the
#: forecast engine as assumptions.
YEAR_MAPPED_ASSUMPTIONS = frozenset((
    'revenue_growth', 'gross_margin', 'opex_ratio', 'taxes_ratio',
    'other_operating_ratio', 'net_finance_ratio', 'nonop_ratio', 'tax_rate',
    'ar_days', 'inv_days', 'ap_days', 'capex_ratio', 'da_ratio',
    'payout_ratio', 'net_debt_issue',
))
SCALAR_ASSUMPTIONS = frozenset((
    'base_year', 'wacc', 'terminal_growth', 'cash_availability_ratio',
    'shares_outstanding',
))
Q4_ASSUMPTIONS = frozenset((
    'q4_revenue_growth', 'q4_gross_margin', 'q4_net_margin', 'q4_cfo_margin',
))
ASSUMPTION_INPUT_KEYS = YEAR_MAPPED_ASSUMPTIONS | SCALAR_ASSUMPTIONS | Q4_ASSUMPTIONS


def assumption_inputs(assumptions: dict | None) -> dict:
    """Return the model's actual assumption inputs with year keys normalised.

    Stored payloads may contain provenance dictionaries whose keys are not fiscal
    years. Passing those dictionaries back to ``run`` would make the year validator
    treat 'filing_id' as a year, so only engine inputs are retained here.
    """
    source = assumptions or {}
    out: dict = {}
    for key in YEAR_MAPPED_ASSUMPTIONS:
        value = source.get(key)
        if isinstance(value, dict):
            out[key] = {
                int(year): number for year, number in value.items()
                if isinstance(year, (int, str)) and str(year).isdigit()
                and isinstance(number, (int, float)) and not isinstance(number, bool)
            }
    for key in SCALAR_ASSUMPTIONS | Q4_ASSUMPTIONS:
        value = source.get(key)
        if value is not None and not isinstance(value, bool):
            out[key] = value
    return out

DEFAULT_SHARES = 7_597_145_346
FORECAST_YEARS = (2026, 2027, 2028)
HISTORY_YEARS = (2023, 2024, 2025)


def _fiscal_year_end(year: int) -> str:
    return f'{int(year)}-12-31'

#: Liabilities whose operating nature is evident from the balance sheet itself
#: (trade notes, customer advances, employee and tax liabilities, other payables).
OPERATING_LIABILITY_FIELDS = (
    'notes_payable', 'contract_liabilities', 'payroll_payable', 'taxes_payable',
    'other_payables',
)
#: Interest-bearing obligations, including lease liabilities (CAS 21 financing).
DEBT_FIELDS = ('short_term_debt', 'current_portion_lt_debt', 'long_term_debt',
               'bonds_payable', 'lease_liability')
#: Explicitly disclosed financial-instrument assets added to the equity bridge.
#: Strategic long-term equity investments and investment property are intentionally
#: excluded because their operating/non-operating nature is not unambiguous.
NON_OPERATING_FINANCIAL_FIELDS = (
    'trading_financial_assets', 'derivative_financial_assets',
    'debt_investments', 'other_debt_investments', 'other_equity_investments',
    'other_noncurrent_financial_assets')
#: Balances whose cash nature cannot be established from the balance sheet alone.
#: ``other_current_liabilities`` dominates this bucket at the model base year and is
#: held constant precisely because we will not claim it as operating cash flow.
UNCLASSIFIED_LIABILITY_FIELDS = (
    'other_current_liabilities', 'trading_fin_liabilities',
    'derivative_fin_liabilities', 'deposits_taken', 'provisions',
    'deferred_tax_liability', 'other_noncurrent_liabilities',
    # Long-dated employee/government balances: their cash timing is not verified,
    # so they are held constant rather than driven into operating cash flow.
    'deferred_income', 'lt_payroll_payable',
)

LIABILITY_CLASSIFICATION_NOTE = (
    'Operating: trade notes, contract liabilities, payroll, taxes and other payables — '
    'balances whose operating role follows from their accounting definition. Debt: '
    'short-term borrowings, current portion of non-current debt, long-term borrowings, '
    'bonds and lease liabilities. Unclassified: everything else, including other '
    'current liabilities, deferred income and long-term employee benefits. The filings '
    'do not disclose enough to classify those balances, so they are held constant in '
    'nominal terms and excluded from operating cash flow instead of being assumed to be '
    'operating. Amounts are reported per model year in liability_classification.'
)

CASH_BASIS_NOTE = (
    'Balance-sheet monetary funds (货币资金) exceed cash and cash equivalents '
    '(现金及现金等价物) reported in the cash-flow statement. The filings do not '
    'disclose the composition of the difference at the level needed to assert that '
    'it is restricted cash, so it is carried as an unclassified basis difference '
    'held constant over the forecast. Cash flow is rolled on cash equivalents; '
    'the balance sheet reports monetary funds.'
)

#: Plausibility bounds for the editable drivers. A value outside these ranges is not
#: an error, but it is surfaced so a model is never accepted on residual checks alone.
DRIVER_BOUNDS = {
    'revenue_growth': (-0.30, 0.40),
    'gross_margin': (0.05, 0.60),
    'opex_ratio': (0.0, 0.60),
    'capex_ratio': (0.0, 0.20),
    'tax_rate': (0.0, 0.40),
    'operating_other_liab_ratio': (0.05, 0.80),
}


def driver_warnings(years: list[dict], assumptions: dict) -> list[dict]:
    """Flag driver values outside the plausibility bounds (not a residual check)."""
    warnings = []
    for year in years:
        checks = {
            'revenue_growth': year['drivers']['revenue_growth'],
            'gross_margin': year['drivers']['gross_margin'],
            'opex_ratio': year['drivers']['opex_ratio'],
            'capex_ratio': year['drivers']['capex_ratio'],
            'tax_rate': year['drivers']['tax_rate'],
            'operating_other_liab_ratio': year['drivers']['operating_other_liab_ratio'],
        }
        for driver, (low, high) in DRIVER_BOUNDS.items():
            value = checks.get(driver)
            if value is None:
                warnings.append({'year': year['year'], 'driver': driver, 'value': None,
                                 'expected': [low, high], 'message': 'driver value missing'})
            elif not low <= value <= high:
                warnings.append({'year': year['year'], 'driver': driver, 'value': _r(value),
                                 'expected': [low, high],
                                 'message': f'{driver} outside the plausible range'})
    return warnings


MODEL_LIMITATIONS = [
    'Forecast horizon covers three years from the anchor; nothing beyond the final '
    'forecast year is modelled.',
    'The terminal value is a large share of enterprise value; see valuation.terminal_value_share.',
    'The dividend payout ratio uses disclosed cash dividends divided by consolidated '
    'net profit; non-controlling-interest dividends are not separately attributed.',
    'Non-controlling interests are deducted at the disclosed book value when both '
    'total equity and equity attributable to the parent are available; no separate '
    'NCI market value or forecast NCI attribution is modelled. Cash availability is '
    'handled explicitly in the equity bridge.',
    'WACC and terminal growth are illustrative inputs, not estimates from live market data.',
    'Unclassified other liabilities are held constant in nominal terms; no operating '
    'cash-flow character is asserted for them.',
    'The monetary-funds / cash-equivalents gap is held constant and left unclassified.',
    'Other assets roll forward with CapEx less D&A; changes in financial assets inside '
    'that aggregate are not modelled.',
    'Net new debt issuance defaults to zero and is an absolute CNY thousand change, '
    'not a percentage of revenue or debt.',
    'Non-operating financial assets use only explicitly extracted financial-instrument '
    'lines; strategic long-term equity investments and investment property are not '
    'added to the equity bridge.',
    'FX effects and financing flows other than debt issuance and dividends are not '
    'forecast; cash equivalents roll with CFO + CFI + CFF without a separate FX line.',
    'Net finance income is projected as a share of revenue rather than recomputed from '
    'average debt and the disclosed gross interest expense; no debt-linked interest '
    'forecast is modelled.',
    'Per-share value uses issued shares from the latest annual report share-capital '
    'note; diluted shares and treasury-share adjustments are not modelled.',
    'This is a demonstration valuation, not investment advice or a price target.',
]

RESTATEMENT_NOTE = (
    'Each fiscal year is extracted from its own annual report (the original '
    'disclosure). The comparative column of the following annual report is read '
    'only to detect reclassification or restatement; it never replaces the '
    'original figures used by the model.'
)

#: Income-statement accounts reported as negative expense amounts.
EXPENSE_FIELDS = ('cogs', 'selling_expense', 'admin_expense', 'rd_expense',
                  'taxes_surcharges', 'income_tax')

FIELD_LABELS = {
    'revenue': 'Revenue', 'cogs': 'Cost of sales', 'selling_expense': 'Selling expenses',
    'admin_expense': 'Administrative expenses', 'rd_expense': 'R&D expenses',
    'operating_profit': 'Operating profit', 'net_profit': 'Net profit',
    'total_assets': 'Total assets', 'total_liabilities': 'Total liabilities',
    'total_equity': 'Total equity', 'accounts_payable': 'Accounts payable',
    'accounts_receivable': 'Accounts receivable', 'inventory': 'Inventory',
    'cash': 'Monetary funds', 'cash_end': 'Cash and cash equivalents',
    'cfo': 'Operating cash flow', 'capex': 'CapEx', 'da': 'D&A',
}


def restatement_report(history: dict[int, dict]) -> dict:
    """Compare each year's original disclosure with the next report's comparative."""
    rows = []
    for year in sorted(history):
        following = history.get(year + 1)
        if not following:
            continue
        differences, unverified = [], []
        for field in statements.FIELDS:
            original = history[year]['values'].get(field)
            comparative = (following['fields'].get(field) or {}).get('prior_value')
            if original is None or comparative is None:
                continue
            if abs(original - comparative) <= 1:
                continue
            ratio = abs(comparative / original) if original else None
            expense_like = field in EXPENSE_FIELDS
            entry = {'field': field, 'label': FIELD_LABELS.get(field, field),
                     'original': _r(original), 'comparative': _r(comparative),
                     'difference': _r(comparative - original),
                     # Stored statement values carry an expense-negative sign; the
                     # economic reading is the opposite, so state it explicitly.
                     'expense_change': _r(-(comparative - original)) if expense_like else None,
                     'sign_note': ('comparative minus original on the stored sign; a positive '
                                   'expense_change means the expense increased'
                                   if expense_like else 'comparative minus original')}
            # A comparative that is off by orders of magnitude is a parsing artefact
            # (e.g. a number cut by a chunk boundary), not a restatement.
            if ratio is not None and 0.5 <= ratio <= 2:
                differences.append(entry)
            else:
                unverified.append(entry)
        rows.append({'year': year, 'comparative_in': year + 1,
                     'differences': differences, 'unverified': unverified,
                     'restated': bool(differences)})
    return {'note': RESTATEMENT_NOTE, 'rows': rows,
            'has_restatement': any(row['differences'] for row in rows)}


#: Scenario deltas applied on top of the base assumptions (clearly labelled).
SCENARIOS = {
    'base': {'label': 'Base', 'revenue_growth_delta': 0.0, 'gross_margin_delta': 0.0,
             'opex_ratio_delta': 0.0, 'capex_ratio_delta': 0.0},
    'bull': {'label': 'Bull', 'revenue_growth_delta': 0.02, 'gross_margin_delta': 0.01,
             'opex_ratio_delta': -0.005, 'capex_ratio_delta': 0.002},
    'bear': {'label': 'Bear', 'revenue_growth_delta': -0.03, 'gross_margin_delta': -0.015,
             'opex_ratio_delta': 0.01, 'capex_ratio_delta': -0.002},
}


def _r(value, digits=6):
    return None if value is None else round(float(value), digits)


def _div(numerator, denominator):
    if numerator is None or denominator in (None, 0):
        return None
    return numerator / denominator


def _days(balance, flow):
    """Balance/flow days, or None when the input is missing or meaningless.

    A zero denominator must not become a TypeError, and a negative balance must not
    produce a negative "days" figure that looks like a valid measurement.
    """
    if balance is None or flow in (None, 0) or balance < 0:
        return None
    return balance / flow * 365.0


def _sum(values: dict, fields: tuple[str, ...]) -> float | None:
    present = [values.get(field) for field in fields]
    present = [value for value in present if value is not None]
    return sum(present) if present else None


def _field_status(payload: dict, field: str) -> str:
    """Return the provenance state of one historical field.

    A zero is a real disclosed value, not a missing value.  Fields absent from the
    extraction are `NOT_DISCLOSED`; ambiguous parser hits are `NOT_PARSEABLE`.
    """
    value = (payload.get('values') or {}).get(field)
    balance_status = (payload.get('balance_status') or {}).get(field)
    if balance_status:
        return balance_status
    status = (payload.get('value_status') or {}).get(field)
    if isinstance(status, dict):
        status = status.get('fy') or status.get('q4') or status.get('ytd')
    if status:
        return status
    if value is not None:
        return 'ACTUAL_ZERO' if float(value) == 0 else 'ACTUAL'
    errors = payload.get('errors') or []
    if any(str(error).startswith(field + ':') for error in errors):
        return 'NOT_PARSEABLE'
    return 'NOT_DISCLOSED'


def _sum_required(values: dict, fields: tuple[str, ...]) -> tuple[float | None, list[str]]:
    """Sum an accounting bucket only when every configured component is present.

    A partial sum would silently understate debt or operating liabilities.  The
    caller receives the missing component names so the status can be surfaced.
    """
    missing = [field for field in fields if values.get(field) is None]
    if missing:
        return None, missing
    return sum(float(values[field]) for field in fields), []


#: Explicitly disclosed aggregates may replace a broken component split.  The
#: current extractor does not emit these names, but historical/curated rows may
#: provide them; the source is always recorded instead of pretending the split
#: was complete.
AGGREGATE_FALLBACK_FIELDS = {
    'debt': ('total_interest_bearing_debt', 'total_debt', 'total_borrowings'),
    'opex': ('total_operating_expenses', 'operating_expenses'),
    'operating_other': ('total_operating_other_liabilities',),
}


# --------------------------------------------------------------------------- #
# Historical derivation
# --------------------------------------------------------------------------- #

def historical_ratios(history: dict[int, dict]) -> dict[int, dict]:
    """Turn the extracted statements into the ratios that drive the forecast."""
    out: dict[int, dict] = {}
    for year, payload in history.items():
        v = payload['values']
        get = v.get
        revenue, cogs = get('revenue'), get('cogs')
        cogs_abs = -cogs if cogs is not None and cogs < 0 else cogs
        selling, admin, rd = get('selling_expense'), get('admin_expense'), get('rd_expense')
        opex_status = ('COMPLETE' if None not in (selling, admin, rd)
                       else 'INCOMPLETE:' + ','.join(
                           field for field, value in
                           (('selling_expense', selling), ('admin_expense', admin),
                            ('rd_expense', rd)) if value is None))
        opex = (abs(selling) + abs(admin) + abs(rd)
                if opex_status == 'COMPLETE' else None)
        opex_source = 'sum_components' if opex is not None else None
        if opex is None:
            for aggregate in AGGREGATE_FALLBACK_FIELDS['opex']:
                if v.get(aggregate) is not None:
                    opex = abs(float(v[aggregate]))
                    opex_source = aggregate
                    opex_status = 'AGGREGATE_FALLBACK:' + aggregate
                    break
        taxes_raw = get('taxes_surcharges')
        taxes = abs(taxes_raw) if taxes_raw is not None else None
        net_finance = get('finance_income')
        net_profit = get('net_profit')
        operating_profit = get('operating_profit')
        profit_before_tax = get('profit_before_tax')
        income_tax = get('income_tax')
        # Other operating income excludes net finance income: the reported
        # operating profit already contains it, so keeping it here as well would
        # double-count finance income when the forecast rebuilds profit before tax.
        # A missing component is not zero; it makes the derivation unavailable.
        other_op = (operating_profit + cogs_abs - revenue + opex + taxes - net_finance
                    if None not in (operating_profit, revenue, cogs_abs, opex, taxes,
                                    net_finance) else None)
        nonop = (profit_before_tax - operating_profit
                 if None not in (profit_before_tax, operating_profit) else None)
        ebit_core = (operating_profit - net_finance
                     if None not in (operating_profit, net_finance) else None)

        debt, missing_debt = _sum_required(v, DEBT_FIELDS)
        debt_source = 'sum_components' if debt is not None else None
        if debt is None:
            for aggregate in AGGREGATE_FALLBACK_FIELDS['debt']:
                if v.get(aggregate) is not None:
                    debt = float(v[aggregate])
                    debt_source = aggregate
                    missing_debt = []
                    break
        operating_other, missing_operating = _sum_required(
            v, OPERATING_LIABILITY_FIELDS)
        operating_other_source = ('sum_components' if operating_other is not None
                                  else None)
        if operating_other is None:
            for aggregate in AGGREGATE_FALLBACK_FIELDS['operating_other']:
                if v.get(aggregate) is not None:
                    operating_other = float(v[aggregate])
                    operating_other_source = aggregate
                    missing_operating = []
                    break
        named_unclassified, missing_unclassified = _sum_required(
            v, UNCLASSIFIED_LIABILITY_FIELDS)
        assets, liabilities, equity = (get('total_assets'), get('total_liabilities'),
                                       get('total_equity'))
        cash, ar, inv = get('cash'), get('accounts_receivable'), get('inventory')
        ap = get('accounts_payable')
        unclassified = None
        if None not in (liabilities, ap, debt, operating_other):
            unclassified = liabilities - ap - debt - operating_other
        other_assets = None if None in (assets, cash, ar, inv) else assets - cash - ar - inv
        cash_equivalents = get('cash_end')
        cash_gap = None if None in (cash, cash_equivalents) else cash - cash_equivalents

        out[year] = {
            'year': year,
            'revenue': revenue,
            'revenue_growth': _r(_div(revenue - ((history.get(year - 1, {}).get('values') or {}).get('revenue') or 0),
                                      (history.get(year - 1, {}).get('values') or {}).get('revenue'))
                                 if history.get(year - 1) else None),
            'gross_margin': _r(_div(revenue - cogs_abs, revenue)),
            'opex_ratio': _r(_div(opex, revenue)),
            'taxes_ratio': _r(_div(taxes, revenue)),
            'other_operating_ratio': _r(_div(other_op, revenue)),
            'net_finance_ratio': _r(_div(net_finance, revenue)),
            'nonop_ratio': _r(_div(nonop, revenue)),
            'profit_before_tax': profit_before_tax,
            'income_tax': income_tax,
            'tax_rate': _r(_div(-income_tax, profit_before_tax)
                           if None not in (income_tax, profit_before_tax) else None),
            'ebit_core': _r(ebit_core),
            'net_profit': get('net_profit'),
            'opex': _r(opex),
            'opex_status': opex_status,
            'opex_source': opex_source,
            'debt_source': debt_source,
            'operating_other_source': operating_other_source,
            'ar_days': _r(_days(ar, revenue)),
            'inv_days': _r(_days(inv, cogs_abs)),
            'ap_days': _r(_days(ap, cogs_abs)),
            'capex_ratio': _r(_div(-get('capex'), revenue)
                              if get('capex') is not None else None),
            'da_ratio': _r(_div(get('da'), revenue)),
            'cash_dividends_thousand': _r(
                get('cash_dividends') / 1000.0
                if get('cash_dividends') is not None else None),
            'payout_ratio': _r(
                (get('cash_dividends') / 1000.0) / net_profit
                if get('cash_dividends') is not None
                and net_profit is not None and net_profit > 0 else None),
            'other_assets': _r(other_assets),
            'operating_other_liab': _r(operating_other),
            'operating_other_liab_ratio': _r(_div(operating_other, revenue)),
            'debt': _r(debt),
            'unclassified_liab': _r(unclassified),
            'unclassified_liab_ratio': _r(_div(unclassified, revenue)),
            'named_unclassified_liab': _r(named_unclassified),
            'field_status': {
                field: _field_status(payload, field)
                for field in statements.FIELDS
            },
            'aggregate_status': {
                'opex': opex_status,
                'debt': 'COMPLETE' if debt is not None else
                        'INCOMPLETE:' + ','.join(missing_debt),
                'operating_other': 'COMPLETE' if operating_other is not None else
                                   'INCOMPLETE:' + ','.join(missing_operating),
                'unclassified': ('COMPLETE' if unclassified is not None else
                                 'INCOMPLETE:liabilities_or_buckets'),
                'named_unclassified': ('COMPLETE' if named_unclassified is not None
                                       else 'INCOMPLETE:' + ','.join(missing_unclassified)),
            },
            'accounts_payable': _r(ap),
            'cash_monetary': _r(cash),
            'cash_equivalents': _r(cash_equivalents),
            'cash_basis_gap': _r(cash_gap),
            'cash': _r(cash),
            'equity': _r(equity),
            'assets': _r(assets),
            'liabilities': _r(liabilities),
            'cfo': _r(get('cfo')),
            'liability_breakdown': {
                'accounts_payable': _r(ap),
                'operating_other': _r(operating_other),
                'operating_other_items': {field: v.get(field) for field in OPERATING_LIABILITY_FIELDS},
                'debt': _r(debt),
                'debt_items': {field: v.get(field) for field in DEBT_FIELDS},
                'unclassified': _r(unclassified),
                'unclassified_items': {field: v.get(field)
                                       for field in UNCLASSIFIED_LIABILITY_FIELDS},
            },
        }
    return out


def default_assumptions(history: dict[int, dict], ratios: dict[int, dict],
                        years: Iterable[int] = FORECAST_YEARS,
                        shares_outstanding: float | None = DEFAULT_SHARES) -> dict:
    """Editable starting point: latest observed ratio for every driver.

    ``shares_outstanding`` is explicit so uploaded companies never inherit the
    Midea model default. Fixed Demo retains the documented historical fallback.
    """
    latest = max(ratios)
    r = ratios[latest]
    growth = r['revenue_growth'] if r['revenue_growth'] is not None else 0.05
    return {
        'base_year': latest,
        'revenue_growth': {y: _r(growth, 4) for y in years},
        'revenue_growth_defaulted': r['revenue_growth'] is None,
        'gross_margin': {y: r['gross_margin'] for y in years},
        'opex_ratio': {y: r['opex_ratio'] for y in years},
        'taxes_ratio': {y: r['taxes_ratio'] for y in years},
        'other_operating_ratio': {y: r['other_operating_ratio'] for y in years},
        'net_finance_ratio': {y: r['net_finance_ratio'] for y in years},
        'nonop_ratio': {y: r['nonop_ratio'] for y in years},
        'tax_rate': {y: r['tax_rate'] if r['tax_rate'] is not None else 0.15
                     for y in years},
        # Missing income tax is replaced by a visible default, never silently 0%.
        'tax_rate_defaulted': r['tax_rate'] is None,
        'ar_days': {y: r['ar_days'] for y in years},
        'inv_days': {y: r['inv_days'] for y in years},
        'ap_days': {y: r['ap_days'] for y in years},
        'capex_ratio': {y: r['capex_ratio'] for y in years},
        'da_ratio': {y: r['da_ratio'] for y in years},
        'payout_ratio': {y: _r(r['payout_ratio'] if r['payout_ratio'] is not None
                               else 0.0, 6) for y in years},
        'payout_ratio_source': ('CASH_DIVIDENDS_DISCLOSED'
                                if r['payout_ratio'] is not None else 'MODEL_DEFAULT'),
        'net_debt_issue': {y: 0.0 for y in years},
        'wacc': 0.085,
        'terminal_growth': 0.02,
        # Monetary funds include a balance that is not cash and cash equivalents and
        # whose availability is not disclosed, so only part of it is credited in the
        # equity bridge. Editable, illustrative, not a sourced figure.
        'cash_availability_ratio': 0.5,
        'shares_outstanding': shares_outstanding,
        'note': ASSUMPTION_NOTE,
    }


# --------------------------------------------------------------------------- #
# Forecast
# --------------------------------------------------------------------------- #

def _scenario_assumptions(base: dict, scenario: str) -> dict:
    delta = SCENARIOS.get(scenario)
    if not delta:
        raise ValueError('Unknown scenario')
    adjusted = {k: (dict(v) if isinstance(v, dict) else v) for k, v in base.items()}
    # Only year-mapped driver dictionaries may receive a scenario delta. The
    # assumptions payload also carries provenance dictionaries (for example the
    # PIT share-capital source); intersecting those would silently disable every
    # scenario.
    mappings = [set(int(y) for y in value)
                for value in base.values()
                if isinstance(value, dict) and value
                and all(str(y).isdigit() and 2000 <= int(y) <= 2100 for y in value)]
    years = sorted(int(y) for y in set.intersection(*mappings)) if mappings else []
    for year in years:
        adjusted['revenue_growth'][year] = _r(
            (base['revenue_growth'][year] or 0) + delta['revenue_growth_delta'], 4)
        adjusted['gross_margin'][year] = _r(
            (base['gross_margin'][year] or 0) + delta['gross_margin_delta'], 6)
        adjusted['opex_ratio'][year] = _r(
            (base['opex_ratio'][year] or 0) + delta['opex_ratio_delta'], 6)
        adjusted['capex_ratio'][year] = _r(
            (base['capex_ratio'][year] or 0) + delta['capex_ratio_delta'], 6)
    adjusted['scenario'] = scenario
    adjusted['scenario_label'] = delta['label']
    return adjusted


def forecast(history: dict[int, dict], ratios: dict[int, dict], assumptions: dict,
             scenario: str = 'base', projection_years: Iterable[int] = FORECAST_YEARS) -> dict:
    """Roll the three statements forward and prove that they tie out."""
    a = _scenario_assumptions(assumptions, scenario)
    base_year = int(a.get('base_year') or max(history))
    base_values = history[base_year]['values']
    base_ratio = ratios[base_year]

    monetary_start = base_values.get('cash')
    cce_start = base_values.get('cash_end')
    gap = None if None in (monetary_start, cce_start) else monetary_start - cce_start

    ar = base_values.get('accounts_receivable')
    inv = base_values.get('inventory')
    ap = base_values.get('accounts_payable')
    operating_other = base_ratio['operating_other_liab']
    unclassified = base_ratio['unclassified_liab']
    other_assets = base_ratio['other_assets']
    debt = base_ratio['debt']
    equity = base_values.get('total_equity')
    revenue_prev = base_values.get('revenue')

    required = {'cash': monetary_start, 'cash_equivalents': cce_start, 'ar': ar,
                'inventory': inv, 'ap': ap, 'operating_other': operating_other,
                'unclassified': unclassified, 'other_assets': other_assets,
                'debt': debt, 'equity': equity, 'revenue': revenue_prev,
                'ebit_core': base_ratio.get('ebit_core')}
    missing_base = [k for k, v in required.items() if v is None]
    if missing_base:
        return {'scenario': scenario, 'error': 'base year incomplete',
                'missing': missing_base, 'years': [], 'checks': {}}
    required_driver_keys = ('revenue_growth', 'gross_margin', 'opex_ratio',
                            'taxes_ratio', 'other_operating_ratio', 'net_finance_ratio',
                            'nonop_ratio', 'ar_days', 'inv_days', 'ap_days', 'da_ratio',
                            'capex_ratio', 'payout_ratio', 'net_debt_issue', 'tax_rate')
    missing_drivers = []
    for year in tuple(projection_years):
        for key in required_driver_keys:
            mapping = a.get(key)
            if not isinstance(mapping, dict) or mapping.get(year) is None:
                missing_drivers.append(f'{key}:{year}')
    if missing_drivers:
        return {'scenario': scenario, 'error': 'forecast assumptions incomplete',
                'missing': sorted(set(missing_drivers)), 'years': [], 'checks': {}}
    for year in tuple(projection_years):
        for key in required_driver_keys:
            value = a[key].get(year)
            if not isinstance(value, (int, float)) or isinstance(value, bool) \
                    or not math.isfinite(float(value)):
                return {'scenario': scenario,
                        'error': f'non-finite assumption {key} in {year}',
                        'year': year, 'years': [], 'checks': {}}

    # Fixed 2025 ratio: operating other liabilities scale with revenue.  Applying a
    # ratio against a *constant* denominator (as an earlier revision did) makes the
    # implied ratio compound every year and inflates CFO.
    if not revenue_prev:
        return {'scenario': scenario, 'error': 'base year revenue is zero; forecast '
                'ratios cannot be divided by zero', 'years': [], 'checks': {}}
    operating_ratio = operating_other / base_values['revenue']

    years: list[dict] = []
    for year in tuple(projection_years):
        growth = a['revenue_growth'].get(year) or 0.0
        revenue = revenue_prev * (1 + growth)
        gross_margin = a['gross_margin'].get(year) or 0.0
        cogs = revenue * (1 - gross_margin)
        opex = revenue * (a['opex_ratio'].get(year) or 0.0)
        taxes_surcharges = revenue * (a['taxes_ratio'].get(year) or 0.0)
        other_operating = revenue * (a['other_operating_ratio'].get(year) or 0.0)
        ebit_core = revenue - cogs - opex - taxes_surcharges + other_operating
        net_finance = revenue * (a['net_finance_ratio'].get(year) or 0.0)
        nonop = revenue * (a['nonop_ratio'].get(year) or 0.0)
        pbt = ebit_core + net_finance + nonop
        tax_rate = a['tax_rate'].get(year) or 0.0
        income_tax = pbt * tax_rate
        net_profit = pbt - income_tax

        ar_new = revenue * (a['ar_days'].get(year) or 0.0) / 365.0
        inv_new = cogs * (a['inv_days'].get(year) or 0.0) / 365.0
        ap_new = cogs * (a['ap_days'].get(year) or 0.0) / 365.0
        da = revenue * (a['da_ratio'].get(year) or 0.0)
        capex = revenue * (a['capex_ratio'].get(year) or 0.0)
        other_assets_new = other_assets + capex - da

        operating_other_new = revenue * operating_ratio
        unclassified_new = unclassified          # held constant: nature not asserted
        raw_net_debt = a['net_debt_issue'].get(year) or 0.0
        if not isinstance(raw_net_debt, (int, float)) or isinstance(raw_net_debt, bool) \
                or not math.isfinite(float(raw_net_debt)):
            return {'scenario': scenario, 'error': f'non-finite net debt issuance in {year}',
                    'year': year, 'years': [], 'checks': {}}
        debt_new = debt + float(raw_net_debt)
        if not math.isfinite(debt_new) or debt_new < -1e-6:
            return {'scenario': scenario,
                    'error': f'net debt issuance makes interest-bearing debt negative in {year}',
                    'year': year, 'debt': debt_new, 'years': [], 'checks': {}}
        dividends = net_profit * (a['payout_ratio'].get(year) or 0.0)
        equity_new = equity + net_profit - dividends

        delta_ar = ar_new - ar
        delta_inv = inv_new - inv
        delta_ap = ap_new - ap
        delta_operating_other = operating_other_new - operating_other

        cfo = (net_profit + da - delta_ar - delta_inv + delta_ap
               + delta_operating_other)
        cfi = -capex
        cff = (debt_new - debt) - dividends
        cce_new = cce_start + cfo + cfi + cff
        monetary_new = cce_new + gap

        assets = monetary_new + ar_new + inv_new + other_assets_new
        liabilities = ap_new + operating_other_new + debt_new + unclassified_new
        balance_residual = assets - (liabilities + equity_new)
        cce_change = cce_new - cce_start
        cash_flow_residual = cce_change - (cfo + cfi + cff)

        years.append({
            'year': year,
            'income_statement': {
                'revenue': _r(revenue), 'cogs': _r(cogs),
                'gross_profit': _r(revenue - cogs), 'opex': _r(opex),
                'taxes_surcharges': _r(taxes_surcharges),
                'other_operating': _r(other_operating),
                'ebit_core': _r(ebit_core), 'net_finance': _r(net_finance),
                'nonop': _r(nonop), 'pbt': _r(pbt), 'tax_rate': _r(tax_rate),
                'income_tax': _r(income_tax), 'net_profit': _r(net_profit),
            },
            'balance_sheet': {
                'monetary_funds': _r(monetary_new),
                'cash_equivalents': _r(cce_new),
                'cash_basis_gap': _r(gap),
                'accounts_receivable': _r(ar_new),
                'inventory': _r(inv_new), 'other_assets': _r(other_assets_new),
                'total_assets': _r(assets), 'accounts_payable': _r(ap_new),
                'operating_other_liabilities': _r(operating_other_new),
                'debt': _r(debt_new),
                'unclassified_liabilities': _r(unclassified_new),
                'total_liabilities': _r(liabilities), 'equity': _r(equity_new),
            },
            'cash_flow': {
                'net_profit': _r(net_profit), 'da': _r(da),
                'delta_ar': _r(-delta_ar), 'delta_inventory': _r(-delta_inv),
                'delta_ap': _r(delta_ap),
                'delta_operating_other_liabilities': _r(delta_operating_other),
                'cfo': _r(cfo),
                'capex': _r(-capex), 'cfi': _r(cfi),
                'debt_change': _r(debt_new - debt), 'dividends': _r(-dividends),
                'cff': _r(cff),
                'net_change': _r(cce_change),
                'cash_equivalents_begin': _r(cce_start),
                'cash_equivalents_end': _r(cce_new),
                'unclassified_liability_change': _r(0.0),
            },
            'drivers': {
                'revenue_growth': _r(growth, 4), 'gross_margin': _r(gross_margin),
                'opex_ratio': _r(a['opex_ratio'].get(year)), 'tax_rate': _r(tax_rate),
                'capex_ratio': _r(a['capex_ratio'].get(year)),
                'da_ratio': _r(a['da_ratio'].get(year)),
                'operating_other_liab_ratio': _r(operating_ratio),
                'operating_other_liab_to_revenue': _r(_div(operating_other_new, revenue)),
            },
            'checks': {
                'balance_residual': _r(balance_residual, 2),
                'cash_flow_residual': _r(cash_flow_residual, 2),
                'cfo_recomputed': _r(net_profit + da - delta_ar - delta_inv + delta_ap
                                     + delta_operating_other),
                'cfo_detail_residual': _r(
                    (net_profit + da - delta_ar - delta_inv + delta_ap
                     + delta_operating_other) - cfo, 2),
            },
        })
        cce_start, ar, inv, ap = cce_new, ar_new, inv_new, ap_new
        operating_other, debt, equity = operating_other_new, debt_new, equity_new
        other_assets = other_assets_new
        revenue_prev = revenue

    warnings = driver_warnings(years, a)
    balance_ok = all(abs(y['checks']['balance_residual']) < 1.0 for y in years)
    cash_ok = all(abs(y['checks']['cash_flow_residual']) < 1.0 for y in years)
    cfo_ok = all(abs(y['checks']['cfo_detail_residual']) < 1.0 for y in years)
    return {
        'scenario': scenario,
        'scenario_label': a.get('scenario_label', scenario),
        'assumptions': a,
        'years': years,
        'checks': {
            'balance_sheet_balances': balance_ok,
            'cash_flow_ties': cash_ok,
            'cfo_reconciles_from_detail': cfo_ok,
            'drivers_within_bounds': not warnings,
            'driver_warnings': warnings,
            'max_balance_residual': max((abs(y['checks']['balance_residual']) for y in years), default=None),
            'max_cash_flow_residual': max((abs(y['checks']['cash_flow_residual']) for y in years), default=None),
        },
    }


# --------------------------------------------------------------------------- #
# DCF
# --------------------------------------------------------------------------- #

def dcf(history: dict[int, dict], ratios: dict[int, dict],
        forecast_payload: dict, assumptions: dict) -> dict:
    """Free cash flow to the firm, discounted explicitly each forecast year."""
    years = forecast_payload.get('years') or []
    if not years:
        return {'error': 'no forecast years'}
    base_year = int(assumptions.get('base_year') or max(history))
    valuation_date = _fiscal_year_end(base_year)
    wacc = float(assumptions.get('wacc') or 0.0)
    terminal_growth = float(assumptions.get('terminal_growth') or 0.0)
    if not all(math.isfinite(value) for value in (wacc, terminal_growth)):
        return {'error': 'DCF inputs must be finite numbers',
                'wacc': wacc, 'terminal_growth': terminal_growth}
    if wacc <= 0:
        return {'error': 'WACC must be positive', 'wacc': wacc}
    if wacc <= terminal_growth:
        return {'error': 'WACC must exceed terminal growth',
                'wacc': wacc, 'terminal_growth': terminal_growth}

    rows = []
    for index, year in enumerate(years, start=1):
        income, cash_flow = year['income_statement'], year['cash_flow']
        # Each year is taxed at its own effective rate; a single terminal rate would
        # silently overwrite the earlier years.
        tax_rate = income['tax_rate']
        ebit = income['ebit_core']
        nopat = ebit * (1 - tax_rate)
        da = cash_flow['da']
        capex = -cash_flow['capex']
        # Working capital follows exactly the items used by the three statements.
        delta_nwc = -(cash_flow['delta_ar'] + cash_flow['delta_inventory']
                      + cash_flow['delta_ap']
                      + cash_flow['delta_operating_other_liabilities'])
        fcff = nopat + da - capex - delta_nwc
        if not all(math.isfinite(float(value)) for value in
                   (ebit, tax_rate, nopat, da, capex, delta_nwc, fcff)):
            return {'error': f'non-finite FCFF input in {year["year"]}',
                    'year': year['year']}
        discount = 1.0 / ((1 + wacc) ** index)
        rows.append({'year': year['year'], 'ebit': _r(ebit), 'tax_rate': _r(tax_rate),
                     'nopat': _r(nopat), 'da': _r(da), 'capex': _r(capex),
                     'delta_nwc': _r(delta_nwc), 'fcff': _r(fcff),
                     'discount_factor': _r(discount, 6), 'pv_fcff': _r(fcff * discount)})

    final_fcff = rows[-1]['fcff']
    if not math.isfinite(float(final_fcff)) or final_fcff <= 0:
        return {'error': 'Terminal FCFF must be positive and finite for Gordon growth',
                'terminal_fcff': final_fcff}
    terminal_value = final_fcff * (1 + terminal_growth) / (wacc - terminal_growth)
    pv_terminal = terminal_value / ((1 + wacc) ** len(rows))
    pv_explicit = sum(row['pv_fcff'] for row in rows)
    enterprise_value = pv_explicit + pv_terminal
    if not all(math.isfinite(float(value)) for value in
               (terminal_value, pv_terminal, pv_explicit, enterprise_value)):
        return {'error': 'non-finite DCF output'}
    if enterprise_value <= 0:
        return {'error': 'Enterprise value must be positive',
                'enterprise_value': enterprise_value}

    base_year = int(assumptions.get('base_year') or max(history))
    base_values = history[base_year]['values']
    cash = base_values.get('cash')
    cash_equivalents = base_values.get('cash_end')
    if None in (cash, cash_equivalents):
        return {'error': 'base-year monetary funds and cash equivalents are required'}
    raw_availability = assumptions.get('cash_availability_ratio', 0.5)
    # An explicit None is a missing assumption, not a 0% haircut.
    availability = 0.5 if raw_availability is None else float(raw_availability)
    if not math.isfinite(availability) or not 0.0 <= availability <= 1.0:
        return {'error': 'cash_availability_ratio must be between 0 and 1',
                'cash_availability_ratio': availability}
    # Cash and cash equivalents are cash by definition; only the unexplained gap
    # between monetary funds and cash equivalents receives the availability haircut.
    basis_gap = float(cash) - float(cash_equivalents)
    available_cash = float(cash_equivalents) + basis_gap * availability
    debt = ratios[base_year]['debt']
    if debt is None:
        return {'error': 'base-year interest-bearing debt is required'}
    net_debt = float(debt) - available_cash
    # FCFF and enterprise value are consolidated.  Deduct minority interests at
    # their disclosed book value when the statement gives both total equity and
    # equity attributable to the parent; never pretend a missing NCI is zero.
    total_equity = base_values.get('total_equity')
    equity_parent = base_values.get('equity_parent')
    nci = None
    nci_source = None
    if total_equity is not None and equity_parent is not None:
        candidate = float(total_equity) - float(equity_parent)
        if math.isfinite(candidate) and candidate >= 0:
            nci = candidate
            nci_source = ('Total equity less equity attributable to the parent '
                          '(disclosed book-value proxy)')
        elif math.isfinite(candidate) and candidate < 0:
            nci_source = ('Book NCI cannot be computed because parent equity exceeds '
                          'total equity; not deducted')
    nci_deducted = nci is not None
    financial_assets_detail = {
        field: base_values.get(field) for field in NON_OPERATING_FINANCIAL_FIELDS
        if base_values.get(field) is not None}
    nofa = (sum(float(value) for value in financial_assets_detail.values())
            if financial_assets_detail else None)
    equity_value = enterprise_value - net_debt - (nci or 0.0) + (nofa or 0.0)
    raw_shares = assumptions.get('shares_outstanding')
    if raw_shares is None:
        return {'error': 'shares_outstanding is required for per-share valuation'}
    shares = float(raw_shares)
    if not math.isfinite(shares) or shares <= 0:
        return {'error': 'shares_outstanding must be positive and finite'}
    # Statements are in CNY thousand; the per-share value is quoted in CNY.
    value_per_share = equity_value * 1000.0 / shares
    if not math.isfinite(equity_value) or not math.isfinite(value_per_share):
        return {'error': 'non-finite equity value'}

    return {
        'wacc': _r(wacc, 6), 'terminal_growth': _r(terminal_growth, 6),
        'tax_rates': {row['year']: row['tax_rate'] for row in rows},
        'forecast': rows,
        'valuation_date': valuation_date,
        'net_debt_date': valuation_date,
        'cash_date': valuation_date,
        'debt_date': valuation_date,
        'discount_start_date': valuation_date,
        'base_year': base_year,
        'forecast_start_year': years[0]['year'],
        'terminal_base_year': years[-1]['year'],
        'sum_pv_fcff': _r(pv_explicit),
        'terminal_value': _r(terminal_value),
        'pv_terminal_value': _r(pv_terminal),
        'terminal_value_share': _r(_div(pv_terminal, enterprise_value)),
        'enterprise_value': _r(enterprise_value),
        'cash_availability_ratio': _r(availability, 4),
        'monetary_funds': _r(cash),
        'available_cash': _r(available_cash),
        'net_debt': _r(net_debt),
        'nci': _r(nci),
        'nci_deducted': nci_deducted,
        'nci_source': nci_source or 'NCI information unavailable; not deducted',
        'nci_note': ('Non-controlling interests are deducted from consolidated '
                     'enterprise value at disclosed book value when derivable from '
                     'total equity less parent equity. No separate NCI market value '
                     'or forecast NCI attribution is modelled.'),
        'non_operating_financial_assets': _r(nofa),
        'non_operating_financial_assets_detail': {
            field: _r(value) for field, value in financial_assets_detail.items()},
        'non_operating_financial_assets_source': (
            'Explicitly disclosed financial-instrument assets: '
            + ', '.join(sorted(financial_assets_detail))
            if financial_assets_detail else
            'No explicitly disclosed financial-instrument asset line was extracted'),
        'equity_value': _r(equity_value),
        'shares_outstanding': shares,
        'value_per_share_cny': _r(value_per_share, 4),
        'unit': 'CNY_thousand',
        'note': ('FCFF = EBIT(core) x (1 - that year\'s tax rate) + D&A - CapEx - change '
                 'in net working capital (receivables and inventory, less payables and '
                 'operating other liabilities). Terminal value uses the Gordon growth '
                 'formula. Net debt credits only the cash-availability share of '
                 'monetary funds because the gaps to cash equivalents are unclassified. '
                 'Minority interests are deducted at disclosed book value where available. '
                 'WACC and terminal growth are illustrative analyst inputs, not sourced '
                 'market data.'),
    }


def sensitivity(history: dict[int, dict], ratios: dict[int, dict],
                forecast_payload: dict, assumptions: dict,
                wacc_range: Iterable[float] | None = None,
                growth_range: Iterable[float] | None = None,
                current_valuation: dict | None = None) -> dict:
    """WACC / terminal-growth grid centred on the *effective* inputs.

    The old defaults were permanently centred on 8.5% / 2.0%.  A CAPM or manual
    What-if WACC therefore produced a grid that did not contain the value shown
    in the DCF.  The offsets below reproduce the old grid when the inputs are
    8.5% / 2.0% but move with the current model otherwise.
    """
    current_wacc = float(assumptions.get('wacc') or 0.0)
    current_growth = float(assumptions.get('terminal_growth') or 0.0)
    if not math.isfinite(current_wacc) or current_wacc <= 0:
        current_wacc = 0.085
    if not math.isfinite(current_growth):
        current_growth = 0.02
    wacc_offsets = (-0.015, -0.005, 0.0, 0.005, 0.015, 0.025)
    growth_offsets = (-0.01, -0.005, 0.0, 0.005, 0.01)
    wacc_values = (list(wacc_range) if wacc_range is not None else
                   [round(current_wacc + offset, 6) for offset in wacc_offsets])
    growth_values = (list(growth_range) if growth_range is not None else
                     [round(current_growth + offset, 6) for offset in growth_offsets])
    grid = []
    current_cell = None
    for wacc_index, wacc in enumerate(wacc_values):
        row = []
        for growth_index, growth in enumerate(growth_values):
            probe = {**assumptions, 'wacc': wacc, 'terminal_growth': growth}
            result = dcf(history, ratios, forecast_payload, probe)
            cell = {'wacc': wacc, 'terminal_growth': growth,
                    'value_per_share_cny': result.get('value_per_share_cny'),
                    'enterprise_value': result.get('enterprise_value'),
                    'error': result.get('error')}
            row.append(cell)
            if (abs(wacc - current_wacc) < 1e-12
                    and abs(growth - current_growth) < 1e-12):
                current_cell = {
                    'wacc_index': wacc_index, 'growth_index': growth_index,
                    'wacc': current_wacc, 'terminal_growth': current_growth,
                    'value_per_share_cny': cell['value_per_share_cny'],
                    'enterprise_value': cell['enterprise_value'],
                    'error': cell['error'],
                }
        grid.append(row)
    if current_cell is None:
        valuation = current_valuation or dcf(history, ratios, forecast_payload, assumptions)
        current_cell = {
            'wacc_index': None, 'growth_index': None,
            'wacc': current_wacc, 'terminal_growth': current_growth,
            'value_per_share_cny': valuation.get('value_per_share_cny'),
            'enterprise_value': valuation.get('enterprise_value'),
            'error': valuation.get('error'),
        }
    return {'wacc_axis': wacc_values, 'growth_axis': growth_values,
            'grid': grid, 'current': current_cell,
            'unit': 'CNY per share'}


def _apply_overrides(history: dict[int, dict], overrides: dict | None) -> list[dict]:
    """Replace reviewed historical values without touching the source database."""
    applied: list[dict] = []
    if not overrides:
        return applied
    for field, by_year in overrides.items():
        if field not in statements.FIELDS or not isinstance(by_year, dict):
            continue
        for year, value in by_year.items():
            year = int(year)
            if year not in history or field not in history[year]['values']:
                continue
            original = history[year]['values'][field]
            if original is not None and abs(float(value) - float(original)) < 0.5:
                continue
            history[year]['values'][field] = float(value)
            history[year].setdefault('overrides', {})[field] = {
                'original': original, 'applied': float(value),
                'unit': statements.unit_for(field)}
            applied.append({'field': field, 'fiscal_year': year,
                            'original_value': original, 'applied_value': float(value),
                            'unit': statements.unit_for(field)})
    return applied


def _today() -> str:
    return datetime.date.today().isoformat()


def _period_status(anchor: dict, history: dict[int, dict], projection_years: list[int],
                   bridge: dict) -> list[dict]:
    """Label every period in the model as actual, actual+estimate or forecast."""
    rows = []
    anchor_year = anchor.get('fiscal_year')
    for year in sorted(history):
        if bridge.get('applicable') and year == anchor_year:
            rows.append({'year': year, 'status': 'ACTUAL_YTD_PLUS_ESTIMATE',
                         'period_end': _fiscal_year_end(year)})
        else:
            filing = history[year].get('filing') or {}
            rows.append({'year': year, 'status': 'ACTUAL',
                         'period_end': filing.get('period_end') or f'{year}-12-31'})
    for year in projection_years:
        rows.append({'year': year, 'status': 'FORECAST',
                     'period_end': f'{year}-12-31'})
    return rows


Q4_DRIVERS = ('q4_revenue_growth', 'q4_gross_margin', 'q4_net_margin',
              'q4_cfo_margin')


def _validate_assumption_years(assumptions: dict | None, as_of: str, db_path,
                               company: str, mode: str = modes.MODE_UPLOADED) -> None:
    """Reject drivers for periods the anchor does not forecast."""
    if not assumptions:
        return
    resolved = anchor_module.resolve(company, as_of, db_path, mode)
    anchor_year = resolved.get('fiscal_year')
    quarterly = resolved.get('mode') == 'QUARTERLY'
    if modes.is_fixed_demo(mode):
        projection = [modes.DEMO_TARGET_YEAR, modes.DEMO_TARGET_YEAR + 1,
                      modes.DEMO_TARGET_YEAR + 2]
    else:
        projection = modes.forward_years(int(anchor_year or 0))
    for key, value in assumptions.items():
        if key in Q4_DRIVERS:
            if not quarterly:
                raise ValueError('INVALID_FORECAST_PERIOD: Q4 drivers require a '
                                 'quarterly anchor')
            continue
        if key in ('wacc', 'terminal_growth', 'cash_availability_ratio',
                   'shares_outstanding_source'):
            continue
        if isinstance(value, dict):
            for year in value:
                if int(year) not in projection:
                    raise ValueError(
                        f'INVALID_FORECAST_PERIOD: {key} has a driver for {year}, '
                        f'but the forecast covers {projection}')


def assumption_provenance(assumptions: dict, ratios: dict[int, dict],
                          history: dict[int, dict]) -> dict:
    """State where each family of model inputs comes from, without inventing data.

    WACC and terminal growth stay explicitly illustrative. No risk-free rate, beta,
    equity risk premium or cost of debt is bundled, so a CAPM/WACC derivation is not
    claimed. Working-capital days, CapEx, D&A and tax are derived from the visible
    statements; payout and net debt issuance are explicit model defaults.
    """
    base_year = int(assumptions.get('base_year') or max(history))
    share_source = assumptions.get('shares_outstanding_source') or {}
    return {
        'wacc': {
            'value': assumptions.get('wacc'),
            'classification': 'ILLUSTRATIVE_ANALYST_ASSUMPTION',
            'market_data_used': False,
            'source': PARAMETER_SOURCES['wacc'],
        },
        'terminal_growth': {
            'value': assumptions.get('terminal_growth'),
            'classification': 'ILLUSTRATIVE_ANALYST_ASSUMPTION',
            'market_data_used': False,
            'source': PARAMETER_SOURCES['terminal_growth'],
        },
        'cash_availability_ratio': {
            'value': assumptions.get('cash_availability_ratio'),
            'classification': 'ILLUSTRATIVE_ANALYST_ASSUMPTION',
            'source': PARAMETER_SOURCES['cash_availability_ratio'],
        },
        'shares_outstanding': {
            'value': assumptions.get('shares_outstanding'),
            'classification': ('MANUAL_ENTRY' if share_source.get('source_type') ==
                               'MANUAL_ENTRY' else
                               ('DISCLOSED_SHARE_CAPITAL' if share_source.get('shares')
                                else 'MODEL_DEFAULT')),
            'filing_id': share_source.get('filing_id'),
            'published_at': share_source.get('published_at'),
            'page': share_source.get('page'),
            'source_id': share_source.get('source_id'),
            **({'source_type': share_source.get('source_type'),
                'human_confirmed': bool(share_source.get('human_confirmed'))}
               if share_source.get('source_type') else {}),
            'source': share_source.get('reason') or PARAMETER_SOURCES['shares_outstanding'],
        },
        'revenue_growth': {
            'classification': ('MODEL_DEFAULT' if assumptions.get('revenue_growth_defaulted')
                               else 'HISTORICAL_DERIVED'),
            'defaulted': bool(assumptions.get('revenue_growth_defaulted')),
            'source': PARAMETER_SOURCES['revenue_growth'],
        },
        'working_capital_days': {
            'classification': 'HISTORICAL_DERIVED',
            'fields': ['ar_days', 'inv_days', 'ap_days'],
            'base_year': base_year,
            'sources': {key: PARAMETER_SOURCES[key]
                        for key in ('ar_days', 'inv_days', 'ap_days')},
        },
        'capex_ratio': {
            'classification': 'HISTORICAL_DERIVED',
            'base_year': base_year,
            'source': PARAMETER_SOURCES['capex_ratio'],
        },
        'da_ratio': {
            'classification': 'HISTORICAL_DERIVED',
            'base_year': base_year,
            'source': PARAMETER_SOURCES['da_ratio'],
        },
        'tax_rate': {
            'classification': ('MODEL_DEFAULT' if assumptions.get('tax_rate_defaulted')
                               else 'HISTORICAL_DERIVED'),
            'defaulted': bool(assumptions.get('tax_rate_defaulted')),
            'source': PARAMETER_SOURCES['tax_rate'],
        },
        'payout_ratio': {
            'value': (assumptions.get('payout_ratio') or {}).get(base_year + 1, 0.0)
            if isinstance(assumptions.get('payout_ratio'), dict) else 0.0,
            'classification': (
                'AI_APPROVED_ASSUMPTION'
                if assumptions.get('payout_ratio_source') == 'AI_APPROVED_ASSUMPTION'
                else ('HISTORICAL_DERIVED'
                      if assumptions.get('payout_ratio_source') == 'CASH_DIVIDENDS_DISCLOSED'
                      else ('ANALYST_ASSUMPTION'
                            if any((assumptions.get('payout_ratio') or {}).values())
                            else 'MODEL_DEFAULT'))),
            'unit': 'ratio',
            'definition': 'Cash dividends / consolidated net profit',
            'data_status': (assumptions.get('payout_ratio_source')
                            or 'NO_RELIABLE_EXTRACTED_DIVIDEND_FIELD'),
            'source': PARAMETER_SOURCES['payout_ratio'],
        },
        'net_debt_issue': {
            'value': (assumptions.get('net_debt_issue') or {}).get(base_year + 1, 0.0)
            if isinstance(assumptions.get('net_debt_issue'), dict) else 0.0,
            'classification': ('MODEL_DEFAULT'
                               if not any((assumptions.get('net_debt_issue') or {}).values())
                               else 'ANALYST_ASSUMPTION'),
            'unit': 'CNY_thousand',
            'definition': 'Net new interest-bearing debt; positive is borrowing, '
                          'negative is repayment',
            'source': PARAMETER_SOURCES['net_debt_issue'],
        },
        'net_debt': {
            'classification': 'DERIVED_FROM_PIT_BALANCE_SHEET',
            'base_year': base_year,
            'source': PARAMETER_SOURCES['net_debt'],
        },
    }


def _equity_bridge(valuation: dict, ratios: dict[int, dict],
                   history: dict[int, dict], quarterly_composed: bool = False,
                   assumptions: dict | None = None) -> list[dict]:
    """Itemise EV to equity so every claim is sourced or explicitly assumed."""
    latest = max(history)
    reporting_date = _fiscal_year_end(latest)
    share_source = (assumptions or {}).get('shares_outstanding_source') or {}
    debt = ratios[latest].get('debt')
    monetary = ratios[latest].get('cash_monetary')
    equivalents = ratios[latest].get('cash_equivalents')
    gap = ratios[latest].get('cash_basis_gap')
    ratio = valuation.get('cash_availability_ratio')
    available = (None if None in (equivalents, ratio)
                 else equivalents + (gap or 0.0) * ratio)
    return [
        {'item': 'Enterprise value', 'value': valuation.get('enterprise_value'),
         'source': 'DCF', 'reporting_date': f'{latest}-12-31',
         'accounting_basis': 'CONSOLIDATED', 'treatment': 'ADD',
         'assumption_status': 'MODEL_OUTPUT'},
        {'item': 'Interest-bearing debt', 'value': debt, 'source': 'Balance sheet',
         'reporting_date': reporting_date, 'accounting_basis': 'CONSOLIDATED',
         'treatment': 'DEDUCT',
         'assumption_status': ('ACTUAL_Q3_PLUS_ESTIMATED_Q4'
                               if quarterly_composed else 'ACTUAL')},
        {'item': 'Available cash', 'value': available,
         'source': 'Cash equivalents + availability share of the monetary-funds gap',
         'reporting_date': reporting_date, 'accounting_basis': 'CONSOLIDATED',
         'treatment': 'ADD',
         'assumption_status': ('ACTUAL_Q3_PLUS_ESTIMATED_Q4_AND_ANALYST_CASH_HAIRCUT'
                               if quarterly_composed else 'ANALYST_ASSUMPTION')},
        {'item': 'Non-controlling interests', 'value': valuation.get('nci'),
         'source': (valuation.get('nci_source') or
                    'Not disclosed/computable in the extracted statements'),
         'reporting_date': reporting_date, 'accounting_basis': 'CONSOLIDATED',
         'treatment': ('DEDUCT' if valuation.get('nci_deducted') else 'NOT_MODELED'),
         'assumption_status': ('DISCLOSED_BOOK_VALUE_PROXY'
                               if valuation.get('nci_deducted')
                               else 'NOT_VERIFIED'),
         'note': valuation.get('nci_note')},
        {'item': 'Non-operating financial assets',
         'value': valuation.get('non_operating_financial_assets'),
         'source': (valuation.get('non_operating_financial_assets_source')
                    or 'Not separately identified'),
         'reporting_date': f'{latest}-12-31',
         'accounting_basis': 'CONSOLIDATED',
         'treatment': ('ADD' if valuation.get('non_operating_financial_assets') is not None
                       else 'NOT_MODELED'),
         'assumption_status': ('DISCLOSED_FINANCIAL_INSTRUMENTS'
                               if valuation.get('non_operating_financial_assets') is not None
                               else 'NOT_VERIFIED'),
         'note': ('Financial-instrument assets are added to the DCF equity bridge. '
                  'Strategic long-term equity investments and investment property are '
                  'not included.')},
        {'item': 'Equity value', 'value': valuation.get('equity_value'),
         'source': 'Bridge', 'reporting_date': f'{latest}-12-31',
         'accounting_basis': 'CONSOLIDATED', 'treatment': 'RESULT',
         'assumption_status': 'MODEL_OUTPUT'},
        {'item': 'Shares', 'value': valuation.get('shares_outstanding'),
         'source': (share_source.get('reason') or
                    'Default share count (no parsable share-capital note)'),
         'reporting_date': f'{latest}-12-31',
         'accounting_basis': 'TOTAL_SHARES', 'treatment': 'DIVISOR',
         'assumption_status': ('DISCLOSED_SHARE_CAPITAL'
                               if share_source.get('shares') else 'MODEL_DEFAULT'),
         'filing_id': share_source.get('filing_id'),
         'filing_published_at': share_source.get('published_at'),
         'source_page': share_source.get('page'),
         'source_id': share_source.get('source_id')},
        {'item': 'Value per share', 'value': valuation.get('value_per_share_cny'),
         'source': 'Equity value / shares', 'reporting_date': f'{latest}-12-31',
         'accounting_basis': 'PER_SHARE', 'treatment': 'RESULT',
         'assumption_status': 'MODEL_OUTPUT'},
    ]


def _validation_checks(history: dict[int, dict], ratios: dict[int, dict],
                       base: dict, latest: int) -> list[dict]:
    """Validate the model's stated invariance assumptions from actual output.

    These are not unconditional PASS flags: each compares the base-year value with
    every forecast year and reports FAIL on a deviation or NOT_TESTABLE when the
    required field is absent.
    """
    base_year = int((base.get('assumptions') or {}).get('base_year') or latest)
    base_ratio = ratios.get(base_year) or {}
    forecast_years = base.get('years') or []
    checks: list[dict] = []

    def compare(check_id, base_value, forecast_values, tolerance, reason):
        if base_value is None or not forecast_values:
            checks.append({'id': check_id, 'status': 'NOT_TESTABLE',
                           'base_value': base_value, 'tolerance': tolerance,
                           'forecast_values': forecast_values,
                           'reason': reason + ' (required field missing or no forecast year)'})
            return
        deviations = [abs(float(value) - float(base_value))
                      for value in forecast_values if value is not None]
        if len(deviations) != len(forecast_values):
            checks.append({'id': check_id, 'status': 'NOT_TESTABLE',
                           'base_value': base_value, 'tolerance': tolerance,
                           'forecast_values': forecast_values,
                           'reason': reason + ' (one or more forecast values missing)'})
            return
        worst = max(deviations)
        checks.append({'id': check_id, 'status': 'PASS' if worst <= tolerance else 'FAIL',
                       'base_value': base_value, 'tolerance': tolerance,
                       'forecast_values': forecast_values, 'max_deviation': worst,
                       'reason': reason})

    base_operating_ratio = base_ratio.get('operating_other_liab_ratio')
    forecast_operating = []
    for year in forecast_years:
        revenue = (year.get('income_statement') or {}).get('revenue')
        operating = (year.get('balance_sheet') or {}).get('operating_other_liabilities')
        forecast_operating.append(None if not revenue else operating / revenue)
    compare('operating_other_liab_ratio_stable', base_operating_ratio,
            forecast_operating,
            max(0.01, abs(base_operating_ratio or 0.0) * 0.05),
            'Operating other liabilities grow with revenue at the base-year ratio')

    base_gap = base_ratio.get('cash_basis_gap')
    forecast_gaps = []
    for year in forecast_years:
        balance = year.get('balance_sheet') or {}
        monetary = balance.get('monetary_funds')
        equivalents = balance.get('cash_equivalents')
        forecast_gaps.append(None if None in (monetary, equivalents)
                             else monetary - equivalents)
    compare('cash_basis_gap_constant', base_gap, forecast_gaps,
            max(1.0, abs(base_gap or 0.0) * 0.01),
            'Monetary-funds vs cash-equivalents gap is held constant')

    base_unclassified = base_ratio.get('unclassified_liab')
    forecast_unclassified = [
        (year.get('balance_sheet') or {}).get('unclassified_liabilities')
        for year in forecast_years]
    compare('unclassified_liabilities_held_constant', base_unclassified,
            forecast_unclassified,
            max(1.0, abs(base_unclassified or 0.0) * 0.01),
            'Unclassified liabilities are held constant in nominal terms')
    return checks


def _quality_flags(anchor: dict, bridge: dict) -> list[dict]:
    """Warnings the UI must show; a zero residual does not prove a clean model."""
    flags: list[dict] = []
    if bridge.get('applicable'):
        flags.append({'code': 'Q4_ESTIMATED', 'severity': 'INFO',
                      'message': 'The current fiscal year is composed of disclosed '
                                 'year-to-date actuals and an estimated Q4.'})
        flags.append({'code': 'CAPEX_DA_ESTIMATED', 'severity': 'ATTENTION',
                      'message': 'Quarterly reports do not disclose CapEx or D&A; '
                                 'both are estimated from prior-year ratios.'})
        balancing = (bridge.get('balance_estimate') or {}).get('other_assets')
        if balancing is not None:
            flags.append({'code': 'BALANCING_RESIDUAL', 'severity': 'ATTENTION',
                          'message': 'Other assets on the composed year-end balance '
                                     'sheet are solved from the accounting identity and '
                                     'are marked BALANCING RESIDUAL / MODEL PLUG.'})
        flags.append({'code': 'CASH_END_ESTIMATED', 'severity': 'ATTENTION',
                      'message': 'Cash and cash equivalents for the composed year end '
                                 'are rolled from estimated Q4 CFO/CFI/CFF/FX flows.'})
        composed = bridge.get('composed') or {}
        flags.append({'code': 'Q4_MODEL_NOT_FULLY_VERIFIED', 'severity': 'ATTENTION',
                      'message': ('The composed year is not a fully verified annual '
                                  'statement: Q4 is estimated, other assets is a balancing '
                                  'residual, and missing inputs are '
                                  + (', '.join(composed.get('missing_inputs') or [])
                                     or 'reported in composed.missing_inputs') + '.')})
    if anchor.get('mode') == 'QUARTERLY':
        flags.append({'code': 'VALUATION_DATE_IS_COMPOSED_YEAR_END', 'severity': 'INFO',
                      'message': 'The valuation date, cash date and net-debt date are the '
                                 'composed fiscal year end. The Q4 cash and debt balances '
                                 'include estimated Q4 movement and are labelled.'})
    return flags


def _compose_anchor_year(bridge: dict, previous: dict, previous_ratios: dict) -> dict:
    """Build the anchor fiscal year: YTD actual flows plus a Q4 estimate.

    Fields the quarterly report does not disclose are filled from the previous
    fiscal year's structure and are listed in ``estimated_fields`` so the UI and the
    Excel export never present them as reported figures.
    """
    composed = bridge['composed']['fy_values']
    balance = bridge['balance_estimate']
    revenue_fy_prev = previous['values'].get('revenue') or 0
    revenue_fy = composed.get('revenue') or 0
    revenue_scale = (revenue_fy / revenue_fy_prev) if revenue_fy_prev else 1.0
    estimated = []
    values: dict[str, float | None] = {}
    for field in statements.FIELDS:
        if field == 'cash_begin':
            # Opening cash equivalents are the previous fiscal year's closing
            # cash-equivalent balance, not a revenue-scaled flow. Scaling the
            # prior year's opening balance here made the composed cash roll fail.
            values[field] = previous['values'].get('cash_end')
            continue
        if field in balance:
            values[field] = balance[field]
        elif field in composed:
            values[field] = composed[field]
        else:
            base = previous['values'].get(field)
            values[field] = None if base is None else base * revenue_scale
            if values[field] is not None:
                estimated.append(field)
    # Cash equivalents are not disclosed quarterly; hold the previous year's
    # monetary-funds-to-cash-equivalents gap constant instead of redefining cash.
    gap = previous_ratios.get('cash_basis_gap')
    if values.get('cash') is not None and gap is not None:
        values['cash_end'] = values['cash'] - gap
        estimated.append('cash_end')
    return {'filing': {'filing_id': bridge['anchor'].get('filing_id'),
                       'kind': 'q3',
                       'published_at': bridge['anchor'].get('published_at'),
                       'period_end': bridge['anchor'].get('period_end')},
            'values': values,
            'fields': {},
            'missing': [field for field, value in values.items() if value is None],
            'errors': [],
            'composed': True,
            'estimated_fields': sorted(set(estimated)),
            'value_status': bridge.get('value_status') or {},
            'balance_status': bridge.get('balance_status') or {},
            'balance_residual': (bridge.get('balance_estimate') or {}).get(
                'unexplained_other_assets_residual')}


def run(company: str, db_path, assumptions: dict | None = None,
        scenarios: Iterable[str] = ('base', 'bull', 'bear'),
        history_years=None, overrides: dict | None = None,
        as_of: str | None = None, mode: str = modes.MODE_UPLOADED) -> dict:
    """Full model payload for the API and the UI.

    ``as_of`` restricts the filings used for the historical statements: a report
    published after the analysis date is treated as unavailable. Uploaded mode
    derives its history window from the filings visible at that PIT unless the
    caller (a reviewed session) supplies the exact years.
    """
    resolved_as_of = (modes.DEMO_PIT if modes.is_fixed_demo(mode)
                      else (as_of or _today()))
    if modes.is_fixed_demo(mode):
        company = modes.DEMO_COMPANY
        history_years = modes.DEMO_INPUT_YEARS
    elif history_years is None:
        visible = statements.visible_annual_years(company, db_path, resolved_as_of)
        history_years = tuple(visible[-3:]) if visible else HISTORY_YEARS
    else:
        history_years = tuple(int(year) for year in history_years)
    anchor = anchor_module.resolve(company, resolved_as_of, db_path, mode)
    # Only the projection years may carry drivers. Q4 drivers are legal only when
    # the anchor is a quarterly filing, and they are keyed under ``q4_*``.
    _validate_assumption_years(assumptions, resolved_as_of, db_path, company, mode)
    bridge = quarterly.build(company, resolved_as_of, db_path,
                             q4_drivers=(assumptions or {}))
    history = statements.load_history(company, history_years, db_path, as_of=resolved_as_of)
    if modes.is_fixed_demo(mode):
        # 2025 is the evaluable target; 2026-2027 exist only to feed the DCF and are
        # never compared with actuals in this mode.
        projection_years = [modes.DEMO_TARGET_YEAR, modes.DEMO_TARGET_YEAR + 1,
                            modes.DEMO_TARGET_YEAR + 2]
    else:
        projection_years = modes.forward_years(
            int(anchor.get('fiscal_year') or max(FORECAST_YEARS)))
    anchor_year_payload = None
    if bridge.get('applicable'):
        composed_year = int(bridge['composed']['fiscal_year'])
        previous_year = composed_year - 1
        if previous_year in history:
            previous_ratios = historical_ratios({previous_year: history[previous_year]})[previous_year]
            anchor_year_payload = _compose_anchor_year(bridge, history[previous_year],
                                                       previous_ratios)
            history[composed_year] = anchor_year_payload
            projection_years = modes.forward_years(composed_year)
    # A filing published after the as-of date leaves that year empty; keep only
    # years that actually carry statements so ratios and the base year stay valid.
    history = {year: payload for year, payload in history.items()
               if (payload.get('values') or {}).get('revenue') is not None}
    applied_overrides = _apply_overrides(history, overrides)
    coverage = statements.coverage_report(history)
    ratios = historical_ratios(history)
    defaults = default_assumptions(history, ratios, projection_years,
                                   shares_outstanding=(DEFAULT_SHARES
                                                       if modes.is_fixed_demo(mode)
                                                       else None))
    # The share count must come from the latest annual report visible at the PIT;
    # the fixed demo must not use the 2025 post-buyback count at 2025-03-30.
    share_source = statements.share_capital(company, db_path, resolved_as_of)
    if share_source.get('shares'):
        defaults['shares_outstanding'] = share_source['shares']
    defaults['shares_outstanding_source'] = share_source
    # Deep-merge per-year assumption dictionaries: overriding only 2026 must not
    # delete the 2027/2028 entries.
    merged = dict(defaults)
    for key, value in (assumptions or {}).items():
        if isinstance(value, dict) and isinstance(defaults.get(key), dict):
            merged[key] = {**defaults[key], **value}
        else:
            merged[key] = value
    if isinstance(merged.get('shares_outstanding_source'), dict):
        # A reviewed manual share count replaces the filing-derived source; the
        # source record travels with the model and is never relabelled as a filing.
        share_source = merged['shares_outstanding_source']
    if not modes.is_fixed_demo(mode):
        supplied_shares = merged.get('shares_outstanding')
        if (not share_source.get('shares')
                and (not isinstance(supplied_shares, (int, float))
                     or isinstance(supplied_shares, bool)
                     or not math.isfinite(float(supplied_shares))
                     or float(supplied_shares) <= 0)):
            raise ValueError('MODEL_BLOCKED: shares_outstanding for ' + str(company)
                             + ' is missing or invalid under the current PIT; '
                               'supply the company-specific share count before modelling')
    base = forecast(history, ratios, merged, 'base', projection_years)
    if base.get('error'):
        raise ValueError('MODEL_BLOCKED: ' + str(base.get('error')) +
                         ' missing=' + ', '.join(str(item) for item in
                                                 (base.get('missing') or [])))
    scenario_payloads = {name: forecast(history, ratios, merged, name,
                                        projection_years)
                         for name in scenarios}
    valuation = dcf(history, ratios, base, merged)
    scenario_valuations = {
        name: dcf(history, ratios, payload, merged) for name, payload in scenario_payloads.items()}

    latest = max(history)  # noqa: F841 - kept for readability of the payload below
    valuation_date = _fiscal_year_end(latest)
    valuation_basis = {
        'model_version': MODEL_VERSION,
        'base_year': latest,
        'valuation_date': valuation_date,
        'net_debt_date': valuation_date,
        'cash_date': valuation_date,
        'debt_date': valuation_date,
        'discount_start_date': valuation_date,
        'first_forecast_year': (projection_years[0] if projection_years else None),
        'terminal_base_year': (projection_years[-1] if projection_years else None),
        'cash_and_debt_are_quarterly_composed': bool(bridge.get('applicable')),
        'scenario_basis_consistent': all(
            (item.get('valuation_date') == valuation_date
             and item.get('net_debt_date') == valuation_date)
            for item in scenario_valuations.values() if isinstance(item, dict)) if scenario_valuations else True,
        'share_capital': {
            'shares': share_source.get('shares'),
            'filing_id': share_source.get('filing_id'),
            'published_at': share_source.get('published_at'),
            'page': share_source.get('page'),
            'source_id': share_source.get('source_id'),
            **({'source_type': share_source.get('source_type'),
                'human_confirmed': bool(share_source.get('human_confirmed')),
                'unit': share_source.get('unit') or 'shares'}
               if share_source.get('source_type') else {}),
            'reason': share_source.get('reason'),
        },
        'nci': {
            'value': valuation.get('nci'),
            'deducted': bool(valuation.get('nci_deducted')),
            'source': valuation.get('nci_source'),
            'note': valuation.get('nci_note'),
        },
        'non_operating_financial_assets': {
            'value': valuation.get('non_operating_financial_assets'),
            'detail': valuation.get('non_operating_financial_assets_detail') or {},
            'source': valuation.get('non_operating_financial_assets_source'),
        },
        'wacc_source': PARAMETER_SOURCES['wacc'],
        'terminal_growth_source': PARAMETER_SOURCES['terminal_growth'],
    }
    validation_checks = _validation_checks(history, ratios, base, latest)
    validation_status = {item['id']: item['status'] for item in validation_checks}
    quality_flags = _quality_flags(anchor, bridge)
    if merged.get('payout_ratio_source') == 'MODEL_DEFAULT':
        quality_flags.append({
            'code': 'PAYOUT_MODEL_DEFAULT', 'severity': 'ATTENTION',
            'message': ('The annual report cash-dividend disclosure was unavailable; '
                        'the payout ratio defaults to 0. Replace it with a reviewed '
                        'cash-dividend assumption before relying on the forecast.')
        })
    if merged.get('revenue_growth_defaulted'):
        quality_flags.append({
            'code': 'REVENUE_GROWTH_DEFAULTED', 'severity': 'ATTENTION',
            'message': ('The historical revenue-growth base was unavailable; a visible '
                        '5% default is used. Replace it with an analyst assumption '
                        'before relying on the forecast.')
        })
    if not share_source.get('shares'):
        quality_flags.append({
            'code': 'SHARES_MODEL_DEFAULT', 'severity': 'ATTENTION',
            'message': ('The share-capital note was not disclosed at the PIT; the DCF '
                        'per-share value uses a model default share count. Enter the '
                        'share count explicitly before relying on per-share value.')
        })
    terminal_share = valuation.get('terminal_value_share')
    if terminal_share is not None and terminal_share > 0.75:
        quality_flags.append({
            'code': 'TERMINAL_VALUE_SHARE_HIGH', 'severity': 'ATTENTION',
            'message': (f'Terminal value is {terminal_share:.0%} of enterprise value. '
                        'This is a sensitivity risk, not a calculation error; test '
                        'WACC and terminal-growth assumptions before relying on it.')
        })
    equity_bridge = _equity_bridge(
        valuation, ratios, history,
        quarterly_composed=bool(bridge.get('applicable')),
        assumptions=merged)
    expected_equity = None
    if valuation.get('enterprise_value') is not None and valuation.get('net_debt') is not None:
        expected_equity = (float(valuation['enterprise_value'])
                           - float(valuation['net_debt'])
                           - float(valuation.get('nci') or 0.0)
                           + float(valuation.get('non_operating_financial_assets') or 0.0))
    equity_bridge_reconciles = bool(
        expected_equity is not None and valuation.get('equity_value') is not None
        and abs(float(valuation['equity_value']) - expected_equity) <= 1.0)
    return {
        'company': company,
        'company_name': modes.company_name(company),
        'model_version': MODEL_VERSION,
        'unit': statements.UNIT,
        'driver_definitions': drivers.definitions(),
        'history_years': list(history_years),
        'forecast_years': list(projection_years),
        'historical': {
            'statements': {year: {'filing': payload['filing'],
                                  'values': payload['values'],
                                  'fields': payload['fields'],
                                  'missing': payload['missing'],
                                  'warnings': payload['errors'],
                                  'value_status': payload.get('value_status') or {},
                                  'overrides': payload.get('overrides') or {},
                                  **({'unit_info': payload['unit_info']}
                                     if payload.get('unit_info') else {})}
                           for year, payload in history.items()},
            'ratios': ratios,
            'cash_basis': {year: {'monetary_funds': ratios[year]['cash_monetary'],
                                  'cash_equivalents': ratios[year]['cash_equivalents'],
                                  'difference': ratios[year]['cash_basis_gap']}
                           for year in history},
            'liability_classification': {year: ratios[year]['liability_breakdown']
                                         for year in history},
            'debt_change_reference': [
                {
                    'year': year,
                    'previous_year': year - 1,
                    'current_debt': ratios[year]['debt'],
                    'previous_debt': ratios.get(year - 1, {}).get('debt'),
                    'balance_sheet_change': (
                        ratios[year]['debt'] - ratios[year - 1]['debt']
                        if ratios[year]['debt'] is not None
                        and ratios.get(year - 1, {}).get('debt') is not None
                        else None),
                    'unit': 'CNY_thousand',
                    'note': ('Year-over-year change in the interest-bearing debt '
                             'balance. This is a balance-sheet reference, not a '
                             'statement of actual net borrowing cash flow.'),
                }
                for year in sorted(history) if year - 1 in history
            ],
        },
        'coverage': coverage,
        'assumptions': merged,
        'assumption_inputs': assumption_inputs(merged),
        'assumption_note': ASSUMPTION_NOTE,
        'parameter_sources': PARAMETER_SOURCES,
        'assumption_provenance': assumption_provenance(merged, ratios, history),
        'market_parameters': {
            'capm_wacc_available': False,
            'capm_calculator_available': True,
            'reason': ('No point-in-time risk-free rate, equity beta, equity risk '
                       'premium or cost of debt dataset is bundled. A user-supplied '
                       'CAPM calculator is available, but no market data is invented '
                       'and WACC/terminal growth remain analyst inputs.'),
        },
        'scenarios': scenario_payloads,
        'valuation': valuation,
        'valuation_basis': valuation_basis,
        'equity_bridge': equity_bridge,
        'scenario_valuations': scenario_valuations,
        'sensitivity': sensitivity(history, ratios, base, merged,
                                   current_valuation=valuation),
        'checks': base['checks'],
        'model_validation': {
            'balance_sheet_balances': base['checks']['balance_sheet_balances'],
            'cash_flow_ties': base['checks']['cash_flow_ties'],
            'cfo_reconciles_from_detail': base['checks']['cfo_reconciles_from_detail'],
            'drivers_within_bounds': base['checks']['drivers_within_bounds'],
            'tax_rate_defaulted': bool(merged.get('tax_rate_defaulted')),
            'terminal_value_share': terminal_share,
            'terminal_value_share_high': bool(terminal_share is not None
                                             and terminal_share > 0.75),
            'equity_bridge_reconciles': equity_bridge_reconciles,
            'nci_deducted': bool(valuation.get('nci_deducted')),
            'nci_value': valuation.get('nci'),
            'operating_other_liab_ratio_stable': validation_status.get(
                'operating_other_liab_ratio_stable', 'NOT_TESTABLE'),
            'cash_basis_gap_constant': validation_status.get(
                'cash_basis_gap_constant', 'NOT_TESTABLE'),
            'unclassified_liabilities_held_constant': validation_status.get(
                'unclassified_liabilities_held_constant', 'NOT_TESTABLE'),
            'validation_checks': validation_checks,
            'quarterly_model_complete': (False if bridge.get('applicable') else None),
            'quarterly_verification_status': (
                (bridge.get('composed') or {}).get('verification_status')
                if bridge.get('applicable') else 'NOT_APPLICABLE'),
            'quarterly_missing_inputs': (
                (bridge.get('composed') or {}).get('missing_inputs') or []
                if bridge.get('applicable') else []),
            'note': ('Residual checks alone do not validate a model: driver plausibility, '
                     'liability classification and cash-basis separation are reported '
                     'separately and can each fail.'),
        },
        'cash_basis': {
            'base_year': latest,
            'gap': ratios[latest]['cash_basis_gap'],
            'forecast_gap': base['years'][0]['balance_sheet']['cash_basis_gap'] if base['years'] else None,
            'note': CASH_BASIS_NOTE,
            'rows': [{'year': year,
                      'monetary_funds': ratios[year]['cash_monetary'],
                      'cash_equivalents': ratios[year]['cash_equivalents'],
                      'difference': ratios[year]['cash_basis_gap']}
                     for year in sorted(history)],
        },
        'liability_classification': {
            'note': LIABILITY_CLASSIFICATION_NOTE,
            'operating_fields': list(OPERATING_LIABILITY_FIELDS),
            'debt_fields': list(DEBT_FIELDS),
            'unclassified_fields': list(UNCLASSIFIED_LIABILITY_FIELDS),
            'base_year': latest,
            'operating_other': ratios[latest]['operating_other_liab'],
            'debt': ratios[latest]['debt'],
            'unclassified': ratios[latest]['unclassified_liab'],
            'unclassified_ratio': ratios[latest]['unclassified_liab_ratio'],
        },
        'mode': mode,
        'anchor': {
            'status': anchor.get('status'),
            'mode': anchor.get('mode'),
            'latest_actual_period': anchor.get('period_end'),
            'filing_published_at': anchor.get('published_at'),
            'filing_id': anchor.get('filing_id'),
            'fiscal_year': anchor.get('fiscal_year'),
            'quarter': anchor.get('quarter'),
            'research_as_of': resolved_as_of,
            'valuation_date': valuation_date,
            'net_debt_date': valuation_date,
            'cash_date': valuation_date,
            'debt_date': valuation_date,
            'discount_start_date': valuation_date,
            'forecast_start': (projection_years[0] if projection_years else None),
            'basis': ('LATEST_DISCLOSED_FILING_UNDER_PIT' if anchor.get('usable')
                      else 'FALLBACK_NO_USABLE_FILING'),
        },
        'periods': _period_status(anchor, history, projection_years, bridge),
        'quality_flags': quality_flags,
        'balance_audit': (None if not anchor_year_payload else {
            'reported_q3': (bridge.get('balance_estimate') or {}).get(
                'q3_reported_values'),
            'estimated_before_adjustment': (bridge.get('balance_estimate') or {}).get(
                'model_estimated_values_before_adjustment'),
            'unverified_adjustment': (bridge.get('balance_estimate') or {}).get(
                'unverified_q4_balancing_adjustment'),
            'final_reconciled': (bridge.get('balance_estimate') or {}).get(
                'final_reconciled_values'),
            'adjustment_is_verified': False,
            'q4_balance_basis': bridge.get('q4_balance_basis'),
        }),
        'anchor_year': (None if not anchor_year_payload else {
            'fiscal_year': bridge['composed']['fiscal_year'],
            'status': bridge['composed']['status'],
            'ytd_period_end': bridge['ytd']['period_end'],
            'ytd_months': bridge['composed']['ytd_months'],
            'remaining_months': bridge['composed']['remaining_months'],
            'ytd_values': bridge['ytd']['values'],
            'q4_estimate': bridge['q4_estimate'],
            'q4_basis': bridge['q4_basis'],
            'q4_balance_basis': bridge.get('q4_balance_basis'),
            'fy_values': bridge['composed']['fy_values'],
            'balance_estimate': bridge['balance_estimate'],
            'estimated_fields': anchor_year_payload['estimated_fields'],
            'value_status': bridge.get('value_status'),
            'balance_status': bridge.get('balance_status'),
            'balance_residual': anchor_year_payload.get('balance_residual'),
            'balancing_line': (bridge.get('balance_estimate') or {}).get('balancing_line'),
            'balancing_basis': (bridge.get('balance_estimate') or {}).get('balancing_basis'),
        }),
        'review_overrides': applied_overrides,
        'input_basis': ('REVIEWED_OVERRIDES_APPLIED' if applied_overrides
                        else 'ORIGINAL_EXTRACTION'),
        'limitations': MODEL_LIMITATIONS,
        'restatement': restatement_report(history),
        'not_wiki_facts': ('Forecast and valuation outputs are model assumptions and '
                           'are never written to the Verified Wiki.'),
    }
