"""Deterministic extraction of Midea's three primary statements from the source PDFs.

The research database stores only seven financial fields.  A three-statement model
needs the full balance sheet, income statement and cash-flow statement, which exist
as text in the original annual reports.  This module re-reads those pages and parses
the consolidated column of each line item, keeping the exact provenance:

``filing_id`` / ``source_id`` / ``page`` / ``published_at`` / ``unit`` / ``label``

Rules enforced here:

* the database is opened read-only; nothing is written back;
* a fiscal year is always taken from **that year's own annual report** (the
  original disclosure), not from a later report's restated comparative;
* a line item is only accepted when its label and its first two numeric columns
  can be located unambiguously on the statement pages;
* a value that cannot be located stays ``None`` and is reported in ``missing`` —
  it is never defaulted to zero and never estimated.

The parser handles the actual quirks of these filings: leading markers such as
``二、`` / ``其中：`` / ``减：``, note references like ``四(48)`` or ``四(64)(h)``,
accounting parentheses for negatives, and labels that wrap onto the next line
(``购建固定资产、无形资产和其他长期资产支付的`` + ``现金  (11,141,889) ...``).
"""
from __future__ import annotations

import re
import sqlite3
from functools import lru_cache
from pathlib import Path

# --------------------------------------------------------------------------- #
# Field definitions
# --------------------------------------------------------------------------- #

#: field -> (statement, candidate labels in priority order)
FIELDS: dict[str, tuple[str, tuple[str, ...]]] = {
    # income statement
    'revenue': ('income', ('营业收入',)),
    'cogs': ('income', ('营业成本',)),
    'taxes_surcharges': ('income', ('税金及附加',)),
    'selling_expense': ('income', ('销售费用',)),
    'admin_expense': ('income', ('管理费用',)),
    'rd_expense': ('income', ('研发费用',)),
    'finance_income': ('income', ('财务收入', '财务费用')),
    # Gross finance-income components. These are the "其中：利息费用" and
    # "利息收入" lines under 财务费用/财务收入, not the financial-services segment
    # revenue lines with the same short label.
    'interest_expense': ('income', ('利息费用',)),
    'interest_income': ('income', ('利息收入',)),
    'operating_profit': ('income', ('营业利润',)),
    'profit_before_tax': ('income', ('利润总额',)),
    'income_tax': ('income', ('所得税(费用)/贷项', '所得税费用', '所得税')),
    'net_profit': ('income', ('净利润',)),
    # Parent-company net profit is needed to match parent equity in ROE.
    'net_profit_parent': ('income', ('归属于母公司股东的净利润',
                                     '归属于母公司所有者的净利润')),
    # balance sheet
    'cash': ('balance_sheet', ('货币资金',)),
    'accounts_receivable': ('balance_sheet', ('应收账款',)),
    'inventory': ('balance_sheet', ('存货',)),
    'notes_receivable': ('balance_sheet', ('应收票据',)),
    'prepayments': ('balance_sheet', ('预付款项', '预付账款')),
    'other_receivables': ('balance_sheet', ('其他应收款',)),
    'contract_assets': ('balance_sheet', ('合同资产',)),
    'trading_financial_assets': ('balance_sheet', ('交易性金融资产',)),
    'derivative_financial_assets': ('balance_sheet', ('衍生金融资产',)),
    'other_equity_investments': ('balance_sheet', ('其他权益工具投资',)),
    'other_noncurrent_financial_assets': ('balance_sheet',
                                          ('其他非流动金融资产',)),
    'long_term_equity_investments': ('balance_sheet', ('长期股权投资',)),
    'investment_property': ('balance_sheet', ('投资性房地产',)),
    'debt_investments': ('balance_sheet', ('债权投资',)),
    'other_debt_investments': ('balance_sheet', ('其他债权投资',)),
    'current_assets': ('balance_sheet', ('流动资产合计',)),
    'noncurrent_assets': ('balance_sheet', ('非流动资产合计',)),
    'total_assets': ('balance_sheet', ('资产总计',)),
    'short_term_debt': ('balance_sheet', ('短期借款',)),
    'current_portion_lt_debt': ('balance_sheet', ('一年内到期的非流动负债',)),
    'long_term_debt': ('balance_sheet', ('长期借款',)),
    'bonds_payable': ('balance_sheet', ('应付债券',)),
    'accounts_payable': ('balance_sheet', ('应付账款',)),
    # Liability detail: needed to separate operating liabilities that provably
    # belong in working capital from debt and from balances whose nature the
    # balance sheet alone cannot establish.
    'notes_payable': ('balance_sheet', ('应付票据',)),
    'contract_liabilities': ('balance_sheet', ('合同负债',)),
    'payroll_payable': ('balance_sheet', ('应付职工薪酬',)),
    'taxes_payable': ('balance_sheet', ('应交税费',)),
    'other_payables': ('balance_sheet', ('其他应付款',)),
    'deferred_income': ('balance_sheet', ('递延收益',)),
    'lt_payroll_payable': ('balance_sheet', ('长期应付职工薪酬',)),
    'other_current_liabilities': ('balance_sheet', ('其他流动负债',)),
    'trading_fin_liabilities': ('balance_sheet', ('交易性金融负债',)),
    'derivative_fin_liabilities': ('balance_sheet', ('衍生金融负债',)),
    'lease_liability': ('balance_sheet', ('租赁负债',)),
    'provisions': ('balance_sheet', ('预计负债',)),
    'deferred_tax_liability': ('balance_sheet', ('递延所得税负债',)),
    'other_noncurrent_liabilities': ('balance_sheet', ('其他非流动负债',)),
    'deposits_taken': ('balance_sheet', ('吸收存款及同业存放',)),
    'current_liabilities': ('balance_sheet', ('流动负债合计',)),
    'noncurrent_liabilities': ('balance_sheet', ('非流动负债合计',)),
    'total_liabilities': ('balance_sheet', ('负债合计',)),
    'share_capital': ('balance_sheet', ('股本',)),
    'treasury_stock': ('balance_sheet', ('库存股',)),
    'equity_parent': ('balance_sheet', ('归属于母公司股东权益合计',
                                        '归属于母公司所有者权益合计')),
    'total_equity': ('balance_sheet', ('股东权益合计', '所有者权益合计')),
    # cash-flow statement
    'cfo': ('cashflow', ('经营活动产生的现金流量净额',
                         '经营活动产生/(使用)的现金流量净额')),
    'cfi': ('cashflow', ('投资活动使用的现金流量净额',
                         '投资活动产生的现金流量净额',
                         '投资活动产生/(使用)的现金流量净额')),
    'cff': ('cashflow', ('筹资活动使用的现金流量净额',
                         '筹资活动产生的现金流量净额',
                         '筹资活动产生/(使用)的现金流量净额',
                         '筹资活动(使用)/产生的现金流量净额')),
    'capex': ('cashflow', ('购建固定资产、无形资产和其他长期资产支付的现金',)),
    'fx_effect': ('cashflow', ('汇率变动对现金及现金等价物的影响',)),
    'cash_begin': ('cashflow', ('年初现金及现金等价物余额',
                                '现金及现金等价物的年初余额',
                                '期初现金及现金等价物余额')),
    'cash_end': ('cashflow', ('年末现金及现金等价物余额',
                              '现金及现金等价物的年末余额',
                              '期末现金及现金等价物余额')),
    'da': ('cashflow', ('折旧和摊销',)),
    # Reporting-period highlights and notes. These have their own page selectors
    # below; they are never searched on the three primary statements.
    'basic_eps': ('highlights', ('基本每股收益',)),
    'diluted_eps': ('highlights', ('稀释每股收益',)),
    'shares_weighted': ('eps_note', ('本公司发行在外普通股的加权平均数',
                                     '发行在外普通股的加权平均数',
                                     '加权平均普通股股数')),
    'shares_diluted': ('eps_note', ('稀释后发行在外的普通股加权平均数',
                                    '稀释后发行在外普通股加权平均数')),
    'dividend_per_10_shares': ('dividend_note',
                               ('每10股派息数（元）（含税）', '每10 股派息数（元）（含税）',
                                '每10股派息数', '每10 股派息数')),
    'cash_dividends': ('dividend_note',
                       ('现金分红金额（元）（含税）', '现金分红金额')),
    'cash_dividends_total': ('dividend_note',
                             ('现金分红总额（含其他方式）（元）', '现金分红总额')),
    'dividend_share_base': ('dividend_note', ('分配预案的股本基数（股）',)),
}

#: Original unit of each extracted field.  Most statement lines are in CNY thousand;
#: EPS, share counts and the cash-dividend disclosure are deliberately different.
FIELD_UNITS = {
    field: ('CNY_per_share' if field in ('basic_eps', 'diluted_eps') else
            'thousand_shares' if field in ('shares_weighted', 'shares_diluted') else
            'CNY_per_10_shares' if field == 'dividend_per_10_shares' else
            'CNY' if field in ('cash_dividends', 'cash_dividends_total') else
            'shares' if field == 'dividend_share_base' else 'CNY_thousand')
    for field in FIELDS
}


def unit_for(field: str) -> str:
    return FIELD_UNITS.get(field, UNIT)

STATEMENT_LABELS = {
    'balance_sheet': '合并资产负债表',
    'income': '合并利润表',
    'cashflow': '合并现金流量表',
}

#: unit recorded for every extracted value (the filings state 千元 explicitly).
UNIT = 'CNY_thousand'

_NUM = re.compile(r'[（(]?-?\d[\d,]*(?:\.\d+)?[)）]?')
_NOTE_REF = re.compile(r'[\u4e00-\u9fff]{1,3}[（(]\d+[)）](?:[（(][a-z][)）])?'
                       r'|[（(][a-z][)）]')
_PREFIX = re.compile(r'^(?:[一二三四五六七八九十]+[、.．]\s*|其中[：:]\s*|减[：:]\s*|加[：:]\s*|'
                     r'[（(][一二三四五六七八九十]+[)）]\s*|[a-z][.、]\s*)+')


def _numbers(text: str) -> list[float]:
    """Numeric columns of a row, after removing note references."""
    cleaned = _NOTE_REF.sub(' ', text)
    values: list[float] = []
    for token in _NUM.findall(cleaned):
        negative = token[0] in '(（' and token[-1] in ')）'
        body = token.strip('()（）')
        if ',' in body and '.' not in body:
            groups = body.split(',')
            if len(groups) > 1 and len(groups[-1]) != 3:
                # A chunk boundary can cut a number (``311,738,5``); a partial
                # value is worse than no value, so drop it.
                continue
        raw = body.replace(',', '')
        try:
            value = float(raw)
        except ValueError:
            continue
        values.append(-value if negative else value)
    return values


def _candidate_rows(lines: list[str]) -> list[tuple[str, str]]:
    """Rows to test for a label, as ``(text, mode)`` pairs.

    Raw lines are tried first.  A label wrapped by the PDF
    (``购建固定资产、无形资产和其他长期资产支付的`` followed by
    ``现金  (11,141,889) ...``) is only reachable through the concatenation, which
    is tried second.  Merging eagerly would corrupt section headers into the first
    row of the section (``流动资产`` + ``货币资金 ...``), which previously made
    ``货币资金`` unmatchable.
    """
    normalised = [line.strip() for line in lines if line.strip()]
    rows: list[tuple[str, str]] = [(line, 'line') for line in normalised]
    for index in range(len(normalised) - 1):
        first, second = normalised[index], normalised[index + 1]
        if _numbers(first):
            continue
        if not second or not _numbers(second):
            continue
        rows.append((first + second, 'joined'))
    return rows


def _body(line: str) -> str:
    return _PREFIX.sub('', line.strip())


def _match(line: str, labels: tuple[str, ...]) -> tuple[str, list[float]] | None:
    body = _body(line)
    for label in labels:
        if body.startswith(label):
            values = _numbers(body[len(label):])
            if values:
                return label, values
    return None


# --------------------------------------------------------------------------- #
# Page loading and statement detection
# --------------------------------------------------------------------------- #

def _connect(path) -> sqlite3.Connection:
    db = sqlite3.connect('file:' + str(Path(path).resolve()) + '?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    return db


@lru_cache(maxsize=8)
def _page_texts(filing_id: str, db_path: str) -> tuple[tuple[int, str], ...]:
    with _connect(db_path) as db:
        rows = db.execute('SELECT source_id,page,text FROM chunks WHERE filing_id=? '
                          'ORDER BY page,source_id', (filing_id,)).fetchall()
    pages: dict[int, list[str]] = {}
    for row in rows:
        pages.setdefault(row['page'], []).append(row['text'])
    return tuple((page, '\n'.join(chunks)) for page, chunks in sorted(pages.items()))


def statement_pages(filing_id: str, db_path) -> dict[str, list[int]]:
    """Locate the consolidated statements by their page headings."""
    roles: dict[str, list[int]] = {'balance_sheet': [], 'income': [], 'cashflow': []}
    for page, text in _page_texts(filing_id, str(db_path)):
        head = '\n'.join([ln.strip() for ln in text.splitlines() if ln.strip()][:6])
        if '财务报表附注' in head:
            continue
        if '资产负债表' in head and '合并' in head:
            roles['balance_sheet'].append(page)
        elif '利润表' in head and '合并' in head:
            roles['income'].append(page)
        elif '现金流量表' in head and '合并' in head:
            roles['cashflow'].append(page)
    return roles


def _pages_containing(filing_id: str, db_path, *markers: str) -> list[int]:
    pages = []
    for page, text in _page_texts(filing_id, str(db_path)):
        if all(marker in text for marker in markers):
            pages.append(page)
    return pages


def highlight_pages(filing_id: str, db_path) -> list[int]:
    """Annual-report summary pages that disclose basic/diluted EPS."""
    pages = []
    for page, text in _page_texts(filing_id, str(db_path)):
        if '主要会计数据和财务指标' in text and (
                '基本每股收益' in text or '稀释每股收益' in text):
            pages.append(page)
    return pages


def eps_note_pages(filing_id: str, db_path) -> list[int]:
    """Consolidated EPS note pages that disclose weighted-average share counts."""
    return _pages_containing(filing_id, db_path, '每股收益', '加权平均')


def dividend_pages(filing_id: str, db_path) -> list[int]:
    """Reporting-period profit-distribution pages."""
    return _pages_containing(filing_id, db_path, '本报告期利润分配', '现金分红')


def _finance_component_hits(pages: dict[int, str], income_pages: list[int],
                            label: str) -> list[dict]:
    """Extract 利息费用/利息收入 from the block under 财务费用/财务收入.

    The income statement also has a segment-level 利息收入 above the operating
    expense section.  That line is financial-services revenue, not the finance
    income note used for interest coverage.  Scan only the lines after the
    finance-income row and before the next section.
    """
    hits = []
    for page in income_pages:
        lines = pages.get(page, '').splitlines()
        start = None
        for index, line in enumerate(lines):
            body = _body(line)
            if body.startswith('财务收入') or body.startswith('财务费用'):
                start = index
                break
        if start is None:
            continue
        for line in lines[start + 1:]:
            body = _body(line)
            if body.startswith('加：其他收益') or body.startswith('其他收益') \
                    or body.startswith('营业利润'):
                break
            if not body.startswith(label):
                continue
            values = _numbers(body[len(label):])
            if values:
                hits.append({
                    'label': label, 'current': values[0],
                    'prior': values[1] if len(values) > 1 else None,
                    'page': page, 'statement': 'income', 'mode': 'finance_component',
                    'row': ' '.join(line.strip().split())[:160],
                })
                break
    return hits


def _dividend_hits(pages: tuple[tuple[int, str], ...]) -> dict[str, list[dict]]:
    """Parse the annual-report profit-distribution table without merging its rows.

    The wrapped label ``现金分红金额（`` must not be joined with the per-10-share
    number that happens to follow it.  Require the full label and its unit suffix on
    one raw line.
    """
    found: dict[str, list[dict]] = {key: [] for key in
                                    ('dividend_per_10_shares', 'cash_dividends',
                                     'cash_dividends_total', 'dividend_share_base')}
    for page, text in pages:
        if '本报告期利润分配' not in text or '现金分红' not in text:
            continue
        for line in text.splitlines():
            compact = ' '.join(line.split())
            if '每10' in compact and '派息数' in compact and '股' in compact:
                tail = compact.split('含税）', 1)[-1] if '含税）' in compact else compact
                values = _numbers(tail)
                if values:
                    found['dividend_per_10_shares'].append({
                        'label': '每10股派息数', 'current': values[0], 'prior': None,
                        'page': page, 'statement': 'dividend_note', 'mode': 'line',
                        'row': compact[:160]})
            if '现金分红金额' in compact and '含税' in compact:
                values = _numbers(compact)
                if values:
                    found['cash_dividends'].append({
                        'label': '现金分红金额（元）（含税）', 'current': values[0],
                        'prior': None, 'page': page, 'statement': 'dividend_note',
                        'mode': 'line', 'row': compact[:160]})
            if '现金分红总额' in compact and '含其他方式' in compact:
                values = _numbers(compact)
                if values:
                    found['cash_dividends_total'].append({
                        'label': '现金分红总额（含其他方式）（元）', 'current': values[0],
                        'prior': None, 'page': page, 'statement': 'dividend_note',
                        'mode': 'line', 'row': compact[:160]})
            if '分配预案的股本基数' in compact:
                values = _numbers(compact)
                if values:
                    found['dividend_share_base'].append({
                        'label': '分配预案的股本基数（股）', 'current': values[0],
                        'prior': None, 'page': page, 'statement': 'dividend_note',
                        'mode': 'line', 'row': compact[:160]})
    return found


def _filing(company: str, year: int, db_path, as_of: str | None = None,
            kind: str = 'annual') -> dict | None:
    """Latest filing of the requested kind published on or before ``as_of``."""
    with _connect(db_path) as db:
        if as_of:
            row = db.execute('''SELECT * FROM filings WHERE company=? AND year=?
                                AND kind=? AND published_at<=?
                                ORDER BY published_at DESC LIMIT 1''',
                             (company, year, kind, as_of)).fetchone()
        else:
            row = db.execute('''SELECT * FROM filings WHERE company=? AND year=?
                                AND kind=?
                                ORDER BY published_at DESC LIMIT 1''',
                             (company, year, kind)).fetchone()
    return dict(row) if row else None


def load_year(company: str, year: int, db_path, as_of: str | None = None,
              kind: str = 'annual') -> dict:
    """Extract one fiscal year from that year's own annual report (PIT filtered)."""
    filing = _filing(company, year, db_path, as_of, kind)
    if not filing:
        return {'year': year, 'filing': None, 'unit': UNIT, 'values': {},
                'fields': {}, 'missing': list(FIELDS),
                'value_status': {field: 'NOT_DISCLOSED' for field in FIELDS},
                'errors': [f'no {kind} filing published on or before the as-of date'
                           if as_of else f'no {kind} filing']}
    pages = dict(_page_texts(filing['id'], str(db_path)))
    roles = statement_pages(filing['id'], db_path)
    highlights = highlight_pages(filing['id'], db_path)
    eps_notes = eps_note_pages(filing['id'], db_path)
    dividends = _dividend_hits(tuple(pages.items()))
    values: dict[str, float | None] = {}
    meta: dict[str, dict] = {}
    missing: list[str] = []
    errors: list[str] = []
    value_status: dict[str, str] = {}

    for field, (statement, labels) in FIELDS.items():
        if field in ('interest_expense', 'interest_income'):
            hits = _finance_component_hits(pages, roles.get('income', []), labels[0])
        elif field in ('dividend_per_10_shares', 'cash_dividends',
                       'cash_dividends_total', 'dividend_share_base'):
            hits = dividends.get(field, [])
        else:
            if field == 'da':
                # D&A is disclosed in the cash-flow supplementary schedule.
                candidates = [page for page, text in pages.items()
                              if '将净利润调节为经营活动现金流量' in text]
            elif field in ('basic_eps', 'diluted_eps'):
                candidates = highlights
            elif field in ('shares_weighted', 'shares_diluted'):
                candidates = eps_notes
            else:
                candidates = roles.get(statement, [])
            hits: list[dict] = []
            for page in candidates:
                for text, mode in _candidate_rows(pages[page].splitlines()):
                    matched = _match(text, labels)
                    if not matched:
                        continue
                    label, numbers = matched
                    hits.append({
                        'label': label, 'current': numbers[0],
                        'prior': numbers[1] if len(numbers) > 1 else None,
                        'page': page, 'statement': statement, 'mode': mode,
                        'row': ' '.join(text.strip().split())[:160]})
        if not hits:
            values[field] = None
            missing.append(field)
            value_status[field] = 'NOT_PARSEABLE' if any(
                str(error).startswith(field + ':') for error in errors
            ) else 'NOT_DISCLOSED'
            continue
        # First occurrence in page order is the statement line; later duplicates
        # come from overlapping chunks or secondary tables.
        hit = hits[0]
        alternatives = sorted({h['current'] for h in hits if h['current'] != hit['current']})
        if alternatives:
            errors.append(f'{field}: secondary rows report other values {alternatives}; '
                          f'first statement row used')
        values[field] = hit['current']
        value_status[field] = ('ACTUAL_ZERO' if hit['current'] == 0 else
                               ('NOT_PARSEABLE' if alternatives else 'ACTUAL'))
        meta[field] = {
            'label': hit['label'], 'page': hit['page'], 'statement': hit['statement'],
            'filing_id': filing['id'], 'published_at': filing['published_at'],
            'unit': unit_for(field), 'row': hit['row'], 'match_mode': hit['mode'],
            'alternatives': alternatives,
            # Comparative column of the same statement: used to detect whether a
            # later annual report restated the year we extracted.
            'prior_value': hit['prior'],
            'source_id': _source_for(filing['id'], hit['page'], hit['row'], db_path, hit['mode']),
        }

    return {'year': year, 'filing': {'filing_id': filing['id'],
                                     'published_at': filing['published_at'],
                                     'kind': filing['kind'],
                                     'sha256': filing.get('sha256')},
            'unit': UNIT, 'values': values, 'fields': meta, 'missing': missing,
            'value_status': value_status, 'errors': errors}


def _source_for(filing_id: str, page: int, row: str, db_path,
                mode: str = 'line') -> str | None:
    """Exact chunk that contains the matched row.

    For a row assembled from two wrapped lines the concatenation never appears
    verbatim in a chunk, so the first fragment is located instead.
    """
    if mode == 'joined':
        # The concatenation never appears verbatim: the label ended one line and
        # the figures started the next.  Locate the label prefix instead.
        prefix = re.match(r'[^\d（(]+', row)
        fragment = (prefix.group(0) if prefix else row)[:60]
    else:
        fragment = row
    # Whitespace is unreliable: the PDF may break a label across lines, so compare
    # on a whitespace-free form and fall back to progressively shorter prefixes.
    squash = lambda value: ''.join(value.split())
    for size in (len(fragment), len(fragment) // 2, 12):
        target = squash(fragment[:size])
        if not target:
            continue
        for source_id, text in _chunks_for(filing_id, page, str(db_path)):
            if target in squash(text):
                return source_id
    return None


def source_for_value(filing_id: str, page: int, value, db_path) -> str | None:
    """Resolve the real chunk source_id whose page text contains ``value``."""
    if value is None or not page:
        return None
    candidates = []
    try:
        absolute = abs(float(value))
        candidates.append(str(int(absolute)))
        candidates.append(f'{absolute:,.0f}')
        candidates.append(f'{absolute:,.2f}')
    except (TypeError, ValueError):
        return None
    for source_id, text in _chunks_for(filing_id, int(page), str(db_path)):
        squashed = text.replace(',', '').replace(' ', '').replace('\n', '')
        for candidate in candidates:
            if candidate and candidate.replace(',', '') in squashed:
                return source_id
    return None


@lru_cache(maxsize=4096)
def _chunks_for(filing_id: str, page: int, db_path: str) -> tuple[tuple[str, str], ...]:
    with _connect(db_path) as db:
        rows = db.execute('SELECT source_id,text FROM chunks WHERE filing_id=? AND page=? '
                          'ORDER BY source_id', (filing_id, page)).fetchall()
    return tuple((r['source_id'], r['text']) for r in rows)


def extract_from_filing(filing_id: str, db_path, fields=None) -> dict:
    """Extract model fields from ONE specific filing (a supplement or correction).

    Unlike :func:`load_year` this does not require the consolidated statement
    headings: a correction announcement may repeat the affected line in its own
    table, so every page is scanned and the first unambiguous match wins.
    """
    wanted = list(fields) if fields else [f for f in FIELDS]
    pages = dict(_page_texts(filing_id, str(db_path)))
    results: dict[str, dict] = {}
    for field in wanted:
        spec = FIELDS.get(field)
        if not spec:
            continue
        _statement, labels = spec
        special_hits = []
        if field in ('interest_expense', 'interest_income'):
            special_hits = _finance_component_hits(pages, sorted(pages), labels[0])
        elif field in ('dividend_per_10_shares', 'cash_dividends',
                       'cash_dividends_total', 'dividend_share_base'):
            special_hits = _dividend_hits(tuple(pages.items())).get(field, [])
        for hit in special_hits[:1]:
            results[field] = {
                'field': field, 'label': hit.get('label'), 'value': hit.get('current'),
                'page': hit.get('page'), 'filing_id': filing_id, 'match_mode': hit.get('mode'),
                'source_id': _source_for(filing_id, hit.get('page'),
                                         hit.get('row', ''), str(db_path), hit.get('mode')),
                'row': hit.get('row'), 'statement': hit.get('statement'),
                'unit': unit_for(field),
            }
        if field in results:
            continue
        for page in sorted(pages):
            for text, mode in _candidate_rows(pages[page].splitlines()):
                matched = _match(text, labels)
                if not matched:
                    continue
                label, numbers = matched
                results[field] = {
                    'field': field, 'label': label, 'value': numbers[0],
                    'page': page, 'filing_id': filing_id, 'match_mode': mode,
                    'source_id': _source_for(filing_id, page,
                                             ' '.join(text.split())[:160],
                                             str(db_path), mode),
                    'row': ' '.join(text.strip().split())[:160],
                    'statement': _statement, 'unit': unit_for(field),
                }
                break
            if field in results:
                break
    return results


QUARTER_KINDS = {1: 'q1', 2: 'q2', 3: 'q3', 4: 'q4'}


def load_quarter(company: str, year: int, quarter: int, db_path,
                 as_of: str | None = None) -> dict:
    """Load a quarterly filing and label it with its fiscal period."""
    kind = QUARTER_KINDS.get(int(quarter))
    if not kind:
        raise ValueError('quarter must be 1-4')
    payload = load_year(company, year, db_path, as_of, kind=kind)
    payload['kind'] = kind
    payload['quarter'] = int(quarter)
    payload['period_end'] = f'{int(year)}-{3 * int(quarter):02d}-' + \
        ('31' if quarter in (1, 4) else '30')
    payload['is_ytd'] = True
    return payload


def load_history(company: str, years, db_path, as_of: str | None = None) -> dict[int, dict]:
    return {int(year): load_year(company, int(year), db_path, as_of) for year in years}


_SHARE_CAPITAL = re.compile(r'总股本为\s*([\d,]+)\s*元')


def share_capital(company: str, db_path, as_of: str | None = None) -> dict:
    """Issued share capital from the latest annual report visible at the PIT.

    The fixed demo must not use the 2025 annual report's post-buyback share count
    when its PIT is 2025-03-30.  The note is parsed from the filing text and the
    filing id/page are retained as provenance.
    """
    with _connect(db_path) as db:
        if as_of:
            filing = db.execute('''SELECT * FROM filings WHERE company=? AND kind='annual'
                                    AND published_at<=? ORDER BY published_at DESC LIMIT 1''',
                                 (company, as_of)).fetchone()
        else:
            filing = db.execute('''SELECT * FROM filings WHERE company=? AND kind='annual'
                                    ORDER BY published_at DESC LIMIT 1''',
                                 (company,)).fetchone()
        if not filing:
            return {'shares': None, 'filing_id': None, 'published_at': None,
                    'page': None, 'source_id': None,
                    'reason': 'no annual filing visible at this PIT'}
        for row in db.execute("SELECT source_id,page,text FROM chunks WHERE filing_id=? "
                              "AND text LIKE '%总股本为%' ORDER BY page,source_id",
                              (filing['id'],)):
            match = _SHARE_CAPITAL.search(row['text'])
            if match:
                return {'shares': int(match.group(1).replace(',', '')),
                        'filing_id': filing['id'],
                        'published_at': filing['published_at'],
                        'page': row['page'], 'source_id': row['source_id'],
                        'reason': 'parsed from the annual report share-capital note'}
    return {'shares': None, 'filing_id': filing['id'],
            'published_at': filing['published_at'], 'page': None, 'source_id': None,
            'reason': 'share-capital note not parsable'}


def coverage_report(history: dict[int, dict]) -> dict:
    """Which model inputs are available, and which are genuinely missing.

    ``all_available`` is about fields required by the forecasting model. Newly
    extracted disclosure fields can be optional (for example a balance-sheet line
    that the company does not report); their absence is kept in
    ``missing_anywhere`` and ``optional_missing_anywhere`` but must not block the
    model review.
    """
    from . import completeness
    required = sorted(FIELDS)
    required_model = set(completeness.REQUIRED_FIELDS)
    per_year = {}
    for year, payload in history.items():
        per_year[year] = {'missing': sorted(payload['missing']),
                          'available': len(required) - len(payload['missing']),
                          'total': len(required),
                          'errors': payload['errors']}
    missing_anywhere = sorted({field for payload in history.values()
                               for field in payload['missing']})
    required_missing = sorted(set(missing_anywhere) & required_model)
    optional_missing = sorted(set(missing_anywhere) - required_model)
    return {'per_year': per_year, 'missing_anywhere': missing_anywhere,
            'required_missing_anywhere': required_missing,
            'optional_missing_anywhere': optional_missing,
            'required_fields': required,
            'all_available': not required_missing,
            'all_fields_available': not missing_anywhere}
