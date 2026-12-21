/* AI forecast assumptions panel and Traditional vs AI-Assisted comparison.
 *
 * Presentation and orchestration only: the backend validates every proposal and
 * executes the existing Python model. This file separates data mode (fixed demo /
 * uploaded reviewed dataset) from AI execution (live paid API / offline archive
 * replay). It never invents an assumption, a figure, or a paid call.
 */
(function () {
  'use strict';
  const q = window.qs || (s => document.querySelector(s));
  const esc = typeof window.clean === 'function' ? window.clean : (s => String(s ?? ''));
  const tr = typeof window.t === 'function' ? window.t : k => k;
  const mode = () => window.alphaModelMode || 'uploaded';
  const DAY_DRIVERS = new Set(['ar_days', 'inv_days', 'ap_days']);
  const PERCENT_DRIVERS = new Set([
    'revenue_growth', 'gross_margin', 'opex_ratio', 'taxes_ratio',
    'other_operating_ratio', 'net_finance_ratio', 'nonop_ratio', 'tax_rate',
    'capex_ratio', 'da_ratio', 'payout_ratio', 'q4_revenue_growth',
    'q4_gross_margin', 'q4_net_margin', 'q4_cfo_margin', 'wacc',
    'terminal_growth', 'cash_availability_ratio',
  ]);
  const YEAR_DRIVERS = [
    'revenue_growth', 'gross_margin', 'opex_ratio', 'taxes_ratio',
    'other_operating_ratio', 'net_finance_ratio', 'nonop_ratio', 'tax_rate',
    'ar_days', 'inv_days', 'ap_days', 'capex_ratio', 'da_ratio',
    'payout_ratio', 'net_debt_issue',
  ];
  const state = {
    proposals: [], archive: null, replayRows: [], assisted: false,
    execution: 'live_api', comparison: null, actual: null,
    lastTraditionalPayload: null, usage: [], status: null, loading: false,
  };

  const boundDataset = () => {
    if (mode() !== 'uploaded') return null;
    const dataset = window.alphaModelDataset;
    return dataset && dataset.session_id ? dataset : null;
  };
  const datasetSessionId = () => {
    const dataset = boundDataset();
    return dataset ? dataset.session_id : null;
  };
  const datasetPit = () => {
    const dataset = boundDataset();
    return dataset && dataset.as_of_date ? dataset.as_of_date : null;
  };
  const driverLabel = key => {
    const translated = tr('model_' + key);
    return translated === 'model_' + key ? String(key || '') : translated;
  };
  const metricLabel = key => {
    const translated = tr('metric_' + key);
    return translated === 'metric_' + key ? String(key || '') : translated;
  };
  const statusLabel = code => {
    const map = {
      AI_NOT_CONFIGURED: 'ai_not_configured', AI_NOT_AUTHORISED: 'ai_not_authorised',
      AI_REVIEW_REQUIRED: 'ai_review_required', AI_REPLAY_NOT_AVAILABLE: 'ai_replay_not_available',
      AI_REPLAY_ONLY: 'ai_replay_only', AI_FAILED: 'ai_failed', AI_OFFLINE_REPLAY_ONLY: 'ai_replay_only',
      NO_PROPOSALS: 'ai_no_proposals', ALL_REJECTED: 'ai_all_rejected',
      INSUFFICIENT_EVIDENCE: 'ai_insufficient_evidence',
      AI_OUTPUT_TRUNCATED: 'ai_output_truncated', AI_INVALID_JSON: 'ai_invalid_json',
      AI_EMPTY_RESPONSE: 'ai_empty_response', AI_INVALID_SCHEMA: 'ai_invalid_schema',
      AI_TIMEOUT: 'ai_timeout', AI_RATE_LIMITED: 'ai_rate_limited',
      AI_PROVIDER_ERROR: 'ai_provider_error',
      NOT_RUN: 'ai_not_run', NOT_APPROVED: 'ai_not_approved',
      TRADITIONAL_NOT_GENERATED: 'comparison_traditional_missing',
      BLOCKED_BASE_MISMATCH: 'comparison_blocked_short',
      BLOCKED_FROZEN_SNAPSHOT_MISMATCH: 'actual_blocked_frozen',
      FROZEN_SNAPSHOT_REQUIRED: 'actual_frozen_required',
      AI_REJECTED: 'ai_invalid', ERROR: 'comparison_error', OK: 'ai_ok',
      AVAILABLE: 'ai_replay_available', NOT_AVAILABLE: 'ai_replay_not_available',
    };
    return map[code] ? tr(map[code]) : String(code || '—');
  };
  const datasetLabel = () => {
    const dataset = boundDataset();
    if (mode() === 'fixed_demo') return tr('ai_mode_fixed_demo');
    return dataset ? tr('ai_mode_uploaded') : tr('ai_mode_uploaded_unbound');
  };
  const executionLabel = () => tr(state.execution === 'live_api' ? 'ai_exec_live' : 'ai_exec_offline');

  async function request(url, options) {
    const headers = {};
    if (window.alphaWorkspaceId) headers['X-Workspace-ID'] = window.alphaWorkspaceId;
    if (options && options.body) headers['Content-Type'] = 'application/json';
    const response = await fetch(url, { ...(options || {}), headers });
    const text = await response.text();
    let body;
    try { body = JSON.parse(text); } catch { body = { detail: text }; }
    if (!response.ok) {
      const detail = body.detail;
      let message;
      if (typeof detail === 'string') message = detail;
      else if (detail && typeof detail === 'object') message = detail.reason || detail.status || JSON.stringify(detail);
      else message = JSON.stringify(body).slice(0, 300);
      throw new Error(message || ('HTTP ' + response.status));
    }
    return body;
  }

  function show(id, html, visible = true) {
    const node = q(id);
    if (!node) return;
    node.innerHTML = html;
    node.classList.toggle('hidden', !visible);
  }
  function setStatus(text, visible = true) {
    show('#ai-status', text ? esc(text) : '', visible && !!text);
  }

  const bn = value => value == null ? '—' : (Number(value) / 1e6).toLocaleString('en-US',
    { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const pct = value => value == null ? '—' : (Number(value) * 100).toLocaleString('en-US',
    { maximumFractionDigits: 2, minimumFractionDigits: 2 }) + '%';
  const number = value => value == null ? '—' : Number(value).toLocaleString('en-US',
    { maximumFractionDigits: 2, minimumFractionDigits: 0 });

  function driverValue(driver, value) {
    if (value == null) return '—';
    if (DAY_DRIVERS.has(driver)) return Number(value).toFixed(2) + ' ' + tr('ai_days_unit');
    if (driver === 'net_debt_issue') return number(value) + ' ' + tr('ai_cny_thousand_unit');
    if (driver === 'shares_outstanding') return number(value);
    if (PERCENT_DRIVERS.has(driver)) return pct(value);
    return number(value);
  }
  function driverDifference(driver, difference) {
    if (difference == null) return '—';
    const sign = difference >= 0 ? '+' : '';
    if (DAY_DRIVERS.has(driver)) return sign + Number(difference).toFixed(2) + ' ' + tr('ai_days_unit');
    if (driver === 'net_debt_issue') return sign + number(difference) + ' ' + tr('ai_cny_thousand_unit');
    return sign + (Number(difference) * 100).toFixed(2) + 'pp';
  }
  function evidenceIds(row) {
    if (Array.isArray(row.evidence_ids_list)) return row.evidence_ids_list;
    if (Array.isArray(row.evidence_ids)) return row.evidence_ids;
    if (typeof row.evidence_ids === 'string') {
      try { const parsed = JSON.parse(row.evidence_ids); return Array.isArray(parsed) ? parsed : []; }
      catch { return row.evidence_ids ? [row.evidence_ids] : []; }
    }
    return [];
  }
  function evidenceText(row) {
    const ids = evidenceIds(row);
    return ids.length ? ids.join(', ') : '—';
  }
  function sourceText(row) {
    if (row.record_origin === 'HISTORICAL_ARCHIVE') return tr('ai_replay_archived_row');
    if (row.execution_mode === 'offline_replay' || row.original_run_id) {
      return tr('ai_replay_of_run', { run: row.original_run_id || row.run_id || '—' });
    }
    return row.run_id || '—';
  }
  function proposalStatus(row) {
    if (row.legacy) return tr('ai_legacy');
    if (row.approval_status === 'APPROVED') return tr('ai_approved');
    if (row.approval_status === 'REJECTED') return tr('ai_rejected');
    if (row.validation_status === 'VERIFIED') return tr('ai_verified_pending');
    return tr('ai_invalid');
  }
  function archiveStatus(row) {
    const original = row.archived_approval_status || row.approval_status;
    if (original === 'APPROVED') return tr('ai_replay_archived_approved');
    if (original === 'REJECTED') return tr('ai_rejected');
    if (original === 'PROPOSED') return tr('ai_replay_unapproved');
    return proposalStatus(row);
  }
  function rowStatus(row, archive) {
    if (archive) return archiveStatus(row);
    return proposalStatus(row);
  }
  function validationLabel(code) {
    if (code === 'VERIFIED') return tr('ai_verified');
    if (code === 'REJECTED') return tr('ai_invalid');
    if (code === 'PENDING') return tr('ai_verified_pending');
    return String(code || '—');
  }
  function semanticLabel(code) {
    const map = {
      DRIVER_DENOMINATOR_MISMATCH: 'ai_semantic_denominator',
      DRIVER_OUT_OF_BOUNDS: 'ai_semantic_out_of_bounds',
      DRIVER_SEMANTIC_MISMATCH: 'ai_semantic_denominator',
    };
    if (!code) return '—';
    const key = map[code];
    const translated = key ? tr(key) : String(code);
    return translated === key ? String(code) : translated;
  }
  function rowReasons(row) {
    const reasons = row.current_validation_reasons || row.validation_reasons || [];
    const issues = row.current_semantic_issues || row.semantic_issues || [];
    const parts = [];
    for (const item of reasons || []) parts.push(semanticLabel(item));
    for (const issue of issues || []) {
      if (issue && typeof issue === 'object') parts.push(semanticLabel(issue.code || issue.message));
      else parts.push(semanticLabel(issue));
    }
    return [...new Set(parts.filter(Boolean))];
  }
  function definitionText(row) {
    const definition = row.driver_definition || {};
    const zh = (document.documentElement.lang || '').toLowerCase().startsWith('zh');
    return {
      formula: definition.formula || '—',
      description: (zh ? definition.definition_zh : definition.definition_en) || '—',
    };
  }

  function tableHtml(rows, options = {}) {
    const archive = !!options.archive;
    const readOnly = !!options.readOnly || archive;
    const readOnlyLabel = options.readOnlyLabel || tr('ai_replay_readonly');
    if (!rows || !rows.length) {
      return `<div class="muted-box">${esc(options.empty || tr('ai_no_proposals'))}</div>`;
    }
    const body = rows.map(row => {
      const driver = row.driver || '';
      const traditional = row.traditional;
      const proposed = row.proposed;
      const difference = traditional == null || proposed == null
        ? null : Number(proposed) - Number(traditional);
      const decidable = !readOnly && row.validation_status === 'VERIFIED'
        && row.approval_status === 'PROPOSED' && !row.legacy;
      const action = readOnly
        ? `<span class="mini-tag">${esc(readOnlyLabel)}</span>`
        : (decidable
          ? `<button class="outline small" data-apply="${esc(row.proposal_id)}">${esc(tr('ai_apply'))}</button>
             <button class="outline small" data-reject="${esc(row.proposal_id)}">${esc(tr('ai_reject'))}</button>`
          : '—');
      const reasons = rowReasons(row);
      const definition = definitionText(row);
      const archiveCurrent = (archive || row.legacy) && row.current_validation_status
        ? `${tr('ai_current_validation')}: ${validationLabel(row.current_validation_status)}` : '';
      const summary = [archiveCurrent, reasons.length ? reasons.join('; ')
        : (definition.formula === '—' ? '' : `${tr('ai_driver_definition')}: ${definition.formula}`)]
        .filter(Boolean).join(' · ') || tr('ai_driver_definition');
      const original = row.archived_approval_status || row.original_approval_status
        ? `<p class="tiny"><b>${esc(tr(archive ? 'ai_archived_status' : 'ai_original_status'))}</b>:
          ${esc(validationLabel(row.archived_validation_status
            || row.original_validation_status))} / ${esc(row.archived_approval_status
            || row.original_approval_status || '—')}</p>` : '';
      const detail = `<details class="ai-reason-details"><summary>${esc(summary)}</summary>
        <p class="tiny"><b>${esc(tr('ai_rationale'))}</b>: ${esc(row.rationale || '—')}</p>
        <p class="tiny"><b>${esc(tr('ai_driver_definition'))}</b>:
          <code>${esc(definition.formula)}</code> — ${esc(definition.description)}</p>
        <p class="tiny"><b>${esc(tr('ai_validation_reasons'))}</b>:
          ${esc(reasons.join('; ') || '—')}</p>${original}</details>`;
      return `<tr>
        <td>${esc(driverLabel(driver))}</td>
        <td class="num">${esc(row.year)}</td>
        <td class="num" title="${esc(driverValue(driver, traditional))}">${esc(driverValue(driver, traditional))}</td>
        <td class="num" title="${esc(driverValue(driver, proposed))}">${esc(driverValue(driver, proposed))}</td>
        <td class="num">${esc(driverDifference(driver, difference))}</td>
        <td><span class="mini-tag">${esc(rowStatus(row, archive))}</span>
          ${(archive || row.legacy) && row.current_validation_status && row.current_validation_status !== 'VERIFIED'
            ? `<br><small>${esc(tr('ai_current_revalidation'))}: ${esc(validationLabel(row.current_validation_status))}</small>` : ''}</td>
        <td>${esc(row.confidence || '—')}</td>
        <td><small title="${esc(evidenceText(row))}">${esc(evidenceText(row))}</small></td>
        <td><small title="${esc(sourceText(row))}">${esc(sourceText(row))}</small></td>
        <td>${action}</td></tr>
        <tr class="ai-reason-row"><td colspan="10">${detail}</td></tr>`;
    }).join('');
    return `<table><thead><tr>
      <th>${esc(tr('ai_driver'))}</th><th>${esc(tr('ai_year'))}</th>
      <th>${esc(tr('ai_traditional'))}</th><th>${esc(tr('ai_proposed'))}</th>
      <th>${esc(tr('ai_difference'))}</th><th>${esc(tr('ai_status'))}</th>
      <th>${esc(tr('ai_confidence'))}</th><th>${esc(tr('ai_evidence'))}</th>
      <th>${esc(tr('ai_source'))}</th><th>${esc(tr('ai_action'))}</th>
    </tr></thead><tbody>${body}</tbody></table>`;
  }

  function renderTable(host, rows, options = {}) {
    if (!host) return;
    host.innerHTML = tableHtml(rows, options);
    host.classList.toggle('hidden', false);
    host.querySelectorAll('[data-apply]').forEach(button => {
      button.onclick = () => decide(button.dataset.apply, 'APPROVED');
    });
    host.querySelectorAll('[data-reject]').forEach(button => {
      button.onclick = () => decide(button.dataset.reject, 'REJECTED');
    });
  }

  function renderEvidence(rows) {
    const host = q('#ai-evidence');
    if (!host) return;
    if (!rows || !rows.length) {
      host.innerHTML = '';
      host.classList.add('hidden');
      return;
    }
    const items = rows.slice(0, 30).map(row => `<li><b>${esc(driverLabel(row.driver))}</b>
      · ${esc(row.year)} — ${esc(row.rationale || '—')}<br>
      <small>${esc(tr('ai_evidence'))}: ${esc(evidenceText(row))} · ${esc(tr('ai_source'))}:
      ${esc(sourceText(row))} · ${esc(tr('ai_confidence'))}: ${esc(row.confidence || '—')}</small></li>`).join('');
    host.innerHTML = `<details><summary>${esc(tr('ai_evidence_title'))}</summary>
      <ul class="tiny">${items}</ul></details>`;
    host.classList.remove('hidden');
  }

  function renderContext() {
    const host = q('#ai-context');
    if (!host) return;
    const dataset = boundDataset();
    let text = `<b>${esc(tr('ai_data_mode'))}</b>: ${esc(datasetLabel())}
      · <b>${esc(tr('ai_execution'))}</b>: ${esc(executionLabel())}`;
    if (mode() === 'uploaded' && dataset) {
      text += `<br><small>${esc(tr('ai_context_bound', {
        session: dataset.session_id, version: dataset.data_version ?? '—',
        pit: dataset.as_of_date || '—',
      }))}</small>`;
    } else if (mode() === 'uploaded') {
      text += `<br><small>${esc(tr('ai_context_unbound'))}</small>`;
    }
    if (state.execution === 'live_api') {
      text += `<br><small>${esc(tr('ai_context_live_note'))}</small>`;
      if (state.usage && state.usage.length) {
        const latest = state.usage[0];
        text += `<br><small><b>${esc(tr('ai_usage'))}</b>: ${esc(tr('ai_usage_summary', {
          tokens: latest.total_tokens == null ? '—' : latest.total_tokens,
          status: latest.usage_status || '—',
          requests: latest.requests == null ? '—' : latest.requests,
        }))}</small>`;
      }
    } else {
      text += `<br><small>${esc(tr('ai_replay_no_key'))}</small>`;
    }
    host.innerHTML = text;
  }

  function updateExecutionUI() {
    const selector = q('#ai-execution');
    if (selector) selector.value = state.execution;
    const live = state.execution === 'live_api';
    const paidRow = q('#ai-paid-row');
    if (paidRow) paidRow.classList.toggle('hidden', !live);
    const paid = q('#ai-confirm-paid');
    if (paid && !live) paid.checked = false;
    const investigate = q('#ai-investigate');
    if (investigate) {
      investigate.classList.toggle('hidden', !live);
      investigate.disabled = mode() === 'uploaded' && !boundDataset();
    }
    const tag = q('#ai-mode-tag');
    if (tag) tag.textContent = tr(state.assisted ? 'ai_assisted_active' : 'ai_traditional_active');
    const toggle = q('#ai-toggle-model');
    if (toggle) {
      const key = state.assisted ? 'ai_traditional_model' : 'ai_assisted_model';
      toggle.setAttribute('data-i18n', key);
      toggle.textContent = tr(key);
    }
    const archive = state.archive;
    const importButton = q('#ai-import-replay');
    if (importButton) {
      const canImport = state.execution === 'offline_replay'
        && archive && archive.status === 'AVAILABLE'
        && !(state.replayRows && state.replayRows.length);
      importButton.classList.toggle('hidden', !canImport);
    }
    const exportButton = q('#ai-archive-export');
    if (exportButton) {
      const canExport = state.execution === 'live_api'
        && (state.proposals || []).length > 0;
      exportButton.classList.toggle('hidden', !canExport);
      exportButton.disabled = !canExport;
    }
  }

  function limitationLabels(codes) {
    const map = {
      PROMPT_NOT_ARCHIVED: 'ai_replay_limit_prompt',
      RAW_MODEL_RESPONSE_NOT_ARCHIVED: 'ai_replay_limit_raw',
      TOKEN_USAGE_NOT_ARCHIVED: 'ai_replay_limit_tokens',
      ORIGINAL_SNAPSHOT_HASH_NOT_ARCHIVED: 'ai_replay_limit_snapshot',
    };
    return (codes || []).map(code => tr(map[code] || code)).join(' · ');
  }

  function renderArchiveNote() {
    const host = q('#ai-archive-note');
    if (!host) return;
    const archive = state.archive;
    if (!archive) {
      host.innerHTML = `<div class="muted-box">${esc(tr('ai_replay_not_available'))}</div>`;
      host.classList.remove('hidden');
      return;
    }
    if (archive.status !== 'AVAILABLE') {
      host.innerHTML = `<div class="muted-box" title="${esc(archive.reason || '')}">
        ${esc(tr('ai_replay_not_available'))}</div>`;
      host.classList.remove('hidden');
      return;
    }
    const limitations = limitationLabels(archive.limitation_codes);
    const ev = archive.evidence_validation || {};
    const complete = archive.archive_complete;
    host.innerHTML = `<div class="panel-head"><div>
      <h4>${esc(tr('ai_replay_heading'))}</h4>
      <p class="tiny">${esc(tr('ai_replay_not_live'))} · ${esc(tr('ai_replay_no_key'))}</p>
      </div><span class="mini-tag">${esc(tr('ai_replay_archive_badge'))}</span></div>
      <table><tbody>
        <tr><th>${esc(tr('ai_replay_archive_label'))}</th><td>${esc(archive.archive_label || '—')}
          ${archive.archive_id ? `<br><small>${esc(archive.archive_id)}</small>` : ''}</td></tr>
        <tr><th>${esc(tr('ai_replay_archive_status'))}</th><td>${esc(archive.archive_status || '—')}
          ${archive.source_environment ? ` · ${esc(archive.source_environment)}` : ''}</td></tr>
        <tr><th>${esc(tr('ai_replay_original_run'))}</th><td>${esc((archive.source_run_ids || []).join(', ') || '—')}</td></tr>
        <tr><th>${esc(tr('ai_replay_pit'))}</th><td>${esc(archive.research_pit || '—')}</td></tr>
        <tr><th>${esc(tr('ai_replay_model_version'))}</th><td>${esc(archive.engine_model_version || '—')}</td></tr>
        <tr><th>${esc(tr('ai_replay_prompt_versions'))}</th><td>${esc((archive.prompt_versions || archive.model_versions || []).join(', ') || '—')}</td></tr>
        <tr><th>${esc(tr('ai_replay_source'))}</th><td><small>${esc(archive.source_path || '—')}</small></td></tr>
        <tr><th>${esc(tr('ai_replay_usage'))}</th><td>${esc(archive.usage_status || '—')}
          · ${esc(archive.tokens == null || archive.tokens === 'UNKNOWN' ? '—' : archive.tokens)} tokens</td></tr>
        <tr><th>${esc(tr('ai_replay_completeness'))}</th><td>${esc(tr(complete ? 'ai_replay_complete' : 'ai_replay_incomplete'))}</td></tr>
        <tr><th>${esc(tr('ai_replay_evidence'))}</th><td>${esc(tr('ai_replay_evidence_checked'))}
          ${ev.total_proposals != null ? ' · ' + esc(ev.verified_proposals || 0) + ' / ' + esc(ev.total_proposals) : ''}</td></tr>
      </tbody></table>
      ${limitations ? `<p class="tiny">${esc(limitations)}</p>` : ''}
      <p class="tiny">${esc(tr('ai_replay_archive_note'))}</p>`;
    host.classList.remove('hidden');
  }

  function render() {
    renderContext();
    updateExecutionUI();
    renderActual();
    const archiveNote = q('#ai-archive-note');
    const liveHost = q('#ai-table');
    const archiveHost = q('#ai-archive-table');
    const replayHost = q('#ai-replay-table');
    if (state.execution === 'offline_replay') {
      if (liveHost) { liveHost.innerHTML = ''; liveHost.classList.add('hidden'); }
      renderArchiveNote();
      if (archiveHost) {
        const rows = state.archive && state.archive.status === 'AVAILABLE'
          ? (state.archive.proposals || []) : [];
        renderTable(archiveHost, rows, { archive: true, readOnly: true });
        archiveHost.classList.toggle('hidden', !rows.length);
      }
      if (replayHost) {
        if (state.replayRows && state.replayRows.length) {
          renderTable(replayHost, state.replayRows, { readOnly: false });
          replayHost.classList.remove('hidden');
        } else {
          replayHost.innerHTML = '';
          replayHost.classList.add('hidden');
        }
      }
      renderEvidence(state.replayRows && state.replayRows.length
        ? state.replayRows : (state.archive && state.archive.proposals) || []);
      return;
    }
    if (archiveNote) { archiveNote.innerHTML = ''; archiveNote.classList.add('hidden'); }
    if (archiveHost) { archiveHost.innerHTML = ''; archiveHost.classList.add('hidden'); }
    if (replayHost) { replayHost.innerHTML = ''; replayHost.classList.add('hidden'); }
    if (liveHost) {
      liveHost.classList.remove('hidden');
      renderTable(liveHost, state.proposals, { empty: tr('ai_no_proposals') });
    }
    renderEvidence(state.proposals);
  }

  function apiParams(extra = {}) {
    const params = new URLSearchParams({ mode: mode(), execution: state.execution });
    const dataset = boundDataset();
    if (dataset) {
      params.set('session_id', dataset.session_id);
      if (dataset.as_of_date) params.set('as_of', dataset.as_of_date);
    }
    for (const [key, value] of Object.entries(extra)) {
      if (value != null && value !== '') params.set(key, value);
    }
    return params;
  }

  async function load() {
    if (state.loading) return;
    state.loading = true;
    state.status = null;
    try {
      if (state.execution === 'offline_replay') {
        if (mode() === 'uploaded' && !boundDataset()) {
          state.archive = null;
          state.replayRows = [];
          state.proposals = [];
          state.usage = [];
          state.status = 'AI_REVIEW_REQUIRED';
          render();
          setStatus(tr('ai_review_required'), true);
          await loadComparison();
          return;
        }
        const replayParams = new URLSearchParams({ mode: mode() });
        const dataset = boundDataset();
        if (dataset) {
          replayParams.set('session_id', dataset.session_id);
          if (dataset.as_of_date) replayParams.set('as_of', dataset.as_of_date);
        }
        const payload = await request(window.alphaModelBase() + '/ai-replay?' +
          replayParams.toString());
        state.archive = payload;
        state.replayRows = (payload.replay && payload.replay.proposals) || [];
        state.proposals = [];
        state.usage = [];
        state.status = payload.status === 'AVAILABLE' ? null : payload.status;
        render();
        if (payload.status === 'AVAILABLE') setStatus('', false);
        else setStatus(payload.reason || statusLabel(payload.status), true);
      } else {
        if (mode() === 'uploaded' && !boundDataset()) {
          state.proposals = [];
          state.archive = null;
          state.replayRows = [];
          state.usage = [];
          state.status = 'AI_REVIEW_REQUIRED';
          render();
          setStatus(tr('ai_review_required'), true);
          await loadComparison();
          return;
        }
        const payload = await request(window.alphaModelBase()+'/ai-proposals?' + apiParams());
        state.proposals = payload.proposals || [];
        state.usage = payload.usage || [];
        state.status = payload.status && payload.status !== 'OK' ? payload.status : null;
        render();
        if (state.status === 'AI_REVIEW_REQUIRED') setStatus(tr('ai_review_required'), true);
        else if (state.status) setStatus(payload.reason || statusLabel(state.status), true);
        else setStatus(tr('ai_live_list_note'), true);
      }
    } catch (error) {
      state.status = 'ERROR';
      setStatus(tr('ai_load_failed', { error: error.message }), true);
      render();
    } finally {
      state.loading = false;
    }
    await loadComparison();
  }

  async function investigate() {
    if (state.execution !== 'live_api') return;
    if (mode() === 'uploaded' && !boundDataset()) {
      setStatus(tr('ai_review_required'), true);
      return;
    }
    if (!q('#ai-confirm-paid')?.checked) {
      setStatus(tr('ai_not_authorised'), true);
      return;
    }
    setStatus(tr('ai_investigate') + '…', true);
    try {
      const body = { mode: mode(), confirm_paid: true, execution: 'live_api' };
      const dataset = boundDataset();
      if (dataset) {
        body.session_id = dataset.session_id;
        if (dataset.as_of_date) body.as_of = dataset.as_of_date;
      }
      const payload = await request(window.alphaModelBase()+'/ai-investigate', {
        method: 'POST', body: JSON.stringify(body),
      });
      if (payload.status === 'AI_NOT_CONFIGURED') {
        setStatus(tr('ai_not_configured'), true);
        return;
      }
      if (payload.status === 'AI_NOT_AUTHORISED') {
        setStatus(tr('ai_not_authorised'), true);
        return;
      }
      if (payload.status === 'AI_REVIEW_REQUIRED') {
        setStatus(tr('ai_review_required'), true);
        return;
      }
      if (payload.status === 'AI_FAILED') {
        setStatus(statusLabel('AI_FAILED') + ': ' + (payload.reason || ''), true);
        return;
      }
      const outcomeStatus = payload.status || 'OK';
      await load();
      if (outcomeStatus !== 'OK') setStatus(statusLabel(outcomeStatus), true);
    } catch (error) {
      setStatus(error.message, true);
    }
  }

  async function decide(proposalId, decision) {
    try {
      const body = {
        mode: mode(), execution: state.execution, decisions: { [proposalId]: decision },
      };
      const dataset = boundDataset();
      if (dataset) {
        body.session_id = dataset.session_id;
        if (dataset.as_of_date) body.as_of = dataset.as_of_date;
      }
      await request(window.alphaModelBase()+'/ai-decide', {
        method: 'POST', body: JSON.stringify(body),
      });
      setStatus(decision === 'APPROVED' ? tr('ai_approved') : tr('ai_rejected'), true);
      await load();
    } catch (error) {
      setStatus(error.message, true);
    }
  }

  async function importReplay() {
    try {
      const dataset = boundDataset();
      const body = { mode: mode() };
      if (dataset) {
        body.session_id = dataset.session_id;
        if (dataset.as_of_date) body.as_of = dataset.as_of_date;
      }
      const payload = await request(window.alphaModelBase()+'/ai-replay/import', {
        method: 'POST', body: JSON.stringify(body),
      });
      state.archive = payload;
      state.replayRows = (payload.replay && payload.replay.proposals) || [];
      state.status = null;
      render();
      setStatus(tr('ai_replay_imported'), true);
      await load();
    } catch (error) {
      setStatus(error.message, true);
    }
  }

  async function restoreTraditional() {
    if (state.lastTraditionalPayload && window.alphaRenderModelPayload) {
      window.alphaRenderModelPayload(state.lastTraditionalPayload);
    } else if (window.alphaModelDataset && window.alphaLoadModelSession) {
      await window.alphaLoadModelSession(window.alphaModelDataset.session_id);
    } else if (window.alphaLoadModel) {
      await window.alphaLoadModel(true);
    }
    state.assisted = false;
    state.lastTraditionalPayload = null;
    render();
  }

  async function toggleModel() {
    if (state.assisted) {
      await restoreTraditional();
      await loadComparison();
      return;
    }
    if (state.execution === 'live_api' && mode() === 'uploaded' && !boundDataset()) {
      setStatus(tr('ai_review_required'), true);
      return;
    }
    const current = window.alphaGetModelPayload ? window.alphaGetModelPayload() : null;
    if (current) state.lastTraditionalPayload = current;
    try {
      const payload = await request(window.alphaModelBase()+'/ai-model?' + apiParams());
      state.assisted = true;
      if (window.alphaRenderModelPayload) window.alphaRenderModelPayload(payload);
      render();
      await loadComparison();
    } catch (error) {
      setStatus(error.message, true);
    }
  }

  async function switchExecution(value) {
    if (value === state.execution) return;
    if (state.assisted) await restoreTraditional();
    state.execution = value;
    state.proposals = [];
    state.archive = null;
    state.replayRows = [];
    state.comparison = null;
    state.actual = null;
    state.usage = [];
    state.status = null;
    setStatus('', false);
    updateExecutionUI();
    render();
    await load();
  }

  // -------------------------------------------------------------------------
  // Traditional vs AI-assisted comparison
  // -------------------------------------------------------------------------

  function basisTable(basis) {
    if (!basis) return '';
    const items = [
      ['comparison_company', basis.company || '—'],
      ['comparison_mode', basis.mode === 'fixed_demo' ? tr('ai_mode_fixed_demo') : tr('ai_mode_uploaded')],
      ['comparison_pit', basis.research_pit || '—'],
      ['comparison_data_version', basis.data_version == null ? '—' : basis.data_version],
      ['comparison_forecast_years', (basis.forecast_years || []).join(', ') || '—'],
      ['comparison_execution', basis.execution_mode === 'offline_replay' ? tr('ai_exec_offline') : tr('ai_exec_live')],
      ['comparison_review_session', basis.review_session_id || '—'],
      ['comparison_basis_hash', basis.basis_hash ? String(basis.basis_hash).slice(0, 16) : '—'],
    ];
    return `<table><tbody>${items.map(([key, value]) => `<tr><th>${esc(tr(key))}</th>
      <td>${esc(value)}</td></tr>`).join('')}</tbody></table>`;
  }

  function traditionalAssumptionsHtml(payload) {
    const assumptions = payload.traditional_assumptions || {};
    const years = (payload.basis && payload.basis.forecast_years) || [];
    if (!years.length) return '';
    const rows = YEAR_DRIVERS.map(driver => {
      const series = assumptions[driver] || {};
      const cells = years.map(year => {
        const value = series[year] != null ? series[year] : series[String(year)];
        return `<td class="num">${esc(driverValue(driver, value))}</td>`;
      }).join('');
      return `<tr><td>${esc(driverLabel(driver))}</td>${cells}</tr>`;
    }).join('');
    const scalar = [
      ['wacc', 'model_wacc', assumptions.wacc],
      ['terminal_growth', 'model_terminal_growth', assumptions.terminal_growth],
      ['cash_availability_ratio', 'model_cash_availability_ratio', assumptions.cash_availability_ratio],
      ['shares_outstanding', 'model_shares_outstanding', assumptions.shares_outstanding],
    ].map(([driver, key, value]) => `<tr><td>${esc(tr(key))}</td><td class="num">${esc(
      driver === 'shares_outstanding' ? number(value) : driverValue(driver, value))}</td></tr>`).join('');
    return `<h4>${esc(tr('comparison_traditional_assumptions'))}</h4>
      <table><thead><tr><th>${esc(tr('comparison_metric'))}</th>
      ${years.map(year => `<th class="num">${esc(year)}</th>`).join('')}</tr></thead>
      <tbody>${rows}</tbody></table>
      <table><tbody>${scalar}</tbody></table>
      <p class="tiny">${esc(tr('model_wacc_illustrative'))}</p>`;
  }

  function comparisonMetricValue(row, value) {
    if (value == null) return '—';
    if (row.unit === 'ratio') return pct(value);
    return bn(value);
  }
  function comparisonDifference(row, value) {
    if (value == null) return '—';
    if (row.unit === 'ratio') return (Number(value) * 100).toFixed(2) + 'pp';
    return bn(value);
  }
  function comparisonLabel(row) {
    const translated = metricLabel(row.metric);
    return translated === row.metric ? (row.label || row.metric) : translated;
  }
  function comparisonMetricsHtml(payload) {
    const comparison = payload.comparison || {};
    if (comparison.status !== 'OK') return '';
    const rows = (comparison.rows || []).map(row => {
      const pctDiff = row.difference_pct == null ? '—' : pct(row.difference_pct);
      return `<tr><td>${esc(comparisonLabel(row))}</td><td class="num">${esc(row.year)}</td>
        <td class="num">${esc(comparisonMetricValue(row, row.traditional))}</td>
        <td class="num">${esc(comparisonMetricValue(row, row.ai_assisted))}</td>
        <td class="num">${esc(comparisonDifference(row, row.difference))}</td>
        <td class="num">${esc(pctDiff)}</td></tr>`;
    }).join('');
    const dcf = comparison.dcf_per_share || {};
    const dcfPct = dcf.difference_pct == null ? '—' : pct(dcf.difference_pct);
    const dcfRow = `<tr><td><b>${esc(tr('comparison_dcf'))}</b></td><td class="num">—</td>
      <td class="num">${dcf.traditional == null ? '—' : Number(dcf.traditional).toFixed(2)}</td>
      <td class="num">${dcf.ai_assisted == null ? '—' : Number(dcf.ai_assisted).toFixed(2)}</td>
      <td class="num">${dcf.difference == null ? '—' : Number(dcf.difference).toFixed(2)}</td>
      <td class="num">${esc(dcfPct)}</td></tr>`;
    return `<table><thead><tr><th>${esc(tr('comparison_metric'))}</th>
      <th class="num">${esc(tr('comparison_year'))}</th>
      <th class="num">${esc(tr('comparison_traditional'))}</th>
      <th class="num">${esc(tr('comparison_ai_assisted'))}</th>
      <th class="num">${esc(tr('comparison_difference'))}</th>
      <th class="num">${esc(tr('comparison_difference_pct'))}</th></tr></thead>
      <tbody>${rows}${dcfRow}</tbody></table>
      <p class="tiny">${esc(tr('comparison_units_note'))}</p>`;
  }

  function renderComparison() {
    const host = q('#model-comparison');
    const statusHost = q('#comparison-status');
    const tag = q('#comparison-tag');
    if (!host) return;
    const payload = state.comparison;
    if (!payload) {
      if (tag) tag.textContent = '—';
      if (statusHost) { statusHost.textContent = tr('comparison_working'); statusHost.classList.remove('hidden'); }
      host.innerHTML = '';
      return;
    }
    if (tag) tag.textContent = statusLabel(payload.status);
    const basis = payload.basis || {};
    const statusLine = `<p class="tiny"><b>${esc(tr('comparison_status'))}:</b>
      ${esc(statusLabel(payload.status))}${payload.reason ? ' — ' + esc(payload.reason) : ''}</p>`;
    if (statusHost) { statusHost.innerHTML = statusLine; statusHost.classList.remove('hidden'); }
    if (payload.status !== 'OK') {
      const proposalTable = payload.proposals && payload.proposals.length
        ? `<h4>${esc(tr('comparison_ai_assumptions'))}</h4>` +
          tableHtml(payload.proposals, { readOnly: true, readOnlyLabel: '—' })
        : '';
      host.innerHTML = basisTable(basis) + proposalTable;
      return;
    }
    const metrics = comparisonMetricsHtml(payload);
    const traditional = traditionalAssumptionsHtml(payload);
    const approved = payload.approved_proposals && payload.approved_proposals.length
      ? `<h4>${esc(tr('comparison_ai_assumptions'))}</h4>` +
        tableHtml(payload.approved_proposals, { readOnly: true,
          readOnlyLabel: tr('ai_approved') })
      : `<div class="muted-box">${esc(tr('comparison_no_ai'))}</div>`;
    const versions = `<p class="tiny">${esc(tr('comparison_traditional_model_version'))}:
      ${esc(payload.traditional_model_version || '—')} · ${esc(tr('comparison_ai_model_version'))}:
      ${esc(payload.ai_model_version || '—')}</p>`;
    host.innerHTML = basisTable(basis) + versions + metrics + traditional + approved;
  }

  function verdictLabel(code) {
    const map = {
      BETTER: 'actual_verdict_better', WORSE: 'actual_verdict_worse',
      UNCHANGED: 'actual_verdict_unchanged', NOT_COMPARABLE: 'actual_verdict_not_comparable',
      NOT_RUN: 'ai_not_run', NOT_APPROVED: 'ai_not_approved',
    };
    return map[code] ? tr(map[code]) : String(code || '—');
  }
  function actualValue(unit, value) {
    if (value == null) return '—';
    if (unit === 'ratio') return pct(value);
    return bn(value);
  }
  function actualError(row, value) {
    if (value == null) return '—';
    if (row.error_unit === 'percentage_points') return Number(value).toFixed(2) + 'pp';
    return bn(value);
  }
  function actualApe(value) {
    return value == null ? '—' : pct(value);
  }
  function renderActual() {
    const host = q('#actual-table');
    const statusHost = q('#actual-status');
    const tag = q('#actual-tag');
    if (!host) return;
    const payload = state.actual;
    if (!payload) {
      if (tag) tag.textContent = '—';
      if (statusHost) { statusHost.textContent = tr('actual_working'); statusHost.classList.remove('hidden'); }
      host.innerHTML = '';
      return;
    }
    if (tag) tag.textContent = statusLabel(payload.status);
    const statusLine = `<p class="tiny"><b>${esc(tr('comparison_status'))}:</b>
      ${esc(statusLabel(payload.status))}${payload.reason ? ' — ' + esc(payload.reason) : ''}</p>`;
    if (statusHost) { statusHost.innerHTML = statusLine; statusHost.classList.remove('hidden'); }
    const snapshot = payload.snapshot || {};
    const leakage = payload.leakage || {};
    const target = payload.target || {};
    const inputs = snapshot.input_filings || [];
    const meta = snapshot.snapshot_hash ? `<table><tbody>
      <tr><th>${esc(tr('actual_target_year'))}</th><td>${esc(payload.target_year || '—')}</td></tr>
      <tr><th>${esc(tr('actual_snapshot_hash'))}</th><td><small>${esc(snapshot.snapshot_hash)}</small></td></tr>
      <tr><th>${esc(tr('comparison_pit'))}</th><td>${esc(snapshot.research_pit || '—')}</td></tr>
      <tr><th>${esc(tr('actual_model_version'))}</th><td>${esc(snapshot.model_version || '—')}</td></tr>
      <tr><th>${esc(tr('actual_input_filings'))}</th><td>${esc(inputs.map(item =>
        `${item.year} (${item.published_at || '—'})`).join(', ') || '—')}</td></tr>
      <tr><th>${esc(tr('actual_leakage'))}</th><td>${esc(leakage.result || '—')}</td></tr>
      <tr><th>${esc(tr('actual_target_filing'))}</th><td>${esc(target.published_at || '—')}
        ${target.filing_id ? `<br><small>${esc(target.filing_id)}</small>` : ''}</td></tr>
    </tbody></table>` : '';
    const rows = payload.rows || [];
    const table = rows.length ? `<table><thead><tr>
      <th>${esc(tr('comparison_metric'))}</th><th class="num">${esc(tr('actual_actual'))}</th>
      <th class="num">${esc(tr('comparison_traditional'))}</th>
      <th class="num">${esc(tr('actual_traditional_abs'))}</th>
      <th class="num">${esc(tr('actual_traditional_ape'))}</th>
      <th class="num">${esc(tr('comparison_ai_assisted'))}</th>
      <th class="num">${esc(tr('actual_ai_abs'))}</th>
      <th class="num">${esc(tr('actual_ai_ape'))}</th>
      <th class="num">${esc(tr('actual_ai_improvement_abs'))}</th>
      <th class="num">${esc(tr('actual_ai_improvement_ape'))}</th>
      <th>${esc(tr('actual_verdict'))}</th></tr></thead><tbody>` +
      rows.map(row => `<tr><td>${esc(comparisonLabel(row))}</td>
        <td class="num">${esc(actualValue(row.unit, row.actual))}</td>
        <td class="num">${esc(actualValue(row.unit, row.traditional))}</td>
        <td class="num">${esc(actualError(row, row.traditional_absolute_error))}</td>
        <td class="num">${esc(actualApe(row.traditional_ape))}</td>
        <td class="num">${esc(actualValue(row.unit, row.ai_assisted))}</td>
        <td class="num">${esc(actualError(row, row.ai_absolute_error))}</td>
        <td class="num">${esc(actualApe(row.ai_ape))}</td>
        <td class="num">${esc(row.ai_improvement_absolute == null ? '—' : actualError(row, row.ai_improvement_absolute))}</td>
        <td class="num">${esc(row.ai_improvement_ape == null ? '—' : pct(row.ai_improvement_ape))}</td>
        <td>${esc(verdictLabel(row.ai_verdict))}</td></tr>`).join('') +
      `</tbody></table><p class="tiny">${esc(tr('actual_units_note'))}</p>` : '';
    const dcf = payload.dcf_per_share || {};
    const dcfTable = dcf.traditional != null || dcf.ai_assisted != null || dcf.frozen_snapshot_dcf != null
      ? `<h4>${esc(tr('actual_dcf_heading'))}</h4><table><tbody>
        <tr><th>${esc(tr('comparison_traditional'))}</th><td>${dcf.traditional == null ? '—' : Number(dcf.traditional).toFixed(2)}</td></tr>
        <tr><th>${esc(tr('comparison_ai_assisted'))}</th><td>${dcf.ai_assisted == null ? '—' : Number(dcf.ai_assisted).toFixed(2)}</td></tr>
        <tr><th>${esc(tr('actual_frozen_snapshot_dcf'))}</th><td>${dcf.frozen_snapshot_dcf == null ? '—' : Number(dcf.frozen_snapshot_dcf).toFixed(2)}</td></tr>
        <tr><th>${esc(tr('comparison_difference'))}</th><td>${dcf.difference == null ? '—' : Number(dcf.difference).toFixed(2)}</td></tr>
      </tbody></table><p class="tiny">${esc(tr('actual_dcf_note'))}</p>` : '';
    const note = (document.documentElement.lang || '').toLowerCase().startsWith('zh')
      ? tr('actual_result_note') : (payload.note || tr('actual_result_note'));
    host.innerHTML = meta + table + dcfTable +
      (note ? `<p class="tiny">${esc(note)}</p>` : '');
  }

  async function loadActual() {
    try {
      const payload = await request(window.alphaModelBase()+'/actual-comparison?' + apiParams());
      state.actual = payload;
    } catch (error) {
      state.actual = { status: 'ERROR', reason: tr('comparison_failed',
        { error: error.message }), rows: [] };
    }
    renderActual();
  }

  async function loadComparison() {
    if (mode() === 'uploaded' && !boundDataset()) {
      state.comparison = {
        status: 'AI_REVIEW_REQUIRED',
        reason: tr('comparison_no_scope'),
        basis: { mode: 'uploaded', execution_mode: state.execution },
      };
      renderComparison();
      await loadActual();
      return;
    }
    try {
      const params = apiParams();
      const payload = await request(window.alphaModelBase()+'/comparison?' + params);
      state.comparison = payload;
      renderComparison();
    } catch (error) {
      state.comparison = {
        status: 'ERROR', reason: tr('comparison_failed', { error: error.message }),
      };
      renderComparison();
    }
    await loadActual();
  }

  function resetAiState() {
    state.proposals = [];
    state.archive = null;
    state.replayRows = [];
    state.assisted = false;
    state.execution = 'live_api';
    state.comparison = null;
    state.actual = null;
    state.usage = [];
    state.lastTraditionalPayload = null;
    state.status = null;
    setStatus('', false);
    updateExecutionUI();
    render();
    if (document.readyState !== 'loading') {
      load();
      loadComparison();
    }
  }

  async function exportArchive() {
    if (state.execution !== 'live_api' || !(state.proposals || []).length) return;
    if (!window.confirm(tr('ai_archive_export_confirm'))) return;
    const dataset = boundDataset();
    const runs = [...new Set(state.proposals.map(row => row.run_id).filter(Boolean))];
    const body = { mode: mode(), confirm: true };
    if (runs.length === 1) body.run_id = runs[0];
    if (dataset) {
      body.session_id = dataset.session_id;
      if (dataset.as_of_date) body.as_of = dataset.as_of_date;
    }
    try {
      const payload = await request(window.alphaModelBase()+'/ai-replay/export', {
        method: 'POST', body: JSON.stringify(body),
      });
      setStatus(tr('ai_archive_export_done', {
        id: payload.archive_id || '', path: payload.path || '',
      }) + (payload.replay_supported_mode === false
        ? ' ' + tr('ai_archive_export_uploaded_note') : ''), true);
    } catch (error) {
      setStatus(tr('ai_archive_export_failed', { error: error.message }), true);
    }
  }

  function wire() {
    const selector = q('#ai-execution');
    if (selector) {
      selector.onchange = () => switchExecution(selector.value);
      selector.value = state.execution;
    }
    const investigateButton = q('#ai-investigate');
    if (investigateButton) investigateButton.onclick = investigate;
    const importButton = q('#ai-import-replay');
    if (importButton) importButton.onclick = importReplay;
    const archiveExportButton = q('#ai-archive-export');
    if (archiveExportButton) archiveExportButton.onclick = exportArchive;
    const toggleButton = q('#ai-toggle-model');
    if (toggleButton) toggleButton.onclick = toggleModel;
  }

  document.addEventListener('DOMContentLoaded', () => {
    wire();
    updateExecutionUI();
    render();
    load();
  });

  window.alphaLoadAiProposals = load;
  window.alphaRenderAiAssist = () => { render(); renderComparison(); renderActual(); };
  window.alphaLoadComparison = loadComparison;
  window.alphaRefreshComparison = loadComparison;
  window.alphaAiAssisted = () => state.assisted;
  window.alphaAiExecution = () => state.execution;
  window.alphaResetAiState = resetAiState;
  window.alphaSetAiAssisted = value => {
    state.assisted = !!value;
    if (!value) state.lastTraditionalPayload = null;
    render();
  };
})();
