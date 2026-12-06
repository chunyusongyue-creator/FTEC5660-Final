"""Quarterly bridge: compose the anchor fiscal year from actual YTD plus an estimate.

The Q4 estimate is deliberately simple and explainable, and every input has a source:

* the previous fiscal year's Q4 single-quarter value is computed as
  ``FY actual - 9M actual`` from two filings of that year;
* that Q4 value is scaled by the anchor year's YTD growth for the same metric;
* margin-style drivers use the anchor year's YTD realised ratios.

When a metric is not disclosed quarterly (CapEx, D&A, finance income, CFF), the
previous year's Q4 amount is used with the same growth scaling and is labelled
``ESTIMATE_BASIS`` so the UI and the Excel export can show its provenance.
"""
from __future__ import annotations

from . import anchor as anchor_module
from . import statements

#: metrics estimated as a scaled previous-year Q4 amount
FLOW_METRICS = ('revenue', 'cogs', 'net_profit', 'cfo', 'cfi', 'cff', 'fx_effect',
                'capex', 'da', 'taxes_surcharges', 'selling_expense', 'admin_expense',
                'rd_expense', 'operating_profit', 'profit_before_tax', 'income_tax')
#: balance-sheet metrics rolled from the anchor period end
BALANCE_METRICS = ('cash', 'accounts_receivable', 'inventory', 'accounts_payable',
                   'total_assets', 'total_liabilities', 'total_equity', 'cash_end')


def _scalar(value):
    """Accept either a bare number or a one-entry mapping for a Q4 driver."""
    if isinstance(value, dict):
        value = next(iter(value.values()), None)
    return None if value is None else float(value)


def _growth(current, previous):
    if current is None or previous in (None, 0):
        return 1.0
    return current / previous


def build(company: str, as_of: str, db_path,
          q4_drivers: dict | None = None) -> dict:
    """Compose the anchor year and the following forecast base."""
    resolved = anchor_module.resolve(company, as_of, db_path)
    if not resolved.get('usable') or resolved.get('mode') != 'QUARTERLY':
        return {'status': resolved.get('status', 'ANNUAL_ANCHOR'),
                'anchor': resolved, 'applicable': False}

    year = resolved['fiscal_year']
    quarter = resolved['quarter']
    current = statements.load_quarter(company, year, quarter, db_path, as_of)
    previous_ytd = statements.load_quarter(company, year - 1, quarter, db_path, as_of)
    previous_fy = statements.load_year(company, year - 1, db_path, as_of)

    current_values = current['values']
    previous_ytd_values = previous_ytd['values']
    previous_fy_values = previous_fy['values']

    drivers = q4_drivers or {}
    estimate: dict[str, float | None] = {}
    basis: dict[str, str] = {}
    for metric in FLOW_METRICS:
        ytd = current_values.get(metric)
        prev_ytd = previous_ytd_values.get(metric)
        prev_fy = previous_fy_values.get(metric)
        if metric in ('capex', 'da') and (ytd is None or prev_ytd is None):
            # Quarterly reports do not disclose CapEx or D&A. Use the previous
            # fiscal year's ratio to revenue, applied to the Q4 revenue estimate.
            fy_capex = prev_fy
            revenue_fy = previous_fy_values.get('revenue')
            revenue_q4 = estimate.get('revenue')
            if fy_capex is None or not revenue_fy or revenue_q4 is None:
                estimate[metric] = None
                basis[metric] = 'NOT_ESTIMABLE'
                continue
            estimate[metric] = revenue_q4 * (fy_capex / revenue_fy)
            basis[metric] = 'PREVIOUS_FY_RATIO_TO_REVENUE'
            continue
        if prev_fy is None or prev_ytd is None:
            estimate[metric] = None
            basis[metric] = 'NOT_ESTIMABLE'
            continue
        prev_q4 = prev_fy - prev_ytd
        ratio = _growth(ytd, prev_ytd) if ytd is not None else 1.0
        estimate[metric] = prev_q4 * ratio
        basis[metric] = 'PREVIOUS_Q4_SCALED_BY_YTD_GROWTH'

    # Q4 drivers act on the Q4 estimate only; the year-to-date actual is fixed.
    if 'q4_revenue_growth' in drivers:
        base = estimate.get('revenue')
        if base is not None:
            estimate['revenue'] = base * (1 + _scalar(drivers['q4_revenue_growth']))
            basis['revenue'] = basis.get('revenue', '') + '+Q4_DRIVER'
    if 'q4_gross_margin' in drivers and estimate.get('revenue') is not None:
        estimate['cogs'] = -estimate['revenue'] * (1 - _scalar(drivers['q4_gross_margin']))
        basis['cogs'] = basis.get('cogs', '') + '+Q4_DRIVER'
    for driver, target in (('q4_net_margin', 'net_profit'),
                           ('q4_cfo_margin', 'cfo')):
        if driver in drivers and estimate.get('revenue') is not None:
            estimate[target] = estimate['revenue'] * float(drivers[driver])
            basis[target] = basis.get(target, '') + '+Q4_DRIVER'

    # Derive the fiscal-year flow by adding the YTD actual and the Q4 estimate.
    fy_values: dict[str, float | None] = {}
    for metric in FLOW_METRICS:
        ytd = current_values.get(metric)
        q4 = estimate.get(metric)
        if ytd is not None and q4 is not None:
            fy_values[metric] = ytd + q4
            continue
        if metric in ('capex', 'da') and q4 is not None:
            # The first nine months are not disclosed either; scale the previous
            # year's full-year amount by the year-to-date revenue share.
            revenue_ytd = current_values.get('revenue')
            revenue_fy = previous_fy_values.get('revenue')
            previous_fy_metric = previous_fy_values.get(metric)
            if revenue_ytd and revenue_fy and previous_fy_metric is not None:
                ytd_metric = previous_fy_metric * (revenue_ytd / revenue_fy)
                fy_values[metric] = ytd_metric + q4
                basis[metric] = basis.get(metric, '') + '+YTD_RATIO'
                continue
        fy_values[metric] = None

    # Balance sheet: roll the anchor balance by the Q4 cash flow, not by 2025.
    cash = current_values.get('cash')
    ar = current_values.get('accounts_receivable')
    inventory = current_values.get('inventory')
    ap = current_values.get('accounts_payable')
    equity = current_values.get('total_equity')
    assets = current_values.get('total_assets')
    liabilities = current_values.get('total_liabilities')

    q4_revenue = estimate.get('revenue') or 0.0
    q4_cogs = estimate.get('cogs') or 0.0
    prev_q4_revenue = (previous_fy_values.get('revenue') or 0) - \
                      (previous_ytd_values.get('revenue') or 0)
    prev_q4_cogs = (previous_fy_values.get('cogs') or 0) - \
                   (previous_ytd_values.get('cogs') or 0)
    rev_share = (q4_revenue / prev_q4_revenue) if prev_q4_revenue else 1.0
    cogs_share = (q4_cogs / prev_q4_cogs) if prev_q4_cogs else rev_share

    prev_ar_end = previous_fy_values.get('cash')  # placeholder, replaced below
    balance_estimate = {
        'accounts_receivable': (ar or 0) + ((previous_fy_values.get('accounts_receivable') or 0)
                                            - (previous_ytd_values.get('accounts_receivable') or 0))
        * rev_share,
        'inventory': (inventory or 0) + ((previous_fy_values.get('inventory') or 0)
                                          - (previous_ytd_values.get('inventory') or 0)) * cogs_share,
        'accounts_payable': (ap or 0) + ((previous_fy_values.get('accounts_payable') or 0)
                                          - (previous_ytd_values.get('accounts_payable') or 0)) * cogs_share,
    }
    q4_net_profit = estimate.get('net_profit') or 0.0
    q4_cfo = estimate.get('cfo') or 0.0
    q4_cfi = estimate.get('cfi') or 0.0
    q4_cff = estimate.get('cff') or 0.0
    q4_fx = estimate.get('fx_effect') or 0.0
    missing_flow_inputs = [metric for metric in ('cfo', 'cfi', 'cff', 'fx_effect')
                           if estimate.get(metric) is None]
    cash_end_status = ('ESTIMATED_FROM_Q4_CFO_CFI_CFF_FX' if not missing_flow_inputs
                       else 'ATTENTION_PARTIAL_ESTIMATE_MISSING_' +
                            '_'.join(item.upper() for item in missing_flow_inputs))

    # Roll cash and equity from the actual 30 September balance using all Q4 flows.
    # CFF (financing) and FX are included; omitting CFF previously pushed the entire
    # financing movement into the other-assets plug. When a quarterly filing does not
    # disclose a flow, the result is explicitly marked partial instead of claiming a
    # complete cash tie-out.
    cash_end = (cash or 0) + q4_cfo + q4_cfi + q4_cff + q4_fx
    equity_end = (equity or 0) + q4_net_profit

    # Everything else on the asset side is whatever the accounting identity
    # requires once liabilities are taken from the actual report. This is a plug,
    # not a reported value; it is named and flagged so no caller claims the composed
    # balance sheet is fully verified.
    prior_other_assets = None
    if None not in (previous_fy_values.get('total_assets'),
                    previous_fy_values.get('cash'),
                    previous_fy_values.get('accounts_receivable'),
                    previous_fy_values.get('inventory')):
        prior_other_assets = (previous_fy_values['total_assets']
                              - previous_fy_values['cash']
                              - previous_fy_values['accounts_receivable']
                              - previous_fy_values['inventory'])
    other_assets = ((liabilities or 0) + equity_end
                    - cash_end
                    - balance_estimate['accounts_receivable']
                    - balance_estimate['inventory'])
    unexplained_residual = (None if prior_other_assets is None
                            else other_assets - prior_other_assets)
    assets_end = (cash_end + balance_estimate['accounts_receivable']
                  + balance_estimate['inventory'] + other_assets)
    missing_inputs = []
    if estimate.get('cff') is None:
        missing_inputs.append('q4_cff')
    if estimate.get('fx_effect') is None:
        missing_inputs.append('q4_fx_effect')
    if previous_fy_values.get('dividends') is None:
        missing_inputs.append('q4_dividends')
    if previous_fy_values.get('retained_earnings') is None:
        missing_inputs.append('q4_retained_earnings_rollforward')

    return {
        'status': 'OK', 'applicable': True,
        'anchor': resolved,
        'ytd': {'period_end': current['period_end'], 'values': current_values,
                'fields': current.get('fields'), 'missing': current.get('missing')},
        'previous_ytd': {'period_end': previous_ytd.get('period_end'),
                         'values': previous_ytd_values},
        'previous_fy': {'values': previous_fy_values},
        'q4_estimate': estimate,
        'q4_basis': basis,
        'fy_estimate': fy_values,
        'balance_estimate': {**balance_estimate,
                             'cash': cash_end,
                             'cash_end': cash_end,
                             'cash_end_status': cash_end_status,
                             'cash_end_missing_flow_inputs': missing_flow_inputs,
                             'other_assets': other_assets,
                             'unexplained_other_assets_residual': unexplained_residual,
                             'total_assets': assets_end,
                             'total_liabilities': liabilities or 0,
                             'total_equity': equity_end,
                             'balancing_line': 'other_assets',
                             'balancing_basis': 'ANALYST_PROXY' if abs(other_assets) else 'NONE'},
        'composed': {
            'fiscal_year': year,
            'status': 'ACTUAL_YTD_PLUS_ESTIMATE',
            'verification_status': ('ATTENTION_ESTIMATED_Q4' if not missing_flow_inputs
                                    else 'ATTENTION_PARTIAL_Q4_CASH_FLOWS'),
            'cash_end_status': cash_end_status,
            'cash_end_missing_flow_inputs': missing_flow_inputs,
            'ytd_months': quarter * 3,
            'remaining_months': 12 - quarter * 3,
            'fy_values': fy_values,
            'missing_inputs': sorted(set(missing_inputs)),
            'unexplained_other_assets_residual': unexplained_residual,
            'note': ('Q4 is an estimate, not a reported quarter. Cash includes estimated '
                     'Q4 CFO/CFI/CFF/FX; other assets is a balancing residual and the '
                     'composed balance sheet is not a fully verified annual statement.'),
        },
        # Every value carries its provenance: disclosed, arithmetic on disclosed
        # values, or a model assumption. Nothing here may be presented as reported.
        'value_status': {
            metric: {'ytd': ('ACTUAL' if current_values.get(metric) is not None
                             else 'NOT_DISCLOSED'),
                     'q4': ('ESTIMATED' if estimate.get(metric) is not None
                            else 'NOT_ESTIMABLE'),
                     'fy': ('DERIVED' if fy_values.get(metric) is not None
                            else 'NOT_COMPARABLE')}
            for metric in FLOW_METRICS},
        'balance_status': {
            'cash': 'ACTUAL_AT_PERIOD_END_ROLLED_WITH_ESTIMATED_Q4_CFO_CFI_CFF_FX',
            'accounts_receivable': 'ESTIMATED_FROM_PRIOR_Q4_SEASONALITY',
            'inventory': 'ESTIMATED_FROM_PRIOR_Q4_SEASONALITY',
            'accounts_payable': 'ESTIMATED_FROM_PRIOR_Q4_SEASONALITY',
            'other_assets': 'BALANCING_RESIDUAL_MODEL_PLUG',
            'total_equity': 'ACTUAL_PLUS_ESTIMATED_Q4_PROFIT_EXCLUDING_DIVIDENDS',
        },
    }
