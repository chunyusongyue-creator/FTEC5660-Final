"""Deterministic financial screening: the checks that run before any model call.

Everything here is Python over the extracted statements and the existing research
database.  No language model is involved, and nothing is asserted without a stated
formula and a source.

Five check families are produced:

``GROWTH``          revenue vs operating cash flow, receivables/inventory vs revenue,
                    net profit vs operating cash flow (reuses ``agentic.finance`` rules)
``RECONCILIATION``  assets = liabilities + equity, cash roll-forward, CFO recomputation,
                    subtotal consistency
``DISCLOSURE``      the same fiscal year as originally reported vs the next report's
                    comparative, with the accounting-policy note when it can be found
``EXTRACTION``      unit consistency, sign conventions, truncated comparatives,
                    consolidated vs parent column use
``MODEL``           forecast plausibility: other-liability ratio, cash-basis split,
                    undisclosed balancing items, tax and working-capital consistency

Statuses distinguish "the number is wrong" from "the number looks unusual":

``EXTRACTION_ERROR``          objectively demonstrated extraction defect
``CONFIRMED_RECONCILIATION_ERROR``  the statements do not tie and no explanation was found
``EXPLAINED_DIFFERENCE``      difference documented in the filings
``SUPPORTED_RISK_SIGNAL``     the numeric anomaly is real; disclosure correctness is not judged
``INSUFFICIENT_EVIDENCE``     cannot be decided with the available data
``NOT_TESTABLE``              required inputs are missing
"""
from __future__ import annotations

import datetime
import re
import sqlite3
from pathlib import Path

from src.agentic import finance as legacy_finance

from . import model, modes, statements

ANNUAL_KIND = 'annual'
DEFAULT_YEARS = (2023, 2024, 2025)

#: Metric -> (label, statement) for the review table.
KEY_METRICS = (
    'revenue', 'cogs', 'operating_profit', 'net_profit',
    'cash', 'cash_end', 'accounts_receivable', 'inventory', 'accounts_payable',
    'total_assets', 'total_liabilities', 'total_equity',
    'cfo', 'cfi', 'cff', 'capex', 'da',
)

STATUS_EXTRACTION_ERROR = 'EXTRACTION_ERROR'
STATUS_RECONCILIATION_ERROR = 'CONFIRMED_RECONCILIATION_ERROR'
STATUS_EXPLAINED = 'EXPLAINED_DIFFERENCE'
STATUS_RISK = 'SUPPORTED_RISK_SIGNAL'
STATUS_INSUFFICIENT = 'INSUFFICIENT_EVIDENCE'
STATUS_NOT_TESTABLE = 'NOT_TESTABLE'

SEVERITY = {'HIGH': 3, 'MEDIUM': 2, 'LOW': 1}


def _issue(category: str, status: str, severity: str, **fields) -> dict:
    payload = {
        'issue_id': fields.pop('issue_id'),
        'category': category,
        'status': status,
        'severity': severity,
        'company': fields.pop('company', None),
        'fiscal_year': fields.pop('fiscal_year', None),
        'metric': fields.pop('metric', None),
        'rule': fields.pop('rule', None),
        'formula': fields.pop('formula', None),
        'original_value': fields.pop('original_value', None),
        'compared_value': fields.pop('compared_value', None),
        'difference': fields.pop('difference', None),
        'unit': fields.pop('unit', statements.UNIT),
        'trigger': fields.pop('trigger', ''),
        'evidence': fields.pop('evidence', []),
        'explanation': fields.pop('explanation', None),
        'confidence': fields.pop('confidence', 'UNSOURCED'),
        'suggested_action': fields.pop('suggested_action', ''),
    }
    payload.update(fields)
    return payload


def _connect(db_path) -> sqlite3.Connection:
    db = sqlite3.connect('file:' + str(Path(db_path).resolve()) + '?mode=ro', uri=True)
    db.row_factory = sqlite3.Row
    return db


# --------------------------------------------------------------------------- #
# Stage 1: data review rows
# --------------------------------------------------------------------------- #

def data_review(company: str, db_path, years=DEFAULT_YEARS,
                as_of: str | None = None) -> dict:
    """Every extracted field with its source, ready for the review table."""
    history = statements.load_history(company, years, db_path, as_of)
    rows, warnings = [], []
    for year in sorted(history):
        entry = history[year]
        for field in statements.FIELDS:
            meta = entry['fields'].get(field)
            value = entry['values'].get(field)
            warning = None
            if value is None:
                warning = 'MISSING_VALUE'
            elif meta and meta.get('match_mode') == 'component_sum':
                warning = 'DERIVED_COMPONENT_SUM'
            elif meta and meta.get('unit_scaled') and meta.get('sign_normalized'):
                warning = 'UNIT_CONVERTED_SIGN_NORMALIZED'
            elif meta and meta.get('unit_scaled'):
                warning = 'UNIT_CONVERTED'
            elif meta and meta.get('sign_normalized'):
                warning = 'SIGN_NORMALIZED'
            elif meta and meta.get('alternatives'):
                warning = 'ALTERNATIVE_VALUES_ON_OTHER_TABLES'
            elif meta and meta.get('prior_value') is None:
                warning = 'COMPARATIVE_COLUMN_NOT_READABLE'
            rows.append({
                'fiscal_year': year,
                'metric': field,
                'value': value,
                'unit': (meta or {}).get('unit') or entry.get('unit') or statements.UNIT,
                'source_pdf': (entry.get('filing') or {}).get('filing_id'),
                'source_page': (meta or {}).get('page'),
                'source_id': (meta or {}).get('source_id'),
                'published_at': (meta or {}).get('published_at'),
                'accounting_basis': 'CONSOLIDATED',
                'verification_status': 'EXTRACTED_NOT_MANUALLY_VERIFIED',
                'warning': warning,
                'filing_kind': ANNUAL_KIND,
            })
            if warning:
                warnings.append({'fiscal_year': year, 'metric': field, 'warning': warning})
    coverage = statements.coverage_report(history)
    return {'company': company, 'years': sorted(history), 'rows': rows,
            'warnings': warnings, 'coverage': coverage,
            'fillings': {year: history[year].get('filing') for year in sorted(history)}}


# --------------------------------------------------------------------------- #
# Evidence search for disclosure differences
# --------------------------------------------------------------------------- #

_RECLASS_PATTERN = re.compile(r'重分类|重述|会计政策变更|比较数据调整')


def find_disclosure_note(company: str, comparative_year: int, amount: float,
                         db_path) -> dict | None:
    """Locate the accounting-policy note that explains a comparative difference."""
    if amount is None:
        return None
    with _connect(db_path) as db:
        filing = db.execute('SELECT id FROM filings WHERE company=? AND year=? AND kind=?',
                            (company, comparative_year, ANNUAL_KIND)).fetchone()
        if not filing:
            return None
        target = f'{abs(int(amount)):,}'
        pages: dict[int, list[tuple[str, str]]] = {}
        for row in db.execute('SELECT source_id,page,text FROM chunks WHERE filing_id=? '
                              'ORDER BY page,source_id', (filing['id'],)):
            pages.setdefault(row['page'], []).append((row['source_id'], row['text']))
    for page, chunks in sorted(pages.items()):
        text = '\n'.join(chunk for _, chunk in chunks)
        if not _RECLASS_PATTERN.search(text):
            continue
        if target not in text:
            continue
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        for index, line in enumerate(lines):
            if _RECLASS_PATTERN.search(line) or target in line:
                source_id = next((sid for sid, chunk in chunks if line in chunk), None)
                return {'page': page, 'source_id': source_id,
                        'snippet': ' '.join(lines[max(0, index - 2):index + 2])[:400],
                        'matched_amount': target,
                        'filing_year': comparative_year}
    return None


# --------------------------------------------------------------------------- #
# A. Growth anomalies (reuse the existing rule engine)
# --------------------------------------------------------------------------- #

def growth_issues(company: str, as_of_date: str, db_path, years=DEFAULT_YEARS,
                  threshold: float = 0.2) -> list[dict]:
    as_of = as_of_date
    issues: list[dict] = []
    for year in years:
        if year == min(years):
            continue
        try:
            screened = legacy_finance.screen(company, year, as_of_date, threshold=threshold,
                                             path=db_path)
        except ValueError:
            continue
        for rule in screened['rules']:
            if rule['status'] == 'REVIEW_REQUIRED':
                gap = rule['gap'] or 0
                issues.append(_issue(
                    'GROWTH', STATUS_RISK, 'HIGH' if gap >= threshold * 1.5 else 'MEDIUM',
                    issue_id=f'GROWTH-{year}-{rule["rule"].upper()}',
                    company=company, fiscal_year=year, metric=rule['rule'],
                    rule=rule['rule'], formula=rule['formula'],
                    original_value=rule['growth'].get(rule['rule'].split('_')[0]),
                    compared_value=gap, difference=round(gap, 6),
                    trigger=(f'{rule["label"]}: growth gap {gap*100:.2f}pp exceeds the '
                             f'{threshold*100:.0f}pp threshold'),
                    evidence=rule.get('inputs') or [],
                    confidence='SOURCED',
                    suggested_action='Investigate the driver of the divergence before modelling',
                    explanation={'kind': 'UNEXPLAINED',
                                 'summary': 'Numeric divergence detected; disclosure is not judged.'}))
            elif rule['status'] == 'INSUFFICIENT':
                issues.append(_issue(
                    'GROWTH', STATUS_NOT_TESTABLE, 'LOW',
                    issue_id=f'GROWTH-{year}-{rule["rule"].upper()}-NOT-TESTABLE',
                    company=company, fiscal_year=year, metric=rule['rule'],
                    rule=rule['rule'], formula=rule['formula'],
                    trigger='Required inputs are missing for this rule',
                    suggested_action='Provide the missing metrics before screening'))
    # Net profit vs operating cash flow (computed on the extracted statements).
    history = statements.load_history(company, years, db_path, as_of)
    for year in sorted(history):
        previous = history.get(year - 1)
        if not previous:
            continue
        current_values, previous_values = history[year]['values'], previous['values']
        if None in (current_values.get('net_profit'), previous_values.get('net_profit'),
                    current_values.get('cfo'), previous_values.get('cfo')):
            continue
        profit_growth = (current_values['net_profit'] / previous_values['net_profit'] - 1
                         if previous_values['net_profit'] else None)
        cash_growth = (current_values['cfo'] / previous_values['cfo'] - 1
                       if previous_values['cfo'] else None)
        if profit_growth is None or cash_growth is None:
            continue
        gap = profit_growth - cash_growth
        if abs(gap) > threshold:
            issues.append(_issue(
                'GROWTH', STATUS_RISK, 'MEDIUM',
                issue_id=f'GROWTH-{year}-NP-VS-CFO',
                company=company, fiscal_year=year, metric='net_profit',
                rule='profit_cashflow', formula='growth(net_profit) - growth(operating_cash_flow)',
                original_value=round(profit_growth, 6), compared_value=round(cash_growth, 6),
                difference=round(gap, 6),
                trigger=(f'Profit growth {profit_growth:.2%} differs from operating cash flow '
                         f'growth {cash_growth:.2%} by {gap*100:.2f}pp'),
                evidence=[{'fiscal_year': year, 'metric': 'net_profit',
                           'value': current_values['net_profit']},
                          {'fiscal_year': year, 'metric': 'cfo',
                           'value': current_values['cfo']}],
                confidence='SOURCED',
                suggested_action='Check working-capital movements and non-cash items',
                explanation={'kind': 'UNEXPLAINED',
                             'summary': 'Accrual and cash trajectories diverge.'}))
    return issues


# --------------------------------------------------------------------------- #
# B. Three-statement reconciliation
# --------------------------------------------------------------------------- #

def reconciliation_issues(history: dict[int, dict], company: str) -> tuple[list[dict], dict]:
    issues: list[dict] = []
    results = {'balanced': [], 'cash_tie': [], 'cfo_recompute': [], 'subtotals': []}
    for year in sorted(history):
        values = history[year]['values']
        meta = history[year]['fields']
        if None not in (values.get('total_assets'), values.get('total_liabilities'),
                        values.get('total_equity')):
            residual = (values['total_assets']
                        - values['total_liabilities'] - values['total_equity'])
            results['balanced'].append({'fiscal_year': year, 'residual': residual,
                                        'status': 'PASS' if abs(residual) < 1 else 'FAIL'})
            if abs(residual) >= 1:
                issues.append(_issue(
                    'RECONCILIATION', STATUS_RECONCILIATION_ERROR, 'HIGH',
                    issue_id=f'RECON-{year}-BALANCE',
                    company=company, fiscal_year=year, metric='total_assets',
                    rule='assets_equals_liabilities_plus_equity',
                    formula='total_assets - total_liabilities - total_equity',
                    original_value=values['total_assets'], compared_value=values['total_liabilities'],
                    difference=residual,
                    trigger=f'Balance sheet does not tie by {residual:,.0f}',
                    evidence=[{'page': (meta.get('total_assets') or {}).get('page')}],
                    suggested_action='Re-read the balance sheet pages before modelling',
                    explanation={'kind': 'UNEXPLAINED', 'summary': 'Reconciliation failed.'}))
        else:
            results['balanced'].append({'fiscal_year': year, 'residual': None,
                                        'status': 'NOT_TESTABLE'})

        if None not in (values.get('cash_begin'), values.get('cash_end'), values.get('cfo'),
                        values.get('cfi'), values.get('cff')):
            change = values['cash_end'] - values['cash_begin']
            flows = values['cfo'] + values['cfi'] + values['cff'] + (values.get('fx_effect') or 0)
            residual = change - flows
            results['cash_tie'].append({'fiscal_year': year, 'residual': residual,
                                        'status': 'PASS' if abs(residual) < 1 else 'FAIL'})
            if abs(residual) >= 1:
                issues.append(_issue(
                    'RECONCILIATION', STATUS_RECONCILIATION_ERROR, 'HIGH',
                    issue_id=f'RECON-{year}-CASH',
                    company=company, fiscal_year=year, metric='cash_end',
                    rule='cash_roll_forward',
                    formula='(cash_end - cash_begin) - (cfo + cfi + cff + fx)',
                    original_value=change, compared_value=flows, difference=residual,
                    trigger=f'Cash roll-forward does not tie by {residual:,.0f}',
                    suggested_action='Check the cash-flow statement and FX effect line',
                    explanation={'kind': 'UNEXPLAINED', 'summary': 'Reconciliation failed.'}))
        else:
            results['cash_tie'].append({'fiscal_year': year, 'residual': None,
                                        'status': 'NOT_TESTABLE'})

        # CFO can only be recomputed when every reconciling item was extracted; the
        # annual cash-flow statement includes lines this model does not parse.
        components = [values.get('net_profit'), values.get('da')]
        if all(component is not None for component in components) and values.get('cfo'):
            recomputed = (values['net_profit'] + values['da'])
            residual = values['cfo'] - recomputed
            results['cfo_recompute'].append({
                'fiscal_year': year, 'residual': residual,
                'status': 'NOT_TESTABLE',
                'note': ('Only net profit and D&A are extracted, so a full indirect-method '
                         'recomputation is not possible; the residual is disclosure only.')})
        else:
            results['cfo_recompute'].append({'fiscal_year': year, 'residual': None,
                                             'status': 'NOT_TESTABLE'})

        current_assets, current_liabilities = values.get('current_assets'), values.get('current_liabilities')
        if None not in (current_assets, values.get('total_assets')):
            ok = current_assets <= values['total_assets']
            results['subtotals'].append({'fiscal_year': year, 'check': 'current_assets',
                                         'status': 'PASS' if ok else 'FAIL'})
        if None not in (current_liabilities, values.get('total_liabilities')):
            ok = current_liabilities <= values['total_liabilities']
            results['subtotals'].append({'fiscal_year': year, 'check': 'current_liabilities',
                                         'status': 'PASS' if ok else 'FAIL'})
    return issues, results


# --------------------------------------------------------------------------- #
# C. Cross-filing disclosure comparison
# --------------------------------------------------------------------------- #

def disclosure_issues(payload: dict, company: str, db_path) -> list[dict]:
    issues: list[dict] = []
    report = payload.get('restatement') or {}
    for row in report.get('rows') or []:
        for difference in row.get('differences') or []:
            note = find_disclosure_note(company, row['comparative_in'],
                                        difference['difference'], db_path)
            explained = note is not None
            issues.append(_issue(
                'DISCLOSURE',
                STATUS_EXPLAINED if explained else STATUS_INSUFFICIENT,
                'MEDIUM' if explained else 'HIGH',
                issue_id=f'DISC-{row["year"]}-{difference["field"].upper()}',
                company=company, fiscal_year=row['year'], metric=difference['field'],
                rule='cross_filing_comparative',
                formula='comparative (next annual report) - original disclosure',
                original_value=difference['original'],
                compared_value=difference['comparative'],
                difference=difference['difference'],
                trigger=(f'{difference["label"]} differs between the {row["year"]} annual '
                         f'report and the {row["comparative_in"]} comparative'),
                evidence=([{'filing_year': note['filing_year'], 'page': note['page'],
                            'source_id': note['source_id'], 'snippet': note['snippet']}]
                          if note else []),
                confidence='SOURCED' if explained else 'UNSOURCED',
                suggested_action=('Confirm the reclassification note, then keep the original '
                                  'disclosure as the modelling input' if explained else
                                  'Locate the accounting-policy note or correction filing'),
                explanation=(
                    {'kind': 'VERIFIED_CAUSAL' if explained else 'UNEXPLAINED',
                     'summary': (note['snippet'] if explained else
                                 'No accounting-policy note found for this difference'),
                     'expense_change': difference.get('expense_change'),
                     'sign_note': difference.get('sign_note')})))
    return issues


# --------------------------------------------------------------------------- #
# D. Extraction quality
# --------------------------------------------------------------------------- #

SIGN_CONVENTIONS = {
    'cogs': 'negative', 'selling_expense': 'negative', 'admin_expense': 'negative',
    'rd_expense': 'negative', 'taxes_surcharges': 'negative', 'income_tax': 'negative',
    'capex': 'negative', 'cfi': 'either',
    'revenue': 'positive', 'total_assets': 'positive', 'cash': 'positive',
    'cash_end': 'positive', 'accounts_payable': 'positive',
}


def extraction_issues(history: dict[int, dict], company: str) -> tuple[list[dict], list[dict]]:
    issues: list[dict] = []
    alternatives: list[dict] = []
    units = {(history[year].get('unit') or statements.UNIT) for year in history}
    if len(units) > 1:
        issues.append(_issue(
            'EXTRACTION', STATUS_EXTRACTION_ERROR, 'HIGH',
            issue_id='EXTRACT-UNIT-MISMATCH',
            company=company, rule='unit_consistency',
            formula='distinct unit values across extracted years',
            trigger=f'Multiple units detected: {sorted(units)}',
            suggested_action='Normalise units before any calculation'))
    for year in sorted(history):
        values, meta = history[year]['values'], history[year]['fields']
        for field, convention in SIGN_CONVENTIONS.items():
            value = values.get(field)
            if value is None or convention == 'either':
                continue
            wrong = (convention == 'negative' and value > 0) or \
                    (convention == 'positive' and value < 0)
            if wrong:
                issues.append(_issue(
                    'EXTRACTION', STATUS_EXTRACTION_ERROR, 'HIGH',
                    issue_id=f'EXTRACT-{year}-{field.upper()}-SIGN',
                    company=company, fiscal_year=year, metric=field,
                    rule='sign_convention',
                    formula=f'expected sign: {convention}',
                    original_value=value,
                    trigger=f'{field} has the wrong sign for its accounting convention',
                    evidence=[{'page': (meta.get(field) or {}).get('page')}],
                    suggested_action='Re-read the statement row and correct the extraction'))
        # Additional label matches are recorded as data warnings rather than issues:
        # the first statement row is used and the reconciliation checks confirm it.
        for field, field_meta in meta.items():
            if not field_meta.get('alternatives'):
                continue
            alternatives.append({'fiscal_year': year, 'metric': field,
                                 'value': values.get(field),
                                 'alternatives': field_meta.get('alternatives'),
                                 'page': field_meta.get('page')})
    return issues, alternatives


# --------------------------------------------------------------------------- #
# E. Model reasonableness
# --------------------------------------------------------------------------- #

def model_issues(payload: dict, company: str) -> list[dict]:
    issues: list[dict] = []
    checks = payload.get('checks') or {}
    validation = payload.get('model_validation') or {}
    failures = [
        ('balance_sheet_balances', 'balance sheet does not balance'),
        ('cash_flow_ties', 'cash flow does not tie to the cash balance'),
        ('cfo_reconciles_from_detail', 'CFO does not equal its reconciling items'),
        ('drivers_within_bounds', 'a forecast driver is outside its plausible range'),
    ]
    for key, description in failures:
        if checks.get(key) is False:
            issues.append(_issue(
                'MODEL', STATUS_RECONCILIATION_ERROR, 'HIGH',
                issue_id=f'MODEL-{key.upper()}',
                company=company, rule=key,
                formula=key.replace('_', ' '),
                trigger=description,
                suggested_action='Fix the model before generating a valuation'))
    for warning in checks.get('driver_warnings') or []:
        issues.append(_issue(
            'MODEL', STATUS_RISK, 'MEDIUM',
            issue_id=f'MODEL-DRIVER-{warning["year"]}-{warning["driver"].upper()}',
            company=company, fiscal_year=warning['year'], metric=warning['driver'],
            rule='driver_plausibility',
            formula=f'{warning["driver"]} in {warning["expected"]}',
            original_value=warning.get('value'),
            trigger=warning['message'],
            suggested_action='Review the assumption before relying on the valuation'))
    validation_labels = {
        'operating_other_liab_ratio_stable':
            'Operating other liabilities do not grow at the base-year revenue ratio',
        'cash_basis_gap_constant':
            'The monetary-funds vs cash-equivalents gap is not held constant',
        'unclassified_liabilities_held_constant':
            'Unclassified liabilities are not held constant',
    }
    for item in validation.get('validation_checks') or []:
        key = item.get('id')
        if key not in validation_labels:
            continue
        status = item.get('status')
        if status == 'PASS':
            continue
        severity = 'HIGH' if status == 'FAIL' else 'LOW'
        issue_status = (STATUS_EXTRACTION_ERROR if status == 'FAIL'
                        else STATUS_NOT_TESTABLE)
        issues.append(_issue(
            'MODEL', issue_status, severity,
            issue_id=f'MODEL-{key.upper()}-{status}',
            company=company, rule=key,
            formula=validation_labels[key],
            original_value=item.get('base_value'),
            difference=item.get('max_deviation'),
            trigger=(f'{validation_labels[key]}: {status} '
                     f'(max deviation {item.get("max_deviation")}, '
                     f'tolerance {item.get("tolerance")})'),
            suggested_action=('Fix the model assumption or disclose the deviation'
                              if status == 'FAIL' else
                              'Provide the missing field; do not claim validation passed')))
    return issues


# --------------------------------------------------------------------------- #
# Public entry point
# --------------------------------------------------------------------------- #

def screen(company: str, db_path, as_of_date: str | None = None,
           years=DEFAULT_YEARS, overrides: dict | None = None) -> dict:
    """Run every check. ``overrides`` are the reviewed corrections to apply."""
    company = modes.normalize_company(company)
    as_of = as_of_date or datetime.date.today().isoformat()
    review = data_review(company, db_path, years, as_of)
    history = statements.load_history(company, years, db_path, as_of)
    applied = model._apply_overrides(history, overrides)
    review['overrides'] = applied
    model_error = None
    try:
        payload = model.run(company, db_path, overrides=overrides, as_of=as_of,
                            history_years=years, mode='uploaded')
    except ValueError as exc:
        # Incomplete extracted data must pause the review, not crash session
        # creation. Completeness reports the missing fields and blocks modelling.
        payload = {}
        model_error = str(exc)

    issues: list[dict] = []
    issues += growth_issues(company, as_of, db_path, years)
    reconciliation, reconciliation_results = reconciliation_issues(history, company)
    issues += reconciliation
    issues += disclosure_issues(payload, company, db_path)
    extraction, alternatives = extraction_issues(history, company)
    issues += extraction
    issues += model_issues(payload, company)

    for issue in issues:
        issue['severity_rank'] = SEVERITY.get(issue['severity'], 0)
        issue.setdefault('company', company)
    issues.sort(key=lambda item: (-item['severity_rank'], item['issue_id']))

    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue['status']] = counts.get(issue['status'], 0) + 1
    blocking = [issue['issue_id'] for issue in issues
                if issue['status'] in (STATUS_EXTRACTION_ERROR, STATUS_RECONCILIATION_ERROR)]
    return {
        'company': company,
        'as_of_date': as_of,
        'years': list(years),
        'generated_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'data_review': review,
        'issues': issues,
        'issue_counts': counts,
        'blocking_issue_ids': blocking,
        'reconciliation': reconciliation_results,
        'model_checks': payload.get('checks'),
        'model_validation': payload.get('model_validation'),
        'model_error': model_error,
        'source_fingerprint': _fingerprint(review),
        'applied_overrides': applied,
        'alternative_matches': alternatives,
        'not_an_accusation': ('Screening flags numeric conditions only. A flag is not '
                              'evidence of misstatement or fraud.'),
    }


def _fingerprint(review: dict) -> str:
    """Stable digest of the extracted data set a review decision refers to."""
    import hashlib
    digest = hashlib.sha256()
    for row in review['rows']:
        digest.update(f"{row['fiscal_year']}|{row['metric']}|{row['value']}|"
                      f"{row['source_id']}|{row['source_page']}".encode())
    for override in review.get('overrides') or []:
        digest.update(f"OVERRIDE|{override['field']}|{override['fiscal_year']}|"
                      f"{override['applied_value']}".encode())
    return digest.hexdigest()
