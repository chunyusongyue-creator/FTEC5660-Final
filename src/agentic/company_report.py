"""Evidence-linked whole-company financial report and conservative error screening.

Deterministic computations only: no LLM may certify a financial-statement error.
Each source is subject to the same point-in-time and workspace database boundary
as the original Agent tools. An anomaly is NOT an accounting error.
"""
from __future__ import annotations

from typing import Any
from . import fact_resolver, finance

METRIC_LABELS = {
    'revenue': 'Revenue', 'operating_cash_flow': 'Operating cash flow',
    'accounts_receivable': 'Accounts receivable', 'inventory': 'Inventory',
    'cost_of_sales': 'Cost of sales', 'net_profit': 'Net profit',
    'total_assets': 'Total assets',
}


def _ratio(numerator, denominator):
    if numerator is None or denominator is None or denominator == 0:
        return None
    return finance.round_num(numerator / denominator)


def _difference(a, b):
    if a is None or b is None:
        return None
    return finance.round_num(b - a)


def _fact_ref(r):
    if not r:
        return None
    return {k: r.get(k) for k in ('id', 'filing_id', 'source_id', 'metric',
       'year', 'report_year', 'page', 'scope', 'value', 'raw_value', 'unit', 'published_at')}


def _year_data(company: str, year: int, cutoff: str, path):
    """Do not merge corrected and original figures from different scopes or filings."""
    p = finance.period_facts(company, year, cutoff, path=path)
    values = {m: (p['facts'].get((year, m)) or {}).get('value') for m in finance.METRICS}
    prior = {m: (p['facts'].get((year-1, m)) or {}).get('value') for m in finance.METRICS}
    rev, costs = values['revenue'], values['cost_of_sales']
    cflow, profit = values['operating_cash_flow'], values['net_profit']
    inv_a, inv_b = prior['inventory'], values['inventory']
    avg_inv = None if inv_a is None or inv_b is None else (inv_a + inv_b) / 2
    turnover = _ratio(costs, avg_inv)
    ratios = {
        'gross_margin': _ratio(rev-costs, rev) if rev is not None and costs is not None else None,
        'net_margin': _ratio(profit, rev),
        'cash_to_revenue': _ratio(cflow, rev),
        'cash_to_net_profit': _ratio(cflow, profit),
        'receivables_to_revenue': _ratio(values['accounts_receivable'], rev),
        'inventory_to_revenue': _ratio(values['inventory'], rev),
        'inventory_turnover': turnover,
        'inventory_days': _ratio(365.0, turnover),
        # These are indicative balance/annual-flow ratios, not exact DSO or DIO.
    }
    growth = {m: finance.round_num(finance.safe_growth(prior[m], values[m])) for m in finance.METRICS}
    return {
        'year': year,
        'filing_id': (p['filing'] or {}).get('id'),
        'filing_kind': (p['filing'] or {}).get('kind'),
        'filing_date': (p['filing'] or {}).get('published_at'),
        'values_cny': values,
        'growth': growth,
        'ratios': ratios,
        'sources': {m: _fact_ref(p['facts'].get((year, m))) for m in finance.METRICS},
        'missing_metrics': [m for m, v in values.items() if v is None],
    }


def _peer_table(year: int, cutoff: str, path):
    rows = [_year_data(c, year, cutoff, path) for c in finance.COMPANIES]
    return [{
        'company': c,
        'company_name': finance.company_name(c),
        'year': year,
        'filing_date': r['filing_date'],
        'revenue_cny': r['values_cny']['revenue'],
        'net_margin': r['ratios']['net_margin'],
        'cash_to_revenue': r['ratios']['cash_to_revenue'],
        'receivables_to_revenue': r['ratios']['receivables_to_revenue'],
        'inventory_days': r['ratios']['inventory_days'],
    } for c, r in zip(finance.COMPANIES, rows)]


def _literal_in_source(raw: Any, text: str) -> bool:
    # Exact raw integer text is independently linked, without claiming manual audit.
    if raw is None:
        return False
    try:
        literal = str(int(raw)) if float(raw).is_integer() else str(raw)
    except (ValueError, TypeError, OverflowError):
        return False
    return literal in text.replace(',', '').replace(' ', '').replace('\n', '').replace('\u3000', '')


def _audit(company: str, years: list[dict], cutoff: str, path, full_facts=None):
    checks = []
    sources = []
    for row in years:
        y = row['year']
        if not row['filing_id']:
            checks.append({'id': f'missing_report_{y}', 'category': 'MISSING_DISCLOSURE',
                'status': 'NOT_TESTABLE', 'year': y,
                'description': f'No annual filing visible by {cutoff} for reporting year {y}.',
                'source_ids': [], 'assessment': 'No error conclusion can be drawn.'})
            continue
        for metric in finance.METRICS:
            source = row['sources'][metric]
            if source is None:
                checks.append({'id': f'missing_fact_{y}_{metric}', 'category': 'DATA_COVERAGE',
                    'status': 'NOT_TESTABLE', 'year': y,
                    'description': f'{metric} is not available in the selected consolidated filing.',
                    'source_ids': [], 'assessment': 'Inability to test is not proof of an error.'})
                continue
            excerpt = finance.source_evidence(source['source_id'], company, cutoff, path)
            linked = bool(excerpt and excerpt['filing_id'] == source['filing_id'])
            literal = linked and _literal_in_source(source['raw_value'], excerpt['text'])
            if not linked or not literal:
                checks.append({'id': f'raw_link_{y}_{metric}', 'category': 'EXTRACTION_PROVENANCE',
                    'status': 'NEEDS_SOURCE_REVIEW', 'year': y,
                    'description': f'{metric}: extracted value could not be re-matched to the indexed original text.',
                    'source_ids': [source['source_id']],
                    'assessment': 'Possible extraction/linking issue; not a confirmed reporting error.'})
            sources.append(source)
        v = row['values_cny']
        if v['revenue'] is not None and v['cost_of_sales'] is not None and v['cost_of_sales'] > v['revenue']:
            checks.append({'id': f'negative_gross_profit_{y}', 'category': 'ECONOMIC_ANOMALY',
                'status': 'REVIEW_REQUIRED', 'year': y,
                'description': 'Cost of sales exceeds revenue; negative gross profit may be economically valid.',
                'source_ids': [row['sources'][m]['source_id'] for m in ('revenue', 'cost_of_sales') if row['sources'][m]],
                'assessment': 'Investigate business conditions; do not classify as accounting error.'})
    # Compare ALL visible versions of each available metric and fiscal year,
    # not just ratios that happened to trigger an alert.
    for financial_year in range(2023, max(x['year'] for x in years)+1):
        for metric in finance.METRICS:
            comp = finance.compare_versions(company, metric, financial_year, cutoff, path)
            for index, item in enumerate(comp['comparisons']):
                if item['status'] == 'MATCH':
                    continue
                checks.append({'id': f'version_{financial_year}_{metric}_{index}',
                    'category': 'DISCLOSURE_VERSION_DIFFERENCE', 'status': 'REVIEW_REQUIRED',
                    'year': financial_year,
                    'description': f'{metric} in fiscal {financial_year} differs between published filings.',
                    'source_ids': [item['before']['source_id'], item['after']['source_id']],
                    'comparison': item,
                    'assessment': 'Check restatement, scope, accounting policy, and correction notice before labeling an error.'})
    # Full statement layer: balance-sheet and cash-flow identities are testable now.
    # The seven indexed metrics were never sufficient, but they are not the only data
    # available: statements.py extracts the complete consolidated statements.
    if full_facts is None:
        try:
            full_facts = fact_resolver.resolve(
                company, cutoff, [row['year'] for row in years], path=path)
        except Exception as exc:  # pragma: no cover - defensive
            full_facts = {'periods': [], 'error': str(exc)[:200]}
    checks.extend(fact_resolver.reconciliation_from_resolved(full_facts))
    # The operating-cash-flow reconciliation IS testable from the filing text.
    try:
        from . import reconciliation
        cash_flow = reconciliation.cashflow_reconciliation(
            company, years[-1]['year'], cutoff, path)
    except Exception as exc:  # pragma: no cover - defensive
        cash_flow = {'status': 'NOT_TESTABLE', 'detail': str(exc)[:200]}
    if cash_flow.get('status') == 'VERIFIED_TABLE':
        checks.append({'id': 'cash_flow_reconciliation', 'category': 'CASH_FLOW_RECONCILIATION',
            'status': 'PASS', 'year': years[-1]['year'],
            'description': 'Indirect-method reconciliation of net profit to operating cash flow '
                           'sums to the reported operating cash flow.',
            'source_ids': [cash_flow.get('source_id')],
            'assessment': 'Line-item arithmetic verified against the filing text; the underlying '
                          'cash movements are management-prepared and not audited here.'})
    elif cash_flow.get('status') == 'UNVERIFIED_TABLE':
        checks.append({'id': 'cash_flow_reconciliation', 'category': 'CASH_FLOW_RECONCILIATION',
            'status': 'REVIEW_REQUIRED', 'year': years[-1]['year'],
            'description': 'The indirect-method reconciliation does not sum to the reported '
                           'operating cash flow as parsed.',
            'source_ids': [cash_flow.get('source_id')],
            'assessment': 'Possible parsing/order issue or a genuine inconsistency; requires '
                          'human inspection of the original page.'})
    else:
        checks.append({'id': 'cash_flow_reconciliation', 'category': 'CASH_FLOW_RECONCILIATION',
            'status': 'NOT_TESTABLE', 'year': years[-1]['year'],
            'description': 'No parsable indirect-method cash-flow reconciliation is visible.',
            'source_ids': [], 'assessment': 'Inability to test is not proof of an error.'})
    count = lambda status: sum(x['status'] == status for x in checks)
    return {
        'checks': checks,
        'review_required_count': count('REVIEW_REQUIRED'),
        'source_review_count': count('NEEDS_SOURCE_REVIEW'),
        'not_testable_count': count('NOT_TESTABLE'),
        'pass_count': count('PASS'),
        'confirmed_reporting_errors': 0,
        'error_conclusion': 'No confirmed accounting error was established by the implemented tests. This is not an audit opinion.',
        'source_index': list({(s['source_id'], s['filing_id']): s for s in sources}.values()),
        'cash_flow_reconciliation': cash_flow,
    }


def _narrative(current: dict, peers: list[dict], audit: dict) -> list[dict]:
    """Source-grounded descriptive sentences, never causal or fraud conclusions."""
    v=current['values_cny']; g=current['growth']; r=current['ratios']
    def amount(n):return 'not available' if n is None else f'{n / 1e9:,.2f} CNY bn'
    def percentage(n):return 'not available' if n is None else f'{n * 100:+.2f}%'
    sections=[
      {'category':'financial_performance','summary':
        f"Revenue was {amount(v['revenue'])} with same-filing comparative growth of {percentage(g['revenue'])}; "
        f"net profit was {amount(v['net_profit'])} with growth of {percentage(g['net_profit'])}. "
        'The amounts reflect consolidated reporting and are machine extracted.'},
      {'category':'profitability','summary':
        f"Gross margin was {percentage(r['gross_margin'])} and net margin was {percentage(r['net_margin'])}. "
        'Margins are ratios calculated from extracted figures, not audited assertions about profit quality.'},
      {'category':'cash_flow','summary':
        f"Operating cash flow was {amount(v['operating_cash_flow'])} with comparative growth of "
        f"{percentage(g['operating_cash_flow'])}; cash flow/revenue was {percentage(r['cash_to_revenue'])}. "
        'A divergence from earnings may be normal or problematic and needs original-note investigation.'},
      {'category':'working_capital','summary':
        f"Year-end receivables/revenue was {percentage(r['receivables_to_revenue'])}; "
        f"inventory/revenue was {percentage(r['inventory_to_revenue'])}. "
        'Inventory turnover uses average current and comparative inventory when available.'},
    ]
    comparable=[p for p in peers if p['revenue_cny'] is not None and p['net_margin'] is not None]
    if comparable:
        med=sorted(p['net_margin'] for p in comparable)[len(comparable)//2]
        sections.append({'category':'peer_comparison','summary':
          f"The displayed three-company sample has a median net margin of {percentage(med)} "
          f"(based on {len(comparable)} available peers). It is descriptive, not sector-wide benchmarking."})
    sections.append({'category':'potential_errors','summary':
      f"Automated checks identified {audit['review_required_count']} accounting/economic review candidates "
      f"and {audit['source_review_count']} source-extraction review items; "
      f"{audit['not_testable_count']} checks cannot be completed with current data. "
      'No confirmed accounting error is established.'})
    return sections


def build(company: str, year: int, as_of_date: str, path=finance.DATA_DB):
    if company not in finance.COMPANIES:
        raise ValueError('Unsupported company')
    if year not in (2023, 2024, 2025):
        raise ValueError('Unsupported reporting year')
    finance.check_date(as_of_date)
    years = [_year_data(company, y, as_of_date, path) for y in range(2023, year+1)]
    current = years[-1]
    peers = _peer_table(year, as_of_date, path)
    full_facts = fact_resolver.resolve(
        company, as_of_date, [row['year'] for row in years], path=path)
    ratio_analysis = fact_resolver.financial_ratios(
        company, as_of_date, [row['year'] for row in years], path=path)
    audit = _audit(company, years, as_of_date, path, full_facts=full_facts)
    screen = finance.screen(company, year, as_of_date, path=path)
    flags = [r for r in screen['rules'] if r['status'] == 'REVIEW_REQUIRED']
    missing = [f'{y["year"]}: {", ".join(y["missing_metrics"])}' for y in years if y['missing_metrics']]
    key = current['values_cny']
    disclosure_differences = [c for c in audit['checks']
                              if c['category'] == 'DISCLOSURE_VERSION_DIFFERENCE']
    formal_reconciliation = [c for c in audit['checks']
                             if c['category'] == 'FORMAL_RECONCILIATION']
    sections = [
      {'id': 'financial_performance', 'title': 'Revenue and profit performance',
       'metrics': ['revenue','net_profit','cost_of_sales','total_assets'],
       'statement': 'Compare revenue/profit levels, growth and gross/net margins using original consolidated figures.'},
      {'id': 'cash_flow', 'title': 'Cash conversion and earnings quality',
       'metrics': ['operating_cash_flow','net_profit','revenue'],
       'statement': 'Cash conversion is a descriptive ratio, not a finding of manipulation.'},
      {'id': 'working_capital', 'title': 'Receivables and inventory',
       'metrics': ['accounts_receivable','inventory','cost_of_sales','revenue'],
       'statement': 'Review receivables/revenue and approximate inventory days; examine notes for business causes.'},
      {'id': 'peer_comparison', 'title': 'Peer benchmark',
       'metrics': ['revenue','net_profit'],
       'statement': 'These three companies are illustrative peers, not a risk-adjusted matched control group.'},
      {'id': 'error_detection', 'title': 'Potential reporting errors and inconsistencies',
       'metrics': [],
       'statement': 'Cross-version differences and extraction issues are review candidates, not confirmed misstatements.'},
    ]
    return {
      'report_type': 'COMPANY_FINANCIAL_ANALYSIS_AND_ERROR_REVIEW',
      'company': company, 'company_name': finance.company_name(company),
      'year': year, 'as_of_date': as_of_date, 'reporting_scope': 'consolidated',
      'data_status': 'PARTIAL' if missing or not current['filing_id'] else 'AVAILABLE_WITH_SOURCE_VERIFICATION_LIMITS',
      'periods': years, 'current': current, 'peer_benchmark': peers,
      # Unified read layer: the complete statement extraction, not just seven metrics.
      'full_statements': full_facts,
      'fact_coverage': full_facts.get('coverage'),
      'restatements': full_facts.get('restatements') or [],
      'ratio_analysis': ratio_analysis,
      'narrative_findings': _narrative(current, peers, audit),
      'anomaly_signals': flags, 'audit': audit, 'sections': sections,
      'disclosure_differences': disclosure_differences,
      'formal_reconciliation': formal_reconciliation,
      'cash_flow_reconciliation': audit.get('cash_flow_reconciliation'),
      'executive_summary': {
          'latest_revenue_cny': key['revenue'],
          'latest_net_profit_cny': key['net_profit'],
          'latest_operating_cash_flow_cny': key['operating_cash_flow'],
          'latest_net_margin': current['ratios']['net_margin'],
          'alert_count': len(flags),
          'potential_disclosure_or_quality_issues': audit['review_required_count'] + audit['source_review_count'],
          'confirmed_financial_statement_errors': 0,
          'interpretation': ('The investigation identified matters for source review; no accounting error or fraud has been established.'
                             if audit['review_required_count'] or flags else
                             'No errors have been established by these limited tests. Absence of an alert is not an audit opinion.'),
      },
      'missing_data': missing,
      'limitations': [
        'Source figures were machine extracted and have not all been manually audited.',
        'The full consolidated statement layer is read when available; a missing line item '
        'is reported as MISSING and is never defaulted to zero.',
        'Growth ratios use comparative figures within the same annual filing; cross-filing '
        'restatements are preserved separately and are not silently substituted.',
        'Changes in working capital, non-recurring items, accounting policy and business causes require original explanatory notes.',
        'This is a research investigation, not an audit, a fraud finding, or investment advice.',
      ],
      'next_steps': [
        'Verify each material amount against the original PDF page and comparative column.',
        'Check notes on revenue recognition, cash flow, receivables, inventory and restatements.',
        'Review the full statement facts and any MISSING fields before formal modelling.',
        'Review any discrepancies manually; only independently supported findings may enter the Verified Wiki.',
      ],
    }


def markdown(report: dict, claims: list[dict] | None = None,
             investigation: dict | None = None) -> str:
    """Stable human-readable full report, based on structured source data only.

    Fifteen required sections are always emitted, even when a company produced no
    screening alert.  A section whose inputs are unavailable says ``NOT_TESTABLE``
    and names the missing fields instead of inventing numbers.
    """
    claims = claims or []
    investigation = investigation or {}
    fmt = lambda n: 'Not available' if n is None else f'{n:,.4f}'
    pct = lambda n: 'Not available' if n is None else f'{n * 100:+.2f}%'
    p = report['current']; periods = report['periods']; audit = report['audit']
    summary = report['executive_summary']
    runtime_kind = ((investigation.get('metadata') or {}).get('runtime_kind')
                    or 'NOT_RECORDED')
    runtime_label = ('OFFLINE DETERMINISTIC — no LLM call was made'
                     if runtime_kind == 'OFFLINE_DETERMINISTIC'
                     else ('LIVE DEEPSEEK — paid API calls were made'
                           if runtime_kind == 'DEEPSEEK_LIVE' else runtime_kind))
    lines = [
        f'# AlphaResearch AI — {report["company_name"]} | Fiscal {report["year"]}',
        f'**Point-in-time:** {report["as_of_date"]} · **Scope:** Consolidated · '
        f'**Data status:** {report.get("data_status", "UNKNOWN")}',
        f'**Runtime:** {runtime_label}',
        '',
        '## Executive summary',
        summary['interpretation'],
        f'- Financial screening alerts: {summary["alert_count"]}',
        f'- Disclosure/source review issues: {summary["potential_disclosure_or_quality_issues"]}',
        '- Confirmed financial-statement errors: **0 established** (limited testing, not an audit opinion)',
        f'- Independent Agent claims: {len(claims)} '
        f'({sum(1 for c in claims if c.get("verification_status") == "SUPPORTED")} numeric support, '
        f'{sum(1 for c in claims if c.get("verification_status") == "EXPLAINED_DIFFERENCE")} explained difference, '
        f'{sum(1 for c in claims if c.get("verification_status") in ("INSUFFICIENT", "UNRESOLVED_DISCLOSURE_CONFLICT"))} open)',
        f'- Evidence records with a verbatim source match: '
        f'{(investigation.get("evidence_registry", {}).get("statistics", {}) or {}).get("linked_literal_match", "not available")}',
        '',
        '## Revenue and profitability analysis',
        f'- Revenue: {fmt(p["values_cny"]["revenue"])} CNY, comparative growth {pct(p["growth"]["revenue"])}.',
        f'- Net profit: {fmt(p["values_cny"]["net_profit"])} CNY, comparative growth {pct(p["growth"]["net_profit"])}.',
        f'- Cost of sales: {fmt(p["values_cny"]["cost_of_sales"])} CNY.',
        f'- Gross margin {fmt(p["ratios"]["gross_margin"])}, net margin {fmt(p["ratios"]["net_margin"])}.',
        '- Margins are ratios of extracted figures, not an assertion about profit quality.',
        '',
        '## Financial performance by reporting year (CNY)',
        '| Year | Filing published | Revenue | Net profit | Operating cash flow | Total assets |',
        '|---|---|---:|---:|---:|---:|',
    ]
    for row in periods:
        v = row['values_cny']
        lines.append(f'| {row["year"]} | {row["filing_date"] or "Not visible"} | {fmt(v["revenue"])} | {fmt(v["net_profit"])} | {fmt(v["operating_cash_flow"])} | {fmt(v["total_assets"])} |')

    lines += ['', '## Cash flow quality']
    cash_cf = report.get('cash_flow_reconciliation') or {}
    lines.append(f'- Operating cash flow: {fmt(p["values_cny"]["operating_cash_flow"])} CNY, '
                 f'comparative growth {pct(p["growth"]["operating_cash_flow"])}.')
    lines.append(f'- Cash flow / revenue: {fmt(p["ratios"]["cash_to_revenue"])}; '
                 f'cash flow / net profit: {fmt(p["ratios"]["cash_to_net_profit"])}.')
    if cash_cf.get('status') == 'VERIFIED_TABLE':
        lines.append(f'- Indirect-method reconciliation verified on PDF p.{cash_cf.get("page")} '
                     f'({cash_cf.get("filing_id", "")[:12]}…): the disclosed line items sum to '
                     f'the reported operating cash flow.')
        largest = cash_cf.get('largest_driver')
        if largest:
            lines.append(f'- Largest year-on-year driver: **{largest["label"]}** '
                         f'({fmt(largest["prior_year"])} → {fmt(largest["current_year"])}, '
                         f'change {fmt(largest["change"])}).')
        lines.append('- Driver attribution is an accounting decomposition; it does not by itself '
                     'establish a business cause.')
    else:
        lines.append(f'- Cash-flow reconciliation: **NOT_TESTABLE** '
                     f'({cash_cf.get("detail", "no parsable note")}).')
    lines += ['', '## Grounded findings (descriptive, not causal)']
    lines += [f'- **{q["category"]}:** {q["summary"]}' for q in report.get('narrative_findings', [])]
    lines += ['', '## Profitability and cash flow ratios',
              '| Metric | Value |', '|---|---:|']
    for k in ('gross_margin', 'net_margin', 'cash_to_revenue', 'cash_to_net_profit',
              'receivables_to_revenue', 'inventory_to_revenue', 'inventory_turnover',
              'inventory_days'):
        lines.append(f'| {k.replace("_", " ")} | {fmt(p["ratios"].get(k))} |')

    lines += ['', '## Working capital and inventory',
              f'- Receivables: {fmt(p["values_cny"]["accounts_receivable"])} CNY, '
              f'growth {pct(p["growth"]["accounts_receivable"])}.',
              f'- Inventory: {fmt(p["values_cny"]["inventory"])} CNY, '
              f'growth {pct(p["growth"]["inventory"])}.',
              f'- Receivables / revenue {fmt(p["ratios"]["receivables_to_revenue"])}; '
              f'inventory / revenue {fmt(p["ratios"]["inventory_to_revenue"])}.',
              f'- Implied inventory turnover {fmt(p["ratios"]["inventory_turnover"])}×; '
              f'≈ {fmt(p["ratios"]["inventory_days"])} days.',
              '- Turnover uses average opening and closing inventory; it is indicative, not an exact DIO.']

    lines += ['', '## Multi-year financial trends',
              '| Year | Revenue growth | Net profit growth | OCF growth | Receivables growth | Inventory growth |',
              '|---|---:|---:|---:|---:|---:|']
    for row in periods:
        g = row['growth']
        lines.append(f'| {row["year"]} | {pct(g["revenue"])} | {pct(g["net_profit"])} | '
                     f'{pct(g["operating_cash_flow"])} | {pct(g["accounts_receivable"])} | '
                     f'{pct(g["inventory"])} |')
    lines.append('- Comparatives come from the same filing as the current year, so a '
                 'cross-filing restatement is reported separately below.')

    lines += ['', '## Peer comparison', '']
    comparable = [x for x in report['peer_benchmark'] if x['revenue_cny'] is not None]
    if comparable:
        lines.append(f'- {len(comparable)} of the three benchmark companies are visible at this '
                     f'cutoff; comparison is descriptive, not a risk-adjusted peer set.')
    else:
        lines.append('- **NOT_TESTABLE**: no peer filing is visible at this cutoff.')
    lines += ['', '### Selected peers',
              '| Company | Revenue CNY | Net margin | Cash / revenue | Inventory days |',
              '|---|---:|---:|---:|---:|']
    for peer in report['peer_benchmark']:
        lines.append(f'| {peer["company_name"]} | {fmt(peer["revenue_cny"])} | {fmt(peer["net_margin"])} | {fmt(peer["cash_to_revenue"])} | {fmt(peer["inventory_days"])} |')

    lines += ['', '## Potential reporting errors',
              'An anomaly, unmatched extraction or cross-version difference is **not** a proven '
              'reporting error and never evidence of fraud.',
              f'- Review candidates: {audit["review_required_count"]}',
              f'- Source-extraction review items: {audit["source_review_count"]}',
              f'- Not testable with current data: {audit["not_testable_count"]}',
              f'- Checks passed: {audit.get("pass_count", 0)}',
              f'- Confirmed errors: **{audit["confirmed_reporting_errors"]}**',
              '', '| Status | Category | Issue | Original source IDs |',
              '|---|---|---|---|']
    for check in audit['checks']:
        if check['status'] == 'NOT_TESTABLE' and check['category'] == 'DATA_COVERAGE' and len(lines) > 400:
            continue
        lines.append('| ' + ' | '.join(str(check[k]).replace('|', '/') for k in ('status', 'category', 'description')) + ' | ' + ', '.join(check['source_ids']) + ' |')

    lines += ['', '## Disclosure version differences']
    differences = [c for c in audit['checks'] if c['category'] == 'DISCLOSURE_VERSION_DIFFERENCE']
    if not differences:
        lines.append('- None detected among the visible filings at this cutoff.')
    for item in differences:
        comparison = item.get('comparison', {})
        before = comparison.get('before', {}); after = comparison.get('after', {})
        lines.append(f'- **{item["description"]}**')
        lines.append(f'  - Earlier: {fmt(before.get("value"))} CNY ({before.get("source_id")}, PDF p.{before.get("page")}, '
                     f'published {before.get("published_at")})')
        lines.append(f'  - Later: {fmt(after.get("value"))} CNY ({after.get("source_id")}, PDF p.{after.get("page")}, '
                     f'published {after.get("published_at")})')
        lines.append(f'  - Difference: {fmt(comparison.get("difference_cny"))} CNY '
                     f'({fmt(comparison.get("relative_change"))} relative)')
        lines.append(f'  - Assessment: {item.get("assessment", "requires disclosure review")}')

    lines += ['', '## Financial statement reconciliation']
    rc = report.get('formal_reconciliation') or []
    for item in rc:
        missing_fields = ', '.join(item.get('required_additional_fields', [])) or 'none'
        lines.append(f'- {item["description"]}: **{item["status"]}** '
                     f'(missing fields: {missing_fields})')
    if cash_cf.get('status') == 'VERIFIED_TABLE':
        lines.append(f'- Net profit → operating cash flow (indirect method): **PASS** on '
                     f'PDF p.{cash_cf.get("page")}; '
                     f'{"both years reconcile" if cash_cf.get("identity_prior_year_ok") else "current year reconciles"}.')
    else:
        lines.append(f'- Net profit → operating cash flow (indirect method): '
                     f'**{cash_cf.get("status", "NOT_TESTABLE")}**.')
    lines.append('- Balance-sheet and cash-flow identities are tested from the extracted '
                 'consolidated statements; a FAIL is reported and never plugged, while a '
                 'missing field is NOT_TESTABLE rather than assumed to be zero.')

    lines += ['', '## Independent verification']
    if not claims:
        lines.append('- No claim required independent verification in this run.')
    for claim in claims:
        gate = (claim.get('gate_decisions') or [{}])[0]
        lines.append(f'- `{claim["claim_id"]}` — cryptographic verification '
                     f'**{claim.get("verification_status")}**; numeric **{claim.get("numeric_status", "n/a")}**; '
                     f'causal **{claim.get("causal_status", "n/a")}**; '
                     f'promotion gate **{gate.get("decision", "not recorded")}**.')
        if claim.get('independent_recalculation'):
            lines.append(f'  - Independent recalculation: {claim["independent_recalculation"]}')
    lines += ['', '## Independent Agent investigations',
              'Claims below concern screening signals and disclosure differences only; a numerically '
              'supported anomaly is not a proved business cause.']
    for claim in claims:
        label = claim.get('provenance_label') or (
            'Verified in Wiki' if claim.get('reused_from_wiki')
            else 'Requires Human Review')
        lines += [f'### {claim["title"]} — {claim["verification_status"]}',
                  f'- **Provenance: {label}**',
                  f'- Formula: {claim["calculation"].get("formula", "Not available")}',
                  f'- Numeric status: {claim.get("numeric_status", "n/a")} · '
                  f'Causal status: {claim.get("causal_status", "n/a")}',
                  f'- Causal explanation: {claim["explanation_status"]}',
                  f'- Sources: ' + ', '.join(f'{e["source_id"]} (PDF p.{e["page"]}; {e["published_at"]})'
                                             for e in claim.get('supporting_evidence', [])),
                  f'- Missing: ' + '; '.join(claim.get('missing_evidence', []))]
        if claim.get('reused_from_wiki'):
            reuse = claim['reused_from_wiki']
            lines.append(f'- Reused from the Verified Wiki: run `{reuse.get("source_run")}` '
                         f'approved {reuse.get("approved_at")} '
                         f'({reuse.get("reason")})')
        if claim.get('reused_fact_ids'):
            lines.append(f'- Approved facts reused: ' +
                         ', '.join(f'`{f}`' for f in claim['reused_fact_ids']))

    trusted = investigation.get('trusted_knowledge') or {}
    lines += ['', '## Knowledge provenance (Verified Wiki → Historical RAG)']
    if trusted:
        lines.append(f'- Retrieval order: Verified Wiki first, Historical RAG second.')
        lines.append(f'- Fully covered by approved knowledge: '
                     f'{len(trusted.get("fully_covered_claim_ids") or [])} candidate(s).')
        lines.append(f'- Partially covered: '
                     f'{len(trusted.get("partially_covered_claim_ids") or [])} candidate(s) '
                     f'(the investigation still ran for the remainder).')
        lines.append(f'- No approved coverage: '
                     f'{len(trusted.get("uncovered_claim_ids") or [])} candidate(s).')
        lines.append(f'- Approved facts available for reuse: '
                     f'{len(trusted.get("reused_fact_ids") or [])}.')
    else:
        lines.append('- No trusted-knowledge retrieval record is stored for this version.')
    lines.append('- Only human-approved rows can appear in this section. Ungoverned '
                 'historical hints are listed separately in the appendix and are '
                 'never part of a financial conclusion.')

    lines += ['', '## Agent investigation history']
    plans = investigation.get('plans') or []
    hypotheses = investigation.get('hypotheses') or []
    if plans or hypotheses:
        for hypothesis in hypotheses:
            lines.append(f'- Hypothesis `{hypothesis.get("hypothesis_id")}` '
                         f'v{hypothesis.get("hypothesis_version")} '
                         f'({hypothesis.get("kind")}): **{hypothesis.get("status")}** — '
                         f'{hypothesis.get("statement", "")[:220]}')
        for plan in plans:
            tasks = plan.get('tasks') or []
            lines.append(f'- Round {plan.get("round")} plan ({plan.get("planner_mode")}): '
                         f'{len(tasks)} action(s); {plan.get("rationale", "")[:260]}')
    else:
        lines.append('- No planner/hypothesis record is stored for this report version.')

    lines += ['', '## Reflection improvements']
    rounds = investigation.get('reflection_rounds') or []
    if rounds:
        for record in rounds:
            lines.append(f'- Round {record.get("round")}: gain **{record.get("information_gain_class")}** '
                         f'(score {record.get("information_gain_score")}); '
                         f'{len(record.get("new_valid_evidence") or [])} new evidence, '
                         f'{len(record.get("newly_resolved_issues") or [])} resolved, '
                         f'{len(record.get("new_contradictions") or [])} new contradiction(s), '
                         f'{record.get("tool_duplication_count", 0)} duplicate call(s); '
                         f'decision **{record.get("continue_decision")}** — '
                         f'{record.get("reason", "")}')
    else:
        lines.append('- No reflection record is stored for this report version.')

    lines += ['', '## Unresolved issues']

    def _unresolved_claim(claim: dict) -> bool:
        if claim.get('verification_status') in (
                'INSUFFICIENT', 'UNRESOLVED_DISCLOSURE_CONFLICT', 'NOT_TESTABLE',
                'NEED_HUMAN', 'REJECTED'):
            return True
        if claim.get('causal_status') in ('INSUFFICIENT',
                                          'PARTIALLY_VERIFIED_DRIVER',
                                          'MANAGEMENT_DISCLOSED_UNVERIFIED'):
            return True
        if claim.get('explanation_status') in ('INSUFFICIENT', 'UNVERIFIED'):
            return True
        if claim.get('missing_evidence'):
            return True
        gates = claim.get('gate_decisions') or []
        if gates and not any(g.get('decision') == 'INVESTIGATE' for g in gates):
            return True
        return False

    unresolved = [c for c in claims if _unresolved_claim(c)]
    if not unresolved:
        lines.append('- No claim retains an open evidence question at this version.')
    for claim in unresolved:
        reason = '; '.join(claim.get('missing_evidence', []))[:300]
        lines.append(f'- `{claim["claim_id"]}` {claim.get("title", "Untitled claim")}: '
                     f'{claim.get("verification_status")} · numeric '
                     f'{claim.get("numeric_status", "n/a")} · causal '
                     f'{claim.get("causal_status", "n/a")} — {reason}')
    for item in audit['checks']:
        if item['status'] in ('REVIEW_REQUIRED', 'NEEDS_SOURCE_REVIEW'):
            lines.append(f'- Audit candidate {item["id"]}: {item["description"]} '
                         f'({item["assessment"][:180]})')

    lines += ['', '## Analyst review',
              f'- Report status: **{investigation.get("status", "PENDING_HUMAN_REVIEW")}**.',
              '- Wiki admission requires independent verification, deterministic evidence checks '
              'and explicit human approval; no claim below is trusted automatically.',
              '- Rejecting a claim schedules an independent re-investigation (new report version) '
              'and never mutates the original version.']
    for review in (investigation.get('reviews') or []):
        lines.append(f'- Review event `{review.get("event_id")}`: {review.get("action")} on '
                     f'claim `{review.get("claim_id")}` — {review.get("reason") or "no reason recorded"}')

    lines += ['', '## Data provenance',
              '| Financial year | Metric | Value CNY | Source ID | PDF page | Published |',
              '|---|---|---:|---|---:|---|']
    for row in periods:
        for metric in finance.METRICS:
            source = row['sources'][metric]
            if source:
                lines.append(f'| {row["year"]} | {metric} | {fmt(source["value"])} | {source["source_id"]} | {source["page"]} | {source["published_at"]} |')

    lines += ['', '## Original evidence and calculations']
    registry = investigation.get('evidence_registry') or {}
    rows = registry.get('evidence') or []
    if rows:
        statistics = registry.get('statistics') or {}
        lines.append(f'- Evidence records: {statistics.get("total", len(rows))}; '
                     f'digit-literal source match: '
                     f'{statistics.get("literal_match_count", 0)}/'
                     f'{statistics.get("literal_match_denominator", len(rows))} '
                     f'({statistics.get("traceable_percent")}%).')
        lines.append('')
        lines.append('| Evidence | Metric | Raw value | Unit | Value CNY | Filing SHA-256 | Page | Status |')
        lines.append('|---|---|---:|---|---:|---|---:|---|')
        for item in rows[:60]:
            lines.append(f'| `{item.get("evidence_id")}` | {item.get("metric")} | '
                         f'{fmt(item.get("raw_value"))} | {item.get("unit")} | '
                         f'{fmt(item.get("normalized_value"))} | '
                         f'{str(item.get("filing_sha256"))[:12]}… | {item.get("page")} | '
                         f'{item.get("verification_status")} |')
        lines.append('')
        lines.append('- Recalculation formulas are listed with each claim; every ratio above is a '
                     'deterministic function of the cited source values.')
    else:
        lines.append('- The Evidence Registry is empty for this report version; only the '
                     'source-linked table above is available.')

    lines += ['', '## Missing information and limitations'] + [f'- {x}' for x in report['missing_data'] + report['limitations']]
    lines += ['', '## Required analyst follow-up'] + [f'- {x}' for x in report['next_steps']]

    # RAG appendix: kept strictly outside the confirmed-findings sections.
    rag_hints = investigation.get('rag_hints') or []
    rag_warnings = investigation.get('rag_warnings') or []
    lines += ['', '## Historical RAG Hints Considered',
              'Unverified RAG Hint — Reference Only. These historical notes may have '
              'influenced which checks were planned. They are **not** evidence, they '
              'were not used in any calculation, and they cannot establish a finding.']
    if not rag_hints and not rag_warnings:
        lines.append('- None were retrieved for this investigation.')
    for hint in rag_hints:
        lines.append(f'- `{hint.get("hint_id")}` · {hint.get("hint_type")} · '
                     f'status `{hint.get("status")}` · trust `{hint.get("trust_level")}`')
        lines.append(f'  - {hint.get("summary", "")}')
        for check in (hint.get('suggested_checks') or [])[:4]:
            lines.append(f'  - suggested check: {check}')
        lines.append('  - ground_truth_allowed: false · numeric_verification_allowed: false')
    for hint in rag_warnings:
        lines.append(f'- `{hint.get("hint_id")}` · FALSE POSITIVE WARNING · '
                     f'{hint.get("summary", "")}')
    return '\n'.join(lines) + '\n'
