"""Canonical finance semantics for every AI-assisted forecast driver.

The deterministic model exposes the driver names below.  A language model may
propose a value for one of them, but it must use the same numerator, denominator,
unit and period as the Python engine.  This module is the single source of that
contract so validation, prompts, the web UI and exports cannot drift apart.
"""
from __future__ import annotations

#: Drivers the Python model can consume; anything else is rejected.
ALLOWED_DRIVERS = (
    'revenue_growth', 'gross_margin', 'opex_ratio', 'taxes_ratio',
    'other_operating_ratio', 'net_finance_ratio', 'nonop_ratio', 'tax_rate',
    'ar_days', 'inv_days', 'ap_days', 'capex_ratio', 'da_ratio', 'payout_ratio',
    'net_debt_issue', 'q4_revenue_growth', 'q4_gross_margin', 'q4_net_margin',
    'q4_cfo_margin',
)

#: Bounds used by the AI proposal validator.  The editable model API has slightly
#: wider input bounds for some plausibility checks; both are reported explicitly.
RATE_DRIVERS = {
    'revenue_growth': (-0.5, 0.6), 'gross_margin': (-0.5, 0.9),
    'opex_ratio': (0.0, 0.6), 'taxes_ratio': (0.0, 0.3),
    'other_operating_ratio': (-0.2, 0.2), 'net_finance_ratio': (-0.2, 0.2),
    'nonop_ratio': (-0.2, 0.3), 'tax_rate': (0.0, 0.5),
    'capex_ratio': (0.0, 0.4), 'da_ratio': (0.0, 0.2),
    'payout_ratio': (0.0, 1.0),
    'q4_revenue_growth': (-0.5, 0.6), 'q4_gross_margin': (-0.5, 0.9),
    'q4_net_margin': (-0.3, 0.4), 'q4_cfo_margin': (-0.3, 0.5),
}
DAY_DRIVERS = {'ar_days': (0.0, 365.0), 'inv_days': (0.0, 365.0),
               'ap_days': (0.0, 365.0)}
#: net_debt_issue is an absolute CNY-thousand change, not a rate.
ABSOLUTE_DRIVERS = {'net_debt_issue': (-1e9, 1e9)}

#: Editable API bounds.  Kept here so validation and documentation use one table.
MODEL_INPUT_BOUNDS = {
    'revenue_growth': (-0.5, 1.0), 'gross_margin': (-0.5, 1.0),
    'opex_ratio': (0.0, 1.0), 'taxes_ratio': (0.0, 0.5),
    'other_operating_ratio': (-0.5, 0.5), 'net_finance_ratio': (-0.5, 0.5),
    'nonop_ratio': (-0.5, 0.5), 'tax_rate': (0.0, 0.6),
    'ar_days': (0.0, 365.0), 'inv_days': (0.0, 365.0), 'ap_days': (0.0, 365.0),
    'capex_ratio': (0.0, 0.5), 'da_ratio': (0.0, 0.5), 'payout_ratio': (0.0, 1.0),
    'net_debt_issue': (-1e9, 1e9),
    'q4_revenue_growth': (-1.0, 1.0), 'q4_gross_margin': (-1.0, 1.0),
    'q4_net_margin': (-1.0, 1.0), 'q4_cfo_margin': (-1.0, 1.0),
}

YEAR_DRIVERS = tuple(key for key in ALLOWED_DRIVERS if not key.startswith('q4_'))


def _def(label_key, unit, classification, bounds, numerator, numerator_zh,
         denominator, denominator_zh, formula, definition_en, definition_zh,
         forbidden=(), period='forecast_year'):
    return {
        'label_key': label_key,
        'unit': unit,
        'classification': classification,
        'bounds': list(bounds),
        'model_bounds': list(MODEL_INPUT_BOUNDS.get(label_key[6:], bounds)),
        'numerator': numerator,
        'numerator_zh': numerator_zh,
        'denominator': denominator,
        'denominator_zh': denominator_zh,
        'formula': formula,
        'definition_en': definition_en,
        'definition_zh': definition_zh,
        'forbidden_phrases': list(forbidden),
        'period': period,
    }


DRIVER_DEFINITIONS = {
    'revenue_growth': _def(
        'model_revenue_growth', 'ratio', 'RATE', RATE_DRIVERS['revenue_growth'],
        'Revenue in year t', '第 t 年营业收入',
        'Revenue in year t-1', '第 t-1 年营业收入',
        'Revenue_t / Revenue_(t-1) - 1',
        'Year-over-year growth in consolidated revenue, as a decimal (0.05 = 5%).',
        '合并营业收入同比增长率，小数表示（0.05 = 5%）。'),
    'gross_margin': _def(
        'model_gross_margin', 'ratio', 'RATE', RATE_DRIVERS['gross_margin'],
        'Revenue less cost of sales', '营业收入减去营业成本',
        'Revenue', '营业收入',
        '(Revenue - COGS) / Revenue',
        'Gross profit divided by revenue. Cost of sales is the consolidated income-statement amount.',
        '毛利除以营业收入；营业成本采用合并利润表口径。'),
    'opex_ratio': _def(
        'model_opex_ratio', 'ratio', 'RATE', RATE_DRIVERS['opex_ratio'],
        'Selling + administrative + R&D expenses', '销售费用 + 管理费用 + 研发费用',
        'Revenue', '营业收入',
        '(Selling + Admin + R&D) / Revenue',
        'Operating expense ratio. The model uses the absolute expense components disclosed in the income statement.',
        '期间费用率；模型使用利润表披露的销售、管理和研发费用绝对值之和。'),
    'taxes_ratio': _def(
        'model_taxes_ratio', 'ratio', 'RATE', RATE_DRIVERS['taxes_ratio'],
        'Taxes and surcharges', '税金及附加',
        'Revenue', '营业收入',
        'Taxes and surcharges / Revenue',
        'Taxes and surcharges disclosed in the income statement, divided by revenue. This is not the income-tax rate.',
        '利润表税金及附加除以营业收入；不是所得税税率。'),
    'other_operating_ratio': _def(
        'model_other_operating_ratio', 'ratio', 'RATE',
        RATE_DRIVERS['other_operating_ratio'],
        'Other operating income, derived from the disclosed operating-profit bridge',
        '根据营业利润桥接关系推导的其他经营收益',
        'Revenue', '营业收入',
        'Derived other operating income / Revenue',
        'Derived from operating profit, revenue, COGS, operating expenses, taxes and net finance income. It excludes net finance income.',
        '由营业利润、营业收入、营业成本、期间费用、税金及附加和净财务收益推导；不包含净财务收益。'),
    'net_finance_ratio': _def(
        'model_net_finance_ratio', 'ratio', 'RATE',
        RATE_DRIVERS['net_finance_ratio'],
        'Net finance income', '净财务收益',
        'Revenue', '营业收入',
        'Net finance income / Revenue',
        'The extracted finance-income line, as a percentage of revenue. A negative value represents net finance expense.',
        '提取的财务收益项目除以营业收入；负值表示净财务费用。'),
    'nonop_ratio': _def(
        'model_nonop_ratio', 'ratio', 'RATE', RATE_DRIVERS['nonop_ratio'],
        'Profit before tax less operating profit', '利润总额减去营业利润',
        'Revenue', '营业收入',
        '(Profit before tax - Operating profit) / Revenue',
        'Non-operating items, derived from the gap between profit before tax and operating profit.',
        '营业外及非经营项目，由利润总额与营业利润的差额推导。'),
    'tax_rate': _def(
        'model_tax_rate', 'ratio', 'RATE', RATE_DRIVERS['tax_rate'],
        'Income tax expense', '所得税费用',
        'Profit before tax', '利润总额',
        'Income tax expense / Profit before tax',
        'Effective income-tax rate. The model applies this rate to profit before tax; it is not taxes and surcharges / revenue.',
        '有效所得税率；模型将其应用于利润总额，不是税金及附加/营业收入。'),
    'ar_days': _def(
        'model_ar_days', 'days', 'DAYS', DAY_DRIVERS['ar_days'],
        'Accounts receivable', '应收账款',
        'Revenue', '营业收入',
        'Accounts receivable / Revenue x 365',
        'Days of revenue represented by the ending accounts-receivable balance.',
        '期末应收账款余额对应的营业收入天数。'),
    'inv_days': _def(
        'model_inv_days', 'days', 'DAYS', DAY_DRIVERS['inv_days'],
        'Inventory', '存货',
        'Cost of sales', '营业成本',
        'Inventory / Cost of sales x 365',
        'Days of cost of sales represented by the ending inventory balance.',
        '期末存货余额对应的营业成本天数。'),
    'ap_days': _def(
        'model_ap_days', 'days', 'DAYS', DAY_DRIVERS['ap_days'],
        'Accounts payable', '应付账款',
        'Cost of sales', '营业成本',
        'Accounts payable / Cost of sales x 365',
        'Days of cost of sales represented by the ending accounts-payable balance.',
        '期末应付账款余额对应的营业成本天数。'),
    'capex_ratio': _def(
        'model_capex_ratio', 'ratio', 'RATE', RATE_DRIVERS['capex_ratio'],
        'Capital expenditure (cash outflow)', '资本开支（现金流出）',
        'Revenue', '营业收入',
        'CapEx / Revenue',
        'Cash paid to acquire fixed assets, intangible assets and other long-term assets, divided by revenue. The forecast uses this positive ratio to compute the cash outflow.',
        '购建固定资产、无形资产和其他长期资产支付的现金除以营业收入；预测使用该正比率计算现金流出。'),
    'da_ratio': _def(
        'model_da_ratio', 'ratio', 'RATE', RATE_DRIVERS['da_ratio'],
        'Depreciation and amortisation', '折旧和摊销',
        'Revenue', '营业收入',
        'D&A / Revenue',
        'Depreciation and amortisation from the cash-flow statement divided by revenue. It is NOT D&A / total assets.',
        '现金流量表折旧和摊销除以营业收入；不是 D&A / 总资产。',
        forbidden=(
            'd&a-to-assets', 'd&a to assets', 'd&a/assets', 'd&a / assets',
            'd&a/total assets', 'd&a / total assets', 'd&a-to-total-assets',
            'd&a to total assets', 'd&a-to-assets ratio', 'd&a to assets ratio',
            'depreciation-to-assets', 'depreciation to assets',
            '折旧摊销/总资产', '折旧和摊销/总资产', '折旧摊销除以总资产',
            'd&a占资产', '折旧摊销占资产',
        )),
    'payout_ratio': _def(
        'model_payout_ratio', 'ratio', 'RATE', RATE_DRIVERS['payout_ratio'],
        'Cash dividends', '现金分红',
        'Consolidated net profit', '合并净利润',
        'Dividends / Consolidated net profit',
        'Cash dividends divided by consolidated net profit. The default uses the disclosed annual-report cash-dividend amount; if unavailable it falls back to 0 and is explicitly flagged. The model applies the ratio to consolidated net profit; NCI dividends are not separately attributed.',
        '现金分红除以合并净利润。默认使用年报披露的现金分红金额；若不可取得则回退为 0 并明确标记。模型将该比率应用于合并净利润；未单独归至少数股东股利。',
        forbidden=('dividend / total assets', 'dividend-to-assets', 'dividend yield',
                   'dividends / net profit attributable to parent',
                   'parent net profit denominator', '股息率', '分红/总资产',
                   '归母净利润作为分红率分母')),
    'net_debt_issue': _def(
        'model_net_debt_issue', 'CNY_thousand', 'ABSOLUTE',
        ABSOLUTE_DRIVERS['net_debt_issue'],
        'Net new interest-bearing debt', '净新增有息债务',
        'Amount, not a ratio', '金额，不是比率',
        'Debt_t - Debt_(t-1)',
        'Net new interest-bearing debt in CNY thousand. Positive means net borrowing; negative means net repayment. It affects debt and financing cash flow, not FCFF.',
        '净新增有息债务，单位为人民币千元。正值为净借入，负值为净偿还；影响有息债务和融资现金流，不影响 FCFF。',
        forbidden=('net debt / revenue', 'net debt to revenue', '% of revenue',
                   'percent of revenue', 'percentage of revenue', '占营业收入',
                   '收入占比', 'net debt ratio')),
    'q4_revenue_growth': _def(
        'model_q4_revenue_growth', 'ratio', 'RATE',
        RATE_DRIVERS['q4_revenue_growth'],
        'Q4 revenue', '第四季度营业收入',
        'Prior-year Q4 revenue', '上年第四季度营业收入',
        'Q4 revenue / prior-year Q4 revenue - 1',
        'Fourth-quarter revenue growth used only when the anchor is a quarterly filing.',
        '第四季度营业收入增长率；仅在季度锚点时使用。',
        period='quarter'),
    'q4_gross_margin': _def(
        'model_q4_gross_margin', 'ratio', 'RATE', RATE_DRIVERS['q4_gross_margin'],
        'Q4 gross profit', '第四季度毛利',
        'Q4 revenue', '第四季度营业收入',
        'Q4 gross profit / Q4 revenue',
        'Fourth-quarter gross margin used only when the anchor is a quarterly filing.',
        '第四季度毛利率；仅在季度锚点时使用。',
        period='quarter'),
    'q4_net_margin': _def(
        'model_q4_net_margin', 'ratio', 'RATE', RATE_DRIVERS['q4_net_margin'],
        'Q4 net profit', '第四季度净利润',
        'Q4 revenue', '第四季度营业收入',
        'Q4 net profit / Q4 revenue',
        'Fourth-quarter net margin used only when the anchor is a quarterly filing.',
        '第四季度净利率；仅在季度锚点时使用。',
        period='quarter'),
    'q4_cfo_margin': _def(
        'model_q4_cfo_margin', 'ratio', 'RATE', RATE_DRIVERS['q4_cfo_margin'],
        'Q4 operating cash flow', '第四季度经营现金流',
        'Q4 revenue', '第四季度营业收入',
        'Q4 operating cash flow / Q4 revenue',
        'Fourth-quarter operating-cash-flow margin used only when the anchor is a quarterly filing.',
        '第四季度经营现金流率；仅在季度锚点时使用。',
        period='quarter'),
}


def definition(driver: str) -> dict | None:
    item = DRIVER_DEFINITIONS.get(driver)
    return dict(item) if item else None


def definitions() -> dict:
    return {key: dict(value) for key, value in DRIVER_DEFINITIONS.items()}


def semantic_issues(proposal: dict, base_payload: dict | None = None) -> list[dict]:
    """Detect a known denominator/unit mismatch in a proposal's rationale.

    The check is intentionally semantic rather than a blanket range rejection:
    a proposal may be unusual and still use the correct denominator.  The real
    historical `da_ratio` run is rejected because its own rationale says it used
    D&A / total assets while the Python model defines D&A / revenue.
    """
    definition = DRIVER_DEFINITIONS.get(str(proposal.get('driver') or ''))
    if not definition:
        return []
    rationale = str(proposal.get('rationale') or '').lower()
    issues = []
    for phrase in definition.get('forbidden_phrases') or []:
        if phrase.lower() in rationale:
            issues.append({
                'code': 'DRIVER_DENOMINATOR_MISMATCH',
                'driver': proposal.get('driver'),
                'expected_formula': definition['formula'],
                'expected_denominator': definition['denominator'],
                'detected_phrase': phrase,
                'rationale_excerpt': str(proposal.get('rationale') or '')[:500],
                'message': ('The proposal rationale describes a different denominator '
                            'from the driver definition used by the Python model.'),
            })
            break
    return issues


def formula_text(driver: str, language: str = 'en') -> str:
    item = DRIVER_DEFINITIONS.get(driver)
    if not item:
        return ''
    if language == 'zh':
        return f"{item['numerator_zh']} / {item['denominator_zh']}"
    return item['formula']


def definition_text(driver: str, language: str = 'en') -> str:
    item = DRIVER_DEFINITIONS.get(driver)
    if not item:
        return ''
    return item['definition_zh'] if language == 'zh' else item['definition_en']
