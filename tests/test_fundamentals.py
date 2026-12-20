"""Reviewed-basis fundamental analysis, extraction, exports and offline AI checks."""
from __future__ import annotations

import copy
import http.server
import json
import threading

import pytest
from fastapi.testclient import TestClient

from src.finance import fundamentals, model, model_export, statements

DB = 'data/processed/research.db'
COMPANY = '000333'
AS_OF = '2026-12-03'


@pytest.fixture(scope='module')
def payload():
    return model.run(COMPANY, DB, mode='fixed_demo')


@pytest.fixture(scope='module')
def analysis(payload):
    return fundamentals.compute(payload)


def _catalog(analysis):
    return {metric['key']: metric for metric in analysis['metrics']}


def _value(analysis, key, year):
    metric = _catalog(analysis)[key]
    return fundamentals.value_for(metric['values'], year)


def test_all_requested_categories_and_formulas_are_present(analysis):
    assert [category['key'] for category in analysis['categories']] == [
        'profitability', 'growth', 'liquidity', 'solvency', 'efficiency',
        'cashflow', 'shareholder', 'dupont', 'value_creation', 'market']
    keys = {metric['key'] for metric in analysis['metrics']}
    for key in ('gross_margin', 'roe', 'roic', 'dupont_roe', 'current_ratio',
                'quick_ratio', 'cash_ratio', 'debt_to_assets', 'interest_coverage',
                'dso', 'dio', 'dpo', 'ccc', 'cfo_to_net_profit', 'fcf', 'fcff',
                'revenue_growth', 'book_value_per_share', 'dividend_payout_ratio',
                'economic_spread', 'eva', 'pe', 'ev_ebitda', 'fcf_yield', 'fcff_yield'):
        assert key in keys, key
    assert len(analysis['statement_inputs']) >= 50
    for metric in analysis['metrics']:
        assert metric['formula']
        assert metric['definition_en'] and metric['definition_zh']
        assert metric['unit']
    assert analysis['status'] == 'OK'


def test_dupont_reconciles_to_parent_roe(analysis):
    latest = analysis['base_year']
    net_margin = _value(analysis, 'dupont_net_margin', latest)
    turnover = _value(analysis, 'dupont_asset_turnover', latest)
    multiplier = _value(analysis, 'dupont_equity_multiplier', latest)
    product = _value(analysis, 'dupont_roe', latest)
    roe = _value(analysis, 'roe', latest)
    assert product == pytest.approx(roe, rel=1e-12)
    assert product == pytest.approx(net_margin * turnover * multiplier, rel=1e-12)


def test_ratio_recalculation_matches_reviewed_statement_inputs(payload, analysis):
    values = payload['historical']['statements'][2024]['values']
    ratios = payload['historical']['ratios'][2024]
    assert _value(analysis, 'gross_margin', 2024) == pytest.approx(
        (values['revenue'] + values['cogs']) / values['revenue'], rel=1e-12)
    assert _value(analysis, 'current_ratio', 2024) == pytest.approx(
        values['current_assets'] / values['current_liabilities'], rel=1e-12)
    assert _value(analysis, 'interest_coverage', 2024) == pytest.approx(
        (values['operating_profit'] - values['finance_income'])
        / abs(values['interest_expense']), rel=1e-12)
    assert _value(analysis, 'fcf', 2024) == pytest.approx(
        values['cfo'] - abs(values['capex']), rel=1e-12)
    assert _value(analysis, 'net_debt', 2024) == pytest.approx(
        ratios['debt'] - _value(analysis, 'available_cash', 2024), rel=1e-12)
    assert _value(analysis, 'dividend_payout_ratio', 2024) == pytest.approx(
        values['cash_dividends'] / 1000.0 / values['net_profit_parent'], rel=1e-12)
    assert _value(analysis, 'book_value_per_share', 2024) == pytest.approx(
        values['equity_parent'] * 1000.0 / _value(analysis, 'shares_outstanding', 2024),
        rel=1e-9)


def test_missing_and_zero_are_not_interchangeable(payload, analysis):
    latest = analysis['base_year']
    market = fundamentals.compute(payload, share_price=50.0,
                                  share_price_date='2025-03-30',
                                  shares_outstanding=analysis['market_inputs']['shares_outstanding'])
    changed = copy.deepcopy(payload)
    values = changed['historical']['statements'][latest]['values']
    values['net_profit'] = 0.0
    values['net_profit_parent'] = 0.0
    values['current_liabilities'] = 0.0
    values['total_equity'] = 0.0
    values['interest_expense'] = None
    zero = fundamentals.compute(changed, share_price=50.0,
                                share_price_date='2025-03-30',
                                shares_outstanding=analysis['market_inputs']['shares_outstanding'])
    assert _value(zero, 'net_margin', latest) == 0.0
    assert _value(zero, 'current_ratio', latest) is None
    assert _value(zero, 'interest_coverage', latest) is None
    assert _value(zero, 'pe', latest) is None
    assert _value(zero, 'debt_to_equity', latest) is None
    assert _value(zero, 'cfo_to_net_profit', latest) is None
    assert _value(zero, 'dividend_payout_ratio', latest) is None
    # A zero profit is present as 0, not replaced by the raw statement profit.
    assert zero['statement_inputs'][next(i for i, item in enumerate(zero['statement_inputs'])
                                          if item['key'] == 'net_profit')]['values'][latest] == 0.0
    assert _value(market, 'pe', latest) is not None


def test_market_inputs_build_market_ev_and_multiples(payload, analysis):
    latest = analysis['base_year']
    shares = analysis['market_inputs']['shares_outstanding']
    a = fundamentals.compute(payload, share_price=50.0, share_price_date='2025-03-30',
                             shares_outstanding=shares)
    values = payload['historical']['statements'][latest]['values']
    ratios = payload['historical']['ratios'][latest]
    market_cap = 50.0 * shares / 1000.0
    nci = values['total_equity'] - values['equity_parent']
    nofa = next(item['values'][latest] for item in a['statement_inputs']
                if item['key'] == 'non_operating_financial_assets')
    ev = (market_cap + ratios['debt'] + nci
          - _value(a, 'available_cash', latest) - nofa)
    assert _value(a, 'market_cap', latest) == pytest.approx(market_cap)
    assert _value(a, 'enterprise_value', latest) == pytest.approx(ev)
    assert _value(a, 'pe', latest) == pytest.approx(market_cap / values['net_profit_parent'])
    assert _value(a, 'pb', latest) == pytest.approx(market_cap / values['equity_parent'])
    assert a['market_inputs']['share_price_source'] == 'USER_PROVIDED'
    assert a['market_inputs']['shares_source'] == 'USER_PROVIDED'
    assert _value(a, 'pe', 2023) is None
    assert _value(a, 'fcf_yield', latest) == pytest.approx(
        _value(a, 'fcfe', latest) / market_cap)
    assert _value(a, 'fcff_yield', latest) == pytest.approx(
        _value(a, 'fcff', latest) / ev)


def test_reviewed_override_flows_to_fundamentals():
    overridden = model.run(COMPANY, DB, mode='fixed_demo',
                           overrides={'revenue': {2024: 500_000_000.0}})
    a = fundamentals.compute(overridden)
    latest = a['base_year']
    revenue = next(item for item in a['statement_inputs'] if item['key'] == 'revenue')
    assert revenue['values'][latest] == 500_000_000.0
    assert revenue['input_status'][latest] == 'REVIEWED_CORRECTION'
    source = next(item for item in revenue['sources'] if item['field'] == 'revenue')
    assert source['overridden'] is True
    assert source['value'] == 500_000_000.0
    assert _value(a, 'gross_margin', latest) == pytest.approx(
        (500_000_000.0 + overridden['historical']['statements'][latest]['values']['cogs'])
        / 500_000_000.0, rel=1e-12)


def test_new_statement_fields_and_units_extract_from_the_real_report():
    year = statements.load_year(COMPANY, 2025, DB, as_of=AS_OF)
    values = year['values']
    assert values['interest_expense'] == 2_211_331.0
    assert values['interest_income'] == 8_444_301.0
    assert values['basic_eps'] == 5.80
    assert values['diluted_eps'] == 5.76
    assert values['shares_weighted'] == 7_559_265.0
    assert values['shares_diluted'] == 7_608_132.0
    assert values['dividend_per_10_shares'] == 43.0
    assert values['cash_dividends'] == 32_360_630_265.0
    assert values['cash_dividends_total'] == 43_965_949_849.0
    assert values['dividend_share_base'] == 7_522_863_645.0
    assert values['share_capital'] == 7_597_145.0
    assert values['trading_financial_assets'] == 710_717.0
    assert values['derivative_financial_assets'] == 2_223_159.0
    assert values['other_equity_investments'] == 29_901.0
    assert values['other_noncurrent_financial_assets'] == 4_786_089.0
    assert year['fields']['basic_eps']['unit'] == 'CNY_per_share'
    assert year['fields']['shares_weighted']['unit'] == 'thousand_shares'
    assert year['fields']['cash_dividends']['unit'] == 'CNY'
    assert year['fields']['interest_expense']['page'] > 0
    assert 'debt_investments' in year['missing']  # optional line; not fabricated as zero


def test_fundamentals_api_validates_market_inputs_and_exports_same_state():
    from app import app
    client = TestClient(app)
    model_get = client.get('/api/model/000333?mode=fixed_demo')
    assert model_get.status_code == 200
    data = model_get.json()
    context = data['model_context']
    body = {
        'mode': 'fixed_demo', 'as_of_date': None, 'session_id': None,
        'execution': 'live_api', 'model_source': 'TRADITIONAL',
        'base_model_source': 'TRADITIONAL',
        'assumptions': data['assumption_inputs'], 'scenarios': ['base', 'bull', 'bear'],
        'wacc_basis': context['wacc_basis'],
        'expected_context_hash': context['context_hash'], 'scenario': 'base',
        'language': 'zh', 'format': 'json', 'share_price': 50.0,
        'share_price_date': '2025-03-30',
        'shares_outstanding': 7_655_955_883,
    }
    response = client.post('/api/model/000333/fundamentals', json=body)
    assert response.status_code == 200
    result = response.json()
    assert result['status'] == 'OK'
    assert result['context_hash'] == context['context_hash']
    assert result['market_inputs']['market_cap'] > 0
    assert result['market_inputs']['enterprise_value'] is not None
    bad_date = dict(body, share_price_date=None)
    assert client.post('/api/model/000333/fundamentals', json=bad_date).status_code == 422
    bad_shares = dict(body, shares_outstanding=-1)
    assert client.post('/api/model/000333/fundamentals', json=bad_shares).status_code == 422
    export = client.post('/api/model/000333/export', json=dict(body, format='json'))
    assert export.status_code == 200
    exported = export.json()
    assert exported['fundamental_analysis']['market_inputs']['market_cap'] == \
        result['market_inputs']['market_cap']
    assert exported['fundamental_analysis']['market_inputs']['enterprise_value'] == \
        result['market_inputs']['enterprise_value']


def test_excel_json_and_markdown_include_the_same_fundamentals(payload):
    from openpyxl import load_workbook
    import io
    a = fundamentals.compute(payload, share_price=50.0, share_price_date='2025-03-30',
                             shares_outstanding=7_655_955_883)
    data = model_export.json_export(payload, fundamentals=a)
    assert data['fundamental_analysis']['status'] == 'OK'
    markdown = model_export.markdown_export(payload, fundamentals=a)
    assert '## Fundamental Analysis' in markdown
    assert 'Reviewed Statement Inputs' in markdown
    book = load_workbook(io.BytesIO(model_export.workbook_bytes(payload, fundamentals=a)),
                         read_only=True)
    assert 'Fundamental Analysis' in book.sheetnames
    sheet = book['Fundamental Analysis']
    assert any('Market parameters' in str(cell.value) for row in sheet.iter_rows()
               for cell in row if cell.value is not None)


def test_company_report_and_investigation_tool_use_reviewed_basis():
    from src.agentic import company_report
    from src.agentic.tools import Context, ToolRegistry
    overrides = {'revenue': {2024: 500_000_000.0}}
    report = company_report.build(COMPANY, 2025, AS_OF, path=DB, overrides=overrides)
    assert report['fundamental_basis']['basis'] == 'REVIEWED_MODEL'
    assert report['fundamental_analysis']['status'] == 'OK'
    metric = next(item for item in report['fundamental_analysis']['statement_inputs']
                  if item['key'] == 'revenue')
    assert metric['values'][2024] == 500_000_000.0
    assert metric['input_status'][2024] == 'REVIEWED_CORRECTION'
    assert 'Reviewed-basis fundamental analysis' in company_report.markdown(report)
    # The formal report periods/ratios use the same reviewed base; peer/audit facts
    # remain explicitly separate.
    period = next(item for item in report['periods'] if item['year'] == 2024)
    assert period['value_basis'] == 'REVIEWED_MODEL'
    assert period['values_cny']['revenue'] == 500_000_000.0
    assert period['sources']['revenue']['value'] == 500_000_000.0
    assert report['ratio_analysis']['value_basis'] == 'REVIEWED_MODEL'
    ratio_period = next(item for item in report['ratio_analysis']['periods']
                        if item['year'] == 2024)
    assert ratio_period['ratios']['gross_margin']['value'] is not None
    assert all(peer['value_basis'] == 'FILING_FACTS'
               for peer in report['peer_benchmark'])
    assert report['financial_analysis_basis'] == 'REVIEWED_MODEL'
    registry = ToolRegistry(Context('fundamental-test', 1, 1, COMPANY, 2025, AS_OF,
                                    overrides=overrides), DB, trace=False, use_cache=False)
    result = registry.call('get_fundamental_analysis', {})
    assert result['status'] == 'OK'
    assert result['years'] == [2023, 2024, 2025]
    assert any(item['key'] == 'revenue' and fundamentals.value_for(item['values'], 2024)
               == 500_000_000.0 for item in result['statement_inputs'])


def test_ai_forecast_prompt_uses_the_same_reviewed_fundamentals_via_local_mock_http(
        payload, monkeypatch, tmp_path):
    """A local OpenAI-compatible mock proves the live path without a paid API."""
    from src.finance import ai_forecast_llm
    received = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get('Content-Length', '0'))
            received['body'] = json.loads(self.rfile.read(length) or b'{}')
            body = json.dumps({
                'id': 'mock-chat-1', 'object': 'chat.completion', 'created': 1,
                'model': 'deepseek-flash',
                'choices': [{'index': 0, 'message': {'role': 'assistant',
                                                      'content': '{"proposals": []}'},
                             'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 10, 'completion_tokens': 2,
                          'total_tokens': 12},
            }).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv('DEEPSEEK_API_KEY', 'local-test-key-not-paid')
        monkeypatch.setenv('DEEPSEEK_BASE_URL', f'http://127.0.0.1:{server.server_port}')
        result = ai_forecast_llm.run(
            COMPANY, 'fixed_demo', '2025-03-30', DB,
            base_payload=payload, proposal_db_path=tmp_path / 'proposals.sqlite')
        assert result.get('status') != 'AI_FAILED', result
        prompt = json.dumps(received.get('body', {}), ensure_ascii=False)
        assert 'Reviewed-basis fundamental metrics' in prompt
        assert 'ROIC' in prompt
        assert 'Evidence ids' in prompt
        assert result.get('evidence_ids_available', 0) > 0
    finally:
        server.shutdown()
        server.server_close()


def test_ai_investigation_tool_loop_uses_the_real_client_against_local_mock(
        monkeypatch):
    """The tool-calling path, not only JSON mode, is exercised over localhost."""
    from src.agentic import model as agentic_model
    from src.agentic.tools import Context, ToolRegistry
    requests = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get('Content-Length', '0'))
            body = json.loads(self.rfile.read(length) or b'{}')
            requests.append(body)
            if len(requests) == 1:
                message = {
                    'role': 'assistant', 'content': '',
                    'tool_calls': [{'id': 'call-fundamental-1', 'type': 'function',
                                    'function': {'name': 'get_fundamental_analysis',
                                                 'arguments': '{}'}}],
                }
                finish = 'tool_calls'
            else:
                message = {'role': 'assistant', 'content': 'final evidence review'}
                finish = 'stop'
            payload = json.dumps({
                'id': f'mock-tool-{len(requests)}', 'object': 'chat.completion',
                'created': 1, 'model': 'deepseek-flash',
                'choices': [{'index': 0, 'message': message, 'finish_reason': finish}],
                'usage': {'prompt_tokens': 20, 'completion_tokens': 3, 'total_tokens': 23},
            }).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv('DEEPSEEK_API_KEY', 'local-test-key-not-paid')
        monkeypatch.setenv('DEEPSEEK_BASE_URL', f'http://127.0.0.1:{server.server_port}')
        registry = ToolRegistry(Context('mock-tool-loop', 1, 1, COMPANY, 2025, AS_OF),
                                DB, trace=False, use_cache=False)
        result = agentic_model.DeepSeek().tool_investigate(
            'Use the reviewed fundamental tool.', 'Review the company.', registry, max_calls=2)
        assert result['calls'][0]['name'] == 'get_fundamental_analysis'
        assert result['calls'][0]['status'] == 'OK'
        assert 'final evidence review' in result['notes']
        assert len(requests) == 2
        assert any(tool['function']['name'] == 'get_fundamental_analysis'
                   for tool in requests[0].get('tools') or [])
        assert 'fundamental' in json.dumps(requests[1]).lower()
    finally:
        server.shutdown()
        server.server_close()


def test_fundamental_ui_and_bilingual_keys_are_wired():
    from pathlib import Path
    html = Path('web/templates/index.html').read_text(encoding='utf-8')
    js = Path('web/static/model.js').read_text(encoding='utf-8')
    assert 'id="model-fundamentals-panel"' in html
    assert 'id="model-fundamentals"' in html
    for marker in ('renderFundamentals', 'fundamental-refresh', 'data-fundamental',
                   'fundamentals_market_cap', 'fundamentalSparkline',
                   'fundamentals_dupont', 'fundamentals_value_creation'):
        assert marker in js
    assert 'resetFundamentalsForNewPage' in js
