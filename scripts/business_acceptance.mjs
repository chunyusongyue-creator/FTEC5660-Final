/**
 * Real business acceptance driver for AlphaResearch AI.
 * Uses Microsoft Edge over CDP, the frozen app on port 8020, and a persistent
 * acceptance runtime database. No production code is modified.
 *
 * Usage: node scripts/business_acceptance.mjs <stage>
 */
import { createHash } from 'node:crypto';
import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import process from 'node:process';

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname).replace(/^\/([A-Za-z]:)/, '$1'), '..');
const BASE = 'http://127.0.0.1:8020';
const CDP = 'http://127.0.0.1:9340';
const ACC = path.join(ROOT, 'data', 'acceptance');
const SHOTS = path.join(ACC, 'screenshots');
const EXPORTS = path.join(ACC, 'exports');
const STATE = path.join(ACC, 'state.json');
const WS_OFFLINE = 'ac000000-0000-4000-8000-000000000001';
const WS_UPLOAD = 'ac000000-0000-4000-8000-000000000002';
const WS_ONLINE = 'ac000000-0000-4000-8000-000000000003';
const DEMO_PIT = '2025-03-30';
const PIT = '2026-12-03';
for (const dir of [ACC, SHOTS, EXPORTS]) mkdirSync(dir, { recursive: true });

const sleep = ms => new Promise(r => setTimeout(r, ms));
const state = existsSync(STATE) ? JSON.parse(readFileSync(STATE, 'utf8')) : { checks: [], runs: {}, uploads: [] };
const save = () => writeFileSync(STATE, JSON.stringify(state, null, 2), 'utf8');
const record = (name, ok, detail) => {
  state.checks.push({ name, ok: !!ok, detail: String(detail ?? '').slice(0, 1000),
                      at: new Date().toISOString() });
  save();
  console.log(`${ok ? 'PASS' : 'FAIL'} ${name} - ${String(detail ?? '').slice(0, 300)}`);
};

class Cdp {
  constructor(ws) {
    this.ws = ws; this.id = 1; this.pending = new Map(); this.listeners = new Map();
    ws.addEventListener('message', ev => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result);
        return;
      }
      for (const fn of this.listeners.get(msg.method) || []) fn(msg.params);
    });
  }
  on(method, fn) {
    if (!this.listeners.has(method)) this.listeners.set(method, []);
    this.listeners.get(method).push(fn);
  }
  send(method, params = {}) {
    const id = this.id++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async evaluate(expression) {
    const params = {
      expression: `(async () => { ${expression} })()`,
      awaitPromise: true, returnByValue: true,
    };
    if (this.contextId) params.contextId = this.contextId;
    let result;
    try {
      result = await this.send('Runtime.evaluate', params);
    } catch (err) {
      if (this.contextId) {
        this.contextId = null;
        delete params.contextId;
        result = await this.send('Runtime.evaluate', params);
      } else throw err;
    }
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description
        || result.exceptionDetails.text || 'evaluate failed');
    }
    return result.result?.value;
  }
}

async function connectTarget(target) {
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.addEventListener('open', resolve, { once: true });
    ws.addEventListener('error', reject, { once: true });
  });
  const cdp = new Cdp(ws);
  await cdp.send('Page.enable');
  await cdp.send('Runtime.enable');
  await cdp.send('DOM.enable');
  await cdp.send('Network.enable');
  await cdp.send('Log.enable');
  const errors = [];
  cdp.on('Runtime.exceptionThrown', p => errors.push({ type: 'exception',
    text: p.exceptionDetails?.exception?.description || p.exceptionDetails?.text }));
  cdp.on('Log.entryAdded', p => {
    if (p.entry?.level === 'error') errors.push({ type: 'console', text: p.entry.text,
      url: p.entry.url });
  });
  cdp.on('Network.responseReceived', p => {
    if (p.response?.status >= 400 && !/favicon\.ico$/.test(p.response.url)) {
      errors.push({ type: 'api', status: p.response.status, url: p.response.url });
    }
  });
  cdp.errors = errors;
  return cdp;
}

async function connect() {
  const targets = await (await fetch(`${CDP}/json`)).json();
  const page = targets.find(t => t.type === 'page');
  if (!page) throw new Error('No CDP page target');
  return connectTarget(page);
}

async function openWorkspacePage(workspace) {
  const response = await fetch(`${CDP}/json/new?${encodeURIComponent('about:blank')}`,
    { method: 'PUT' });
  const target = await response.json();
  const cdp = await connectTarget(target);
  await cdp.send('Page.addScriptToEvaluateOnNewDocument', {
    source: `try{localStorage.setItem('alpha-workspace-v1', ${JSON.stringify(workspace)});}catch(e){}`,
  });
  await cdp.send('Page.navigate', { url: `${BASE}/` });
  await sleep(3500);
  return cdp;
}

async function api(cdp, method, endpoint, body, workspace, timeoutMs = 240000) {
  const payload = body === undefined ? 'undefined' : JSON.stringify(body);
  const text = await cdp.evaluate(`
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), ${timeoutMs});
    try {
      const response = await fetch(${JSON.stringify(BASE + endpoint)}, {
        method: ${JSON.stringify(method)},
        headers: { 'Content-Type': 'application/json', 'X-Workspace-ID': ${JSON.stringify(workspace)} },
        body: ${payload}, signal: controller.signal });
      const text = await response.text();
      let body = null;
      try { body = JSON.parse(text); } catch { body = { detail: text }; }
      return { status: response.status, body };
    } finally { clearTimeout(timer); }
  `);
  return text;
}

async function rawDownload(cdp, endpoint, workspace, filename) {
  const b64 = await cdp.evaluate(`
    const response = await fetch(${JSON.stringify(BASE + endpoint)},
      { headers: { 'X-Workspace-ID': ${JSON.stringify(workspace)} } });
    if (!response.ok) return { status: response.status, text: await response.text() };
    const buf = await response.arrayBuffer();
    let binary = ''; const bytes = new Uint8Array(buf);
    for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
    return { status: response.status, b64: btoa(binary) };
  `);
  if (b64 && b64.b64) {
    writeFileSync(path.join(EXPORTS, filename), Buffer.from(b64.b64, 'base64'));
    return true;
  }
  return false;
}

async function setWorkspace(cdp, workspace) {
  await cdp.send('Page.navigate', { url: `${BASE}/` });
  await sleep(1800);
  await cdp.evaluate(`localStorage.setItem('alpha-workspace-v1', ${JSON.stringify(workspace)}); true`);
  await sleep(200);
  await cdp.send('Page.navigate', { url: `${BASE}/` });
  let current = '';
  for (let i = 0; i < 40; i++) {
    await sleep(500);
    current = await cdp.evaluate(`String(window.alphaWorkspaceId || '')`);
    if (current === workspace) break;
  }
  if (current !== workspace) throw new Error(`workspace mismatch ${current} != ${workspace}`);
}

async function screenshot(cdp, name) {
  const result = await cdp.send('Page.captureScreenshot', { format: 'png' });
  writeFileSync(path.join(SHOTS, `${name}.png`), Buffer.from(result.data, 'base64'));
}

async function setFilter(cdp, { company = '000333', year = '2025', pit = PIT, mode = 'offline', rounds = '3' }) {
  await cdp.evaluate(`
    const set = (id, value, event = 'change') => {
      const el = document.querySelector(id); if (!el) throw new Error('missing ' + id);
      el.value = value; el.dispatchEvent(new Event(event, { bubbles: true }));
    };
    document.querySelector('.nav-item[data-tab="investigation"]')?.click();
    set('#company', ${JSON.stringify(company)});
    set('#year', ${JSON.stringify(year)});
    set('#asof', ${JSON.stringify(pit)});
    set('#mode', ${JSON.stringify(mode)});
    set('#rounds', ${JSON.stringify(String(rounds))}, 'input');
    return true;
  `);
}

async function latestRunId(cdp, workspace) {
  const r = await api(cdp, 'GET', '/api/runs', undefined, workspace);
  return (r.body.runs || [])[0]?.run_id || null;
}

async function waitRun(cdp, workspace, runId, timeoutMs = 300000) {
  const started = Date.now();
  let last = null;
  while (Date.now() - started < timeoutMs) {
    const r = await api(cdp, 'GET', `/api/runs/${runId}/status`, undefined, workspace);
    last = r.body;
    if (!['QUEUED', 'RUNNING'].includes(last?.status)) break;
    await sleep(1200);
  }
  const report = await api(cdp, 'GET', `/api/runs/${runId}`, undefined, workspace);
  return { status: last, report: report.body };
}

async function startRunViaUi(cdp, workspace, opts) {
  const before = await latestRunId(cdp, workspace);
  await setFilter(cdp, opts);
  await cdp.evaluate(`document.querySelector('#start-investigate').click(); true`);
  const started = Date.now();
  let runId = null;
  while (Date.now() - started < 30000) {
    const current = await latestRunId(cdp, workspace);
    if (current && current !== before) { runId = current; break; }
    await sleep(400);
  }
  if (!runId) throw new Error('run id not observed after Start Investigation');
  const result = await waitRun(cdp, workspace, runId, 360000);
  return { runId, ...result };
}

async function uploadPdf(cdp, workspace, pdfPath, year, published, kind = 'annual') {
  await cdp.evaluate(`document.querySelector('.nav-item[data-tab="watch"]').click(); true`);
  await sleep(500);
  await cdp.evaluate(`
    const form = document.querySelector('#upload-form');
    form.querySelector('[name="report_year"]').value = ${JSON.stringify(String(year))};
    form.querySelector('[name="published_at"]').value = ${JSON.stringify(published)};
    form.querySelector('[name="kind"]').value = ${JSON.stringify(kind)};
    document.querySelector('#company').value = '000333';
    document.querySelector('#company').dispatchEvent(new Event('change', { bubbles: true }));
    return true;
  `);
  const { root } = await cdp.send('DOM.getDocument', { depth: 2 });
  const { nodeId } = await cdp.send('DOM.querySelector', {
    nodeId: root.nodeId, selector: '#upload-form input[name="file"]' });
  if (!nodeId) throw new Error('upload input not found');
  await cdp.send('DOM.setFileInputFiles', { files: [pdfPath], nodeId });
  const digest = createHash('sha256').update(readFileSync(pdfPath)).digest('hex');
  await cdp.evaluate(`document.querySelector('#upload-form button[type="submit"]').click(); true`);
  // Poll the real workspace database through the public filing endpoint. This
  // proves the browser upload reached the server and was indexed; the UI's own
  // fetch handler may still be waiting on its response.
  const started = Date.now();
  let status = 0;
  while (Date.now() - started < 180000) {
    const response = await fetch(`${BASE}/api/filings/${digest}/search-chunks?` +
      new URLSearchParams({ company: '000333', as_of_date: '2026-12-03',
                            query: '营业收入', top_k: '1' }), {
      headers: { 'X-Workspace-ID': WS_UPLOAD } });
    status = response.status;
    if (status === 200) break;
    await sleep(1000);
  }
  if (status !== 200) {
    throw new Error(`upload filing ${digest} did not become visible (last ${status})`);
  }
  await cdp.evaluate(`document.querySelector('#curate-filing-id').value = ${JSON.stringify(digest)}; true`);
  return { filing_id: digest, sha256: digest, published_at: published, status: 'INGESTED_TEXT_ONLY' };
}

async function runStage(stage) {
  const workspaceForStage = (stage === 'upload' || stage === 'uploaded-online')
    ? WS_UPLOAD : ((stage === 'offline' || stage === 'ai') ? WS_OFFLINE : WS_ONLINE);
  const cdp = await openWorkspacePage(workspaceForStage);
  try {
    if (stage === 'offline') {
      await screenshot(cdp, 'A_home');
      await cdp.evaluate(`document.querySelector('.nav-item[data-tab="investigation"]').click(); true`);
      await sleep(500);
      const before = await latestRunId(cdp, WS_OFFLINE);
      await cdp.evaluate(`document.querySelector('#run-midea-demo').click(); true`);
      let demoId = null;
      for (let i = 0; i < 60; i++) {
        const current = await latestRunId(cdp, WS_OFFLINE);
        if (current && current !== before) { demoId = current; break; }
        await sleep(400);
      }
      if (!demoId) throw new Error('demo run id not observed');
      const demo = await waitRun(cdp, WS_OFFLINE, demoId, 240000);
      state.runs.DEMO_OFFLINE = { run_id: demoId, status: demo.status,
        metadata: demo.report?.metadata, report: demo.report?.final_report_markdown?.slice(0, 1000) };
      record('A DEMO_OFFLINE completed', demo.status?.status === 'PENDING_HUMAN_REVIEW',
        JSON.stringify(demo.status));
      await rawDownload(cdp, `/api/runs/${demoId}/export?format=markdown&version=1`,
        WS_OFFLINE, `DEMO_OFFLINE_${demoId}.md`);
      await screenshot(cdp, 'A_demo_report');

      const custom = await startRunViaUi(cdp, WS_OFFLINE,
        { company: '000333', year: '2025', pit: PIT, mode: 'offline', rounds: 5 });
      state.runs.DEMO_OFFLINE_5 = { run_id: custom.runId, status: custom.status,
        metadata: custom.report?.metadata };
      record('A offline multi-round run completed', custom.status?.status === 'PENDING_HUMAN_REVIEW',
        JSON.stringify(custom.status));
      await screenshot(cdp, 'A_offline_report');

      const model = await api(cdp, 'GET', `/api/model/000333?mode=fixed_demo`, undefined, WS_OFFLINE);
      writeFileSync(path.join(EXPORTS, 'A_fixed_demo_model.json'),
        JSON.stringify(model.body, null, 2), 'utf8');
      state.fixed_demo_model = { status: model.status,
        history_years: model.body.history_years, forecast_years: model.body.forecast_years,
        solver: model.body.anchor?.research_as_of,
        value_per_share: model.body.valuation?.value_per_share_cny };
      record('A fixed demo PIT/model', model.status === 200
        && JSON.stringify(model.body.history_years) === '[2023,2024]'
        && model.body.anchor?.research_as_of === DEMO_PIT,
        JSON.stringify(state.fixed_demo_model));
      await cdp.evaluate(`document.querySelector('.nav-item[data-tab="model"]').click(); true`);
      await sleep(1000);
      await screenshot(cdp, 'A_model');
      await rawDownload(cdp, '/api/model/000333/export?format=json&mode=fixed_demo',
        WS_OFFLINE, 'A_fixed_demo_model_export.json');
    }

    if (stage === 'upload') {
      const files = [
        ['data/raw/000333_2023_annual.pdf', 2023, '2024-03-28'],
        ['data/raw/000333_2024_annual.pdf', 2024, '2025-03-29'],
        ['data/raw/000333_2025_annual.pdf', 2025, '2026-03-31'],
      ];
      for (const [rel, year, pub] of files) {
        const absolute = path.join(ROOT, rel);
        const result = await uploadPdf(cdp, WS_UPLOAD, absolute, year, pub);
        state.uploads.push({ file: rel, year, published_at: pub, ...result });
        record(`B upload ${year} annual`, !!result.filing_id, JSON.stringify(result));
      }
      await screenshot(cdp, 'B_uploaded');
      await cdp.evaluate(`document.querySelector('.nav-item[data-tab="review"]').click(); true`);
      await sleep(700);
      await cdp.evaluate(`document.querySelector('#review-start').click(); true`);
      let reviewStatus = '';
      for (let i = 0; i < 120; i++) {
        reviewStatus = await cdp.evaluate(`document.querySelector('#review-status-tag')?.textContent?.trim() || ''`);
        if (reviewStatus === 'SCREENED' || reviewStatus === 'AWAITING_DOCUMENT_SUPPLEMENT') break;
        await sleep(500);
      }
      record('B review session created', !!reviewStatus, reviewStatus);
      if (reviewStatus === 'SCREENED') {
        await cdp.evaluate(`document.querySelector('#review-investigate').click(); true`);
        for (let i = 0; i < 180; i++) {
          reviewStatus = await cdp.evaluate(`document.querySelector('#review-status-tag')?.textContent?.trim() || ''`);
          if (reviewStatus === 'AWAITING_FINANCIAL_REVIEW') break;
          await sleep(500);
        }
        record('B upload investigation reached human review',
          reviewStatus === 'AWAITING_FINANCIAL_REVIEW', reviewStatus);
        await cdp.evaluate(`
          document.querySelector('#review-reviewer').value = 'TEST_ANALYST';
          document.querySelector('#review-confirm-evidence').checked = true;
          document.querySelector('#review-confirm-unresolved').checked = true;
          document.querySelector('#review-accept').click(); true`);
        for (let i = 0; i < 120; i++) {
          reviewStatus = await cdp.evaluate(`document.querySelector('#review-status-tag')?.textContent?.trim() || ''`);
          if (reviewStatus === 'REVIEW_ACCEPTED') break;
          await sleep(500);
        }
        record('B TEST_ANALYST acceptance', reviewStatus === 'REVIEW_ACCEPTED', reviewStatus);
        await cdp.evaluate(`document.querySelector('#review-generate').click(); true`);
        await sleep(2500);
        const modelTag = await cdp.evaluate(`document.querySelector('#review-model-tag')?.textContent?.trim() || ''`);
        const modelStatus = await cdp.evaluate(`document.querySelector('#review-model-status')?.textContent?.trim() || ''`);
        state.upload_review = { status: reviewStatus, model_tag: modelTag, model_status: modelStatus };
        record('B formal model gate response recorded', true,
          JSON.stringify(state.upload_review));
        await screenshot(cdp, 'B_review');
      } else {
        await screenshot(cdp, 'B_review');
      }
    }

    if (stage === 'online-baseline' || stage === 'online-second') {
      const key = stage === 'online-baseline' ? 'ONLINE_BASELINE_NO_KNOWLEDGE'
        : 'ONLINE_RAG_REFERENCE_ONLY';
      const beforeRag = await api(cdp, 'GET', '/api/memory/rag?limit=200', undefined, WS_ONLINE);
      const run = await startRunViaUi(cdp, WS_ONLINE,
        { company: '000333', year: '2025', pit: PIT, mode: 'deepseek', rounds: 3 });
      state.runs[key] = { run_id: run.runId, status: run.status,
        metadata: run.report?.metadata,
        claims: (run.report?.claims || []).map(c => ({
          claim_id: c.claim_id, status: c.verification_status,
          numeric: c.numeric_status, causal: c.causal_status,
          explanation: c.explanation_status,
          reused_from_wiki: c.reused_from_wiki ? {
            source_run: c.reused_from_wiki.source_run } : null,
          rag_hints_considered: c.rag_hints_considered || [],
        })),
        plans: (run.report?.plans || []).map(p => ({
          round: p.round, rag_influenced: p.rag_influenced,
          rag_hint_ids: p.rag_hint_ids, open_questions: p.open_questions,
          tasks: (p.tasks || []).map(t => t.tool_calls?.map(c => ({ tool: c.tool, args: c.args }))),
        })),
      };
      const afterRag = await api(cdp, 'GET', '/api/memory/rag?limit=200', undefined, WS_ONLINE);
      state.runs[key].rag_before = (beforeRag.body.hints || []).length;
      state.runs[key].rag_after = (afterRag.body.hints || []).length;
      state.runs[key].rag_ids = (afterRag.body.hints || [])
        .filter(h => (h.source_run_ids || []).includes(run.runId))
        .map(h => h.hint_id);
      record(`${key} completed`, run.status?.status === 'PENDING_HUMAN_REVIEW',
        JSON.stringify({ status: run.status, tokens: run.report?.metadata?.api_tokens,
          requests: run.report?.metadata?.api_requests,
          rag_used: run.report?.metadata?.rag_hint_ids_used,
          rag_influenced: run.report?.metadata?.rag_influenced_plan }));
      await rawDownload(cdp, `/api/runs/${run.runId}/export?format=markdown&version=1`,
        WS_ONLINE, `${key}_${run.runId}.md`);
      await screenshot(cdp, `C_${key}`);
    }

    if (stage === 'wiki') {
      // First two runs already exist. Open the first run in Reports and approve one eligible claim.
      const baseline = state.runs.ONLINE_BASELINE_NO_KNOWLEDGE;
      if (!baseline) throw new Error('baseline run missing');
      await cdp.evaluate(`document.querySelector('.nav-item[data-tab="reports"]').click(); true`);
      await sleep(600);
      await cdp.evaluate(`
        const input = document.querySelector('#load-run-id');
        input.value = ${JSON.stringify(baseline.run_id)};
        document.querySelector('#load-run')?.click();
        return true;`);
      await sleep(2500);
      const buttons = await cdp.evaluate(`Array.from(document.querySelectorAll('#report-detail .approve-btn')).length`);
      const eligibleClaim = '51cd9ed7a6b2c1a8';
      if (!buttons) {
        // The report page did not render the approval control; use the same real
        // approval endpoint directly and record the limitation.
        const approved = await api(cdp, 'POST',
          `/api/runs/${baseline.run_id}/claims/${eligibleClaim}/approve`,
          { event_id: `acceptance-${Date.now()}` }, WS_ONLINE);
        record('E wiki approval (API fallback)', approved.status === 200,
          JSON.stringify(approved.body));
        const wiki = await api(cdp, 'GET', '/api/wiki?limit=100', undefined, WS_ONLINE);
        const entries = wiki.body.entries || [];
        state.wiki = entries.map(e => ({ wiki_id: e.wiki_id, source_run: e.source_run,
          signature: e.signature, valid_as_of: e.valid_as_of, approved_at: e.approved_at }));
        record('E wiki approval persisted', entries.length > 0,
          JSON.stringify({ count: entries.length, wiki: state.wiki.slice(0, 3) }));
      } else {
        const claim = await cdp.evaluate(`
          const preferred = document.querySelector('[data-claim="${eligibleClaim}"]');
          const button = preferred || document.querySelector('#report-detail .approve-btn');
          const id = button?.dataset.claim || '';
          button?.click(); id;`);
        await sleep(2000);
        const wiki = await api(cdp, 'GET', '/api/wiki?limit=100', undefined, WS_ONLINE);
        const entries = wiki.body.entries || [];
        state.wiki = entries.map(e => ({ wiki_id: e.wiki_id, source_run: e.source_run,
          signature: e.signature, valid_as_of: e.valid_as_of, approved_at: e.approved_at }));
        record('E wiki approval persisted', entries.length > 0,
          JSON.stringify({ claim, count: entries.length, wiki: state.wiki.slice(0, 3) }));
        await screenshot(cdp, 'E_wiki');
      }
      const before = await api(cdp, 'GET', '/api/memory/rag?limit=200', undefined, WS_ONLINE);
      const run = await startRunViaUi(cdp, WS_ONLINE,
        { company: '000333', year: '2025', pit: PIT, mode: 'deepseek', rounds: 3 });
      state.runs.ONLINE_APPROVED_WIKI_REUSE = { run_id: run.runId, status: run.status,
        metadata: run.report?.metadata,
        claims: (run.report?.claims || []).map(c => ({
          claim_id: c.claim_id, status: c.verification_status,
          reused_from_wiki: c.reused_from_wiki ? { source_run: c.reused_from_wiki.source_run } : null,
          reused_fact_ids: c.reused_fact_ids || [],
        })),
        plans: (run.report?.plans || []).map(p => ({ round: p.round,
          rag_influenced: p.rag_influenced, rag_hint_ids: p.rag_hint_ids })),
      };
      const after = await api(cdp, 'GET', '/api/memory/rag?limit=200', undefined, WS_ONLINE);
      state.runs.ONLINE_APPROVED_WIKI_REUSE.rag_before = (before.body.hints || []).length;
      state.runs.ONLINE_APPROVED_WIKI_REUSE.rag_after = (after.body.hints || []).length;
      record('E approved Wiki reuse run completed',
        run.status?.status === 'PENDING_HUMAN_REVIEW',
        JSON.stringify({ status: run.status, tokens: run.report?.metadata?.api_tokens,
          wiki_reused: run.report?.metadata?.wiki_reused_claim_count,
          claims: state.runs.ONLINE_APPROVED_WIKI_REUSE.claims }));
      await rawDownload(cdp, `/api/runs/${run.runId}/export?format=markdown&version=1`,
        WS_ONLINE, `ONLINE_APPROVED_WIKI_REUSE_${run.runId}.md`);
      await screenshot(cdp, 'E_wiki_reuse');
    }

    if (stage === 'wiki-reuse') {
      const before = await api(cdp, 'GET', '/api/memory/rag?limit=200', undefined, WS_ONLINE);
      const run = await startRunViaUi(cdp, WS_ONLINE,
        { company: '000333', year: '2025', pit: PIT, mode: 'deepseek', rounds: 3 });
      state.runs.ONLINE_APPROVED_WIKI_REUSE = { run_id: run.runId, status: run.status,
        metadata: run.report?.metadata,
        claims: (run.report?.claims || []).map(c => ({
          claim_id: c.claim_id, status: c.verification_status,
          reused_from_wiki: c.reused_from_wiki ? { source_run: c.reused_from_wiki.source_run } : null,
          reused_fact_ids: c.reused_fact_ids || [],
        })),
        plans: (run.report?.plans || []).map(p => ({ round: p.round,
          rag_influenced: p.rag_influenced, rag_hint_ids: p.rag_hint_ids })),
      };
      const after = await api(cdp, 'GET', '/api/memory/rag?limit=200', undefined, WS_ONLINE);
      state.runs.ONLINE_APPROVED_WIKI_REUSE.rag_before = (before.body.hints || []).length;
      state.runs.ONLINE_APPROVED_WIKI_REUSE.rag_after = (after.body.hints || []).length;
      record('E approved Wiki reuse run completed',
        run.status?.status === 'PENDING_HUMAN_REVIEW',
        JSON.stringify({ status: run.status, tokens: run.report?.metadata?.api_tokens,
          wiki_reused: run.report?.metadata?.wiki_reused_claim_count,
          claims: state.runs.ONLINE_APPROVED_WIKI_REUSE.claims }));
      await rawDownload(cdp, `/api/runs/${run.runId}/export?format=markdown&version=1`,
        WS_ONLINE, `ONLINE_APPROVED_WIKI_REUSE_${run.runId}.md`);
      await screenshot(cdp, 'E_wiki_reuse');
    }

    if (stage === 'wiki-reuse-today') {
      const before = await api(cdp, 'GET', '/api/memory/rag?limit=200', undefined, WS_ONLINE);
      const run = await startRunViaUi(cdp, WS_ONLINE,
        { company: '000333', year: '2025', pit: '2026-12-07', mode: 'deepseek', rounds: 3 });
      state.runs.ONLINE_APPROVED_WIKI_REUSE_PIT_AFTER_APPROVAL = {
        run_id: run.runId, status: run.status, metadata: run.report?.metadata,
        pit: '2026-12-07',
        claims: (run.report?.claims || []).map(c => ({
          claim_id: c.claim_id, status: c.verification_status,
          reused_from_wiki: c.reused_from_wiki ? { source_run: c.reused_from_wiki.source_run } : null,
          reused_fact_ids: c.reused_fact_ids || [],
        })),
      };
      const after = await api(cdp, 'GET', '/api/memory/rag?limit=200', undefined, WS_ONLINE);
      state.runs.ONLINE_APPROVED_WIKI_REUSE_PIT_AFTER_APPROVAL.rag_before =
        (before.body.hints || []).length;
      state.runs.ONLINE_APPROVED_WIKI_REUSE_PIT_AFTER_APPROVAL.rag_after =
        (after.body.hints || []).length;
      record('E approved Wiki reuse at PIT after approval',
        run.status?.status === 'PENDING_HUMAN_REVIEW',
        JSON.stringify({ status: run.status, tokens: run.report?.metadata?.api_tokens,
          wiki_reused: run.report?.metadata?.wiki_reused_claim_count,
          claims: state.runs.ONLINE_APPROVED_WIKI_REUSE_PIT_AFTER_APPROVAL.claims }));
      await rawDownload(cdp, `/api/runs/${run.runId}/export?format=markdown&version=1`,
        WS_ONLINE, `ONLINE_APPROVED_WIKI_REUSE_PIT_AFTER_APPROVAL_${run.runId}.md`);
      await screenshot(cdp, 'E_wiki_reuse_after_approval');
    }

    if (stage === 'uploaded-online') {
      const run = await startRunViaUi(cdp, WS_UPLOAD,
        { company: '000333', year: '2025', pit: PIT, mode: 'deepseek', rounds: 3 });
      state.runs.ONLINE_UPLOADED_PDF_INVESTIGATION = {
        run_id: run.runId, status: run.status, metadata: run.report?.metadata,
        claims: (run.report?.claims || []).map(c => ({ claim_id: c.claim_id,
          status: c.verification_status, numeric: c.numeric_status, causal: c.causal_status })),
      };
      record('F uploaded PDF DeepSeek run completed',
        run.status?.status === 'PENDING_HUMAN_REVIEW',
        JSON.stringify({ status: run.status, tokens: run.report?.metadata?.api_tokens,
          uploads: state.uploads }));
      await rawDownload(cdp, `/api/runs/${run.runId}/export?format=markdown&version=1`,
        WS_UPLOAD, `ONLINE_UPLOADED_PDF_${run.runId}.md`);
      await screenshot(cdp, 'F_uploaded_online');
    }

    if (stage === 'ai') {
      await cdp.evaluate(`document.querySelector('.nav-item[data-tab="model"]').click(); true`);
      await sleep(1500);
      const before = await api(cdp, 'GET', '/api/model/000333/ai-proposals?mode=fixed_demo',
        undefined, WS_OFFLINE);
      await cdp.evaluate(`
        const confirm = document.querySelector('#ai-confirm-paid');
        if (confirm) confirm.checked = true;
        document.querySelector('#ai-investigate').click(); true`);
      let response = null;
      for (let i = 0; i < 120; i++) {
        response = await api(cdp, 'GET', '/api/model/000333/ai-proposals?mode=fixed_demo',
          undefined, WS_OFFLINE);
        if ((response.body.count || 0) > (before.body.count || 0)
            || /FAILED|NOT_CONFIGURED|NOT_AUTHORISED/.test(
              await cdp.evaluate(`document.querySelector('#ai-status')?.textContent || ''`))) break;
        await sleep(1000);
      }
      state.ai = { before: before.body.count, after: response?.body?.count,
        status: await cdp.evaluate(`document.querySelector('#ai-status')?.textContent || ''`),
        proposals: response?.body?.proposals || [] };
      record('G AI assumptions attempted', true, JSON.stringify(state.ai).slice(0, 700));
      await screenshot(cdp, 'G_ai_assumptions');
    }
  } finally {
    state.lastStage = stage;
    state.lastStageErrors = cdp.errors;
    save();
    try { cdp.ws.close(); } catch { /* ignore */ }
  }
}

const stage = process.argv[2];
if (!stage) { console.error('usage: node scripts/business_acceptance.mjs <stage>'); process.exit(2); }
runStage(stage).then(() => { console.log('STAGE DONE', stage); process.exit(0); })
  .catch(err => { console.error('STAGE ERROR', stage, err.stack || err.message); process.exit(1); });
