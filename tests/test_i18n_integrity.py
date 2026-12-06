"""Static integrity checks for the bilingual UI dictionaries.

The 2026-12 corruption turned Chinese values into literal ``?`` because the text
passed through a shell that could not encode it. These tests make that class of
defect fail the build instead of reaching the browser.
"""
from __future__ import annotations

import importlib.util
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
STATIC = ROOT / 'web' / 'static'
TEMPLATE = ROOT / 'web' / 'templates' / 'index.html'
SCRIPTS = ('app.js', 'memory.js', 'model.js', 'review.js', 'modes.js')
ENTRY = re.compile(r"^\s*([A-Za-z_][\w]*)\s*:\s*(['\"])(.*)\2,?\s*$")


def _audit_module():
    spec = importlib.util.spec_from_file_location('check_frontend',
                                                  ROOT / 'scripts' / 'check_frontend.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _block(source: str, language: str) -> list[str]:
    """Lines of one dictionary; files that do not define it yield nothing."""
    lines = source.splitlines()
    start = next((i for i, line in enumerate(lines)
                  if line.strip() == f'const {language} = {{'), None)
    if start is None:
        return []
    end = next(i for i, line in enumerate(lines) if i > start and line.strip() == '};')
    return lines[start + 1:end]


def _values(language: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for name in ('i18n.js', 'i18n-memory.js'):
        for line in _block((STATIC / name).read_text(encoding='utf-8'), language):
            match = ENTRY.match(line)
            if match:
                values[match.group(1)] = match.group(3)
    return values


def _keys() -> tuple[set[str], set[str]]:
    audit = _audit_module()
    en: set[str] = set()
    zh: set[str] = set()
    for name in ('i18n.js', 'i18n-memory.js'):
        source = (STATIC / name).read_text(encoding='utf-8')
        en |= audit._dictionary_keys(source, 'en')
        zh |= audit._dictionary_keys(source, 'zh')
    return en, zh


def test_dictionaries_have_identical_keys():
    en, zh = _keys()
    assert en and zh
    assert en == zh, sorted(en ^ zh)


def test_no_corrupted_placeholders_in_chinese():
    zh = _values('zh')
    assert zh
    corrupt = [key for key, value in zh.items() if '?' in value]
    assert not corrupt, corrupt


def test_every_used_key_exists_in_both_dictionaries():
    en, zh = _keys()
    used: set[str] = set()
    for name in SCRIPTS:
        text = (STATIC / name).read_text(encoding='utf-8')
        used |= set(re.findall(r"\bt\(\s*'([a-zA-Z_][\w]*)'", text))
    used |= set(re.findall(r'data-i18n="([^"]+)"', TEMPLATE.read_text(encoding='utf-8')))
    used = {key for key in used if not key.endswith('_')}
    assert not (used - en), sorted(used - en)
    assert not (used - zh), sorted(used - zh)


def test_tab_titles_are_translated():
    zh = _values('zh')
    for key, expected in (('title_model', '财务建模'), ('title_review', '财务审核'),
                          ('nav_review', '财务审核')):
        assert zh.get(key) == expected, (key, zh.get(key))


def test_chinese_values_are_actually_chinese():
    zh = _values('zh')
    exempt = {'wacc', 'json', 'csv', 'markdown', 'pdf', 'cninfo'}
    untranslated = []
    for key, value in zh.items():
        if key in exempt or key.startswith(('unit_', 'metric_')):
            continue
        if any('\u4e00' <= ch <= '\u9fff' for ch in value):
            continue
        if re.fullmatch(r'[A-Za-z0-9 /._%()\-\u2192]+', value or ''):
            continue
        untranslated.append(key)
    assert not untranslated, untranslated[:20]
