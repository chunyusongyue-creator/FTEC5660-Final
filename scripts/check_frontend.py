"""Static audit of the browser front-end.

This is a *complement* to the real-browser smoke test, not a substitute for it:
it catches the class of defects that a string search can find reliably
(use-before-initialisation at module top level, DOM ids that do not exist, missing
translation keys, duplicate ids), while ``scripts/ui_browser_smoke.mjs`` proves the
page actually runs.

Usage:
    .\\.venv\\Scripts\\python.exe scripts\\check_frontend.py
Exit code 0 = no findings, 1 = findings.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / 'web' / 'static'
TEMPLATE = ROOT / 'web' / 'templates' / 'index.html'

findings: list[str] = []


def _read(path: Path) -> str:
    return path.read_text(encoding='utf-8')


# --------------------------------------------------------------------------- #
# 1. Temporal Dead Zone: a top-level `window.X = X` evaluated before `const X`
# --------------------------------------------------------------------------- #

_DECL = re.compile(r'^(?:const|let)\s+([A-Za-z_$][\w$]*)\s*=', re.MULTILINE)
_EXPORT = re.compile(r'\bwindow\.([A-Za-z_$][\w$]*)\s*=\s*\1\b')


def audit_tdz(name: str, source: str) -> None:
    declarations = {m.group(1): m.start() for m in _DECL.finditer(source)}
    for match in _EXPORT.finditer(source):
        identifier = match.group(1)
        declared_at = declarations.get(identifier)
        if declared_at is None:
            continue
        if match.start() < declared_at:
            line = source[:match.start()].count('\n') + 1
            findings.append(
                f'{name}:{line}: TDZ - window.{identifier} exported before its '
                f'const declaration (line {source[:declared_at].count(chr(10)) + 1})')


# --------------------------------------------------------------------------- #
# 2. DOM ids referenced from JS must exist in the template
# --------------------------------------------------------------------------- #

_ID_REF = re.compile(r"""(?:qs\(|querySelector\(|getElementById\()\s*['"]#?([#\w-]+)['"]""")
_HTML_ID = re.compile(r'\bid="([^"]+)"')


def audit_dom_ids() -> None:
    html = _read(TEMPLATE)
    ids = _HTML_ID.findall(html)
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    for duplicate in duplicates:
        findings.append(f'index.html: duplicate id="{duplicate}"')
    known = set(ids)
    # ids created dynamically by JS templates are legitimate; collect those too.
    dynamic: set[str] = set()
    for path in STATIC.glob('*.js'):
        source = _read(path)
        dynamic.update(re.findall(r'id="([^"$]+)"', source))
    for path in sorted(STATIC.glob('*.js')):
        source = _read(path)
        for match in _ID_REF.finditer(source):
            target = match.group(1)
            # Skip template-literal prefixes such as "#tab-" + tab.
            if target.endswith('-') or '${' in target:
                continue
            if target not in known and target not in dynamic:
                line = source[:match.start()].count('\n') + 1
                findings.append(f'{path.name}:{line}: references missing DOM id "#{target}"')


# --------------------------------------------------------------------------- #
# 3. Every data-i18n key must exist in both dictionaries
# --------------------------------------------------------------------------- #

_KEY = re.compile(r"""([A-Za-z_][\w]*)\s*:\s*(?:'|")""")


def _dictionary_keys(source: str, block: str) -> set[str]:
    """Support both ``const en = {...}`` and ``window.X = { en: {...} }`` shapes."""
    candidates = (f'const {block} = {{', f'\n {block}: {{', f'\n  {block}: {{')
    start = next((source.index(c) for c in candidates if c in source), None)
    if start is None:
        findings.append(f'translation block "{block}" not found')
        return set()
    end = source.index('\n  };', start) if '\n  };' in source[start:] else len(source)
    return set(_KEY.findall(source[start:end]))


def audit_i18n() -> None:
    en: set[str] = set()
    zh: set[str] = set()
    for path in (STATIC / 'i18n.js', STATIC / 'i18n-memory.js'):
        source = _read(path)
        en |= _dictionary_keys(source, 'en')
        zh |= _dictionary_keys(source, 'zh')
    html = _read(TEMPLATE)
    used = set(re.findall(r'data-i18n="([^"]+)"', html))
    for key in sorted(used - en):
        findings.append(f'index.html: data-i18n="{key}" missing from the English dictionary')
    for key in sorted(used - zh):
        findings.append(f'index.html: data-i18n="{key}" missing from the Chinese dictionary')


# --------------------------------------------------------------------------- #
# 4. Script load order and duplicate listeners
# --------------------------------------------------------------------------- #

def audit_scripts() -> None:
    html = _read(TEMPLATE)
    order = re.findall(r'<script src="/static/([\w.-]+)"', html)
    for required in ('i18n.js', 'i18n-memory.js', 'app.js', 'memory.js', 'model.js', 'review.js', 'modes.js', 'ai-assist.js', 'home.js', 'workflow.js', 'bridge.js'):
        if required not in order:
            findings.append(f'index.html: missing script {required}')
    expected_order = ['i18n.js', 'i18n-memory.js', 'app.js', 'memory.js', 'model.js', 'review.js', 'modes.js', 'ai-assist.js', 'home.js', 'workflow.js', 'bridge.js']
    if order and order != sorted(order, key=expected_order.index):
        findings.append(f'index.html: unexpected script order {order}')
    for path in sorted(STATIC.glob('*.js')):
        source = _read(path)
        if 'window.ALPHA_I18N = {' in source and path.name != 'i18n.js':
            # i18n.js must define the object first; the overlay may only extend it.
            if 'Object.assign(window.ALPHA_I18N' not in source:
                findings.append(f'{path.name}: overwrites window.ALPHA_I18N')
        if source.count("addEventListener('DOMContentLoaded'") > 1:
            findings.append(f'{path.name}: duplicate DOMContentLoaded listeners')


# --------------------------------------------------------------------------- #
# 5. Shared helpers actually exported
# --------------------------------------------------------------------------- #

def audit_exports() -> None:
    app = _read(STATIC / 'app.js')
    for helper in ('t', 'clean', 'qs', 'fmt', 'metricName', 'alphaWorkspaceId'):
        if f'window.{helper}=' not in app.replace(' ', ''):
            findings.append(f'app.js: window.{helper} is not exported for memory.js')
    memory = _read(STATIC / 'memory.js')
    for helper in ('window.t', 'window.clean', 'window.qs'):
        if helper not in memory:
            findings.append(f'memory.js: expected to use {helper}')


def main() -> int:
    for name in ('app.js', 'memory.js', 'i18n.js', 'i18n-memory.js'):
        audit_tdz(name, _read(STATIC / name))
    audit_dom_ids()
    audit_i18n()
    audit_scripts()
    audit_exports()
    report = {'findings': findings, 'count': len(findings)}
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if not findings else 1


if __name__ == '__main__':
    raise SystemExit(main())
