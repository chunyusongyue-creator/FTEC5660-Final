/* Business workflow glue: dataset picker for modelling and step rail for research.
 *
 * Both widgets only route to existing tabs and existing endpoints. They never compute
 * a financial figure and never create a dataset on their own.
 */
(function () {
  'use strict';
  const q = s => document.querySelector(s);
  const tr = typeof window.t === 'function' ? window.t : k => k;
  const esc = typeof window.clean === 'function' ? window.clean : s => String(s ?? '');
  const state = { datasets: [], selected: null };

  async function get(url, options) {
    const headers = {};
    if (window.alphaWorkspaceId) headers['X-Workspace-ID'] = window.alphaWorkspaceId;
    if (options && options.body) headers['Content-Type'] = 'application/json';
    const response = await fetch(url, { ...options, headers });
    const text = await response.text();
    let body;
    try { body = JSON.parse(text); } catch { body = { detail: text }; }
    if (!response.ok) throw new Error(body.detail || ('HTTP ' + response.status));
    return body;
  }

  function statusText(dataset) {
    if (dataset.model_ready) return tr('ds_ready');
    if (dataset.blocked_reason === 'REVIEW_INCOMPLETE') return tr('ds_reason_review_incomplete');
    return dataset.blocked_reason || dataset.status;
  }

  function renderDatasets(selectedValue) {
    const host = q('#dataset-bar');
    if (!host) return;
    const options = [
      `<option value="sample">${esc(tr('ds_sample'))}</option>`,
      ...(state.datasets || []).map(item => `<option value="${esc(item.session_id)}">`
        + `${esc(item.company)} · ${esc(item.as_of_date)} · v${esc(item.data_version)}`
        + ` · ${esc(statusText(item))}</option>`),
    ].join('');
    host.innerHTML = `
      <div class="panel-head"><div><h3>${esc(tr('ds_title'))}</h3>
      <p class="tiny">${esc(tr('ds_note'))}</p></div>
      <span class="status-tag" id="dataset-state">—</span></div>
      <div class="row-actions">
        <label class="tiny">${esc(tr('ds_source'))}
          <select id="dataset-select">${options}</select></label>
        <button class="outline" id="dataset-load">${esc(tr('ds_load'))}</button>
        <button class="outline hidden" id="dataset-generate">${esc(tr('ds_generate'))}</button>
        <button class="outline" id="dataset-upload">${esc(tr('ds_upload'))}</button>
      </div>
      <div id="dataset-detail" class="muted-box hidden"></div>`;
    const select = q('#dataset-select');
    if (select) {
      if (selectedValue && [...select.options].some(option => option.value === selectedValue)) {
        select.value = selectedValue;
      }
      select.onchange = () => describe(select.value);
    }
    const loadButton = q('#dataset-load');
    if (loadButton) loadButton.onclick = () => {
      const selected = q('#dataset-select')?.value;
      if (selected === 'sample') {
        window.alphaModelMode = 'fixed_demo';
        window.alphaClearModelContext?.();
        window.alphaResetAiState?.();
        if (window.alphaLoadModel) window.alphaLoadModel(true).catch(() => {});
        return;
      }
      open((state.datasets || []).find(item => item.session_id === selected));
    };
    const generateButton = q('#dataset-generate');
    if (generateButton) generateButton.onclick = generate;
    const uploadButton = q('#dataset-upload');
    if (uploadButton) uploadButton.onclick = () => {
      q('.nav-item[data-tab="review"]')?.click();
      q('#review-upload-form')?.scrollIntoView({ behavior: 'smooth' });
    };
    describe(select ? select.value : 'sample');
  }

  async function loadDatasets() {
    try {
      const payload = await get('/api/review/datasets');
      state.datasets = payload.datasets || [];
    } catch (error) {
      const host = q('#dataset-bar');
      if (host) host.innerHTML = `<div class="muted-box">${esc(error.message)}</div>`;
      return;
    }
    renderDatasets(q('#dataset-select')?.value);
  }

  function describe(value) {
    const detail = q('#dataset-detail');
    const tag = q('#dataset-state');
    const generateButton = q('#dataset-generate');
    if (!detail) return;
    if (value === 'sample') {
      state.selected = null;
      detail.textContent = tr('ds_sample_note');
      detail.classList.remove('hidden');
      if (tag) tag.textContent = tr('ds_sample_tag');
      if (generateButton) generateButton.classList.add('hidden');
      return;
    }
    const dataset = state.datasets.find(item => item.session_id === value);
    if (!dataset) return;
    state.selected = dataset;
    detail.innerHTML = `<strong>${esc(dataset.company)} · ${esc(dataset.as_of_date)}</strong><br>`
      + `${esc(tr('ds_version'))}: ${esc(dataset.data_version)} · `
      + `${esc(tr('ds_reviewer'))}: ${esc(dataset.reviewer || '—')} · `
      + `${esc(tr('ds_fingerprint'))}: ${esc(String(dataset.source_fingerprint || '').slice(0, 12))} · `
      + `${esc(tr('ds_status'))}: ${esc(statusText(dataset))}`;
    detail.classList.remove('hidden');
    if (tag) tag.textContent = dataset.model_ready ? tr('ds_model_ready_tag') : tr('ds_blocked_tag');
    if (generateButton) {
      generateButton.classList.toggle('hidden', !dataset.model_ready || dataset.model_generated);
    }
  }

  async function open(dataset) {
    if (!dataset) return;
    if (!dataset.model_ready) {
      const detail = q('#dataset-detail');
      if (detail) detail.innerHTML = `<strong>${esc(tr('ds_blocked'))}</strong> ${esc(statusText(dataset))}`;
      return;
    }
    const session = await get('/api/review/sessions/' + dataset.session_id);
    if (session.model_payload && window.alphaRenderModelPayload) {
      window.alphaModelMode = 'uploaded';
      window.alphaModelDataset = {
        session_id: dataset.session_id, data_version: dataset.data_version,
        as_of_date: dataset.as_of_date, company: dataset.company,
        status: session.status, source_fingerprint: dataset.source_fingerprint,
        snapshot_hash: (session.snapshot && session.snapshot.snapshot_hash) || null,
      };
      window.alphaRenderModelPayload(session.model_payload);
      window.alphaResetAiState?.();
    } else if (q('#dataset-generate')) {
      q('#dataset-generate').classList.remove('hidden');
      q('#dataset-generate').onclick = () => generate(dataset);
    }
  }

  async function generate(dataset) {
    const target = dataset || state.selected;
    if (!target) return;
    const payload = await get('/api/review/sessions/' + target.session_id + '/model',
                              { method: 'POST', body: '{}' });
    window.alphaModelMode = 'uploaded';
    window.alphaModelDataset = { session_id: target.session_id,
                                 data_version: target.data_version,
                                 as_of_date: target.as_of_date,
                                 company: target.company,
                                 status: 'MODEL_GENERATED',
                                 source_fingerprint: target.source_fingerprint,
                                 snapshot_hash: null };
    if (window.alphaRenderModelPayload) window.alphaRenderModelPayload(payload);
    window.alphaResetAiState?.();
  }

  const STEPS = [
    ['research_step_data', 'investigation'],
    ['research_step_screen', 'overview'],
    ['research_step_investigate', 'investigation'],
    ['research_step_review', 'review'],
    ['research_step_report', 'reports'],
  ];

  function renderSteps() {
    const host = q('#research-steps');
    if (!host) return;
    host.innerHTML = STEPS.map(([key, tab], index) =>
      `<button class="outline small" data-step="${tab}" data-index="${index + 1}">`
      + `${index + 1}. ${esc(tr(key))}</button>`).join('');
    host.querySelectorAll('[data-step]').forEach(button => {
      button.onclick = () => q(`.nav-item[data-tab="${button.dataset.step}"]`)?.click();
    });
  }

  document.addEventListener('DOMContentLoaded', () => {
    loadDatasets();
    renderSteps();
    document.querySelectorAll('.nav-item[data-tab="model"]').forEach(button => {
      button.addEventListener('click', () => { loadDatasets(); });
    });
  });

  window.alphaLoadDatasets = loadDatasets;
  window.alphaRedrawWorkflow = () => {
    renderDatasets(q('#dataset-select')?.value);
    renderSteps();
  };
})();
