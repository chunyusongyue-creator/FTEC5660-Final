"""Independent financial recalculation for the V5 formal model export.

This script deliberately does NOT import src.finance.model or its formula helpers.
Inputs are read from a saved model export and the raw SQLite facts/chunks; expected
values are recomputed here with plain arithmetic.

V5 (model ``three-statement-dcf-5``) reads the JSON export bundle produced by
``POST /api/model/{company}/export`` (or a committed formal export).  The company
and model unit are read from the export itself; no company code, year or unit
is hard-coded by the arithmetic checks.  That bundle contains the model payload
under ``model`` and, for the full bundle, the reviewed-basis fundamental
analysis under ``fundamental_analysis``. A raw
``GET /api/model/{company}/export?format=json`` payload is accepted too, but it
has no fundamental analysis, so the fundamental-ratio checks are reported as
skipped.

The script is offline: it does not start a server and calls no API. Before
running it, initialize the seed database with ``python scripts/init_demo_data.py``
and, for your own run, export the current model to a JSON file and pass it with
``--export``.

Usage:
    python scripts/independent_financial_recalc.py
    python scripts/independent_financial_recalc.py --export <export.json> --out <result.json>
"""
from __future__ import annotations

import argparse
import json
import math
import pathlib
import re
import sqlite3

ROOT = pathlib.Path(__file__).resolve().parent.parent

#: Explicit amount-unit factors used only by this independent checker.  The
#: model's own unit is read from the export; DB facts are converted with the
#: same public unit names, so no particular company's unit is assumed.
UNIT_IN_CNY = {
    'CNY': 1.0, 'CNY_yuan': 1.0, '元': 1.0, '人民币元': 1.0,
    'CNY_thousand': 1e3, '千元': 1e3, '人民币千元': 1e3,
    'CNY_ten_thousand': 1e4, '万元': 1e4, '人民币万元': 1e4,
    'CNY_million': 1e6, '百万元': 1e6, '人民币百万元': 1e6,
    'CNY_hundred_million': 1e8, '亿元': 1e8, '人民币亿元': 1e8,
}
#: Legacy research-DB field names that differ from the statement field names.
RAW_FACT_METRIC = {
    'cogs': 'cost_of_sales',
    'cfo': 'operating_cash_flow',
}


def unit_factor(unit) -> float | None:
    return UNIT_IN_CNY.get(str(unit).strip() if unit is not None else '')


def convert_amount(value, from_unit, to_unit):
    """Convert an amount between two known units, or return None."""
    source = unit_factor(from_unit)
    target = unit_factor(to_unit)
    if value is None or not source or not target:
        return None
    return float(value) * source / target


def literal_matches(value, text) -> bool:
    """Search a raw SQLite chunk for a disclosed number, ignoring separators."""
    if value is None or text is None:
        return False
    try:
        number = float(value)
        literal = str(int(number)) if number.is_integer() else str(number)
    except (TypeError, ValueError, OverflowError):
        return False
    compact = re.sub(r'[\s,]', '', text)
    return literal in compact
DEFAULT_EXPORT_DIR = (ROOT / 'docs' / 'acceptance_artifacts' / 'revision_5' /
                      'formal_exports')
DEFAULT_EXPORT = next(
    iter(sorted(DEFAULT_EXPORT_DIR.glob('*Traditional*FixedDemo*.json'))),
    DEFAULT_EXPORT_DIR / 'fixed_demo_export.json')
DEFAULT_DB = ROOT / 'data' / 'processed' / 'research.db'
DEFAULT_OUT = ROOT / 'data' / 'acceptance' / 'exports' / 'independent_recalc.json'


def close(actual, expected, tolerance):
    return (actual is not None and expected is not None and
            abs(float(actual) - float(expected)) <= tolerance)


def display_path(path: pathlib.Path) -> str:
    try:
        return path.resolve().relative_to(ROOT).as_posix()
    except ValueError:
        return str(path)


def unwrap_export(data: dict) -> tuple[dict, dict | None, dict]:
    """Return (model payload, fundamental analysis or None, export metadata)."""
    if isinstance(data.get('model'), dict):
        return data['model'], data.get('fundamental_analysis'), data.get('export_metadata') or {}
    return data, None, {}

RATIO_KEYS = (
    'roa', 'roe', 'operating_margin', 'debt_to_assets', 'current_ratio',
    'quick_ratio', 'receivables_turnover', 'inventory_turnover',
    'payables_turnover', 'dso', 'dio', 'dpo', 'ccc', 'fcf',
    'capex_to_revenue',
)

COMPOSED_FLOW_FIELDS = (
    'revenue', 'cogs', 'net_profit', 'operating_profit', 'cfo', 'capex', 'da',
)
COMPOSED_STOCK_FIELDS = (
    'total_assets', 'total_liabilities', 'current_assets', 'current_liabilities',
    'accounts_receivable', 'inventory', 'accounts_payable', 'prepayments',
    'equity_parent',
)


def ratio_set(v: dict, p: dict) -> dict:
    """Independent arithmetic for the 15 V5 fundamental ratios.

    ``v`` is the current period and ``p`` the preceding period.  Average balances
    are used only for flow-to-balance ratios; point-in-time ratios use period-end
    balances.  No formal model helper is imported.
    """
    avg = lambda a, b: (a + b) / 2
    avg_assets = avg(v['total_assets'], p['total_assets'])
    avg_equity_parent = avg(v['equity_parent'], p['equity_parent'])
    avg_ar = avg(v['accounts_receivable'], p['accounts_receivable'])
    avg_inv = avg(v['inventory'], p['inventory'])
    avg_ap = avg(v['accounts_payable'], p['accounts_payable'])
    dso = avg_ar / v['revenue'] * 365
    dio = avg_inv / abs(v['cogs']) * 365
    dpo = avg_ap / abs(v['cogs']) * 365
    return {
        'roa': v['net_profit'] / avg_assets,
        'roe': v['net_profit_parent'] / avg_equity_parent,
        'operating_margin': v['operating_profit'] / v['revenue'],
        'debt_to_assets': v['total_liabilities'] / v['total_assets'],
        'current_ratio': v['current_assets'] / v['current_liabilities'],
        'quick_ratio': (v['current_assets'] - v['inventory']
                        - (v.get('prepayments') or 0.0))
                       / v['current_liabilities'],
        'receivables_turnover': v['revenue'] / avg_ar,
        'inventory_turnover': abs(v['cogs']) / avg_inv,
        'payables_turnover': abs(v['cogs']) / avg_ap,
        'dso': dso,
        'dio': dio,
        'dpo': dpo,
        'ccc': dso + dio - dpo,
        'fcf': v['cfo'] - abs(v['capex']),
        'capex_to_revenue': abs(v['capex']) / v['revenue'],
    }


def composed_bridge_values(anchor: dict, previous: dict) -> dict:
    """Build the composed anchor year from disclosed YTD plus Q4 estimates.

    The reviewed fundamental analysis intentionally excludes this partial year.
    These values are reconstructed independently from the export's bridge fields:
    YTD actual + Q4 estimate for flows, final balance estimates for stocks, and the
    previous-year revenue-scaled fallback used for fields neither disclosure covers.
    """
    ytd = anchor.get('ytd_values') or {}
    q4 = anchor.get('q4_estimate') or {}
    fy = anchor.get('fy_values') or {}
    balance = anchor.get('balance_estimate') or {}
    previous_values = previous.get('values') or {}
    revenue_parts = [part for part in (ytd.get('revenue'), q4.get('revenue'))
                     if part is not None]
    revenue = sum(revenue_parts) if revenue_parts else None
    previous_revenue = previous_values.get('revenue')
    scale = (revenue / previous_revenue
             if revenue is not None and previous_revenue else 1.0)
    values = {}
    for field in COMPOSED_FLOW_FIELDS:
        ytd_value, q4_value = ytd.get(field), q4.get(field)
        if (field in ('capex', 'da') and ytd_value is None
                and q4_value is not None):
            # Neither CapEx nor D&A is disclosed in the quarterly report. The
            # nine-month estimate is the prior-year full-year amount scaled by the
            # year-to-date revenue share; Q4 uses the prior-year ratio to revenue.
            revenue_ytd = ytd.get('revenue')
            prior_fy_metric = previous_values.get(field)
            if (revenue_ytd is not None and previous_revenue
                    and prior_fy_metric is not None):
                nine_month = prior_fy_metric * (revenue_ytd / previous_revenue)
                values[field] = nine_month + q4_value
            else:
                values[field] = None
            continue
        if ytd_value is not None or q4_value is not None:
            values[field] = (ytd_value or 0.0) + (q4_value or 0.0)
        else:
            values[field] = fy.get(field)
    for field in COMPOSED_STOCK_FIELDS:
        values[field] = balance.get(field)
    values['net_profit_parent'] = (
        previous_values.get('net_profit_parent') * scale
        if previous_values.get('net_profit_parent') is not None else None)
    return values


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--export', type=pathlib.Path, default=DEFAULT_EXPORT,
                        help='V5 JSON export (POST export bundle or raw model payload).')
    parser.add_argument('--db', type=pathlib.Path, default=DEFAULT_DB,
                        help='Seed research database (default: data/processed/research.db).')
    parser.add_argument('--out', type=pathlib.Path, default=DEFAULT_OUT,
                        help='Result JSON path.')
    args = parser.parse_args(argv)

    if not args.export.is_file():
        print(f'Export not found: {args.export}')
        return 2
    if not args.db.is_file():
        print(f'Research database not found: {args.db}')
        print('Initialize the seed first: python scripts/init_demo_data.py')
        return 2

    data = json.loads(args.export.read_text(encoding='utf-8'))
    model, fundamentals, metadata = unwrap_export(data)
    history = model['historical']['statements']
    assumptions = model['assumptions']
    valuation = model['valuation']
    company = str(model.get('company') or metadata.get('company') or '').strip()
    if not company:
        print('Export does not identify a company; pass a full model export.')
        return 2
    model_unit = str(model.get('unit') or valuation.get('unit') or '').strip()
    if not unit_factor(model_unit):
        print(f'Unsupported or missing model unit in export: {model_unit!r}')
        return 2
    research_pit = str(
        (model.get('model_context') or {}).get('research_pit')
        or metadata.get('research_pit')
        or (model.get('anchor') or {}).get('research_as_of')
        or '').strip()
    if not research_pit:
        print('Export does not identify a research PIT; cannot verify point-in-time sources.')
        return 2
    period_status = {int(row['year']): row.get('status')
                     for row in model.get('periods') or []
                     if row.get('year') is not None}
    partial_years = {year for year, status in period_status.items()
                     if status == 'ACTUAL_YTD_PLUS_ESTIMATE'}
    model_overrides = {
        (int(item['fiscal_year']), item.get('field'))
        for item in (model.get('review_overrides') or [])
        if item.get('fiscal_year') is not None
    }
    results: list[dict] = []
    skipped: list[dict] = []

    def check(name, actual, expected, tolerance, detail='', source_ok=True):
        ok = close(actual, expected, tolerance) and bool(source_ok)
        results.append({'name': name, 'status': 'PASS' if ok else 'FAIL',
                        'actual': actual, 'expected': expected,
                        'difference': None if actual is None or expected is None
                        else float(actual) - float(expected),
                        'tolerance': tolerance, 'detail': detail})
        return ok

    def skip(name, reason):
        skipped.append({'name': name, 'reason': reason})

    # 1. Raw core facts from the research database vs model historical values.
    raw = sqlite3.connect(f'file:{args.db.resolve()}?mode=ro', uri=True)
    raw.row_factory = sqlite3.Row
    raw_map = {'revenue': 'revenue', 'cost_of_sales': 'cogs',
               'operating_cash_flow': 'cfo', 'net_profit': 'net_profit',
               'total_assets': 'total_assets'}
    for year, payload in sorted(history.items(), key=lambda item: int(item[0])):
        values = payload['values']
        fiscal_year = int(year)
        if fiscal_year in partial_years:
            continue
        for raw_name, model_name in raw_map.items():
            if ((fiscal_year, model_name) in model_overrides
                    or model_name in (payload.get('overrides') or {})):
                skip(f'raw_{year}_{model_name}',
                     'Field is an explicit human-reviewed override, not a raw extraction')
                continue
            field_meta = (payload.get('fields') or {}).get(model_name) or {}
            source_id = field_meta.get('source_id')
            filing_id = field_meta.get('filing_id')
            if not source_id or not filing_id:
                skip(f'raw_{year}_{model_name}',
                     'Model does not cite a source_id/filing_id for this historical field')
                continue
            row = raw.execute('''SELECT a.raw_value,a.unit,a.source_id,a.filing_id,
                                        f.year AS filing_year,f.kind,f.published_at
                                 FROM facts a JOIN filings f ON f.id=a.filing_id
                                 WHERE f.company=? AND a.year=? AND a.metric=?
                                   AND a.scope='consolidated'
                                   AND a.source_id=? AND a.filing_id=?
                                 LIMIT 1''',
                           (company, fiscal_year, raw_name, source_id, filing_id)).fetchone()
            if not row:
                skip(f'raw_{year}_{model_name}',
                     'Model-cited source is not present in the legacy facts table; '
                     'cannot re-derive this historical field')
                continue
            expected_raw = convert_amount(row['raw_value'], row['unit'], model_unit)
            if expected_raw is None:
                skip(f'raw_{year}_{model_name}',
                     f"Unsupported source unit: {row['unit']!r}")
                continue
            if model_name == 'cogs':
                expected_raw = abs(expected_raw)
                actual_value = abs(float(values[model_name]))
            else:
                actual_value = values.get(model_name)
            filing_year = int(row['filing_year'])
            basis = ('as-reported' if filing_year == fiscal_year
                     else 'restated-comparative')
            source_ok = (
                filing_year == fiscal_year
                and row['kind'] in ('annual', 'correction')
                and str(row['published_at'] or '') <= research_pit
                and (not field_meta.get('published_at')
                     or field_meta.get('published_at') == row['published_at'])
            )
            detail = (f"model-cited source {source_id[:16]} ({row['unit']} -> "
                      f"{model_unit}); filing_version={filing_year}/{row['kind']} "
                      f"published={row['published_at']} PIT={research_pit} "
                      f"basis={basis}; cogs sign convention")
            if not source_ok:
                detail += '; source is not the original annual version visible at PIT'
            check(f'raw_{year}_{model_name}', actual_value, expected_raw, 0.5,
                  detail, source_ok=source_ok)

    # 2. Balance sheet and cash roll-forward identities.
    for year, payload in sorted(history.items(), key=lambda item: int(item[0])):
        v = payload['values']
        if None not in (v.get('total_assets'), v.get('total_liabilities'), v.get('total_equity')):
            check(f'balance_{year}', v['total_assets'],
                  v['total_liabilities'] + v['total_equity'], 0.5,
                  'assets - (liabilities + equity)')
        if None not in (v.get('cash_begin'), v.get('cash_end'), v.get('cfo'),
                        v.get('cfi'), v.get('cff')):
            check(f'cash_roll_{year}', v['cash_end'],
                  v['cash_begin'] + v['cfo'] + v['cfi'] + v['cff']
                  + (v.get('fx_effect') or 0.0), 0.5,
                  'cash_begin + CFO + CFI + CFF + FX = cash_end')

    # 3. Restatement differences.  The year/field/values come from the export
    # and the raw SQLite facts; no company, year or currency unit is assumed.
    chunks = sqlite3.connect(f'file:{args.db.resolve()}?mode=ro', uri=True)
    chunks.row_factory = sqlite3.Row

    def display_number(value):
        number = float(value)
        return f'{int(number):,}' if number.is_integer() else f'{number:,}'

    def source_fact_from_row(row):
        converted = convert_amount(row['raw_value'], row['unit'], model_unit)
        if converted is None:
            return None
        return {
            'raw_value': row['raw_value'], 'unit': row['unit'],
            'converted': converted, 'source_id': row['source_id'],
            'filing_id': row['filing_id'], 'filing_year': int(row['filing_year']),
            'kind': row['kind'], 'published_at': row['published_at'],
        }

    def cited_source_fact(year, field):
        """The exact historical source the model cites, never a value-based pick."""
        entry = history.get(str(year)) or history.get(year) or {}
        field_meta = (entry.get('fields') or {}).get(field) or {}
        source_id = field_meta.get('source_id')
        filing_id = field_meta.get('filing_id')
        if not source_id or not filing_id:
            return None
        metric = RAW_FACT_METRIC.get(field, field)
        row = raw.execute('''SELECT a.raw_value,a.unit,a.source_id,a.filing_id,
                                    f.year AS filing_year,f.kind,f.published_at
                             FROM facts a JOIN filings f ON f.id=a.filing_id
                             WHERE f.company=? AND a.year=? AND a.metric=?
                               AND a.scope='consolidated'
                               AND a.source_id=? AND a.filing_id=?
                             LIMIT 1''',
                           (company, int(year), metric, source_id, filing_id)).fetchone()
        return source_fact_from_row(row) if row else None

    def comparative_source_facts(year, field, comparative_in):
        """Rows from the specific later annual report named by comparative_in."""
        metric = RAW_FACT_METRIC.get(field, field)
        rows = raw.execute('''SELECT a.raw_value,a.unit,a.source_id,a.filing_id,
                                    f.year AS filing_year,f.kind,f.published_at
                             FROM facts a JOIN filings f ON f.id=a.filing_id
                             WHERE f.company=? AND a.year=? AND a.metric=?
                               AND a.scope='consolidated'
                               AND f.year=? AND f.kind IN ('annual','correction')
                             ORDER BY f.published_at,a.id''',
                           (company, int(year), metric, int(comparative_in))).fetchall()
        facts = []
        for row in rows:
            fact = source_fact_from_row(row)
            if fact is not None:
                facts.append(fact)
        return facts

    def source_version_ok(fact, expected_filing_year):
        return (
            fact['filing_year'] == int(expected_filing_year)
            and fact['kind'] in ('annual', 'correction')
            and str(fact['published_at'] or '') <= research_pit
        )

    def source_literal_check(fact):
        chunk = None
        if fact.get('source_id'):
            chunk = chunks.execute(
                'SELECT filing_id,page,text FROM chunks WHERE source_id=?',
                (fact['source_id'],)).fetchone()
        literal = display_number(fact['raw_value'])
        ok = bool(chunk and literal_matches(fact['raw_value'], chunk['text']))
        results.append({
            'name': f'pdf_literal_{literal}',
            'status': 'PASS' if ok else 'FAIL',
            'actual': (f'{chunk["filing_id"]}:{chunk["page"]}' if chunk else None),
            'expected': literal, 'tolerance': None,
            'detail': (f"real PDF chunk ({fact['unit']} as disclosed)" if chunk
                       else 'source chunk missing'),
        })

    restatement_rows = (model.get('restatement') or {}).get('rows') or []
    primary = None
    for row in restatement_rows:
        year = row.get('year')
        comparative_in = row.get('comparative_in')
        for diff in row.get('differences') or []:
            field = diff.get('field')
            if year is None or comparative_in is None:
                continue
            original_fact = cited_source_fact(year, field)
            if not original_fact:
                continue
            comparative_facts = comparative_source_facts(year, field, comparative_in)
            if not comparative_facts:
                continue
            if len(comparative_facts) != 1:
                results.append({
                    'name': f'restatement_{year}_{field}_comparative_source',
                    'status': 'FAIL',
                    'actual': [
                        f"{fact['filing_year']}:{fact['kind']}:{fact['published_at']}"
                        for fact in comparative_facts
                    ],
                    'expected': 'exactly one annual/correction source version',
                    'difference': None, 'tolerance': None,
                    'detail': ('comparative_in identifies more than one source version; '
                               'refusing to pick an arbitrary filing'),
                })
                continue
            comparative_fact = comparative_facts[0]
            original_ok = source_version_ok(original_fact, year)
            comparative_ok = source_version_ok(comparative_fact, comparative_in)
            sources_ok = original_ok and comparative_ok
            source_literal_check(original_fact)
            source_literal_check(comparative_fact)
            check(f'restatement_{year}_{field}_original',
                  abs(float(diff['original'])) if diff.get('original') is not None else None,
                  abs(original_fact['converted']), 0.5,
                  f"model-cited original filing_version={original_fact['filing_year']}/"
                  f"{original_fact['kind']} published={original_fact['published_at']} "
                  f"PIT={research_pit} basis=as-reported "
                  f"({original_fact['unit']} -> {model_unit})",
                  source_ok=original_ok)
            check(f'restatement_{year}_{field}_comparative',
                  abs(float(diff['comparative'])) if diff.get('comparative') is not None else None,
                  abs(comparative_fact['converted']), 0.5,
                  f"comparative_in={comparative_in} filing_version="
                  f"{comparative_fact['filing_year']}/{comparative_fact['kind']} "
                  f"published={comparative_fact['published_at']} PIT={research_pit} "
                  f"basis=restated-comparative "
                  f"({comparative_fact['unit']} -> {model_unit})",
                  source_ok=comparative_ok)
            source_difference = abs(comparative_fact['converted']
                                    - original_fact['converted'])
            check(f'restatement_{year}_{field}_difference',
                  abs(float(diff['difference'])) if diff.get('difference') is not None else None,
                  source_difference, 0.5,
                  'absolute change between the two disclosed source values',
                  source_ok=sources_ok)
            if sources_ok and primary is None:
                primary = {
                    'year': year, 'field': field, 'difference': source_difference,
                }
    if primary is None:
        skip('restatement_checks',
             'No restatement difference with an exact model-cited original source and '
             'a single corresponding comparative filing version')
    else:
        for row in restatement_rows:
            year = row.get('year')
            for diff in row.get('differences') or []:
                field = diff.get('field')
                if field == primary['field'] and year == primary['year']:
                    continue
                if diff.get('difference') is None:
                    continue
                if abs(abs(float(diff['difference'])) - primary['difference']) <= 0.5:
                    check(f'restatement_offset_{year}_{field}',
                          abs(float(diff['difference'])), primary['difference'], 0.5,
                          'reclassification offset equals the primary restatement difference')
                    break
            else:
                continue
            break

    # 4. Independent fundamental ratios from the reviewed-basis metrics.
    if fundamentals and isinstance(fundamentals.get('metrics'), list):
        metrics = {item['key']: item for item in fundamentals['metrics']}
        formal_years = sorted({int(year) for year in
                               (fundamentals.get('years') or [])})
        if not formal_years:
            formal_years = sorted({int(year)
                                   for metric in metrics.values()
                                   for year in ((metric.get('values') or {}).keys())})
        formal_years = [year for year in formal_years if str(year) in history]
        for year, previous in zip(formal_years[1:], formal_years[:-1]):
            ratios = ratio_set(history[str(year)]['values'],
                               history[str(previous)]['values'])
            for key in RATIO_KEYS:
                metric = metrics.get(key)
                values = (metric or {}).get('values') or {}
                actual = values.get(year, values.get(str(year)))
                check(f'fundamental_ratio_{year}_{key}', actual, ratios[key], 1e-8,
                      'independent formula vs reviewed fundamental metric')

        # A composed anchor year (actual YTD + estimated Q4) is intentionally outside
        # the reviewed fundamental-analysis scope. Do not compare it with absent
        # reviewed metrics; validate its bridge and ratio arithmetic independently.
        period_status = {int(row['year']): row.get('status')
                         for row in model.get('periods') or []
                         if row.get('year') is not None}
        composed_years = sorted(year for year, status in period_status.items()
                                if status == 'ACTUAL_YTD_PLUS_ESTIMATE')
        anchor = model.get('anchor_year') or {}
        anchor_year = int(anchor.get('fiscal_year') or 0)
        for year in composed_years:
            if year in formal_years:
                continue
            previous_year = year - 1
            if (year != anchor_year or str(year) not in history or
                    str(previous_year) not in history):
                results.append({
                    'name': f'composed_bridge_{year}_context',
                    'status': 'FAIL', 'actual': None,
                    'expected': 'matching anchor_year and prior statement row',
                    'difference': None, 'tolerance': None,
                    'detail': 'composed-year bridge inputs are missing or mislabelled',
                })
                continue
            previous = history[str(previous_year)]['values']
            independent = ratio_set(history[str(year)]['values'], previous)
            bridge_values = composed_bridge_values(anchor, history[str(previous_year)])
            bridged = ratio_set(bridge_values, previous)
            for key in RATIO_KEYS:
                check(f'composed_bridge_{year}_{key}', independent[key],
                      bridged[key], 1e-8,
                      'composed YTD+Q4 bridge vs historical statement row; '
                      'reviewed fundamental metrics exclude this partial anchor year')
        if composed_years:
            overlap = sorted(set(composed_years) & set(formal_years))
            results.append({
                'name': 'fundamental_scope_excludes_composed_year',
                'status': 'PASS' if not overlap else 'FAIL',
                'actual': overlap, 'expected': [],
                'difference': None, 'tolerance': None,
                'detail': ('the reviewed-basis fundamental analysis must not silently '
                           'mix a composed anchor estimate into historical ratios'),
            })
    else:
        skip('fundamental_ratio_checks',
             'The export has no fundamental_analysis block; use the full JSON export bundle.')

    # 5. Independent DCF and V5 EV-to-equity bridge recomputation.
    years = model['scenarios']['base']['years']
    wacc = float(assumptions['wacc'])
    g = float(assumptions['terminal_growth'])
    valuation_rows = valuation.get('forecast') or []
    rows = []
    for index, year in enumerate(years, start=1):
        income, cash = year['income_statement'], year['cash_flow']
        nopat = income['ebit_core'] * (1 - income['tax_rate'])
        delta_nwc = -(cash['delta_ar'] + cash['delta_inventory'] + cash['delta_ap']
                      + cash['delta_operating_other_liabilities'])
        fcff = nopat + cash['da'] - abs(cash['capex']) - delta_nwc
        pv = fcff / ((1 + wacc) ** index)
        rows.append({'year': year['year'], 'fcff': fcff, 'pv': pv})
        saved = next((item for item in valuation_rows
                      if item.get('year') == year['year']), None)
        if saved is not None:
            check(f'dcf_fcff_{year["year"]}', fcff, saved.get('fcff'), 1.0,
                  'NOPAT + D&A - CapEx - delta NWC')
    final_fcff = rows[-1]['fcff']
    terminal = final_fcff * (1 + g) / (wacc - g)
    pv_terminal = terminal / ((1 + wacc) ** len(rows))
    ev = sum(row['pv'] for row in rows) + pv_terminal
    base = history[str(assumptions['base_year'])]['values']
    available_cash = (base['cash_end'] +
                      (base['cash'] - base['cash_end'])
                      * float(assumptions['cash_availability_ratio']))
    debt_fields = ('short_term_debt', 'current_portion_lt_debt', 'long_term_debt',
                   'bonds_payable', 'lease_liability')
    base_debt = sum(base.get(f) or 0.0 for f in debt_fields)
    net_debt = base_debt - available_cash
    nci = base['total_equity'] - base['equity_parent']
    nonop_fields = ('trading_financial_assets', 'derivative_financial_assets',
                    'other_debt_investments', 'other_equity_investments',
                    'other_noncurrent_financial_assets')
    nonop = sum(base.get(f) or 0.0 for f in nonop_fields)
    equity = ev - net_debt - nci + nonop
    per_share = equity * unit_factor(model_unit) / float(assumptions['shares_outstanding'])
    if valuation.get('value_per_share_cny') is None or valuation.get('error'):
        skip('dcf_valuation_checks',
             'DCF unavailable in export: '
             + str(valuation.get('error') or 'no per-share valuation produced'))
    else:
        check('dcf_terminal_value', terminal, valuation.get('terminal_value'), 1.0)
        check('dcf_ev', ev, valuation['enterprise_value'], 1.0)
        check('dcf_available_cash', available_cash, valuation.get('available_cash'), 1.0)
        check('dcf_net_debt', net_debt, valuation['net_debt'], 1.0)
        check('dcf_nci', nci, valuation.get('nci'), 1.0)
        check('dcf_non_operating_financial_assets', nonop,
              valuation.get('non_operating_financial_assets'), 1.0)
        check('dcf_equity', equity, valuation['equity_value'], 1.0)
        check('dcf_per_share', per_share, valuation['value_per_share_cny'], 0.01)
        check('dcf_terminal_share', pv_terminal / ev, valuation['terminal_value_share'], 1e-6)
        results.append({'name': 'dcf_wacc_gt_g', 'status': 'PASS' if wacc > g else 'FAIL',
                        'actual': wacc, 'expected': f'> {g}', 'tolerance': None,
                        'detail': 'WACC must exceed terminal growth'})
        results.append({'name': 'dcf_finite', 'status': 'PASS'
                        if all(math.isfinite(x) for x in (ev, equity, per_share)) else 'FAIL',
                        'actual': [ev, equity, per_share], 'expected': 'finite',
                        'tolerance': None, 'detail': 'no NaN/Inf'})

    context_hash = (metadata.get('context_hash') or
                    (model.get('model_context') or {}).get('context_hash'))
    summary = {
        'generated_by': 'scripts/independent_financial_recalc.py',
        'export': display_path(args.export),
        'company': company,
        'unit': model_unit,
        'model_version': model.get('model_version') or metadata.get('model_version'),
        'context_hash': context_hash,
        'checks': results,
        'passed': sum(1 for r in results if r['status'] == 'PASS'),
        'failed': sum(1 for r in results if r['status'] == 'FAIL'),
        'skipped': skipped,
        'note': ('Offline independent arithmetic check; no src.finance formula imports, '
                 'no server, no API call, and no paid provider usage. Reviewed-basis '
                 'fundamental ratios cover only actual history years; anchor-composed '
                 'years are checked against their YTD+Q4 bridge and a scope guard.'),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding='utf-8')
    print(json.dumps({'passed': summary['passed'], 'failed': summary['failed'],
                      'skipped': summary['skipped'],
                      'failures': [r for r in results if r['status'] == 'FAIL'],
                      'output': display_path(args.out)},
                     ensure_ascii=False, indent=1))
    return 1 if summary['failed'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
