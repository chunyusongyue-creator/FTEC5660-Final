/**
 * Offline front-end runtime check.
 *
 * Executes the real `i18n.js`, `i18n-memory.js`, `app.js` and `memory.js` inside a
 * minimal DOM implemented here, then drives the page the way a user would:
 * DOMContentLoaded, dashboard load, sidebar navigation, language switch and the
 * Knowledge Base sub-pages.
 *
 * It is intentionally NOT a string search: if `app.js` throws (for example the
 * "Cannot access 'fmt' before initialization" TDZ error), this script fails with
 * the real stack. It needs Node only - no browser, no network, no npm packages.
 *
 * Usage:
 *   node scripts/frontend_runtime_check.mjs
 *   node scripts/frontend_runtime_check.mjs --app <path-to-app.js>   (regression demo)
 */
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';
import process from 'node:process';
import vm from 'node:vm';

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname)
  .replace(/^\/([A-Za-z]:)/, '$1'), '..');
const args = process.argv.slice(2);
const appOverride = args.includes('--app') ? args[args.indexOf('--app') + 1] : null;
// A test may pass an absolute path (pytest tmp dir); use it verbatim in that case.
const APP_FILE = appOverride
  ? (path.isAbsolute(appOverride) ? appOverride : path.join(ROOT, appOverride))
  : path.join(ROOT, 'web', 'static', 'app.js');

const results = [];
const check = (name, ok, detail = '') => {
  results.push({ name, ok: !!ok, detail: String(detail).slice(0, 500) });
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${detail ? '  — ' + String(detail).slice(0, 220) : ''}`);
};

// --------------------------------------------------------------------------- //
// Minimal HTML parser (enough for web/templates/index.html)
// --------------------------------------------------------------------------- //
const VOID_TAGS = new Set(['area', 'base', 'br', 'col', 'embed', 'hr', 'img',
  'input', 'link', 'meta', 'param', 'source', 'track', 'wbr']);
const RAW_TEXT_TAGS = new Set(['script', 'style']);

const ATTR_RE = /([:@\w-]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'>]+)))?/g;

function parseAttributes(text) {
  const attrs = {};
  let match;
  ATTR_RE.lastIndex = 0;
  while ((match = ATTR_RE.exec(text))) {
    attrs[match[1].toLowerCase()] = match[2] ?? match[3] ?? match[4] ?? '';
  }
  return attrs;
}

function parseHTML(html) {
  const root = { tagName: '#document', children: [], parent: null };
  const stack = [root];
  let i = 0;
  while (i < html.length) {
    const lt = html.indexOf('<', i);
    if (lt === -1) break;
    if (lt > i) {
      const text = html.slice(i, lt);
      if (text.trim()) stack[stack.length - 1].children.push({ text, parent: stack[stack.length - 1] });
    }
    if (html.startsWith('<!--', lt)) { i = html.indexOf('-->', lt) + 3; continue; }
    if (html.startsWith('<!', lt)) { i = html.indexOf('>', lt) + 1; continue; }
    const close = html.indexOf('>', lt);
    if (close === -1) break;
    const raw = html.slice(lt + 1, close);
    const closing = raw.startsWith('/');
    const selfClosing = raw.endsWith('/');
    const body = closing ? raw.slice(1) : raw;
    const nameMatch = body.match(/^([a-zA-Z][a-zA-Z0-9-]*)/);
    if (!nameMatch) { i = close + 1; continue; }
    const tag = nameMatch[1].toLowerCase();
    if (closing) {
      for (let k = stack.length - 1; k > 0; k--) {
        if (stack[k].tagName === tag) { stack.length = k; break; }
      }
      i = close + 1;
      continue;
    }
    const node = {
      tagName: tag,
      attrs: parseAttributes(body.slice(nameMatch[1].length)),
      children: [],
      parent: stack[stack.length - 1],
    };
    stack[stack.length - 1].children.push(node);
    i = close + 1;
    if (RAW_TEXT_TAGS.has(tag)) {
      const endTag = html.toLowerCase().indexOf(`</${tag}>`, i);
      const stop = endTag === -1 ? html.length : endTag;
      node.rawText = html.slice(i, stop);
      i = endTag === -1 ? html.length : html.indexOf('>', endTag) + 1;
      continue;
    }
    if (!selfClosing && !VOID_TAGS.has(tag)) stack.push(node);
  }
  return root;
}

// --------------------------------------------------------------------------- //
// Minimal DOM
// --------------------------------------------------------------------------- //
function walk(node, visit) {
  for (const child of node.children || []) {
    if (child.text !== undefined) continue;
    visit(child);
    walk(child, visit);
  }
}

function matchCompound(el, compound) {
  if (el.tagName === undefined || el.text !== undefined) return false;
  const tokens = compound.match(/([#.]?[\w-]+|\[[^\]]+\])/g) || [];
  for (const token of tokens) {
    if (token.startsWith('#')) {
      if (el.attrs.id !== token.slice(1)) return false;
    } else if (token.startsWith('.')) {
      if (!el.classList.contains(token.slice(1))) return false;
    } else if (token.startsWith('[')) {
      const inner = token.slice(1, -1);
      const eq = inner.indexOf('=');
      if (eq === -1) {
        if (!(inner.toLowerCase() in el.attrs)) return false;
      } else {
        const name = inner.slice(0, eq).toLowerCase();
        const value = inner.slice(eq + 1).replace(/^["']|["']$/g, '');
        if (el.attrs[name] !== value) return false;
      }
    } else if (el.tagName !== token.toLowerCase()) return false;
  }
  return tokens.length > 0;
}

function matchesComplex(el, parts) {
  if (!matchCompound(el, parts[parts.length - 1])) return false;
  let idx = parts.length - 2;
  let node = el.parentElement;
  while (idx >= 0 && node) {
    if (matchCompound(node, parts[idx])) idx -= 1;
    node = node.parentElement;
  }
  return idx < 0;
}

function querySelectorAll(root, selector) {
  const groups = String(selector).split(',').map(s => s.trim()).filter(Boolean)
    .map(s => s.split(/\s+/));
  const out = [];
  walk(root, el => {
    if (groups.some(parts => matchesComplex(el, parts))) out.push(el);
  });
  return out;
}

class ClassList {
  constructor(el) { this.el = el; this.set = new Set(); }
  add(...names) { names.forEach(n => n && this.set.add(n)); this.sync(); }
  remove(...names) { names.forEach(n => this.set.delete(n)); this.sync(); }
  contains(name) { return this.set.has(name); }
  toggle(name, force) {
    const want = force === undefined ? !this.set.has(name) : !!force;
    want ? this.set.add(name) : this.set.delete(name);
    this.sync();
    return want;
  }
  sync() { this.el.attrs.class = [...this.set].join(' '); }
  toString() { return [...this.set].join(' '); }
}

class Element {
  constructor(tagName, attrs = {}) {
    this.tagName = tagName.toLowerCase();
    this.attrs = { ...attrs };
    this.children = [];
    this.parentElement = null;
    this.listeners = new Map();
    this.style = {};
    this._innerHTML = null;
    this._text = null;
    this.classList = new ClassList(this);
    for (const name of String(attrs.class || '').split(/\s+/).filter(Boolean)) {
      this.classList.set.add(name);
    }
    this.dataset = {};
    for (const [key, value] of Object.entries(attrs)) {
      if (key.startsWith('data-')) {
        this.dataset[key.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = value;
      }
    }
    this.value = attrs.value ?? '';
    this._value = attrs.value ?? '';
    this.disabled = 'disabled' in attrs;
    this.checked = 'checked' in attrs;
    this.files = [];
  }
  get id() { return this.attrs.id || ''; }
  get value() {
    if (this.tagName === 'select') {
      const options = this.options;
      const selected = options.find(o => 'selected' in o.attrs) || options[0];
      return selected ? (selected.attrs.value ?? selected.textContent.trim()) : '';
    }
    return this._value;
  }
  set value(next) {
    this._value = String(next);
    if (this.tagName === 'select') {
      // Mirror a real <select>: selecting a value updates the chosen option.
      const options = this.options;
      let matched = options.find(o => (o.attrs.value ?? o.textContent.trim()) === this._value);
      for (const option of options) delete option.attrs.selected;
      if (!matched && options.length) matched = options[0];
      if (matched) matched.attrs.selected = '';
    }
  }
  get className() { return this.attrs.class || ''; }
  set className(v) { this.attrs.class = v; this.classList.set = new Set(String(v).split(/\s+/).filter(Boolean)); }
  get type() { return this.attrs.type || ''; }
  get options() { return this.children.filter(c => c.tagName === 'option'); }
  set innerHTML(html) {
    this._innerHTML = String(html);
    this.children = [];
    this._text = null;
  }
  get innerHTML() {
    if (this._innerHTML !== null) return this._innerHTML;
    return this.children.map(c => c.text !== undefined ? c.text : `<${c.tagName}></${c.tagName}>`).join('');
  }
  get textContent() {
    if (this._text !== null) return this._text;
    if (this.children.length === 0) {
      if (this._innerHTML !== null) return String(this._innerHTML).replace(/<[^>]*>/g, '');
      return this.attrs['aria-label'] || '';
    }
    return this.children.map(c => c.text !== undefined ? c.text : c.textContent).join('');
  }
  set textContent(value) { this._text = String(value); this.children = []; this._innerHTML = null; }
  get parentNode() { return this.parentElement; }
  append(...nodes) {
    for (const node of nodes) {
      const child = typeof node === 'string' ? { text: node, parent: this } : node;
      if (child.parentElement !== undefined) child.parentElement = this;
      this.children.push(child);
    }
    this._innerHTML = null;
  }
  appendChild(node) { this.append(node); return node; }
  remove() {
    const parent = this.parentElement;
    if (!parent) return;
    parent.children = parent.children.filter(c => c !== this);
    this.parentElement = null;
  }
  insertAdjacentHTML(_position, html) { this.innerHTML = (this.innerHTML || '') + String(html); }
  addEventListener(type, handler) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(handler);
  }
  removeEventListener(type, handler) {
    const list = this.listeners.get(type) || [];
    this.listeners.set(type, list.filter(h => h !== handler));
  }
  dispatchEvent(event) {
    const type = event?.type || String(event);
    for (const handler of this.listeners.get(type) || []) {
      handler.call(this, { type, target: this, currentTarget: this, preventDefault() {}, stopPropagation() {} });
    }
    const inline = this[`on${type}`];
    if (typeof inline === 'function') {
      inline.call(this, { type, target: this, currentTarget: this, preventDefault() {}, stopPropagation() {} });
    }
    return true;
  }
  click() {
    if (this.disabled) return;
    this.dispatchEvent(new Event('click'));
  }
  focus() {}
  reset() {}
  scrollIntoView() {}
  querySelector(selector) { return querySelectorAll(this, selector)[0] || null; }
  querySelectorAll(selector) { return querySelectorAll(this, selector); }
  closest(selector) {
    let node = this;
    while (node) {
      if (node.tagName && matchesComplex(node, String(selector).split(/\s+/))) return node;
      node = node.parentElement;
    }
    return null;
  }
  setAttribute(name, value) { this.attrs[name] = String(value); }
  getAttribute(name) { return name in this.attrs ? this.attrs[name] : null; }
}

class Event {
  constructor(type, init = {}) { this.type = type; this.bubbles = !!init.bubbles; this.target = null; }
  preventDefault() {} stopPropagation() {}
}

function buildDocument(html) {
  const tree = parseHTML(html);
  const documentElement = tree.children.find(c => c.tagName === 'html');
  const body = documentElement?.children.find(c => c.tagName === 'body') || null;

  const hydrate = node => {
    const el = new Element(node.tagName, node.attrs);
    el.children = (node.children || []).map(child => {
      if (child.text !== undefined) return { text: child.text, parent: el };
      const built = hydrate(child);
      built.parentElement = el;
      return built;
    });
    return el;
  };

  const el = hydrate(documentElement);
  const findBody = () => {
    let found = null;
    walk(el, node => { if (!found && node.tagName === 'body') found = node; });
    return found;
  };
  const document = {
    documentElement: el,
    body: findBody() || body,
    lang: 'en',
    createElement: tag => new Element(tag),
    getElementById: id => querySelectorAll(el, `#${id}`)[0] || null,
    querySelector: selector => querySelectorAll(el, selector)[0] || null,
    querySelectorAll: selector => querySelectorAll(el, selector),
    addEventListener(type, handler) {
      if (!document._listeners.has(type)) document._listeners.set(type, []);
      document._listeners.get(type).push(handler);
    },
    dispatchEvent(event) {
      for (const handler of document._listeners.get(event.type) || []) handler(event);
    },
    _listeners: new Map(),
    readyState: 'loading',
  };
  document.documentElement.lang = 'en';
  return document;
}

// --------------------------------------------------------------------------- //
// Canned API responses (shapes copied from the FastAPI routes)
// --------------------------------------------------------------------------- //
const company = (code, name, revenue, margin, cash, receiv, invDays, alerts) => ({
  company: code, name, filing_date: '2026-03-31',
  ratios: { net_margin: margin, cash_to_revenue: cash, receivables_to_revenue: receiv, inventory_days: invDays },
  growth: { revenue: 0.12 }, values: { revenue }, alerts,
});
const DASHBOARD = {
  as_of_date: '2026-12-03', year: 2025,
  companies: [
    company('000333', '美的集团 Midea', 456451731000, 0.0975, 0.1169, 0.0886, 78.9, []),
    company('000651', '格力电器 Gree', 200000000000, 0.12, 0.10, 0.07, 60.0, []),
    company('002594', '比亚迪 BYD', 700000000000, 0.05, 0.08, 0.05, 45.0, []),
  ],
  notes: [],
};
let MODEL_FIXTURE = null;
let REVIEW_FIXTURE = null;
const API = {
  '/api/health': { status: 'ok', filings: 9, deepseek_configured: false },
  '/api/runs': { runs: [] },
  '/api/wiki': { entries: [] },
  '/api/companies': { companies: [] },
  '/api/memory/facts': { facts: [], reusable: [] },
  '/api/memory/procedures': { procedures: [] },
  '/api/memory/episodes': { episodes: [] },
  '/api/memory/health': { health: { facts_total: 0, facts: {} }, rag_health: { total: 0 }, layers: [] },
  '/api/memory/reuse-trace': { trace: [] },
  '/api/memory/rag': { hints: [], trust_level: 'UNVERIFIED' },
};

function makeFetch() {
  return async url => {
    const key = String(url).split('?')[0];
    const payload = key === '/api/dashboard' ? DASHBOARD
      : key === '/api/model/000333' ? (MODEL_FIXTURE ?? {})
      : (API[key] ?? {});
    return {
      ok: true, status: 200, url: String(url),
      text: async () => JSON.stringify(payload),
      json: async () => payload,
      blob: async () => ({}),
    };
  };
}

// --------------------------------------------------------------------------- //
// Run the front-end
// --------------------------------------------------------------------------- //
function loadScript(context, file, label) {
  const source = readFileSync(file, 'utf8');
  try {
    vm.runInContext(source, context, { filename: label });
    return null;
  } catch (error) {
    return error;
  }
}

/**
 * Second scenario: one endpoint fails, history contains a DeepSeek run, and the
 * recovery controls are exercised. Proves that a single API failure cannot blank
 * the page, that an existing run is surfaced, and that recovery is explicit.
 */
async function runDegradedScenario() {
  const html = readFileSync(path.join(ROOT, 'web', 'templates', 'index.html'), 'utf8');
  const document = buildDocument(html);
  const requests = [];
  const runId = 'a'.repeat(32);
  const RUN = { run_id: runId, company: '000333', year: 2025,
    as_of_date: '2026-12-03', mode: 'deepseek', status: 'PENDING_HUMAN_REVIEW',
    max_rounds: 3, last_version: 1, api_tokens: 69878, current_round: 3,
    created_at: '2026-12-02T20:29:20+00:00', workspace_id: 'cfee38ba-4233-40ed-af8d-08d84a7b7285' };
  const jsonResponse = payload => ({ ok: true, status: 200,
    text: async () => JSON.stringify(payload), json: async () => payload });
  const failure = detail => ({ ok: false, status: 500,
    text: async () => JSON.stringify({ detail }),
    json: async () => ({ detail }) });
  const fetchStub = async (url, options = {}) => {
    const key = String(url).split('?')[0];
    const method = options.method || 'GET';
    requests.push({ url: String(url), method });
    if (key === '/api/wiki') return failure('simulated outage');
    if (key.endsWith('/import')) {
      return { ok: false, status: 422,
        text: async () => JSON.stringify({ detail: 'simulated import rejection' }),
        json: async () => ({ detail: 'simulated import rejection' }) };
    }
    if (key === '/api/runs') return jsonResponse({ runs: [RUN] });
    if (key === `/api/runs/${runId}`) return failure('report unavailable in this scenario');
    const payload = key === '/api/dashboard' ? DASHBOARD
      : key === '/api/model/000333' ? (MODEL_FIXTURE ?? {})
      : (API[key] ?? {});
    return jsonResponse(payload);
  };

  const store = new Map();
  const context = vm.createContext({
    document, console, setTimeout, clearTimeout, setInterval, clearInterval,
    URL, URLSearchParams, TextEncoder, TextDecoder, Event,
    FormData: class FormData { constructor() { this._d = new Map(); } append(k, v) { this._d.set(k, v); } },
    Headers: class Headers { constructor(init = {}) { this.map = new Map(Object.entries(init)); } },
    Blob: class Blob { constructor(parts) { this.parts = parts; } },
    fetch: fetchStub,
    localStorage: { getItem: k => (store.has(k) ? store.get(k) : null),
      setItem: (k, v) => store.set(k, String(v)), removeItem: k => store.delete(k) },
    crypto: { randomUUID: () => '11111111-2222-4333-8444-555555555555',
      getRandomValues: arr => arr },
    alert: () => {}, prompt: () => '', confirm: () => true,
  });
  context.window = context;
  context.globalThis = context;
  context.self = context;
  context._listeners = new Map();
  context.addEventListener = (type, h) => {
    if (!context._listeners.has(type)) context._listeners.set(type, []);
    context._listeners.get(type).push(h);
  };
  context.removeEventListener = () => {};
  context.dispatchEvent = e => { for (const h of context._listeners.get(e.type) || []) h(e); return true; };
  context.navigator = { language: 'en', userAgent: 'node' };
  context.location = { href: 'http://127.0.0.1/', hash: '' };
  context.performance = { now: () => Date.now() };

  for (const [file, label] of [['web/static/i18n.js', 'i18n.js'],
    ['web/static/i18n-memory.js', 'i18n-memory.js'],
    [APP_FILE, 'app.js'], ['web/static/memory.js', 'memory.js']]) {
    const error = loadScript(context, path.isAbsolute(file) ? file : path.join(ROOT, file), label);
    if (error) check(`[degraded] ${label} evaluates`, false, error.message);
  }
  document.readyState = 'interactive';
  document.dispatchEvent(new Event('DOMContentLoaded'));
  context.dispatchEvent(new Event('DOMContentLoaded'));
  for (let i = 0; i < 12; i++) await new Promise(r => setTimeout(r, 25));

  const view = JSON.parse(vm.runInContext(`JSON.stringify({
    kpi: (document.querySelector('#kpis')?.innerHTML || '').length,
    peerRows: ((document.querySelector('#peer-table')?.innerHTML || '').split('<tr>').length - 1),
    wiki: document.querySelector('#wiki-list')?.textContent || '',
    lastCard: document.querySelector('#last-run-card')?.textContent || '',
    openEnabled: !document.querySelector('#open-last-run')?.disabled,
    toast: document.querySelector('#toast')?.textContent || '',
  })`, context));
  check('[degraded] overview still renders when another API fails',
    view.kpi > 50 && view.peerRows === 3, `kpi=${view.kpi} rows=${view.peerRows}`);
  check('[degraded] Wiki failure is explained instead of a blank panel',
    /simulated outage/.test(view.wiki), view.wiki.slice(0, 120));
  check('[degraded] existing run is summarised with a truthful mode badge',
    /Midea/.test(view.lastCard) && /DeepSeek/.test(view.lastCard) && view.openEnabled,
    view.lastCard.slice(0, 200));

  const beforeOpen = requests.length;
  await vm.runInContext(`document.querySelector('#open-last-run').click()`, context);
  await new Promise(r => setTimeout(r, 150));
  check('[degraded] Open Last Investigation requests that exact run',
    requests.slice(beforeOpen).some(r => r.url.includes(`/api/runs/${runId}`)),
    JSON.stringify(requests.slice(beforeOpen)));

  const beforeInvalid = requests.length;
  await vm.runInContext(`(() => {
    document.querySelector('#restore-run-id').value = 'not-a-run-id';
    document.querySelector('#restore-run-btn').click();
  })()`, context);
  await new Promise(r => setTimeout(r, 120));
  check('[degraded] invalid run ID is rejected before any request',
    !requests.slice(beforeInvalid).some(r => r.url.includes('/import')),
    JSON.stringify(requests.slice(beforeInvalid)));

  const beforeValid = requests.length;
  await vm.runInContext(`(() => {
    document.querySelector('#restore-run-id').value = '${runId}';
    document.querySelector('#restore-confirm').checked = true;
    document.querySelector('#restore-run-btn').click();
  })()`, context);
  await new Promise(r => setTimeout(r, 200));
  const imports = requests.slice(beforeValid).filter(r => r.url.includes('/import'));
  check('[degraded] recovery issues an explicit import request',
    imports.length === 1 && imports[0].method === 'POST', JSON.stringify(imports));
  const restoreStatus = await vm.runInContext(
    `document.querySelector('#restore-status')?.textContent || ''`, context);
  check('[degraded] recovery failure is reported to the analyst',
    /simulated import rejection/.test(restoreStatus), restoreStatus.slice(0, 160));
}

async function main() {
  // Fixture captured from GET /api/model/000333 so the page renders real shapes.
  MODEL_FIXTURE = JSON.parse(readFileSync(
    path.join(ROOT, 'tests', 'fixtures', 'model_page_fixture.json'), 'utf8'));
  REVIEW_FIXTURE = JSON.parse(readFileSync(
    path.join(ROOT, 'tests', 'fixtures', 'review_session_fixture.json'), 'utf8'));
  const html = readFileSync(path.join(ROOT, 'web', 'templates', 'index.html'), 'utf8');
  const document = buildDocument(html);

  const store = new Map();
  const context = vm.createContext({
    document,
    console,
    setTimeout,
    clearTimeout,
    setInterval,
    clearInterval,
    URL,
    URLSearchParams,
    TextEncoder,
    TextDecoder,
    Event,
    FormData: class FormData { constructor() { this._d = new Map(); } append(k, v) { this._d.set(k, v); } get(k) { return this._d.get(k); } },
    Headers: class Headers { constructor(init = {}) { this.map = new Map(Object.entries(init)); } },
    Blob: class Blob { constructor(parts) { this.parts = parts; } },
    fetch: makeFetch(),
    localStorage: {
      getItem: key => (store.has(key) ? store.get(key) : null),
      setItem: (key, value) => store.set(key, String(value)),
      removeItem: key => store.delete(key),
    },
    crypto: {
      randomUUID: () => '11111111-2222-4333-8444-555555555555',
      getRandomValues: arr => { for (let i = 0; i < arr.length; i++) arr[i] = i + 1; return arr; },
    },
    alert: () => {},
    prompt: () => '',
    confirm: () => true,
  });
  context.window = context;
  context.globalThis = context;
  context.self = context;
  // Window-level listeners (app.js binds resize/keydown on window).
  context._listeners = new Map();
  context.addEventListener = (type, handler) => {
    if (!context._listeners.has(type)) context._listeners.set(type, []);
    context._listeners.get(type).push(handler);
  };
  context.removeEventListener = (type, handler) => {
    const list = context._listeners.get(type) || [];
    context._listeners.set(type, list.filter(h => h !== handler));
  };
  context.dispatchEvent = event => {
    for (const handler of context._listeners.get(event.type) || []) handler(event);
    return true;
  };
  context.navigator = { language: 'en', userAgent: 'node' };
  context.location = { href: 'http://127.0.0.1/', hash: '' };
  context.performance = { now: () => Date.now() };

  const initError = [];
  for (const [file, label] of [
    ['web/static/i18n.js', 'i18n.js'],
    ['web/static/i18n-memory.js', 'i18n-memory.js'],
    [APP_FILE, 'app.js'],
    ['web/static/memory.js', 'memory.js'],
    ['web/static/model.js', 'model.js'],
    ['web/static/review.js', 'review.js'],
    ['web/static/modes.js', 'modes.js'],
    ['web/static/ai-assist.js', 'ai-assist.js'],
    ['web/static/workflow.js', 'workflow.js'],
  ]) {
    const error = loadScript(context,
      path.isAbsolute(file) ? file : path.join(ROOT, file), label);
    if (error) initError.push({ script: label, name: error.name, message: error.message });
  }
  const firstError = initError[0];
  check('all front-end scripts evaluate without throwing', initError.length === 0,
    firstError ? `${firstError.script}: ${firstError.name}: ${firstError.message}` : 'ok');

  const helper = await vm.runInContext(`JSON.stringify({
    t: typeof window.t, fmt: typeof window.fmt, metricName: typeof window.metricName,
    clean: typeof window.clean, qs: typeof window.qs,
    workspace: typeof window.alphaWorkspaceId === 'string' && window.alphaWorkspaceId.length >= 8,
  })`, context);
  const helpers = JSON.parse(helper);
  check('shared helpers exported to window', helpers.t === 'function' && helpers.fmt === 'function'
    && helpers.metricName === 'function' && helpers.clean === 'function'
    && helpers.qs === 'function', helper);
  check('workspace id exposed for memory.js', helpers.workspace === true, helper);

  // Drive the page exactly like a browser: DOMContentLoaded then settle promises.
  const rejections = [];
  process.on('unhandledRejection', reason => {
    rejections.push({ name: reason?.name, message: reason?.message, stack: String(reason?.stack || '').slice(0, 600) });
  });
  document.readyState = 'interactive';
  document.dispatchEvent(new Event('DOMContentLoaded'));
  // In a browser the event bubbles from document to window; app.js listens on
  // window while memory.js listens on document, so both must receive it.
  context.dispatchEvent(new Event('DOMContentLoaded'));
  for (let i = 0; i < 12; i++) await new Promise(r => setTimeout(r, 25));
  check('DOMContentLoaded handler completed without rejecting', rejections.length === 0,
    rejections[0] ? `${rejections[0].name}: ${rejections[0].message}` : 'ok');

  const overview = JSON.parse(vm.runInContext(`JSON.stringify({
    kpi: document.querySelector('#kpis') ? document.querySelector('#kpis').innerHTML.length : -1,
    peerRows: (document.querySelector('#peer-table')?.innerHTML || '').split('<tr>').length - 1,
    revenueChart: (document.querySelector('#revenue-chart')?.innerHTML || ''),
    cashChart: (document.querySelector('#cash-chart')?.innerHTML || ''),
    hasSeries: (document.querySelector('#kpis')?.innerHTML || '').length > 0,
    toast: document.querySelector('#toast')?.textContent || '',
    title: document.querySelector('#page-title')?.textContent || '',
  })`, context));
  check('dashboard data loaded into app state', overview.hasSeries === true,
    `kpi=${overview.kpi} toast=${overview.toast}`);
  check('KPI cards rendered', overview.kpi > 50, `length ${overview.kpi}`);
  check('peer table populated', overview.peerRows === 3, `${overview.peerRows} rows`);
  check('revenue chart renders SVG', overview.revenueChart.includes('<svg')
    && overview.revenueChart.includes('<polyline'), overview.revenueChart.slice(0, 80));
  check('cash-flow chart renders SVG', overview.cashChart.includes('<svg')
    && overview.cashChart.includes('<polyline'), overview.cashChart.slice(0, 80));

  const nav = JSON.parse(vm.runInContext(`(() => {
    const out = {};
    for (const tab of ['overview','investigation','evidence','reports','wiki','knowledge','watch','experiments','review','model']) {
      const btn = document.querySelector('.nav-item[data-tab="' + tab + '"]');
      if (!btn) { out[tab] = 'missing'; continue; }
      btn.click();
      const panel = document.querySelector('#tab-' + tab);
      const active = document.querySelectorAll('.tab.active');
      out[tab] = (panel && panel.classList.contains('active') && active.length === 1) ? 'ok'
        : 'bad:' + active.map(p => p.id).join(',');
    }
    return JSON.stringify(out);
  })()`, context));
  for (const [tab, state] of Object.entries(nav)) {
    check(`navigation: ${tab}`, state === 'ok', state);
  }

  await vm.runInContext(
    `document.querySelector('.nav-item[data-tab="model"]').click()`, context);
  for (let i = 0; i < 40; i++) {
    const ready = await vm.runInContext(
      `document.querySelectorAll('#model-history tbody tr').length > 0`, context);
    if (ready) break;
    await new Promise(r => setTimeout(r, 25));
  }
  // The DOM shim does not parse markup assigned through innerHTML, so rendered
  // rows are counted from the markup itself (same approach as the peer table).
  const modelView = JSON.parse(vm.runInContext(`(() => {
    const rows = sel => {
      const html = document.querySelector(sel)?.innerHTML || '';
      return Math.max(0, html.split('<tr>').length - 1);
    };
    const buttons = document.querySelector('#model-scenarios')?.innerHTML || '';
    return JSON.stringify({
      active: document.querySelector('#tab-model')?.classList.contains('active'),
      checks: document.querySelector('#model-checks')?.textContent || '',
      historyRows: rows('#model-history tbody'),
      forecastRows: rows('#model-forecast tbody'),
      dcf: document.querySelector('#model-dcf')?.textContent || '',
      scenarios: (buttons.match(/data-scenario=/g) || []).length,
      sensitivityRows: rows('#model-sensitivity tbody'),
      renderError: window.__modelRenderError || null,
      sensitivityHtml: (document.querySelector('#model-sensitivity')?.innerHTML || '').length,
      cashBasis: document.querySelector('#model-cash-basis')?.textContent || '',
      liabilities: document.querySelector('#model-liabilities')?.textContent || '',
      forecastText: document.querySelector('#model-forecast')?.textContent || '',
      limitations: document.querySelector('#model-limitations')?.textContent || '',
    });
  })()`, context));
  check('modelling page opens', modelView.active === true, String(modelView.active));
  check('model checks report PASS', /PASS/.test(modelView.checks), modelView.checks.slice(0, 120));
  check('historical statements table is populated', modelView.historyRows >= 16,
    `${modelView.historyRows} rows`);
  check('forecast statements table is populated', modelView.forecastRows >= 20,
    `${modelView.forecastRows} rows`);
  check('DCF panel shows enterprise and equity value',
    /Enterprise value/i.test(modelView.dcf) && /Equity value/i.test(modelView.dcf),
    modelView.dcf.slice(0, 160));
  check('cash basis panel separates monetary funds and equivalents',
    /Monetary funds/.test(modelView.cashBasis) && /Cash and cash equivalents/.test(modelView.cashBasis),
    modelView.cashBasis.slice(0, 120));
  check('liability classification panel renders three buckets',
    /Unclassified/.test(modelView.liabilities) && /Operating other liabilities/.test(modelView.liabilities),
    modelView.liabilities.slice(0, 120));
  check('cash-flow table exposes operating other liabilities and CFO recomputation',
    /Operating other liabilities/.test(modelView.forecastText)
      && /CFO recomputed/.test(modelView.forecastText),
    modelView.forecastText.length);
  check('limitations are listed in the page',
    (modelView.limitations || '').length > 80, (modelView.limitations || '').slice(0, 100));
  check('three scenario buttons and sensitivity grid render',
    modelView.scenarios === 3 && modelView.sensitivityRows >= 3,
    JSON.stringify({ scenarios: modelView.scenarios, rows: modelView.sensitivityRows,
                     html: modelView.sensitivityHtml, error: modelView.renderError }));

  const modelLanguage = JSON.parse(vm.runInContext(`(() => {
    const sel = document.querySelector('#language');
    sel.value = 'zh';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const zh = {
      checks: document.querySelector('#model-checks')?.textContent || '',
      dcf: document.querySelector('#model-dcf')?.textContent || '',
      history: document.querySelector('#model-history')?.textContent || '',
      range: document.querySelector('#model-range-tag')?.textContent || '',
      dataset: document.querySelector('#dataset-bar')?.textContent || '',
    };
    sel.value = 'en';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const en = {
      checks: document.querySelector('#model-checks')?.textContent || '',
      dcf: document.querySelector('#model-dcf')?.textContent || '',
      range: document.querySelector('#model-range-tag')?.textContent || '',
      dataset: document.querySelector('#dataset-bar')?.textContent || '',
    };
    return JSON.stringify({ zh, en, hook: typeof window.alphaRenderModelLanguage });
  })()`, context));
  check('model dynamic labels switch immediately and back',
    modelLanguage.hook === 'function'
      && /资产负债表平衡|企业价值|股权价值/.test(modelLanguage.zh.checks + ' ' + modelLanguage.zh.dcf)
      && /Balance sheet|Enterprise value|Equity value/.test(modelLanguage.en.checks + ' ' + modelLanguage.en.dcf)
      && !/model_|metric_|\?\?\?\?/.test(modelLanguage.zh.checks + ' ' + modelLanguage.zh.dcf + modelLanguage.zh.history),
    JSON.stringify(modelLanguage));
  check('model range, DCF tax basis and dataset labels are dynamic bilingual',
    modelLanguage.zh.range === '美的集团 Midea Group (000333) · 2023–2025 → 2026–2028'
      && modelLanguage.en.range === '美的集团 Midea Group (000333) · 2023–2025 → 2026–2028'
      && /年度预测税率/.test(modelLanguage.zh.dcf)
      && /Annual forecast tax rates/.test(modelLanguage.en.dcf)
      && !/Tax —|所得税 —/.test(modelLanguage.en.dcf + ' ' + modelLanguage.zh.dcf)
      && /数据来源/.test(modelLanguage.zh.dataset)
      && /加载数据集/.test(modelLanguage.zh.dataset)
      && /上传财报/.test(modelLanguage.zh.dataset)
      && /示例/.test(modelLanguage.zh.dataset)
      && /Data Source/.test(modelLanguage.en.dataset)
      && /Dataset/.test(modelLanguage.en.dataset)
      && /Load Dataset/.test(modelLanguage.en.dataset)
      && /Upload Financial Report/.test(modelLanguage.en.dataset)
      && /Sample/.test(modelLanguage.en.dataset),
    JSON.stringify({ range: modelLanguage.en.range,
      tax: modelLanguage.en.dcf.slice(0, 180), dataset: modelLanguage.en.dataset.slice(0, 260),
      zhDataset: modelLanguage.zh.dataset.slice(0, 260) }));

  await vm.runInContext(
    `document.querySelector('.nav-item[data-tab="review"]').click()`, context);
  await vm.runInContext(
    `window.alphaSetReviewSession(${JSON.stringify(REVIEW_FIXTURE)})`, context);
  const reviewView = JSON.parse(vm.runInContext(`(() => {
    const rows = sel => {
      const html = document.querySelector(sel)?.innerHTML || '';
      return Math.max(0, html.split('<tr>').length - 1);
    };
    return JSON.stringify({
      active: document.querySelector('#tab-review')?.classList.contains('active'),
      status: document.querySelector('#review-status')?.textContent || '',
      dataRows: rows('#review-data-table tbody'),
      issues: rows('#review-issues'),
      model: document.querySelector('#review-model-status')?.textContent || '',
      summary: rows('#review-model-summary'),
      summaryText: document.querySelector('#review-model-summary')?.textContent || '',
    });
  })()`, context));
  check('financial review page opens', reviewView.active === true, String(reviewView.active));
  check('review status shows the session and data version',
    /fr[0-9a-f]/.test(reviewView.status) && /data version/.test(reviewView.status),
    reviewView.status.slice(0, 140));
  check('data review table renders extracted rows', reviewView.dataRows >= 30,
    `${reviewView.dataRows} rows`);
  check('issue table renders screened issues', reviewView.issues >= 5,
    `${reviewView.issues} rows`);
  check('reviewed model summary is rendered',
    /PASS/.test(reviewView.summaryText) && reviewView.summary >= 2,
    `${reviewView.summary} rows ? ${reviewView.summaryText.slice(0, 80)}`);

  const reviewLanguage = JSON.parse(vm.runInContext(`(() => {
    const sel = document.querySelector('#language');
    sel.value = 'zh';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const zh = {
      status: document.querySelector('#review-status')?.textContent || '',
      issues: document.querySelector('#review-issues')?.textContent || '',
      data: document.querySelector('#review-data-table')?.textContent || '',
    };
    sel.value = 'en';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const en = {
      status: document.querySelector('#review-status')?.textContent || '',
      issues: document.querySelector('#review-issues')?.textContent || '',
      data: document.querySelector('#review-data-table')?.textContent || '',
    };
    return JSON.stringify({ zh, en });
  })()`, context));
  check('review dynamic labels switch immediately and back',
    /待|审核|数据版本/.test(reviewLanguage.zh.status) && /data version/.test(reviewLanguage.en.status),
    JSON.stringify({ zh: reviewLanguage.zh.status, en: reviewLanguage.en.status }));
  check('review rules, statuses, verification and data labels are bilingual templates',
    /存货增长超过营收/.test(reviewLanguage.zh.issues)
      && /增长差 24\.36%/.test(reviewLanguage.zh.issues)
      && /超过 20% 阈值/.test(reviewLanguage.zh.issues)
      && /净利润增长 14\.87%/.test(reviewLanguage.zh.issues)
      && /已提取，未人工核验/.test(reviewLanguage.zh.data)
      && /合并口径/.test(reviewLanguage.zh.data)
      && /Inventory growth exceeds revenue growth/.test(reviewLanguage.en.issues)
      && /growth gap 24\.36%/.test(reviewLanguage.en.issues)
      && /20% threshold/.test(reviewLanguage.en.issues)
      && /Profit growth 14\.87%/.test(reviewLanguage.en.issues)
      && /Extracted, not manually verified/.test(reviewLanguage.en.data)
      && /Consolidated/.test(reviewLanguage.en.data)
      && !/EXTRACTED_NOT_MANUALLY_VERIFIED|SUPPORTED_RISK_SIGNAL|CONSOLIDATED/.test(reviewLanguage.en.data + reviewLanguage.en.issues)
      && !/growth gap|EXTRACTED_NOT_MANUALLY_VERIFIED|SUPPORTED_RISK_SIGNAL|CONSOLIDATED/.test(reviewLanguage.zh.data + reviewLanguage.zh.issues),
    JSON.stringify({ zhData: reviewLanguage.zh.data.slice(0, 160),
      zhIssues: reviewLanguage.zh.issues.slice(0, 260),
      enIssues: reviewLanguage.en.issues.slice(0, 260),
      enData: reviewLanguage.en.data.slice(0, 160) }));

  const homeDom = JSON.parse(vm.runInContext(`(() => {
    const cards = document.querySelectorAll('#tab-home .home-card');
    const routes = Array.from(document.querySelectorAll('#tab-home [data-goto]'))
      .map(node => node.dataset.goto);
    return JSON.stringify({ cards: cards.length, routes,
      hasStart: !!document.querySelector('#review-start'),
      headingHidden: !!document.querySelector('#tab-review .section-heading.hidden') });
  })()`, context));
  check('Home exposes two business cards',
    homeDom.cards === 2 && homeDom.routes.includes('investigation')
      && homeDom.routes.includes('model'), JSON.stringify(homeDom.routes));
  check('review entry is visible and wired',
    homeDom.hasStart === true && homeDom.headingHidden === false,
    String(homeDom.headingHidden));

  const aiDom = JSON.parse(vm.runInContext(`(() => {
    const panel = document.querySelector('#ai-panel');
    const table = document.querySelector('#ai-table');
    const text = (table ? table.textContent : '').trim();
    const keys = ['ai_heading', 'ai_no_proposals', 'ai_apply', 'ai_reject'];
    const dict = window.ALPHA_I18N || {};
    return JSON.stringify({
      exists: !!panel,
      investigate: !!document.querySelector('#ai-investigate'),
      tableText: text.slice(0, 120),
      hasTable: text.includes('%'),
      translated: keys.every(k => (dict.zh || {})[k] && (dict.en || {})[k]),
    });
  })()`, context));
  check('AI panel renders in the offline DOM',
    aiDom.exists === true && aiDom.investigate === true, JSON.stringify(aiDom));
  check('AI panel shows the empty state before any run',
    aiDom.tableText.length > 0 && aiDom.hasTable === false,
    aiDom.tableText);
  check('AI panel keys exist in both dictionaries',
    aiDom.translated === true, String(aiDom.translated));

  const modes = JSON.parse(vm.runInContext(`(() => {
    const setMode = (mode) => {
      const button = document.querySelector('#review-mode-tabs [data-mode="' + mode + '"]');
      if (button) button.click();
      return {
        midea: !document.querySelector('#mode-midea-panel')?.classList.contains('hidden'),
        external: !document.querySelector('#mode-external-panel')?.classList.contains('hidden'),
      };
    };
    const scope = () => ({
      company: document.querySelector('#company')?.value || '',
      companyLocked: !!document.querySelector('#company')?.disabled,
      pit: document.querySelector('#asof')?.value || '',
      pitLocked: !!document.querySelector('#asof')?.disabled,
    });
    const midea = setMode('midea');
    const mideaScope = scope();
    const external = setMode('external');
    const externalScope = scope();
    return JSON.stringify({
      midea, external, mideaScope, externalScope,
      radios: document.querySelectorAll('input[name="midea-runtime"]').length,
      liveButton: !!document.querySelector('#live-start'),
      providerButton: !!document.querySelector('#external-search'),
      uploadForm: !!document.querySelector('#review-upload-form'),
    });
  })()`, context));
  check('review page offers both mode entries',
    modes.midea.midea && !modes.midea.external
      && modes.external.external && !modes.external.midea,
    JSON.stringify({ midea: modes.midea, external: modes.external }));
  check('Fixed Demo locks company and PIT; Uploaded mode unlocks them',
    modes.mideaScope.company === '000333' && modes.mideaScope.companyLocked
      && modes.mideaScope.pit === '2025-03-30' && modes.mideaScope.pitLocked
      && !modes.externalScope.companyLocked && !modes.externalScope.pitLocked,
    JSON.stringify({ midea: modes.mideaScope, external: modes.externalScope }));
  check('offline and live runtime controls are rendered',
    modes.radios === 2 && modes.liveButton, JSON.stringify(modes.radios));
  check('external provider and upload controls are rendered',
    modes.providerButton && modes.uploadForm,
    JSON.stringify([modes.providerButton, modes.uploadForm]));

  const knowledge = JSON.parse(vm.runInContext(`(() => {
    document.querySelector('.nav-item[data-tab="knowledge"]').click();
    const out = {};
    for (const ktab of ['facts','procedures','episodes','health','trace','rag']) {
      const btn = document.querySelector('[data-ktab="' + ktab + '"]');
      if (!btn) { out[ktab] = 'missing'; continue; }
      btn.click();
      const panel = document.querySelector('[data-kpanel="' + ktab + '"]');
      const visible = [...document.querySelectorAll('[data-kpanel]')]
        .filter(p => !p.classList.contains('hidden')).length;
      out[ktab] = (panel && !panel.classList.contains('hidden') && visible === 1) ? 'ok'
        : 'hidden:' + visible;
    }
    return JSON.stringify(out);
  })()`, context));
  for (const [tab, state] of Object.entries(knowledge)) {
    check(`knowledge sub-page: ${tab}`, state === 'ok', state);
  }

  const lang = JSON.parse(vm.runInContext(`(() => {
    const sel = document.querySelector('#language');
    sel.value = 'zh';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const zh = { lang: document.documentElement.lang,
                 nav: document.querySelector('.nav-item[data-tab="overview"]').textContent };
    sel.value = 'en';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    return JSON.stringify({ zh, en: document.documentElement.lang });
  })()`, context));
  check('Chinese switch applies translations', lang.zh.lang === 'zh-CN'
    && /[\u4e00-\u9fff]/.test(lang.zh.nav), JSON.stringify(lang));
  check('switch back to English', lang.en === 'en', lang.en);

  const rtlForms = JSON.parse(vm.runInContext(`(() => {
    const sel = document.querySelector('#language');
    const query = document.querySelector('#curate-query');
    const file = document.querySelector('#upload-form input[type="file"]');
    const fileLabel = file.closest('.file-picker').querySelector('.file-name');
    const date = document.querySelector('#asof');
    const sourceLabel = document.querySelector('label[for="curate-source-id"]');
    const initial = { query: query.value, fileLabel: fileLabel.textContent,
      fileType: file.type, accept: file.getAttribute('accept'),
      required: file.getAttribute('required') !== null,
      dateType: date.type, dateValue: date.value };
    file.files = [{ name: 'sample-report.pdf' }];
    file.dispatchEvent(new Event('change', { bubbles: true }));
    sel.value = 'zh';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const zh = { query: query.value, fileLabel: fileLabel.textContent,
      dateLang: date.lang, dateValue: date.value, source: sourceLabel.textContent,
      fileLabelText: document.querySelector('#upload-form .file-button')?.textContent || '' };
    sel.value = 'en';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const en = { query: query.value, fileLabel: fileLabel.textContent,
      dateLang: date.lang, dateValue: date.value, source: sourceLabel.textContent,
      fileLabelText: document.querySelector('#upload-form .file-button')?.textContent || '' };
    query.value = 'user typed query';
    query.dispatchEvent(new Event('input', { bubbles: true }));
    sel.value = 'zh';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    const edited = { query: query.value, file: fileLabel.textContent, date: date.value };
    sel.value = 'en';
    sel.dispatchEvent(new Event('change', { bubbles: true }));
    return JSON.stringify({ initial, zh, en, edited });
  })()`, context));
  check('native file/date controls keep their contract and localize their chrome',
    rtlForms.initial.fileType === 'file' && rtlForms.initial.required === true
      && /pdf/.test(rtlForms.initial.accept || '')
      && rtlForms.initial.dateType === 'date'
      && rtlForms.initial.dateValue === '2026-12-03'
      && rtlForms.initial.fileLabel === 'No file chosen'
      && rtlForms.zh.fileLabel === 'sample-report.pdf'
      && rtlForms.en.fileLabel === 'sample-report.pdf'
      && rtlForms.zh.query === '营业收入'
      && rtlForms.en.query === 'revenue'
      && rtlForms.zh.dateLang === 'zh-CN'
      && rtlForms.en.dateLang === 'en'
      && rtlForms.zh.dateValue === '2026-12-03'
      && rtlForms.en.dateValue === '2026-12-03'
      && rtlForms.zh.source === '来源 ID'
      && rtlForms.en.source === 'Source ID'
      && rtlForms.zh.fileLabelText === '选择文件'
      && rtlForms.en.fileLabelText === 'Choose file'
      && rtlForms.edited.query === 'user typed query'
      && rtlForms.edited.file === 'sample-report.pdf'
      && rtlForms.edited.date === '2026-12-03',
    JSON.stringify(rtlForms));

  const filters = JSON.parse(vm.runInContext(`(() => {
    const c = document.querySelector('#company'), y = document.querySelector('#year'),
          a = document.querySelector('#asof'), m = document.querySelector('#mode');
    c.value = '000651'; y.value = '2024'; a.value = '2026-12-03'; m.value = 'offline';
    return JSON.stringify([c.value, y.value, a.value, m.value]);
  })()`, context));
  check('company / year / as-of / mode controls are usable',
    JSON.stringify(filters) === JSON.stringify(['000651', '2024', '2026-12-03', 'offline']),
    JSON.stringify(filters));

  const handlers = JSON.parse(vm.runInContext(`(() => {
    const bound = sel => {
      const el = document.querySelector(sel);
      if (!el) return 'missing';
      const inline = typeof el['onclick'] === 'function';
      const registered = (el.listeners.get('click') || []).length > 0;
      return inline || registered ? 'function' : 'unbound';
    };
    return JSON.stringify({
      start: bound('#start-investigate'),
      cancel: bound('#cancel-investigate'),
      refresh: bound('#refresh-btn'),
      search: bound('#k-search-btn'),
      wiki: bound('#refresh-wiki'),
      ragPanel: !!document.querySelector('#k-rag'),
      transparency: !!document.querySelector('#agent-transparency'),
    });
  })()`, context));
  check('Start Investigation has a click handler', handlers.start === 'function', handlers.start);
  check('Stop Investigation has a click handler', handlers.cancel === 'function', handlers.cancel);
  check('knowledge search button has a click handler', handlers.search === 'function', handlers.search);
  check('Wiki refresh has a click handler', handlers.wiki === 'function', handlers.wiki);
  check('RAG and transparency panels exist', handlers.ragPanel && handlers.transparency,
    JSON.stringify(handlers));

  await runDegradedScenario();

  const failed = results.filter(r => !r.ok);
  const summary = {
    checks: results.length,
    passed: results.length - failed.length,
    failed: failed.length,
    initError,
    failures: failed.map(f => ({ name: f.name, detail: f.detail })),
    results,
  };
  // Write the full report to a file so callers (pytest) can parse valid JSON
  // without depending on console formatting.
  const reportPath = process.env.ALPHA_UI_REPORT
    || path.join(ROOT, '.ui-temp', 'frontend_runtime_report.json');
  mkdirSync(path.dirname(reportPath), { recursive: true });
  writeFileSync(reportPath, JSON.stringify(summary, null, 2), 'utf8');
  console.log('\n' + JSON.stringify({ checks: summary.checks, passed: summary.passed,
    failed: summary.failed, failures: summary.failures }, null, 2));
  console.log(`[frontend] full report: ${reportPath}`);
  return failed.length === 0;
}

main().then(ok => process.exit(ok ? 0 : 1)).catch(error => {
  console.error('FRONTEND RUNTIME CHECK ERROR:', error?.stack || error);
  process.exit(1);
});
