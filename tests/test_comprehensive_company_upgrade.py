"""Tests for full company reporting, zero-alert reporting and conservative error review."""
import shutil, sqlite3
from pathlib import Path
import pytest
from fastapi.testclient import TestClient
from src.agentic import finance, store, company_report
from src.agentic.workflow import Investigation
from src.agentic.tools import Context, ToolRegistry

CUTOFF = '2026-12-03'

@pytest.fixture(autouse=True)
def isolated_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(store,'RUN_DB',tmp_path/'runtime.sqlite')
    store.init()


def test_all_three_companies_have_grounded_full_company_reports():
    for company in finance.COMPANIES:
        report=company_report.build(company,2025,CUTOFF)
        assert len(report['periods'])==3
        assert report['current']['values_cny']['revenue']>0
        assert report['current']['ratios']['net_margin'] is not None
        assert len(report['peer_benchmark'])==3
        assert report['audit']['confirmed_reporting_errors']==0
        assert len(report['audit']['source_index'])>=7
        assert all(f['published_at']<=CUTOFF for f in report['audit']['source_index'])
        assert all(f['source_id'] and f['page'] for f in report['audit']['source_index'])
        assert len(report['narrative_findings'])>=5
        md=company_report.markdown(report)
        assert '## Executive summary' in md and '## Grounded findings' in md
        assert '## Data provenance' in md and 'No confirmed' in md


def test_zero_anomaly_still_runs_agents_and_delivers_full_report():
    result=Investigation().run('000651',2025,CUTOFF,max_rounds=2)
    # No *screening rule* fires for Gree. The cross-report cost-of-sales difference
    # between the 2023 and 2024 filings is still surfaced as a disclosure candidate,
    # which is the intended behaviour after the fiscal-year scan was widened.
    assert [c for c in result['claims'] if c['candidate_type']=='RULE_ALERT']==[]
    assert 1 <= result['metadata']['rounds_completed'] <= 2
    assert result['metadata']['early_stop_reason']
    assert len(result['company_analysis']['periods'])==3
    assert '## Financial performance by reporting year' in result['final_report_markdown']
    tools={r['tool'] for r in store.get_traces(result['run_id'])}
    assert {'get_company_profile','audit_financial_statements'}<=tools
    assert store.get_report(result['run_id'])['final_report_markdown']==result['final_report_markdown']


def test_history_point_in_time_never_uses_future_filing():
    cutoff='2025-12-31'
    report=company_report.build('000333',2025,cutoff)
    assert report['current']['values_cny']['revenue'] is None
    assert report['current']['filing_id'] is None
    assert all(s['published_at']<=cutoff for s in report['audit']['source_index'])
    assert all(p['filing_date'] is None or p['filing_date']<=cutoff for p in report['periods'])
    assert report['audit']['confirmed_reporting_errors']==0


def test_full_report_reconciles_available_identities_without_guesswork():
    report=company_report.build('000333',2025,CUTOFF)
    check=[c for c in report['audit']['checks'] if c['category']=='FORMAL_RECONCILIATION']
    by_id={c['id']:c for c in check}
    assert all(c.get('dimension')=='ACCOUNTING_RECONCILIATION' for c in check)
    for year in (2023,2024,2025):
        balance=by_id[f'balance_sheet_{year}']
        cash=by_id[f'cash_roll_forward_{year}']
        equity=by_id[f'profit_to_equity_{year}']
        assert balance['status']=='PASS' and abs(balance['residual'])<1
        assert cash['status']=='PASS' and abs(cash['residual'])<1
        # Retained earnings and dividends are still not extracted: the gap is named,
        # not silently replaced by zero or a plug.
        assert equity['status']=='NOT_TESTABLE'
        assert {'retained_earnings','dividends'} <= set(equity['required_additional_fields'])


def test_dynamic_company_and_audit_tools_are_scope_locked():
    ctx=Context('test',1,1,'000333',2025,CUTOFF)
    registry=ToolRegistry(ctx,trace=False)
    profile=registry.call('get_company_profile',{})
    assert profile['company']=='000333'
    assert len(profile['periods'])==3
    audit=registry.call('audit_financial_statements',{})
    assert audit['confirmed_reporting_errors']==0
    with pytest.raises(ValueError,match='Forbidden tool arguments'):
        registry.call('get_company_profile',{'company':'002594'})
    with pytest.raises(ValueError,match='Forbidden tool arguments'):
        registry.call('audit_financial_statements',{'as_of_date':'2099-01-01'})


def test_unfacted_new_correction_never_erases_annual_values(tmp_path):
    target=tmp_path/'research.db'
    shutil.copy2(store.DATA_DB,target)
    prior=finance.period_facts('000333',2025,CUTOFF,path=target)
    assert prior['filing'] and prior['facts']
    with sqlite3.connect(target) as db:
        db.execute('INSERT INTO filings(id,company,year,kind,published_at,path,sha256) VALUES(?,?,?,?,?,?,?)',
          ('f'*64,'000333',2025,'correction','2026-06-01','data/uploads/placeholder.pdf','f'*64))
    current=finance.period_facts('000333',2025,CUTOFF,path=target)
    assert current['filing']['id']==prior['filing']['id']
    assert current['facts']==prior['facts']


def test_api_returns_complete_report_and_markdown_even_zero_alert():
    from app import app
    client=TestClient(app)
    created=client.post('/api/investigate',json={'company':'000651','year':2025,
      'as_of_date':CUTOFF,'mode':'offline','max_rounds':1})
    assert created.status_code==200,created.text
    r=created.json()
    # No screening alert; a disclosure-version candidate may still be present and
    # must not prevent the complete report from being generated.
    assert [c for c in r['claims'] if c['candidate_type']=='RULE_ALERT']==[]
    assert r['company_analysis']['periods']
    report=client.get(f"/api/runs/{r['run_id']}/comprehensive-report")
    assert report.status_code==200
    payload=report.json()
    assert payload['company_analysis']['year']==2025
    assert '## Selected peers' in payload['final_report_markdown']
    export=client.get(f"/api/runs/{r['run_id']}/export",params={'format':'markdown'})
    assert export.status_code==200
    assert '## Cash flow' not in export.text or '## Profitability and cash flow ratios' in export.text
    assert '## Financial performance by reporting year' in export.text
    assert '## Independent Agent investigations' in export.text
