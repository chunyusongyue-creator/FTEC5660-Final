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
BALANCE_METRICS = tuple(field for field, (statement, _labels) in statements.FIELDS.items()
                        if statement == 'balance_sheet') + ('cash_end',)
#: financing balances have no reliable revenue-linked Q4 driver: carry Q3 actual
DEBT_BALANCE_METRICS = ('short_term_debt', 'current_portion_lt_debt',
                        'long_term_debt', 'bonds_payable', 'lease_liability')
OPERATING_LIABILITY_METRICS = ('notes_payable', 'contract_liabilities',
                               'payroll_payable', 'taxes_payable',
                               'other_payables')
UNCLASSIFIED_LIABILITY_METRICS = (
    'other_current_liabilities', 'trading_fin_liabilities',
    'derivative_fin_liabilities', 'deposits_taken', 'provisions',
    'deferred_tax_liability', 'other_noncurrent_liabilities',
    'deferred_income', 'lt_payroll_payable')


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

    # Balance sheet: use the actual 30 September point-in-time balances for every
    # disclosed line, then estimate only the remaining Q4 movement from the prior
    # year's same-quarter seasonal change.  The old code used only four lines and fell
    # back to the prior annual report for everything else; that discarded real Q3
    # debt, lease, notes and contract-liability balances.
    missing_flow_inputs = [metric for metric in ('cfo', 'cfi', 'cff', 'fx_effect')
                           if estimate.get(metric) is None]
    cash_end_status = ('ESTIMATED_FROM_Q4_CFO_CFI_CFF_FX' if not missing_flow_inputs
                       else 'ATTENTION_PARTIAL_ESTIMATE_MISSING_' +
                            '_'.join(item.upper() for item in missing_flow_inputs))

    revenue_ytd = current_values.get('revenue')
    previous_revenue_ytd = previous_ytd_values.get('revenue')
    revenue_scale = _growth(revenue_ytd, previous_revenue_ytd)

    def _q4_balance(field: str, scale: float) -> tuple[float | None, str]:
        actual = current_values.get(field)
        if actual is None:
            prior_fy = previous_fy_values.get(field)
            if prior_fy is None:
                return None, 'NOT_DISCLOSED'
            return prior_fy * scale, 'ESTIMATED_FROM_PRIOR_FY_SCALED'
        prior_q3 = previous_ytd_values.get(field)
        prior_fy = previous_fy_values.get(field)
        if prior_q3 is not None and prior_fy is not None:
            return actual + (prior_fy - prior_q3) * scale, \
                'ACTUAL_Q3_PLUS_PRIOR_Q4_CHANGE_SCALED'
        return actual, 'ACTUAL_Q3_CARRIED_AS_Q4_ESTIMATE'

    balance_estimate: dict[str, float | None] = {}
    balance_status: dict[str, str] = {}
    q4_balance_basis: dict[str, dict] = {}
    for field in BALANCE_METRICS:
        if field in ('cash', 'cash_end'):
            continue
        if field in DEBT_BALANCE_METRICS:
            actual = current_values.get(field)
            prior_q3 = previous_ytd_values.get(field)
            prior_fy = previous_fy_values.get(field)
            prior_q4_change = (prior_fy - prior_q3
                               if None not in (prior_fy, prior_q3) else None)
            if actual is not None:
                # Financing decisions are not a revenue-linked accrual.  A prior
                # year's Q4 debt movement is retained for audit only and is not
                # scaled by revenue.  With no reliable financing driver, keep the
                # disclosed Q3 balance and label the uncertainty.
                balance_estimate[field] = actual
                balance_status[field] = 'ACTUAL_Q3_HELD_Q4_NO_RELIABLE_DRIVER'
                q4_balance_basis[field] = {
                    'method': 'ACTUAL_Q3_HELD_Q4',
                    'q3_actual': actual,
                    'prior_year_q4_actual_change': prior_q4_change,
                    'applied_change': 0.0,
                    'uncertainty': 'Q4 financing balance not disclosed; no revenue scaling applied',
                }
            else:
                balance_estimate[field], balance_status[field] = _q4_balance(
                    field, revenue_scale)
                q4_balance_basis[field] = {
                    'method': balance_status[field],
                    'q3_actual': None,
                    'prior_year_q4_actual_change': prior_q4_change,
                    'applied_change': (None if balance_estimate[field] is None
                                       else balance_estimate[field]),
                    'uncertainty': 'Q3 debt balance missing; fallback is not a verified actual',
                }
            continue
        scale = revenue_scale if field not in ('inventory', 'accounts_payable') \
            else _growth(current_values.get('cogs'), previous_ytd_values.get('cogs'))
        balance_estimate[field], balance_status[field] = _q4_balance(field, scale)
        q4_balance_basis[field] = {
            'method': balance_status[field],
            'q3_actual': current_values.get(field),
            'prior_year_q4_actual_change': (
                None if None in (previous_fy_values.get(field),
                                 previous_ytd_values.get(field))
                else previous_fy_values.get(field) - previous_ytd_values.get(field)),
            'applied_change': (None if balance_estimate[field] is None
                              or current_values.get(field) is None
                              else balance_estimate[field] - current_values[field]),
        }

    liability_components = (('accounts_payable',)
                            + OPERATING_LIABILITY_METRICS
                            + DEBT_BALANCE_METRICS
                            + UNCLASSIFIED_LIABILITY_METRICS)
    missing_liability_components = [field for field in liability_components
                                    if balance_estimate.get(field) is None]
    if missing_liability_components:
        total_liabilities_estimate = None
        total_liabilities_status = ('INCOMPLETE:' +
                                    ','.join(missing_liability_components))
    else:
        total_liabilities_estimate = sum(
            balance_estimate[field] for field in liability_components)
        total_liabilities_status = 'SUM_OF_Q3_ACTUAL_PLUS_Q4_ESTIMATED_COMPONENTS'
    balance_estimate['total_liabilities'] = total_liabilities_estimate
    balance_status['total_liabilities'] = total_liabilities_status

    # Cash is a point-in-time balance too.  A quarterly report discloses monetary
    # funds but normally not the cash-flow statement's ending cash equivalents; keep
    # the prior annual monetary-funds/equivalents gap and roll the estimated Q4 cash
    # flows from the actual Q3 monetary-funds balance.
    q3_cash = current_values.get('cash')
    q3_cash_end = current_values.get('cash_end')
    prior_cash = previous_fy_values.get('cash')
    prior_cash_end = previous_fy_values.get('cash_end')
    prior_gap = (prior_cash - prior_cash_end
                 if None not in (prior_cash, prior_cash_end) else None)
    if q3_cash_end is not None:
        cash_end_base = q3_cash_end
        cash_status_base = 'ACTUAL_Q3_CASH_EQUIVALENTS'
    elif q3_cash is not None and prior_gap is not None:
        cash_end_base = q3_cash - prior_gap
        cash_status_base = 'DERIVED_Q3_CASH_EQUIVALENTS_FROM_PRIOR_GAP'
    elif q3_cash is not None:
        cash_end_base = q3_cash
        cash_status_base = 'ACTUAL_Q3_MONETARY_FUNDS_AS_PROXY'
    else:
        cash_end_base = None
        cash_status_base = 'NOT_DISCLOSED'
    if cash_end_base is None:
        cash_end = None
    else:
        cash_end = (cash_end_base + (estimate.get('cfo') or 0)
                    + (estimate.get('cfi') or 0) + (estimate.get('cff') or 0)
                    + (estimate.get('fx_effect') or 0))
    cash = (cash_end + prior_gap
            if cash_end is not None and prior_gap is not None else cash_end)
    balance_estimate['cash_end'] = cash_end
    balance_estimate['cash'] = cash
    balance_status['cash_end'] = cash_status_base + '+Q4_ESTIMATED_CF'
    balance_status['cash'] = (cash_status_base + '+Q4_ESTIMATED_CF+HELD_CASH_BASIS_GAP'
                              if prior_gap is not None else balance_status['cash_end'])

    # Other assets is the residual of the asset side, but it is built from the actual
    # Q3 residual plus the estimated Q4 movement; it is not forced to a value just to
    # make the balance sheet tie.  Any remaining difference is reported explicitly.
    q3_other_assets = None
    if None not in (current_values.get('total_assets'), q3_cash,
                    current_values.get('accounts_receivable'),
                    current_values.get('inventory')):
        q3_other_assets = (current_values['total_assets'] - q3_cash
                           - current_values['accounts_receivable']
                           - current_values['inventory'])
    prior_q3_other_assets = None
    if None not in (previous_ytd_values.get('total_assets'),
                    previous_ytd_values.get('cash'),
                    previous_ytd_values.get('accounts_receivable'),
                    previous_ytd_values.get('inventory')):
        prior_q3_other_assets = (previous_ytd_values['total_assets']
                                 - previous_ytd_values['cash']
                                 - previous_ytd_values['accounts_receivable']
                                 - previous_ytd_values['inventory'])
    prior_fy_other_assets = None
    if None not in (previous_fy_values.get('total_assets'),
                    previous_fy_values.get('cash'),
                    previous_fy_values.get('accounts_receivable'),
                    previous_fy_values.get('inventory')):
        prior_fy_other_assets = (previous_fy_values['total_assets']
                                 - previous_fy_values['cash']
                                 - previous_fy_values['accounts_receivable']
                                 - previous_fy_values['inventory'])
    other_assets_estimated = q3_other_assets
    if None not in (q3_other_assets, prior_q3_other_assets, prior_fy_other_assets):
        other_assets_estimated = (q3_other_assets + (prior_fy_other_assets
                                                      - prior_q3_other_assets)
                                  * revenue_scale)

    # Roll equity with the estimated Q4 net profit.  The accounting identity is
    # made explicit in three layers: the reported Q3 identity, the model estimate
    # before any balancing adjustment, and the final reconciled estimate.  The Q4
    # residual is applied only as a separately named, unverified adjustment; it is
    # never labelled as reported or verified assets.
    q4_net_profit = estimate.get('net_profit') or 0.0
    equity_end = ((current_values.get('total_equity') or 0.0) + q4_net_profit
                  if current_values.get('total_equity') is not None else None)
    liabilities_end = balance_estimate.get('total_liabilities')
    ar_end = balance_estimate.get('accounts_receivable')
    inventory_end = balance_estimate.get('inventory')
    assets_before_adjustment = None
    if None not in (cash_end, ar_end, inventory_end, other_assets_estimated):
        assets_before_adjustment = (cash_end + ar_end + inventory_end
                                    + other_assets_estimated)
    balancing_adjustment = None
    if None not in (assets_before_adjustment, liabilities_end, equity_end):
        balancing_adjustment = (liabilities_end + equity_end
                                - assets_before_adjustment)
    other_assets = (other_assets_estimated + balancing_adjustment
                    if other_assets_estimated is not None
                    and balancing_adjustment is not None else other_assets_estimated)
    assets_end = None
    if assets_before_adjustment is not None and balancing_adjustment is not None:
        assets_end = assets_before_adjustment + balancing_adjustment
    balance_residual_before_adjustment = (
        None if None in (assets_before_adjustment, liabilities_end, equity_end)
        else assets_before_adjustment - liabilities_end - equity_end)
    balance_residual = (None if None in (assets_end, liabilities_end, equity_end)
                        else assets_end - liabilities_end - equity_end)
    balance_estimate.update({
        'q3_reported_values': {
            'total_assets': current_values.get('total_assets'),
            'total_liabilities': current_values.get('total_liabilities'),
            'total_equity': current_values.get('total_equity'),
            'cash': current_values.get('cash'),
            'short_term_debt': current_values.get('short_term_debt'),
        },
        'model_estimated_values_before_adjustment': {
            'total_assets': assets_before_adjustment,
            'total_liabilities': liabilities_end,
            'total_equity': equity_end,
            'other_assets': other_assets_estimated,
        },
        'unverified_q4_balancing_adjustment': balancing_adjustment,
        'final_reconciled_values': {
            'total_assets': assets_end,
            'total_liabilities': liabilities_end,
            'total_equity': equity_end,
            'balance_residual': balance_residual,
        },
        'adjustment_is_verified': False,
        'other_assets': other_assets,
        'other_assets_estimated_from_q3_and_q4': other_assets_estimated,
        'total_assets': assets_end,
        'total_liabilities': liabilities_end,
        'total_equity': equity_end,
        'balance_residual': balance_residual,
        'balance_residual_before_adjustment': balance_residual_before_adjustment,
        'unexplained_other_assets_residual': balancing_adjustment,
        'cash_end_status': cash_end_status,
        'cash_end_missing_flow_inputs': missing_flow_inputs,
        'balancing_line': 'other_assets',
        'balancing_basis': ('EXPOSED_Q4_BALANCE_RESIDUAL'
                            if balancing_adjustment is not None
                            and abs(balancing_adjustment) >= 1 else 'NONE'),
    })
    balance_status['other_assets'] = (
        'Q4_BALANCING_ADJUSTMENT_NOT_VERIFIED_NOT_REPORTED_ASSET'
        if other_assets is not None else 'NOT_DISCLOSED')
    balance_status['total_assets'] = (
        'RECONCILED_WITH_NOT_VERIFIED_Q4_BALANCING_ADJUSTMENT'
        if balancing_adjustment is not None and abs(balancing_adjustment) >= 1
        else 'ACTUAL_Q3_PLUS_ESTIMATED_Q4')
    balance_status['total_equity'] = 'ACTUAL_Q3_PLUS_ESTIMATED_Q4_PROFIT'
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
                'fields': current.get('fields'), 'missing': current.get('missing'),
                'filing': current.get('filing')},
        'previous_ytd': {'period_end': previous_ytd.get('period_end'),
                         'values': previous_ytd_values,
                         'filing': previous_ytd.get('filing')},
        'previous_fy': {'values': previous_fy_values,
                        'filing': previous_fy.get('filing')},
        'q4_estimate': estimate,
        'q4_basis': basis,
        'q4_balance_basis': q4_balance_basis,
        'fy_estimate': fy_values,
        'balance_estimate': balance_estimate,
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
            'unexplained_other_assets_residual': balancing_adjustment,
            'balance_residual': balance_residual,
            'balance_residual_before_adjustment': balance_residual_before_adjustment,
            'adjustment_is_verified': False,
            'note': ('Q4 is an estimate, not a reported quarter. Cash includes estimated '
                     'Q4 CFO/CFI/CFF/FX; all point-in-time lines start from the actual '
                     'Q3 balance and are labelled. Any remaining balance residual is '
                     'reported, not hidden in a plug.'),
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
        'balance_status': balance_status,
    }
