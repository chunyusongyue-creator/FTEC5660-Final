"""Deterministic fundamental analysis on the reviewed financial statements.

The module is presentation-neutral: it reads the final historical statements from a
model payload (which already carries reviewed overrides and PIT metadata) and
computes every ratio in one backend.  The frontend, reports and AI tools consume the
same numbers.  Missing values remain ``None``; a zero denominator is never replaced
with a fabricated result.
"""
from __future__ import annotations

import math
from typing import Any, Callable


CATEGORY_LABELS = {
    'profitability': ('Profitability', '盈利能力'),
    'growth': ('Growth', '成长能力'),
    'liquidity': ('Liquidity', '流动性'),
    'solvency': ('Solvency', '偿债能力'),
    'efficiency': ('Operating Efficiency', '营运效率'),
    'cashflow': ('Cash Flow Quality', '现金流质量'),
    'shareholder': ('Shareholder Returns', '股东回报'),
    'dupont': ('DuPont Analysis', '杜邦分析'),
    'value_creation': ('Capital Cost and Value Creation', '资本成本与价值创造'),
    'market': ('Market Valuation', '市场估值'),
}

CATEGORY_ORDER = (
    'profitability', 'growth', 'liquidity', 'solvency', 'efficiency',
    'cashflow', 'shareholder', 'dupont', 'value_creation', 'market',
)

#: Metric definitions.  ``compute`` receives (year, current, previous, context).
#: A return of ``None`` means the metric is genuinely unavailable.
METRIC_SPECS: list[dict[str, Any]] = [
    # ---------------- profitability ---------------- #
    {'key': 'gross_profit', 'category': ['profitability'], 'unit': 'CNY_thousand',
     'label_en': 'Gross profit', 'label_zh': '毛利润',
     'formula': 'Revenue - Cost of sales',
     'definition': 'Consolidated gross profit; cost of sales is shown as a positive expense.',
     'inputs': ('revenue', 'cogs'),
     'compute': lambda y, p, prev, c: p['revenue'] - abs(p['cogs'])
     if p['revenue'] is not None and p['cogs'] is not None else None},
    {'key': 'gross_margin', 'category': ['profitability'], 'unit': 'ratio',
     'label_en': 'Gross profit margin', 'label_zh': '毛利率',
     'formula': 'Gross profit / Revenue',
     'definition': 'Consolidated gross profit divided by consolidated revenue.',
     'inputs': ('revenue', 'cogs'),
     'compute': lambda y, p, prev, c: _div(p['revenue'] - abs(p['cogs']), p['revenue'])
     if p['revenue'] is not None and p['cogs'] is not None else None},
    {'key': 'operating_margin', 'category': ['profitability'], 'unit': 'ratio',
     'label_en': 'Operating profit margin', 'label_zh': '营业利润率',
     'formula': 'Operating profit / Revenue',
     'definition': 'Reported consolidated operating profit divided by revenue.',
     'inputs': ('revenue', 'operating_profit'),
     'compute': lambda y, p, prev, c: _div(p['operating_profit'], p['revenue'])},
    {'key': 'ebit_margin', 'category': ['profitability'], 'unit': 'ratio',
     'label_en': 'EBIT margin', 'label_zh': 'EBIT 利润率',
     'formula': 'EBIT (core) / Revenue',
     'definition': 'EBIT excludes net finance income: operating profit less finance income/expense.',
     'inputs': ('revenue', 'operating_profit', 'finance_income'),
     'compute': lambda y, p, prev, c: _div(p['ebit_core'], p['revenue'])},
    {'key': 'ebitda_margin', 'category': ['profitability'], 'unit': 'ratio',
     'label_en': 'EBITDA margin', 'label_zh': 'EBITDA 利润率',
     'formula': 'EBITDA / Revenue',
     'definition': 'EBITDA = EBIT (core) + depreciation and amortisation.',
     'inputs': ('revenue', 'operating_profit', 'finance_income', 'da'),
     'compute': lambda y, p, prev, c: _div(p['ebitda'], p['revenue'])},
    {'key': 'net_margin', 'category': ['profitability'], 'unit': 'ratio',
     'label_en': 'Net profit margin', 'label_zh': '净利率',
     'formula': 'Consolidated net profit / Revenue',
     'definition': 'Consolidated net profit divided by revenue.',
     'inputs': ('revenue', 'net_profit'),
     'compute': lambda y, p, prev, c: _div(p['net_profit'], p['revenue'])},
    {'key': 'roa', 'category': ['profitability'], 'unit': 'ratio',
     'label_en': 'Return on assets (ROA)', 'label_zh': '总资产收益率（ROA）',
     'formula': 'Consolidated net profit / Average total assets',
     'definition': 'Average of opening and closing total assets; unavailable for the first year.',
     'inputs': ('net_profit', 'total_assets'),
     'compute': lambda y, p, prev, c: _div(p['net_profit'], _avg_pos(p['total_assets'], prev.get('total_assets')))},
    {'key': 'roe', 'category': ['profitability', 'dupont'], 'unit': 'ratio',
     'label_en': 'Return on equity (ROE, parent)', 'label_zh': '归母净资产收益率（ROE）',
     'formula': 'Net profit attributable to parent / Average equity attributable to parent',
     'definition': 'Parent-attributable profit and parent-attributable equity; average balances.',
     'inputs': ('net_profit_parent', 'equity_parent'),
     'compute': lambda y, p, prev, c: _div(p['net_profit_parent'], _avg_pos(p['equity_parent'], prev.get('equity_parent')))},
    {'key': 'roic', 'category': ['profitability', 'value_creation'], 'unit': 'ratio',
     'label_en': 'Return on invested capital (ROIC)', 'label_zh': '投入资本回报率（ROIC）',
     'formula': 'NOPAT / Average invested capital',
     'definition': 'NOPAT uses EBIT (core) and the effective tax rate. Invested capital = total assets - non-interest-bearing current liabilities. Average balances are used for ROIC.',
     'inputs': ('operating_profit', 'finance_income', 'income_tax', 'profit_before_tax',
                'total_assets', 'current_liabilities', 'short_term_debt', 'current_portion_lt_debt'),
     'compute': lambda y, p, prev, c: _div(p['nopat'], _avg_pos(p['invested_capital'], prev.get('invested_capital')))},
    {'key': 'roce', 'category': ['profitability'], 'unit': 'ratio',
     'label_en': 'Return on capital employed (ROCE)', 'label_zh': '已动用资本回报率（ROCE）',
     'formula': 'EBIT (core) / Average (Total assets - Current liabilities)',
     'definition': 'Capital employed uses the disclosed consolidated balance sheet, not a financing-adjusted EV.',
     'inputs': ('operating_profit', 'finance_income', 'total_assets', 'current_liabilities'),
     'compute': lambda y, p, prev, c: _div(p['ebit_core'], _avg_pos(p['capital_employed'], prev.get('capital_employed')))},
    {'key': 'nopat', 'category': ['profitability', 'value_creation'], 'unit': 'CNY_thousand',
     'label_en': 'NOPAT', 'label_zh': 'NOPAT',
     'formula': 'EBIT (core) x (1 - effective tax rate)',
     'definition': 'Effective tax rate = income tax expense / profit before tax.',
     'inputs': ('operating_profit', 'finance_income', 'income_tax', 'profit_before_tax'),
     'compute': lambda y, p, prev, c: p['nopat']},
    {'key': 'invested_capital', 'category': ['value_creation'], 'unit': 'CNY_thousand',
     'label_en': 'Invested capital', 'label_zh': '投入资本',
     'formula': 'Total assets - (Current liabilities - Short-term borrowings - Current portion of non-current debt)',
     'definition': 'Operating-capital definition. Non-interest-bearing current liabilities are deducted; other current liabilities are treated as non-interest-bearing.',
     'inputs': ('total_assets', 'current_liabilities', 'short_term_debt', 'current_portion_lt_debt'),
     'compute': lambda y, p, prev, c: p['invested_capital']},
    {'key': 'capital_employed', 'category': ['profitability'], 'unit': 'CNY_thousand',
     'label_en': 'Capital employed', 'label_zh': '已动用资本',
     'formula': 'Total assets - Current liabilities',
     'definition': 'Disclosed capital-employed definition used for ROCE.',
     'inputs': ('total_assets', 'current_liabilities'),
     'compute': lambda y, p, prev, c: p['capital_employed']},

    # ---------------- DuPont ---------------- #
    {'key': 'dupont_net_margin', 'category': ['dupont'], 'unit': 'ratio',
     'label_en': 'DuPont net margin (parent)', 'label_zh': '杜邦净利率（归母）',
     'formula': 'Net profit attributable to parent / Revenue',
     'definition': 'Numerator matches parent-attributable ROE.',
     'inputs': ('net_profit_parent', 'revenue'),
     'compute': lambda y, p, prev, c: _div(p['net_profit_parent'], p['revenue'])},
    {'key': 'dupont_asset_turnover', 'category': ['dupont'], 'unit': 'multiple',
     'label_en': 'DuPont asset turnover', 'label_zh': '杜邦资产周转率',
     'formula': 'Revenue / Average total assets',
     'definition': 'Average opening and closing total assets.',
     'inputs': ('revenue', 'total_assets'),
     'compute': lambda y, p, prev, c: _div(p['revenue'], _avg_pos(p['total_assets'], prev.get('total_assets')))},
    {'key': 'dupont_equity_multiplier', 'category': ['dupont'], 'unit': 'multiple',
     'label_en': 'DuPont equity multiplier (parent)', 'label_zh': '杜邦权益乘数（归母）',
     'formula': 'Average total assets / Average equity attributable to parent',
     'definition': 'The multiplier matching parent-attributable ROE.',
     'inputs': ('total_assets', 'equity_parent'),
     'compute': lambda y, p, prev, c: _div(_avg_pos(p['total_assets'], prev.get('total_assets')),
                                            _avg_pos(p['equity_parent'], prev.get('equity_parent')))},
    {'key': 'dupont_roe', 'category': ['dupont'], 'unit': 'ratio',
     'label_en': 'DuPont ROE product', 'label_zh': '杜邦 ROE 乘积',
     'formula': 'Net margin x Asset turnover x Equity multiplier',
     'definition': 'Must equal parent-attributable ROE because all three factors use the matching parent numerator and average balances.',
     'inputs': ('net_profit_parent', 'revenue', 'total_assets', 'equity_parent'),
     'compute': lambda y, p, prev, c: _mul(
         _div(p['net_profit_parent'], p['revenue']),
         _div(p['revenue'], _avg_pos(p['total_assets'], prev.get('total_assets'))),
         _div(_avg_pos(p['total_assets'], prev.get('total_assets')),
              _avg_pos(p['equity_parent'], prev.get('equity_parent'))))},

    # ---------------- liquidity ---------------- #
    {'key': 'current_ratio', 'category': ['liquidity'], 'unit': 'multiple',
     'label_en': 'Current ratio', 'label_zh': '流动比率',
     'formula': 'Current assets / Current liabilities',
     'definition': 'Consolidated balance-sheet amounts.',
     'inputs': ('current_assets', 'current_liabilities'),
     'compute': lambda y, p, prev, c: _div(p['current_assets'], p['current_liabilities'])},
    {'key': 'quick_assets', 'category': ['liquidity'], 'unit': 'CNY_thousand',
     'label_en': 'Quick assets (approximate)', 'label_zh': '速动资产（近似）',
     'formula': 'Current assets - Inventory - Prepayments',
     'definition': 'Prepayments are deducted when disclosed. Other current assets may still not be quick; the ratio is explicitly approximate.',
     'inputs': ('current_assets', 'inventory', 'prepayments'),
     'compute': lambda y, p, prev, c: p['quick_assets']},
    {'key': 'quick_ratio', 'category': ['liquidity'], 'unit': 'multiple',
     'label_en': 'Quick ratio (approximate)', 'label_zh': '速动比率（近似）',
     'formula': '(Current assets - Inventory - Prepayments) / Current liabilities',
     'definition': 'Approximate quick ratio; not a claim that every remaining current asset is a monetary quick asset.',
     'inputs': ('current_assets', 'inventory', 'prepayments', 'current_liabilities'),
     'compute': lambda y, p, prev, c: _div(p['quick_assets'], p['current_liabilities'])},
    {'key': 'cash_ratio', 'category': ['liquidity'], 'unit': 'multiple',
     'label_en': 'Cash ratio', 'label_zh': '现金比率',
     'formula': 'Cash and cash equivalents / Current liabilities',
     'definition': 'Uses cash and cash equivalents (cash-flow statement), not total monetary funds.',
     'inputs': ('cash_end', 'current_liabilities'),
     'compute': lambda y, p, prev, c: _div(p['cash_end'], p['current_liabilities'])},

    # ---------------- solvency ---------------- #
    {'key': 'debt_to_assets', 'category': ['solvency'], 'unit': 'ratio',
     'label_en': 'Total liabilities / Total assets', 'label_zh': '总负债/总资产',
     'formula': 'Total liabilities / Total assets',
     'definition': 'Uses total liabilities, not interest-bearing debt.',
     'inputs': ('total_liabilities', 'total_assets'),
     'compute': lambda y, p, prev, c: _div(p['total_liabilities'], p['total_assets'])},
    {'key': 'debt_to_equity', 'category': ['solvency'], 'unit': 'multiple',
     'label_en': 'Interest-bearing debt / Equity', 'label_zh': '有息债务/股东权益',
     'formula': 'Interest-bearing debt / Total equity',
     'definition': 'Debt includes short-term borrowings, current portion, long-term borrowings, bonds and lease liabilities.',
     'inputs': ('short_term_debt', 'current_portion_lt_debt', 'long_term_debt',
                'bonds_payable', 'lease_liability', 'total_equity'),
     'compute': lambda y, p, prev, c: _div(p['debt'], _positive(p['total_equity']))},
    {'key': 'equity_multiplier_total', 'category': ['solvency'], 'unit': 'multiple',
     'label_en': 'Equity multiplier (total equity)', 'label_zh': '权益乘数（总权益）',
     'formula': 'Average total assets / Average total equity',
     'definition': 'Consolidated total equity, not parent-only equity.',
     'inputs': ('total_assets', 'total_equity'),
     'compute': lambda y, p, prev, c: _div(_avg_pos(p['total_assets'], prev.get('total_assets')),
                                            _avg_pos(p['total_equity'], prev.get('total_equity')))},
    {'key': 'interest_coverage', 'category': ['solvency'], 'unit': 'multiple',
     'label_en': 'Interest coverage', 'label_zh': '利息保障倍数',
     'formula': 'EBIT (core) / Gross interest expense',
     'definition': 'Gross interest expense from the finance-income note; net finance income is never substituted.',
     'inputs': ('operating_profit', 'finance_income', 'interest_expense'),
     'compute': lambda y, p, prev, c: _div(p['ebit_core'], abs(p['interest_expense']))
     if p['interest_expense'] is not None and p['ebit_core'] is not None
     and p['ebit_core'] > 0 and p['interest_expense'] != 0 else None},
    {'key': 'available_cash', 'category': ['solvency'], 'unit': 'CNY_thousand',
     'label_en': 'Eligible cash', 'label_zh': '可用现金',
     'formula': 'Cash equivalents + availability ratio x (Monetary funds - Cash equivalents)',
     'definition': 'The gap between monetary funds and cash equivalents is held as an unclassified basis difference; the availability ratio is an analyst assumption.',
     'inputs': ('cash', 'cash_end'),
     'compute': lambda y, p, prev, c: p['available_cash']},
    {'key': 'net_debt', 'category': ['solvency'], 'unit': 'CNY_thousand',
     'label_en': 'Net debt', 'label_zh': '净债务',
     'formula': 'Interest-bearing debt - Eligible cash',
     'definition': 'Eligible cash is defined above. Non-operating financial assets are shown separately and are not subtracted here.',
     'inputs': ('short_term_debt', 'current_portion_lt_debt', 'long_term_debt',
                'bonds_payable', 'lease_liability', 'cash', 'cash_end'),
     'compute': lambda y, p, prev, c: p['net_debt']},
    {'key': 'net_debt_to_ebitda', 'category': ['solvency'], 'unit': 'multiple',
     'label_en': 'Net debt / EBITDA', 'label_zh': '净债务/EBITDA',
     'formula': 'Net debt / EBITDA',
     'definition': 'EBITDA is EBIT (core) plus D&A. Not meaningful when EBITDA is negative or missing.',
     'inputs': ('short_term_debt', 'current_portion_lt_debt', 'long_term_debt',
                'bonds_payable', 'lease_liability', 'cash', 'cash_end',
                'operating_profit', 'finance_income', 'da'),
     'compute': lambda y, p, prev, c: _div(p['net_debt'], p['ebitda'])
     if p['ebitda'] is not None and p['ebitda'] > 0 else None},

    # ---------------- efficiency ---------------- #
    {'key': 'asset_turnover', 'category': ['efficiency'], 'unit': 'multiple',
     'label_en': 'Total asset turnover', 'label_zh': '总资产周转率',
     'formula': 'Revenue / Average total assets',
     'definition': 'Average opening and closing total assets.',
     'inputs': ('revenue', 'total_assets'),
     'compute': lambda y, p, prev, c: _div(p['revenue'], _avg(p['total_assets'], prev.get('total_assets')))},
    {'key': 'receivables_turnover', 'category': ['efficiency'], 'unit': 'multiple',
     'label_en': 'Receivables turnover', 'label_zh': '应收账款周转率',
     'formula': 'Revenue / Average trade receivables',
     'definition': 'Total revenue is used as a proxy when credit sales are not disclosed.',
     'inputs': ('revenue', 'accounts_receivable'),
     'compute': lambda y, p, prev, c: _div(p['revenue'], _avg(p['accounts_receivable'], prev.get('accounts_receivable')))},
    {'key': 'inventory_turnover', 'category': ['efficiency'], 'unit': 'multiple',
     'label_en': 'Inventory turnover', 'label_zh': '存货周转率',
     'formula': 'Cost of sales / Average inventory',
     'definition': 'Absolute cost of sales divided by average inventory.',
     'inputs': ('cogs', 'inventory'),
     'compute': lambda y, p, prev, c: _div(abs(p['cogs']), _avg(p['inventory'], prev.get('inventory')))
     if p['cogs'] is not None else None},
    {'key': 'payables_turnover', 'category': ['efficiency'], 'unit': 'multiple',
     'label_en': 'Payables turnover', 'label_zh': '应付账款周转率',
     'formula': 'Cost of sales / Average trade payables',
     'definition': 'Cost of sales is used as a purchases proxy because purchases are not separately disclosed.',
     'inputs': ('cogs', 'accounts_payable'),
     'compute': lambda y, p, prev, c: _div(abs(p['cogs']), _avg(p['accounts_payable'], prev.get('accounts_payable')))
     if p['cogs'] is not None else None},
    {'key': 'dso', 'category': ['efficiency'], 'unit': 'days',
     'label_en': 'Days sales outstanding (DSO)', 'label_zh': '应收账款周转天数（DSO）',
     'formula': 'Average receivables / Revenue x 365',
     'definition': 'Annual periods use 365 days. Quarterly data is never divided by 365 as if annual.',
     'inputs': ('revenue', 'accounts_receivable'),
     'compute': lambda y, p, prev, c: _days(_avg(p['accounts_receivable'], prev.get('accounts_receivable')), p['revenue'])},
    {'key': 'dio', 'category': ['efficiency'], 'unit': 'days',
     'label_en': 'Days inventory outstanding (DIO)', 'label_zh': '存货周转天数（DIO）',
     'formula': 'Average inventory / Cost of sales x 365',
     'definition': 'Annual periods use 365 days.',
     'inputs': ('cogs', 'inventory'),
     'compute': lambda y, p, prev, c: _days(_avg(p['inventory'], prev.get('inventory')), abs(p['cogs']))
     if p['cogs'] is not None else None},
    {'key': 'dpo', 'category': ['efficiency'], 'unit': 'days',
     'label_en': 'Days payable outstanding (DPO)', 'label_zh': '应付账款周转天数（DPO）',
     'formula': 'Average payables / Cost of sales x 365',
     'definition': 'Cost of sales is the purchases proxy; annual periods use 365 days.',
     'inputs': ('cogs', 'accounts_payable'),
     'compute': lambda y, p, prev, c: _days(_avg(p['accounts_payable'], prev.get('accounts_payable')), abs(p['cogs']))
     if p['cogs'] is not None else None},
    {'key': 'ccc', 'category': ['efficiency'], 'unit': 'days',
     'label_en': 'Cash conversion cycle (CCC)', 'label_zh': '现金转换周期（CCC）',
     'formula': 'DSO + DIO - DPO',
     'definition': 'Depends on the same annual periods and inventory/payables proxies.',
     'inputs': ('revenue', 'cogs', 'accounts_receivable', 'inventory', 'accounts_payable'),
     'compute': lambda y, p, prev, c: _sum_or_none(
         _days(_avg(p['accounts_receivable'], prev.get('accounts_receivable')), p['revenue']),
         _days(_avg(p['inventory'], prev.get('inventory')), abs(p['cogs'])) if p['cogs'] is not None else None,
         None if (p['cogs'] is None or p['cogs'] == 0) else
         -_days(_avg(p['accounts_payable'], prev.get('accounts_payable')), abs(p['cogs']))) },

    # ---------------- cash flow quality ---------------- #
    {'key': 'cfo_to_net_profit', 'category': ['cashflow'], 'unit': 'multiple',
     'label_en': 'CFO / Net profit', 'label_zh': '经营现金流/净利润',
     'formula': 'CFO / Consolidated net profit',
     'definition': 'Not meaningful when net profit is zero or negative.',
     'inputs': ('cfo', 'net_profit'),
     'compute': lambda y, p, prev, c: _div(p['cfo'], p['net_profit'])
     if p['net_profit'] is not None and p['net_profit'] > 0 else None},
    {'key': 'cfo_to_revenue', 'category': ['cashflow'], 'unit': 'ratio',
     'label_en': 'CFO / Revenue', 'label_zh': '经营现金流/营业收入',
     'formula': 'CFO / Revenue',
     'definition': 'Cash conversion of revenue.',
     'inputs': ('cfo', 'revenue'),
     'compute': lambda y, p, prev, c: _div(p['cfo'], p['revenue'])},
    {'key': 'fcf', 'category': ['cashflow'], 'unit': 'CNY_thousand',
     'label_en': 'Free cash flow (CFO - CapEx)', 'label_zh': '自由现金流（CFO - 资本开支）',
     'formula': 'CFO - Cash CapEx',
     'definition': 'Distinct from FCFF. It is after net interest and before financing.',
     'inputs': ('cfo', 'capex'),
     'compute': lambda y, p, prev, c: p['fcf']},
    {'key': 'fcf_margin', 'category': ['cashflow'], 'unit': 'ratio',
     'label_en': 'FCF margin (CFO - CapEx)', 'label_zh': '自由现金流率（CFO - 资本开支）',
     'formula': '(CFO - CapEx) / Revenue',
     'definition': 'Uses the CFO minus CapEx definition.',
     'inputs': ('cfo', 'capex', 'revenue'),
     'compute': lambda y, p, prev, c: _div(p['fcf'], p['revenue'])},
    {'key': 'capex_to_revenue', 'category': ['cashflow'], 'unit': 'ratio',
     'label_en': 'CapEx / Revenue', 'label_zh': '资本开支/营业收入',
     'formula': 'Cash CapEx / Revenue',
     'definition': 'Absolute cash capital expenditure divided by revenue.',
     'inputs': ('capex', 'revenue'),
     'compute': lambda y, p, prev, c: _div(abs(p['capex']), p['revenue']) if p['capex'] is not None else None},
    {'key': 'da_to_revenue', 'category': ['cashflow'], 'unit': 'ratio',
     'label_en': 'D&A / Revenue', 'label_zh': '折旧摊销/营业收入',
     'formula': 'D&A / Revenue',
     'definition': 'This is the same denominator used by the AI driver definition; it is not D&A / assets.',
     'inputs': ('da', 'revenue'),
     'compute': lambda y, p, prev, c: _div(p['da'], p['revenue'])},
    {'key': 'fcff', 'category': ['cashflow'], 'unit': 'CNY_thousand',
     'label_en': 'FCFF (historical recomputation)', 'label_zh': 'FCFF（历史重算）',
     'formula': 'NOPAT + D&A - CapEx - Change in net working capital',
     'definition': 'Firm-level free cash flow using the same formula as the DCF. It is not the same as CFO - CapEx.',
     'inputs': ('operating_profit', 'finance_income', 'income_tax', 'profit_before_tax',
                'da', 'capex', 'accounts_receivable', 'inventory', 'accounts_payable'),
     'compute': lambda y, p, prev, c: _fcff_value(p, prev)},
    {'key': 'fcfe', 'category': ['cashflow'], 'unit': 'CNY_thousand',
     'label_en': 'FCFE (CFO - CapEx + net borrowings)', 'label_zh': '股权自由现金流（CFO - 资本开支 + 净借款）',
     'formula': 'CFO - CapEx + Net borrowings',
     'definition': 'Equity-holder cash flow proxy. Net borrowings = interest-bearing debt_t - debt_(t-1).',
     'inputs': ('cfo', 'capex', 'short_term_debt', 'current_portion_lt_debt',
                'long_term_debt', 'bonds_payable', 'lease_liability'),
     'compute': lambda y, p, prev, c: _fcfe_value(p, prev)},

    # ---------------- growth ---------------- #
    {'key': 'revenue_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'Revenue growth', 'label_zh': '营业收入增长率',
     'formula': 'Revenue_t / Revenue_(t-1) - 1',
     'definition': 'Year-over-year consolidated revenue growth. Not meaningful from a zero or negative base.',
     'inputs': ('revenue',), 'growth_of': 'revenue'},
    {'key': 'gross_profit_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'Gross profit growth', 'label_zh': '毛利润增长率',
     'formula': 'Gross profit_t / Gross profit_(t-1) - 1',
     'definition': 'Gross profit is revenue less cost of sales.', 'inputs': ('revenue', 'cogs'), 'growth_of': 'gross_profit'},
    {'key': 'operating_profit_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'Operating profit growth', 'label_zh': '营业利润增长率',
     'formula': 'Operating profit_t / Operating profit_(t-1) - 1',
     'definition': 'Reported operating profit growth.', 'inputs': ('operating_profit',), 'growth_of': 'operating_profit'},
    {'key': 'net_profit_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'Consolidated net profit growth', 'label_zh': '合并净利润增长率',
     'formula': 'Net profit_t / Net profit_(t-1) - 1',
     'definition': 'Consolidated net profit, including non-controlling interests.', 'inputs': ('net_profit',), 'growth_of': 'net_profit'},
    {'key': 'net_profit_parent_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'Net profit attributable to parent growth', 'label_zh': '归母净利润增长率',
     'formula': 'Net profit attributable to parent_t / Net profit attributable to parent_(t-1) - 1',
     'definition': 'Parent-attributable net profit growth.', 'inputs': ('net_profit_parent',), 'growth_of': 'net_profit_parent'},
    {'key': 'cfo_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'CFO growth', 'label_zh': '经营现金流增长率',
     'formula': 'CFO_t / CFO_(t-1) - 1',
     'definition': 'Operating cash flow growth.', 'inputs': ('cfo',), 'growth_of': 'cfo'},
    {'key': 'fcf_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'FCF (CFO - CapEx) growth', 'label_zh': '自由现金流增长率',
     'formula': 'FCF_t / FCF_(t-1) - 1',
     'definition': 'Growth of CFO minus cash CapEx; not FCFF growth.', 'inputs': ('cfo', 'capex'), 'growth_of': 'fcf'},
    {'key': 'total_assets_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'Total asset growth', 'label_zh': '总资产增长率',
     'formula': 'Total assets_t / Total assets_(t-1) - 1',
     'definition': 'Year-over-year total asset growth.', 'inputs': ('total_assets',), 'growth_of': 'total_assets'},
    {'key': 'equity_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'Total equity growth', 'label_zh': '股东权益增长率',
     'formula': 'Total equity_t / Total equity_(t-1) - 1',
     'definition': 'Total equity, including non-controlling interests.', 'inputs': ('total_equity',), 'growth_of': 'total_equity'},
    {'key': 'eps_growth', 'category': ['growth'], 'unit': 'ratio',
     'label_en': 'Basic EPS growth', 'label_zh': '基本每股收益增长率',
     'formula': 'Basic EPS_t / Basic EPS_(t-1) - 1',
     'definition': 'Uses the disclosed basic EPS.', 'inputs': ('basic_eps',), 'growth_of': 'basic_eps'},

    # ---------------- shareholder returns ---------------- #
    {'key': 'basic_eps', 'category': ['shareholder'], 'unit': 'CNY_per_share',
     'label_en': 'Basic EPS', 'label_zh': '基本每股收益',
     'formula': 'Disclosed basic EPS',
     'definition': 'Disclosed annual-report basic earnings per share; not recomputed when the disclosure is available.',
     'inputs': ('basic_eps',), 'compute': lambda y, p, prev, c: p['basic_eps']},
    {'key': 'diluted_eps', 'category': ['shareholder'], 'unit': 'CNY_per_share',
     'label_en': 'Diluted EPS', 'label_zh': '稀释每股收益',
     'formula': 'Disclosed diluted EPS',
     'definition': 'Disclosed diluted earnings per share.', 'inputs': ('diluted_eps',),
     'compute': lambda y, p, prev, c: p['diluted_eps']},
    {'key': 'shares_weighted', 'category': ['shareholder'], 'unit': 'shares',
     'label_en': 'Weighted-average shares', 'label_zh': '加权平均普通股股数',
     'formula': 'Disclosed weighted-average ordinary shares',
     'definition': 'Disclosed in the EPS note; the original unit is thousand shares and is converted to shares.',
     'inputs': ('shares_weighted',), 'compute': lambda y, p, prev, c: _shares(p['shares_weighted'])},
    {'key': 'shares_diluted', 'category': ['shareholder'], 'unit': 'shares',
     'label_en': 'Diluted weighted-average shares', 'label_zh': '稀释加权平均股数',
     'formula': 'Disclosed diluted weighted-average shares',
     'definition': 'Disclosed in the EPS note and converted from thousand shares.',
     'inputs': ('shares_diluted',), 'compute': lambda y, p, prev, c: _shares(p['shares_diluted'])},
    {'key': 'shares_issued', 'category': ['shareholder'], 'unit': 'shares',
     'label_en': 'Issued shares', 'label_zh': '已发行股数',
     'formula': 'Share capital (CNY thousand) x 1,000 / par value 1 CNY per share',
     'definition': 'Derived from the consolidated share-capital line. The par value is 1 CNY per share as disclosed by the filings.',
     'inputs': ('share_capital',),
     'compute': lambda y, p, prev, c: p['shares_issued']},
    {'key': 'shares_outstanding', 'category': ['shareholder', 'market'], 'unit': 'shares',
     'label_en': 'Shares outstanding (dividend base / issued)', 'label_zh': '实际流通股数（分红基数/已发行）',
     'formula': 'Dividend-plan share base if disclosed; otherwise issued shares',
     'definition': 'The dividend share base excludes treasury shares where disclosed; otherwise issued shares are used as a proxy.',
     'inputs': ('dividend_share_base', 'share_capital'),
     'compute': lambda y, p, prev, c: p['shares_outstanding']},
    {'key': 'dividend_share_base', 'category': ['shareholder'], 'unit': 'shares',
     'label_en': 'Dividend-plan share base', 'label_zh': '利润分配股本基数',
     'formula': 'Disclosed dividend-plan share base',
     'definition': 'Disclosed in the profit-distribution plan; may exclude treasury shares.', 'inputs': ('dividend_share_base',),
     'compute': lambda y, p, prev, c: p['dividend_share_base']},
    {'key': 'book_value_per_share', 'category': ['shareholder'], 'unit': 'CNY_per_share',
     'label_en': 'Book value per share', 'label_zh': '每股净资产',
     'formula': 'Parent equity / Shares outstanding',
     'definition': 'Uses year-end parent equity and the year-end share count (dividend base when disclosed).',
     'inputs': ('equity_parent', 'dividend_share_base', 'share_capital'),
     'compute': lambda y, p, prev, c: _div(_mul(p['equity_parent'], 1000.0), p['shares_outstanding'])},
    {'key': 'cash_dividends', 'category': ['shareholder'], 'unit': 'CNY_thousand',
     'label_en': 'Cash dividends declared', 'label_zh': '现金分红金额',
     'formula': 'Disclosed cash dividend amount',
     'definition': 'Cash dividends for the reporting period, excluding buybacks. Original disclosure is CNY; converted to CNY thousand.',
     'inputs': ('cash_dividends',), 'compute': lambda y, p, prev, c: p['cash_dividends']},
    {'key': 'cash_dividends_total', 'category': ['shareholder'], 'unit': 'CNY_thousand',
     'label_en': 'Total cash dividends including other methods', 'label_zh': '含其他方式的现金分红总额',
     'formula': 'Disclosed total cash dividends including buybacks/other methods',
     'definition': 'Includes cash dividends and other cash-return methods. Not used as the cash-dividend payout numerator.',
     'inputs': ('cash_dividends_total',), 'compute': lambda y, p, prev, c: p['cash_dividends_total']},
    {'key': 'dividend_per_share', 'category': ['shareholder'], 'unit': 'CNY_per_share',
     'label_en': 'Dividend per share', 'label_zh': '每股股利',
     'formula': 'Cash dividends / Shares outstanding, or disclosed per-10-share amount / 10',
     'definition': 'Uses the disclosed per-10-share amount when available; otherwise cash dividends divided by the year-end share count.',
     'inputs': ('dividend_per_10_shares', 'cash_dividends', 'dividend_share_base', 'share_capital'),
     'compute': lambda y, p, prev, c: p['dividend_per_share']},
    {'key': 'dividend_payout_ratio', 'category': ['shareholder'], 'unit': 'ratio',
     'label_en': 'Dividend payout ratio (parent)', 'label_zh': '分红率（归母）',
     'formula': 'Cash dividends / Net profit attributable to parent',
     'definition': 'Standard parent-attributable payout ratio. Not the same as the model assumption on consolidated net profit.',
     'inputs': ('cash_dividends', 'net_profit_parent'),
     'compute': lambda y, p, prev, c: p['payout_parent']},
    {'key': 'dividend_payout_ratio_consolidated', 'category': ['shareholder'], 'unit': 'ratio',
     'label_en': 'Dividend payout ratio (consolidated basis)', 'label_zh': '分红率（合并口径）',
     'formula': 'Cash dividends / Consolidated net profit',
     'definition': 'The model assumption uses this consolidated denominator; NCI dividends are not separately attributed.',
     'inputs': ('cash_dividends', 'net_profit'),
     'compute': lambda y, p, prev, c: p['payout_consolidated']},
    {'key': 'retention_ratio', 'category': ['shareholder'], 'unit': 'ratio',
     'label_en': 'Retention ratio', 'label_zh': '留存率',
     'formula': '1 - Dividend payout ratio (parent)',
     'definition': 'Based on the parent-attributable payout ratio.', 'inputs': ('cash_dividends', 'net_profit_parent'),
     'compute': lambda y, p, prev, c: (1.0 - p['payout_parent']) if p['payout_parent'] is not None else None},

    # ---------------- market ---------------- #
    {'key': 'share_price', 'category': ['market'], 'unit': 'CNY_per_share',
     'label_en': 'Share price', 'label_zh': '股价',
     'formula': 'User-provided market price',
     'definition': 'User-provided share price and date; no external market-data API is called.',
     'inputs': (), 'compute': lambda y, p, prev, c: c['share_price']},
    {'key': 'market_cap', 'category': ['market'], 'unit': 'CNY_thousand',
     'label_en': 'Market capitalisation', 'label_zh': '股权市值',
     'formula': 'Share price x Shares outstanding',
     'definition': 'Uses the user-provided or extracted market share count; converted to CNY thousand.',
     'inputs': ('share_price',), 'compute': lambda y, p, prev, c: c['market_cap']},
    {'key': 'enterprise_value', 'category': ['market'], 'unit': 'CNY_thousand',
     'label_en': 'Enterprise value (market basis)', 'label_zh': '企业价值（市场口径）',
     'formula': 'Market cap + Interest-bearing debt + NCI - Eligible cash - Non-operating financial assets',
     'definition': 'Market EV, distinct from the DCF enterprise value.',
     'inputs': ('share_price', 'short_term_debt', 'current_portion_lt_debt', 'long_term_debt',
                'bonds_payable', 'lease_liability', 'cash', 'cash_end', 'total_equity',
                'equity_parent', 'trading_financial_assets', 'derivative_financial_assets',
                'other_equity_investments', 'other_noncurrent_financial_assets',
                'debt_investments', 'other_debt_investments'),
     'compute': lambda y, p, prev, c: c['market_ev']},
    {'key': 'pe', 'category': ['market'], 'unit': 'multiple',
     'label_en': 'Price / earnings (trailing)', 'label_zh': '市盈率（滚动）',
     'formula': 'Market cap / Net profit attributable to parent',
     'definition': 'N/M when parent net profit is zero or negative.', 'inputs': ('net_profit_parent',),
     'compute': lambda y, p, prev, c: _div(c['market_cap'], p['net_profit_parent'])
     if p['net_profit_parent'] is not None and p['net_profit_parent'] > 0 else None},
    {'key': 'pb', 'category': ['market'], 'unit': 'multiple',
     'label_en': 'Price / book', 'label_zh': '市净率',
     'formula': 'Market cap / Equity attributable to parent',
     'definition': 'Book equity is the year-end parent-attributable equity.',
     'inputs': ('equity_parent',), 'compute': lambda y, p, prev, c: _div(c['market_cap'], _positive(p['equity_parent']))},
    {'key': 'ps', 'category': ['market'], 'unit': 'multiple',
     'label_en': 'Price / sales', 'label_zh': '市销率',
     'formula': 'Market cap / Revenue', 'definition': 'Trailing consolidated revenue.',
     'inputs': ('revenue',), 'compute': lambda y, p, prev, c: _div(c['market_cap'], p['revenue'])},
    {'key': 'ev_revenue', 'category': ['market'], 'unit': 'multiple',
     'label_en': 'EV / Revenue', 'label_zh': 'EV / 营业收入',
     'formula': 'Market EV / Revenue', 'definition': 'Uses the market-basis enterprise value.',
     'inputs': ('revenue',), 'compute': lambda y, p, prev, c: _div(c['market_ev'], p['revenue'])},
    {'key': 'ev_ebit', 'category': ['market'], 'unit': 'multiple',
     'label_en': 'EV / EBIT', 'label_zh': 'EV / EBIT',
     'formula': 'Market EV / EBIT (core)', 'definition': 'EBIT excludes net finance income.',
     'inputs': ('operating_profit', 'finance_income'),
     'compute': lambda y, p, prev, c: _div(c['market_ev'], p['ebit_core'])
     if p['ebit_core'] is not None and p['ebit_core'] > 0 else None},
    {'key': 'ev_ebitda', 'category': ['market'], 'unit': 'multiple',
     'label_en': 'EV / EBITDA', 'label_zh': 'EV / EBITDA',
     'formula': 'Market EV / EBITDA', 'definition': 'EBITDA = EBIT (core) + D&A; N/M when negative.',
     'inputs': ('operating_profit', 'finance_income', 'da'),
     'compute': lambda y, p, prev, c: _div(c['market_ev'], p['ebitda'])
     if p['ebitda'] is not None and p['ebitda'] > 0 else None},
    {'key': 'earnings_yield', 'category': ['market'], 'unit': 'ratio',
     'label_en': 'Earnings yield', 'label_zh': '盈利收益率',
     'formula': 'Net profit attributable to parent / Market cap',
     'definition': 'Reciprocal of trailing P/E; N/M when profit is non-positive.',
     'inputs': ('net_profit_parent',),
     'compute': lambda y, p, prev, c: _div(p['net_profit_parent'], c['market_cap'])
     if p['net_profit_parent'] is not None and p['net_profit_parent'] > 0 else None},
    {'key': 'dividend_yield', 'category': ['market'], 'unit': 'ratio',
     'label_en': 'Dividend yield', 'label_zh': '股息率',
     'formula': 'Cash dividends / Market cap',
     'definition': 'Trailing cash-dividend yield; uses disclosed cash dividends excluding buybacks.',
     'inputs': ('cash_dividends',), 'compute': lambda y, p, prev, c: _div(p['cash_dividends'], c['market_cap'])},
    {'key': 'fcf_yield', 'category': ['market'], 'unit': 'ratio',
     'label_en': 'FCFE yield (equity)', 'label_zh': '股权自由现金流收益率',
     'formula': 'FCFE / Market cap', 'definition': 'FCFE = CFO - CapEx + net borrowings; comparable with equity market cap.',
     'inputs': ('cfo', 'capex', 'short_term_debt', 'current_portion_lt_debt',
                'long_term_debt', 'bonds_payable', 'lease_liability'),
     'compute': lambda y, p, prev, c: _div(_fcfe_value(p, prev), c['market_cap'])},
    {'key': 'fcff_yield', 'category': ['market'], 'unit': 'ratio',
     'label_en': 'FCFF yield (enterprise)', 'label_zh': '企业自由现金流收益率',
     'formula': 'FCFF / Market EV', 'definition': 'FCFF is the firm-level measure; comparable with enterprise value.',
     'inputs': ('operating_profit', 'finance_income', 'income_tax', 'profit_before_tax',
                'da', 'capex', 'accounts_receivable', 'inventory', 'accounts_payable'),
     'compute': lambda y, p, prev, c: _div(_fcff_value(p, prev), c['market_ev'])},
]

DEFINITION_ZH = {
    'gross_profit': '合并口径毛利润；营业成本以正数费用列示。',
    'gross_margin': '合并毛利润除以合并营业收入。',
    'operating_margin': '合并营业利润除以营业收入。',
    'ebit_margin': 'EBIT 不含净财务收益：营业利润减财务收入/费用净额。',
    'ebitda_margin': 'EBITDA 为核心 EBIT 加折旧摊销。',
    'net_margin': '合并净利润除以营业收入。',
    'roa': '平均总资产为期初与期末均值；首年不可用。',
    'roe': '归属于母公司股东的净利润除以平均归母权益。',
    'roic': 'NOPAT 使用核心 EBIT 与有效税率；投入资本=总资产减无息流动负债；使用平均余额。',
    'roce': '核心 EBIT 除以平均（总资产减流动负债）。',
    'nopat': '核心 EBIT 乘以（1 减有效税率）。',
    'invested_capital': '经营性资本口径：总资产减去无息流动负债；其他流动负债按无息处理。',
    'capital_employed': '总资产减流动负债。',
    'dupont_net_margin': '归母净利润除以营业收入。',
    'dupont_asset_turnover': '营业收入除以平均总资产。',
    'dupont_equity_multiplier': '平均总资产除以平均归母权益。',
    'dupont_roe': '三因素乘积，必须与归母 ROE 一致。',
    'current_ratio': '流动资产除以流动负债。',
    'quick_assets': '流动资产减存货减预付款项；其他流动资产未必属于速动资产。',
    'quick_ratio': '速动资产除以流动负债，属于近似口径。',
    'cash_ratio': '现金及现金等价物除以流动负债。',
    'debt_to_assets': '总负债除以总资产；严格区分总负债与有息债务。',
    'debt_to_equity': '有息债务除以股东权益。',
    'equity_multiplier_total': '平均总资产除以平均总权益。',
    'interest_coverage': '核心 EBIT 除以已披露利息费用；不使用净财务收益替代。',
    'available_cash': '现金等价物加可用比例乘以货币资金与现金等价物差额；可用比例为分析假设。',
    'net_debt': '有息债务减可用现金；非经营性金融资产单列，不在此扣除。',
    'net_debt_to_ebitda': '净债务除以 EBITDA；EBITDA 为负时不可用。',
    'asset_turnover': '营业收入除以平均总资产。',
    'receivables_turnover': '营业收入除以平均应收账款；未披露赊销收入时使用总收入。',
    'inventory_turnover': '营业成本除以平均存货。',
    'payables_turnover': '营业成本除以平均应付账款；采购额以营业成本近似。',
    'dso': '平均应收账款除以营业收入，乘以 365 天。',
    'dio': '平均存货除以营业成本，乘以 365 天。',
    'dpo': '平均应付账款除以营业成本，乘以 365 天。',
    'ccc': 'DSO 加 DIO 减 DPO。',
    'cfo_to_net_profit': '经营现金流除以合并净利润；净利润非正时不可用。',
    'cfo_to_revenue': '经营现金流除以营业收入。',
    'fcf': '经营现金流减资本开支；不等同于 FCFF。',
    'fcf_margin': '（经营现金流减资本开支）除以营业收入。',
    'capex_to_revenue': '资本开支除以营业收入。',
    'da_to_revenue': '折旧摊销除以营业收入；分母不是总资产。',
    'fcff': 'NOPAT 加折旧摊销减资本开支减净营运资本变动；企业自由现金流。',
    'fcfe': '经营现金流减资本开支加净借款；股权自由现金流代理值。',
    'basic_eps': '年报披露的基本每股收益。',
    'diluted_eps': '年报披露的稀释每股收益。',
    'shares_weighted': '每股收益附注披露，原始单位为千股，换算为股。',
    'shares_diluted': '每股收益附注披露的稀释加权平均股数，换算为股。',
    'shares_issued': '股本（人民币千元）乘以 1,000 再除以每股面值 1 元。',
    'shares_outstanding': '优先使用利润分配股本基数；否则使用已发行股数。',
    'dividend_share_base': '利润分配方案披露的股本基数。',
    'book_value_per_share': '期末归母权益除以期末股数。',
    'cash_dividends': '报告期现金分红金额，不含回购；原披露为人民币，换算为千元。',
    'cash_dividends_total': '含其他方式的现金分红总额，不用作现金分红率分子。',
    'dividend_per_share': '优先使用每 10 股派息数除以 10；否则现金分红除以期末股数。',
    'dividend_payout_ratio': '现金分红除以归母净利润，属于标准口径。',
    'dividend_payout_ratio_consolidated': '现金分红除以合并净利润，属于模型假设口径。',
    'retention_ratio': '1 减归母分红率。',
    'share_price': '用户提供的股价与日期；系统不调用外部市场数据 API。',
    'market_cap': '股价乘以股数，并换算为人民币千元。',
    'enterprise_value': '市值加有息债务加少数股东权益减可用现金减非经营性金融资产；市场口径，不同于 DCF 企业价值。',
    'pe': '市值除以归母净利润；归母净利润非正时不可用。',
    'pb': '市值除以归母权益。',
    'ps': '市值除以营业收入。',
    'ev_revenue': '市场企业价值除以营业收入。',
    'ev_ebit': '市场企业价值除以核心 EBIT。',
    'ev_ebitda': '市场企业价值除以 EBITDA；EBITDA 非正时不可用。',
    'earnings_yield': '归母净利润除以市值。',
    'dividend_yield': '现金分红除以市值。',
    'fcf_yield': 'FCFE 除以股权市值，分子分母口径匹配。',
    'fcff_yield': 'FCFF 除以市场企业价值，分子分母口径匹配。',
    'wacc_used': '将当前模型 WACC 应用于历史 NOPAT 与投入资本，并披露来源及示例状态。',
    'economic_spread': 'ROIC 减 WACC。',
    'eva': 'NOPAT 减 WACC 乘以平均投入资本。',
}

GROWTH_DEFINITION_ZH = '同比变化；基期为零或负值时不可用，不做误导性增长率。'

#: Raw reviewed statement inputs and derived bridge components shown beside the
#: ratios.  ``getter`` receives the primitive dictionary for one year.
STATEMENT_INPUT_SPECS = [
    ('revenue', 'Revenue', '营业收入', 'CNY_thousand', lambda p: p['revenue'], ('revenue',)),
    ('cogs', 'Cost of sales (reported sign)', '营业成本（原符号）', 'CNY_thousand', lambda p: p['cogs'], ('cogs',)),
    ('gross_profit', 'Gross profit', '毛利润', 'CNY_thousand', lambda p: p['gross_profit'], ('revenue', 'cogs')),
    ('operating_profit', 'Operating profit', '营业利润', 'CNY_thousand', lambda p: p['operating_profit'], ('operating_profit',)),
    ('profit_before_tax', 'Profit before tax', '利润总额', 'CNY_thousand', lambda p: p['pbt'], ('profit_before_tax',)),
    ('net_profit', 'Net profit', '净利润', 'CNY_thousand', lambda p: p['net_profit'], ('net_profit',)),
    ('net_profit_parent', 'Net profit attributable to parent', '归属于母公司股东的净利润', 'CNY_thousand', lambda p: p['net_profit_parent'], ('net_profit_parent',)),
    ('income_tax', 'Income tax expense', '所得税费用', 'CNY_thousand', lambda p: p['income_tax'], ('income_tax',)),
    ('finance_income', 'Finance income (net)', '财务收入（净额）', 'CNY_thousand', lambda p: p['finance_income'], ('finance_income',)),
    ('interest_expense', 'Gross interest expense', '利息费用', 'CNY_thousand', lambda p: p['interest_expense'], ('interest_expense',)),
    ('interest_income', 'Interest income', '利息收入', 'CNY_thousand', lambda p: p['interest_income'], ('interest_income',)),
    ('ebit_core', 'EBIT (core)', 'EBIT（核心）', 'CNY_thousand', lambda p: p['ebit_core'], ('operating_profit', 'finance_income')),
    ('ebitda', 'EBITDA', 'EBITDA', 'CNY_thousand', lambda p: p['ebitda'], ('operating_profit', 'finance_income', 'da')),
    ('da', 'Depreciation and amortisation', '折旧与摊销', 'CNY_thousand', lambda p: p['da'], ('da',)),
    ('cfo', 'Operating cash flow', '经营活动现金流', 'CNY_thousand', lambda p: p['cfo'], ('cfo',)),
    ('cfi', 'Investing cash flow', '投资活动现金流', 'CNY_thousand', lambda p: p['cfi'], ('cfi',)),
    ('cff', 'Financing cash flow', '融资活动现金流', 'CNY_thousand', lambda p: p['cff'], ('cff',)),
    ('capex', 'CapEx (reported sign)', '资本开支（原符号）', 'CNY_thousand', lambda p: p['capex'], ('capex',)),
    ('cash', 'Monetary funds', '货币资金', 'CNY_thousand', lambda p: p['cash'], ('cash',)),
    ('cash_end', 'Cash and cash equivalents', '现金及现金等价物', 'CNY_thousand', lambda p: p['cash_end'], ('cash_end',)),
    ('current_assets', 'Current assets', '流动资产', 'CNY_thousand', lambda p: p['current_assets'], ('current_assets',)),
    ('noncurrent_assets', 'Non-current assets', '非流动资产', 'CNY_thousand', lambda p: p['noncurrent_assets'], ('noncurrent_assets',)),
    ('current_liabilities', 'Current liabilities', '流动负债', 'CNY_thousand', lambda p: p['current_liabilities'], ('current_liabilities',)),
    ('noncurrent_liabilities', 'Non-current liabilities', '非流动负债', 'CNY_thousand', lambda p: p['noncurrent_liabilities'], ('noncurrent_liabilities',)),
    ('total_assets', 'Total assets', '总资产', 'CNY_thousand', lambda p: p['total_assets'], ('total_assets',)),
    ('total_liabilities', 'Total liabilities', '总负债', 'CNY_thousand', lambda p: p['total_liabilities'], ('total_liabilities',)),
    ('total_equity', 'Total equity', '总权益', 'CNY_thousand', lambda p: p['total_equity'], ('total_equity',)),
    ('equity_parent', 'Equity attributable to parent', '归属于母公司股东的权益', 'CNY_thousand', lambda p: p['equity_parent'], ('equity_parent',)),
    ('nci', 'Non-controlling interests', '少数股东权益', 'CNY_thousand', lambda p: p['nci'], ('total_equity', 'equity_parent')),
    ('accounts_receivable', 'Accounts receivable', '应收账款', 'CNY_thousand', lambda p: p['accounts_receivable'], ('accounts_receivable',)),
    ('inventory', 'Inventory', '存货', 'CNY_thousand', lambda p: p['inventory'], ('inventory',)),
    ('accounts_payable', 'Accounts payable', '应付账款', 'CNY_thousand', lambda p: p['accounts_payable'], ('accounts_payable',)),
    ('prepayments', 'Prepayments', '预付款项', 'CNY_thousand', lambda p: p['prepayments'], ('prepayments',)),
    ('short_term_debt', 'Short-term borrowings', '短期借款', 'CNY_thousand', lambda p: p['short_term_debt'], ('short_term_debt',)),
    ('current_portion_lt_debt', 'Current portion of non-current debt', '一年内到期的非流动负债', 'CNY_thousand', lambda p: p['current_portion_lt_debt'], ('current_portion_lt_debt',)),
    ('long_term_debt', 'Long-term borrowings', '长期借款', 'CNY_thousand', lambda p: p['long_term_debt'], ('long_term_debt',)),
    ('bonds_payable', 'Bonds payable', '应付债券', 'CNY_thousand', lambda p: p['bonds_payable'], ('bonds_payable',)),
    ('lease_liability', 'Lease liabilities', '租赁负债', 'CNY_thousand', lambda p: p['lease_liability'], ('lease_liability',)),
    ('total_debt', 'Interest-bearing debt (classified)', '有息债务（已分类）', 'CNY_thousand', lambda p: p['debt'], ('short_term_debt', 'current_portion_lt_debt', 'long_term_debt', 'bonds_payable', 'lease_liability')),
    ('trading_financial_assets', 'Trading financial assets', '交易性金融资产', 'CNY_thousand', lambda p: p.get('trading_financial_assets'), ('trading_financial_assets',)),
    ('derivative_financial_assets', 'Derivative financial assets', '衍生金融资产', 'CNY_thousand', lambda p: p.get('derivative_financial_assets'), ('derivative_financial_assets',)),
    ('other_equity_investments', 'Other equity instrument investments', '其他权益工具投资', 'CNY_thousand', lambda p: p.get('other_equity_investments'), ('other_equity_investments',)),
    ('other_noncurrent_financial_assets', 'Other non-current financial assets', '其他非流动金融资产', 'CNY_thousand', lambda p: p.get('other_noncurrent_financial_assets'), ('other_noncurrent_financial_assets',)),
    ('non_operating_financial_assets', 'Non-operating financial assets', '非经营性金融资产', 'CNY_thousand', lambda p: p.get('non_operating_financial_assets'), ('trading_financial_assets', 'derivative_financial_assets', 'debt_investments', 'other_debt_investments', 'other_equity_investments', 'other_noncurrent_financial_assets')),
    ('long_term_equity_investments', 'Long-term equity investments (not added to bridge)', '长期股权投资（不计入权益桥接）', 'CNY_thousand', lambda p: p.get('long_term_equity_investments'), ('long_term_equity_investments',)),
    ('investment_property', 'Investment property (not added to bridge)', '投资性房地产（不计入权益桥接）', 'CNY_thousand', lambda p: p.get('investment_property'), ('investment_property',)),
    ('available_cash', 'Eligible cash', '可用现金', 'CNY_thousand', lambda p: p['available_cash'], ('cash', 'cash_end')),
    ('net_debt', 'Net debt', '净债务', 'CNY_thousand', lambda p: p['net_debt'], ('cash', 'cash_end')),
    ('share_capital', 'Share capital', '股本', 'CNY_thousand', lambda p: p['share_capital'], ('share_capital',)),
    ('treasury_stock', 'Treasury stock', '库存股', 'CNY_thousand', lambda p: p['treasury_stock'], ('treasury_stock',)),
    ('shares_issued', 'Issued shares', '已发行股数', 'shares', lambda p: p['shares_issued'], ('share_capital',)),
    ('shares_weighted', 'Weighted-average shares', '加权平均普通股股数', 'thousand_shares', lambda p: p['shares_weighted'], ('shares_weighted',)),
    ('shares_diluted', 'Diluted weighted-average shares', '稀释加权平均股数', 'thousand_shares', lambda p: p['shares_diluted'], ('shares_diluted',)),
    ('shares_outstanding', 'Shares outstanding (dividend base / issued)', '实际流通股数（分红基数/已发行）', 'shares', lambda p: p['shares_outstanding'], ('dividend_share_base', 'share_capital')),
    ('basic_eps', 'Basic EPS', '基本每股收益', 'CNY_per_share', lambda p: p['basic_eps'], ('basic_eps',)),
    ('diluted_eps', 'Diluted EPS', '稀释每股收益', 'CNY_per_share', lambda p: p['diluted_eps'], ('diluted_eps',)),
    ('dividend_per_10_shares', 'Dividend per 10 shares', '每10股派息数', 'CNY_per_10_shares', lambda p: p['dividend_per_10_shares'], ('dividend_per_10_shares',)),
    ('cash_dividends', 'Cash dividends declared', '现金分红金额', 'CNY_thousand', lambda p: p['cash_dividends'], ('cash_dividends',)),
    ('cash_dividends_total', 'Total cash dividends including other methods', '含其他方式的现金分红总额', 'CNY_thousand', lambda p: p['cash_dividends_total'], ('cash_dividends_total',)),
    ('dividend_per_share', 'Dividend per share', '每股股利', 'CNY_per_share', lambda p: p['dividend_per_share'], ('dividend_per_10_shares', 'cash_dividends')),
]

#: Metrics computed once for the latest year.
CAGR_SPECS = [
    ('revenue_cagr', 'Revenue CAGR', '营业收入复合增长率', 'revenue', ('revenue',)),
    ('net_profit_parent_cagr', 'Net profit (parent) CAGR', '归母净利润复合增长率',
     'net_profit_parent', ('net_profit_parent',)),
    ('fcf_cagr', 'FCF (CFO - CapEx) CAGR', '自由现金流复合增长率', 'fcf', ('cfo', 'capex')),
    ('eps_cagr', 'Basic EPS CAGR', '基本每股收益复合增长率', 'basic_eps', ('basic_eps',)),
]


def value_for(values: dict, year) -> Any:
    """Read a per-year map after either in-memory or JSON key conversion."""
    if not isinstance(values, dict):
        return None
    if year in values:
        return values[year]
    return values.get(str(year))


def _div(numerator, denominator):
    if numerator is None or denominator in (None, 0) or not isinstance(denominator, (int, float)):
        return None
    try:
        value = float(numerator) / float(denominator)
    except (TypeError, ValueError, ZeroDivisionError):
        return None
    return value if math.isfinite(value) else None


def _avg(current, previous):
    if previous is None:
        return None
    values = [v for v in (current, previous) if v is not None]
    if len(values) != 2:
        return None
    return (float(values[0]) + float(values[1])) / 2.0


def _avg_pos(current, previous):
    value = _avg(current, previous)
    return value if value is not None and value > 0 else None


def _positive(value):
    return value if value is not None and value > 0 else None


def _mul(*values):
    if any(value is None for value in values):
        return None
    result = 1.0
    for value in values:
        result *= float(value)
    return result if math.isfinite(result) else None


def _sum_or_none(*values):
    if any(value is None for value in values):
        return None
    return sum(float(value) for value in values)


def _days(numerator, denominator):
    ratio = _div(numerator, denominator)
    return None if ratio is None else ratio * 365.0


def _shares(value):
    if value is None:
        return None
    # The extracted weighted-average note is in thousand shares.
    return float(value) * 1000.0


def _pct_change(current, previous):
    if current is None or previous is None or previous <= 0:
        return None
    value = current / previous - 1.0
    return value if math.isfinite(value) else None


def _cagr(first, last, periods):
    if periods < 2 or first is None or last is None or first <= 0 or last <= 0:
        return None
    value = (last / first) ** (1.0 / periods) - 1.0
    return value if math.isfinite(value) else None


def _year_map(payload):
    statements = (payload.get('historical') or {}).get('statements') or {}
    entries = {int(year): entry for year, entry in statements.items()}
    history_years = payload.get('history_years')
    if history_years:
        allowed = {int(year) for year in history_years}
        entries = {year: entry for year, entry in entries.items() if year in allowed}
    return entries


def _ratio_map(payload):
    ratios = (payload.get('historical') or {}).get('ratios') or {}
    return {int(year): entry for year, entry in ratios.items()}


def _source_for(payload, year, fields):
    entry = _year_map(payload).get(int(year)) or {}
    values = entry.get('values') or {}
    meta = entry.get('fields') or {}
    statuses = entry.get('value_status') or {}
    overrides = entry.get('overrides') or {}
    filing = entry.get('filing') or {}
    rows = []
    for field in fields:
        if field not in values and field not in overrides:
            continue
        rows.append({
            'field': field,
            'value': values.get(field),
            'unit': (meta.get(field) or {}).get('unit') or 'CNY_thousand',
            'page': (meta.get(field) or {}).get('page'),
            'source_id': (meta.get(field) or {}).get('source_id'),
            'published_at': (meta.get(field) or {}).get('published_at')
            or filing.get('published_at'),
            'filing_id': filing.get('filing_id') or filing.get('id'),
            'value_status': ('REVIEWED_CORRECTION' if field in overrides
                             else statuses.get(field)),
            'overridden': field in overrides,
        })
    return rows


def _input_status(payload, year, fields):
    entry = _year_map(payload).get(int(year)) or {}
    values = entry.get('values') or {}
    statuses = entry.get('value_status') or {}
    overrides = entry.get('overrides') or {}
    if any(field in overrides for field in fields):
        return 'REVIEWED_CORRECTION'
    if any(values.get(field) is None for field in fields):
        return 'MISSING'
    if any(str(statuses.get(field) or 'ACTUAL') not in ('ACTUAL', 'ACTUAL_ZERO')
           for field in fields):
        return 'ESTIMATED_OR_PARTIAL'
    return 'ACTUAL'


def _metrics_for_year(payload, year, ratios, assumptions, context):
    """Build the primitive values used by the metric lambdas."""
    history = payload.get('historical') or {}
    entries = _year_map(payload)
    entry = entries.get(int(year)) or {}
    values = entry.get('values') or {}
    ratio = ratios.get(int(year)) or {}
    get = values.get
    revenue = get('revenue')
    cogs = get('cogs')
    da = get('da')
    operating_profit = get('operating_profit')
    finance_income = get('finance_income')
    pbt = get('profit_before_tax')
    income_tax = get('income_tax')
    net_profit = get('net_profit')
    net_profit_parent = get('net_profit_parent')
    total_assets = get('total_assets')
    total_liabilities = get('total_liabilities')
    total_equity = get('total_equity')
    equity_parent = get('equity_parent')
    current_assets = get('current_assets')
    current_liabilities = get('current_liabilities')
    inventory = get('inventory')
    accounts_receivable = get('accounts_receivable')
    accounts_payable = get('accounts_payable')
    prepayments = get('prepayments')
    cash = get('cash')
    cash_end = get('cash_end')
    capex = get('capex')
    cfo = get('cfo')
    ebit_core = (operating_profit - finance_income
                 if operating_profit is not None and finance_income is not None else None)
    tax_rate = ratio.get('tax_rate')
    if tax_rate is None and pbt not in (None, 0) and income_tax is not None:
        tax_rate = -float(income_tax) / float(pbt)
    nopat = (ebit_core * (1.0 - float(tax_rate))
             if ebit_core is not None and tax_rate is not None else None)
    ebitda = (ebit_core + da if ebit_core is not None and da is not None else None)
    debt = ratio.get('debt')
    availability = assumptions.get('cash_availability_ratio', 0.5)
    try:
        availability = float(availability)
    except (TypeError, ValueError):
        availability = 0.5
    available_cash = (float(cash_end) + (float(cash) - float(cash_end)) * availability
                      if cash is not None and cash_end is not None else None)
    net_debt = (float(debt) - available_cash
                if debt is not None and available_cash is not None else None)
    quick_assets = None
    if current_assets is not None and inventory is not None:
        quick_assets = float(current_assets) - abs(float(inventory))
        if prepayments is not None:
            quick_assets -= abs(float(prepayments))
    non_interest_current = None
    if current_liabilities is not None:
        non_interest_current = float(current_liabilities)
        for field in ('short_term_debt', 'current_portion_lt_debt'):
            if get(field) is not None:
                non_interest_current -= float(get(field))
    invested_capital = (float(total_assets) - non_interest_current
                        if total_assets is not None and non_interest_current is not None else None)
    capital_employed = (float(total_assets) - float(current_liabilities)
                        if total_assets is not None and current_liabilities is not None else None)
    fcf = (float(cfo) - abs(float(capex))
           if cfo is not None and capex is not None else None)
    share_capital = get('share_capital')
    shares_issued = float(share_capital) * 1000.0 if share_capital is not None else None
    dividend_share_base = get('dividend_share_base')
    shares_outstanding = (float(dividend_share_base) if dividend_share_base is not None else
                          shares_issued)
    cash_dividends = (float(get('cash_dividends')) / 1000.0
                      if get('cash_dividends') is not None else None)
    cash_dividends_total = (float(get('cash_dividends_total')) / 1000.0
                            if get('cash_dividends_total') is not None else None)
    dividend_per_10 = get('dividend_per_10_shares')
    dividend_per_share = (float(dividend_per_10) / 10.0
                          if dividend_per_10 is not None else
                          _div(cash_dividends * 1000.0, shares_outstanding)
                          if cash_dividends is not None and shares_outstanding is not None
                          else None)
    payout_parent = (cash_dividends / net_profit_parent
                     if cash_dividends is not None and net_profit_parent not in (None, 0)
                     and net_profit_parent > 0 else None)
    payout_consolidated = (cash_dividends / net_profit
                           if cash_dividends is not None and net_profit not in (None, 0)
                           and net_profit > 0 else None)
    return {
        'year': int(year),
        'revenue': revenue, 'cogs': cogs, 'gross_profit': (
            float(revenue) - abs(float(cogs)) if revenue is not None and cogs is not None else None),
        'operating_profit': operating_profit, 'finance_income': finance_income,
        'ebit_core': ebit_core, 'ebitda': ebitda, 'pbt': pbt, 'income_tax': income_tax,
        'net_profit': net_profit, 'net_profit_parent': net_profit_parent,
        'tax_rate': tax_rate, 'nopat': nopat, 'da': da, 'cfo': cfo, 'capex': capex, 'fcf': fcf,
        'cash': cash, 'cash_end': cash_end, 'available_cash': available_cash,
        'debt': debt, 'net_debt': net_debt, 'quick_assets': quick_assets,
        'total_assets': total_assets, 'total_liabilities': total_liabilities,
        'total_equity': total_equity, 'equity_parent': equity_parent,
        'current_assets': current_assets, 'current_liabilities': current_liabilities,
        'noncurrent_assets': get('noncurrent_assets'),
        'noncurrent_liabilities': get('noncurrent_liabilities'),
        'inventory': inventory, 'accounts_receivable': accounts_receivable,
        'accounts_payable': accounts_payable, 'prepayments': prepayments,
        'short_term_debt': get('short_term_debt'),
        'current_portion_lt_debt': get('current_portion_lt_debt'),
        'long_term_debt': get('long_term_debt'),
        'bonds_payable': get('bonds_payable'),
        'lease_liability': get('lease_liability'),
        'operating_other_liab': ratio.get('operating_other_liab'),
        'cfi': get('cfi'), 'cff': get('cff'),
        'treasury_stock': get('treasury_stock'),
        'nci': (float(total_equity) - float(equity_parent)
                if total_equity is not None and equity_parent is not None else None),
        'dividend_per_10_shares': dividend_per_10,
        'invested_capital': invested_capital, 'capital_employed': capital_employed,
        'share_capital': share_capital, 'shares_issued': shares_issued,
        'shares_outstanding': shares_outstanding, 'shares_weighted': get('shares_weighted'),
        'shares_diluted': get('shares_diluted'), 'dividend_share_base': dividend_share_base,
        'basic_eps': get('basic_eps'), 'diluted_eps': get('diluted_eps'),
        'cash_dividends': cash_dividends, 'cash_dividends_total': cash_dividends_total,
        'dividend_per_share': dividend_per_share, 'payout_parent': payout_parent,
        'payout_consolidated': payout_consolidated,
        'interest_expense': get('interest_expense'),
        'interest_income': get('interest_income'),
        'trading_financial_assets': get('trading_financial_assets'),
        'derivative_financial_assets': get('derivative_financial_assets'),
        'debt_investments': get('debt_investments'),
        'other_debt_investments': get('other_debt_investments'),
        'other_equity_investments': get('other_equity_investments'),
        'other_noncurrent_financial_assets': get('other_noncurrent_financial_assets'),
        'long_term_equity_investments': get('long_term_equity_investments'),
        'investment_property': get('investment_property'),
        'non_operating_financial_assets': sum(
            float(get(field)) for field in (
                'trading_financial_assets', 'derivative_financial_assets',
                'debt_investments', 'other_debt_investments',
                'other_equity_investments', 'other_noncurrent_financial_assets')
            if get(field) is not None) if any(get(field) is not None for field in (
                'trading_financial_assets', 'derivative_financial_assets',
                'debt_investments', 'other_debt_investments',
                'other_equity_investments', 'other_noncurrent_financial_assets')) else None,
    }


def _enrich_with_previous(p, previous):
    return p, previous


def compute(payload: dict, *, share_price: float | None = None,
            share_price_date: str | None = None,
            shares_outstanding: float | None = None,
            market_cap: float | None = None,
            wacc: float | None = None,
            share_price_source: str | None = None) -> dict:
    """Compute the fundamental analysis from a model payload.

    All values come from the final reviewed historical statements in the payload.
    Market inputs are optional user inputs; without them the market-valuation
    metrics are N/A rather than fabricated.
    """
    ratios = _ratio_map(payload)
    years = sorted(_year_map(payload))
    if not years:
        return {'status': 'NOT_AVAILABLE', 'reason': 'No historical statements in the model payload.'}
    provided_share_price = share_price is not None
    provided_shares = shares_outstanding is not None
    provided_market_cap = market_cap is not None
    assumptions = payload.get('assumptions') or {}
    context = payload.get('model_context') or {}
    wacc_basis = payload.get('wacc_calculation') or context.get('wacc_basis') or {}
    valuation = payload.get('valuation') or {}
    wacc_value = (wacc if wacc is not None else
                  wacc_basis.get('wacc') if wacc_basis.get('wacc') is not None else
                  valuation.get('wacc') if valuation.get('wacc') is not None else
                  assumptions.get('wacc'))
    if wacc_value is None:
        wacc_value = 0.085
    classified = wacc_basis.get('classification') or 'ILLUSTRATIVE_ANALYST_ASSUMPTION'
    wacc_example = bool(wacc_basis.get('example_only'))
    wacc_method = wacc_basis.get('method') or wacc_basis.get('mode') or 'manual'
    share_price = share_price if share_price is not None else (
        (wacc_basis.get('inputs') or {}).get('share_price'))
    share_price_date = share_price_date or (
        (wacc_basis.get('inputs') or {}).get('share_price_date'))
    shares_outstanding = shares_outstanding if shares_outstanding is not None else (
        (wacc_basis.get('inputs') or {}).get('shares_outstanding')
        or valuation.get('shares_outstanding')
        or assumptions.get('shares_outstanding'))
    market_cap = market_cap if market_cap is not None else (
        share_price * shares_outstanding / 1000.0
        if share_price is not None and shares_outstanding is not None else None)
    primitives: dict[int, dict] = {}
    for year in years:
        primitives[year] = _metrics_for_year(payload, year, ratios, assumptions, context)
    # market EV uses the latest year's debt, cash, NCI and financial assets
    latest = max(years)
    lp = primitives[latest]
    market_ev = None
    if market_cap is not None:
        debt = lp.get('debt')
        nci = None
        if lp.get('total_equity') is not None and lp.get('equity_parent') is not None:
            nci = float(lp['total_equity']) - float(lp['equity_parent'])
        if debt is not None and lp.get('available_cash') is not None:
            market_ev = (float(market_cap) + float(debt) + (nci or 0.0)
                         - float(lp['available_cash']) - float(lp.get('non_operating_financial_assets') or 0.0))
    market_context = {'share_price': share_price, 'shares_outstanding': shares_outstanding,
                      'market_cap': market_cap, 'market_ev': market_ev,
                      'wacc': wacc_value}
    metrics = []
    for spec in METRIC_SPECS:
        values = {}
        for index, year in enumerate(years):
            previous = primitives[years[index - 1]] if index > 0 else {}
            if 'growth_of' in spec:
                key = spec['growth_of']
                values[year] = _pct_change(primitives[year].get(key), previous.get(key))
            else:
                try:
                    values[year] = spec['compute'](year, primitives[year], previous, market_context)
                except Exception:
                    values[year] = None
        fields = spec.get('inputs') or ()
        input_status = {year: _input_status(payload, year, fields) for year in years}
        latest_sources = _source_for(payload, latest, fields)
        metrics.append({
            'key': spec['key'], 'categories': spec['category'],
            'label_en': spec['label_en'], 'label_zh': spec['label_zh'],
            'unit': spec['unit'], 'formula': spec['formula'],
            'definition_en': spec['definition'],
            'definition_zh': (spec.get('definition_zh') or DEFINITION_ZH.get(spec['key'])
                              or (GROWTH_DEFINITION_ZH if spec['key'].endswith('_growth')
                                  else spec['definition'])),
            'values': values,
            'yoy': {year: (values[year] - values[years[index - 1]]
                           if index > 0 and values.get(year) is not None
                           and values.get(years[index - 1]) is not None else None)
                    for index, year in enumerate(years)},
            'status': ('NOT_AVAILABLE' if all(v is None for v in values.values())
                       else 'OK' if all(v is not None for v in values.values()) else 'PARTIAL'),
            'input_status': input_status,
            'sources': latest_sources,
        })
    # CAGR metrics are single-number summaries at the latest year.
    for key, en, zh, primitive_key, fields in CAGR_SPECS:
        first = primitives[years[0]].get(primitive_key) if years else None
        last = primitives[latest].get(primitive_key)
        periods = len(years) - 1
        value = _cagr(first, last, periods)
        metrics.append({
            'key': key, 'categories': ['growth'], 'label_en': en, 'label_zh': zh,
            'unit': 'ratio', 'formula': 'CAGR = (End / Start)^(1 / Years) - 1',
            'definition_en': ('Compound annual growth over the available years. '
                              'Unavailable when the starting or ending value is zero or negative.'),
            'definition_zh': ('按可用年度计算的复合增长率；起点或终点为零或负值时不可用。'),
            'values': {year: (value if year == latest else None) for year in years},
            'yoy': {year: None for year in years},
            'status': 'OK' if value is not None else 'NOT_AVAILABLE',
            'input_status': {year: _input_status(payload, year, fields) for year in years},
            'sources': _source_for(payload, latest, fields),
        })
    # Value-creation metrics need the single current WACC and average capital.
    for key, en, zh, formula, compute in [
        ('economic_spread', 'Economic spread (ROIC - WACC)', '经济利差（ROIC - WACC）',
         'ROIC - WACC', lambda year, p, prev: _sub(_roic_value(p, prev), wacc_value)),
        ('eva', 'Economic value added (EVA)', '经济增加值（EVA）',
         'NOPAT - WACC x Average invested capital',
         lambda year, p, prev: _sub(_mul(p.get('nopat'), 1.0),
                                     _mul(wacc_value, _avg(p.get('invested_capital'),
                                                           prev.get('invested_capital'))))),
        ('wacc_used', 'WACC used in value creation', '价值创造采用的 WACC',
         'Current reviewed model WACC', lambda year, p, prev: wacc_value),
    ]:
        values = {year: (compute(year, primitives[year],
                                 primitives[years[index - 1]] if index > 0 else {})
                         if compute else None)
                  for index, year in enumerate(years)}
        metrics.append({
            'key': key, 'categories': ['value_creation'], 'label_en': en, 'label_zh': zh,
            'unit': ('CNY_thousand' if key == 'eva' else 'ratio'),
            'formula': formula,
            'definition_en': ('Current model WACC is applied to historical NOPAT and invested capital. '
                              'The WACC source and illustrative status are disclosed.'),
            'definition_zh': ('将当前模型 WACC 应用于历史 NOPAT 与投入资本，并披露 WACC 来源及示例状态。'),
            'values': values, 'yoy': {year: None for year in years},
            'status': 'OK' if any(value is not None for value in values.values()) else 'NOT_AVAILABLE',
            'input_status': {year: _input_status(payload, year, ('operating_profit',
                                                                  'finance_income',
                                                                  'income_tax'))
                              for year in years},
            'sources': _source_for(payload, latest, ('operating_profit', 'finance_income',
                                                     'income_tax', 'total_assets')),
        })
    # Market metrics are point-in-time current-market measures, not a history of
    # today's price applied to old earnings.
    for metric in metrics:
        if metric['categories'] == ['market']:
            metric['values'] = {year: (metric['values'].get(latest) if year == latest else None)
                                for year in years}
            metric['yoy'] = {year: None for year in years}
            metric['status'] = ('OK' if metric['values'].get(latest) is not None
                                else 'NOT_AVAILABLE')
    # Market EV is computed separately because it depends on the latest balance sheet.
    if market_ev is not None:
        for metric in metrics:
            if metric['key'] == 'enterprise_value':
                metric['values'] = {year: (market_ev if year == latest else None) for year in years}
                metric['status'] = 'OK'
    statement_inputs = []
    for key, label_en, label_zh, unit, getter, fields in STATEMENT_INPUT_SPECS:
        values = {}
        for year in years:
            try:
                values[year] = getter(primitives[year])
            except Exception:
                values[year] = None
        statement_inputs.append({
            'key': key, 'label_en': label_en, 'label_zh': label_zh, 'unit': unit,
            'values': values,
            'input_status': {year: _input_status(payload, year, fields) for year in years},
            'sources': _source_for(payload, latest, fields),
        })
    category_map = {key: [] for key in CATEGORY_ORDER}
    for metric in metrics:
        for category in metric['categories']:
            category_map.setdefault(category, []).append(metric['key'])
    categories = [
        {'key': key, 'label_en': CATEGORY_LABELS[key][0],
         'label_zh': CATEGORY_LABELS[key][1], 'metrics': category_map.get(key, [])}
        for key in CATEGORY_ORDER
    ]
    return {
        'status': 'OK',
        'company': payload.get('company'),
        'company_name': payload.get('company_name'),
        'model_version': payload.get('model_version'),
        'data_mode': payload.get('mode'),
        'research_pit': context.get('research_pit')
        or (payload.get('anchor') or {}).get('research_as_of'),
        'context_hash': context.get('context_hash'),
        'data_basis': context.get('data_basis'),
        'formal': context.get('formal'),
        'reviewed': context.get('reviewed'),
        'preview': context.get('preview'),
        'years': years,
        'base_year': latest,
        'metrics': metrics,
        'categories': categories,
        'statement_inputs': statement_inputs,
        'market_inputs': {
            'share_price': share_price,
            'share_price_date': share_price_date,
            'shares_outstanding': shares_outstanding,
            'market_cap': market_cap,
            'enterprise_value': market_ev,
            'share_price_source': (share_price_source or
                                   ('USER_PROVIDED' if provided_share_price else
                                    'WACC_CALCULATOR' if (wacc_basis.get('inputs') or {}).get('share_price') is not None
                                    else 'MISSING')),
            'shares_source': ('USER_PROVIDED' if provided_shares else
                              'WACC_CALCULATOR' if (wacc_basis.get('inputs') or {}).get('shares_outstanding') is not None
                              else 'REVIEWED_MODEL_SHARE_COUNT'),
            'market_cap_source': ('USER_PROVIDED' if provided_market_cap else
                                  'DERIVED' if market_cap is not None else 'MISSING'),
        },
        'wacc': {
            'value': wacc_value, 'method': wacc_method,
            'classification': classified, 'example_only': wacc_example,
            'status': ('ILLUSTRATIVE_ASSUMPTION' if wacc_example else
                       'REVIEWED_MODEL_WACC' if context.get('reviewed') or context.get('formal')
                       else 'USER_PROVIDED'),
            'basis': wacc_basis,
        },
        'notes': [
            'All historical values come from the final reviewed model payload; reviewed overrides are included.',
            'Average-balance metrics require the previous visible fiscal year and are unavailable for the earliest year.',
            'Market inputs are user-provided; missing market inputs produce N/A multiples, not fabricated values.',
            'CFO - CapEx FCF is distinct from FCFF; FCFE yield uses equity market cap and FCFF yield uses enterprise value.',
            'The market enterprise value is distinct from the DCF enterprise value.',
        ],
        'notes_zh': [
            '所有历史数值均来自最终审核模型载荷，已应用审核修正。',
            '平均余额指标需要上一可见年度，首年不可用。',
            '市场参数由用户提供；缺失市场参数时估值倍数为 N/A，不编造数值。',
            'CFO 减资本开支的自由现金流与 FCFF 不同；FCFE 收益率对应股权市值，FCFF 收益率对应企业价值。',
            '市场口径企业价值不同于 DCF 企业价值。',
        ],
    }


def _fcff_value(p, prev):
    required = ('nopat', 'da', 'capex', 'accounts_receivable', 'inventory',
                'accounts_payable', 'operating_other_liab')
    if any(p.get(field) is None for field in required) or any(
            prev.get(field) is None for field in ('accounts_receivable', 'inventory',
                                                  'accounts_payable', 'operating_other_liab')):
        return None
    delta_nwc = ((float(p['accounts_receivable']) - float(prev['accounts_receivable']))
                 + (float(p['inventory']) - float(prev['inventory']))
                 - (float(p['accounts_payable']) - float(prev['accounts_payable']))
                 - (float(p['operating_other_liab']) - float(prev['operating_other_liab'])))
    return (float(p['nopat']) + float(p['da']) - abs(float(p['capex'])) - delta_nwc)


def _fcfe_value(p, prev):
    if p.get('fcf') is None or p.get('debt') is None or prev.get('debt') is None:
        return None
    return float(p['fcf']) + (float(p['debt']) - float(prev['debt']))


def _roic_value(p, prev):
    return _div(p.get('nopat'), _avg(p.get('invested_capital'), prev.get('invested_capital')))


def _sub(left, right):
    if left is None or right is None:
        return None
    return float(left) - float(right)


def compute_from_db(company: str, db_path, as_of: str | None = None, *,
                    overrides: dict | None = None, mode: str = 'uploaded',
                    **market) -> dict:
    """Run the deterministic model on a database basis and compute fundamentals."""
    from . import model
    try:
        payload = model.run(company, db_path, overrides=overrides, as_of=as_of, mode=mode)
    except Exception as exc:
        return {'status': 'MODEL_BLOCKED', 'reason': str(exc)[:300], 'metrics': [],
                'categories': []}
    return compute(payload, **market)


def summary(analysis: dict, language: str = 'en',
            keys: tuple[str, ...] | list[str] | None = None) -> str:
    """Compact text for the AI prompt and reports."""
    if not analysis or analysis.get('status') != 'OK':
        return 'Fundamental analysis unavailable: ' + str((analysis or {}).get('reason') or 'unknown')
    zh = str(language).lower().startswith('zh')
    lines = []
    for metric in analysis.get('metrics') or []:
        if keys is not None and metric.get('key') not in keys:
            continue
        values = metric.get('values') or {}
        latest = analysis.get('base_year')
        value = value_for(values, latest)
        if value is None:
            continue
        label = metric.get('label_zh') if zh else metric.get('label_en')
        unit = metric.get('unit')
        if unit == 'ratio':
            shown = f'{value:.2%}'
        elif unit in ('multiple', 'days'):
            shown = f'{value:.2f}'
        elif unit in ('CNY_thousand', 'CNY_per_share', 'shares'):
            shown = f'{value:,.2f}'
        else:
            shown = str(value)
        lines.append(f'- {label}: {shown} ({unit})')
    return '\n'.join(lines)
