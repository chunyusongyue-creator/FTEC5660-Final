"""Front-end correctness tests that execute the real browser scripts offline.

Two layers:

* ``scripts/check_frontend.py`` - static audit (TDZ ordering, DOM ids, i18n keys,
  script order). Fast, no Node required.
* ``scripts/frontend_runtime_check.mjs`` - loads ``index.html`` into a minimal DOM
  implemented in Node and actually runs ``i18n.js``, ``i18n-memory.js``,
  ``app.js`` and ``memory.js``, then drives navigation, filters, language switch
  and the Knowledge Base panels.

The runtime test also proves it can catch the regression that broke the UI:
a copy of ``app.js`` with the export block moved back above ``const fmt`` must
fail with ``ReferenceError: Cannot access 'fmt' before initialization``.

Skip the Node layer with ``ALPHA_SKIP_NODE_UI=1`` (e.g. on a machine without Node);
the static layer always runs.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
APP_JS = ROOT / 'web' / 'static' / 'app.js'
NODE = shutil.which('node')

requires_node = pytest.mark.skipif(
    NODE is None or os.getenv('ALPHA_SKIP_NODE_UI') == '1',
    reason='Node.js is required for the offline front-end runtime check')


def _run(cmd: list[str], timeout: int = 120, *, extra_env: dict | None = None) -> subprocess.CompletedProcess:
    # Node writes UTF-8 (translations contain Chinese); the Windows console default
    # is GBK, so decode explicitly instead of letting subprocess guess.
    env = {**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONUTF8': '1', **(extra_env or {})}
    return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                          encoding='utf-8', errors='replace', timeout=timeout,
                          env=env)


def test_static_audit_reports_no_findings():
    result = _run([sys.executable, 'scripts/check_frontend.py'])
    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report['findings'] == []


def test_shared_helpers_are_exported_after_initialisation():
    """The exact defect that broke the UI: export before ``const fmt``."""
    source = APP_JS.read_text(encoding='utf-8')
    fmt_decl = source.index('const fmt=')
    metric_decl = source.index('const metricName=')
    export_at = source.index('window.fmt=fmt')
    workspace_export = source.index('window.alphaWorkspaceId=workspaceId')
    assert export_at > fmt_decl, 'window.fmt exported before const fmt (TDZ)'
    assert export_at > metric_decl, 'window.fmt exported before const metricName'
    assert workspace_export > metric_decl

    # The same defect must be absent for every exported helper.
    for helper in ('t', 'clean', 'qs'):
        declaration = source.index(f'const {helper}')
        assert source.index(f'window.{helper}={helper}') > declaration, helper


def test_app_and_ui_are_served_by_the_same_fastapi_process():
    """The UI is not a separate deployment: one origin serves page, assets and API."""
    from app import app
    client = TestClient(app)
    page = client.get('/')
    assert page.status_code == 200
    html = page.text
    for asset in ('/static/i18n.js', '/static/i18n-memory.js',
                  '/static/app.js', '/static/memory.js'):
        assert asset in html
    # Local assets only: no CDN or second origin is involved.
    assert 'src="http' not in html and "src='http" not in html

    served = client.get('/static/app.js')
    assert served.status_code == 200
    body = served.text
    assert body.index('const fmt=') < body.index('window.fmt=fmt'), \
        'the served bundle still contains the TDZ ordering'
    assert body.index('const metricName=') < body.index('window.fmt=fmt')
    # The API the page calls is on the same client.
    assert client.get('/api/health').status_code == 200


@requires_node
def test_frontend_scripts_run_without_errors_and_render_the_dashboard(tmp_path):
    report_file = tmp_path / 'frontend_report.json'
    result = _run([NODE, 'scripts/frontend_runtime_check.mjs'],
                  extra_env={'ALPHA_UI_REPORT': str(report_file)})
    assert result.returncode == 0, (result.stdout + result.stderr)[-4000:]
    assert report_file.is_file(), result.stdout[-2000:]
    report = json.loads(report_file.read_text(encoding='utf-8'))
    assert report['failed'] == 0, report['failures']
    assert report['initError'] == []
    assert report['checks'] >= 63
    for expected in ('KPI cards rendered', 'peer table populated',
                     'revenue chart renders SVG', 'cash-flow chart renders SVG',
                     'navigation: knowledge', 'knowledge sub-page: rag',
                     'Chinese switch applies translations',
                     'Start Investigation has a click handler',
                     '[degraded] overview still renders when another API fails',
                     '[degraded] Wiki failure is explained instead of a blank panel',
                     '[degraded] existing run is summarised with a truthful mode badge',
                     '[degraded] Open Last Investigation requests that exact run',
                     '[degraded] invalid run ID is rejected before any request',
                     '[degraded] recovery issues an explicit import request',
                     '[degraded] recovery failure is reported to the analyst',
                     'modelling page opens',
                     'model checks report PASS',
                     'historical statements table is populated',
                     'forecast statements table is populated',
                     'DCF panel shows enterprise and equity value',
                     'three scenario buttons and sensitivity grid render',
                     'cash basis panel separates monetary funds and equivalents',
                     'liability classification panel renders three buckets',
                     'cash-flow table exposes operating other liabilities and CFO recomputation',
                     'limitations are listed in the page',
                     'financial review page opens',
                     'review status shows the session and data version',
                     'data review table renders extracted rows',
                     'issue table renders screened issues',
                     'reviewed model summary is rendered',
                     'review page offers both mode entries',
                     'offline and live runtime controls are rendered',
                     'external provider and upload controls are rendered',
                     'AI panel renders in the offline DOM',
                     'AI panel shows the empty state before any run',
                     'AI panel keys exist in both dictionaries',
                     'Home exposes two business cards',
                     'review entry is visible and wired'):
        match = next((r for r in report['results'] if r['name'] == expected), None)
        assert match is not None, expected
        assert match['ok'] is True, (expected, match['detail'])


@requires_node
def test_runtime_check_catches_the_tdz_regression(tmp_path):
    """A deliberately broken copy must fail with the exact browser error."""
    source = APP_JS.read_text(encoding='utf-8')
    block_start = source.index('// Expose read-only helpers')
    block_end = source.index('window.alphaWorkspaceId=workspaceId;') + len(
        'window.alphaWorkspaceId=workspaceId;\n')
    block = source[block_start:block_end]
    broken = source.replace(block, '', 1)
    anchor = '};\nconst fmt='
    assert anchor in broken
    broken = broken.replace(anchor, '};\n' + block + 'const fmt=', 1)
    broken_file = tmp_path / 'broken_app.js'
    broken_file.write_text(broken, encoding='utf-8')

    result = _run([NODE, 'scripts/frontend_runtime_check.mjs', '--app', str(broken_file)])
    assert result.returncode != 0, 'the runtime check failed to catch the TDZ regression'
    assert "Cannot access 'fmt' before initialization" in result.stdout
    assert 'FAIL  all front-end scripts evaluate without throwing' in result.stdout


def test_expected_negative_http_accounting():
    """Registered negative responses are absorbed once; unexpected ones still fail."""
    import subprocess
    node = 'node'
    result = subprocess.run(
        [node, 'scripts/test_http_expectations.mjs'],
        cwd=str(ROOT), capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, (result.stdout + result.stderr)[-2000:]
    assert 'HTTP EXPECTATIONS: 6/6 PASS' in result.stdout
