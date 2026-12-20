"""Manual and CAPM-based WACC calculation.

All arithmetic is deterministic Python.  The calculator never invents a market
parameter: the user supplies Rf, beta, ERP, cost of debt, price/dates and a source.
Reviewed tax rate, interest-bearing debt and share count can be prefilled from the
same reviewed model basis.  A reviewed value that is missing or abnormal must be
replaced by an explicit manual input; it is never silently clipped.
"""
from __future__ import annotations

import datetime
import math

MANUAL_CLASSIFICATION = 'ILLUSTRATIVE_ANALYST_ASSUMPTION'
CAPM_CLASSIFICATION = 'CAPM_USER_SUPPLIED_MARKET_INPUTS'
EXAMPLE_SOURCE = 'EXAMPLE_ONLY_NOT_REAL_MARKET_DATA'
WACC_WARNING_ZH = {
    'Manual WACC is an illustrative analyst input, not a market-derived estimate.':
        '手动 WACC 是示例性分析输入，不是市场推导估计。',
    'Negative beta supplied; verify the market-data source.':
        '输入的 Beta 为负，请核对市场数据来源。',
    'Equity risk premium is outside 0%-30%; verify the source.':
        '股权风险溢价超出 0%-30%，请核对来源。',
    'Reviewed interest-bearing debt is used at book value as a proxy for debt market value.':
        '审核后的有息债务按账面价值作为债务市值的代理值。',
    'Debt value is a manual analyst input, not a market quote.':
        '债务价值是人工分析输入，不是市场报价。',
    'The disclosed gross interest expense is a historical effective cost, not a market '
    'cost of debt; the CAPM pre-tax cost of debt is an explicit user-supplied market '
    'input. Net finance income is NOT used as the interest rate.':
        '已披露的利息费用是历史有效成本，不是市场债务成本；CAPM 的税前债务成本'
        '由用户明确提供市场输入。不会用净财务收益代替利率。',
}
WACC_LIMITATION_ZH = {
    'No market risk-free rate, beta, equity risk premium or cost of debt is '
    'bundled; switch to CAPM and supply dated inputs to derive WACC.':
        '系统未内置无风险利率、Beta、股权风险溢价或债务成本；请切换到 CAPM '
        '并提供带日期的输入以推导 WACC。',
    'Equity market value and debt value are compared in CNY million; reviewed '
    'debt is converted from CNY thousand with an explicit /1,000 step.':
        '股权市值与债务价值均以人民币百万元比较；审核后的债务从人民币千元按 /1,000 换算。',
    'Market inputs are user-supplied and dated; no live market-data API is '
    'bundled and no CAPM parameter is fabricated by the system.':
        '市场输入由用户提供并附日期；系统未接入实时市场数据 API，也不会编造 CAPM 参数。',
    'The reviewed interest-bearing debt balance is used at book value as a '
    'disclosure-labelled proxy for debt market value.':
        '审核后的有息债务余额按账面价值使用，并标明其为债务市值的代理值。',
    'The reviewed effective tax rate is used only if it is available and '
    'within 0%-50%; otherwise the user must provide an explicit rate.':
        '审核后的有效税率仅在可用且位于 0%-50% 时使用；否则用户必须明确提供税率。',
    'The disclosed gross interest expense is a historical effective cost, not a '
    'market cost of debt; the pre-tax cost of debt is a market/analyst input.':
        '已披露的利息费用是历史有效成本，不是市场债务成本；税前债务成本为市场/分析输入。',
}
CLASSIFICATION_ZH = {
    MANUAL_CLASSIFICATION: '示例性分析假设',
    CAPM_CLASSIFICATION: '用户提供市场输入的 CAPM',
}


def _bilingual(result: dict) -> dict:
    warnings = list(result.get('warnings') or [])
    limitations = list(result.get('limitations') or [])
    result['warnings_en'] = warnings
    result['warnings_zh'] = [WACC_WARNING_ZH.get(item, item) for item in warnings]
    result['limitations_en'] = limitations
    result['limitations_zh'] = [WACC_LIMITATION_ZH.get(item, item)
                                 for item in limitations]
    result['classification_zh'] = CLASSIFICATION_ZH.get(
        result.get('classification'), result.get('classification'))
    return result
#: Equity value and debt value are compared in CNY million.  The statement model
#: stores amounts in CNY thousand; the reviewed debt is converted explicitly in the
#: API context (one million = one thousand thousand).
MARKET_VALUE_UNIT = 'CNY_million'
SHARE_PRICE_UNIT = 'CNY_per_share'
SHARES_UNIT = 'shares'


class WaccInputError(ValueError):
    """Invalid or incomplete calculator input (HTTP 422 in the API)."""


def _number(name: str, value, *, required: bool = True, allow_none: bool = False):
    if value is None:
        if allow_none:
            return None
        if required:
            raise WaccInputError(f'{name} is required')
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WaccInputError(f'{name} must be numeric')
    number = float(value)
    if not math.isfinite(number):
        raise WaccInputError(f'{name} must be finite')
    return number


def _date(name: str, value, *, required: bool = True) -> str | None:
    if value in (None, ''):
        if required:
            raise WaccInputError(f'{name} is required (ISO date)')
        return None
    try:
        parsed = datetime.date.fromisoformat(str(value))
    except ValueError as exc:
        raise WaccInputError(f'{name} must be an ISO date (YYYY-MM-DD)') from exc
    return parsed.isoformat()


def _date_not_after(name: str, value: str | None, research_pit: str,
                    *, required: bool = True) -> str | None:
    if value in (None, ''):
        if required:
            raise WaccInputError(f'{name} is required (ISO date)')
        return None
    parsed = datetime.date.fromisoformat(str(value))
    pit = datetime.date.fromisoformat(str(research_pit))
    if parsed > pit:
        raise WaccInputError(f'{name} is after the research PIT ({research_pit})')
    return parsed.isoformat()


def _reviewed_value(reviewed: dict, key: str, field: str, *, positive: bool = True):
    block = (reviewed or {}).get(key) or {}
    value = block.get('value')
    if not block.get('available') or value is None:
        return None, block
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None, block
    if not math.isfinite(number):
        return None, block
    if positive and number <= 0:
        return None, block
    return number, block


def _weights(equity_value: float, debt_value: float, *, weight_mode: str,
             equity_weight, debt_weight) -> tuple[float, float, list[str]]:
    total = equity_value + debt_value
    if total <= 0:
        raise WaccInputError('equity plus debt must be positive')
    implied_equity = equity_value / total
    implied_debt = debt_value / total
    warnings = []
    if weight_mode == 'manual':
        equity_weight = _number('equity_weight', equity_weight)
        debt_weight = _number('debt_weight', debt_weight)
        if equity_weight < 0 or debt_weight < 0:
            raise WaccInputError('equity_weight and debt_weight must be non-negative')
        if abs((equity_weight + debt_weight) - 1.0) > 1e-6:
            raise WaccInputError('equity_weight + debt_weight must equal 1')
        return equity_weight, debt_weight, warnings
    if weight_mode != 'calculated':
        raise WaccInputError("weight_mode must be 'calculated' or 'manual'")
    return implied_equity, implied_debt, warnings


def _base_result(*, mode: str, wacc: float, terminal_growth: float,
                 classification: str) -> dict:
    if not math.isfinite(wacc) or wacc <= 0:
        raise WaccInputError('WACC must be positive and finite')
    if not math.isfinite(terminal_growth):
        raise WaccInputError('terminal_growth must be finite')
    if wacc <= terminal_growth:
        raise WaccInputError('WACC must exceed terminal growth')
    return {
        'status': 'OK',
        'mode': mode,
        'method': mode,
        'classification': classification,
        'wacc': round(float(wacc), 8),
        'terminal_growth': round(float(terminal_growth), 8),
        'wacc_exceeds_terminal_growth': True,
    }


def calculate_manual(manual_wacc, terminal_growth) -> dict:
    wacc = _number('manual_wacc', manual_wacc)
    growth = _number('terminal_growth', terminal_growth)
    result = _base_result(mode='manual', wacc=wacc, terminal_growth=growth,
                          classification=MANUAL_CLASSIFICATION)
    result.update({
        'inputs': {'manual_wacc': wacc, 'terminal_growth': growth},
        'derived': {
            'cost_of_equity': None, 'after_tax_cost_of_debt': None,
            'equity_weight': None, 'debt_weight': None,
            'equity_value': None, 'debt_value': None,
        },
        'formula': {
            'manual': 'WACC = analyst input (illustrative)',
        },
        'sources': {'manual_wacc': 'ANALYST_INPUT'},
        'dates': {},
        'units': {'wacc': 'decimal'},
        'warnings': ['Manual WACC is an illustrative analyst input, not a market-derived estimate.'],
        'example_only': False,
        'limitations': [
            'No market risk-free rate, beta, equity risk premium or cost of debt is '
            'bundled; switch to CAPM and supply dated inputs to derive WACC.',
        ],
    })
    return _bilingual(result)


def calculate_capm(inputs: dict, reviewed: dict, *, research_pit: str,
                   valuation_date: str, terminal_growth) -> dict:
    """Standard CAPM WACC from explicitly dated, user-supplied market inputs."""
    research_pit = _date('research_pit', research_pit)
    valuation_date = _date('valuation_date', valuation_date)
    growth = _number('terminal_growth', terminal_growth)
    source = str(inputs.get('market_data_source') or '').strip()
    if not source:
        raise WaccInputError('market_data_source is required for market parameters')
    example_only = source.upper().startswith(EXAMPLE_SOURCE)

    risk_free = _number('risk_free_rate', inputs.get('risk_free_rate'))
    beta = _number('beta', inputs.get('beta'))
    erp = _number('equity_risk_premium', inputs.get('equity_risk_premium'))
    rd = _number('pre_tax_cost_of_debt', inputs.get('pre_tax_cost_of_debt'))
    if rd < 0:
        raise WaccInputError('pre_tax_cost_of_debt must be non-negative')
    if beta < 0:
        pass  # unusual but mathematically valid; recorded as a warning below
    if risk_free <= -0.2 or risk_free >= 0.3:
        raise WaccInputError('risk_free_rate is outside a plausible range (-20% to 30%)')
    if erp <= -0.2 or erp >= 0.5:
        raise WaccInputError('equity_risk_premium is outside a plausible range (-20% to 50%)')

    rf_date = _date_not_after('risk_free_rate_date', inputs.get('risk_free_rate_date'),
                              research_pit)
    beta_date = _date_not_after('beta_date', inputs.get('beta_date'), research_pit)
    erp_date = _date_not_after('equity_risk_premium_date',
                               inputs.get('equity_risk_premium_date'), research_pit)
    rd_date = _date_not_after('pre_tax_cost_of_debt_date',
                              inputs.get('pre_tax_cost_of_debt_date'), research_pit)

    use_reviewed_tax = bool(inputs.get('use_reviewed_tax_rate', True))
    tax_warning = None
    if use_reviewed_tax:
        tax_rate, tax_block = _reviewed_value(reviewed or {}, 'tax_rate', 'tax_rate',
                                              positive=False)
        if tax_rate is None:
            raise WaccInputError(
                'Reviewed effective tax rate is unavailable; switch off '
                'use_reviewed_tax_rate and supply a manual tax rate')
        if not 0.0 <= tax_rate <= 0.5:
            raise WaccInputError(
                'Reviewed effective tax rate is outside the supported 0%-50% range; '
                'supply an explicit manual tax rate after verifying the source')
        tax_source = tax_block.get('source') or 'REVIEWED_EFFECTIVE_TAX_RATE'
        tax_date = tax_block.get('date') or valuation_date
        tax_fiscal_year = tax_block.get('fiscal_year')
    else:
        tax_rate = _number('tax_rate', inputs.get('tax_rate'))
        if not 0.0 <= tax_rate <= 0.5:
            raise WaccInputError('tax_rate must be between 0 and 0.5')
        tax_source = 'ANALYST_INPUT'
        tax_date = _date_not_after('tax_rate_date', inputs.get('tax_rate_date'),
                                   research_pit, required=False) or research_pit
        tax_fiscal_year = inputs.get('tax_rate_fiscal_year')

    use_reviewed_debt = bool(inputs.get('use_reviewed_debt', True))
    if use_reviewed_debt:
        debt, debt_block = _reviewed_value(reviewed or {}, 'interest_bearing_debt',
                                           'interest_bearing_debt', positive=False)
        if debt is None or debt < 0:
            raise WaccInputError(
                'Reviewed interest-bearing debt is unavailable or negative; switch '
                'off use_reviewed_debt and supply a manual debt value')
        debt_source = (debt_block.get('source')
                       or 'REVIEWED_INTEREST_BEARING_DEBT_BOOK_VALUE_PROXY')
        debt_date = debt_block.get('date') or valuation_date
        debt_fiscal_year = debt_block.get('fiscal_year')
        debt_market_value_basis = 'BOOK_VALUE_PROXY'
    else:
        debt = _number('interest_bearing_debt', inputs.get('interest_bearing_debt'))
        if debt < 0:
            raise WaccInputError('interest_bearing_debt must be non-negative')
        debt_source = 'ANALYST_INPUT'
        debt_date = _date_not_after('debt_date', inputs.get('debt_date'),
                                    research_pit, required=False) or research_pit
        debt_fiscal_year = inputs.get('debt_fiscal_year')
        debt_market_value_basis = 'ANALYST_INPUT'

    use_reviewed_shares = bool(inputs.get('use_reviewed_shares', True))
    if use_reviewed_shares:
        shares, share_block = _reviewed_value(reviewed or {}, 'shares_outstanding',
                                              'shares_outstanding')
        if shares is None:
            raise WaccInputError(
                'Reviewed share count is unavailable; switch off use_reviewed_shares '
                'and supply a manual share count')
        shares_source = share_block.get('source') or 'REVIEWED_SHARE_CAPITAL'
        shares_date = share_block.get('date') or valuation_date
    else:
        shares = _number('shares_outstanding', inputs.get('shares_outstanding'))
        if shares <= 0:
            raise WaccInputError('shares_outstanding must be positive')
        shares_source = 'ANALYST_INPUT'
        shares_date = _date_not_after('shares_date', inputs.get('shares_date'),
                                      research_pit, required=False) or research_pit

    equity_mode = inputs.get('equity_value_mode') or 'price_times_shares'
    if equity_mode not in ('price_times_shares', 'direct'):
        raise WaccInputError("equity_value_mode must be 'price_times_shares' or 'direct'")
    if equity_mode == 'price_times_shares':
        share_price = _number('share_price', inputs.get('share_price'))
        if share_price <= 0:
            raise WaccInputError('share_price must be positive')
        # share_price is CNY/share and shares is a count; E is CNY million so it is
        # comparable with reviewed debt converted from CNY thousand to CNY million.
        equity_value = share_price * shares / 1_000_000.0
        equity_value_source = 'SHARE_PRICE_TIMES_SHARES_CONVERTED_TO_CNY_MILLION'
        share_price_date = _date_not_after('share_price_date',
                                           inputs.get('share_price_date'),
                                           research_pit)
        equity_value_date = share_price_date
        share_price_record = share_price
    else:
        equity_value = _number('equity_value', inputs.get('equity_value'))
        if equity_value <= 0:
            raise WaccInputError('equity_value must be positive (CNY million)')
        equity_value_source = 'ANALYST_INPUT_EQUITY_MARKET_VALUE_CNY_MILLION'
        share_price_date = _date_not_after('share_price_date',
                                           inputs.get('share_price_date'),
                                           research_pit, required=False)
        equity_value_date = _date_not_after('equity_value_date',
                                            inputs.get('equity_value_date'),
                                            research_pit)
        share_price_record = None

    weights_mode = inputs.get('weight_mode') or 'calculated'
    equity_weight, debt_weight, weight_warnings = _weights(
        equity_value, debt, weight_mode=weights_mode,
        equity_weight=inputs.get('equity_weight'),
        debt_weight=inputs.get('debt_weight'))
    cost_of_equity = risk_free + beta * erp
    after_tax_cost_of_debt = rd * (1.0 - tax_rate)
    wacc = equity_weight * cost_of_equity + debt_weight * after_tax_cost_of_debt
    result = _base_result(mode='capm', wacc=wacc, terminal_growth=growth,
                          classification=CAPM_CLASSIFICATION)
    warnings = list(weight_warnings)
    if beta < 0:
        warnings.append('Negative beta supplied; verify the market-data source.')
    if not (0.0 <= erp <= 0.30):
        warnings.append('Equity risk premium is outside 0%-30%; verify the source.')
    if tax_warning:
        warnings.append(tax_warning)
    warnings.append('Reviewed interest-bearing debt is used at book value as a proxy '
                    'for debt market value.' if use_reviewed_debt else
                    'Debt value is a manual analyst input, not a market quote.')
    warnings.append('The disclosed gross interest expense is a historical effective '
                    'cost, not a market cost of debt; the CAPM pre-tax cost of debt is '
                    'an explicit user-supplied market input. Net finance income is NOT '
                    'used as the interest rate.')
    result.update({
        'inputs': {
            'risk_free_rate': risk_free,
            'risk_free_rate_date': rf_date,
            'beta': beta,
            'beta_date': beta_date,
            'equity_risk_premium': erp,
            'equity_risk_premium_date': erp_date,
            'pre_tax_cost_of_debt': rd,
            'pre_tax_cost_of_debt_date': rd_date,
            'market_data_source': source,
            'use_reviewed_tax_rate': use_reviewed_tax,
            'tax_rate': tax_rate,
            'tax_rate_date': tax_date,
            'tax_rate_fiscal_year': tax_fiscal_year,
            'use_reviewed_debt': use_reviewed_debt,
            'interest_bearing_debt': debt,
            'debt_date': debt_date,
            'debt_fiscal_year': debt_fiscal_year,
            'use_reviewed_shares': use_reviewed_shares,
            'shares_outstanding': shares,
            'shares_date': shares_date,
            'share_price': share_price_record,
            'share_price_date': share_price_date,
            'equity_value': equity_value,
            'equity_value_date': equity_value_date,
            'equity_value_mode': equity_mode,
            'weight_mode': weights_mode,
            'equity_weight': equity_weight,
            'debt_weight': debt_weight,
            'terminal_growth': growth,
            'market_value_unit': MARKET_VALUE_UNIT,
        },
        'derived': {
            'cost_of_equity': round(cost_of_equity, 8),
            'after_tax_cost_of_debt': round(after_tax_cost_of_debt, 8),
            'equity_value': round(equity_value, 4),
            'debt_value': round(debt, 4),
            'equity_weight': round(equity_weight, 8),
            'debt_weight': round(debt_weight, 8),
            'wacc': round(wacc, 8),
        },
        'formula': {
            'cost_of_equity': 'Ke = Rf + Beta x ERP',
            'after_tax_cost_of_debt': 'Kd_after_tax = Rd x (1 - T)',
            'equity_weight': 'We = E / (D + E)',
            'debt_weight': 'Wd = D / (D + E)',
            'wacc': 'WACC = We x Ke + Wd x Kd_after_tax',
        },
        'sources': {
            'risk_free_rate': inputs.get('risk_free_rate_source') or source,
            'beta': inputs.get('beta_source') or source,
            'equity_risk_premium': inputs.get('equity_risk_premium_source') or source,
            'pre_tax_cost_of_debt': inputs.get('pre_tax_cost_of_debt_source') or source,
            'market_data_source': source,
            'share_price': inputs.get('share_price_source') or 'ANALYST_INPUT',
            'tax_rate': tax_source,
            'interest_bearing_debt': debt_source,
            'shares_outstanding': shares_source,
            'equity_value': (inputs.get('equity_value_source')
                             if equity_mode == 'direct' else equity_value_source),
            'debt_value': debt_market_value_basis,
        },
        'dates': {
            'risk_free_rate': rf_date,
            'beta': beta_date,
            'equity_risk_premium': erp_date,
            'pre_tax_cost_of_debt': rd_date,
            'tax_rate': tax_date,
            'interest_bearing_debt': debt_date,
            'shares_outstanding': shares_date,
            'share_price': share_price_date,
            'equity_value': equity_value_date,
            'research_pit': research_pit,
            'valuation_date': valuation_date,
        },
        'units': {
            'market_value': MARKET_VALUE_UNIT,
            'share_price': SHARE_PRICE_UNIT,
            'shares': SHARES_UNIT,
            'wacc': 'decimal',
            'cost_of_capital': 'decimal',
            'reviewed_debt_source': 'CNY_thousand',
            'conversion': 'reviewed debt CNY_thousand / 1,000 = CNY_million',
        },
        'fiscal_years': {
            'tax_rate': tax_fiscal_year,
            'interest_bearing_debt': debt_fiscal_year,
        },
        'warnings': warnings,
        'example_only': example_only,
        'limitations': [
            'Equity market value and debt value are compared in CNY million; reviewed '
            'debt is converted from CNY thousand with an explicit /1,000 step.',
            'Market inputs are user-supplied and dated; no live market-data API is '
            'bundled and no CAPM parameter is fabricated by the system.',
            'The reviewed interest-bearing debt balance is used at book value as a '
            'disclosure-labelled proxy for debt market value.',
            'The reviewed effective tax rate is used only if it is available and '
            'within 0%-50%; otherwise the user must provide an explicit rate.',
            'The disclosed gross interest expense is a historical effective cost, not a '
            'market cost of debt; the pre-tax cost of debt is a market/analyst input.',
        ],
    })
    return _bilingual(result)


def validate_wacc_basis(basis: dict, *, expected_wacc, expected_terminal_growth,
                        reviewed: dict, research_pit: str,
                        valuation_date: str) -> dict:
    """Recompute a client-supplied WACC basis and require it to match the model.

    The client may send the calculator inputs for provenance, but the server never
    trusts a supplied WACC number.  It recomputes the formula from the inputs and
    reviewed data, then checks that the model's effective WACC/terminal growth are
    exactly the validated result.
    """
    if not isinstance(basis, dict):
        raise WaccInputError('wacc_basis must be an object')
    method = basis.get('method') or basis.get('mode')
    if method == 'capm':
        calc = calculate_capm(basis.get('inputs') or {}, reviewed,
                              research_pit=research_pit, valuation_date=valuation_date,
                              terminal_growth=expected_terminal_growth)
    elif method == 'manual':
        calc = calculate_manual(expected_wacc, expected_terminal_growth)
    else:
        raise WaccInputError("wacc_basis.method must be 'manual' or 'capm'")
    if abs(float(calc['wacc']) - float(expected_wacc)) > 1e-7:
        raise WaccInputError('The model WACC does not match the WACC calculator result')
    if abs(float(calc['terminal_growth']) - float(expected_terminal_growth)) > 1e-7:
        raise WaccInputError('The model terminal growth does not match the WACC '
                             'calculator context')
    return calc
