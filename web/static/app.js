/* AlphaResearch UI: English by default, zero changes to API financial/source payloads. */
'use strict';
const qs = s => document.querySelector(s);
const all = s => [...document.querySelectorAll(s)];
const clean = s => String(s ?? '').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;');
function refreshFileLabels(){
  for(const input of all('input[type=file]')){
    const label=input.closest('.file-picker')?.querySelector('.file-name');
    if(!label)continue;
    const files=input.files?Array.from(input.files):[];
    label.textContent=files.length?files.map(file=>file.name).join(', '):t('file_none');
  }
}
function wireFilePickers(){
  for(const input of all('input[type=file]')){
    if(input.dataset.fileWired)continue;
    input.dataset.fileWired='1';
    input.addEventListener('change',refreshFileLabels);
    const form=input.closest('form');
    if(form&&!form.dataset.fileResetWired){
      form.dataset.fileResetWired='1';
      form.addEventListener('reset',()=>setTimeout(refreshFileLabels,0));
    }
  }
  refreshFileLabels();
}
function refreshDateDisplays(){
  for(const input of all('input[type=date]')){
    const display=input.closest('.date-field')?.querySelector('[data-date-display]');
    if(display)display.textContent=input.value||'—';
  }
}
function wireDateDisplays(){
  for(const input of all('input[type=date]')){
    if(input.dataset.dateWired)continue;
    input.dataset.dateWired='1';
    input.addEventListener('input',refreshDateDisplays);
    input.addEventListener('change',refreshDateDisplays);
  }
  refreshDateDisplays();
}
function syncDateLanguage(){
  for(const input of all('input[type=date]')){
    input.lang=state.language==='zh'?'zh-CN':'en';
  }
  refreshDateDisplays();
}
function syncDefaultQuery(){
  const input=qs('#curate-query');
  if(!input)return;
  const defaults={en:input.dataset.defaultEn||'',zh:input.dataset.defaultZh||''};
  const previous=input.dataset.lastDefault||defaults.en;
  const current=defaults[state.language]||defaults.en;
  if(!input.dataset.userEdited&&(input.value===previous||input.value===''||input.value===defaults.en||input.value===defaults.zh)){
    input.value=current;
  }
  input.dataset.lastDefault=current;
  input.lang=state.language==='zh'?'zh-CN':'en';
}
const validLang = v => v === 'zh' ? 'zh' : 'en';
const preferences={
  get:key=>{try{return localStorage.getItem(key)}catch{return null}},
  set:(key,value)=>{try{localStorage.setItem(key,value)}catch{ /* Storage unavailable: UI remains usable this session. */ }}
};
function freshWorkspaceId(){
  if(typeof crypto.randomUUID==='function')return crypto.randomUUID();
  const bytes=new Uint8Array(16);crypto.getRandomValues(bytes);bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
  const hex=[...bytes].map(x=>x.toString(16).padStart(2,'0')).join('');
  return [hex.slice(0,8),hex.slice(8,12),hex.slice(12,16),hex.slice(16,20),hex.slice(20)].join('-');
}
const savedLanguage=preferences.get('alpha-language-v1');
const existingWorkspace=preferences.get('alpha-workspace-v1');
const workspaceId=existingWorkspace||freshWorkspaceId();
if(!existingWorkspace)preferences.set('alpha-workspace-v1',workspaceId);
const state = {
  language:validLang(savedLanguage), tab:'home', report:null, selectedRunId:null,
  activeRunId:null, pollTimer:null, companyInfo:[], financialSeries:null,
  history:[], wiki:[], wikiDetail:null, comparison:null, whatif:null, watch:null,
  trace:null, diff:null, curations:null, health:null, overviewToken:0
};
const t=(key,vars={})=>{
  const dict=window.ALPHA_I18N?.[state.language] || {};
  // A missing or non-string key must never throw: the UI keeps rendering.
  const safeKey=typeof key==='string'?key:String(key??'');
  const raw=dict[safeKey] ?? window.ALPHA_I18N?.en?.[safeKey] ?? safeKey;
  return raw.replace(/\{\{(\w+)\}\}/g,(_,k)=>String(vars[k]??''));
};
const fmt=(n,d=2)=>n==null||!Number.isFinite(Number(n))?'—':Number(n).toLocaleString(state.language==='zh'?'zh-CN':'en-US',{maximumFractionDigits:d,minimumFractionDigits:d});
const pct=n=>n==null?'—':fmt(n*100,2)+'%';
const billion=n=>n==null?'—':fmt(n/1e9,2);
const num=n=>Number(n)||0;
const inp=()=>({company:qs('#company').value,year:Number(qs('#year').value),as_of_date:qs('#asof').value,mode:qs('#mode').value,max_rounds:Number(qs('#rounds').value)});
const companyName=code=>(state.language==='zh'?{'000333':'美的集团','000651':'格力电器','002594':'比亚迪'}:{'000333':'Midea Group','000651':'Gree Electric','002594':'BYD'})[code]||code;
const metricName=metric=>{const alias={operating_cash_flow:'cfo',cost_of_sales:'cogs',accounts_receivable:'accounts_receivable',total_assets:'total_assets',net_profit:'net_profit',inventory:'inventory',revenue:'revenue'};const key=alias[metric]||metric;const value=t('metric_'+key);return value==='metric_'+key?t(metric):value};
const modeLabel=mode=>mode==='deepseek'?t('app_live_tag'):t('app_offline_tag');
const unitLabel=unit=>{const key=({CNY_thousand:'unit_thousand',CNY_yuan:'unit_yuan',CNY_ten_thousand:'unit_ten_thousand',CNY_million:'unit_million',CNY_hundred_million:'unit_hundred_million'})[unit]||'';if(!key)return String(unit||'—');const value=t(key);return value===key?String(unit):value};
// Expose read-only helpers so the knowledge/memory module can render consistently
// without duplicating escaping or translation logic.
window.t=t;window.clean=clean;window.qs=qs;window.fmt=fmt;window.metricName=metricName;window.modeLabel=modeLabel;window.unitLabel=unitLabel;
window.alphaWorkspaceId=workspaceId;
window.alphaDownload=download;
// The active review/model scope is server-authoritative in a reviewed session.
// Fixed Demo always resolves to Midea; Uploaded mode uses the current session or
// the explicit production company field.
window.alphaModelCompany=()=>{
  if((window.alphaModelMode||'uploaded')==='fixed_demo')return '000333';
  const dataset=window.alphaModelDataset;
  if(dataset&&dataset.company)return String(dataset.company);
  return String(qs('#external-company')?.value||qs('#company')?.value||'000333').trim()||'000333';
};
window.alphaModelBase=()=>`/api/model/${encodeURIComponent(window.alphaModelCompany())}`;
window.alphaCompanySlug=code=>{
  const builtin={'000333':'midea','000651':'gree','002594':'byd'};
  return builtin[String(code)]||String(code||'company').toLowerCase();
};
const statusKey=s=>({SUPPORTED:'supported',CONTRADICTED:'contradicted',INSUFFICIENT:'insufficient',REVIEW_REQUIRED:'review_required',PASS:'pass',MATCH:'pass',PENDING_HUMAN_REVIEW:'pending_review',WAITING_FOR_EVIDENCE:'waiting_evidence',NO_ALERT:'no_alert',QUEUED:'queued',RUNNING:'running',REVIEW_RUNNING:'review_running',REVIEW_FAILED:'review_failed',CANCELLED:'cancelled',FAILED:'failed',SUPPORTED_RISK_SIGNAL:'status_supported_risk_signal',CONFIRMED_RECONCILIATION_ERROR:'status_confirmed_reconciliation_error',EXPLAINED_DIFFERENCE:'status_explained_difference',INSUFFICIENT_EVIDENCE:'status_insufficient_evidence',NOT_TESTABLE:'status_not_testable',EXTRACTION_ERROR:'status_extraction_error',UNRESOLVED_DISCLOSURE_CONFLICT:'status_unresolved_disclosure_conflict',VERIFIED:'status_verified',UNVERIFIED:'status_unverified',PENDING:'status_pending',BLOCKED:'status_blocked',MODEL_READY:'status_model_ready',MODEL_GENERATED:'status_model_generated',APPROVED:'status_approved',REJECTED:'status_rejected',CANDIDATE:'status_candidate',CONTESTED:'status_contested',SUPERSEDED:'status_superseded',REVOKED:'status_revoked',SCREENED:'review_status_screened',AWAITING_FINANCIAL_REVIEW:'review_status_awaiting',CORRECTION_PENDING_VERIFICATION:'review_status_correction',REVIEW_ACCEPTED:'review_status_accepted',STOPPED_INSUFFICIENT_DATA:'review_status_stopped',AWAITING_DOCUMENT_SUPPLEMENT:'review_status_supplement',DATA_READY:'review_status_data_ready',INVESTIGATING:'review_status_investigating'})[s]||null;
const labelStatus=s=>statusKey(s)?t(statusKey(s)):String(s||'—');
const tag=s=>`<span class="status-tag ${['INSUFFICIENT','REVIEW_REQUIRED','WAITING_FOR_EVIDENCE'].includes(s)?'warn':['CONTRADICTED','FAILED'].includes(s)?'bad':['NO_ALERT'].includes(s)?'neutral':''}">${clean(labelStatus(s))}</span>`;
window.labelStatus=labelStatus;
const missingText=msg=>{
  if(typeof msg!=='string')return '';
  if(msg.startsWith('Independent primary-source explanation'))return t('missing_cause');
  if(msg.startsWith('Required comparison-year'))return t('missing_prior');
  if(msg.startsWith('Missing required original source')||msg.startsWith('Unresolvable or future source'))return t('missing_source')+' · '+msg.split(': ').slice(-1)[0];
  if(msg.startsWith('Extracted literal not found'))return t('missing_literal')+' · '+msg.split(': ').slice(-1)[0];
  if(msg.startsWith('No visible disclosure versions'))return t('missing_version');
  if(msg.startsWith('Unresolvable or future original page'))return t('missing_page');
  return msg; // Unknown model/source statements remain unmodified and un-translated.
};
const summaryText=r=>r.company_analysis?t('analysis_generated_summary'):r.metadata?.wiki_reused_claim_count&&r.metadata?.rounds_completed===0?t('summary_cache'):r.status==='NO_ALERT'?t('summary_noalert'):t('summary_default');
const ruleName=c=>{
  if(c.rule==='revenue_cashflow')return t('label_cash_divergence');
  if(c.rule==='receivables_revenue')return t('label_receivable_growth');
  if(c.rule==='inventory_revenue')return t('label_inventory');
  if(c.rule==='disclosure_consistency')return `${metricName(c.metric||c.supporting_evidence?.[0]?.metric)} ${c.financial_year||''} · ${t('label_disclosure')}`;
  // External/custom claims keep source titles verbatim; do not pretend machine translation.
  return c.title||t('label_generic_alert');
};
const appUrl=(path)=>path;
async function req(url,options={}){
  const headers={'X-Workspace-ID':workspaceId,...(options.body instanceof FormData?{}:{'Content-Type':'application/json'}),...(options.headers||{})};
  const response=await fetch(appUrl(url),{...options,headers});
  const text=await response.text();let body;
  try{body=JSON.parse(text)}catch{body={detail:text}}
  if(!response.ok)throw new Error(typeof body.detail==='string'?body.detail:JSON.stringify(body.detail||body).slice(0,450));
  return body;
}
async function download(url,filename){
  const response=await fetch(appUrl(url),{headers:{'X-Workspace-ID':workspaceId}});
  if(!response.ok)throw new Error((await response.text()).slice(0,250));
  const blob=await response.blob();const objectUrl=URL.createObjectURL(blob);
  const link=document.createElement('a');link.href=objectUrl;link.download=filename;
  document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(objectUrl),10000);
}
let toastTimer;
function toast(msg,error=false){const el=qs('#toast');el.textContent=msg;el.classList.remove('hidden');el.classList.toggle('error',error);clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.add('hidden'),5000)}
function captureFormInputs(){
  const items=[];
  for(const el of all('main input, main textarea, main select')){
    if(el.id==='language'||el.type==='file')continue;
    let selector=null;
    if(el.id)selector='#'+el.id;
    else if(el.dataset?.key&&el.dataset?.year)selector=`[data-key="${el.dataset.key}"][data-year="${el.dataset.year}"]`;
    else if(el.dataset?.scalar)selector=`[data-scalar="${el.dataset.scalar}"]`;
    else if(el.name)selector=`[name="${el.name}"]`+(el.type==='radio'?`[value="${el.value}"]`:'');
    if(!selector)continue;
    items.push({selector,value:el.value,checked:!!el.checked,type:el.type});
  }
  return items;
}
function restoreFormInputs(items){
  for(const item of items||[]){
    const el=document.querySelector('main '+item.selector);
    if(!el)continue;
    if(item.type==='checkbox'||item.type==='radio'){el.checked=item.checked;continue}
    if(item.value!==undefined&&el.value!==item.value)el.value=item.value;
  }
}
function updateLanguage(){
  const draftInputs=captureFormInputs();
  document.documentElement.lang=state.language==='zh'?'zh-CN':'en';
  qs('#language').value=state.language;
  all('[data-i18n]').forEach(node=>{const key=node.getAttribute?.('data-i18n')||node.dataset?.i18n;if(!key)return;node.textContent=t(key)});
  all('[data-placeholder]').forEach(node=>{node.placeholder=t(node.dataset.placeholder)});
  all('#company option').forEach(node=>node.textContent=`${node.value} · ${companyName(node.value)}`);
  qs('#page-title').textContent=t('title_'+state.tab);
  qs('#breadcrumb').textContent=t('nav_'+state.tab);
  if(state.health)qs('#mode-indicator').textContent=t(state.health.deepseek_configured?'status_model':'status_ready');
  redraw();
  if(typeof window.alphaRenderModelLanguage==='function'){try{window.alphaRenderModelLanguage()}catch(e){console.warn('model language render failed',e)}}
  if(typeof window.alphaRenderReview==='function'){try{window.alphaRenderReview()}catch(e){console.warn('review language render failed',e)}}
  if(typeof window.alphaRenderAiAssist==='function'){try{window.alphaRenderAiAssist()}catch(e){console.warn('AI language render failed',e)}}
  if(typeof window.alphaRedrawWorkflow==='function'){try{window.alphaRedrawWorkflow()}catch(e){console.warn('workflow language render failed',e)}}
  if(typeof window.alphaRedrawModes==='function'){try{window.alphaRedrawModes()}catch(e){console.warn('modes language render failed',e)}}
  if(typeof window.alphaRedrawKnowledge==='function'){try{window.alphaRedrawKnowledge()}catch(e){console.warn('knowledge language render failed',e)}}
  restoreFormInputs(draftInputs);
  syncDateLanguage();
  syncDefaultQuery();
  refreshFileLabels();
}
function selectTab(tab){
  if(!qs('#tab-'+tab))return;
  state.tab=tab;
  all('.tab').forEach(node=>node.classList.toggle('active',node.id==='tab-'+tab));
  all('.nav-item').forEach(node=>node.classList.toggle('active',node.dataset.tab===tab));
  qs('#page-title').textContent=t('title_'+tab);
  qs('#breadcrumb').textContent=t('nav_'+tab);
  if(tab==='reports')loadHistory();
  if(tab==='wiki')loadWiki();
  if(tab==='review'&&typeof window.alphaLoadReview==='function'){try{window.alphaLoadReview()}catch(error){console.warn('review view failed',error)}}
  if(tab==='model'&&typeof window.alphaLoadModel==='function'){try{window.alphaLoadModel()}catch(error){console.warn('model view failed',error)}}
}
function svgChart(series){
  const values=series.flatMap(s=>s.vals.filter(v=>v!=null));
  if(!values.length)return `<div class="muted-box">${clean(t('no_data'))}</div>`;
  let max=Math.max(...values,0.01),min=Math.min(0,...values);if(max<=min)max=min+1;
  const W=500,H=205,L=50,R=18,T=18,B=30,w=W-L-R,h=H-T-B,colors=['#3e74e8','#14a99d','#dca447'];
  let out=`<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${clean(t('revenue_chart'))}">`;
  for(let k=0;k<=4;k++){const y=T+h*k/4;out+=`<line class="gridline" x1="${L}" y1="${y}" x2="${W-R}" y2="${y}"/><text x="${L-7}" y="${y+3}" text-anchor="end">${fmt(max-(max-min)*k/4,1)}</text>`}
  for(let i=0;i<3;i++){const x=L+w*i/2;out+=`<text x="${x}" y="${H-3}" text-anchor="middle">${2023+i}</text>`}
  series.forEach((item,index)=>{
    const points=item.vals.map((v,i)=>v==null?null:[L+w*i/2,T+h-(v-min)/(max-min)*h]).filter(Boolean);
    if(points.length>1)out+=`<polyline points="${points.map(p=>p.join(',')).join(' ')}" fill="none" stroke="${colors[index]}" stroke-width="2.6"/>`;
    points.forEach(p=>out+=`<circle cx="${p[0]}" cy="${p[1]}" r="4" fill="${colors[index]}" stroke="white"/>`);
  });
  out+='</svg><div style="display:flex;justify-content:center;gap:15px;font-size:10px;color:#72829d">';
  series.forEach((item,i)=>out+=`<span><i style="display:inline-block;width:9px;height:9px;background:${colors[i]};margin-right:5px;border-radius:50%"></i>${clean(companyName(item.company))}</span>`);
  return out+'</div>';
}
function drawOverview(){
  if(!state.financialSeries)return;
  const selected=state.companyInfo.find(c=>c.company===qs('#company').value);
  if(!selected)return;
  const blocks=[
    [t('metric_revenue'),billion(selected.values.revenue),t('billion')],
    [t('net_margin_short'),pct(selected.ratios.net_margin),t('profit_formula')],
    [t('cash_ratio'),pct(selected.ratios.cash_to_revenue),t('cash_formula')],
    [t('alerts_triggered'),String(selected.alerts.length),t('rules_scope')]
  ];
  qs('#kpis').innerHTML=blocks.map(b=>`<article class="kpi"><label>${clean(b[0])}</label><strong>${clean(b[1])}</strong><small>${clean(b[2])}</small></article>`).join('');
  qs('#peer-table').innerHTML=state.companyInfo.map(c=>`<tr><td><b>${clean(companyName(c.company))}</b></td><td>${billion(c.values.revenue)}</td><td>${pct(c.ratios.net_margin)}</td><td>${pct(c.ratios.receivables_to_revenue)}</td><td>${fmt(c.ratios.inventory_days,1)}</td><td>${c.alerts.length?tag('REVIEW_REQUIRED'):`<span class="status-tag">${clean(t('no_trigger'))}</span>`} <small>${c.alerts.length} / 3</small></td></tr>`).join('');
  const codes=['000333','000651','002594'];
  const revenue=codes.map(company=>({company,vals:state.financialSeries.map(d=>{const x=d.companies.find(z=>z.company===company);return x?.values?.revenue==null?null:x.values.revenue/1e9})}));
  const cash=codes.map(company=>({company,vals:state.financialSeries.map(d=>{const x=d.companies.find(z=>z.company===company);return x?.ratios?.cash_to_revenue==null?null:x.ratios.cash_to_revenue*100})}));
  qs('#revenue-chart').innerHTML=svgChart(revenue);
  qs('#cash-chart').innerHTML=svgChart(cash);
}
async function loadOverview(){
  const id=++state.overviewToken,q=inp();
  const years=[2023,2024,2025];
  const responses=await Promise.all(years.map(year=>req(`/api/dashboard?year=${year}&as_of_date=${q.as_of_date}`)));
  if(id!==state.overviewToken||q.as_of_date!==qs('#asof').value)return; // Discard stale concurrent responses.
  state.financialSeries=responses;state.companyInfo=responses[years.indexOf(q.year)].companies;
  qs('#footer-asof').textContent=t('app_as_of_short')+' '+q.as_of_date;
  drawOverview();
}
// UI-only presentation of deterministic, source-linked company profile; report data is never translated or mutated.
const analysisMetricLabel=key=>metricName(key);
const checkCategoryLabel=key=>t('check_'+key.toLowerCase());
const analysisNumber=(n)=>n==null?'—':fmt(n/1e9,2);
function sourceRefLink(source,asof){
  if(!source?.filing_id||!source?.page)return '';
  const id=clean(source.filing_id),page=Number(source.page);
  return `<button class="outline small" data-source-file="${id}" data-source-page="${page}" data-source-asof="${clean(asof)}">${clean(t('source_pdf',{page}))}</button>`;
}
async function openPrivatePdf(filingId,page,asof){
  // A direct <a> would silently omit X-Workspace-ID for user-uploaded source PDFs.
  const response=await fetch(`/api/filings/${encodeURIComponent(filingId)}/pdf?as_of_date=${encodeURIComponent(asof)}`,
     {headers:{'X-Workspace-ID':workspaceId}});
  if(!response.ok)throw new Error((await response.text()).slice(0,200));
  const blob=await response.blob(),object=URL.createObjectURL(blob);
  const win=window.open(object+`#page=${Math.max(1,page)}`,'_blank','noopener,noreferrer');
  if(!win)toast(t('popup_blocked'),true);
  setTimeout(()=>URL.revokeObjectURL(object),120000);
}
function drawFullCompanyReport(r){
  const info=r?.company_analysis;
  if(!info){
    const message=clean(t('analysis_older_run'));
    for(const id of ['#investigation-analysis','#report-analysis'])if(qs(id))qs(id).innerHTML=`<div class="muted-box">${message}</div>`;
    return;
  }
  const period=info.current||{},v=period.values_cny||{},ratios=period.ratios||{},audit=info.audit||{},summary=info.executive_summary||{};
  const cards=[
    [t('metric_revenue'),analysisNumber(v.revenue),t('bn_cny')],
    [t('metric_netprofit'),analysisNumber(v.net_profit),t('bn_cny')],
    [t('metric_ocf'),analysisNumber(v.operating_cash_flow),t('bn_cny')],
    [t('checks_requiring_review'),String(summary.potential_disclosure_or_quality_issues??0),t('not_confirmed_error')],
  ];
  const metrics=[
    ['gross_margin',true],['net_margin',true],['cash_to_revenue',true],['cash_to_net_profit',true],
    ['receivables_to_revenue',true],['inventory_to_revenue',true],['inventory_turnover',false],['inventory_days',false]
  ];
  const rows=(info.periods||[]).map(q=>`<tr><td>${q.year}</td><td>${clean(q.filing_date||t('not_visible'))}</td>`+
    ['revenue','net_profit','operating_cash_flow','total_assets'].map(m=>`<td>${analysisNumber(q.values_cny?.[m])}</td>`).join('')+
    `<td>${(q.missing_metrics||[]).length?tag('NOT_TESTABLE'):tag('PASS')}</td></tr>`).join('');
  const peers=(info.peer_benchmark||[]).map(q=>`<tr><td>${clean(companyName(q.company))}</td><td>${analysisNumber(q.revenue_cny)}</td><td>${pct(q.net_margin)}</td><td>${pct(q.cash_to_revenue)}</td><td>${fmt(q.inventory_days,1)}</td></tr>`).join('');
  const issues=(audit.checks||[]).filter(q=>q.status!=='NOT_TESTABLE');
  const checks=issues.map(q=>{
    const match=(q.id||'').match(/(?:raw_link|missing_fact|version)_(?:\d{4})_([a-z_]+?)(?:_\d+)?$/);
    const metric=match?.[1];
    const description=q.category==='DISCLOSURE_VERSION_DIFFERENCE'&&q.comparison
      ?t('issue_disclosure',{metric:analysisMetricLabel(metric||''),year:q.year})
      :q.category==='EXTRACTION_PROVENANCE'
        ?t('issue_source',{metric:analysisMetricLabel(metric||''),year:q.year})
        :q.category==='ECONOMIC_ANOMALY'?t('issue_negative_gross',{year:q.year})
        :q.description;
    const refs=(q.comparison?[q.comparison.before,q.comparison.after]:
      (audit.source_index||[]).filter(z=>(q.source_ids||[]).includes(z.source_id))).filter(Boolean);
    const links=refs.map(z=>sourceRefLink(z,info.as_of_date)).filter(Boolean).join(' ');
    return `<div class="evidence-item"><b>${tag(q.status)} ${clean(checkCategoryLabel(q.category))}</b><p>${clean(description)}</p>${links}</div>`;
  }).join('');
  const unavailable=(audit.checks||[]).filter(q=>q.category==='FORMAL_RECONCILIATION');
  const full=info.full_statements||{};
  const fullPeriods=full.periods||[];
  const fullYears=fullPeriods.map(p=>p.year);
  const fullRows={};
  fullPeriods.forEach(p=>Object.entries(p.facts||{}).forEach(([metric,fact])=>{
    const key=`${fact.statement||'other'}|${metric}`;
    if(!fullRows[key])fullRows[key]={statement:fact.statement||'other',metric,label:fact.label||metric,values:{}};
    fullRows[key].values[p.year]=fact;
  }));
  const statementOrder=['income','balance_sheet','cashflow','other'];
  const statementName={income:t('stmt_income'),balance_sheet:t('stmt_balance'),cashflow:t('stmt_cashflow'),other:t('stmt_other')};
  const fullTable=fullPeriods.length?`<details><summary><b>${clean(t('full_financial_data'))}</b> (${fullYears.join(' · ')})</summary>
    <p class="tiny">${clean(t('full_financial_note'))}</p>
    <div class="table-scroll"><table><thead><tr><th>${clean(t('statement'))}</th><th>${clean(t('metric'))}</th><th>${clean(t('source_label'))}</th>${fullYears.map(y=>`<th>${y}</th>`).join('')}<th>${clean(t('source'))}</th></tr></thead><tbody>
    ${statementOrder.flatMap(s=>Object.values(fullRows).filter(r=>r.statement===s).map(r=>{
      const first=fullYears.map(y=>r.values[y]).find(Boolean)||{};
      const sourceLink=first.source_id&&first.page?sourceRefLink({source_id:first.source_id,page:first.page,filing_id:first.filing_id,published_at:first.published_at},info.as_of_date):'—';
      return `<tr><td>${clean(statementName[s]||s)}</td><td>${clean(metricName(r.metric))}</td><td>${clean(r.label)}</td>${fullYears.map(y=>{
        const f=r.values[y];return `<td>${f&&f.status==='AVAILABLE'?analysisNumber(f.value):tag('NOT_TESTABLE')}</td>`;}).join('')}<td>${sourceLink}</td></tr>`;
    })).join('')}</tbody></table></div></details>`:'';
  const ratio=info.ratio_analysis||{};const ratioPeriods=ratio.periods||[];
  const ratioKeys={};ratioPeriods.forEach(p=>Object.entries(p.ratios||{}).forEach(([k,v])=>{ratioKeys[k]=ratioKeys[k]||{formula:v.formula,note:v.note};}));
  const ratioTable=ratioPeriods.length?`<details><summary><b>${clean(t('ratio_analysis'))}</b></summary>
    <div class="table-scroll"><table><thead><tr><th>${clean(t('ratio'))}</th><th>${clean(t('formula'))}</th>${ratioPeriods.map(p=>`<th>${p.year}</th>`).join('')}</tr></thead><tbody>
    ${Object.entries(ratioKeys).map(([k,meta])=>`<tr><td>${clean(t('ratio_'+k)||k)}</td><td class="tiny">${clean(meta.formula||'')}</td>${ratioPeriods.map(p=>{
      const r=(p.ratios||{})[k]||{};return `<td>${r.status==='PASS'?(r.unit==='days'?fmt(r.value,1)+' d':pct(r.value)):tag('NOT_TESTABLE')}</td>`;}).join('')}</tr>`).join('')}
    </tbody></table></div><p class="tiny">${clean(t('ratio_notes'))}</p></details>`:'';
  const recon=unavailable;
  const reconTable=recon.length?`<details><summary><b>${clean(t('reconciliation_results'))}</b></summary><div class="table-scroll"><table><thead><tr><th>${clean(t('check'))}</th><th>${clean(t('year'))}</th><th>${clean(t('status'))}</th><th>${clean(t('residual'))}</th><th>${clean(t('missing'))}</th></tr></thead><tbody>
    ${recon.map(q=>`<tr><td>${clean(q.description||q.id)}</td><td>${q.year}</td><td>${tag(q.status)}</td><td>${q.residual==null?'—':fmt(q.residual,0)}</td><td>${clean((q.required_additional_fields||[]).join(', ')||'—')}</td></tr>`).join('')}
    </tbody></table></div></details>`:'';
  const restatements=(info.restatements||[]).map(r=>`<tr><td>${clean(metricName(r.metric))}</td><td>${r.fiscal_year}</td><td>${fmt(r.original_value,0)}</td><td>${fmt(r.restated_value,0)}</td><td>${fmt(r.difference,0)}</td><td>${clean(String(r.restating_filing_id||'').slice(0,12))} · ${clean(r.restating_published_at||'')}</td></tr>`).join('');
  const provenance=fullPeriods.length?`<details><summary><b>${clean(t('restatement_provenance'))}</b></summary>
    <div class="table-scroll"><table><thead><tr><th>${clean(t('metric'))}</th><th>${clean(t('year'))}</th><th>${clean(t('original_value'))}</th><th>${clean(t('restated_value'))}</th><th>${clean(t('difference'))}</th><th>${clean(t('source'))}</th></tr></thead><tbody>${restatements||`<tr><td colspan="6">${clean(t('no_restatements'))}</td></tr>`}</tbody></table></div>
    <p class="tiny">${fullPeriods.map(p=>`${p.year}: ${clean((p.filing||{}).published_at||'—')} · ${clean(String((p.filing||{}).filing_id||'').slice(0,16))}`).join(' | ')}</p></details>`:'';
  const html=`<div class="analysis-kpis">${cards.map(c=>`<div class="kpi"><label>${clean(c[0])}</label><strong>${clean(c[1])}</strong><small>${clean(c[2])}</small></div>`).join('')}</div>
    <p class="notice">${clean(t('full_report_disclaimer'))}</p>
    <h4>${clean(t('financial_timeline'))} (${clean(t('bn_cny'))})</h4>
    <div class="table-scroll"><table><thead><tr>${['year','published','metric_revenue','metric_netprofit','metric_ocf','metric_assets','coverage'].map(k=>`<th>${clean(t(k))}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>
    <h4>${clean(t('profitability_cashflow'))}</h4>
    <div class="analysis-ratios">${metrics.map(([m,isPercent])=>`<div><span>${clean(t('ratio_'+m))}</span><b>${isPercent?pct(ratios[m]):fmt(ratios[m],2)}</b></div>`).join('')}</div>
    <h4>${clean(t('peer_heading'))}</h4>
    <div class="table-scroll"><table><thead><tr>${['company','metric_revenue','net_margin','cash_ratio','inventory_days'].map(k=>`<th>${clean(t(k))}</th>`).join('')}</tr></thead><tbody>${peers}</tbody></table></div>
    <h4>${clean(t('potential_errors'))} · ${clean(t('checks_requiring_review'))}: ${issues.length}</h4>
    ${checks||`<div class="muted-box">${clean(t('no_audit_issues'))}</div>`}
    <h4>${clean(t('not_testable_title'))} · ${unavailable.length}</h4>
    <p class="tiny">${clean(t('not_testable_explanation'))} ${clean(unavailable.map(q=>q.description).join('; '))}</p>
    ${info.missing_data?.length?`<p class="tiny">${clean(t('missing'))}: ${clean(info.missing_data.join('; '))}</p>`:''}
    ${fullTable}${ratioTable}${reconTable}${provenance}
    <p class="tiny">${clean(t('source_data_caveat'))}</p>`;
  for(const id of ['#investigation-analysis','#report-analysis']){
    const el=qs(id);if(!el)continue;
    el.classList.remove('muted-box');el.innerHTML=html;
    el.querySelectorAll('[data-source-file]').forEach(b=>b.onclick=()=>openPrivatePdf(b.dataset.sourceFile,Number(b.dataset.sourcePage),b.dataset.sourceAsof).catch(e=>toast(e.message,true)));
  }
}
function drawReport(){
  const r=state.report;
  if(!r)return;
  state.selectedRunId=r.run_id;
  drawFullCompanyReport(r);
  qs('#load-run-id').value=r.run_id;
  const vr=qs('#report-version'),previous=vr.value;
  vr.innerHTML=Array.from({length:r.version},(_,i)=>`<option value="${i+1}">V${i+1}</option>`).join('');
  vr.value=String(r.version);
  qs('#run-version').textContent=`${t('app_run_short')} ${r.run_id.slice(0,8)} · V${r.version}`;
  qs('#flow-status').innerHTML=`${tag(r.status)}<p>${clean(modeLabel(r.mode))} · ${r.metadata?.rounds_completed||0} ${clean(t('reflection_heading'))} · ${clean(t('app_token_label'))} ${r.metadata?.api_tokens||0} · ${clean(r.as_of_date)}</p><p>${clean(summaryText(r))}</p>`;
  qs('#progress-line').style.width='100%';
  qs('#claim-count').textContent=t('candidate_count',{count:r.claims.length});
  qs('#claim-list').innerHTML=r.claims.length?r.claims.map(c=>`<div class="claim"><div class="claim-top"><h4>${clean(ruleName(c))}</h4>${tag(c.verification_status)}</div><p>${clean(c.verification_status==='SUPPORTED'?t('numeric_verified'):t('no_numeric'))} · ${clean(t('explanation'))}: ${tag(c.explanation_status)} · ${clean(t('source_count',{count:c.supporting_evidence?.length||0}))}</p>${c.reused_from_wiki?`<p><span class="mini-tag">${clean(t('wiki_match'))}</span></p>`:''}<div class="claim-meta">${clean(t('app_claim_id_label'))} ${clean(c.claim_id)} · ${clean(c.calculation?.formula||'—')}</div></div>`).join(''):`<div class="muted-box">${clean(t('no_candidates_full'))}</div>`;
  const reflections=r.reflection_rounds||[];
  qs('#reflection-count').textContent=`${reflections.length} / ${r.metadata?.max_reflection_rounds||0}`;
  qs('#reflection-list').innerHTML=reflections.map(ref=>`<div class="round-card"><strong>${clean(t('app_round_label'))} ${ref.round}</strong><span>${clean(ref.tool_failures?.length?t('round_failures',{count:ref.tool_failures.length}):t('round_complete'))}</span><span>${clean(t('round_unresolved',{count:ref.issues?.length||0}))}</span></div>`).join('')||`<div class="muted-box">${clean(t('no_candidates'))}</div>`;
  qs('#ledger').innerHTML=r.claims.length?r.claims.map(c=>`<div class="evidence-item"><b>${clean(ruleName(c))} · ${labelStatus(c.verification_status)}</b><p>${clean(t('formula'))}: ${clean(c.calculation?.formula||'—')} · ${clean(t('explanation'))}: ${labelStatus(c.explanation_status)}</p>${(c.supporting_evidence||[]).map(source=>`<p><a target="_blank" rel="noopener" href="/api/filings/${encodeURIComponent(source.filing_id)}/pdf?as_of_date=${encodeURIComponent(r.as_of_date)}#page=${Number(source.page)}">${clean(t('primary_page',{page:source.page}))} · ${clean(source.published_at)}</a><br>${clean(metricName(source.metric))}: ${fmt(source.raw_value)} ${clean(unitLabel(source.unit))} → ${fmt(source.value_cny)} CNY<br><span class="claim-meta">${clean(source.source_id)}</span><br><small>${clean(t('original_excerpt'))}:</small> ${clean((source.excerpt||'').slice(0,220))}</p>`).join('')}<p><b>${clean(t('missing'))}:</b> ${clean((c.missing_evidence||[]).map(missingText).join('; '))}</p></div>`).join(''):`<div class="muted-box">${clean(t('no_candidates'))}</div>`;
  qs('#report-detail').innerHTML=`<div class="muted-box">${clean(t('app_run_short'))} ${clean(r.run_id)} · V${r.version} · ${clean(t('research_as_of_label'))} ${clean(r.as_of_date)} · ${tag(r.status)}<br>${clean(t('audit_warning'))}</div>`+r.claims.map(c=>`<div class="report-card"><div class="claim-top"><h4>${clean(ruleName(c))}</h4>${tag(c.verification_status)}</div><p>${clean(t('formula'))}: ${clean(c.calculation?.formula||'—')}</p><p>${clean(t('missing'))}: ${clean((c.missing_evidence||[]).map(missingText).join('; '))}</p>${c.reused_from_wiki?`<span class="mini-tag">${clean(t('wiki_match'))}</span>`:''}<textarea id="reason-${clean(c.claim_id)}" placeholder="${clean(t('review_reason'))}"></textarea><div class="report-buttons"><button class="outline approve-btn" data-claim="${clean(c.claim_id)}">${clean(t('approve'))}</button><button class="outline reject-btn" data-claim="${clean(c.claim_id)}">${clean(t('reject',{version:r.version+1}))}</button></div></div>`).join('');
  all('#report-detail .approve-btn').forEach(b=>b.onclick=()=>approveClaim(b.dataset.claim));
  all('#report-detail .reject-btn').forEach(b=>b.onclick=()=>challenge(b.dataset.claim));
  // Investigation transparency panel (planner, hypotheses, info gain, gates, cache).
  window.alphaLastReport=r;
  if(typeof window.alphaRenderTransparency==='function'){try{window.alphaRenderTransparency(r)}catch(error){console.warn('transparency render failed',error)}}
}
function drawHistory(){
  qs('#run-history').innerHTML=state.history.length?state.history.map(run=>`<div class="history-item"><div><b>${clean(companyName(run.company))} · ${run.year} · ${clean(run.run_id.slice(0,10))}</b><small>${clean(run.created_at)} · ${clean(modeLabel(run.mode))} · ${clean(labelStatus(run.status))} · ${clean(run.last_version?'V'+run.last_version:t('history_current',{round:run.current_round,total:run.max_rounds}))}</small></div><div class="row-actions"><button class="outline small" data-open="${clean(run.run_id)}">${clean(['QUEUED','RUNNING'].includes(run.status)?t('history_ongoing'):t('history_open'))}</button><button class="outline small" data-download="${clean(run.run_id)}">${clean(t('history_download'))}</button></div></div>`).join(''):`<div class="muted-box">${clean(t('history_empty'))}<br><small class="claim-meta">${clean(t('history_workspace_hint',{workspace:workspaceId}))}</small></div>`;
  all('#run-history [data-open]').forEach(b=>b.onclick=()=>{
    const item=state.history.find(x=>x.run_id===b.dataset.open);
    if(item&&['QUEUED','RUNNING'].includes(item.status)){
      state.activeRunId=item.run_id;state.selectedRunId=item.run_id;
      qs('#start-investigate').disabled=true;qs('#cancel-investigate').disabled=false;
      beginPolling(item.run_id);selectTab('investigation');
    } else loadRun(b.dataset.open);
  });
  all('#run-history [data-download]').forEach(b=>b.onclick=()=>download(`/api/runs/${b.dataset.download}/download`,`run-${b.dataset.download}.json`).catch(e=>toast(e.message,true)));
  drawLastRun();
}
// The most recent saved run in THIS workspace (newest first from the API).
const lastSavedRun=()=>state.history.find(run=>Number(run.last_version)>0)||null;
function drawLastRun(){
  const card=qs('#last-run-card'),button=qs('#open-last-run'),tag=qs('#last-run-tag');
  if(!card||!button||!tag)return;
  const run=lastSavedRun();
  if(!run){
    card.className='muted-box';
    card.innerHTML=clean(t('last_run_empty'));
    button.disabled=true;delete button.dataset.run;tag.textContent='—';
    return;
  }
  // The mode badge must stay truthful: an imported DeepSeek run is never shown
  // as an offline demo.
  const live=run.mode==='deepseek';
  card.className='';
  card.innerHTML=`<div class="history-item"><div><b>${clean(companyName(run.company))} · ${run.year} · ${clean(run.as_of_date)}</b>`
    +`<small>${clean(t('last_run_meta',{status:labelStatus(run.status),version:run.last_version,round:Number(run.current_round)||0,total:run.max_rounds,tokens:run.api_tokens}))}</small>`
    +`<small class="claim-meta">${clean(t('app_run_short'))} ${clean(run.run_id)}${run.imported_from_run?' · '+clean(t('restored_from',{run:run.imported_from_run})):''}</small></div>`
    +`<span class="status-tag ${live?'neutral':'warn'}">${clean(modeLabel(run.mode))}</span></div>`;
  button.disabled=false;button.dataset.run=run.run_id;
  tag.textContent=run.status;
}
async function runMideaDemo(){
  const button=qs('#run-midea-demo');
  if(button)button.disabled=true;
  try{
    const body={company:'000333',year:2025,as_of_date:'2025-03-30',mode:'offline',max_rounds:2};
    const queued=await req('/api/investigations/start',{method:'POST',body:JSON.stringify(body)});
    state.activeRunId=queued.run_id;state.selectedRunId=queued.run_id;state.report=null;
    qs('#run-version').textContent=t('app_run_short')+' '+queued.run_id.slice(0,10);
    qs('#cancel-investigate').disabled=false;qs('#start-investigate').disabled=true;
    qs('#progress-line').style.width='1%';
    qs('#flow-status').textContent=t('run_started')+' · '+queued.run_id;
    selectTab('investigation');toast(t('demo_started'));beginPolling(queued.run_id);
  }catch(e){toast(e.message,true)}
  finally{if(button)button.disabled=false}
}
async function runMideaAi(){
  const button=qs('#run-midea-ai');
  if(!window.confirm(t('demo_ai_confirm')))return;
  if(button)button.disabled=true;
  try{
    const body={company:'000333',year:2025,as_of_date:'2025-03-30',mode:'deepseek',
                max_rounds:2};
    const queued=await req('/api/investigations/start',{method:'POST',body:JSON.stringify(body)});
    state.activeRunId=queued.run_id;state.selectedRunId=queued.run_id;state.report=null;
    qs('#run-version').textContent=t('app_run_short')+' '+queued.run_id.slice(0,10);
    qs('#cancel-investigate').disabled=false;qs('#start-investigate').disabled=true;
    qs('#progress-line').style.width='1%';
    qs('#flow-status').textContent=t('demo_ai_started')+' · '+queued.run_id;
    selectTab('investigation');toast(t('demo_ai_started'));beginPolling(queued.run_id);
  }catch(e){toast(e.message,true)}
  finally{if(button)button.disabled=false}
}
async function restoreRun(){
  const input=qs('#restore-run-id'),status=qs('#restore-status'),confirm=qs('#restore-confirm');
  const id=(input?.value||'').trim().toLowerCase();
  if(!/^[0-9a-f]{32}$/.test(id))return toast(t('restore_invalid'),true);
  if(!confirm?.checked)return toast(t('restore_need_confirm'),true);
  try{
    const result=await req(`/api/runs/${id}/import`,{method:'POST',body:JSON.stringify({confirm:true,note:'manual recovery from the UI'})});
    if(status)status.innerHTML=clean(t('restore_done',{id:result.run_id}))+(result.already_imported?` <span class="mini-tag">${clean(t('restore_already'))}</span>`:'');
    await loadHistory();
    await loadRun(result.run_id);
    toast(t('restore_done',{id:result.run_id}));
  }catch(e){
    if(status)status.innerHTML=clean(t('restore_failed',{error:e.message}));
    toast(t('restore_failed',{error:e.message}),true);
  }
}
function drawWiki(){
  qs('#wiki-count').textContent=t('wiki_count',{count:state.wiki.length});
  qs('#wiki-list').innerHTML=state.wiki.length?state.wiki.map(entry=>`<div class="history-item"><div><b>${clean(ruleName({rule:entry.anomaly_type,title:entry.title}))} · ${tag(entry.verification_status)}</b><small>${clean(entry.approved_at)} · ${clean(t('source_count',{count:entry.evidence_count}))}<br> ${clean(entry.source_run.slice(0,12))} · V${entry.source_version}</small></div><button class="outline small" data-wiki="${clean(entry.wiki_id)}">${clean(t('wiki_open'))}</button></div>`).join(''):`<div class="muted-box">${clean(t('wiki_empty'))}</div>`;
  all('#wiki-list [data-wiki]').forEach(b=>b.onclick=()=>openWiki(b.dataset.wiki));
  drawWikiDetail();
}
function drawWikiDetail(){
  if(!state.wikiDetail){qs('#wiki-detail').innerHTML='';return}
  const entry=state.wikiDetail,c=entry.snapshot;
  qs('#wiki-detail').innerHTML=`<div class="report-card"><h4>${clean(ruleName(c))} · ${tag(c.verification_status)}</h4><p>${clean(t('wiki_origin'))}: ${clean(entry.source_run)} · V${entry.source_version}</p><p>${clean(t('wiki_approved'))}: ${clean(entry.approved_at)} · ${clean(t('wiki_pit'))}: ${clean(entry.valid_as_of)}</p><p>${clean(t('formula'))}: ${clean(c.calculation?.formula)}</p><p>${clean(t('source_count',{count:c.supporting_evidence.length}))} · SHA256: ${clean(entry.signature)}</p><p>${clean(t('wiki_no_cause'))}</p><button class="outline" id="wiki-download-current">${clean(t('wiki_download'))}</button></div>`;
  qs('#wiki-download-current').onclick=()=>download(`/api/wiki/${entry.wiki_id}/download`,`wiki-${entry.wiki_id}.json`).catch(e=>toast(e.message,true));
}
function drawComparison(){
  const result=state.comparison;if(!result)return;
  const changes=result.comparisons.filter(c=>c.status==='REVIEW_REQUIRED');
  qs('#comparison-result').innerHTML=`<b>${clean(metricName(result.metric))} ${result.financial_year} · ${clean(t('comparison_count',{versions:result.versions.length,differences:changes.length}))}</b>`+result.comparisons.map(c=>`<div class="evidence-item">${tag(c.status)}<p>${clean(t('comparison_delta'))}: ${fmt(c.difference_cny)} CNY (${pct(c.relative_change)})<br>${clean(t('comparison_before'))}: ${fmt(c.before.value)} → ${clean(t('comparison_after'))}: ${fmt(c.after.value)}<br>${clean(c.before.published_at)} → ${clean(c.after.published_at)} · PDF ${c.before.page}/${c.after.page}</p></div>`).join('')+`<p class="tiny">${clean(t('comparison_limit'))}</p>`;
}
function drawWhatif(){if(!state.whatif)return;const r=state.whatif;
  qs('#whatif-result').innerHTML=`<b>${clean(t('whatif_summary',{base:r.baseline.filter(x=>x.status==='REVIEW_REQUIRED').length,threshold:Math.round(r.scenario_threshold*100),scenario:r.scenario.filter(x=>x.status==='REVIEW_REQUIRED').length}))}</b><p>${clean(t('whatif_limit'))}</p>`;
}
function drawWatch(){if(!state.watch)return;const r=state.watch;
  qs('#watch-events').innerHTML=`<p class="tiny">${clean(t('watch_events',{count:r.new_events}))}</p>`+r.events.map(e=>`<div class="history-item"><div><b>${clean(companyName(e.company))} · ${clean(e.filing_id.slice(0,11))}</b><small>${clean(e.status)} · ${clean(e.detected_at)}</small></div></div>`).join('');
}
function drawCurations(){if(!state.curations)return;const x=state.curations;
  qs('#curate-chunks').innerHTML=x.hits.length?x.hits.map(z=>`<div class="history-item"><div><b>${clean(t('chunks_page',{page:z.page}))}</b><small>${clean(z.source_id)}</small><p class="tiny">${clean(z.text.slice(0,200))}</p></div><button class="outline small" data-source="${clean(z.source_id)}">${clean(t('chunks_choose'))}</button></div>`).join(''):`<div class="muted-box">${clean(t('chunks_nohit'))}</div>`;
  all('#curate-chunks [data-source]').forEach(b=>b.onclick=()=>{qs('#curate-source-id').value=b.dataset.source;toast(t('chunks_selected'))});
}
function drawDiff(){if(!state.diff)return;const d=state.diff,el=qs('#version-diff');el.classList.remove('hidden');el.innerHTML=`<b>V${d.from_version} → V${d.to_version} · PIT: ${clean(d.same_cutoff?t('ui_yes'):t('ui_no'))}</b>`+d.status_changes.map(x=>`<p>${clean(x.claim_id)}: ${clean(labelStatus(x.old))} → ${clean(labelStatus(x.new))} · ${clean(t('source_count',{count:x.old_evidence_count}))} → ${clean(t('source_count',{count:x.new_evidence_count}))}</p>`).join('')}
function redraw(){drawOverview();drawReport();drawHistory();drawWiki();drawComparison();drawWhatif();drawWatch();drawCurations();drawDiff()}
async function loadHistory(){
  try{state.history=(await req('/api/runs')).runs||[];drawHistory();return true}
  catch(e){
    state.history=[];
    qs('#run-history').innerHTML=`<div class="muted-box">${clean(t('history_failed',{error:e.message}))}</div>`;
    qs('#last-run-card').innerHTML=`<div class="muted-box">${clean(t('history_failed',{error:e.message}))}</div>`;
    qs('#open-last-run').disabled=true;
    toast(t('history_failed',{error:e.message}),true);return false;
  }
}
async function loadWiki(){
  try{state.wiki=(await req('/api/wiki')).entries||[];drawWiki();return true}
  catch(e){
    state.wiki=[];
    qs('#wiki-list').innerHTML=`<div class="muted-box">${clean(t('wiki_failed',{error:e.message}))}</div>`;
    toast(t('wiki_failed',{error:e.message}),true);return false;
  }
}
async function openWiki(id){try{state.wikiDetail=await req(`/api/wiki/${encodeURIComponent(id)}`);drawWikiDetail();toast(t('wiki_entry_opened'))}catch(e){toast(e.message,true)}}
async function loadRun(id,version=null){
  if(!id)return toast(t('run_not_found'),true);
  try{const query=version!=null?`?version=${encodeURIComponent(version)}`:'';
    const report=await req(`/api/runs/${encodeURIComponent(id)}${query}`);
    state.report=report;state.selectedRunId=report.run_id;drawReport();selectTab('reports');toast(t('run_loaded',{version:report.version}));
  }catch(e){toast(e.message,true)}
}
async function showDiff(){if(!state.report||state.report.version<2)return toast(t('run_missing_for_diff'),true);
  try{state.diff=await req(`/api/runs/${state.report.run_id}/diff?from_version=1&to_version=${state.report.version}`);drawDiff()}catch(e){toast(e.message,true)}
}
async function showTrace(kind){if(!state.report)return toast(t('run_missing'),true);
  try{const output=await req(`/api/runs/${state.report.run_id}/${kind}?version=${state.report.version}`);qs('#trace-view').textContent=JSON.stringify(output,null,2);qs('#trace-view').classList.remove('hidden')}catch(e){toast(e.message,true)}
}
async function approveClaim(claim){if(!state.report)return;
  try{const result=await req(`/api/runs/${state.report.run_id}/claims/${claim}/approve`,{method:'POST',body:JSON.stringify({event_id:crypto.randomUUID()})});toast(result.wiki_entry_saved?t('approval_done'):t('approval_failed'));loadWiki()}
  catch(e){toast(e.message,true)}
}
async function challenge(claim){if(!state.report)return;
  const current=state.report,reason=qs('#reason-'+claim)?.value||'';
  if(!confirm(t('review_confirm')))return;
  try{const result=await req(`/api/runs/${current.run_id}/claims/${claim}/reject`,{method:'POST',body:JSON.stringify({reason,event_id:crypto.randomUUID()})});
    if(state.selectedRunId===current.run_id){state.report=result.report;drawReport()}
    await loadHistory();toast(t('review_success',{version:result.report.version}));
  }catch(e){toast(e.message,true)}
}
async function startInvestigation(){
  const body=inp(),button=qs('#start-investigate');
  if(!Number.isSafeInteger(body.max_rounds)||body.max_rounds<1)return toast(t('rounds')+' ≥ 1',true);
  button.disabled=true;
  try{
    const queued=await req('/api/investigations/start',{method:'POST',body:JSON.stringify(body)});
    state.activeRunId=queued.run_id;state.selectedRunId=queued.run_id;state.report=null;
    qs('#run-version').textContent=t('app_run_short')+' '+queued.run_id.slice(0,10);
    qs('#cancel-investigate').disabled=false;qs('#progress-line').style.width='1%';
    qs('#flow-status').textContent=t('run_started')+' · '+queued.run_id;
    toast(t('run_started'));beginPolling(queued.run_id);
  }catch(e){toast(e.message,true);button.disabled=false}
}
function beginPolling(runId){
  clearInterval(state.pollTimer);
  const tick=async()=>{
    if(state.activeRunId!==runId)return;
    try{
      const current=await req(`/api/runs/${runId}/status`);
      if(state.activeRunId!==runId)return;
      if(['QUEUED','RUNNING'].includes(current.status)){
        qs('#progress-line').style.width=Math.max(2,Math.min(95,100*current.current_round/Math.max(current.requested_rounds,1)))+'%';
        qs('#flow-status').textContent=`${labelStatus(current.status)} · ${t('run_processing',{round:current.current_round,total:current.requested_rounds})}`;
        return;
      }
      clearInterval(state.pollTimer);state.pollTimer=null;state.activeRunId=null;
      qs('#start-investigate').disabled=false;qs('#cancel-investigate').disabled=true;
      await loadHistory();
      if(current.last_version>0){
        const report=await req(`/api/runs/${runId}`);
        if(state.selectedRunId===runId){state.report=report;drawReport();selectTab('investigation')}
        toast(current.status==='CANCELLED'?t('run_stopped'):t('run_finished'));
      }else{
        qs('#flow-status').textContent=t('run_error',{error:current.error||current.status});
        toast(t('run_error',{error:current.error||current.status}),true);
      }
    }catch(e){toast(e.message,true)}
  };
  state.pollTimer=setInterval(tick,1000);tick();
}
async function cancelInvestigation(){if(!state.activeRunId)return;
  try{await req(`/api/runs/${state.activeRunId}/cancel`,{method:'POST'});qs('#cancel-investigate').disabled=true;toast(t('cancelled'))}catch(e){toast(e.message,true)}
}
async function simulate(){try{const q=inp(),threshold=Number(qs('#whatif-threshold').value)/100;
  state.whatif=await req('/api/whatif',{method:'POST',body:JSON.stringify({company:q.company,year:q.year,as_of_date:q.as_of_date,threshold})});drawWhatif();
}catch(e){toast(e.message,true)}}
async function compare(){try{const q=inp();state.comparison=await req(`/api/compare?company=${q.company}&metric=${qs('#compare-metric').value}&financial_year=${qs('#compare-year').value}&as_of_date=${q.as_of_date}`);drawComparison()}catch(e){toast(e.message,true)}}
async function addWatch(){try{const q=inp();await req('/api/watchlist',{method:'POST',body:JSON.stringify({company:q.company,added_at:q.as_of_date})});toast(t('watch_success'))}catch(e){toast(e.message,true)}}
async function scanWatch(){try{state.watch=await req(`/api/watchlist/scan?as_of_date=${inp().as_of_date}`,{method:'POST'});drawWatch();toast(t('watch_scan_success'))}catch(e){toast(e.message,true)}}
async function upload(event){event.preventDefault();const form=new FormData(qs('#upload-form'));form.append('company',inp().company);
  try{const result=await req('/api/filings/upload',{method:'POST',body:form});qs('#curate-filing-id').value=result.filing_id;toast(t('upload_success'))}catch(e){toast(e.message,true)}
}
async function searchChunks(){const filingId=qs('#curate-filing-id').value.trim();if(!filingId)return toast(t('pdf_first'),true);
  const q=inp();try{state.curations=await req(`/api/filings/${encodeURIComponent(filingId)}/search-chunks?company=${q.company}&as_of_date=${q.as_of_date}&query=${encodeURIComponent(qs('#curate-query').value)}`);drawCurations()}catch(e){toast(e.message,true)}
}
async function curateFact(event){event.preventDefault();const filingId=qs('#curate-filing-id').value.trim();if(!filingId)return toast(t('pdf_first'),true);
  const body={source_id:qs('#curate-source-id').value.trim(),metric:qs('#curate-metric').value,financial_year:Number(qs('#curate-year').value),raw_value:Number(qs('#curate-value').value),unit:qs('#curate-unit').value,analyst_confirmed:qs('#curate-confirm').checked};
  try{const result=await req(`/api/filings/${encodeURIComponent(filingId)}/facts`,{method:'POST',body:JSON.stringify(body)});toast(t('fact_saved',{id:result.fact_id}));state.financialSeries=null;await loadOverview()}catch(e){toast(e.message,true)}
}
window.addEventListener('DOMContentLoaded',async()=>{
  qs('#language').value=state.language;
  qs('#language').onchange=()=>{state.language=validLang(qs('#language').value);preferences.set('alpha-language-v1',state.language);updateLanguage()};
  const curateQuery=qs('#curate-query');
  if(curateQuery&&!curateQuery.dataset.userWired){
    curateQuery.dataset.userWired='1';
    curateQuery.addEventListener('input',()=>{curateQuery.dataset.userEdited='1'});
  }
  wireFilePickers();
  wireDateDisplays();
  syncDateLanguage();
  syncDefaultQuery();
  all('[data-tab]').forEach(button=>button.onclick=()=>selectTab(button.dataset.tab));
  all('#company,#year').forEach(input=>input.onchange=()=>{drawOverview()});
  qs('#asof').onchange=()=>loadOverview().catch(e=>toast(e.message,true));
  qs('#year').onchange=()=>{if(state.financialSeries){state.companyInfo=state.financialSeries[Number(qs('#year').value)-2023]?.companies||[];drawOverview()}};
  qs('#refresh-btn').onclick=()=>loadOverview().catch(e=>toast(e.message,true));
  qs('#start-investigate').onclick=startInvestigation;
  qs('#cancel-investigate').onclick=cancelInvestigation;
  qs('#download-company-report').onclick=()=>state.report?download(`/api/runs/${state.report.run_id}/export?format=markdown&version=${state.report.version}`,`company-analysis-${state.report.company}-${state.report.year}-v${state.report.version}.md`).catch(e=>toast(e.message,true)):toast(t('run_missing'),true);
  qs('#show-traces').onclick=()=>showTrace('traces');qs('#show-reflections').onclick=()=>showTrace('reflections');
  qs('#load-run').onclick=()=>loadRun(qs('#load-run-id').value.trim());
  qs('#load-version').onclick=()=>state.report&&loadRun(state.report.run_id,Number(qs('#report-version').value));
  qs('#diff-version').onclick=showDiff;
  qs('#reload-runs').onclick=loadHistory;
  qs('#download-history').onclick=()=>download('/api/history/download','alpharesearch-workspace-history.zip').catch(e=>toast(e.message,true));
  qs('#export-full').onclick=()=>state.report?download(`/api/runs/${state.report.run_id}/download`,`run-${state.report.run_id}-full.json`).catch(e=>toast(e.message,true)):toast(t('run_missing'),true);
  for(const [suffix,format] of [['json','json'],['csv','csv'],['md','markdown']])qs('#export-'+suffix).onclick=()=>state.report?download(`/api/runs/${state.report.run_id}/export?format=${format}&version=${state.report.version}`,`report-${state.report.run_id}-v${state.report.version}.${suffix}`).catch(e=>toast(e.message,true)):toast(t('run_missing'),true);
  qs('#refresh-wiki').onclick=loadWiki;
  qs('#open-last-run').onclick=()=>{const run=lastSavedRun();if(run)loadRun(run.run_id);else toast(t('history_empty'),true)};
  qs('#run-midea-demo').onclick=runMideaDemo;
if(qs('#run-midea-ai'))qs('#run-midea-ai').onclick=runMideaAi;
  qs('#restore-run-btn').onclick=restoreRun;
  qs('#whatif-threshold').oninput=()=>qs('#whatif-label').textContent=qs('#whatif-threshold').value+'%';
  qs('#whatif-btn').onclick=simulate;qs('#compare-btn').onclick=compare;
  qs('#watch-add').onclick=addWatch;qs('#watch-scan').onclick=scanWatch;
  qs('#upload-form').onsubmit=upload;qs('#find-chunks').onclick=searchChunks;qs('#curate-form').onsubmit=curateFact;
  updateLanguage();
  // Every section loads independently: a failing endpoint must not blank the page.
  try{state.health=await req('/api/health')}catch(e){qs('#mode-indicator').textContent=t('status_unavailable')}
  updateLanguage();
  try{await loadOverview()}
  catch(e){
    qs('#kpis').innerHTML=`<div class="muted-box">${clean(t('overview_failed',{error:e.message}))}</div>`;
    qs('#revenue-chart').innerHTML='';qs('#cash-chart').innerHTML='';
    qs('#peer-table').innerHTML=`<tr><td colspan="6">${clean(t('overview_failed',{error:e.message}))}</td></tr>`;
    toast(t('overview_failed',{error:e.message}),true);
  }
  await loadHistory();
  await loadWiki();
});
