"""Regression tests for the offline independent financial recalculator.

The uploaded-mode test uses the deterministic bundled seed to create a genuine
composed anchor year (actual Q3 YTD plus an estimated Q4).  It does not depend on
any private WorkBuddy export or live provider call.
"""
from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

from src.finance import fundamentals, model

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts' / 'independent_financial_recalc.py'
DB = ROOT / 'data' / 'processed' / 'research.db'
COMPANY = '000333'
UPLOADED_AS_OF = '2026-12-03'


def _run_recalc(export_path: Path, out_path: Path) -> dict:
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), '--export', str(export_path),
         '--out', str(out_path), '--db', str(DB)],
        cwd=ROOT, capture_output=True, text=True, encoding='utf-8',
        errors='replace', check=False)
    assert completed.returncode == 0, completed.stdout + '\n' + completed.stderr
    return json.loads(out_path.read_text(encoding='utf-8'))


def test_fixed_demo_independent_recalc_keeps_49_checks(tmp_path):
    result = _run_recalc(
        ROOT / 'docs/acceptance_artifacts/revision_5/formal_exports'
        / 'Midea_000333_Traditional_FixedDemo_three-statement-dcf-5_2025-03-30.json',
        tmp_path / 'fixed-recalc.json')
    assert result['failed'] == 0
    assert result['skipped'] == []
    assert result['passed'] == 49
    names = {item['name'] for item in result['checks']}
    assert 'fundamental_ratio_2024_roa' in names
    assert not any(name.startswith('fundamental_ratio_2026_') for name in names)


def test_uploaded_composed_year_recalc_passes_without_false_2026_metrics(tmp_path):
    payload = model.run(COMPANY, DB, mode='uploaded', as_of=UPLOADED_AS_OF)
    analysis = fundamentals.compute(payload)
    assert analysis['years'] == [2023, 2024, 2025]
    export = tmp_path / 'uploaded-export.json'
    export.write_text(json.dumps(
        {'model': payload, 'fundamental_analysis': analysis},
        ensure_ascii=False, indent=1), encoding='utf-8')
    result = _run_recalc(export, tmp_path / 'uploaded-recalc.json')
    assert result['failed'] == 0
    assert result['skipped'] == []
    # V5.2 continuation extraction now exposes the composed year's opening cash
    # (prior cash_end) and Q3 cash-flow fields, adding the cash_roll_2026 check.
    assert result['passed'] == 89
    cash_roll = next(item for item in result['checks']
                     if item['name'] == 'cash_roll_2026')
    assert cash_roll['status'] == 'PASS'
    names = [item['name'] for item in result['checks']]
    assert not any(name.startswith('fundamental_ratio_2026_') for name in names)
    assert sum(name.startswith('fundamental_ratio_') for name in names) == 30
    assert sum(name.startswith('composed_bridge_2026_') for name in names) == 15
    assert names.count('fundamental_scope_excludes_composed_year') == 1
    bridge = [item for item in result['checks']
              if item['name'].startswith('composed_bridge_2026_')]
    assert all(item['status'] == 'PASS' for item in bridge)


def test_recalc_script_is_company_year_and_unit_neutral():
    source = SCRIPT.read_text(encoding='utf-8')
    tree = ast.parse(source)
    modules = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.append(node.module or '')
    assert not any(name == 'src' or name.startswith('src.')
                   for name in modules)
    assert '000333' not in source
    assert '273,481,373' not in source
    assert '2928031' not in source
    assert '* 1000.0' not in source


def test_byd_export_recalculates_without_midea_hardcoding(tmp_path):
    payload = model.run('002594', DB, mode='uploaded', as_of='2026-03-31')
    analysis = fundamentals.compute(payload)
    export = tmp_path / 'byd-export.json'
    export.write_text(json.dumps(
        {'model': payload, 'fundamental_analysis': analysis},
        ensure_ascii=False, indent=1), encoding='utf-8')
    result = _run_recalc(export, tmp_path / 'byd-recalc.json')
    assert result['failed'] == 0
    assert result['company'] == '002594'
    assert result['unit'] == payload['unit']
    assert any(item['name'] == 'dcf_valuation_checks'
               for item in result['skipped'])
