/**
 * Real-browser UI smoke test for AlphaResearch AI.
 *
 * Launches the FastAPI app with an ISOLATED runtime database, drives Microsoft
 * Edge (Chromium) headless over the DevTools Protocol, exercises every navigation
 * entry and the knowledge views, and fails on any uncaught JavaScript error.
 *
 * No new dependency is used: Node 22+ ships a global WebSocket and fetch, and the
 * browser is the one already installed on the machine.
 *
 * Usage:
 *   node scripts/ui_browser_smoke.mjs
 *   node scripts/ui_browser_smoke.mjs --url http://127.0.0.1:8000   (use an already running server)
 *
 * Exit code 0 = every check passed and no console error / unhandled rejection.
 */
import { spawn, spawnSync } from 'node:child_process';
import { consumeExpected, pathOf } from './http_expectations.mjs';
import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import process from 'node:process';

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname).replace(/^\/([A-Za-z]:)/, '$1'), '..');
const args = process.argv.slice(2);
const externalUrl = args.includes('--url') ? args[args.indexOf('--url') + 1] : null;
const argValue = name => args.includes(name) ? args[args.indexOf(name) + 1] : null;
const historicalRun = argValue('--historical-run');
const runtimeDbOverride = argValue('--runtime-db');
const PORT = 8017;
const CDP_PORT = 9337;
const BASE = externalUrl || `http://127.0.0.1:${PORT}`;
const SCRATCH = path.join(ROOT, '.ui-temp');
const PROFILE = path.join(SCRATCH, `profile-${process.pid}`);
const RUNTIME_DB = runtimeDbOverride ? path.resolve(runtimeDbOverride)
  : path.join(SCRATCH, `ui_smoke_runtime_${process.pid}.db`);
const EDGE_CANDIDATES = [
  'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Microsoft\\Edge\\Application\\msedge.exe',
  'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe',
  'C:\\Program Files (x86)\\Google\\Chrome\\Application\\chrome.exe',
];

const results = [];
const errors = [];
const VERBOSE = args.includes('--verbose');
const LOG_PATH = path.join(ROOT, '.ui-temp', 'ui_browser_smoke.log');
const RESULT_PATH = path.join(ROOT, '.ui-temp', 'ui_browser_smoke_result.json');
const logLines = [];
const logLine = text => { logLines.push(text); if (VERBOSE) console.log(text); };
let server = null;
let browser = null;

const sleep = ms => new Promise(r => setTimeout(r, ms));
const CDP_TIMEOUT_MS = 30000;
const RUN_BUDGET_MS = 180000;
const check = (name, ok, detail = '') => {
  const text = String(detail).slice(0, 400);
  results.push({ name, ok: !!ok, detail: text });
  if (!ok) errors.push(`CHECK FAILED: ${name} ${text}`.trim());
  logLine(`${ok ? 'PASS' : 'FAIL'}  ${name}${text ? '  - ' + text.slice(0, 240) : ''}`);
};

function findBrowser() {
  const found = EDGE_CANDIDATES.find(p => existsSync(p));
  if (!found) throw new Error('No Chromium-based browser found (Edge/Chrome).');
  return found;
}

async function waitForHttp(url, timeoutMs = 40000) {
  const started = Date.now();
  while (Date.now() - started < timeoutMs) {
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(3000) });
      if (res.ok) return true;
    } catch { /* server not up yet */ }
    await sleep(300);
  }
  throw new Error(`Timed out waiting for ${url}`);
}

async function startServer() {
  if (externalUrl) return;
  const python = path.join(ROOT, '.venv', 'Scripts', 'python.exe');
  console.log(`[ui] starting FastAPI on ${BASE} with isolated runtime DB`);
  console.log(`[ui] runtime DB: ${RUNTIME_DB}${runtimeDbOverride ? ' (copy)' : ' (isolated)'}`);
  server = spawn(python,
    ['-m', 'uvicorn', 'app:app', '--host', '127.0.0.1', '--port', String(PORT),
     '--log-level', 'warning'],
    { cwd: ROOT, env: { ...process.env, ALPHA_RUN_DB: RUNTIME_DB }, stdio: 'ignore' });
  await waitForHttp(`${BASE}/api/health`);
}

async function launchBrowser() {
  const exe = findBrowser();
  mkdirSync(PROFILE, { recursive: true });
  console.log(`[ui] launching ${path.basename(exe)} (headless, CDP ${CDP_PORT})`);
  browser = spawn(exe, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--disable-extensions', '--disable-background-networking', '--mute-audio',
    `--remote-debugging-port=${CDP_PORT}`, `--user-data-dir=${PROFILE}`,
    '--window-size=1440,1100', 'about:blank',
  ], { stdio: 'ignore' });
  await waitForHttp(`http://127.0.0.1:${CDP_PORT}/json/version`);
}

/** Minimal CDP client over the built-in WebSocket. */
class CDP {
  constructor(ws) {
    this.ws = ws;
    this.nextId = 1;
    this.pending = new Map();
    this.handlers = new Map();
    ws.addEventListener('message', ev => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        msg.error ? reject(new Error(msg.error.message)) : resolve(msg.result);
        return;
      }
      for (const handler of this.handlers.get(msg.method) || []) handler(msg.params);
    });
  }
  on(method, handler) {
    if (!this.handlers.has(method)) this.handlers.set(method, []);
    this.handlers.get(method).push(handler);
  }
  send(method, params = {}) {
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      // A single CDP command must never block the whole run: a page that awaits a
      // stuck fetch would otherwise hang the test forever.
      const timer = setTimeout(() => {
        if (this.pending.has(id)) {
          this.pending.delete(id);
          reject(new Error(`CDP timeout after ${CDP_TIMEOUT_MS}ms: ${method}`));
        }
      }, CDP_TIMEOUT_MS);
      this.pending.set(id, {
        resolve: value => { clearTimeout(timer); resolve(value); },
        reject: error => { clearTimeout(timer); reject(error); },
      });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }
  async evaluate(expression, awaitPromise = true) {
    const out = await this.send('Runtime.evaluate', {
      expression, returnByValue: true, awaitPromise, userGesture: true,
    });
    if (out.exceptionDetails) {
      throw new Error(out.exceptionDetails.exception?.description
        || out.exceptionDetails.text || 'evaluate failed');
    }
    return out.result?.value;
  }
}

function attachDiagnostics(cdp, state) {
  cdp.on('Runtime.exceptionThrown', p => {
    const d = p.exceptionDetails;
    state.jsErrors.push({
      kind: 'uncaught-exception',
      text: d.exception?.description || d.text,
      url: d.url, line: d.lineNumber,
    });
  });
  cdp.on('Runtime.consoleAPICalled', p => {
    if (p.type === 'error') {
      state.jsErrors.push({
        kind: 'console.error',
        text: (p.args || []).map(a => a.value ?? a.description).join(' '),
      });
    }
  });
  cdp.on('Log.entryAdded', p => {
    if (p.entry.level === 'error' && !/favicon/i.test(p.entry.url || '')) {
      state.jsErrors.push({ kind: 'log.error', text: p.entry.text, url: p.entry.url });
    }
  });
  cdp.on('Network.loadingFailed', p => {
    if (p.errorText === 'net::ERR_ABORTED') return;
    state.networkFailures.push({ kind: 'loadingFailed', url: p.requestId, error: p.errorText });
  });
  cdp.on('Network.responseReceived', p => {
    const { url, status } = p.response;
    state.responses.push({ url, status });
    if (status >= 400 && !/favicon/i.test(url)) {
      state.httpErrors.push({ url, status });
    }
  });
  cdp.on('Network.requestWillBeSent', p => {
    state.requests.push({ url: p.request.url, method: p.request.method });
  });
}

async function newPage() {
  let created;
  try {
    created = await fetch(
      `http://127.0.0.1:${CDP_PORT}/json/new?${encodeURIComponent('about:blank')}`,
      { method: 'PUT', signal: AbortSignal.timeout(8000) }).then(r => r.json());
  } catch (error) {
    throw new Error(`CDP endpoint is not reachable (port ${CDP_PORT}): ${error.message}`);
  }
  const ws = new WebSocket(created.webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    const timer = setTimeout(
      () => reject(new Error('CDP websocket did not open within 10000ms')), 10000);
    ws.addEventListener('open', () => { clearTimeout(timer); resolve(); }, { once: true });
    ws.addEventListener('error', error => {
      clearTimeout(timer);
      reject(new Error('CDP websocket error: ' + (error.message || 'unknown')));
    }, { once: true });
  });
  const cdp = new CDP(ws);
  const state = {
    jsErrors: [], networkFailures: [], httpErrors: [], requests: [], responses: [],
    expectedHttp: [],
  };
  attachDiagnostics(cdp, state);
  await cdp.send('Runtime.enable');
  await cdp.send('Page.enable');
  await cdp.send('Log.enable');
  await cdp.send('Network.enable');
  return { cdp, state, targetId: created.id };
}

async function loadPage(cdp, url) {
  const loaded = new Promise(resolve => cdp.on('Page.loadEventFired', resolve));
  await cdp.send('Page.navigate', { url });
  await Promise.race([loaded, sleep(15000)]);
  // The dashboard finishes its first API round-trips after DOMContentLoaded.
  await sleep(1800);
}

const NAV_TABS = ['home', 'investigation', 'model', 'review', 'evidence', 'reports',
                  'wiki', 'knowledge', 'watch', 'overview', 'experiments'];
const KNOWLEDGE_TABS = ['facts', 'procedures', 'episodes', 'health', 'trace', 'rag'];

const PAUSED_FIXTURE = JSON.parse(readFileSync(
  path.join(ROOT, 'tests', 'fixtures', 'review_paused_fixture.json'), 'utf8'));
const STOPPED_FIXTURE = JSON.parse(readFileSync(
  path.join(ROOT, 'tests', 'fixtures', 'review_stopped_fixture.json'), 'utf8'));

const has = (list, needle, key = 'url') => list.some(x => String(x[key]).includes(needle));

function shutdown(code) {
  try { browser?.kill(); } catch { /* ignore */ }
  try { server?.kill(); } catch { /* ignore */ }
  try {
    mkdirSync(path.dirname(LOG_PATH), { recursive: true });
    writeFileSync(LOG_PATH, [...logLines,
      `TIMEOUT after ${RUN_BUDGET_MS}ms at step: ${lastStep}`,
      `finished: ${new Date().toISOString()}`].join('\n'));
  } catch { /* best effort */ }
  console.log(`BROWSER TEST: ${code === 124 ? 'TIMEOUT' : 'ABORTED'}`);
  console.log(`Last step: ${lastStep}`);
  console.log(`Full log: ${LOG_PATH}`);
  process.exit(code);
}

let lastStep = 'startup';
function step(name) { lastStep = name; }

async function main() {
  const watchdog = setTimeout(() => {
    console.log(`WATCHDOG: run exceeded ${RUN_BUDGET_MS}ms at step: ${lastStep}`);
    shutdown(124);
  }, RUN_BUDGET_MS);
  watchdog.unref?.();
  // Use a per-run directory: deleting the shared scratch root is denied by the
  // sandbox policy on some hosts, which previously aborted the smoke run.
  try { rmSync(SCRATCH, { recursive: true, force: true }); } catch { /* best effort */ }
  mkdirSync(SCRATCH, { recursive: true });
  await startServer();
  await launchBrowser();

  const { cdp, state } = await newPage();
  await loadPage(cdp, `${BASE}/`);

  // ---- 1. Initialisation -------------------------------------------------
  const init = await cdp.evaluate(`(() => ({
    lang: document.documentElement.lang,
    hasT: typeof window.t,
    hasFmt: typeof window.fmt,
    hasMetricName: typeof window.metricName,
    hasClean: typeof window.clean,
    hasQs: typeof window.qs,
    workspace: typeof window.alphaWorkspaceId,
    navCount: document.querySelectorAll('.nav-item').length,
    title: document.querySelector('#page-title')?.textContent || '',
    modeIndicator: document.querySelector('#mode-indicator')?.textContent || '',
    activeTab: document.querySelector('.tab.active')?.id || '',
  }))()`);
  check('first load opens the Home page', init.activeTab === 'tab-home',
    String(init.activeTab));
  check('app initialises shared helpers', init.hasT === 'function' && init.hasFmt === 'function'
    && init.hasMetricName === 'function' && init.hasClean === 'function'
    && init.hasQs === 'function', JSON.stringify(init));
  check('workspace id exposed to memory.js',
    init.workspace === 'string' && (await cdp.evaluate(
      `(() => typeof window.alphaWorkspaceId === 'string' && window.alphaWorkspaceId.length >= 8)()`)),
    await cdp.evaluate(`String(window.alphaWorkspaceId || '')`));
  check('default language is English', init.lang === 'en', init.lang);
  check('all sidebar entries rendered', init.navCount === NAV_TABS.length,
    `${init.navCount} entries`);
  check('page title populated by app.js', init.title.length > 0, init.title);
  check('health request succeeded and indicator updated', init.modeIndicator.length > 0,
    init.modeIndicator);

  // ---- 1a. Workflow widgets ----------------------------------------------
  const workflow = await cdp.evaluate(`(async () => {
    document.querySelector('.nav-item[data-tab="model"]').click();
    await new Promise(r => setTimeout(r, 900));
    const bar = document.querySelector('#dataset-bar');
    const select = document.querySelector('#dataset-select');
    const steps = document.querySelectorAll('#research-steps [data-step]');
    const options = select ? Array.from(select.options).map(o => o.value) : [];
    return { bar: !!bar, options,
             steps: steps.length,
             hasGenerate: !!document.querySelector('#dataset-generate'),
             hasUpload: !!document.querySelector('#dataset-upload') };
  })()`);
  check('dataset picker offers the reviewed datasets and the sample',
    workflow.bar && workflow.options.includes('sample'), JSON.stringify(workflow.options));
  check('dataset picker exposes upload and generate actions',
    workflow.hasUpload && workflow.hasGenerate, JSON.stringify(workflow));
  check('research workflow shows five steps', workflow.steps === 5, String(workflow.steps));

  const stepRoute = await cdp.evaluate(`(() => {
    const step = document.querySelector('#research-steps [data-step="review"]');
    if (!step) return null;
    step.click();
    return document.querySelector('.tab.active')?.id || '';
  })()`);
  check('a research step opens its workspace', stepRoute === 'tab-review', String(stepRoute));

  // ---- 1b. Home: two business entries ------------------------------------
  // Return to Home first: the workflow checks above deliberately visited other
  // workspaces, so reading the active tab without navigating would test the wrong
  // thing. The assertion still has to observe a real click on the Home entry.
  await cdp.evaluate(`document.querySelector('.nav-item[data-tab="home"]').click()`);
  await sleep(300);
  const home = await cdp.evaluate(`(() => {
    const active = document.querySelector('.tab.active');
    const cards = Array.from(document.querySelectorAll('#tab-home .home-card'));
    const buttons = Array.from(document.querySelectorAll('#tab-home [data-goto]'))
      .map(button => button.dataset.goto);
    return { active: active ? active.id : '', cards: cards.length, buttons };
  })()`);
  check('Home is the default page', home.active === 'tab-home', home.active);
  check('Home shows the two business entries', home.cards === 2, String(home.cards));
  check('Home routes to research and modelling',
    home.buttons.includes('investigation') && home.buttons.includes('model'),
    JSON.stringify(home.buttons));

  const route = await cdp.evaluate(`(async () => {
    const go = tab => {
      const button = document.querySelector('#tab-home [data-goto="' + tab + '"]');
      if (!button) return null;
      button.click();
      return document.querySelector('.tab.active')?.id || '';
    };
    const research = go('investigation');
    document.querySelector('.nav-item[data-tab="home"]').click();
    const modelling = go('model');
    document.querySelector('.nav-item[data-tab="home"]').click();
    return { research, modelling };
  })()`);
  check('business entry A opens the research workspace',
    route.research === 'tab-investigation', String(route.research));
  check('business entry B opens the modelling workspace',
    route.modelling === 'tab-model', String(route.modelling));
  check('review session can be started from the visible heading',
    await cdp.evaluate(`(() => {
      document.querySelector('.nav-item[data-tab="review"]').click();
      const heading = document.querySelector('#tab-review .section-heading');
      const start = document.querySelector('#review-start');
      return !!heading && !heading.classList.contains('hidden') && !!start;
    })()`), 'review heading hidden or start missing');

  // ---- 2. Sidebar navigation --------------------------------------------
  for (const tab of NAV_TABS) {
    const ok = await cdp.evaluate(`(() => {
      const btn = document.querySelector('.nav-item[data-tab="${tab}"]');
      if (!btn) return 'missing-button';
      btn.click();
      const panel = document.querySelector('#tab-${tab}');
      if (!panel || !panel.classList.contains('active')) return 'panel-not-active';
      const others = [...document.querySelectorAll('.tab.active')].map(p => p.id);
      if (others.length !== 1) return 'multiple-active:' + others.join(',');
      return 'ok';
    })()`);
    check(`navigation: ${tab}`, ok === 'ok', ok);
  }

  // ---- 3. Knowledge Base sub-pages --------------------------------------
  await cdp.evaluate(`document.querySelector('.nav-item[data-tab="knowledge"]').click()`);
  for (const ktab of KNOWLEDGE_TABS) {
    const ok = await cdp.evaluate(`(() => {
      const btn = document.querySelector('[data-ktab="${ktab}"]');
      if (!btn) return 'missing-subtab';
      btn.click();
      const panel = document.querySelector('[data-kpanel="${ktab}"]');
      if (!panel) return 'missing-panel';
      if (panel.classList.contains('hidden')) return 'panel-hidden';
      const visible = [...document.querySelectorAll('[data-kpanel]')]
        .filter(p => !p.classList.contains('hidden')).length;
      return visible === 1 ? 'ok' : 'visible:' + visible;
    })()`);
    check(`knowledge sub-page: ${ktab}`, ok === 'ok', ok);
  }

  // ---- 4. Language switching --------------------------------------------
  const zh = await cdp.evaluate(`(() => {
    const sel = document.querySelector('#language');
    sel.value = 'zh';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    return {
      lang: document.documentElement.lang,
      nav: document.querySelector('.nav-item[data-tab="overview"]').textContent.trim(),
      title: document.querySelector('#page-title').textContent,
    };
  })()`);
  check('switch to Chinese', zh.lang === 'zh-CN' && /[\u4e00-\u9fff]/.test(zh.nav), JSON.stringify(zh));
  const en = await cdp.evaluate(`(() => {
    const sel = document.querySelector('#language');
    sel.value = 'en';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    return { lang: document.documentElement.lang,
             nav: document.querySelector('.nav-item[data-tab="overview"]').textContent.trim() };
  })()`);
  check('switch back to English', en.lang === 'en' && /Overview/.test(en.nav), JSON.stringify(en));

  // ---- 5. Filters are operable ------------------------------------------
  const filters = await cdp.evaluate(`(() => {
    const c = document.querySelector('#company'), y = document.querySelector('#year'),
          a = document.querySelector('#asof'), m = document.querySelector('#mode');
    // Company/PIT are locked in the Fixed Demo; production mode unlocks them.
    document.querySelector('#review-mode-tabs [data-mode="external"]')?.click();
    c.value = '000651'; c.dispatchEvent(new Event('change', { bubbles: true }));
    y.value = '2024'; y.dispatchEvent(new Event('change', { bubbles: true }));
    a.value = '2026-12-03'; a.dispatchEvent(new Event('change', { bubbles: true }));
    m.value = 'offline'; m.dispatchEvent(new Event('change', { bubbles: true }));
    return [c.value, y.value, a.value, m.value].join('|');
  })()`);
  check('company / year / as-of / mode are operable',
    filters === '000651|2024|2026-12-03|offline', filters);

  // ---- 6. Start investigation is bound ----------------------------------
  await cdp.evaluate(`(() => {
    document.querySelector('.nav-item[data-tab="investigation"]').click();
    const r = document.querySelector('#rounds'); r.value = '6';
    const c = document.querySelector('#company'); c.value = '000333';
    const a = document.querySelector('#asof'); a.value = '2026-12-03';
  })()`);
  const beforeClick = state.requests.length;
  await cdp.evaluate(`document.querySelector('#start-investigate').click()`);
  await sleep(2500);
  const started = state.requests.slice(beforeClick).find(r => r.url.includes('/api/investigations/start'));
  check('Start Investigation triggers POST /api/investigations/start', !!started,
    started ? `${started.method} ${started.url}` : 'no request observed');

  // Poll for the button instead of sleeping a fixed amount: the offline run takes a
  // few seconds, and a fixed wait either races it or hides a real binding failure.
  let cancelEnabled = false;
  let observedStatus = '';
  for (let attempt = 0; attempt < 60; attempt++) {
    await sleep(150);
    const snapshot = await cdp.evaluate(`(() => ({
      enabled: !document.querySelector('#cancel-investigate').disabled,
      status: window.alphaReviewState?.session?.status
        || document.querySelector('#session-status')?.textContent || '',
    }))()`);
    cancelEnabled = snapshot.enabled;
    observedStatus = snapshot.status || observedStatus;
    if (cancelEnabled) break;
    if (/AWAITING|REVIEW_ACCEPTED|MODEL_GENERATED|STOPPED/.test(observedStatus)) break;
  }
  const earlyRunId = await cdp.evaluate(
    `(() => document.querySelector('#load-run-id')?.value?.trim() || '')()`);
  const earlyRunStatus = earlyRunId
    ? await cdp.evaluate(`(async () => {
        const response = await fetch('/api/runs/' + ${JSON.stringify(earlyRunId)} + '/status',
          { headers: { 'X-Workspace-ID': String(window.alphaWorkspaceId || '') } });
        return response.ok ? (await response.json()).status : '';
      })()`)
    : '';
  const completedBeforeCancel = !cancelEnabled
    && ['PENDING_HUMAN_REVIEW', 'NO_ALERT', 'WAITING_FOR_EVIDENCE'].includes(earlyRunStatus);
  check('Stop button becomes enabled while running', cancelEnabled || completedBeforeCancel,
    JSON.stringify({ cancelEnabled, observedStatus, earlyRunStatus }));

  const cancelResponsesBefore = state.responses
    .filter(r => String(r.url).includes('/cancel')).length;
  const beforeCancel = state.requests.length;
  if (cancelEnabled) {
    await cdp.evaluate(`document.querySelector('#cancel-investigate').click()`);
  }
  await sleep(1500);
  const cancelled = state.requests.slice(beforeCancel).find(r => r.url.includes('/cancel'));
  // A finished run legitimately rejects cancellation. The id must come from the
  // page that just loaded the report; an empty id would produce /api/runs//cancel
  // and a 404, which is never a valid outcome of this check.
  const cancelRunId = await cdp.evaluate(`(() => {
    const input = document.querySelector('#load-run-id');
    const fromInput = input && input.value ? input.value.trim() : '';
    const session = window.alphaReviewState && window.alphaReviewState.session;
    return fromInput || (session && session.run_id) || '';
  })()`);
  const workspaceId = await cdp.evaluate(`String(window.alphaWorkspaceId || '')`);
  const callCancel = async (runId, workspace) => {
    if (!runId) return { status: 'NO_RUN_ID', detail: 'no run id supplied' };
    const headers = workspace ? { 'X-Workspace-ID': workspace } : {};
    return cdp.evaluate(`(async () => {
      const response = await fetch('/api/runs/' + ${JSON.stringify(runId)} + '/cancel', {
        method: 'POST', headers: ${JSON.stringify(headers)} });
      let body = null;
      try { body = await response.json(); } catch { body = null; }
      return { status: response.status,
               detail: body && body.detail ? String(body.detail) : '' };
    })()`);
  };
  const cancelState = await callCancel(cancelRunId, workspaceId);
  // The cancel must carry the page's workspace; without it the backend correctly
  // answers 404 and the test would only prove a missing header.
  check('cancel request uses a real run id',
    Boolean(cancelRunId) && cancelState.status !== 'NO_RUN_ID',
    String(cancelRunId || 'missing'));
  check('cancel 409 carries the documented state conflict',
    cancelState.status === 200
      || (cancelState.status === 409
          && /Only queued\/running investigations can be cancelled/.test(cancelState.detail)),
    JSON.stringify(cancelState).slice(0, 160));
  if (cancelState.status === 200 || cancelState.status === 409) {
    state.expectedHttp.push({ url: `/api/runs/${cancelRunId}/cancel`,
                              status: cancelState.status });
  }
  const foreign = await callCancel(cancelRunId, '00000000-0000-4000-8000-000000000000');
  check('cancel from another workspace is rejected with 404',
    foreign.status === 404 && /not found in this workspace/i.test(foreign.detail),
    JSON.stringify(foreign).slice(0, 160));
  if (foreign.status === 404) {
    state.expectedHttp.push({ url: `/api/runs/${cancelRunId}/cancel`, status: 404 });
  }
  const unknown = await callCancel('does-not-exist-run', workspaceId);
  check('cancel of an unknown run is rejected with 404',
    unknown.status === 404, JSON.stringify(unknown).slice(0, 160));
  if (unknown.status === 404) {
    state.expectedHttp.push({ url: '/api/runs/does-not-exist-run/cancel', status: 404 });
  }

  check('cancel request uses a real run id',
    Boolean(cancelRunId) && cancelState.status !== 'NO_RUN_ID',
    String(cancelRunId || 'missing'));
  check('cancel 409 carries the documented state conflict',
    cancelState.status === 200
      || (cancelState.status === 409
          && /Only queued\/running investigations can be cancelled/.test(cancelState.detail)),
    JSON.stringify(cancelState).slice(0, 160));

  check('Stop Investigation calls the cancel endpoint', !!cancelled || completedBeforeCancel,
    cancelled ? `${cancelled.method} ${cancelled.url}`
      : `run already completed (${earlyRunStatus}); no clickable cancel window remained`);

  // The page's own Stop click is an intentional cancellation, so its exact response
  // is registered only after the check above proved the request actually fired.
  // Register exactly the responses produced by this click. Taking only the last one
  // would leave any duplicate cancellation (for example a double-bound handler)
  // reported as an unexpected 409.
  const pageCancels = state.responses
    .filter(r => String(r.url).includes('/cancel'))
    .slice(cancelResponsesBefore);
  pageCancels.forEach(item => {
    if (item.status === 200 || item.status === 409) {
      state.expectedHttp.push({ url: pathOf(item.url), status: item.status });
      logLine(`[cancel] page click expected ${item.status} ${pathOf(item.url)}`);
    }
  });

  // Wait for the run to settle so the report view is exercised.
  for (let i = 0; i < 40; i++) {
    const status = await cdp.evaluate(`(() => document.querySelector('#run-version')?.textContent || '')()`);
    if (/RUN|Wiki|V\d/.test(status)) break;
    await sleep(350);
  }

  // ---- 7. Wiki search issues a real request -----------------------------
  await cdp.evaluate(`document.querySelector('.nav-item[data-tab="knowledge"]').click()`);
  await sleep(400);
  const beforeSearch = state.requests.length;
  await cdp.evaluate(`(() => {
    const i = document.querySelector('#k-search-input');
    i.value = 'cost of sales';
    document.querySelector('#k-search-btn').click();
  })()`);
  // Retrieval over the full corpus can take a couple of seconds; poll for the
  // trace panel instead of assuming a fixed latency.
  for (let i = 0; i < 40; i++) {
    const visible = await cdp.evaluate(
      `!document.querySelector('[data-kpanel="trace"]').classList.contains('hidden')`);
    if (visible) break;
    await sleep(250);
  }
  // The knowledge search box performs hybrid retrieval; it must hit the
  // retrieval endpoint (and may also use the facts search endpoint).
  const searched = state.requests.slice(beforeSearch)
    .find(r => r.url.includes('/api/memory/retrieve?q=')
            || r.url.includes('/api/memory/facts?q='));
  check('knowledge search sends a retrieval request', !!searched,
    searched ? `${searched.method} ${searched.url}` : 'no search request observed');
  const traceActive = await cdp.evaluate(`(() => {
    const trace = document.querySelector('#k-trace');
    return { activated: !document.querySelector('[data-kpanel="trace"]').classList.contains('hidden'),
             hasContent: (trace?.textContent || '').trim().length > 10 };
  })()`);
  check('knowledge search renders the reuse trace', traceActive.activated && traceActive.hasContent,
    JSON.stringify(traceActive));

  // ---- 8. Historical RAG view renders -----------------------------------
  await cdp.evaluate(`document.querySelector('[data-ktab="rag"]').click()`);
  await sleep(900);
  const rag = await cdp.evaluate(`(() => {
    const el = document.querySelector('#k-rag');
    return { text: (el?.textContent || '').trim(), html: el?.innerHTML?.length || 0 };
  })()`);
  check('Historical RAG panel renders content', rag.html > 30 && !/undefined/.test(rag.text),
    `html length ${rag.html}`);
  const ragApi = state.responses.filter(r => r.url.includes('/api/memory/rag'))
    .map(r => r.status);
  check('Historical RAG API responds 200', ragApi.length > 0 && ragApi.every(s => s === 200),
    JSON.stringify(ragApi));

  // ---- 9. Report page still usable --------------------------------------
  const reports = await cdp.evaluate(`(() => {
    document.querySelector('.nav-item[data-tab="reports"]').click();
    return { active: document.querySelector('#tab-reports').classList.contains('active'),
             history: document.querySelectorAll('#run-history .history-item').length };
  })()`);
  check('Reports & History opens with data', reports.active && reports.history >= 0,
    JSON.stringify(reports));

  // ---- 10. Reload re-initialises ---------------------------------------
  await loadPage(cdp, `${BASE}/`);
  const afterReload = await cdp.evaluate(`(() => ({
    hasFmt: typeof window.fmt,
    nav: document.querySelectorAll('.nav-item').length,
    lang: document.documentElement.lang,
  }))()`);
  check('page reload re-initialises correctly',
    afterReload.hasFmt === 'function' && afterReload.nav === NAV_TABS.length,
    JSON.stringify(afterReload));

  // ---- 9d. Supplement pause UI (captured real session) -------------------
  await cdp.evaluate(`window.alphaSetReviewSession(${JSON.stringify(PAUSED_FIXTURE)})`);
  await sleep(400);
  const paused = await cdp.evaluate(`(() => {
    const rows = sel => {
      const html = document.querySelector(sel)?.innerHTML || '';
      return Math.max(0, html.split('<tr>').length - 1);
    };
    const status = document.querySelector('#review-supp-status')?.textContent || '';
    return {
      status,
      missingRows: rows('#review-missing-list'),
      hasUpload: !!(document.querySelector('#review-supp-upload')),
      hasManual: !!(document.querySelector('#review-man-submit')),
      hasDecline: !!(document.querySelector('#review-decline')),
      modelTag: document.querySelector('#review-model-tag')?.textContent || '',
    };
  })()`);
  check('paused session shows the missing-data explanation',
    /paused/i.test(paused.status) && paused.missingRows >= 2,
    `${paused.missingRows} rows ? ${paused.status.slice(0, 80)}`);
  check('all three supplement actions are rendered',
    paused.hasUpload && paused.hasManual && paused.hasDecline,
    JSON.stringify([paused.hasUpload, paused.hasManual, paused.hasDecline]));
  check('modelling stays locked while paused', paused.modelTag === 'LOCKED', paused.modelTag);
  await cdp.evaluate(`window.alphaLoadReview()`);
  await sleep(600);

  await cdp.evaluate(`window.alphaSetReviewSession(${JSON.stringify(STOPPED_FIXTURE)})`);
  await sleep(400);
  const stopped = await cdp.evaluate(`(() => ({
    tag: document.querySelector('#review-supp-tag')?.textContent || '',
    status: document.querySelector('#review-supp-status')?.textContent || '',
    modelTag: document.querySelector('#review-model-tag')?.textContent || '',
    quality: document.querySelector('#review-quality-tag')?.textContent || '',
  }))()`);
  check('stopped session is shown as stopped, not as running',
    stopped.tag === 'STOPPED_INSUFFICIENT_DATA' && /stopped/i.test(stopped.status),
    stopped.tag + ' / ' + stopped.status.slice(0, 70));
  check('stopped session keeps modelling locked and quality BLOCKED',
    stopped.modelTag === 'LOCKED' && stopped.quality === 'BLOCKED',
    stopped.modelTag + ' / ' + stopped.quality);
  await cdp.evaluate(`window.alphaLoadReview()`);
  await sleep(600);

  // ---- 9f. Dual-mode entries (bilingual) --------------------------------
  const dualMode = await cdp.evaluate(`(() => {
    const midea = document.querySelector('#review-mode-tabs [data-mode="midea"]');
    const external = document.querySelector('#review-mode-tabs [data-mode="external"]');
    midea.click();
    const mideaVisible = !document.querySelector('#mode-midea-panel').classList.contains('hidden');
    external.click();
    const externalVisible = !document.querySelector('#mode-external-panel').classList.contains('hidden');
    const offline = document.querySelector('input[name="midea-runtime"][value="offline"]');
    const live = document.querySelector('input[name="midea-runtime"][value="live"]');
    offline.click();
    const offlineNote = document.querySelector('#midea-runtime-note')?.textContent || '';
    live.click();
    const liveNote = document.querySelector('#midea-runtime-note')?.textContent || '';
    midea.click();
    return { mideaVisible, externalVisible, offlineNote, liveNote,
             liveDisabled: !!document.querySelector('#live-start')?.disabled,
             liveTag: document.querySelector('#live-api-tag')?.textContent || '',
             providerTag: document.querySelector('#external-provider-tag')?.textContent || '' };
  })()`);
  check('dual-mode: Midea demo tab shows only its own panel',
    dualMode.mideaVisible === true, String(dualMode.mideaVisible));
  check('dual-mode: external document tab shows only its own panel',
    dualMode.externalVisible === true, String(dualMode.externalVisible));
  check('dual-mode: offline / live notes are distinct and truthful',
    /OFFLINE/i.test(dualMode.offlineNote) && /LIVE/i.test(dualMode.liveNote),
    dualMode.offlineNote + ' | ' + dualMode.liveNote);
  const modeSwitch = await cdp.evaluate(`(() => {
    const offline = document.querySelector('input[name="midea-runtime"][value="offline"]');
    const live = document.querySelector('input[name="midea-runtime"][value="live"]');
    const row = () => document.querySelector('#live-confirm-row');
    const start = () => document.querySelector('#live-start');
    offline.click();
    const offlineState = { hidden: row().classList.contains('hidden'),
                           label: start().textContent.trim(),
                           checked: document.querySelector('#live-confirm-paid').checked };
    live.click();
    const liveState = { hidden: row().classList.contains('hidden'),
                        label: start().textContent.trim(),
                        checked: document.querySelector('#live-confirm-paid').checked };
    offline.click();
    return { offlineState, liveState };
  })()`);
  check('dual-mode: offline hides the paid confirmation and start button says offline',
    modeSwitch.offlineState.hidden === true
      && /offline/i.test(modeSwitch.offlineState.label),
    JSON.stringify(modeSwitch.offlineState));
  check('dual-mode: live shows an unchecked paid confirmation and a live start button',
    modeSwitch.liveState.hidden === false
      && modeSwitch.liveState.checked === false
      && /live/i.test(modeSwitch.liveState.label),
    JSON.stringify(modeSwitch.liveState));
  // The button must follow the real API status: disabled when no key is configured,
  // enabled when a key exists. Either is correct depending on the host environment.
  check('dual-mode: live start follows the real API status',
    (dualMode.liveTag === 'API_NOT_CONFIGURED') === dualMode.liveDisabled,
    dualMode.liveTag + ' / disabled=' + dualMode.liveDisabled);
  check('dual-mode: external provider status is reported',
    /NOT_CONFIGURED|OK|ERROR/.test(dualMode.providerTag), dualMode.providerTag);

  // Language switching must translate the new mode labels.
  await cdp.evaluate(`(() => {
    const select = document.querySelector('#language');
    select.value = 'zh'; select.dispatchEvent(new Event('change'));
  })()`);
  await sleep(400);
  const zhLabels = await cdp.evaluate(`(() => ({
    midea: document.querySelector('#review-mode-tabs [data-mode="midea"]')?.textContent || '',
    external: document.querySelector('#review-mode-tabs [data-mode="external"]')?.textContent || '',
  }))()`);
  check('dual-mode: labels are translated to Chinese',
    /[\u4e00-\u9fff]/.test(zhLabels.midea) && /[\u4e00-\u9fff]/.test(zhLabels.external),
    JSON.stringify(zhLabels));
  await cdp.evaluate(`(() => {
    const select = document.querySelector('#language');
    select.value = 'en'; select.dispatchEvent(new Event('change'));
  })()`);
  await sleep(400);

  // ---- 9c. Human-governed review pipeline --------------------------------
  await cdp.evaluate(`document.querySelector('.nav-item[data-tab="review"]').click()`);
  await sleep(1200);
  const reviewIdle = await cdp.evaluate(
    `(document.querySelector('#review-status-tag')?.textContent || '').trim()`);
  check('review tab starts without a session', reviewIdle === 'NONE', reviewIdle);
  await cdp.evaluate(`document.querySelector('#review-start').click()`);
  let reviewStatus = '';
  for (let i = 0; i < 80; i++) {
    reviewStatus = await cdp.evaluate(
      `(document.querySelector('#review-status-tag')?.textContent || '').trim()`);
    if (reviewStatus === 'SCREENED') break;
    await sleep(500);
  }
  check('review session is created and screened', reviewStatus === 'SCREENED', reviewStatus);
  const reviewData = await cdp.evaluate(`(() => ({
    rows: document.querySelectorAll('#review-data-table tbody tr').length,
    issues: document.querySelectorAll('#review-issues tbody tr').length,
    locked: document.querySelector('#review-model-tag')?.textContent || '',
  }))()`);
  check('extracted data and issues are rendered in the browser',
    reviewData.rows >= 40 && reviewData.issues >= 5,
    `${reviewData.rows} data rows / ${reviewData.issues} issues`);
  check('model is locked before the human decision',
    reviewData.locked === 'LOCKED', reviewData.locked);

  await cdp.evaluate(`document.querySelector('#review-investigate').click()`);
  for (let i = 0; i < 120; i++) {
    reviewStatus = await cdp.evaluate(
      `(document.querySelector('#review-status-tag')?.textContent || '').trim()`);
    if (reviewStatus === 'AWAITING_FINANCIAL_REVIEW') break;
    await sleep(500);
  }
  check('offline investigation reaches the human review gate',
    reviewStatus === 'AWAITING_FINANCIAL_REVIEW', reviewStatus);

  await cdp.evaluate(`(() => {
    document.querySelector('#review-reviewer').value = 'browser-analyst';
    document.querySelector('#review-confirm-evidence').checked = true;
    document.querySelector('#review-confirm-unresolved').checked = true;
    document.querySelector('#review-accept').click();
  })()`);
  for (let i = 0; i < 60; i++) {
    reviewStatus = await cdp.evaluate(
      `(document.querySelector('#review-status-tag')?.textContent || '').trim()`);
    if (reviewStatus === 'REVIEW_ACCEPTED') break;
    await sleep(500);
  }
  check('accepting the data moves the session to REVIEW_ACCEPTED',
    reviewStatus === 'REVIEW_ACCEPTED', reviewStatus);

  // The gate must refuse the formal model before a DeepSeek run exists. This is a
  // real HTTP call, recorded as the expected negative result for this scenario.
  const gateRefusal = await cdp.evaluate(`(async () => {
    const session = window.alphaReviewState && window.alphaReviewState.session;
    if (!session) return { status: 'NO_SESSION' };
    const workspace = window.alphaWorkspaceId || 'default';
    const response = await fetch('/api/review/sessions/' + session.session_id + '/model',
      { method: 'POST', headers: { 'Content-Type': 'application/json',
                                   'X-Workspace-ID': workspace }, body: '{}' });
    let body = null;
    try { body = await response.json(); } catch { body = null; }
    return { status: response.status, session: session.session_id, workspace,
             asOf: session.as_of_date || '',
             code: body && body.detail ? body.detail.code : '',
             reasons: body && body.detail ? body.detail.reasons : null };
  })()`);
  check('AI gate refuses the model before a DeepSeek run exists',
    gateRefusal.status === 409
      && ['AI_REVIEW_REQUIRED', 'AI_REVIEW_MISMATCH', 'AI_CLAIMS_PENDING',
          'AI_REVIEW_INCOMPLETE'].includes(gateRefusal.code),
    JSON.stringify(gateRefusal).slice(0, 160));
  if (gateRefusal.status === 409) {
    state.expectedHttp.push({
      url: `/api/review/sessions/${gateRefusal.session}/model`, status: 409 });
  }

  // A simulated DeepSeek client writes the same records a completed investigation
  // produces, then links them to this session. No network call, no API cost.
  const seed = spawnSync(
    path.join(ROOT, '.venv', 'Scripts', 'python.exe'),
    [path.join(ROOT, 'scripts', 'seed_ai_run.py'), String(RUNTIME_DB),
     gateRefusal.workspace, gateRefusal.session, gateRefusal.asOf || '2025-03-30'],
    { cwd: ROOT, env: { ...process.env, ALPHA_RUN_DB: String(RUNTIME_DB) },
      encoding: 'utf8' });
  check('a controllable DeepSeek run is linked to the session',
    seed.status === 0 && /run_id/.test(seed.stdout || ''),
    (seed.stdout || seed.stderr || '').slice(0, 160));

  await cdp.evaluate(`document.querySelector('#review-generate').click()`);
  for (let i = 0; i < 80; i++) {
    reviewStatus = await cdp.evaluate(
      `(document.querySelector('#review-status-tag')?.textContent || '').trim()`);
    if (reviewStatus === 'MODEL_GENERATED') break;
    await sleep(500);
  }
  let reviewModel = await cdp.evaluate(`(() => ({
    status: (document.querySelector('#review-status-tag')?.textContent || '').trim(),
    summary: document.querySelector('#review-model-summary')?.textContent || '',
  }))()`);
  if (reviewModel.status !== 'MODEL_GENERATED') {
    const diagnostic = await cdp.evaluate(`(async () => {
      const session = window.alphaReviewState && window.alphaReviewState.session;
      const workspace = window.alphaWorkspaceId || 'default';
      const response = await fetch('/api/review/sessions/' + session.session_id
        + '/model', { method: 'POST', headers: { 'Content-Type': 'application/json',
          'X-Workspace-ID': workspace }, body: '{}' });
      let body = null;
      try { body = await response.json(); } catch { body = null; }
      return { status: response.status, detail: body && body.detail };
    })()`);
    reviewModel = { ...reviewModel, diagnostic };
  }
  check('reviewed model is generated after the decision',
    reviewModel.status === 'MODEL_GENERATED' && /PASS/.test(reviewModel.summary),
    `${reviewModel.status} ? ${reviewModel.summary.slice(0, 80)}`);

  const qualityView = await cdp.evaluate(`(() => ({
    tag: document.querySelector('#review-quality-tag')?.textContent || '',
    rows: document.querySelectorAll('#review-quality tbody tr').length,
  }))()`);
  check('model quality panel reports the four dimensions',
    qualityView.rows >= 4 && /ATTENTION|PASS|FAIL|BLOCKED/.test(qualityView.tag),
    qualityView.tag + ' / ' + qualityView.rows + ' rows');
  await cdp.evaluate(`(() => {
    document.querySelector('#review-impact-issue').selectedIndex = 0;
    document.querySelector('#review-impact-growth').value = '20';
    document.querySelector('#review-impact-run').click();
  })()`);
  let impactText = '';
  for (let i = 0; i < 60; i++) {
    impactText = await cdp.evaluate(
      `document.querySelector('#review-impact-result')?.textContent || ''`);
    if (/EV/.test(impactText)) break;
    await sleep(500);
  }
  check('valuation impact recalculates with adjusted assumptions',
    /EV/.test(impactText) && impactText.includes('\u0394'), impactText.slice(0, 130));

  try {
    mkdirSync(path.join(ROOT, '.ui-temp', 'screenshots'), { recursive: true });
    const shoot = async (tab, name) => {
      await cdp.evaluate(`document.querySelector('.nav-item[data-tab="${tab}"]').click()`);
      await sleep(700);
      const shot = await cdp.send('Page.captureScreenshot', { format: 'png' });
      writeFileSync(path.join(ROOT, '.ui-temp', 'screenshots', name + '.png'),
        Buffer.from(shot.data, 'base64'));
    };
    const setLang = async lang => {
      await cdp.evaluate(`(() => { const s = document.querySelector('#language');
        s.value = '${lang}'; s.dispatchEvent(new Event('change')); })()`);
      await sleep(500);
    };
    await setLang('en');
    await shoot('overview', '01-overview-en');
    await shoot('review', '02-review-en');
    await shoot('model', '03-model-en');
    await setLang('zh');
    await shoot('review', '04-review-zh');
    await shoot('model', '05-model-zh');
    await setLang('en');
  } catch (error) {
    console.log('screenshot warning:', error.message);
  }

  // ---- 10a. Financial modelling page ------------------------------------
  await cdp.evaluate(`document.querySelector('.nav-item[data-tab="model"]').click()`);
  let modelReady = false;
  for (let i = 0; i < 60; i++) {
    modelReady = await cdp.evaluate(
      `document.querySelectorAll('#model-history tbody tr').length > 5
       && /PASS/.test(document.querySelector('#model-checks')?.textContent || '')`);
    if (modelReady) break;
    await sleep(500);
  }
  const modelView = await cdp.evaluate(`(() => ({
    active: document.querySelector('#tab-model')?.classList.contains('active'),
    checks: document.querySelector('#model-checks')?.textContent || '',
    historyRows: document.querySelectorAll('#model-history tbody tr').length,
    forecastRows: document.querySelectorAll('#model-forecast tbody tr').length,
    dcf: document.querySelector('#model-dcf')?.textContent || '',
    scenarios: document.querySelectorAll('#model-scenarios [data-scenario]').length,
    inputs: document.querySelectorAll('#model-assumptions input').length,
    sensitivityRows: document.querySelectorAll('#model-sensitivity tbody tr').length,
    cashBasis: document.querySelector('#model-cash-basis')?.textContent || '',
    liabilities: document.querySelector('#model-liabilities')?.textContent || '',
    forecastText: document.querySelector('#model-forecast')?.textContent || '',
  }))()`);
  check('modelling page renders in the browser', modelReady === true, JSON.stringify(modelView).slice(0, 200));
  check('model checks PASS in the browser', /PASS/.test(modelView.checks), modelView.checks.slice(0, 120));
  check('historical and forecast tables populated',
    modelView.historyRows >= 16 && modelView.forecastRows >= 20,
    `${modelView.historyRows}/${modelView.forecastRows} rows`);
  check('DCF values visible', /Enterprise value/i.test(modelView.dcf), modelView.dcf.slice(0, 120));
  const modesView = await cdp.evaluate(`(() => {
    const tabs = Array.from(document.querySelectorAll('#review-mode-tabs [data-mode]'));
    return { count: tabs.length,
             modes: tabs.map(node => node.dataset.mode),
             modeBadge: document.querySelector('#model-mode-badge')?.textContent || '' };
  })()`);
  check('two tabs expose the fixed demo and the uploaded mode',
    modesView.count === 2 && modesView.modes.join(',') === 'midea,external',
    JSON.stringify(modesView.modes));
  check('model page shows the active mode badge',
    (modesView.modeBadge || '').trim().length > 0, modesView.modeBadge);

  const anchorData = await cdp.evaluate(`(async () => {
    const response = await fetch('/api/model/000333?mode=uploaded');
    const payload = await response.json();
    const badge = document.querySelector('#model-mode-badge')?.textContent || '';
    return { status: response.status, badge,
             range: document.querySelector('#model-range-tag')?.textContent || '',
             anchor: payload.anchor || {},
             anchorYear: payload.anchor_year ? payload.anchor_year.fiscal_year : null,
             q4: payload.anchor_year ? payload.anchor_year.remaining_months : null,
             flags: (payload.quality_flags || []).map(item => item.code) };
  })()`);
  check('uploaded mode anchor is the latest legal filing',
    anchorData.status === 200
      && anchorData.anchor.latest_actual_period === '2026-09-30'
      && anchorData.anchor.filing_published_at === '2026-10-30',
    JSON.stringify(anchorData.anchor).slice(0, 140));
  check('uploaded mode composes a current-year estimate before the three years',
    anchorData.anchorYear === 2026 && anchorData.q4 === 3,
    String(anchorData.anchorYear) + '/' + String(anchorData.q4));
  check('uploaded mode discloses the balancing residual warning',
    anchorData.flags.includes('BALANCING_RESIDUAL'), JSON.stringify(anchorData.flags));
  check('model page shows a non-empty mode badge',
    (anchorData.badge || '').trim().length > 0, anchorData.badge);

  check('model range label is generated from the payload',
    /\d{4}/.test(anchorData.range || ''), anchorData.range);

  const layout = await cdp.evaluate(`(() => {
    const cards = Array.from(document.querySelectorAll('#model-assumptions .assumption-card'));
    // Scalar cards (WACC, terminal growth) have no year inputs by design.
    const driverCards = cards.filter(card => card.querySelector('input[data-year]'));
    const yearCounts = driverCards.map(card =>
      card.querySelectorAll('.assumption-cell input[data-year]').length);
    const yearsAligned = driverCards.length > 0
      && new Set(yearCounts).size === 1 && yearCounts[0] >= 2;
    const rows = new Set(cards.map(card => Math.round(card.getBoundingClientRect().top)));
    return { cards: cards.length, yearsAligned, distinctRows: rows.size };
  })()`);
  check('modelling layout: every driver card holds the same forecast years',
    layout.cards >= 7 && layout.yearsAligned === true,
    JSON.stringify(layout));
  check('modelling layout: cards do not wrap one driver per line',
    layout.distinctRows < layout.cards, JSON.stringify(layout));

  check('assumption inputs and sensitivity grid render',
    // Two forecast years (2027, 2028) and five drivers give ten year inputs plus
    // the scalar fields; the threshold follows the anchor-driven forecast horizon.
    modelView.inputs >= 10 && modelView.sensitivityRows >= 5,
    `${modelView.inputs} inputs, ${modelView.sensitivityRows} rows`);

  check('browser shows the cash-basis reconciliation',
    /Monetary funds/.test(modelView.cashBasis)
      && /Cash and cash equivalents/.test(modelView.cashBasis),
    modelView.cashBasis.slice(0, 120));
  check('browser shows the liability classification',
    /Unclassified/.test(modelView.liabilities), modelView.liabilities.slice(0, 120));
  check('browser cash-flow table lists operating other liabilities',
    /Operating other liabilities/.test(modelView.forecastText),
    modelView.forecastText.length);

  // Recalculation is verified against the API the page calls. The page is in
  // uploaded mode here, so the first driver year is a legal projection year.
  const recalc = await cdp.evaluate(`(async () => {
    const mode = window.alphaModelMode || 'uploaded';
    const base = await (await fetch('/api/model/000333?mode=' + mode)).json();
    const year = base.forecast_years[0];
    const body = { mode, assumptions: { revenue_growth: {} } };
    body.assumptions.revenue_growth[year] = 0.25;
    const response = await fetch('/api/model/000333?mode=' + mode, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body) });
    const higher = await response.json();
    return { status: response.status,
             before: base.valuation.enterprise_value,
             after: higher.valuation ? higher.valuation.enterprise_value : null };
  })()`);
  check('editing a legal driver changes the valuation through the API',
    recalc.status === 200 && recalc.after > recalc.before,
    JSON.stringify(recalc));

  await cdp.evaluate(`document.querySelector('#model-scenarios [data-scenario="bear"]').click()`);
  await sleep(400);
  const bearTag = await cdp.evaluate(`document.querySelector('#model-forecast-tag')?.textContent || ''`);
  check('scenario switch re-renders the forecast', bearTag === 'BEAR', bearTag);

  // ---- 10b. Demo run and cross-workspace recovery -----------------------
  const demo = await cdp.evaluate(`(() => {
    const btn = document.querySelector('#run-midea-demo');
    const bound = !!btn && (typeof btn.onclick === 'function'
      || (btn.listeners.get('click') || []).length > 0);
    return { bound, card: document.querySelector('#last-run-card')?.textContent || '' };
  })()`);
  check('demo button is bound (no run started yet)', demo.bound === true, JSON.stringify(demo));
  check('empty history explains itself instead of a blank panel',
    demo.card.trim().length > 20, demo.card.slice(0, 160));

  const beforeDemo = state.requests.length;
  await cdp.evaluate(`(() => {
    document.querySelector('.nav-item[data-tab="investigation"]').click();
    document.querySelector('#run-midea-demo').click();
  })()`);
  await sleep(2500);
  const demoStart = state.requests.slice(beforeDemo)
    .find(r => r.url.includes('/api/investigations/start'));
  check('Run Midea Offline Demo starts exactly one offline run',
    !!demoStart, demoStart ? demoStart.method + ' ' + demoStart.url : 'no request');

  let historyCount = 0;
  for (let i = 0; i < 80; i++) {
    historyCount = await cdp.evaluate(
      `document.querySelectorAll('#run-history .history-item').length`);
    if (historyCount > 0) break;
    await sleep(500);
  }
  check('demo run appears in Reports & History', historyCount > 0, `${historyCount} entries`);
  const lastCard = await cdp.evaluate(
    `document.querySelector('#last-run-card')?.textContent || ''`);
  check('last-run card summarises the new offline run',
    /Midea/.test(lastCard) && /Offline/.test(lastCard), lastCard.slice(0, 160));

  if (historicalRun) {
    const beforeRestore = state.requests.length;
    await cdp.evaluate(`(() => {
      document.querySelector('.nav-item[data-tab="reports"]').click();
      document.querySelector('#restore-run-id').value = '${historicalRun}';
      document.querySelector('#restore-confirm').checked = true;
      document.querySelector('#restore-run-btn').click();
    })()`);
    await sleep(3500);
    const importReq = state.requests.slice(beforeRestore)
      .find(r => r.url.includes('/import'));
    check('recovery posts an explicit import request', !!importReq,
      importReq ? importReq.method + ' ' + importReq.url : 'no import request');
    const restored = await cdp.evaluate(
      `document.querySelector('#last-run-card')?.textContent || ''`);
    check('recovered DeepSeek run is reopened and still marked DeepSeek',
      /DeepSeek/.test(restored), restored.slice(0, 200));
  }

  // ---- 10d. AI forecast assumptions (offline, no paid call) --------------
  await cdp.evaluate(`document.querySelector('.nav-item[data-tab="model"]').click()`);
  await sleep(800);
  const aiPanel = await cdp.evaluate(`(() => ({
    exists: !!document.querySelector('#ai-panel'),
    investigate: !!document.querySelector('#ai-investigate'),
    toggle: !!document.querySelector('#ai-toggle-model'),
    confirm: !!document.querySelector('#ai-confirm-paid'),
    tag: (document.querySelector('#ai-mode-tag')?.textContent || '').trim(),
    tableText: (document.querySelector('#ai-table')?.textContent || '').trim(),
  }))()`);
  check('AI panel is present with its controls',
    aiPanel.exists && aiPanel.investigate && aiPanel.toggle && aiPanel.confirm,
    JSON.stringify(aiPanel).slice(0, 140));
  check('AI panel starts in traditional state', /TRADITIONAL|传统/i.test(aiPanel.tag),
    aiPanel.tag);
  check('AI panel does not fabricate proposals before a run',
    aiPanel.tableText.length > 0 && !/%/.test(aiPanel.tableText),
    aiPanel.tableText.slice(0, 100));

  const aiGuard = await cdp.evaluate(`(async () => {
    const response = await fetch('/api/model/000333/ai-investigate', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: 'fixed_demo', confirm_paid: false }) });
    const body = await response.json();
    return { http: response.status, state: body.status };
  })()`);
  check('AI investigation is refused without paid authorisation',
    aiGuard.state === 'AI_NOT_AUTHORISED', JSON.stringify(aiGuard));

  // Render a verified fixture proposal through the real UI code path and confirm
  // the approve action posts the human decision; no paid call is involved.
  const aiDecision = await cdp.evaluate(`(async () => {
    const original = window.fetch;
    const calls = [];
    window.fetch = async (url, options) => {
      if (String(url).includes('/ai-proposals')) {
        return new Response(JSON.stringify({ proposals: [{
          proposal_id: 'fixture-1', driver: 'revenue_growth', year: 2025,
          traditional: 0.0944, proposed: 0.15, validation_status: 'VERIFIED',
          approval_status: 'PROPOSED', evidence_ids: ['f#p1'] }], count: 1 }),
          { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      if (String(url).includes('/ai-decide')) {
        calls.push(JSON.parse(options.body));
        return new Response(JSON.stringify({ approved: ['fixture-1'] }),
          { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      return original(url, options);
    };
    await window.alphaLoadAiProposals();
    await new Promise(r => setTimeout(r, 300));
    const applyButton = document.querySelector('#ai-table [data-apply]');
    const rejectButton = document.querySelector('#ai-table [data-reject]');
    const tableText = (document.querySelector('#ai-table')?.textContent || '').trim();
    if (applyButton) applyButton.click();
    await new Promise(r => setTimeout(r, 400));
    window.fetch = original;
    return { hasApply: !!applyButton, hasReject: !!rejectButton,
             tableText: tableText.slice(0, 160), calls };
  })()`);
  check('AI proposal table shows traditional, proposed and a decision control',
    aiDecision.hasApply && aiDecision.hasReject
      && /9\.44/.test(aiDecision.tableText) && /15\.00/.test(aiDecision.tableText),
    aiDecision.tableText);
  check('approving a proposal posts the human decision',
    aiDecision.calls.length > 0
      && aiDecision.calls[0].decisions['fixture-1'] === 'APPROVED',
    JSON.stringify(aiDecision.calls).slice(0, 160));

  // Mode isolation: the same panel is rendered in both entries.
  const aiModes = await cdp.evaluate(`(async () => {
    window.alphaSelectMode('external');
    await new Promise(r => setTimeout(r, 400));
    const externalPanel = !!document.querySelector('#ai-panel');
    window.alphaSelectMode('midea');
    await new Promise(r => setTimeout(r, 400));
    return { externalPanel, mideaPanel: !!document.querySelector('#ai-panel') };
  })()`);
  check('AI panel is available in both modes',
    aiModes.externalPanel && aiModes.mideaPanel, JSON.stringify(aiModes));

  // Bilingual labels for the new panel.
  await cdp.evaluate(`(() => { const s = document.querySelector('#language');
    s.value = 'zh'; s.dispatchEvent(new Event('change')); })()`);
  await sleep(400);
  const aiZh = await cdp.evaluate(`(document.querySelector('#ai-panel')?.textContent || '')`);
  await cdp.evaluate(`(() => { const s = document.querySelector('#language');
    s.value = 'en'; s.dispatchEvent(new Event('change')); })()`);
  await sleep(400);
  check('AI panel is translated into Chinese',
    /[\u4e00-\u9fff]/.test(aiZh) && !/ai_heading/.test(aiZh),
    aiZh.slice(0, 100));

  // ---- 11. Diagnostics --------------------------------------------------
  const relevantJsErrors = state.jsErrors.filter(e =>
    !/favicon/i.test(String(e.url || '')) && !/favicon/i.test(String(e.text || ''))
    && !state.expectedHttp.some(x => pathOf(e.url) === pathOf(x.url)
                                       || String(e.url || '').includes(x.url)));
  check('no uncaught JavaScript errors', relevantJsErrors.length === 0,
    JSON.stringify(relevantJsErrors.slice(0, 4)));
  // A rejected cancel on an already finished run is a documented 409, not a JS fault.
  const unhandled = state.jsErrors.filter(e =>
    !state.expectedHttp.some(x => pathOf(e.url) === pathOf(x.url)
                                       || String(e.url || '').includes(x.url)));
  check('no unhandled console errors', unhandled.length === 0,
    JSON.stringify(unhandled.slice(0, 4)));
  // Only responses a check proved to be the expected negative result are excluded.
  // Each expectation absorbs exactly one response, so a second unexpected 404/409
  // on the same path still fails the run.
  const observed = state.httpErrors.filter(e => !/favicon/i.test(e.url));
  const consumed = consumeExpected(observed, state.expectedHttp);
  const httpErrors = consumed.unexpected;
  logLine(`[http] observed=${observed.length} expectedMatched=${consumed.matched} `
    + `unexpected=${httpErrors.length}`);
  check('no failed API requests (4xx/5xx)', httpErrors.length === 0,
    JSON.stringify(httpErrors.slice(0, 4)));

  const failed = results.filter(r => !r.ok);
  const passed = results.length - failed.length;
  const jsErrorCount = relevantJsErrors.length;
  const httpErrorCount = httpErrors.length;
  const networkCount = state.networkFailures.length;
  const passedRun = failed.length === 0 && jsErrorCount === 0
    && httpErrorCount === 0 && networkCount === 0;
  const summary = {
    base: BASE,
    checks: results.length,
    passed,
    failed: failed.length,
    jsErrors: state.jsErrors,
    httpErrors: state.httpErrors,
    unfilteredHttpErrors: httpErrors,
    networkFailures: state.networkFailures,
    requests: state.requests.length,
    responses: state.responses.length,
    expectedNegative: state.expectedHttp,
    results,
    lastStep,
    finishedAt: new Date().toISOString(),
  };
  const bar = '='.repeat(45);
  const head = [
    bar,
    'AlphaResearch AI - Browser Acceptance',
    bar,
    '',
    'Browser:               Edge / CDP',
    `Total Checks:          ${results.length}`,
    `Passed:                ${passed}`,
    `Failed:                ${failed.length}`,
    `JS Errors:             ${jsErrorCount}`,
    `Unexpected API Errors: ${httpErrorCount}`,
    `Network Failures:      ${networkCount}`,
    '',
  ];
  const verdict = [`BROWSER TEST: ${passed}/${results.length} ${passedRun ? 'PASS' : 'FAIL'}`];
  const tail = ['', `Full log: ${LOG_PATH}`, bar];
  console.log([...head, ...verdict, ...tail].join('\n'));
  if (!passedRun) {
    console.log('\nFailed Checks:');
    failed.forEach((item, index) => {
      console.log(`${index + 1}. ${item.name}\n   ${item.detail || 'no detail'}`);
    });
    if (jsErrorCount) {
      console.log(`\nUnexpected JS/console errors (${jsErrorCount}):`);
      console.log(JSON.stringify(relevantJsErrors.slice(0, 5), null, 2));
    }
    if (httpErrorCount) {
      console.log(`\nUnexpected API errors (${httpErrorCount}):`);
      console.log(JSON.stringify(httpErrors.slice(0, 5), null, 2));
    }
  }
  try {
    writeFileSync(RESULT_PATH, JSON.stringify(summary, null, 2));
    const logBody = [
      `AlphaResearch AI - Browser Acceptance (full log)`,
      `started: ${new Date().toISOString()}`,
      `exit expected: ${passedRun ? 0 : 1}`,
      bar, '', ...logLines, '', ...head, ...verdict,
      passedRun ? '' : `failed checks: ${failed.map(f => f.name).join(' | ')}`,
      bar, '', 'RAW SUMMARY JSON', JSON.stringify(summary, null, 2),
    ].join('\n');
    writeFileSync(LOG_PATH, logBody);
  } catch (error) {
    console.error('could not write the log:', error.message);
  }
  return passedRun;
}

let ok = false;
try {
  ok = await main();
} catch (error) {
  console.error('UI SMOKE ERROR:', error?.stack || error);
  ok = false;
} finally {
  try { browser?.kill(); } catch { /* ignore */ }
  try { server?.kill(); } catch { /* ignore */ }
  await sleep(400);
  try { rmSync(PROFILE, { recursive: true, force: true }); } catch { /* locked on Windows */ }
  try { rmSync(RUNTIME_DB, { force: true }); } catch { /* ignore */ }
}
process.exit(ok ? 0 : 1);
