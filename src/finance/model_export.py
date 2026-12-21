"""State-aware export of the deterministic financial model.

The web page, JSON, Markdown and Excel exports must show the same effective model
and the same provenance.  This module formats a payload that the API has already
recomputed from the exact page inputs; it never recalculates a financial result.
"""
from __future__ import annotations

import datetime
import io
import json
import math

from . import drivers, fundamentals as fundamental_module, model, modes, statements

#: Bilingual labels for the main finance fields shown in the statements.
FIELD_ZH = {
    'revenue': '营业收入', 'cogs': '营业成本', 'taxes_surcharges': '税金及附加',
    'selling_expense': '销售费用', 'admin_expense': '管理费用', 'rd_expense': '研发费用',
    'finance_income': '财务收益', 'operating_profit': '营业利润',
    'profit_before_tax': '利润总额', 'income_tax': '所得税费用', 'net_profit': '净利润',
    'net_profit_parent': '归属于母公司股东的净利润', 'gross_profit': '毛利',
    'gross_margin': '毛利率', 'cash': '货币资金', 'cash_end': '现金及现金等价物',
    'accounts_receivable': '应收账款', 'inventory': '存货', 'current_assets': '流动资产合计',
    'total_assets': '资产总计', 'short_term_debt': '短期借款',
    'current_portion_lt_debt': '一年内到期的非流动负债', 'long_term_debt': '长期借款',
    'bonds_payable': '应付债券', 'accounts_payable': '应付账款',
    'notes_payable': '应付票据', 'contract_liabilities': '合同负债',
    'payroll_payable': '应付职工薪酬', 'taxes_payable': '应交税费',
    'other_payables': '其他应付款', 'deferred_income': '递延收益',
    'lt_payroll_payable': '长期应付职工薪酬',
    'other_current_liabilities': '其他流动负债',
    'trading_fin_liabilities': '交易性金融负债',
    'derivative_fin_liabilities': '衍生金融负债', 'lease_liability': '租赁负债',
    'provisions': '预计负债', 'deferred_tax_liability': '递延所得税负债',
    'other_noncurrent_liabilities': '其他非流动负债', 'deposits_taken': '吸收存款及同业存放',
    'current_liabilities': '流动负债合计', 'total_liabilities': '负债合计',
    'equity_parent': '归属于母公司股东权益合计', 'total_equity': '股东权益合计',
    'cfo': '经营活动现金流量净额', 'cfi': '投资活动现金流量净额',
    'cff': '筹资活动现金流量净额', 'capex': '资本开支（现金流出）',
    'fx_effect': '汇率变动影响', 'cash_begin': '年初现金及现金等价物',
    'da': '折旧和摊销', 'profit_before_tax_forecast': '利润总额',
    'ebit_core': '核心息税前利润', 'net_finance': '净财务收益',
    'nonop': '非经营项目', 'pbt': '利润总额', 'opex': '期间费用',
    'monetary_funds': '货币资金', 'cash_equivalents': '现金及现金等价物',
    'cash_basis_gap': '货币资金与现金等价物差额',
    'operating_other_liabilities': '其他经营负债',
    'unclassified_liabilities': '未分类负债', 'debt': '有息债务',
    'equity': '股东权益', 'delta_ar': '应收账款变动',
    'delta_inventory': '存货变动', 'delta_ap': '应付账款变动',
    'delta_operating_other_liabilities': '其他经营负债变动',
    'debt_change': '净新增债务', 'dividends': '支付的股利',
    'net_change': '现金等价物净变动', 'cash_equivalents_begin': '期初现金等价物',
    'cash_equivalents_end': '期末现金等价物',
    'unclassified_liability_change': '未分类负债变动',
    'gross_profit_historical': '毛利（收入减营业成本）',
}

SOURCE_EN = {'TRADITIONAL': 'Traditional', 'AI_ASSISTED': 'AI-Assisted',
             'WHAT_IF': 'What-if'}
SOURCE_ZH = {'TRADITIONAL': '传统模型', 'AI_ASSISTED': 'AI 辅助模型',
             'WHAT_IF': 'What-if 情景'}
BASIS_EN = {
    'FIXED_DEMO_FROZEN_SEED': 'Fixed Demo (frozen seed)',
    'REVIEWED_SESSION': 'Reviewed session (workspace snapshot)',
    'PREVIEW_UNREVIEWED_WORKSPACE': 'Unreviewed preview (workspace data)',
    'PREVIEW_UNREVIEWED_BUNDLED': 'Unreviewed preview (bundled seed)',
}
BASIS_ZH = {
    'FIXED_DEMO_FROZEN_SEED': '固定演示（冻结种子）',
    'REVIEWED_SESSION': '审核会话（工作区快照）',
    'PREVIEW_UNREVIEWED_WORKSPACE': '未审核预览（工作区数据）',
    'PREVIEW_UNREVIEWED_BUNDLED': '未审核预览（内置种子）',
}
DRIVER_LABELS = {
    'revenue_growth': ('Revenue growth', '营业收入增长率'),
    'gross_margin': ('Gross margin', '毛利率'),
    'opex_ratio': ('Operating expense ratio', '期间费用率'),
    'taxes_ratio': ('Taxes and surcharges / revenue', '税金及附加/收入'),
    'other_operating_ratio': ('Other operating income / revenue', '其他经营收益/收入'),
    'net_finance_ratio': ('Net finance income / revenue', '净财务收益/收入'),
    'nonop_ratio': ('Non-operating items / revenue', '非经营项目/收入'),
    'tax_rate': ('Effective tax rate', '有效所得税率'),
    'ar_days': ('Receivable days', '应收账款天数'),
    'inv_days': ('Inventory days', '存货天数'),
    'ap_days': ('Payable days', '应付账款天数'),
    'capex_ratio': ('CapEx / revenue', '资本开支/收入'),
    'da_ratio': ('D&A / revenue', '折旧摊销/收入'),
    'payout_ratio': ('Dividend payout ratio', '派息率'),
    'net_debt_issue': ('Net new debt (CNY thousand)', '净新增债务（人民币千元）'),
    'q4_revenue_growth': ('Q4 revenue growth', '第四季度收入增长'),
    'q4_gross_margin': ('Q4 gross margin', '第四季度毛利率'),
    'q4_net_margin': ('Q4 net margin', '第四季度净利率'),
    'q4_cfo_margin': ('Q4 CFO margin', '第四季度经营现金流率'),
}
SCALAR_LABELS = {
    'wacc': ('WACC', 'WACC'),
    'terminal_growth': ('Terminal growth', '永续增长率'),
    'cash_availability_ratio': ('Cash availability ratio', '现金可用比例'),
    'shares_outstanding': ('Shares outstanding', '已发行股数'),
    'base_year': ('Base year', '基准年'),
}
SCALAR_UNITS = {
    'wacc': 'ratio', 'terminal_growth': 'ratio',
    'cash_availability_ratio': 'ratio', 'shares_outstanding': 'shares',
    'base_year': 'year',
}
STATUS_ZH = {
    'OK': '通过', 'NOT_RUN': '未运行', 'NOT_APPROVED': '未批准',
    'BLOCKED_BASE_MISMATCH': '基础不一致，已阻止比较',
    'BLOCKED_FROZEN_SNAPSHOT_MISMATCH': '与冻结快照不一致，已阻止比较',
    'FROZEN_SNAPSHOT_REQUIRED': '需要冻结预测快照',
    'NOT_AVAILABLE': '不可用', 'NOT_COMPARABLE': '不可比',
    'AI_REJECTED': 'AI 建议被拒绝', 'AI_REVIEW_REQUIRED': '需要审核会话',
    'AI_REPLAY_NOT_AVAILABLE': '没有可回放的历史运行', 'ERROR': '错误',
    'AI_NOT_CONFIGURED': '未配置 API Key', 'AI_NOT_AUTHORISED': '未授权付费调用',
    'INSUFFICIENT_EVIDENCE': '证据不足', 'ALL_REJECTED': '全部被拒绝',
    'TRADITIONAL_NOT_GENERATED': '尚未生成正式模型',
}
VERDICT_ZH = {
    'BETTER': '更好', 'WORSE': '更差', 'UNCHANGED': '持平',
    'NOT_COMPARABLE': '不可比', 'NOT_APPROVED': '未批准', 'NOT_RUN': '未运行',
}
ACTUAL_NOTE_ZH = {
    'DCF per share is an intrinsic-value model output. No historical market price is '
    'presented as the true value; the comparison is Traditional vs AI-assisted only.':
        '每股 DCF 是内在价值模型输出，不将历史市场股价当作真实价值；对比仅限传统模型与 AI 辅助模型。',
    'Actual values are read only after the frozen forecast snapshot. AI-assisted values '
    'are shown only for APPROVED + VERIFIED assumptions on the same base; AI can be '
    'worse than Traditional.':
        '实际值只有在冻结预测快照之后才读取。AI 辅助值只对同一数据基础上已批准且核验通过的假设显示；'
        'AI 可能比传统模型更差。',
}
FLAG_ZH = {
    'Q4_ESTIMATED': '第四季度为估算值',
    'CAPEX_DA_ESTIMATED': '资本开支和折旧摊销为估算值',
    'BALANCING_RESIDUAL': '存在平衡残差',
    'CASH_END_ESTIMATED': '期末现金为估算值',
    'Q4_MODEL_NOT_FULLY_VERIFIED': '第四季度模型未完全核验',
    'VALUATION_DATE_IS_COMPOSED_YEAR_END': '估值日为合成年末',
    'TERMINAL_VALUE_SHARE_HIGH': '终值占企业价值比例较高',
    'REVENUE_GROWTH_DEFAULTED': '缺少历史收入增长率，使用可见的 5% 默认值',
    'SHARES_MODEL_DEFAULT': '未披露股本信息，使用模型默认股数',
    'PAYOUT_MODEL_DEFAULT': '未取得现金分红披露，分红率使用 0 默认值',
}
LIMITATION_ZH = [
    '预测覆盖从基准年起三年，不建模最后一个预测年度之后。',
    '终值占企业价值的比例较高；见 valuation.terminal_value_share。',
    '分红率使用披露的现金分红除以合并净利润；未单独归属少数股东股利。',
    '少数股东权益在同时披露总权益和归属于母公司权益时按账面价值扣除；未单独建模少数股东权益市场价值或未来归属。',
    'WACC 与永续增长率为说明性输入，不是实时市场数据估计。',
    '未分类其他负债按名义金额保持不变，不认定其经营现金流性质。',
    '货币资金与现金等价物的差额保持不变，并作为未分类项目处理。',
    '其他资产按 CapEx 减 D&A 滚动；其中的金融资产变动未单独建模。',
    '净新增债务默认 0，单位为人民币千元绝对变动，不是收入或债务的百分比。',
    '非经营性金融资产仅使用明确抽取的金融工具项目；战略性长期股权投资和投资性房地产不计入股权桥接。',
    '汇率影响以及债务发行和分红以外的融资现金流未预测；现金等价物按 CFO+CFI+CFF 滚动。',
    '净财务收益按收入占比预测，未按平均债务和已披露利息费用重算；未建模债务联动利息预测。',
    '每股价值使用最新年报股本附注中的已发行股数；未建模摊薄股数和库存股调整。',
    '本结果为演示估值，不构成投资建议或目标价。',
]


def _bi(en, zh):
    return f'{en} / {zh}'


def _value(value):
    if value is None:
        return '—'
    if isinstance(value, bool):
        return 'TRUE' if value else 'FALSE'
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return value


def _field_label(field):
    en = model.FIELD_LABELS.get(field, field)
    return _bi(en, FIELD_ZH.get(field, field))


def _source_label(payload):
    context = payload.get('model_context') or {}
    source = context.get('model_source') or (
        'AI_ASSISTED' if payload.get('assumptions_source') == 'AI_ASSISTED'
        else 'TRADITIONAL')
    basis = context.get('data_basis') or ''
    if context.get('what_if'):
        base = context.get('base_model_source') or 'TRADITIONAL'
        return _bi(f"What-if (base: {SOURCE_EN.get(base, base)})",
                   f"What-if 情景（基础：{SOURCE_ZH.get(base, base)}）")
    return _bi(SOURCE_EN.get(source, source), SOURCE_ZH.get(source, source))


def _basis_label(payload):
    basis = (payload.get('model_context') or {}).get('data_basis') or ''
    return _bi(BASIS_EN.get(basis, basis), BASIS_ZH.get(basis, basis))


def _metadata_line(payload, include_hash=True):
    context = payload.get('model_context') or {}
    review = payload.get('review') or {}
    generated = context.get('generated_at') or datetime.datetime.now(
        datetime.timezone.utc).isoformat()
    parts = [
        _bi('Company', '公司') + ':' + ' ' + (
            f"{payload.get('company_name')} ({payload.get('company')})"
            if payload.get('company_name') and payload.get('company_name') != payload.get('company')
            else str(payload.get('company') or '—')),
        _bi('Model', '模型') + f": {_source_label(payload)}",
        _bi('Data basis', '数据基础') + f": {_basis_label(payload)}",
        _bi('PIT', '研究截止日') + f": {context.get('research_pit') or payload.get('anchor', {}).get('research_as_of', '—')}",
        _bi('Engine version', '引擎版本') + f": {context.get('model_version') or payload.get('model_version', '—')}",
        _bi('Valuation date', '估值日') + f": {payload.get('valuation', {}).get('valuation_date', '—')}",
        _bi('Unit', '单位') + ": CNY thousand / 人民币千元",
        _bi('Generated (UTC)', '生成时间（UTC）') + f": {generated}",
    ]
    if review:
        parts.append(_bi('Review', '审核') + f": {review.get('reviewer') or '—'}")
        parts.append(_bi('Data version', '数据版本') + f": {review.get('data_version', '—')}")
    if include_hash and context.get('context_hash'):
        parts.append(_bi('Context hash', '上下文哈希') + f": {context.get('context_hash')[:16]}…")
    return ' | '.join(parts)


def _note_basis(payload):
    context = payload.get('model_context') or {}
    notes = []
    if context.get('preview'):
        notes.append(_bi('PREVIEW ONLY — not a formal reviewed model.',
                         '仅供预览——不是正式审核模型。'))
    if context.get('what_if'):
        notes.append(_bi('WHAT-IF — does not overwrite the reviewed snapshot or formal model.',
                         'WHAT-IF 情景——不会覆盖审核快照或正式模型。'))
    if context.get('reviewed'):
        notes.append(_bi('Reviewed data version ' + str(context.get('data_version')),
                         '审核数据版本 ' + str(context.get('data_version'))))
    if context.get('model_source') == 'AI_ASSISTED':
        notes.append(_bi('Approved AI assumptions are layered on the same traditional base.',
                         '已批准的 AI 假设叠加在相同的传统模型基础上。'))
    if payload.get('review', {}).get('snapshot_manifest_hash'):
        notes.append(_bi('Frozen snapshot ' + str(payload['review'].get('snapshot_manifest_hash'))[:16] + '…',
                         '冻结快照 ' + str(payload['review'].get('snapshot_manifest_hash'))[:16] + '…'))
    return ' '.join(notes)


def _style_title(ws, text, max_col):
    from openpyxl.styles import Alignment, Font, PatternFill

    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max_col)
    cell = ws.cell(row=1, column=1, value=text)
    cell.fill = PatternFill('solid', fgColor='1F3864')
    cell.font = Font(color='FFFFFF', bold=True, size=14)
    cell.alignment = Alignment(vertical='center', wrap_text=True)
    ws.row_dimensions[1].height = 24
    ws.sheet_view.showGridLines = False


def _style_context(ws, payload, max_col):
    from openpyxl.styles import Alignment, Font

    line = _metadata_line(payload)
    ws.merge_cells(start_row=2, start_column=1, end_row=2, end_column=max_col)
    cell = ws.cell(row=2, column=1, value=line)
    cell.alignment = Alignment(wrap_text=True, vertical='top')
    cell.font = Font(size=9, color='404040')
    ws.row_dimensions[2].height = 46
    note = _note_basis(payload)
    if note:
        ws.merge_cells(start_row=3, start_column=1, end_row=3, end_column=max_col)
        nc = ws.cell(row=3, column=1, value=note)
        nc.alignment = Alignment(wrap_text=True, vertical='top')
        nc.font = Font(size=9, italic=True, color='7F6000')
        ws.row_dimensions[3].height = 30
        return 5
    return 4


def _section(ws, row, text, max_col):
    from openpyxl.styles import Alignment, Font, PatternFill

    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=max_col)
    cell = ws.cell(row=row, column=1, value=text)
    cell.fill = PatternFill('solid', fgColor='DDEBF7')
    cell.font = Font(bold=True, size=11, color='1F3864')
    cell.alignment = Alignment(vertical='center')
    return row + 1


def _table(ws, start_row, headers, rows, *, widths=None, row_formats=None,
           col_formats=None, header_fill='1F3864'):
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    thin = Side(style='thin', color='BFBFBF')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    header_fill = PatternFill('solid', fgColor=header_fill)
    header_font = Font(color='FFFFFF', bold=True, size=10)
    row = start_row
    for column, header in enumerate(headers, 1):
        cell = ws.cell(row=row, column=column, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        cell.border = border
    ws.row_dimensions[row].height = 34
    for offset, values in enumerate(rows, 1):
        current = row + offset
        row_format = (row_formats[offset - 1] if row_formats and offset - 1 < len(row_formats)
                      else None)
        for column, value in enumerate(values, 1):
            cell = ws.cell(row=current, column=column, value=_value(value))
            cell.border = border
            cell.alignment = Alignment(vertical='top', wrap_text=isinstance(value, (dict, list, str))
                                       and column > 3)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                if col_formats and column in col_formats:
                    cell.number_format = col_formats[column]
                elif row_format:
                    cell.number_format = row_format
    if widths:
        from openpyxl.utils import get_column_letter
        for column, width in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(column)].width = width
    return row + len(rows) + 2


def _simple_rows(ws, start_row, pairs, *, widths=(38, 70)):
    rows = [[label, value] for label, value in pairs]
    return _table(ws, start_row, [_bi('Item', '项目'), _bi('Value', '数值')], rows,
                  widths=widths)


def _year_get(mapping, year):
    if not isinstance(mapping, dict):
        return None
    if year in mapping:
        return mapping[year]
    return mapping.get(str(year))


def _historical_year(payload, year):
    return _year_get((payload.get('historical') or {}).get('statements') or {}, year) or {}


def _historical_ratio(payload, year):
    return _year_get((payload.get('historical') or {}).get('ratios') or {}, year) or {}


def _income_historical(payload, year):
    entry = _historical_year(payload, year)
    values = entry.get('values') or {}
    ratio = _historical_ratio(payload, year)
    revenue, cogs = values.get('revenue'), values.get('cogs')
    gross = (revenue - abs(cogs)) if revenue is not None and cogs is not None else None
    def exp(field):
        value = values.get(field)
        return None if value is None else abs(float(value))
    other_op = ratio.get('other_operating_ratio')
    net_finance = ratio.get('net_finance_ratio')
    nonop = ratio.get('nonop_ratio')
    return {
        'revenue': revenue,
        'cogs': exp('cogs'),
        'gross_profit': gross,
        'opex': ratio.get('opex'),
        'taxes_surcharges': exp('taxes_surcharges'),
        'selling_expense': exp('selling_expense'),
        'admin_expense': exp('admin_expense'),
        'rd_expense': exp('rd_expense'),
        'income_tax': exp('income_tax'),
        'operating_profit': values.get('operating_profit'),
        'profit_before_tax': values.get('profit_before_tax'),
        'net_profit': values.get('net_profit'),
        'net_profit_parent': values.get('net_profit_parent'),
        'finance_income': values.get('finance_income'),
        'other_operating': None if revenue is None or other_op is None else revenue * other_op,
        'ebit_core': ratio.get('ebit_core'),
        'net_finance': (values.get('finance_income') if values.get('finance_income') is not None
                        else (None if revenue is None or net_finance is None else revenue * net_finance)),
        'nonop': None if revenue is None or nonop is None else revenue * nonop,
        'pbt': values.get('profit_before_tax'),
        'tax_rate': ratio.get('tax_rate'),
        'gross_margin': gross / revenue if revenue else None,
    }


def _income_forecast(year):
    income = year.get('income_statement') or {}
    return {
        'revenue': income.get('revenue'),
        'cogs': income.get('cogs'),
        'gross_profit': income.get('gross_profit'),
        'opex': income.get('opex'),
        'taxes_surcharges': income.get('taxes_surcharges'),
        'other_operating': income.get('other_operating'),
        'ebit_core': income.get('ebit_core'),
        'net_finance': income.get('net_finance'),
        'nonop': income.get('nonop'),
        'pbt': income.get('pbt'),
        'tax_rate': income.get('tax_rate'),
        'income_tax': income.get('income_tax'),
        'net_profit': income.get('net_profit'),
    }


def _balance_historical(payload, year):
    entry = _historical_year(payload, year)
    values = entry.get('values') or {}
    ratio = _historical_ratio(payload, year)
    return {
        'monetary_funds': ratio.get('cash_monetary'),
        'cash_equivalents': ratio.get('cash_equivalents'),
        'cash_basis_gap': ratio.get('cash_basis_gap'),
        'accounts_receivable': values.get('accounts_receivable'),
        'inventory': values.get('inventory'),
        'other_assets': ratio.get('other_assets'),
        'total_assets': values.get('total_assets'),
        'accounts_payable': values.get('accounts_payable'),
        'operating_other_liabilities': ratio.get('operating_other_liab'),
        'debt': ratio.get('debt'),
        'unclassified_liabilities': ratio.get('unclassified_liab'),
        'total_liabilities': values.get('total_liabilities'),
        'equity': values.get('total_equity'),
    }


def _balance_forecast(year):
    balance = year.get('balance_sheet') or {}
    return {
        'monetary_funds': balance.get('monetary_funds'),
        'cash_equivalents': balance.get('cash_equivalents'),
        'cash_basis_gap': balance.get('cash_basis_gap'),
        'accounts_receivable': balance.get('accounts_receivable'),
        'inventory': balance.get('inventory'),
        'other_assets': balance.get('other_assets'),
        'total_assets': balance.get('total_assets'),
        'accounts_payable': balance.get('accounts_payable'),
        'operating_other_liabilities': balance.get('operating_other_liabilities'),
        'debt': balance.get('debt'),
        'unclassified_liabilities': balance.get('unclassified_liabilities'),
        'total_liabilities': balance.get('total_liabilities'),
        'equity': balance.get('equity'),
    }


def _cash_historical(payload, year):
    entry = _historical_year(payload, year)
    values = entry.get('values') or {}
    capex = values.get('capex')
    return {
        'net_profit': values.get('net_profit'),
        'da': values.get('da'),
        'cfo': values.get('cfo'),
        'cfi': values.get('cfi'),
        'cff': values.get('cff'),
        'capex': None if capex is None else abs(float(capex)),
        'fx_effect': values.get('fx_effect'),
        'cash_equivalents_begin': values.get('cash_begin'),
        'cash_equivalents_end': values.get('cash_end'),
    }


def _cash_forecast(year):
    flow = year.get('cash_flow') or {}
    capex = flow.get('capex')
    return {
        'net_profit': flow.get('net_profit'),
        'da': flow.get('da'),
        'delta_ar': flow.get('delta_ar'),
        'delta_inventory': flow.get('delta_inventory'),
        'delta_ap': flow.get('delta_ap'),
        'delta_operating_other_liabilities': flow.get('delta_operating_other_liabilities'),
        'cfo': flow.get('cfo'),
        'capex': None if capex is None else abs(float(capex)),
        'cfi': flow.get('cfi'),
        'debt_change': flow.get('debt_change'),
        'dividends': flow.get('dividends'),
        'cff': flow.get('cff'),
        'net_change': flow.get('net_change'),
        'cash_equivalents_begin': flow.get('cash_equivalents_begin'),
        'cash_equivalents_end': flow.get('cash_equivalents_end'),
        'unclassified_liability_change': flow.get('unclassified_liability_change'),
    }


INCOME_ITEMS = [
    ('revenue', 'Revenue', '营业收入', 'CNY_thousand'),
    ('cogs', 'Cost of sales', '营业成本', 'CNY_thousand'),
    ('gross_profit', 'Gross profit', '毛利', 'CNY_thousand'),
    ('opex', 'Operating expenses', '期间费用', 'CNY_thousand'),
    ('taxes_surcharges', 'Taxes and surcharges', '税金及附加', 'CNY_thousand'),
    ('selling_expense', 'Selling expenses', '销售费用', 'CNY_thousand'),
    ('admin_expense', 'Administrative expenses', '管理费用', 'CNY_thousand'),
    ('rd_expense', 'R&D expenses', '研发费用', 'CNY_thousand'),
    ('other_operating', 'Other operating income', '其他经营收益', 'CNY_thousand'),
    ('ebit_core', 'EBIT (core)', '核心息税前利润', 'CNY_thousand'),
    ('net_finance', 'Net finance income', '净财务收益', 'CNY_thousand'),
    ('nonop', 'Non-operating items', '非经营项目', 'CNY_thousand'),
    ('pbt', 'Profit before tax', '利润总额', 'CNY_thousand'),
    ('operating_profit', 'Operating profit', '营业利润', 'CNY_thousand'),
    ('tax_rate', 'Effective tax rate', '有效所得税率', 'ratio'),
    ('gross_margin', 'Gross margin', '毛利率', 'ratio'),
    ('income_tax', 'Income tax expense', '所得税费用', 'CNY_thousand'),
    ('net_profit', 'Net profit', '净利润', 'CNY_thousand'),
    ('net_profit_parent', 'Net profit attributable to parent', '归属于母公司股东的净利润', 'CNY_thousand'),
]
BALANCE_ITEMS = [
    ('monetary_funds', 'Monetary funds', '货币资金', 'CNY_thousand'),
    ('cash_equivalents', 'Cash and cash equivalents', '现金及现金等价物', 'CNY_thousand'),
    ('cash_basis_gap', 'Monetary funds minus cash equivalents', '货币资金与现金等价物差额', 'CNY_thousand'),
    ('accounts_receivable', 'Accounts receivable', '应收账款', 'CNY_thousand'),
    ('inventory', 'Inventory', '存货', 'CNY_thousand'),
    ('other_assets', 'Other assets', '其他资产', 'CNY_thousand'),
    ('total_assets', 'Total assets', '资产总计', 'CNY_thousand'),
    ('accounts_payable', 'Accounts payable', '应付账款', 'CNY_thousand'),
    ('operating_other_liabilities', 'Operating other liabilities', '其他经营负债', 'CNY_thousand'),
    ('debt', 'Interest-bearing debt', '有息债务', 'CNY_thousand'),
    ('unclassified_liabilities', 'Unclassified liabilities', '未分类负债', 'CNY_thousand'),
    ('total_liabilities', 'Total liabilities', '负债合计', 'CNY_thousand'),
    ('equity', 'Equity', '股东权益', 'CNY_thousand'),
]
CASH_ITEMS = [
    ('net_profit', 'Net profit', '净利润', 'CNY_thousand'),
    ('da', 'D&A', '折旧和摊销', 'CNY_thousand'),
    ('delta_ar', 'Change in receivables', '应收账款变动', 'CNY_thousand'),
    ('delta_inventory', 'Change in inventory', '存货变动', 'CNY_thousand'),
    ('delta_ap', 'Change in payables', '应付账款变动', 'CNY_thousand'),
    ('delta_operating_other_liabilities', 'Change in operating other liabilities', '其他经营负债变动', 'CNY_thousand'),
    ('cfo', 'Operating cash flow', '经营活动现金流量净额', 'CNY_thousand'),
    ('capex', 'CapEx (cash outflow)', '资本开支（现金流出）', 'CNY_thousand'),
    ('cfi', 'Investing cash flow', '投资活动现金流量净额', 'CNY_thousand'),
    ('fx_effect', 'FX effect', '汇率变动影响', 'CNY_thousand'),
    ('debt_change', 'Net debt issuance', '净新增债务', 'CNY_thousand'),
    ('dividends', 'Dividends paid', '支付的股利', 'CNY_thousand'),
    ('cff', 'Financing cash flow', '筹资活动现金流量净额', 'CNY_thousand'),
    ('net_change', 'Net change in cash equivalents', '现金等价物净变动', 'CNY_thousand'),
    ('cash_equivalents_begin', 'Cash equivalents, beginning', '期初现金等价物', 'CNY_thousand'),
    ('cash_equivalents_end', 'Cash equivalents, ending', '期末现金等价物', 'CNY_thousand'),
    ('unclassified_liability_change', 'Unclassified liability change', '未分类负债变动', 'CNY_thousand'),
]


def _statement_sheet(ws, payload, row, scenario):
    from openpyxl.styles import Alignment, Font, PatternFill

    years = [int(year) for year in payload.get('history_years') or []]
    forecast_years = [int(year) for year in payload.get('forecast_years') or []]
    scenario_payload = (payload.get('scenarios') or {}).get(scenario) or {}
    forecast_by_year = {int(item.get('year')): item
                        for item in scenario_payload.get('years') or []}
    ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=len(years) + len(forecast_years) + 3)
    note = _bi(
        f'Historical expenses and CapEx are shown as positive magnitudes; forecast '
        f'cash-flow lines use the model sign convention with CapEx shown as a positive '
        f'cash outflow. Forecast statements use the "{scenario}" scenario.',
        f'历史期间费用和资本开支以正数金额展示；预测现金流沿用模型符号约定，资本开支以正现金流出展示。预测报表使用“{scenario}”情景。')
    cell = ws.cell(row=row, column=1, value=note)
    cell.font = Font(size=9, italic=True, color='7F6000')
    cell.alignment = Alignment(wrap_text=True)
    row += 1
    return row, years, forecast_years, forecast_by_year


def _write_statement(ws, payload, row, spec, historical_getter, forecast_getter,
                     scenario, unit_label=None):
    row, years, forecast_years, forecast_by_year = _statement_sheet(ws, payload, row, scenario)
    headers = ([_bi('Item', '项目')] +
               [f'Actual {year} / 实际 {year}' for year in years] +
               [f'Forecast {year} / 预测 {year}' for year in forecast_years] +
               [_bi('Unit', '单位'), _bi('Note', '说明')])
    rows = []
    formats = []
    for key, label_en, label_zh, unit in spec:
        hist_values = [historical_getter(payload, year).get(key) for year in years]
        fcst_values = [forecast_getter(forecast_by_year.get(year) or {}).get(key)
                       for year in forecast_years]
        if all(value is None for value in hist_values + fcst_values):
            continue
        rows.append([_bi(label_en, label_zh)] + hist_values + fcst_values +
                    [unit, '—'])
        formats.append('0.0000' if unit == 'ratio' else '#,##0')
    row = _table(ws, row, headers, rows, widths=[40] + [16] * (len(years) + len(forecast_years)) + [18, 16],
                 row_formats=formats)
    return row


def _sheet_title(ws, payload, en, zh, max_col):
    _style_title(ws, _bi(en, zh), max_col)
    return _style_context(ws, payload, max_col)


def _summary_rows(payload, scenario='base'):
    context = payload.get('model_context') or {}
    valuation = payload.get('valuation') or {}
    assumptions = payload.get('assumptions') or {}
    review = payload.get('review') or {}
    wacc_basis = (payload.get('wacc_calculation')
                  or context.get('wacc_basis') or {})
    rows = [
        [_bi('Model', '模型'), _source_label(payload), ''],
        [_bi('Data basis', '数据基础'), _basis_label(payload), ''],
        [_bi('Formal', '正式模型'), _value(context.get('formal')), ''],
        [_bi('Reviewed', '已审核'), _value(context.get('reviewed')), ''],
        [_bi('Preview only', '仅预览'), _value(context.get('preview')), ''],
        [_bi('What-if', 'What-if 情景'), _value(context.get('what_if')), ''],
        [_bi('Base model for What-if', 'What-if 基础模型'),
         SOURCE_EN.get(context.get('base_model_source')) or '—', ''],
        [_bi('Company', '公司'), payload.get('company'), ''],
        [_bi('Research PIT', '研究截止日'), context.get('research_pit'), 'date'],
        [_bi('Valuation date', '估值日'), valuation.get('valuation_date'), 'date'],
        [_bi('Review session', '审核会话'), context.get('review_session_id') or '—', ''],
        [_bi('Data version', '数据版本'), context.get('data_version'), ''],
        [_bi('Reviewer', '审核人'), review.get('reviewer') or '—', ''],
        [_bi('Snapshot hash', '快照哈希'), context.get('snapshot_hash') or '—', ''],
        [_bi('Engine model version', '引擎模型版本'), context.get('model_version') or payload.get('model_version'), ''],
        [_bi('Review model version', '审核模型版本'), context.get('review_model_version') or '—', ''],
        [_bi('Context hash', '上下文哈希'), context.get('context_hash') or '—', ''],
        [_bi('Generated (UTC)', '生成时间（UTC）'), context.get('generated_at') or '—', ''],
        [_bi('Statement scenario', '报表情景'), scenario, ''],
        [_bi('WACC method', 'WACC 方法'), wacc_basis.get('mode') or wacc_basis.get('method') or '—', ''],
        [_bi('WACC', 'WACC'), valuation.get('wacc'), 'ratio'],
        [_bi('Terminal growth', '永续增长率'), valuation.get('terminal_growth'), 'ratio'],
        [_bi('Dividend payout (forecast)', '预测分红率'),
         next(iter((assumptions.get('payout_ratio') or {}).values()), None), 'ratio'],
        [_bi('Payout ratio source', '分红率来源'),
         assumptions.get('payout_ratio_source'), ''],
        [_bi('Enterprise value', '企业价值'), valuation.get('enterprise_value'), 'CNY_thousand'],
        [_bi('Net debt', '净债务'), valuation.get('net_debt'), 'CNY_thousand'],
        [_bi('NCI', '少数股东权益'), valuation.get('nci'), 'CNY_thousand'],
        [_bi('NCI deducted', '已扣除少数股东权益'), valuation.get('nci_deducted'), ''],
        [_bi('Non-operating financial assets', '非经营性金融资产'),
         valuation.get('non_operating_financial_assets'), 'CNY_thousand'],
        [_bi('Equity value', '股权价值'), valuation.get('equity_value'), 'CNY_thousand'],
        [_bi('Shares outstanding', '已发行股数'), valuation.get('shares_outstanding'), 'shares'],
        [_bi('DCF per share (CNY)', '每股 DCF（元）'), valuation.get('value_per_share_cny'), 'CNY_per_share'],
        [_bi('Terminal value share', '终值占企业价值比例'), valuation.get('terminal_value_share'), 'ratio'],
        [_bi('Sum of PV FCFF', '显式期 FCFF 现值合计'), valuation.get('sum_pv_fcff'), 'CNY_thousand'],
        [_bi('Terminal value', '终值'), valuation.get('terminal_value'), 'CNY_thousand'],
        [_bi('PV of terminal value', '终值现值'), valuation.get('pv_terminal_value'), 'CNY_thousand'],
        [_bi('Base year', '基准年'), assumptions.get('base_year'), ''],
        [_bi('Forecast years', '预测年份'), ', '.join(str(year) for year in payload.get('forecast_years') or []), ''],
    ]
    return rows


def _sheet_summary(wb, payload, scenario='base'):
    ws = wb.create_sheet('Model Summary')
    row = _sheet_title(ws, payload, 'Model Summary', '模型摘要', 8)
    row = _section(ws, row, _bi('Model and valuation context', '模型与估值上下文'), 8)
    rows = _summary_rows(payload, scenario)
    formats = []
    for row_values in rows:
        unit = row_values[2]
        formats.append('#,##0' if unit in ('CNY_thousand', 'shares') else
                       '0.0000' if unit in ('ratio', 'CNY_per_share') else None)
    row = _table(ws, row, [_bi('Item', '项目'), _bi('Value', '数值'), _bi('Unit / note', '单位 / 说明')],
                 rows, widths=[44, 34, 22], row_formats=formats)
    checks = payload.get('checks') or {}
    validation = payload.get('model_validation') or {}
    row = _section(ws, row, _bi('Model checks', '模型检查'), 8)
    check_rows = [
        [_bi('Balance sheet balances', '资产负债表平衡'), checks.get('balance_sheet_balances'),
         _bi('Max residual', '最大残差'), checks.get('max_balance_residual')],
        [_bi('Cash flow ties', '现金流勾稽'), checks.get('cash_flow_ties'),
         _bi('Max residual', '最大残差'), checks.get('max_cash_flow_residual')],
        [_bi('CFO reconciles from detail', '经营现金流明细勾稽'), checks.get('cfo_reconciles_from_detail'),
         '', ''],
        [_bi('Drivers within bounds', '驱动因素在合理范围'), checks.get('drivers_within_bounds'), '', ''],
        [_bi('Equity bridge reconciles', '股权桥接勾稽'), validation.get('equity_bridge_reconciles'), '', ''],
        [_bi('NCI deducted', '已扣除少数股东权益'), validation.get('nci_deducted'),
         _bi('NCI value', '少数股东权益金额'), validation.get('nci_value')],
        [_bi('Terminal value share high', '终值占比高'), validation.get('terminal_value_share_high'),
         _bi('Terminal share', '终值占比'), validation.get('terminal_value_share')],
    ]
    _table(ws, row, [_bi('Check', '检查'), _bi('Result', '结果'), _bi('Detail', '明细'), ''],
           check_rows, widths=[34, 14, 24, 18])
    return ws


def _correction_map(payload):
    review = payload.get('review') or {}
    result = {}
    for item in (review.get('corrections')
                 or (payload.get('input_manifest') or {}).get('corrections') or []):
        year = item.get('fiscal_year')
        metric = item.get('metric')
        if year is not None and metric:
            result[(int(year), metric)] = item
    return result


def _sheet_historical(wb, payload):
    ws = wb.create_sheet('Historical Statements')
    row = _sheet_title(ws, payload, 'Historical Statements', '历史财务报表', 12)
    row = _section(ws, row, _bi(
        'Final used values reflect verified reviewed corrections. Original values and reasons are shown when overridden. Raw values keep the source sign convention; expenses and CapEx can be negative in the filing.',
        '最终使用值包含已核验的审核修正；存在修正时列出原始值与理由。原始值保留来源符号约定，费用和资本开支在财报中可能为负数。'), 12)
    corrections = _correction_map(payload)
    rows = []
    for year in payload.get('history_years') or []:
        year = int(year)
        entry = _historical_year(payload, year)
        values = entry.get('values') or {}
        fields = entry.get('fields') or {}
        statuses = entry.get('value_status') or {}
        overrides = entry.get('overrides') or {}
        filing = entry.get('filing') or {}
        for field in statements.FIELDS:
            value = values.get(field)
            if value is None and field not in fields and field not in overrides:
                continue
            meta = fields.get(field) or {}
            correction = corrections.get((year, field)) or {}
            original = (overrides.get(field) or {}).get('original',
                        correction.get('original_value'))
            if field in overrides and original is None:
                original = correction.get('original_value')
            status = statuses.get(field) or ('ACTUAL_ZERO' if value == 0 else
                                             'ACTUAL' if value is not None else 'NOT_DISCLOSED')
            if field in overrides:
                status = f'{status}; REVIEWED_OVERRIDE'
            rows.append([
                year, field, _field_label(field), value, 'CNY_thousand', original,
                correction.get('reason'), status, meta.get('page'),
                meta.get('published_at') or filing.get('published_at'),
                filing.get('filing_id'), meta.get('source_id'),
            ])
    if not rows:
        row = _section(ws, row, _bi('No historical statements available', '没有历史报表数据'), 12)
    else:
        row = _table(ws, row, [
            _bi('FY', '年度'), _bi('Field', '字段'), _bi('Label', '名称'),
            _bi('Final value (raw)', '最终使用值（原始）'), _bi('Unit', '单位'),
            _bi('Original value', '原始值'), _bi('Override reason', '修正理由'),
            _bi('Status', '状态'), _bi('Source page', '来源页'),
            _bi('Published', '披露日'), _bi('Filing ID', '文件 ID'),
            _bi('Source ID', '来源 ID')],
            rows, widths=[8, 28, 34, 20, 16, 20, 42, 34, 10, 14, 42, 42],
            col_formats={4: '#,##0', 6: '#,##0', 9: '0'})
    return ws


def _overlay_flat(overlay):
    result = {}
    for driver, value in (overlay or {}).items():
        if isinstance(value, dict):
            for year, number in value.items():
                result[(driver, str(year))] = number
        else:
            result[(driver, 'Q4')] = value
    return result


def _provenance_for(payload, driver):
    provenance = payload.get('assumption_provenance') or {}
    mapping = {
        'ar_days': 'working_capital_days', 'inv_days': 'working_capital_days',
        'ap_days': 'working_capital_days',
    }
    family = mapping.get(driver, driver)
    item = provenance.get(family)
    if isinstance(item, dict):
        return item
    sources = payload.get('parameter_sources') or {}
    return {'source': sources.get(driver) or 'MODEL_ASSUMPTION'}


def _sheet_assumptions(wb, payload):
    ws = wb.create_sheet('Forecast Assumptions')
    row = _sheet_title(ws, payload, 'Forecast Assumptions', '预测假设', 10)
    inputs = payload.get('assumption_inputs') or model.assumption_inputs(
        payload.get('assumptions') or {})
    definitions = payload.get('driver_definitions') or drivers.definitions()
    context = payload.get('model_context') or {}
    ai_overlay = (payload.get('approved_assumptions')
                  or (context.get('ai_info') or {}).get('approved_assumptions') or {})
    overlay_flat = _overlay_flat(ai_overlay)
    row = _section(ws, row, _bi('Effective assumption inputs', '实际生效的假设输入'), 10)
    rows = []
    formats = []
    for key in drivers.ALLOWED_DRIVERS:
        if key not in inputs:
            continue
        value = inputs.get(key)
        definition = definitions.get(key) or drivers.definition(key) or {}
        label_en, label_zh = DRIVER_LABELS.get(key, (key, key))
        unit = definition.get('unit') or ('ratio' if key not in drivers.DAY_DRIVERS
                                          and key not in drivers.ABSOLUTE_DRIVERS else
                                          'days' if key in drivers.DAY_DRIVERS else
                                          'CNY_thousand')
        prov = _provenance_for(payload, key)
        source = prov.get('source') or 'MODEL_ASSUMPTION'
        classification = prov.get('classification') or ''
        if isinstance(value, dict):
            for year in payload.get('forecast_years') or sorted(value):
                number = _year_get(value, year)
                if number is None:
                    continue
                overlay_value = overlay_flat.get((key, str(year)))
                row_source = (f'AI_APPROVED: {overlay_value}' if overlay_value is not None
                              else ('WHAT_IF_EFFECTIVE; ' if context.get('what_if')
                                    else '') + str(source))
                rows.append([
                    _bi(label_en, label_zh), str(year), number, unit,
                    classification, row_source,
                    drivers.formula_text(key), definition.get('definition_en') or '',
                ])
                formats.append('0.0000' if unit == 'ratio' else
                               '0.00' if unit == 'days' else '#,##0')
        else:
            year = 'Q4 / 季度' if key.startswith('q4_') else '—'
            overlay_value = overlay_flat.get((key, 'Q4'))
            rows.append([
                _bi(label_en, label_zh), year, value, unit,
                classification, str(source), drivers.formula_text(key),
                definition.get('definition_en') or '',
            ])
            formats.append('0.0000' if unit == 'ratio' else '#,##0')
    if rows:
        row = _table(ws, row, [
            _bi('Driver', '驱动因素'), _bi('Year', '年份'), _bi('Effective input', '实际输入'),
            _bi('Unit', '单位'), _bi('Classification', '分类'), _bi('Source', '来源'),
            _bi('Formula', '公式'), _bi('Definition', '定义')],
            rows, widths=[30, 10, 18, 14, 28, 44, 28, 64],
            row_formats=formats)
    else:
        row = _section(ws, row, _bi('No assumption inputs available', '没有假设输入'), 10)
    row = _section(ws, row, _bi('Non-driver scalar assumptions', '非驱动标量假设'), 10)
    scalar_rows = []
    for key in ('wacc', 'terminal_growth', 'cash_availability_ratio',
                'shares_outstanding', 'base_year'):
        if key not in inputs:
            continue
        label_en, label_zh = SCALAR_LABELS[key]
        scalar_rows.append([
            _bi(label_en, label_zh), inputs[key], SCALAR_UNITS.get(key, ''),
            _provenance_for(payload, key).get('classification') or '',
            _provenance_for(payload, key).get('source') or '',
        ])
    if scalar_rows:
        row = _table(ws, row, [_bi('Scalar', '标量'), _bi('Value', '数值'),
                               _bi('Unit', '单位'), _bi('Classification', '分类'),
                               _bi('Source', '来源')], scalar_rows,
                     widths=[28, 20, 14, 30, 54])
    if ai_overlay:
        row = _section(ws, row, _bi('Approved AI assumptions in effect', '已批准的 AI 假设'), 10)
        ai_rows = []
        for (driver, year), number in sorted(overlay_flat.items()):
            label_en, label_zh = DRIVER_LABELS.get(driver, (driver, driver))
            ai_rows.append([_bi(label_en, label_zh), year, number,
                            (payload.get('model_context') or {}).get('ai_info', {}).get('basis_hash') or ''])
        row = _table(ws, row, [_bi('Driver', '驱动因素'), _bi('Year', '年份'),
                               _bi('Approved value', '批准值'), _bi('AI basis hash', 'AI 基础哈希')],
                     ai_rows, widths=[30, 12, 20, 66])
    row = _section(ws, row, _bi('Assumption provenance', '假设来源'), 10)
    provenance = payload.get('assumption_provenance') or {}
    prov_rows = []
    for key, item in provenance.items():
        if not isinstance(item, dict):
            continue
        prov_rows.append([key, item.get('classification'), item.get('source'),
                          _value(item.get('value'))])
    if prov_rows:
        row = _table(ws, row, [_bi('Family', '类别'), _bi('Classification', '分类'),
                               _bi('Source', '来源'), _bi('Value / detail', '数值 / 明细')],
                     prov_rows, widths=[28, 30, 72, 30])
    row = _section(ws, row, _bi('Driver definitions and legal ranges', '驱动因素定义与合法范围'), 10)
    definition_rows = []
    for key in drivers.ALLOWED_DRIVERS:
        definition = definitions.get(key) or drivers.definition(key)
        if not definition:
            continue
        label_en, label_zh = DRIVER_LABELS.get(key, (key, key))
        definition_rows.append([
            _bi(label_en, label_zh), definition.get('formula'),
            definition.get('definition_en', '') + ' / ' + definition.get('definition_zh', ''),
            definition.get('unit'), definition.get('bounds'),
            definition.get('model_bounds'), definition.get('period'),
        ])
    row = _table(ws, row, [_bi('Driver', '驱动因素'), _bi('Formula', '公式'),
                           _bi('Definition', '定义'), _bi('Unit', '单位'),
                           _bi('AI legal range', 'AI 合法范围'),
                           _bi('Editable range', '可编辑范围'),
                           _bi('Period', '期间')],
                 definition_rows, widths=[28, 28, 70, 14, 20, 20, 18])
    return ws


def _sheet_wacc(wb, payload):
    ws = wb.create_sheet('WACC Calculation')
    row = _sheet_title(ws, payload, 'WACC Calculation', 'WACC 计算', 8)
    context = payload.get('model_context') or {}
    basis = payload.get('wacc_calculation') or context.get('wacc_basis') or {}
    if not basis:
        row = _section(ws, row, _bi('No WACC calculation in this payload', '当前结果没有 WACC 计算'), 8)
        return ws
    method = basis.get('mode') or basis.get('method')
    context_rows = [
        [_bi('Method', '方法'), method, '', ''],
        [_bi('Classification', '分类'),
         _bi(str(basis.get('classification') or '—'),
             str(basis.get('classification_zh') or basis.get('classification') or '—')),
         '', ''],
        [_bi('WACC', 'WACC'), basis.get('wacc'), 'decimal', ''],
        [_bi('Terminal growth', '永续增长率'), basis.get('terminal_growth'), 'decimal', ''],
        [_bi('WACC exceeds terminal growth', 'WACC 高于永续增长率'),
         basis.get('wacc_exceeds_terminal_growth'), '', ''],
        [_bi('Example only', '仅教学示例'), basis.get('example_only'), '', ''],
        [_bi('Market data source', '市场数据来源'),
         (basis.get('inputs') or {}).get('market_data_source') or '—', '', ''],
        [_bi('Research PIT', '研究截止日'), context.get('research_pit'), '', ''],
        [_bi('Valuation date', '估值日'), context.get('valuation_date') or
         (payload.get('valuation') or {}).get('valuation_date'), '', ''],
    ]
    row = _section(ws, row, _bi('Calculation status', '计算状态'), 8)
    row = _table(ws, row, [_bi('Item', '项目'), _bi('Value', '数值'),
                           _bi('Unit', '单位'), _bi('Note', '说明')],
                 context_rows, widths=[32, 30, 16, 48])
    if method == 'manual':
        row = _section(ws, row, _bi('Manual WACC inputs', '手动 WACC 输入'), 8)
        manual = basis.get('inputs') or {}
        row = _simple_rows(ws, row, [
            (_bi('Manual WACC', '手动 WACC'), manual.get('manual_wacc')),
            (_bi('Terminal growth', '永续增长率'), manual.get('terminal_growth')),
            (_bi('Source', '来源'), (basis.get('sources') or {}).get('manual_wacc')),
        ])
    else:
        inputs = basis.get('inputs') or {}
        derived = basis.get('derived') or {}
        sources = basis.get('sources') or {}
        dates = basis.get('dates') or {}
        row = _section(ws, row, _bi('CAPM inputs, sources and dates', 'CAPM 输入、来源与日期'), 8)
        input_rows = [
            [_bi('Risk-free rate Rf', '无风险利率 Rf'), inputs.get('risk_free_rate'),
             'decimal', sources.get('risk_free_rate'), dates.get('risk_free_rate')],
            [_bi('Beta', 'Beta'), inputs.get('beta'), 'multiple',
             sources.get('beta'), dates.get('beta')],
            [_bi('Equity risk premium ERP', '股权风险溢价 ERP'),
             inputs.get('equity_risk_premium'), 'decimal',
             sources.get('equity_risk_premium'), dates.get('equity_risk_premium')],
            [_bi('Pre-tax cost of debt Rd', '税前债务成本 Rd'),
             inputs.get('pre_tax_cost_of_debt'), 'decimal',
             sources.get('pre_tax_cost_of_debt'), dates.get('pre_tax_cost_of_debt')],
            [_bi('Effective tax rate T', '有效所得税率 T'), inputs.get('tax_rate'),
             'decimal', sources.get('tax_rate'), dates.get('tax_rate')],
            [_bi('Interest-bearing debt D', '有息债务 D'),
             inputs.get('interest_bearing_debt'), 'CNY_million',
             sources.get('interest_bearing_debt'), dates.get('interest_bearing_debt')],
            [_bi('Shares outstanding', '已发行股数'), inputs.get('shares_outstanding'),
             'shares', sources.get('shares_outstanding'), dates.get('shares_outstanding')],
            [_bi('Share price', '股价'), inputs.get('share_price'),
             'CNY_per_share', sources.get('share_price'), dates.get('share_price')],
            [_bi('Equity market value E', '股权市值 E'), inputs.get('equity_value'),
             'CNY_million', sources.get('equity_value'), dates.get('equity_value')],
            [_bi('Equity weight We', '股权权重 We'), inputs.get('equity_weight'),
             'decimal', (inputs.get('weight_mode') or 'calculated'), dates.get('equity_value')],
            [_bi('Debt weight Wd', '债务权重 Wd'), inputs.get('debt_weight'),
             'decimal', (inputs.get('weight_mode') or 'calculated'), dates.get('equity_value')],
            [_bi('Terminal growth', '永续增长率'), inputs.get('terminal_growth'),
             'decimal', 'ANALYST_INPUT', '—'],
        ]
        row = _table(ws, row, [_bi('Parameter', '参数'), _bi('Value', '数值'),
                               _bi('Unit', '单位'), _bi('Source', '来源'),
                               _bi('Date', '日期')], input_rows,
                     widths=[34, 20, 18, 44, 14])
        row = _section(ws, row, _bi('Derived CAPM result', 'CAPM 计算结果'), 8)
        derived_rows = [
            [_bi('Cost of equity Ke', '股权成本 Ke'), derived.get('cost_of_equity'), 'decimal'],
            [_bi('After-tax cost of debt', '税后债务成本'),
             derived.get('after_tax_cost_of_debt'), 'decimal'],
            [_bi('Equity weight', '股权权重'), derived.get('equity_weight'), 'decimal'],
            [_bi('Debt weight', '债务权重'), derived.get('debt_weight'), 'decimal'],
            [_bi('Equity value', '股权价值'), derived.get('equity_value'), 'CNY_million'],
            [_bi('Debt value', '债务价值'), derived.get('debt_value'), 'CNY_million'],
            [_bi('WACC', 'WACC'), derived.get('wacc'), 'decimal'],
        ]
        row = _table(ws, row, [_bi('Item', '项目'), _bi('Value', '数值'),
                               _bi('Unit', '单位')], derived_rows,
                     widths=[38, 22, 18])
    formulas = basis.get('formula') or {}
    if formulas:
        row = _section(ws, row, _bi('Formula', '公式'), 8)
        row = _simple_rows(ws, row, list(formulas.items()))
    warnings = basis.get('warnings_en') or basis.get('warnings') or []
    warnings_zh = basis.get('warnings_zh') or []
    if warnings or warnings_zh:
        row = _section(ws, row, _bi('Warnings', '警告'), 8)
        rows = [[index + 1, warnings[index] if index < len(warnings) else '',
                 warnings_zh[index] if index < len(warnings_zh) else '']
                for index in range(max(len(warnings), len(warnings_zh)))]
        row = _table(ws, row, [_bi('#', '序号'), _bi('English', '英文原文'),
                               _bi('中文', '中文说明')], rows, widths=[6, 80, 80])
    limitations = basis.get('limitations_en') or basis.get('limitations') or []
    limitations_zh = basis.get('limitations_zh') or []
    if limitations or limitations_zh:
        row = _section(ws, row, _bi('Limitations', '限制'), 8)
        rows = [[index + 1, limitations[index] if index < len(limitations) else '',
                 limitations_zh[index] if index < len(limitations_zh) else '']
                for index in range(max(len(limitations), len(limitations_zh)))]
        row = _table(ws, row, [_bi('#', '序号'), _bi('English', '英文原文'),
                               _bi('中文', '中文说明')], rows, widths=[6, 80, 80])
    units = basis.get('units') or {}
    if units:
        row = _section(ws, row, _bi('Units and conversion', '单位与换算'), 8)
        row = _simple_rows(ws, row, list(units.items()))
    return ws


def _fund_format(unit):
    return {'ratio': '0.00%', 'CNY_thousand': '#,##0', 'shares': '#,##0',
            'thousand_shares': '#,##0', 'days': '0.00', 'multiple': '0.00',
            'CNY_per_share': '0.0000', 'CNY_per_10_shares': '0.00'}.get(unit, 'General')


def _source_brief(sources):
    parts = []
    for item in sources or []:
        page = item.get('page')
        parts.append(f"{item.get('field')}" + (f":p{page}" if page else ''))
    return ', '.join(parts) or '—'


def _sheet_fundamentals(wb, payload, analysis):
    ws = wb.create_sheet('Fundamental Analysis')
    row = _sheet_title(ws, payload, 'Fundamental Analysis', '公司基本面分析', 14)
    if not analysis or analysis.get('status') != 'OK':
        row = _section(ws, row, _bi('Fundamental analysis unavailable: '
                                    + str((analysis or {}).get('reason') or 'unknown'),
                                    '无法生成基本面分析：'
                                    + str((analysis or {}).get('reason') or '未知')), 14)
        return ws
    years = analysis.get('years') or []
    latest = analysis.get('base_year')
    prior = years[years.index(latest) - 1] if latest in years and years.index(latest) > 0 else None
    row = _section(ws, row, _bi('Market parameters and cost of capital', '市场参数与资本成本'), 14)
    market = analysis.get('market_inputs') or {}
    wacc = analysis.get('wacc') or {}
    row = _simple_rows(ws, row, [
        (_bi('Share price (CNY/share)', '股价（元/股）'), market.get('share_price')),
        (_bi('Share price date', '股价日期'), market.get('share_price_date')),
        (_bi('Shares outstanding', '股数'), market.get('shares_outstanding')),
        (_bi('Market capitalisation (CNY thousand)', '股权市值（人民币千元）'), market.get('market_cap')),
        (_bi('Market enterprise value (CNY thousand)', '市场企业价值（人民币千元）'), market.get('enterprise_value')),
        (_bi('Share price source', '股价来源'), market.get('share_price_source')),
        (_bi('Shares source', '股数来源'), market.get('shares_source')),
        (_bi('WACC', 'WACC'), wacc.get('value')),
        (_bi('WACC method', 'WACC 方法'), wacc.get('method')),
        (_bi('WACC classification', 'WACC 分类'), wacc.get('classification')),
        (_bi('WACC status', 'WACC 状态'), wacc.get('status')),
        (_bi('Context hash', '上下文哈希'), analysis.get('context_hash') or '—'),
    ])
    for category in analysis.get('categories') or []:
        keys = category.get('metrics') or []
        if not keys:
            continue
        row = _section(ws, row, _bi(category.get('label_en'), category.get('label_zh')), 14)
        by_key = {metric['key']: metric for metric in analysis.get('metrics') or []}
        table_rows = []
        formats = []
        for key in keys:
            metric = by_key.get(key)
            if not metric:
                continue
            values = metric.get('values') or {}
            latest_yoy = fundamental_module.value_for(metric.get('yoy') or {}, latest)
            table_rows.append([
                metric.get('label_en'), metric.get('formula'), metric.get('unit'),
                *[fundamental_module.value_for(values, year) for year in years], latest_yoy,
                metric.get('status'), _source_brief(metric.get('sources')),
                metric.get('definition_en'), metric.get('definition_zh'),
            ])
            formats.append(_fund_format(metric.get('unit')))
        row = _table(ws, row, [
            _bi('Metric', '指标'), _bi('Formula', '公式'), _bi('Unit', '单位'),
            *[_bi(f'FY {year}', f'{year} 年') for year in years],
            _bi('Latest YoY', '最新同比变化'), _bi('Status', '状态'),
            _bi('Latest source', '最新来源'), _bi('Definition (EN)', '定义（英文）'),
            _bi('Definition (ZH)', '定义（中文）')],
            table_rows, widths=[30, 42, 16, *([16] * len(years)), 18, 14, 34, 60, 60],
            row_formats=formats)
    row = _section(ws, row, _bi('Reviewed statement inputs', '审核后的报表输入'), 14)
    input_rows = []
    input_formats = []
    for item in analysis.get('statement_inputs') or []:
        values = item.get('values') or {}
        input_rows.append([
            item.get('label_en'), item.get('label_zh'), item.get('unit'),
            *[fundamental_module.value_for(values, year) for year in years],
            fundamental_module.value_for(item.get('input_status') or {}, latest),
            _source_brief(item.get('sources')),
        ])
        input_formats.append(_fund_format(item.get('unit')))
    row = _table(ws, row, [
        _bi('Input', '输入'), _bi('中文', '中文'), _bi('Unit', '单位'),
        *[_bi(f'FY {year}', f'{year} 年') for year in years],
        _bi('Latest status', '最新状态'), _bi('Source', '来源')],
        input_rows, widths=[36, 36, 18, *([16] * len(years)), 24, 40],
        row_formats=input_formats)
    row = _section(ws, row, _bi('Notes', '说明'), 14)
    for index, note in enumerate(analysis.get('notes') or []):
        zh = (analysis.get('notes_zh') or [])[index] if index < len(analysis.get('notes_zh') or []) else ''
        row = _simple_rows(ws, row, [(_bi('Note', '说明'), note), (_bi('中文', '中文'), zh)])
    return ws


def _sheet_income(wb, payload, scenario):
    ws = wb.create_sheet('Income Statement')
    row = _sheet_title(ws, payload, 'Income Statement', '利润表', 8)
    row = _section(ws, row, _bi('Historical and forecast income statement', '历史与预测利润表'), 8)
    _write_statement(ws, payload, row, INCOME_ITEMS, _income_historical, _income_forecast, scenario)
    return ws


def _sheet_balance(wb, payload, scenario):
    ws = wb.create_sheet('Balance Sheet')
    row = _sheet_title(ws, payload, 'Balance Sheet', '资产负债表', 8)
    row = _section(ws, row, _bi('Historical and forecast balance sheet', '历史与预测资产负债表'), 8)
    _write_statement(ws, payload, row, BALANCE_ITEMS, _balance_historical, _balance_forecast, scenario)
    return ws


def _sheet_cash(wb, payload, scenario):
    ws = wb.create_sheet('Cash Flow Statement')
    row = _sheet_title(ws, payload, 'Cash Flow Statement', '现金流量表', 8)
    row = _section(ws, row, _bi('Historical and forecast cash flow statement', '历史与预测现金流量表'), 8)
    _write_statement(ws, payload, row, CASH_ITEMS, _cash_historical, _cash_forecast, scenario)
    return ws


def _sheet_dcf(wb, payload):
    ws = wb.create_sheet('FCFF & DCF')
    row = _sheet_title(ws, payload, 'FCFF & DCF', 'FCFF 与 DCF 估值', 10)
    valuation = payload.get('valuation') or {}
    if valuation.get('error'):
        row = _section(ws, row, _bi('DCF error: ' + str(valuation.get('error')),
                                   'DCF 错误：' + str(valuation.get('error'))), 10)
        return ws
    forecast = valuation.get('forecast') or []
    row = _section(ws, row, _bi('FCFF build and explicit-period discounting',
                                'FCFF 构建与显式期折现'), 10)
    rows = []
    for item in forecast:
        rows.append([
            item.get('year'), item.get('ebit'), item.get('tax_rate'), item.get('nopat'),
            item.get('da'), item.get('capex'), item.get('delta_nwc'), item.get('fcff'),
            item.get('discount_factor'), item.get('pv_fcff'),
        ])
    row = _table(ws, row, [
        _bi('Year', '年份'), _bi('EBIT (core)', '核心 EBIT'), _bi('Tax rate', '税率'),
        _bi('NOPAT', 'NOPAT'), _bi('D&A', 'D&A'), _bi('CapEx', '资本开支'),
        _bi('ΔNWC', '营运资本变动'), _bi('FCFF', 'FCFF'),
        _bi('Discount factor', '折现因子'), _bi('PV FCFF', 'FCFF 现值')],
        rows, widths=[8, 16, 10, 16, 14, 14, 16, 16, 14, 16],
        col_formats={1: '0', 2: '#,##0', 3: '0.0000', 4: '#,##0', 5: '#,##0',
                     6: '#,##0', 7: '#,##0', 8: '#,##0', 9: '0.000000',
                     10: '#,##0'})
    summary = [
        [_bi('WACC', 'WACC'), valuation.get('wacc'), 'ratio'],
        [_bi('Terminal growth', '永续增长率'), valuation.get('terminal_growth'), 'ratio'],
        [_bi('Valuation date', '估值日'), valuation.get('valuation_date'), 'date'],
        [_bi('Base year', '基准年'), valuation.get('base_year'), 'year'],
        [_bi('Forecast start year', '预测起始年'), valuation.get('forecast_start_year'), 'year'],
        [_bi('Terminal base year', '终值基准年'), valuation.get('terminal_base_year'), 'year'],
        [_bi('Sum of PV FCFF', '显式期现值合计'), valuation.get('sum_pv_fcff'), 'CNY_thousand'],
        [_bi('Terminal value', '终值'), valuation.get('terminal_value'), 'CNY_thousand'],
        [_bi('PV of terminal value', '终值现值'), valuation.get('pv_terminal_value'), 'CNY_thousand'],
        [_bi('Terminal value share', '终值占企业价值比例'), valuation.get('terminal_value_share'), 'ratio'],
        [_bi('Enterprise value', '企业价值'), valuation.get('enterprise_value'), 'CNY_thousand'],
        [_bi('Monetary funds', '货币资金'), valuation.get('monetary_funds'), 'CNY_thousand'],
        [_bi('Available cash', '可用现金'), valuation.get('available_cash'), 'CNY_thousand'],
        [_bi('Net debt', '净债务'), valuation.get('net_debt'), 'CNY_thousand'],
        [_bi('NCI', '少数股东权益'), valuation.get('nci'), 'CNY_thousand'],
        [_bi('NCI deducted', '已扣除少数股东权益'), valuation.get('nci_deducted'), 'bool'],
        [_bi('Non-operating financial assets', '非经营性金融资产'),
         valuation.get('non_operating_financial_assets'), 'CNY_thousand'],
        [_bi('Equity value', '股权价值'), valuation.get('equity_value'), 'CNY_thousand'],
        [_bi('Shares outstanding', '已发行股数'), valuation.get('shares_outstanding'), 'shares'],
        [_bi('Value per share (CNY)', '每股价值（元）'), valuation.get('value_per_share_cny'), 'CNY_per_share'],
    ]
    row = _section(ws, row, _bi('Valuation summary', '估值摘要'), 10)
    formats = []
    for item in summary:
        unit = item[2]
        formats.append('#,##0' if unit in ('CNY_thousand', 'shares') else
                       '0.0000' if unit in ('ratio', 'CNY_per_share') else None)
    row = _table(ws, row, [_bi('Item', '项目'), _bi('Value', '数值'),
                           _bi('Unit', '单位')], summary,
                 widths=[36, 24, 18], row_formats=formats)
    bridge = payload.get('equity_bridge') or []
    if bridge:
        row = _section(ws, row, _bi('Equity bridge', '股权价值桥接'), 10)
        bridge_rows = [[item.get('item'), item.get('value'), item.get('treatment'),
                        item.get('source'), item.get('assumption_status'),
                        item.get('accounting_basis'), item.get('reporting_date')]
                       for item in bridge]
        row = _table(ws, row, [
            _bi('Item', '项目'), _bi('Value', '数值'), _bi('Treatment', '处理'),
            _bi('Source', '来源'), _bi('Assumption status', '假设状态'),
            _bi('Accounting basis', '会计口径'), _bi('Reporting date', '报告日')],
            bridge_rows, widths=[28, 18, 14, 52, 32, 18, 14])
    row = _section(ws, row, _bi('DCF notes', 'DCF 说明'), 10)
    row = _simple_rows(ws, row, [(_bi('Note', '说明'), valuation.get('note') or '—')])
    return ws


def _sheet_scenarios(wb, payload):
    ws = wb.create_sheet('Scenario Analysis')
    row = _sheet_title(ws, payload, 'Scenario Analysis', '情景分析', 10)
    row = _section(ws, row, _bi('Scenario valuation summary', '情景估值摘要'), 10)
    rows = []
    deltas = model.SCENARIOS
    for name in ('base', 'bull', 'bear'):
        valuation = (payload.get('scenario_valuations') or {}).get(name) or {}
        scenario = (payload.get('scenarios') or {}).get(name) or {}
        years = scenario.get('years') or []
        final = years[-1] if years else {}
        rows.append([
            _bi(name.title(), {'base': '基准', 'bull': '乐观', 'bear': '悲观'}[name]),
            valuation.get('enterprise_value'), valuation.get('equity_value'),
            valuation.get('value_per_share_cny'), valuation.get('terminal_value_share'),
            valuation.get('wacc'), valuation.get('terminal_growth'),
            (final.get('income_statement') or {}).get('revenue'),
            (final.get('income_statement') or {}).get('net_profit'),
            (final.get('cash_flow') or {}).get('cfo'),
        ])
    row = _table(ws, row, [
        _bi('Scenario', '情景'), _bi('Enterprise value', '企业价值'),
        _bi('Equity value', '股权价值'), _bi('DCF per share', '每股 DCF'),
        _bi('Terminal share', '终值占比'), _bi('WACC', 'WACC'),
        _bi('Terminal growth', '永续增长率'), _bi('Final-year revenue', '末年收入'),
        _bi('Final-year net profit', '末年净利润'), _bi('Final-year CFO', '末年 CFO')],
        rows, widths=[16, 18, 18, 16, 16, 12, 14, 18, 18, 18],
        col_formats={2: '#,##0', 3: '#,##0', 4: '0.0000', 5: '0.0000', 6: '0.0000',
                     7: '0.0000', 8: '#,##0', 9: '#,##0', 10: '#,##0'})
    row = _section(ws, row, _bi('Scenario driver deltas', '情景驱动因素变动'), 10)
    delta_rows = []
    for name in ('base', 'bull', 'bear'):
        delta = deltas.get(name) or {}
        delta_rows.append([
            _bi(name.title(), {'base': '基准', 'bull': '乐观', 'bear': '悲观'}[name]),
            delta.get('revenue_growth_delta'), delta.get('gross_margin_delta'),
            delta.get('opex_ratio_delta'), delta.get('capex_ratio_delta'),
        ])
    row = _table(ws, row, [
        _bi('Scenario', '情景'), _bi('Revenue growth Δ', '收入增长 Δ'),
        _bi('Gross margin Δ', '毛利率 Δ'), _bi('Opex ratio Δ', '期间费用率 Δ'),
        _bi('CapEx ratio Δ', '资本开支率 Δ')], delta_rows,
        widths=[16, 18, 18, 18, 18],
        col_formats={2: '0.0000', 3: '0.0000', 4: '0.0000', 5: '0.0000'})
    row = _section(ws, row, _bi('Scenario note', '情景说明'), 10)
    row = _simple_rows(ws, row, [(_bi('Note', '说明'),
        _bi('All scenarios use the same historical data, PIT, WACC and terminal growth; only the stated driver deltas differ.',
            '所有情景使用相同的历史数据、PIT、WACC 和永续增长率，仅声明的驱动因素变动不同。'))])
    return ws


def _sheet_sensitivity(wb, payload):
    from openpyxl.comments import Comment
    from openpyxl.styles import Font, PatternFill

    ws = wb.create_sheet('Sensitivity Analysis')
    row = _sheet_title(ws, payload, 'Sensitivity Analysis', '敏感性分析', 10)
    sensitivity = payload.get('sensitivity') or {}
    axes = sensitivity.get('wacc_axis') or []
    growths = sensitivity.get('growth_axis') or []
    grid = sensitivity.get('grid') or []
    current = sensitivity.get('current') or {}
    if not axes or not growths or not grid:
        row = _section(ws, row, _bi('No sensitivity grid available', '没有敏感性网格'), 10)
        return ws
    row = _section(ws, row, _bi(
        'Values are DCF per share in CNY. N/A marks an invalid or unavailable combination. The current effective WACC/terminal-growth cell is highlighted.',
        '数值为每股 DCF（人民币元）。N/A 表示无效或不可用的组合。当前实际生效的 WACC/永续增长率单元格高亮显示。'), 10)
    header_row = row
    ws.cell(row=header_row, column=1, value=_bi('WACC \\ g', 'WACC \\ 永续增长率'))
    for column, growth in enumerate(growths, 2):
        cell = ws.cell(row=header_row, column=column, value=float(growth))
        cell.number_format = '0.00%'
    highlight_fill = PatternFill('solid', fgColor='FFF2CC')
    for index, wacc in enumerate(axes, 1):
        current_row = header_row + index
        cell = ws.cell(row=current_row, column=1, value=float(wacc))
        cell.number_format = '0.00%'
        for column, growth in enumerate(growths, 2):
            item = grid[index - 1][column - 2] if index - 1 < len(grid) and column - 2 < len(grid[index - 1]) else {}
            value = item.get('value_per_share_cny')
            cell = ws.cell(row=current_row, column=column,
                           value=value if value is not None else 'N/A')
            if value is not None:
                cell.number_format = '0.00'
            if item.get('error'):
                cell.comment = Comment(str(item.get('error')), 'AlphaResearch')
            if current.get('wacc_index') == index - 1 and current.get('growth_index') == column - 2:
                cell.fill = highlight_fill
                cell.font = Font(bold=True)
    from openpyxl.utils import get_column_letter
    ws.column_dimensions['A'].width = 20
    for column in range(2, len(growths) + 2):
        ws.column_dimensions[get_column_letter(column)].width = 14
    row = header_row + len(axes) + 2
    row = _section(ws, row, _bi('Current effective cell', '当前实际生效单元格'), 10)
    row = _simple_rows(ws, row, [
        (_bi('Current WACC', '当前 WACC'), current.get('wacc')),
        (_bi('Current terminal growth', '当前永续增长率'), current.get('terminal_growth')),
        (_bi('Current DCF per share', '当前每股 DCF'), current.get('value_per_share_cny')),
        (_bi('Grid WACC index', '网格 WACC 索引'), current.get('wacc_index')),
        (_bi('Grid growth index', '网格永续增长率索引'), current.get('growth_index')),
        (_bi('Current error', '当前错误'), current.get('error') or '—'),
    ])
    return ws


def _status_label(code):
    return _bi(str(code or '—'), STATUS_ZH.get(code, str(code or '—')))


def _verdict_label(code):
    return _bi(str(code or '—'), VERDICT_ZH.get(code, str(code or '—')))


def _evidence_ids(row):
    values = row.get('evidence_ids_list')
    if not isinstance(values, list):
        raw = row.get('evidence_ids')
        if isinstance(raw, list):
            values = raw
        else:
            try:
                values = json.loads(raw) if isinstance(raw, str) and raw else []
            except Exception:
                values = []
    return ', '.join(str(item) for item in values or [])


def _reason_text(row):
    reasons = row.get('validation_reasons') or row.get('current_validation_reasons') or []
    issues = row.get('semantic_issues') or row.get('current_semantic_issues') or []
    parts = [str(item) for item in reasons]
    for issue in issues:
        if isinstance(issue, dict):
            parts.append(str(issue.get('code') or issue.get('message') or issue))
        else:
            parts.append(str(issue))
    return '; '.join(dict.fromkeys(parts)) or '—'


def _sheet_traditional_ai(wb, payload, comparison):
    ws = wb.create_sheet('Traditional vs AI')
    row = _sheet_title(ws, payload, 'Traditional vs AI-Assisted', '传统模型与 AI 辅助模型对比', 10)
    if not comparison:
        row = _section(ws, row, _bi('Comparison payload unavailable', '没有对比数据'), 10)
        return ws
    status = comparison.get('status')
    row = _section(ws, row, _bi('Comparison status', '对比状态'), 10)
    row = _simple_rows(ws, row, [
        (_bi('Status', '状态'), _status_label(status)),
        (_bi('Reason', '原因'), comparison.get('reason') or '—'),
        (_bi('Traditional model version', '传统模型版本'), comparison.get('traditional_model_version')),
        (_bi('AI-assisted model version', 'AI 辅助模型版本'), comparison.get('ai_model_version')),
        (_bi('Note', '说明'), _bi(
            'This sheet compares the formal Traditional model and the approved AI-assisted model. A page What-if is not part of this comparison.',
            '本表比较正式传统模型与已批准的 AI 辅助模型；页面 What-if 不参与该比较。')),
    ])
    inner = comparison.get('comparison') or {}
    if status == 'OK' and inner.get('status') == 'OK':
        row = _section(ws, row, _bi('Forecast comparison by year', '分年度预测对比'), 10)
        rows = []
        for item in inner.get('rows') or []:
            rows.append([
                _bi(item.get('label'), item.get('label')),
                item.get('year'), item.get('traditional'), item.get('ai_assisted'),
                item.get('difference'), item.get('difference_pct'),
                item.get('difference_pp'), item.get('unit'),
            ])
        row = _table(ws, row, [
            _bi('Metric', '指标'), _bi('Year', '年份'), _bi('Traditional', '传统模型'),
            _bi('AI-Assisted', 'AI 辅助模型'), _bi('Difference', '差异'),
            _bi('Difference %', '差异百分比'), _bi('Difference pp', '百分点差异'),
            _bi('Unit', '单位')], rows,
            widths=[28, 8, 20, 20, 20, 16, 16, 18])
        dcf = inner.get('dcf_per_share') or {}
        row = _section(ws, row, _bi('DCF per share', '每股 DCF'), 10)
        row = _simple_rows(ws, row, [
            (_bi('Traditional', '传统模型'), dcf.get('traditional')),
            (_bi('AI-Assisted', 'AI 辅助模型'), dcf.get('ai_assisted')),
            (_bi('Difference', '差异'), dcf.get('difference')),
            (_bi('Difference %', '差异百分比'), dcf.get('difference_pct')),
        ])
        basis = inner.get('basis') or {}
        row = _section(ws, row, _bi('Fairness checks', '公平性检查'), 10)
        row = _simple_rows(ws, row, [
            (_bi('Same company', '同一公司'), basis.get('same_company')),
            (_bi('Same PIT', '同一 PIT'), basis.get('same_pit')),
            (_bi('Same forecast window', '同一预测期间'), basis.get('same_forecast_window')),
            (_bi('Same historical inputs', '同一历史输入'), basis.get('same_historical_inputs')),
            (_bi('Base assumptions equal except approved AI',
                 '除已批准 AI 假设外基础假设一致'),
             basis.get('base_assumptions_equal_except_approved_ai')),
            (_bi('WACC equal', 'WACC 一致'), basis.get('wacc_equal')),
            (_bi('Terminal growth equal', '永续增长率一致'), basis.get('terminal_growth_equal')),
            (_bi('Review session', '审核会话'), basis.get('review_session_id')),
            (_bi('Data version', '数据版本'), basis.get('data_version')),
            (_bi('Snapshot manifest hash', '快照清单哈希'), basis.get('snapshot_manifest_hash')),
        ])
    else:
        row = _section(ws, row, _bi('Comparison is not available', '对比不可用'), 10)
        row = _simple_rows(ws, row, [(_bi('Reason', '原因'), comparison.get('reason') or '—')])
    approved = comparison.get('approved_proposals') or []
    if approved:
        row = _section(ws, row, _bi('Approved AI assumptions', '已批准 AI 假设'), 10)
        rows = []
        for item in approved:
            definition = item.get('driver_definition') or {}
            rows.append([
                item.get('driver'), item.get('year'), item.get('traditional'),
                item.get('proposed'), _status_label(item.get('approval_status')),
                _status_label(item.get('validation_status')), item.get('confidence'),
                _evidence_ids(item), item.get('run_id'), item.get('model_version'),
                definition.get('formula') or '',
            ])
        row = _table(ws, row, [
            _bi('Driver', '驱动因素'), _bi('Year', '年份'), _bi('Traditional', '传统值'),
            _bi('Proposed', '建议值'), _bi('Approval', '审批'), _bi('Validation', '验证'),
            _bi('Confidence', '置信度'), _bi('Evidence', '证据'), _bi('Run', '运行'),
            _bi('Model version', '模型版本'), _bi('Driver formula', '驱动公式')],
            rows, widths=[22, 8, 16, 16, 20, 18, 12, 44, 18, 18, 26])
    return ws


def _sheet_actual(wb, payload, actual):
    ws = wb.create_sheet('Forecast vs Actual')
    row = _sheet_title(ws, payload, 'Forecast vs Actual', '预测与实际对比', 12)
    if not actual:
        row = _section(ws, row, _bi('Forecast-vs-actual payload unavailable',
                                   '没有预测与实际对比数据'), 12)
        return ws
    status = actual.get('status')
    row = _section(ws, row, _bi('Evaluation status', '评价状态'), 12)
    row = _simple_rows(ws, row, [
        (_bi('Status', '状态'), _status_label(status)),
        (_bi('Reason', '原因'), actual.get('reason') or '—'),
        (_bi('Target year', '目标年度'), actual.get('target_year')),
        (_bi('Snapshot', '冻结快照'), (actual.get('snapshot') or {}).get('snapshot_hash')),
        (_bi('Model version', '模型版本'), (actual.get('snapshot') or {}).get('model_version')),
        (_bi('Research PIT', '研究截止日'), (actual.get('snapshot') or {}).get('research_pit')),
        (_bi('Leakage check', '数据泄漏检查'), (actual.get('leakage') or {}).get('result')),
        (_bi('Evaluation note', '评价说明'), _bi(actual.get('note') or '—',
            ACTUAL_NOTE_ZH.get(actual.get('note'), '') or '—')),
    ])
    rows = actual.get('rows') or []
    if rows:
        row = _section(ws, row, _bi('Traditional / AI-Assisted / Actual', '传统 / AI 辅助 / 实际'), 12)
        table_rows = []
        for item in rows:
            table_rows.append([
                _bi(item.get('label'), item.get('label')), item.get('year'),
                item.get('traditional'), item.get('ai_assisted'), item.get('actual'),
                item.get('traditional_absolute_error'), item.get('traditional_ape'),
                item.get('ai_absolute_error'), item.get('ai_ape'),
                item.get('ai_improvement_absolute'), item.get('ai_improvement_ape'),
                _verdict_label(item.get('ai_verdict')), item.get('error_unit'),
            ])
        row = _table(ws, row, [
            _bi('Metric', '指标'), _bi('Year', '年份'), _bi('Traditional', '传统'),
            _bi('AI-Assisted', 'AI 辅助'), _bi('Actual', '实际'),
            _bi('Traditional abs error', '传统绝对误差'), _bi('Traditional APE', '传统 APE'),
            _bi('AI abs error', 'AI 绝对误差'), _bi('AI APE', 'AI APE'),
            _bi('AI improvement (abs)', 'AI 改善（绝对）'),
            _bi('AI improvement (APE)', 'AI 改善（APE）'),
            _bi('Verdict', '结论'), _bi('Error unit', '误差单位')],
            table_rows, widths=[26, 8, 16, 16, 16, 18, 14, 16, 12, 18, 16, 18, 20])
    dcf = actual.get('dcf_per_share') or {}
    if dcf:
        row = _section(ws, row, _bi('DCF per share (no actual market price used)',
                                   '每股 DCF（不使用实际股价作为内在价值答案）'), 12)
        row = _simple_rows(ws, row, [
            (_bi('Traditional', '传统模型'), dcf.get('traditional')),
            (_bi('AI-Assisted', 'AI 辅助模型'), dcf.get('ai_assisted')),
            (_bi('Frozen snapshot DCF', '冻结快照 DCF'), dcf.get('frozen_snapshot_dcf')),
            (_bi('Difference', '差异'), dcf.get('difference')),
            (_bi('Note', '说明'), _bi(dcf.get('note') or '—',
                ACTUAL_NOTE_ZH.get(dcf.get('note'), '') or '—')),
        ])
    if actual.get('reason'):
        row = _section(ws, row, _bi('Evaluation reason', '评价原因'), 12)
        row = _simple_rows(ws, row, [(_bi('Reason', '原因'), actual.get('reason'))])
    return ws


def _usage_rows(usage):
    rows = []
    for item in usage or []:
        rows.append([
            item.get('run_id'), item.get('provider_model'), item.get('model_version'),
            item.get('prompt_tokens'), item.get('completion_tokens'),
            item.get('total_tokens'), item.get('usage_status'), item.get('requests'),
            item.get('created_at'),
        ])
    return rows


def _sheet_ai_evidence(wb, payload, ai_bundle):
    ws = wb.create_sheet('AI Evidence & Approval')
    row = _sheet_title(ws, payload, 'AI Evidence & Approval', 'AI 证据与审批', 12)
    bundle = ai_bundle or {}
    comparison = bundle.get('comparison') or {}
    replay = bundle.get('replay') or {}
    usage = bundle.get('usage') or []
    row = _section(ws, row, _bi('Current AI scope', '当前 AI 范围'), 12)
    row = _simple_rows(ws, row, [
        (_bi('Status', '状态'), _status_label(comparison.get('status'))),
        (_bi('Reason', '原因'), comparison.get('reason') or '—'),
        (_bi('Execution', '执行方式'), comparison.get('execution_mode') or '—'),
        (_bi('Review session', '审核会话'), comparison.get('review_session_id') or '—'),
        (_bi('Data version', '数据版本'), comparison.get('data_version') or '—'),
        (_bi('Basis hash', '基础哈希'), comparison.get('basis_hash') or '—'),
        (_bi('Replay session', '回放会话'), comparison.get('replay_session_id') or '—'),
    ])
    proposals = comparison.get('proposals') or []
    if proposals:
        row = _section(ws, row, _bi('Scope proposals', '范围内 AI 建议'), 12)
        rows = []
        for item in proposals:
            rows.append([
                item.get('driver'), item.get('year'), item.get('traditional'),
                item.get('proposed'), _status_label(item.get('validation_status')),
                _status_label(item.get('approval_status')), item.get('confidence'),
                _evidence_ids(item), item.get('rationale'),
                item.get('record_origin') or item.get('source'), item.get('run_id'),
                item.get('model_version'), _reason_text(item),
            ])
        row = _table(ws, row, [
            _bi('Driver', '驱动因素'), _bi('Year', '年份'), _bi('Traditional', '传统值'),
            _bi('Proposed', '建议值'), _bi('Validation', '验证'), _bi('Approval', '审批'),
            _bi('Confidence', '置信度'), _bi('Evidence', '证据'), _bi('Rationale', '理由'),
            _bi('Origin', '来源'), _bi('Run', '运行'), _bi('Model version', '模型版本'),
            _bi('Reasons / semantic issues', '原因 / 语义问题')],
            rows, widths=[22, 8, 16, 16, 20, 18, 12, 44, 60, 20, 18, 18, 40])
    approved = comparison.get('approved_proposals') or []
    if approved:
        row = _section(ws, row, _bi('Approved + verified proposals', '已批准且验证的 AI 建议'), 12)
        rows = []
        for item in approved:
            rows.append([
                item.get('driver'), item.get('year'), item.get('proposed'),
                item.get('approval_status'), item.get('validation_status'),
                _evidence_ids(item), item.get('run_id'), item.get('model_version'),
                _reason_text(item),
            ])
        row = _table(ws, row, [
            _bi('Driver', '驱动因素'), _bi('Year', '年份'), _bi('Proposed', '建议值'),
            _bi('Approval', '审批'), _bi('Validation', '验证'), _bi('Evidence', '证据'),
            _bi('Run', '运行'), _bi('Model version', '模型版本'),
            _bi('Reasons / semantic issues', '原因 / 语义问题')],
            rows, widths=[22, 8, 16, 18, 18, 44, 18, 18, 40])
    archive = replay.get('proposals') or []
    if archive:
        row = _section(ws, row, _bi(
            'Read-only historical archive and current revalidation',
            '只读历史归档与当前重新验证'), 12)
        rows = []
        for item in archive:
            rows.append([
                item.get('driver'), item.get('year'), item.get('proposed'),
                _status_label(item.get('archived_approval_status')),
                _status_label(item.get('archived_validation_status')),
                _status_label(item.get('current_validation_status')),
                _reason_text(item), item.get('evidence_ids_list'),
                item.get('run_id'), item.get('model_version'),
                item.get('rationale'),
            ])
        row = _table(ws, row, [
            _bi('Driver', '驱动因素'), _bi('Year', '年份'), _bi('Proposed', '建议值'),
            _bi('Archived approval', '原归档审批'),
            _bi('Archived validation', '原归档验证'),
            _bi('Current revalidation', '当前重新验证'),
            _bi('Reasons / semantic issues', '原因 / 语义问题'),
            _bi('Evidence', '证据'), _bi('Run', '运行'),
            _bi('Model version', '模型版本'), _bi('Rationale', '理由')],
            rows, widths=[22, 8, 16, 18, 18, 20, 40, 44, 18, 18, 60])
        meta = replay.get('evidence_validation') or {}
        row = _section(ws, row, _bi('Archive metadata', '归档元数据'), 12)
        row = _simple_rows(ws, row, [
            (_bi('Source path', '归档路径'), replay.get('source_path')),
            (_bi('Source SHA-256', '归档 SHA-256'), replay.get('source_sha256')),
            (_bi('Source run IDs', '原始运行 ID'), replay.get('source_run_ids')),
            (_bi('Model versions', '模型版本'), replay.get('model_versions')),
            (_bi('Archive complete', '归档完整'), replay.get('archive_complete')),
            (_bi('Limitations', '归档限制'), replay.get('limitation_codes')),
            (_bi('Evidence check', '证据核验'), meta),
            (_bi('Note', '说明'), replay.get('note')),
        ])
    if usage:
        row = _section(ws, row, _bi('Provider usage records', 'Provider 用量记录'), 12)
        row = _table(ws, row, [
            _bi('Run', '运行'), _bi('Provider model', 'Provider 模型'),
            _bi('AI model version', 'AI 模型版本'), _bi('Prompt tokens', '输入 Token'),
            _bi('Completion tokens', '输出 Token'), _bi('Total tokens', '总 Token'),
            _bi('Usage status', '用量状态'), _bi('Requests', '请求次数'),
            _bi('Created at', '记录时间')],
            _usage_rows(usage), widths=[20, 20, 18, 14, 14, 14, 16, 10, 26])
    if not proposals and not approved and not archive and not usage:
        row = _section(ws, row, _bi(
            'No AI proposals were generated in this scope. No AI-assisted figure is fabricated.',
            '当前范围没有生成 AI 建议；系统不会编造 AI 辅助结果。'), 12)
    return ws


def _sheet_validation(wb, payload, actual):
    ws = wb.create_sheet('Validation & Limitations')
    row = _sheet_title(ws, payload, 'Validation & Limitations', '验证与限制', 10)
    checks = payload.get('checks') or {}
    validation = payload.get('model_validation') or {}
    row = _section(ws, row, _bi('Residual and model checks', '残差与模型检查'), 10)
    rows = [
        [_bi('Balance sheet balances', '资产负债表平衡'), checks.get('balance_sheet_balances'),
         checks.get('max_balance_residual')],
        [_bi('Cash flow ties', '现金流勾稽'), checks.get('cash_flow_ties'),
         checks.get('max_cash_flow_residual')],
        [_bi('CFO reconciles from detail', '经营现金流明细勾稽'),
         checks.get('cfo_reconciles_from_detail'), ''],
        [_bi('Drivers within bounds', '驱动因素在合理范围'),
         checks.get('drivers_within_bounds'), ''],
        [_bi('Cash-basis gap held constant', '货币资金差额保持不变'),
         validation.get('cash_basis_gap_constant'), ''],
        [_bi('Unclassified liabilities held constant', '未分类负债保持不变'),
         validation.get('unclassified_liabilities_held_constant'), ''],
        [_bi('Operating other-liability ratio stable', '其他经营负债率稳定'),
         validation.get('operating_other_liab_ratio_stable'), ''],
        [_bi('Equity bridge reconciles', '股权桥接勾稽'),
         validation.get('equity_bridge_reconciles'), ''],
        [_bi('NCI deducted', '已扣除少数股东权益'), validation.get('nci_deducted'),
         validation.get('nci_value')],
        [_bi('Tax rate defaulted', '税率使用默认值'), validation.get('tax_rate_defaulted'), ''],
        [_bi('Terminal value share high', '终值占比高'),
         validation.get('terminal_value_share_high'),
         validation.get('terminal_value_share')],
    ]
    row = _table(ws, row, [_bi('Check', '检查'), _bi('Result', '结果'),
                           _bi('Detail', '明细')], rows,
                 widths=[40, 16, 24])
    detailed = validation.get('validation_checks') or []
    if detailed:
        row = _section(ws, row, _bi('Detailed validation checks', '详细验证检查'), 10)
        detail_rows = [[item.get('id'), _status_label(item.get('status')),
                        item.get('base_value'), item.get('forecast_values'),
                        item.get('tolerance'), item.get('reason')] for item in detailed]
        row = _table(ws, row, [
            _bi('Check', '检查'), _bi('Status', '状态'), _bi('Base', '基准值'),
            _bi('Forecast values', '预测值'), _bi('Tolerance', '容差'),
            _bi('Reason', '原因')], detail_rows,
            widths=[36, 18, 18, 30, 14, 60])
    flags = payload.get('quality_flags') or []
    if flags:
        row = _section(ws, row, _bi('Quality flags', '质量标记'), 10)
        flag_rows = [[item.get('code'), item.get('severity'), item.get('message'),
                      FLAG_ZH.get(item.get('code'), '')] for item in flags]
        row = _table(ws, row, [_bi('Code', '代码'), _bi('Severity', '严重程度'),
                               _bi('Message', '信息'), _bi('中文说明', '中文说明')],
                     flag_rows, widths=[32, 16, 80, 40])
    missing = (payload.get('coverage') or {}).get('missing_anywhere') or []
    if missing:
        row = _section(ws, row, _bi('Missing extracted fields', '缺失的提取字段'), 10)
        row = _simple_rows(ws, row, [(_bi('Missing fields', '缺失字段'), ', '.join(missing))])
    limitations = payload.get('limitations') or []
    row = _section(ws, row, _bi('Model limitations', '模型限制'), 10)
    limitation_rows = []
    for index, item in enumerate(limitations):
        zh = LIMITATION_ZH[index] if index < len(LIMITATION_ZH) else ''
        limitation_rows.append([index + 1, item, zh])
    row = _table(ws, row, [_bi('#', '序号'), _bi('English source', '英文原文'),
                           _bi('中文说明', '中文说明')], limitation_rows,
                 widths=[6, 92, 76])
    context = payload.get('model_context') or {}
    row = _section(ws, row, _bi('Validation scope and not-run items', '验证范围与未执行项目'), 10)
    row = _simple_rows(ws, row, [
        (_bi('Data basis', '数据基础'), _basis_label(payload)),
        (_bi('Model source', '模型来源'), _source_label(payload)),
        (_bi('Formal / reviewed / preview', '正式 / 审核 / 预览'),
         f"{context.get('formal')} / {context.get('reviewed')} / {context.get('preview')}"),
        (_bi('What-if', 'What-if 情景'), context.get('what_if')),
        (_bi('Actual comparison status', '实际对比状态'),
         (actual or {}).get('status') or '—'),
        (_bi('Frozen snapshot', '冻结快照'),
         (actual or {}).get('snapshot') or '—'),
        (_bi('Scope note', '范围说明'), _bi(
            'Exports use the same recomputed payload as the page; they do not make live API calls and do not modify the reviewed snapshot.',
            '导出使用与页面相同的重算结果；不调用真实 API，也不修改审核快照。')),
    ])
    return ws


def build_workbook(payload, *, comparison=None, actual=None, ai_bundle=None,
                   fundamentals=None, scenario='base', language='en'):
    """Build the state-aware workbook; openpyxl is imported lazily."""
    from openpyxl import Workbook

    wb = Workbook()
    wb.remove(wb.active)
    _sheet_summary(wb, payload, scenario)
    _sheet_sources(wb, payload, payload.get('model_context') or {})
    _sheet_historical(wb, payload)
    _sheet_assumptions(wb, payload)
    _sheet_wacc(wb, payload)
    if fundamentals:
        _sheet_fundamentals(wb, payload, fundamentals)
    _sheet_income(wb, payload, scenario)
    _sheet_balance(wb, payload, scenario)
    _sheet_cash(wb, payload, scenario)
    _sheet_dcf(wb, payload)
    _sheet_scenarios(wb, payload)
    _sheet_sensitivity(wb, payload)
    _sheet_traditional_ai(wb, payload, comparison)
    _sheet_actual(wb, payload, actual)
    _sheet_ai_evidence(wb, payload, ai_bundle)
    _sheet_validation(wb, payload, actual)
    return wb


def workbook_bytes(payload, *, comparison=None, actual=None, ai_bundle=None,
                   fundamentals=None, scenario='base', language='en') -> bytes:
    wb = build_workbook(payload, comparison=comparison, actual=actual,
                        ai_bundle=ai_bundle, fundamentals=fundamentals,
                        scenario=scenario, language=language)
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def export_filename(payload, extension: str) -> str:
    context = payload.get('model_context') or {}
    source = context.get('model_source') or (
        'AI_ASSISTED' if payload.get('assumptions_source') == 'AI_ASSISTED'
        else 'TRADITIONAL')
    model_type = {'TRADITIONAL': 'Traditional', 'AI_ASSISTED': 'AI-Assisted',
                  'WHAT_IF': 'WhatIf'}.get(source, 'Model')
    basis = context.get('data_basis') or ''
    company = str(payload.get('company') or context.get('company') or 'company')
    parts = [f'{modes.company_slug(company)}_{company}', model_type]
    if source == 'WHAT_IF':
        base = context.get('base_model_source') or 'TRADITIONAL'
        parts.append('TraditionalBase' if base == 'TRADITIONAL' else 'AIBased')
    if context.get('reviewed'):
        parts.append(f"Reviewed_v{context.get('data_version', 'NA')}")
    elif basis == 'FIXED_DEMO_FROZEN_SEED':
        parts.append('FixedDemo')
    elif context.get('preview'):
        parts.append('Preview')
    if context.get('what_if'):
        parts.append('WhatIf')
    parts.append(str(context.get('model_version') or payload.get('model_version') or 'model'))
    parts.append(str(context.get('research_pit') or payload.get('anchor', {}).get(
        'research_as_of') or 'PIT'))
    filename = '_'.join(parts)
    filename = ''.join(ch if ch.isalnum() or ch in ('-', '_', '.') else '_' for ch in filename)
    return filename + extension


def json_export(payload, *, comparison=None, actual=None, ai_bundle=None,
                fundamentals=None, scenario='base', language='en') -> dict:
    context = dict(payload.get('model_context') or {})
    return {
        'export_metadata': {
            'generated_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'language': language,
            'scenario': scenario,
            'model_source': context.get('model_source'),
            'data_basis': context.get('data_basis'),
            'model_version': context.get('model_version'),
            'context_hash': context.get('context_hash'),
            'no_paid_api_call': True,
        },
        'model': payload,
        'traditional_vs_ai': comparison,
        'traditional_vs_ai_vs_actual': actual,
        'ai_evidence': ai_bundle,
        'fundamental_analysis': fundamentals,
    }


def markdown_export(payload, *, comparison=None, actual=None, ai_bundle=None,
                    fundamentals=None, scenario='base', language='en') -> str:
    context = payload.get('model_context') or {}
    valuation = payload.get('valuation') or {}
    assumptions = payload.get('assumptions') or {}
    company = str(payload.get('company') or context.get('company') or '')
    company_name = str(payload.get('company_name') or modes.company_name(company))
    heading = company if company_name == company else f'{company_name} {company}'.strip()
    lines = [
        f'# {heading} — Three-Statement Model / 三表模型',
        '',
        _metadata_line(payload),
        '',
    ]
    note = _note_basis(payload)
    if note:
        lines += ['> ' + note, '']
    lines += ['## Model Summary / 模型摘要', '']
    for item, value, unit in _summary_rows(payload, scenario):
        lines.append(f'- **{item}**: {_value(value)} {unit}'.rstrip())
    lines += ['', '## Historical Statements / 历史财务报表', '',
              'Raw values keep the source sign convention; reviewed corrections are shown with original values in the Excel export.', '',
              '| FY | Field | Final | Original | Status | Source page |',
              '|---|---|---:|---:|---|---:|']
    corrections = _correction_map(payload)
    for year in payload.get('history_years') or []:
        year = int(year)
        entry = _historical_year(payload, year)
        values = entry.get('values') or {}
        overrides = entry.get('overrides') or {}
        for field in model.FIELD_LABELS:
            value = values.get(field)
            if value is None and field not in overrides:
                continue
            correction = corrections.get((year, field)) or {}
            original = (overrides.get(field) or {}).get('original',
                        correction.get('original_value'))
            lines.append(f"| {year} | {field} | {_value(value)} | {_value(original)} | "
                         f"{'REVIEWED_OVERRIDE' if field in overrides else 'SOURCE'} | "
                         f"{((entry.get('fields') or {}).get(field) or {}).get('page', '—')} |")
    lines += ['', '## Forecast Assumptions / 预测假设', '']
    inputs = payload.get('assumption_inputs') or {}
    for key in drivers.ALLOWED_DRIVERS:
        if key not in inputs:
            continue
        value = inputs[key]
        if isinstance(value, dict):
            for year, number in sorted(value.items(), key=lambda item: str(item[0])):
                lines.append(f'- **{key} {year}**: {_value(number)}')
        else:
            lines.append(f'- **{key}**: {_value(value)}')
    lines += ['', '## WACC Calculation / WACC 计算', '']
    wacc_basis = payload.get('wacc_calculation') or context.get('wacc_basis') or {}
    if wacc_basis:
        lines.append(f"- Method: `{wacc_basis.get('mode') or wacc_basis.get('method')}`")
        lines.append(f"- Classification: `{wacc_basis.get('classification')}`"
                     + (f" / {wacc_basis.get('classification_zh')}"
                        if wacc_basis.get('classification_zh') else ''))
        lines.append(f"- WACC: {_value(wacc_basis.get('wacc'))}")
        lines.append(f"- Terminal growth: {_value(wacc_basis.get('terminal_growth'))}")
        lines.append(f"- Example only: {_value(wacc_basis.get('example_only'))}")
        sources = wacc_basis.get('sources') or {}
        dates = wacc_basis.get('dates') or {}
        if sources:
            lines += ['', '| WACC input | Source | Date |', '|---|---|---|']
            for key, source in sources.items():
                lines.append(f"| {key} | {source} | {dates.get(key, '—')} |")
        warnings_en = wacc_basis.get('warnings_en') or wacc_basis.get('warnings') or []
        warnings_zh = wacc_basis.get('warnings_zh') or []
        for index, warning in enumerate(warnings_en):
            lines.append(f"- Warning: {warning}")
            if index < len(warnings_zh) and warnings_zh[index] != warning:
                lines.append(f"  - 中文: {warnings_zh[index]}")
        limitations_en = wacc_basis.get('limitations_en') or wacc_basis.get('limitations') or []
        limitations_zh = wacc_basis.get('limitations_zh') or []
        for index, limitation in enumerate(limitations_en):
            lines.append(f"- Limitation: {limitation}")
            if index < len(limitations_zh) and limitations_zh[index] != limitation:
                lines.append(f"  - 中文: {limitations_zh[index]}")
    else:
        lines.append('- No WACC calculation is attached.')
    if fundamentals:
        lines += ['', '## Fundamental Analysis / 公司基本面分析', '',
                  f"- Status: {fundamentals.get('status')}",
                  f"- Market share price: {fundamentals.get('market_inputs', {}).get('share_price')}; "
                  f"date: {fundamentals.get('market_inputs', {}).get('share_price_date')}; "
                  f"shares: {fundamentals.get('market_inputs', {}).get('shares_outstanding')}",
                  f"- WACC: {_value((fundamentals.get('wacc') or {}).get('value'))}; "
                  f"classification: {(fundamentals.get('wacc') or {}).get('classification')}",
                  '']
        by_key = {metric['key']: metric for metric in fundamentals.get('metrics') or []}
        for category in fundamentals.get('categories') or []:
            keys = category.get('metrics') or []
            if not keys:
                continue
            lines += [f"### {category.get('label_en')} / {category.get('label_zh')}", '',
                      '| Metric | Latest | Prior | Unit | Latest YoY | Formula | Status |',
                      '|---|---:|---:|---|---:|---|---|']
            for key in keys:
                metric = by_key.get(key)
                if not metric:
                    continue
                values = metric.get('values') or {}
                latest = fundamentals.get('base_year')
                years = fundamentals.get('years') or []
                prior = years[years.index(latest) - 1] if latest in years and years.index(latest) > 0 else None
                lines.append(
                    f"| {metric.get('label_en')} / {metric.get('label_zh')} | "
                    f"{_md_metric_value(fundamental_module.value_for(values, latest), metric.get('unit'))} | "
                    f"{_md_metric_value(fundamental_module.value_for(values, prior), metric.get('unit'))} | "
                    f"{metric.get('unit')} | "
                    f"{_md_metric_value((metric.get('yoy') or {}).get(latest), metric.get('unit'))} | "
                    f"{metric.get('formula')} | {metric.get('status')} |")
            lines.append('')
        lines += ['### Reviewed Statement Inputs / 审核后的报表输入', '',
                  '| Input | ' + ' | '.join(str(year) for year in fundamentals.get('years') or []) + ' | Unit | Status |',
                  '|---|' + '---:|' * len(fundamentals.get('years') or []) + '---|---|']
        for item in fundamentals.get('statement_inputs') or []:
            values = item.get('values') or {}
            lines.append(f"| {item.get('label_en')} / {item.get('label_zh')} | " +
                         ' | '.join(_md_metric_value(fundamental_module.value_for(values, year), item.get('unit'))
                                    for year in fundamentals.get('years') or []) +
                         f" | {item.get('unit')} | "
                         f"{fundamental_module.value_for(item.get('input_status') or {}, fundamentals.get('base_year'))} |")
        lines.append('')
        for index, note in enumerate(fundamentals.get('notes') or []):
            lines.append(f"- {note}")
            zh = (fundamentals.get('notes_zh') or [])[index] if index < len(fundamentals.get('notes_zh') or []) else ''
            if zh:
                lines.append(f"  - 中文: {zh}")
    lines += ['', '## Forecast Statements / 预测报表', '',
              f'Scenario / 情景: `{scenario}`', '']
    for title, spec, hist_getter, fcst_getter in (
        ('Income Statement / 利润表', INCOME_ITEMS, _income_historical, _income_forecast),
        ('Balance Sheet / 资产负债表', BALANCE_ITEMS, _balance_historical, _balance_forecast),
        ('Cash Flow Statement / 现金流量表', CASH_ITEMS, _cash_historical, _cash_forecast),
    ):
        lines += [f'### {title}', '',
                  '| Item | ' + ' | '.join(str(y) for y in payload.get('history_years') or []) +
                  ' | ' + ' | '.join(str(y) for y in payload.get('forecast_years') or []) + ' |',
                  '|---|' + '---:|' * (len(payload.get('history_years') or []) +
                                       len(payload.get('forecast_years') or []))]
        scenario_payload = (payload.get('scenarios') or {}).get(scenario) or {}
        by_year = {int(year.get('year')): year for year in scenario_payload.get('years') or []}
        for key, label_en, label_zh, unit in spec:
            hist = [hist_getter(payload, year).get(key) for year in payload.get('history_years') or []]
            fcst = [fcst_getter(by_year.get(year) or {}).get(key) for year in payload.get('forecast_years') or []]
            if all(value is None for value in hist + fcst):
                continue
            lines.append(f'| {label_en} / {label_zh} | ' +
                         ' | '.join(str(_value(value)) for value in hist + fcst) + ' |')
        lines.append('')
    lines += ['## FCFF & DCF / FCFF 与 DCF', '']
    if valuation.get('error'):
        terminal = valuation.get('terminal_fcff')
        terminal_text = 'n/a' if terminal is None else f'{terminal:,.0f}'
        lines += [f"- DCF unavailable / DCF 不可用: {valuation['error']} "
                  f"(terminal FCFF / 终值 FCFF: {terminal_text} CNY thousand)", '']
    for item in valuation.get('forecast') or []:
        lines.append(f"- {item.get('year')}: FCFF {_value(item.get('fcff'))}, "
                     f"PV {_value(item.get('pv_fcff'))}, discount {_value(item.get('discount_factor'))}")
    lines += [
        f"- Enterprise value: {_value(valuation.get('enterprise_value'))} CNY thousand",
        f"- Net debt: {_value(valuation.get('net_debt'))} CNY thousand",
        f"- NCI: {_value(valuation.get('nci'))} CNY thousand; deducted: {_value(valuation.get('nci_deducted'))}",
        f"- Non-operating financial assets: {_value(valuation.get('non_operating_financial_assets'))} CNY thousand; "
        f"source: {valuation.get('non_operating_financial_assets_source') or '—'}",
        f"- Equity value: {_value(valuation.get('equity_value'))} CNY thousand",
        f"- Shares: {_value(valuation.get('shares_outstanding'))}",
        f"- DCF per share: {_value(valuation.get('value_per_share_cny'))} CNY",
        f"- Terminal value share: {_value(valuation.get('terminal_value_share'))}",
        f"- WACC: {_value(valuation.get('wacc'))}; terminal growth: {_value(valuation.get('terminal_growth'))}",
        '',
    ]
    bridge = payload.get('equity_bridge') or []
    if bridge:
        lines += ['### Equity Bridge / 股权价值桥接', '',
                  '| Item | Value | Treatment | Source |', '|---|---:|---|---|']
        for item in bridge:
            lines.append(f"| {item.get('item')} | {_value(item.get('value'))} | "
                         f"{item.get('treatment')} | {item.get('source')} |")
        lines.append('')
    lines += ['## Scenario Analysis / 情景分析', '']
    for name in ('base', 'bull', 'bear'):
        item = (payload.get('scenario_valuations') or {}).get(name) or {}
        lines.append(f"- {name}: EV {_value(item.get('enterprise_value'))}, "
                     f"equity {_value(item.get('equity_value'))}, "
                     f"per share {_value(item.get('value_per_share_cny'))}")
    lines += ['', '## Sensitivity Analysis / 敏感性分析', '']
    sensitivity = payload.get('sensitivity') or {}
    axes = sensitivity.get('wacc_axis') or []
    growths = sensitivity.get('growth_axis') or []
    grid = sensitivity.get('grid') or []
    current = sensitivity.get('current') or {}
    if axes and growths and grid:
        lines += ['| WACC / g | ' + ' | '.join(f'{float(g):.2%}' for g in growths) + ' |',
                  '|---|' + '---:|' * len(growths)]
        for index, row in enumerate(grid):
            cells = []
            for column, cell in enumerate(row):
                value = cell.get('value_per_share_cny')
                text = 'N/A' if value is None else f'{float(value):.2f}'
                if current.get('wacc_index') == index and current.get('growth_index') == column:
                    text = f'**{text}**'
                cells.append(text)
            lines.append(f"| {float(axes[index]):.2%} | " + ' | '.join(cells) + ' |')
        lines += ['', f"Current effective WACC: {_value(current.get('wacc'))}; "
                      f"terminal growth: {_value(current.get('terminal_growth'))}; "
                      f"DCF per share: {_value(current.get('value_per_share_cny'))}", '']
    else:
        lines += ['No sensitivity grid available.', '']
    lines += ['## Traditional vs AI-Assisted / 传统与 AI 辅助对比', '']
    if comparison:
        lines.append(f"- Status: {comparison.get('status')} — {comparison.get('reason') or ''}")
        inner = comparison.get('comparison') or {}
        for item in inner.get('rows') or []:
            lines.append(f"- {item.get('year')} {item.get('label')}: Traditional "
                         f"{_value(item.get('traditional'))}, AI {_value(item.get('ai_assisted'))}, "
                         f"diff {_value(item.get('difference'))}")
        dcf = inner.get('dcf_per_share') or {}
        if dcf:
            lines.append(f"- DCF per share: Traditional {_value(dcf.get('traditional'))}, "
                         f"AI {_value(dcf.get('ai_assisted'))}")
    else:
        lines.append('- Comparison payload not available.')
    lines += ['', '## Forecast vs Actual / 预测与实际', '']
    if actual:
        lines.append(f"- Status: {actual.get('status')} — {actual.get('reason') or ''}")
        snapshot = actual.get('snapshot') or {}
        if snapshot:
            lines.append(f"- Frozen snapshot hash: {snapshot.get('snapshot_hash') or '—'}; "
                         f"PIT: {snapshot.get('research_pit') or '—'}; "
                         f"model: {snapshot.get('model_version') or '—'}")
            lines.append(f"- Leakage check: {(actual.get('leakage') or {}).get('result') or '—'}")
        if actual.get('note'):
            lines.append(f"- Evaluation note: {actual.get('note')}")
            if ACTUAL_NOTE_ZH.get(actual.get('note')):
                lines.append(f"  - 中文: {ACTUAL_NOTE_ZH[actual.get('note')]}")
        for item in actual.get('rows') or []:
            lines.append(f"- {item.get('year')} {item.get('label')}: Traditional "
                         f"{_value(item.get('traditional'))}, AI {_value(item.get('ai_assisted'))}, "
                         f"Actual {_value(item.get('actual'))}, "
                         f"Traditional abs error {_value(item.get('traditional_absolute_error'))}, "
                         f"AI abs error {_value(item.get('ai_absolute_error'))}, "
                         f"verdict {item.get('ai_verdict')}")
        dcf = actual.get('dcf_per_share') or {}
        if dcf:
            lines.append(f"- DCF per share: Traditional {_value(dcf.get('traditional'))}, "
                         f"AI {_value(dcf.get('ai_assisted'))}, "
                         f"frozen snapshot {_value(dcf.get('frozen_snapshot_dcf'))}")
            lines.append(f"- {dcf.get('note') or ''}")
            if ACTUAL_NOTE_ZH.get(dcf.get('note')):
                lines.append(f"  - 中文: {ACTUAL_NOTE_ZH[dcf.get('note')]}")
    else:
        lines.append('- Actual comparison payload not available.')
    lines += ['', '## AI Evidence & Approval / AI 证据与审批', '']
    bundle = ai_bundle or {}
    comp = bundle.get('comparison') or {}
    lines.append(f"- AI status: {comp.get('status')} — {comp.get('reason') or ''}")
    for item in comp.get('approved_proposals') or []:
        lines.append(f"- Approved {item.get('driver')} {item.get('year')}: "
                     f"{_value(item.get('proposed'))} ({item.get('approval_status')}/"
                     f"{item.get('validation_status')})")
        definition = item.get('driver_definition') or {}
        if definition:
            lines.append(f"  - Driver definition: `{definition.get('formula')}` — "
                         f"{definition.get('definition_en')} / {definition.get('definition_zh')}")
    replay = bundle.get('replay') or {}
    if replay:
        lines.append(f"- Archive: {replay.get('archive_id') or '—'} · "
                     f"{replay.get('archive_label') or '—'} · "
                     f"{replay.get('archive_status') or '—'}")
        lines.append(f"- Archive model: {replay.get('engine_model_version') or '—'}; "
                     f"prompt versions: {replay.get('prompt_versions') or replay.get('model_versions') or []}; "
                     f"source environment: {replay.get('source_environment') or '—'}")
        lines.append(f"- Archive usage: {replay.get('usage_status') or '—'}; "
                     f"tokens: {replay.get('tokens') if replay.get('tokens') is not None else '—'}; "
                     f"complete: {replay.get('archive_complete')}")
    for item in replay.get('proposals') or []:
        lines.append(f"- Archive {item.get('driver')} {item.get('year')}: "
                     f"archived {item.get('archived_validation_status')}, current "
                     f"{item.get('current_validation_status')}, reasons "
                     f"{_item_reasons(item)}")
    for item in bundle.get('usage') or []:
        lines.append(f"- Run {item.get('run_id')}: tokens {item.get('total_tokens')}, "
                     f"usage {item.get('usage_status')}, requests {item.get('requests')}")
    validation = payload.get('model_validation') or {}
    checks = payload.get('checks') or {}
    lines += ['', '## Validation & Limitations / 验证与限制', '',
              f"- Balance sheet balances: {_value(checks.get('balance_sheet_balances'))}",
              f"- Cash flow ties: {_value(checks.get('cash_flow_ties'))}",
              f"- CFO reconciles from detail: {_value(checks.get('cfo_reconciles_from_detail'))}",
              f"- Max balance residual: {_value(checks.get('max_balance_residual'))}",
              f"- Max cash-flow residual: {_value(checks.get('max_cash_flow_residual'))}",
              f"- Equity bridge reconciles: {_value(validation.get('equity_bridge_reconciles'))}",
              f"- NCI deducted: {_value(validation.get('nci_deducted'))}",
              f"- Cash-basis gap constant: {_value(validation.get('cash_basis_gap_constant'))}",
              f"- Unclassified liabilities held constant: {_value(validation.get('unclassified_liabilities_held_constant'))}",
              f"- Operating other-liability ratio stable: {_value(validation.get('operating_other_liab_ratio_stable'))}",
              f"- Terminal value share: {_value(validation.get('terminal_value_share'))}",
              '']
    flags = payload.get('quality_flags') or []
    if flags:
        lines.append('### Quality Flags / 质量标记')
        lines.append('')
        for flag in flags:
            lines.append(f"- `{flag.get('code')}` ({flag.get('severity')}): {flag.get('message')}")
            zh = FLAG_ZH.get(flag.get('code'))
            if zh:
                lines.append(f"  - 中文: {zh}")
        lines.append('')
    limitations = payload.get('limitations') or []
    if limitations:
        lines.append('### Model Limitations / 模型限制')
        lines.append('')
    for index, limitation in enumerate(limitations):
        lines.append(f'- {limitation}')
        if index < len(LIMITATION_ZH) and LIMITATION_ZH[index] != limitation:
            lines.append(f'  - 中文: {LIMITATION_ZH[index]}')
    lines += ['', '> Forecast and valuation outputs are not investment advice and are never written to the Verified Wiki.',
              '> 预测与估值结果不构成投资建议，也不会写入 Verified Wiki。']
    return '\n'.join(lines) + '\n'


def _md_metric_value(value, unit):
    if value is None:
        return '—'
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if unit == 'ratio':
        return f'{number:.2%}'
    if unit == 'days':
        return f'{number:.2f} d'
    if unit == 'multiple':
        return f'{number:.2f}x'
    if unit in ('CNY_thousand', 'shares', 'thousand_shares'):
        return f'{number:,.0f}'
    if unit in ('CNY_per_share', 'CNY_per_10_shares'):
        return f'{number:,.4f}'
    return f'{number:,.2f}'


def _item_reasons(item):
    reasons = item.get('current_validation_reasons') or item.get('validation_reasons') or []
    issues = item.get('current_semantic_issues') or item.get('semantic_issues') or []
    values = [str(value) for value in reasons]
    values += [str(issue.get('code') if isinstance(issue, dict) else issue) for issue in issues]
    return ', '.join(dict.fromkeys(values)) or '—'


def _sheet_sources(wb, payload, context):
    ws = wb.create_sheet('Data Sources & Review')
    row = _sheet_title(ws, payload, 'Data Sources & Review', '数据来源与审核', 8)
    review = payload.get('review') or {}
    manifest = payload.get('input_manifest') or {}
    row = _section(ws, row, _bi('Review decision and data version', '审核决定与数据版本'), 8)
    pairs = [
        (_bi('Review session', '审核会话'), context.get('review_session_id') or review.get('session_id') or '—'),
        (_bi('Workspace', '工作区'), context.get('workspace_id') or review.get('workspace_id') or '—'),
        (_bi('Reviewer', '审核人'), review.get('reviewer') or '—'),
        (_bi('Decision time', '审核时间'), review.get('decision_at') or '—'),
        (_bi('Data version', '数据版本'), context.get('data_version') or review.get('data_version') or '—'),
        (_bi('Research PIT', '研究截止日'), context.get('research_pit') or review.get('as_of_date') or '—'),
        (_bi('Snapshot manifest hash', '快照清单哈希'), review.get('snapshot_manifest_hash') or '—'),
        (_bi('Snapshot rows hash', '快照行哈希'), review.get('snapshot_rows_hash') or '—'),
        (_bi('Snapshot hash', '快照哈希'), context.get('snapshot_hash') or '—'),
        (_bi('Source fingerprint', '数据源指纹'), context.get('source_fingerprint') or '—'),
    ]
    row = _simple_rows(ws, row, pairs)
    row = _section(ws, row, _bi('Data basis', '数据基础'), 8)
    row = _simple_rows(ws, row, [
        (_bi('Mode', '模式'), payload.get('mode') or '—'),
        (_bi('Data basis', '数据基础'), _basis_label(payload)),
        (_bi('Formal / reviewed / preview', '正式 / 审核 / 预览'),
         f"{context.get('formal')} / {context.get('reviewed')} / {context.get('preview')}"),
        (_bi('Note', '说明'), _note_basis(payload) or '—'),
    ])
    filings = (review.get('filings') or manifest.get('filings') or [])
    if not filings:
        filings = []
        for year, entry in (payload.get('historical', {}).get('statements') or {}).items():
            filing = entry.get('filing') or {}
            if filing.get('filing_id'):
                filings.append({**filing, 'fiscal_year': int(year), 'roles': ['annual']})
    if filings:
        row = _section(ws, row, _bi('Source filings', '来源文件'), 8)
        filing_rows = []
        for item in filings:
            roles = item.get('roles') or ([item.get('role')] if item.get('role') else [])
            filing_rows.append([
                item.get('filing_id'), item.get('fiscal_year'), item.get('kind'),
                item.get('published_at'), ', '.join(str(role) for role in roles),
                item.get('sha256'), item.get('path'),
            ])
        row = _table(ws, row, [_bi('Filing ID', '文件 ID'), _bi('FY', '年度'), _bi('Kind', '类型'),
                               _bi('Published', '披露日'), _bi('Roles', '角色'),
                               _bi('SHA-256', 'SHA-256'), _bi('Path', '路径')],
                     filing_rows, widths=[44, 8, 12, 14, 28, 44, 30])
    share = (payload.get('valuation_basis') or {}).get('share_capital') or {}
    if share:
        row = _section(ws, row, _bi('Share-capital source', '股本来源'), 8)
        row = _simple_rows(ws, row, [
            (_bi('Shares', '股数'), share.get('shares')),
            (_bi('Filing ID', '文件 ID'), share.get('filing_id')),
            (_bi('Published', '披露日'), share.get('published_at')),
            (_bi('Page', '页码'), share.get('page')),
            (_bi('Source ID', '来源 ID'), share.get('source_id')),
            (_bi('Reason', '来源说明'), share.get('reason')),
        ])
    corrections = [item for item in (review.get('corrections')
                                     or manifest.get('corrections') or [])
                   if item.get('kind') in ('SOURCE_BACKED', 'MANUAL_ENTRY')]
    if corrections:
        row = _section(ws, row, _bi('Reviewed corrections / manual entries',
                                    '审核修正 / 人工录入'), 8)
        correction_rows = []
        for item in corrections:
            year = item.get('fiscal_year')
            metric = item.get('metric')
            final = ((_historical_year(payload, int(year)).get('values') or {}).get(metric)
                     if year is not None else None)
            correction_rows.append([
                year, metric, item.get('kind'), item.get('original_value'), final,
                item.get('reason'), item.get('source_page'), item.get('source_note'),
                item.get('status'), item.get('verification'), item.get('reviewer'),
            ])
        row = _table(ws, row, [_bi('FY', '年度'), _bi('Metric', '指标'), _bi('Kind', '类型'),
                               _bi('Original', '原始值'), _bi('Final used', '最终使用值'),
                               _bi('Reason', '修正理由'), _bi('Source page', '来源页'),
                               _bi('Source note', '来源说明'), _bi('Status', '审核状态'),
                               _bi('Verification', '验证'), _bi('Reviewer', '审核人')],
                     correction_rows, widths=[8, 22, 18, 16, 16, 36, 10, 30, 20, 30, 14])
    analyst = review.get('analyst_assumptions') or manifest.get('analyst_assumptions') or {}
    if analyst:
        row = _section(ws, row, _bi('Analyst assumptions', '分析师假设'), 8)
        analyst_rows = []
        for driver, series in (analyst or {}).items():
            if isinstance(series, dict):
                for year, value in series.items():
                    analyst_rows.append([driver, year, value])
            else:
                analyst_rows.append([driver, '—', series])
        row = _table(ws, row, [_bi('Driver', '驱动因素'), _bi('Year', '年份'),
                               _bi('Value', '数值')], analyst_rows,
                     widths=[30, 12, 20])
    return ws
