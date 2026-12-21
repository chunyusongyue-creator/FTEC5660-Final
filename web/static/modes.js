/* Dual-mode entry: Midea demo (offline / live API) and external document analysis.
 *
 * Presentation and orchestration only. Every gate, cost check and download guard is
 * enforced by the backend; this module never fakes a live run or a download.
 */
(function () {
  'use strict';
  const q = window.qs || (s => document.querySelector(s));
  const qa = s => Array.from(document.querySelectorAll(s));
  const esc = typeof window.clean === 'function' ? window.clean : (s => String(s ?? ''));
  const tr = typeof window.t === 'function' ? window.t : (k, v) => k;

  const FIXED_COMPANY = '000333';
  const FIXED_PIT = '2025-03-30';
  const state = { mode: 'midea', runtime: 'offline', lastRun: null, segments: [], lastMetrics: null, lastLabelKey: null };
  const externalScope = {
    company: q('#company')?.value || '000333',
    pit: q('#asof')?.value || '',
  };

  function refreshScopeDate() {
    const input = q('#asof');
    const display = input?.closest('.date-field')?.querySelector('[data-date-display]');
    if (input && display) display.textContent = input.value || '—';
  }

  function syncProductionCompany(company) {
    if (state.mode === 'midea') return;
    const input = q('#external-company');
    const upload = q('#review-upload-form [name="company"]');
    if (input) input.value = company;
    if (upload) upload.value = company;
  }

  function applyScope(mode, previousMode) {
    const topCompany = q('#company');
    const topPit = q('#asof');
    const external = q('#external-company');
    if (mode === 'midea') {
      if (previousMode !== 'midea') {
        if (topCompany?.value) externalScope.company = topCompany.value;
        if (topPit?.value) externalScope.pit = topPit.value;
      }
      if (topCompany) { topCompany.value = FIXED_COMPANY; topCompany.disabled = true; }
      if (topPit) { topPit.value = FIXED_PIT; topPit.disabled = true; }
      if (external) external.disabled = false;
    } else {
      if (topCompany) {
        topCompany.disabled = false;
        if (externalScope.company) topCompany.value = externalScope.company;
      }
      if (topPit) {
        topPit.disabled = false;
        if (externalScope.pit) topPit.value = externalScope.pit;
      }
      if (external) {
        external.disabled = false;
        if (!external.value) external.value = topCompany?.value || '000333';
      }
    }
    refreshScopeDate();
  }

  async function request(url, options) {
    const headers = {};
    if (window.alphaWorkspaceId) headers['X-Workspace-ID'] = window.alphaWorkspaceId;
    if (!(options && options.body instanceof FormData)) {
      headers['Content-Type'] = 'application/json';
    }
    const response = await fetch(url, { ...options, headers });
    const text = await response.text();
    let body;
    try { body = JSON.parse(text); } catch { body = { detail: text }; }
    if (!response.ok) {
      throw new Error(typeof body.detail === 'string' ? body.detail
        : JSON.stringify(body.detail || body).slice(0, 300));
    }
    return body;
  }

  function show(id, html, visible = true) {
    const node = q(id);
    if (!node) return;
    node.innerHTML = html;
    node.classList.toggle('hidden', !visible);
  }

  function statusLabel(value) {
    const key = ({
      READY: 'mode_status_ready', API_NOT_CONFIGURED: 'mode_status_api_not_configured',
      NOT_CONFIGURED: 'mode_status_not_configured', PROVIDER_UNAVAILABLE: 'mode_status_provider_unavailable',
      OK: 'mode_status_ok', FIXTURE: 'mode_status_fixture', DOWNLOADED: 'mode_status_downloaded',
      UPLOADED: 'review_upload_status_uploaded',
      INGESTED_TEXT_ONLY: 'review_upload_status_ingested_text_only',
    })[value];
    if (key) return tr(key);
    if (window.labelStatus) {
      const translated = window.labelStatus(value);
      if (translated && translated !== String(value)) return translated;
    }
    return String(value || '—');
  }

  function selectMode(mode) {
    const targetDataMode = mode === 'midea' ? 'fixed_demo' : 'uploaded';
    const hadModelMode = typeof window.alphaModelMode === 'string';
    const previousMode = state.mode;
    const changed = state.mode !== mode
      || (hadModelMode && window.alphaModelMode !== targetDataMode);
    state.mode = mode;
    qa('#review-mode-tabs [data-mode]').forEach(button =>
      button.classList.toggle('active', button.dataset.mode === mode));
    q('#mode-midea-panel')?.classList.toggle('hidden', mode !== 'midea');
    q('#mode-external-panel')?.classList.toggle('hidden', mode !== 'external');
    // The modelling page reads this mode so the two entries never share a forecast.
    window.alphaModelMode = targetDataMode;
    applyScope(mode, previousMode);
    if (changed) {
      // Switching the data mode must drop the old reviewed-session binding. The AI
      // endpoint can then never reuse a review session from the other data scope.
      window.alphaClearModelContext?.();
      window.alphaResetAiState?.();
    }
    if (window.alphaLoadModel) {
      try { window.alphaLoadModel(changed).catch(() => {}); }
      catch { /* keep the mode switch usable even if a hidden panel fails */ }
    }
    if (changed && window.alphaLoadReview
        && document.querySelector('#tab-review')?.classList.contains('active')) {
      try { window.alphaLoadReview().catch(() => {}); } catch { /* ignore */ }
    }
  }

  function selectRuntime(runtime) {
    state.runtime = runtime;
    const live = runtime === 'live';
    // Keep data-i18n in sync so a language switch re-translates these dynamic notes.
    const note = q('#midea-runtime-note');
    if (note) {
      const noteKey = live ? 'mode_live_note' : 'mode_offline_note';
      note.setAttribute('data-i18n', noteKey);
      note.textContent = tr(noteKey);
    }
    const hint = q('#mode-hint');
    if (hint) {
      const hintKey = live ? 'mode_live_hint' : 'mode_offline_hint';
      hint.setAttribute('data-i18n', hintKey);
      hint.textContent = tr(hintKey);
    }
    // The paid confirmation only exists in live mode and always starts unchecked.
    const confirmRow = q('#live-confirm-row');
    if (confirmRow) confirmRow.classList.toggle('hidden', !live);
    const confirm = q('#live-confirm-paid');
    if (confirm) confirm.checked = false;
    const start = q('#live-start');
    if (start) {
      const key = live ? 'mode_start_live' : 'mode_start_offline';
      start.setAttribute('data-i18n', key);
      start.textContent = tr(key);
    }
    const rounds = q('#live-max-rounds');
    if (rounds) rounds.disabled = !live;
    show('#live-status', '', false);
    state.lastRun = null;
  }

  async function refreshLiveStatus() {
    try {
      const status = await request('/api/live/status');
      const tag = q('#live-api-tag');
      if (tag) tag.textContent = statusLabel(status.status);
      const start = q('#live-start');
      if (start) start.disabled = !status.configured;
      if (!status.configured) {
        show('#live-status', esc(tr('live_not_configured')));
      }
    } catch (error) {
      const tag = q('#live-api-tag');
      if (tag) tag.textContent = tr('mode_error');
    }
  }

  function renderMetrics(metrics) {
    const host = q('#live-metrics');
    if (!host || !metrics) return;
    const rows = [
      ['run_id', metrics.run_id], ['status', metrics.status || tr('mode_unknown')],
      ['mode', metrics.mode],
      ['model', metrics.model || tr('mode_model_not_recorded')],
      ['wiki_reused_claims', metrics.wiki_reused_claims],
      ['rag_hints', metrics.rag_hints], ['llm_calls', metrics.llm_calls],
      ['api_tokens', metrics.api_tokens], ['tool_calls', metrics.tool_calls],
      ['reflection_rounds', metrics.reflection_rounds],
      ['claims_supported', metrics.claims_supported],
      ['claims_unresolved', metrics.claims_unresolved],
    ];
    if (metrics.error) rows.push(['error', metrics.error]);
    host.innerHTML = `<table><tbody>` + rows.map(([key, value]) =>
      `<tr><th>${esc(tr('mode_metric_' + key) === 'mode_metric_' + key ? key : tr('mode_metric_' + key))}</th><td>${esc(value == null ? '—' : (key === 'status' ? statusLabel(value) : value))}</td></tr>`).join('')
      + `</tbody></table>`;
  }

  function renderRunStatus(metrics, label, labelKey) {
    if (!metrics) return;
    state.lastMetrics = metrics;
    state.lastLabelKey = labelKey || null;
    const labelText = labelKey ? tr(labelKey) : label;
    const model = metrics.model || tr('mode_model_not_recorded');
    show('#live-status',
      `${esc(labelText)} · ${esc(tr('mode_run_status'))}: ${esc(metrics.status ? statusLabel(metrics.status) : tr('mode_unknown'))}`
      + ` · ${esc(tr('mode_run_model'))}: ${esc(model)}`
      + ` · ${esc(metrics.run_id)}`);
    renderMetrics(metrics);
  }

  async function startInvestigation() {
    const live = state.runtime === 'live';
    const session = window.alphaReviewState && window.alphaReviewState.session;
    if (live && !q('#live-confirm-paid')?.checked) {
      show('#live-status', esc(tr('live_need_confirm')));
      return;
    }
    show('#live-status', esc(tr(live ? 'mode_live_running' : 'mode_offline_running')));
    const rounds = Number(q('#live-max-rounds')?.value) || 2;
    const company = session?.company || (state.mode === 'midea' ? FIXED_COMPANY
      : (q('#external-company')?.value || '').trim() || FIXED_COMPANY);
    const year = session && session.years && session.years.length
      ? Math.max(...session.years.map(Number))
      : (state.mode === 'midea' ? 2025 : (Number(q('#external-year')?.value) || 2025));
    try {
      if (live) {
        const result = await request('/api/live/investigations', {
          method: 'POST',
          body: JSON.stringify({
            company, year,
            as_of_date: q('#asof')?.value || null,
            max_rounds: rounds,
            confirm_paid: true,
            session_id: session ? session.session_id : null,
          }),
        });
        state.lastRun = result.run_id;
        renderRunStatus(result.metrics, null, 'mode_live_done');
        const runB = q('#live-run-b');
        if (runB) runB.value = result.run_id;
        const runA = q('#live-run-a');
        if (runA && !runA.value) runA.value = result.run_id;
        if (window.alphaLoadReview) await window.alphaLoadReview();
        return;
      }
      if (!session) {
        show('#live-status', esc(tr('mode_need_session')));
        return;
      }
      await request(`/api/review/sessions/${session.session_id}/investigate`, {
        method: 'POST',
        body: JSON.stringify({ mode: 'offline', confirm_paid: false, max_rounds: rounds }),
      });
      const refreshed = await request(`/api/review/sessions/${session.session_id}`);
      show('#live-status', `${esc(tr('mode_offline_done'))} · ${esc(refreshed.status)}`);
      if (window.alphaLoadReview) await window.alphaLoadReview();
    } catch (error) {
      show('#live-status', esc(tr('live_failed', { error: error.message })));
    }
  }

  async function compareRuns() {
    const a = (q('#live-run-a')?.value || '').trim();
    const b = (q('#live-run-b')?.value || '').trim();
    if (!a || !b) {
      show('#live-status', esc(tr('live_need_runs')));
      return;
    }
    try {
      const result = await request(`/api/live/compare?run_a=${encodeURIComponent(a)}&run_b=${encodeURIComponent(b)}`);
      const host = q('#live-compare-result');
      if (host) {
        host.innerHTML = `<table><tbody><tr><th>${esc(tr('live_metric'))}</th>
          <th>Run A</th><th>Run B</th><th>Δ</th></tr>` +
          result.rows.map(row => `<tr><td>${esc(row.metric)}</td><td>${esc(row.run_a ?? '—')}</td>
            <td>${esc(row.run_b ?? '—')}</td><td>${esc(row.delta ?? '—')}</td></tr>`).join('')
          + `</tbody></table><p class="tiny">${esc(result.warning || result.note || '')}</p>`;
      }
    } catch (error) {
      show('#live-status', esc(tr('live_failed', { error: error.message })));
    }
  }

  async function loadProvider() {
    try {
      const provider = await request('/api/external/provider');
      const tag = q('#external-provider-tag');
      if (tag) tag.textContent = statusLabel(provider.status);
      const note = q('#external-provider-note');
      if (note) note.textContent = `${provider.label} · ${provider.note || ''}`;
    } catch (error) {
      const tag = q('#external-provider-tag');
      if (tag) tag.textContent = tr('mode_error');
    }
  }

  async function searchProvider() {
    show('#external-status', esc(tr('external_searching')));
    state.segments = [];
    try {
      const result = await request('/api/external/search', {
        method: 'POST',
        body: JSON.stringify({
          company: (q('#external-company')?.value || '').trim(),
          year: Number(q('#external-year')?.value) || 2025,
          kind: q('#external-kind')?.value || 'annual',
        }),
      });
      state.segments = result.announcements || [];
      show('#external-status', `${statusLabel(result.status)} · ${(result.note || '')}`);
      const host = q('#external-results');
      if (host) {
        host.innerHTML = state.segments.length
          ? `<table><tbody><tr><th>${esc(tr('external_title'))}</th>
             <th>${esc(tr('external_published'))}</th><th>URL</th></tr>` +
            state.segments.map(item => `<tr><td>${esc(item.title || '—')}</td>
              <td>${esc(item.published_at || '—')}</td>
              <td><small>${esc(item.url || '—')}</small></td></tr>`).join('') + `</tbody></table>`
          : `<div class="muted-box">${esc(tr('external_no_results'))}</div>`;
      }
      const url = state.segments.length ? state.segments[0].url : '';
      const input = q('#external-published');
      if (input && !input.value && state.segments.length) {
        input.value = state.segments[0].published_at || '';
      }
      window.alphaExternalUrl = url;
    } catch (error) {
      show('#external-status', esc(tr('external_failed', { error: error.message })));
    }
  }

  async function fetchExternal() {
    const url = window.alphaExternalUrl || (state.segments[0] && state.segments[0].url);
    if (!url) {
      show('#external-status', esc(tr('external_need_search')));
      return;
    }
    show('#external-status', esc(tr('external_fetching')));
    try {
      const result = await request('/api/external/fetch', {
        method: 'POST',
        body: JSON.stringify({
          url,
          company: (q('#external-company')?.value || '').trim(),
          year: Number(q('#external-year')?.value) || 2025,
          kind: q('#external-kind')?.value || 'annual',
          published_at: (q('#external-published')?.value || '').trim(),
          confirm_ingest: true,
        }),
      });
      show('#external-status', `${esc(tr('external_downloaded'))} · ${esc(result.filing_id)}
        · sha256 ${esc(String(result.sha256).slice(0, 16))}`);
    } catch (error) {
      show('#external-status', esc(tr('external_failed', { error: error.message })));
    }
  }

  async function uploadPdf(event) {
    event.preventDefault();
    const form = event.target;
    const data = new FormData(form);
    show('#review-upload-status', esc(tr('external_uploading')));
    try {
      const response = await fetch('/api/filings/upload', {
        method: 'POST',
        headers: window.alphaWorkspaceId
          ? { 'X-Workspace-ID': window.alphaWorkspaceId } : {},
        body: data,
      });
      const text = await response.text();
      let body;
      try { body = JSON.parse(text); } catch { body = { detail: text }; }
      if (!response.ok) throw new Error(body.detail || 'upload failed');
      show('#review-upload-status', `${esc(statusLabel(body.status))} · ${esc(body.filing_id)}
        · sha256 ${esc(String(body.sha256).slice(0, 16))}`);
      form.reset();
      const companyInput = form.querySelector('[name="company"]');
      const production = q('#external-company')?.value;
      if (companyInput && production) companyInput.value = production;
    } catch (error) {
      show('#review-upload-status', esc(tr('external_failed', { error: error.message })));
    }
  }

  function wire() {
    qa('#review-mode-tabs [data-mode]').forEach(button => {
      button.onclick = () => selectMode(button.dataset.mode);
    });
    const start = q('#live-start');
    if (start) start.onclick = startInvestigation;
    const compare = q('#live-compare');
    if (compare) compare.onclick = compareRuns;
    const search = q('#external-search');
    if (search) search.onclick = searchProvider;
    const fetchButton = q('#external-fetch');
    if (fetchButton) fetchButton.onclick = fetchExternal;
    const form = q('#review-upload-form');
    if (form) form.onsubmit = uploadPdf;
    const topCompany = q('#company');
    if (topCompany) topCompany.addEventListener('change', () => {
      if (state.mode !== 'midea') externalScope.company = topCompany.value;
      syncProductionCompany(topCompany.value);
    });
    const topPit = q('#asof');
    if (topPit) topPit.addEventListener('change', () => {
      if (state.mode !== 'midea') externalScope.pit = topPit.value;
      refreshScopeDate();
    });
    const externalCompany = q('#external-company');
    if (externalCompany) externalCompany.addEventListener('input', () => {
      syncProductionCompany(externalCompany.value);
    });
    const uploadCompany = form?.querySelector('[name="company"]');
    if (uploadCompany) uploadCompany.addEventListener('input', () => {
      syncProductionCompany(uploadCompany.value);
    });

    selectMode('midea');
    selectRuntime('offline');
    // Switching mode must reset the previous mode's confirmation and buttons.
    qa('input[name="midea-runtime"]').forEach(radio => {
      const handler = () => selectRuntime(radio.value);
      radio.addEventListener('change', handler);
    });
    refreshLiveStatus();
    loadProvider();
  }

  window.alphaSelectMode = selectMode;
  window.alphaRedrawModes = () => { if (state.lastMetrics) renderRunStatus(state.lastMetrics, null, state.lastLabelKey); };
  document.addEventListener('DOMContentLoaded', wire);
})();
