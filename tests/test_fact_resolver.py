"""Unified financial fact read layer: provenance, PIT and missing values."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from src.agentic import fact_resolver

DB = Path('data/processed/research.db')
LATEST_PIT = '2026-12-03'
DEMO_PIT = '2025-03-30'


def _digest() -> str:
    return hashlib.sha256(DB.read_bytes()).hexdigest()


def test_full_statement_layer_replaces_the_seven_field_view():
    resolved = fact_resolver.resolve('000333', LATEST_PIT, [2023, 2024, 2025], path=DB)
    assert resolved['field_count'] > 7
    assert resolved['coverage']['all_available'] is True
    assert resolved['coverage']['required_missing_anywhere'] == []
    for period in resolved['periods']:
        assert period['total'] == resolved['field_count']
        assert period['available'] == period['total'] - len(period['missing'])
        # Optional/new disclosure lines may be absent; they are never fabricated.
        assert set(period['missing']) <= set(resolved['coverage']['optional_missing_anywhere'])
        # The seven legacy metrics remain available as a PIT-selected layer.
        assert set(period['selected_facts']) == {
            'revenue', 'operating_cash_flow', 'accounts_receivable', 'inventory',
            'cost_of_sales', 'net_profit', 'total_assets'}
        # Full-statement-only fields prove the company layer is no longer 7-field.
        for metric in ('total_liabilities', 'total_equity', 'cash_begin', 'cash_end',
                       'cfo', 'cfi', 'cff'):
            fact = period['facts'][metric]
            assert fact['status'] == 'AVAILABLE'
            assert fact['source_id'] and fact['page'] and fact['published_at']


def test_original_and_restated_cogs_are_both_preserved():
    resolved = fact_resolver.resolve('000333', LATEST_PIT, [2023, 2024], path=DB)
    original_2023 = resolved['periods'][0]['facts']['cogs']
    assert original_2023['value'] == -273_481_373
    assert original_2023['value_basis'] == fact_resolver.VALUE_ORIGINAL
    # The 2024 annual report's comparative column restates 2023 COGS upward.
    restated = {(row['metric'], row['fiscal_year']): row
                for row in resolved['restatements']}['cogs', 2023]
    assert restated['original_value'] == -273_481_373
    assert restated['restated_value'] == -276_409_404
    assert abs(restated['difference']) == 2_928_031
    assert restated['original_filing_id'] != restated['restating_filing_id']
    assert restated['restating_published_at'] > '2024-01-01'
    # The reclassification moves the same amount out of selling expense. It must not
    # be double counted as an extra profit deduction.
    selling = {(row['metric'], row['fiscal_year']): row
               for row in resolved['restatements']}['selling_expense', 2023]
    assert selling['difference'] == 2_928_031


def test_historical_pit_never_invents_a_future_filing_or_zero():
    resolved = fact_resolver.resolve('000333', DEMO_PIT, [2023, 2024, 2025], path=DB)
    years = {period['year']: period for period in resolved['periods']}
    assert years[2023]['filing'] and years[2024]['filing']
    assert years[2025]['filing'] is None
    future = years[2025]['facts']['revenue']
    assert future['status'] == fact_resolver.STATUS_MISSING
    assert future['value'] is None
    assert future['page'] is None
    assert years[2025]['available'] == 0
    assert years[2025]['missing']
    assert all(fact['published_at'] is None or fact['published_at'] <= DEMO_PIT
               for period in resolved['periods']
               for fact in period['facts'].values())


def test_balance_sheet_and_cash_identities_pass_without_a_plug():
    rows = fact_resolver.reconciliation('000333', LATEST_PIT, [2023, 2024, 2025],
                                        path=DB)
    by_id = {row['id']: row for row in rows}
    for year in (2023, 2024, 2025):
        assert by_id[f'balance_sheet_{year}']['status'] == 'PASS'
        assert abs(by_id[f'balance_sheet_{year}']['residual']) < 1
        assert by_id[f'cash_roll_forward_{year}']['status'] == 'PASS'
        assert abs(by_id[f'cash_roll_forward_{year}']['residual']) < 1
        assert by_id[f'profit_to_equity_{year}']['status'] == 'NOT_TESTABLE'
    assert all(row.get('dimension') == 'ACCOUNTING_RECONCILIATION'
               for row in rows)


def test_resolver_is_read_only():
    before = _digest()
    fact_resolver.resolve('000333', LATEST_PIT, [2023, 2024, 2025], path=DB)
    assert _digest() == before
