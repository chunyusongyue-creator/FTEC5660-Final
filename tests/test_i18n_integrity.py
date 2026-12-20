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
SCRIPTS = ('app.js', 'memory.js', 'model.js', 'review.js', 'modes.js',
           'ai-assist.js', 'workflow.js', 'home.js', 'bridge.js')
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
        used |= set(re.findall(r"\b(?:t|tr)\(\s*'([a-zA-Z_][\w]*)'", text))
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


def test_every_dynamic_model_field_has_a_metric_key():
    from src.finance import statements
    en, zh = _keys()
    missing_en = sorted('metric_' + field for field in statements.FIELDS if
                        'metric_' + field not in en)
    missing_zh = sorted('metric_' + field for field in statements.FIELDS if
                        'metric_' + field not in zh)
    assert not missing_en, missing_en[:20]
    assert not missing_zh, missing_zh[:20]


def test_placeholders_and_shared_tags_are_translated():
    en, zh = _keys()
    html = TEMPLATE.read_text(encoding='utf-8')
    keys = set(re.findall(r'data-placeholder="([^"]+)"', html))
    keys |= {
        'ui_financial_intelligence', 'ui_local_research_system',
        'ui_breadcrumb_research', 'ui_evidence_driven', 'ui_ashare',
        'ui_source_linked', 'ui_cash_conversion', 'ui_not_saved_facts',
        'ui_auditable', 'ui_human_in_loop', 'ui_reviewed_knowledge',
        'ui_controlled_ingest', 'ui_manual_attestation',
        'ui_knowledge_layers', 'ui_approved_reusable', 'ui_transferable',
        'ui_candidate_until_reviewed', 'ui_lifecycle', 'ui_audit',
        'ui_unverified_reference', 'ui_illustrative', 'ui_editable',
        'ui_operating_debt_unclassified', 'ui_cash_basis_tag',
        'ui_what_if', 'ui_a_f_ablation', 'ui_plan', 'ui_investigate',
        'ui_verify', 'ui_reflect', 'ui_review', 'ui_not_started_tag',
        'ui_checking_service', 'ui_page_title',
    }
    assert not (keys - en), sorted(keys - en)
    assert not (keys - zh), sorted(keys - zh)


def test_language_switch_has_dynamic_rerender_hooks():
    app = (STATIC / 'app.js').read_text(encoding='utf-8')
    model = (STATIC / 'model.js').read_text(encoding='utf-8')
    for marker in ('alphaRenderModelLanguage', 'alphaRenderReview',
                   'alphaRenderAiAssist', 'alphaRedrawWorkflow',
                   'alphaRedrawModes', 'alphaRedrawKnowledge'):
        assert marker in app, marker
    assert 'captureAssumptionDraft' in model
    assert 'restoreAssumptionDraft' in model
    assert 'data-i18n' in (STATIC / 'model.js').read_text(encoding='utf-8') or \
        "tr('metric_'" in model or 'metricLabel' in model


def test_no_question_mark_corruption_or_legacy_model_placeholder():
    for path in list(STATIC.glob('*.js')) + [TEMPLATE]:
        text = path.read_text(encoding='utf-8')
        assert '\ufffd' not in text, path.name
        assert '????' not in text, path.name
        assert 'pdf p.' not in text, path.name
    model = (STATIC / 'model.js').read_text(encoding='utf-8')
    assert 'Monetary funds (????)' not in model
    assert "tr('metric_' + key)" in model


def test_english_dictionary_has_no_chinese_ui_labels():
    en = _values('en')
    assert en
    chinese = [key for key, value in en.items()
               if any('\u4e00' <= ch <= '\u9fff' for ch in value)]
    assert not chinese, chinese[:20]


def test_review_rule_and_trigger_templates_are_complete():
    en, zh = _keys()
    rules = (
        'revenue_cashflow', 'receivables_revenue', 'inventory_revenue',
        'profit_cashflow', 'assets_equals_liabilities_plus_equity',
        'cash_roll_forward', 'cross_filing_comparative', 'unit_consistency',
        'sign_convention', 'balance_sheet_balances', 'cash_flow_ties',
        'cfo_reconciles_from_detail', 'drivers_within_bounds',
        'driver_plausibility', 'operating_other_liab_ratio_stable',
        'cash_basis_gap_constant', 'unclassified_liabilities_held_constant',
    )
    categories = ('growth', 'reconciliation', 'disclosure', 'extraction', 'model')
    triggers = (
        'growth', 'profit_cashflow', 'assets_equals_liabilities_plus_equity',
        'cash_roll_forward', 'cross_filing_comparative', 'unit_consistency',
        'sign_convention', 'driver_plausibility', 'model_check', 'model_validation',
    )
    required = (['review_rule_' + rule for rule in rules]
                + ['review_category_' + category for category in categories]
                + ['review_trigger_' + trigger for trigger in triggers]
                + ['review_verification_extracted_not_manually_verified',
                   'review_verification_supported', 'review_warning_missing_value',
                   'review_basis_consolidated', 'review_classification_missing_source_document',
                   'review_input_basis_reviewed_overrides_applied'])
    missing_en = sorted(key for key in required if key not in en)
    missing_zh = sorted(key for key in required if key not in zh)
    assert not missing_en, missing_en
    assert not missing_zh, missing_zh
    review = (STATIC / 'review.js').read_text(encoding='utf-8')
    for marker in ('triggerLabel', 'issue.rule', 'issue.difference', 'review_trigger_growth',
                   'review_trigger_profit_cashflow', 'issueTitle', 'verificationLabel',
                   'severityLabel', 'review_run'):
        assert marker in review, marker
    assert "esc(issue.trigger)" not in review


def test_data_source_labels_and_language_rerender():
    en, zh = _values('en'), _values('zh')
    expected_en = {
        'ds_title': 'Data Source', 'ds_source': 'Dataset', 'ds_sample': 'Sample',
        'ds_load': 'Load Dataset', 'ds_upload': 'Upload Financial Report',
    }
    expected_zh = {
        'ds_title': '数据来源', 'ds_source': '数据集', 'ds_sample': '示例',
        'ds_load': '加载数据集', 'ds_upload': '上传财报',
    }
    for key, value in expected_en.items():
        assert en[key] == value, (key, en[key])
        assert zh[key] == expected_zh[key], (key, zh[key])
    workflow = (STATIC / 'workflow.js').read_text(encoding='utf-8')
    assert 'function renderDatasets' in workflow
    assert 'renderDatasets(q(\'#dataset-select\')?.value)' in workflow
    assert 'renderSteps();' in workflow
    assert 'window.alphaRedrawWorkflow' in workflow


def test_model_range_tag_is_dynamic_and_dcf_tax_is_not_fabricated():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert html.count('id="model-range-tag"') == 1
    assert 'id="review-range-tag"' in html
    model = (STATIC / 'model.js').read_text(encoding='utf-8')
    for marker in ('historyYears', 'forecastYears', 'model_tax'):
        assert marker in model, marker
    assert "pct(d.tax_rate)" not in model
    en, zh = _values('en'), _values('zh')
    assert en['model_tax'] == 'Annual forecast tax rates'
    assert zh['model_tax'] == '年度预测税率'


def test_english_date_display_layer_keeps_native_date_input():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert html.count('type="date"') == 2
    assert html.count('class="date-field"') == 2
    assert html.count('data-date-display') == 2
    assert 'value="2026-12-03"' in html
    app = (STATIC / 'app.js').read_text(encoding='utf-8')
    for marker in ('refreshDateDisplays', 'wireDateDisplays', 'syncDateLanguage'):
        assert marker in app, marker
    css = (STATIC / 'app.css').read_text(encoding='utf-8')
    assert 'html[lang="en"] .date-field input[type=date]' in css
    assert 'html[lang="en"] .date-field .date-display' in css
    assert 'color:transparent' in css



def test_native_file_inputs_remain_upload_inputs_with_localized_chrome():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert html.count('type="file"') == 2
    assert html.count('class="file-picker"') == 2
    assert html.count('data-file-name') == 2
    assert 'data-i18n="file_choose"' in html
    # The empty/selected filename is refreshed by app.js, not by data-i18n.
    # The native input stays the FormData source and keeps its validation contract.
    assert 'name="file" type="file" accept="application/pdf,.pdf" required' in html
    assert 'name="file" type="file" accept="application/pdf"' in html
    app = (STATIC / 'app.js').read_text(encoding='utf-8')
    for marker in ('refreshFileLabels', 'wireFilePickers', 'input.files'):
        assert marker in app, marker
    assert "t('file_none')" in app
    en, zh = _keys()
    assert 'file_choose' in en and 'file_choose' in zh
    assert 'file_none' in en and 'file_none' in zh


def test_date_inputs_keep_date_type_and_iso_values():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert 'id="asof" type="date" value="2026-12-03"' in html
    assert 'name="published_at" type="date" value="2026-12-03"' in html
    assert re.search(r'<input\b[^>]*id="asof"[^>]*type="date"', html)
    app = (STATIC / 'app.js').read_text(encoding='utf-8')
    assert 'syncDateLanguage' in app
    assert 'type="date"' in html
    assert '2026-12-03' in html


def test_source_id_label_is_localized_without_changing_field_name():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert '<label for="curate-source-id" data-i18n="source_id_label">Source ID</label>' in html
    assert 'id="curate-source-id"' in html
    en, zh = _keys()
    assert 'source_id_label' in en and 'source_id_label' in zh


def test_preset_query_default_is_translatable_but_user_input_is_preserved():
    html = TEMPLATE.read_text(encoding='utf-8')
    assert 'id="curate-query"' in html
    assert 'data-default-en="revenue"' in html
    assert 'data-default-zh="营业收入"' in html
    app = (STATIC / 'app.js').read_text(encoding='utf-8')
    assert 'syncDefaultQuery' in app
    assert 'dataset.userEdited' in app
    assert "addEventListener('input'" in app
