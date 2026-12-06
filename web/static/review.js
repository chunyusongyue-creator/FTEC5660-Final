/* Human-governed financial review: extract → screen → investigate → decide → model.
 *
 * Presentation only. Every state transition is decided by the backend; this module
 * renders whatever /api/review returns and never fakes an approval locally.
 */
(function () {
  'use strict';
  const q = window.qs || (s => document.querySelector(s));
  const esc = typeof window.clean === 'function' ? window.clean : (s => String(s ?? ''));
  const tr = typeof window.t === 'function' ? window.t : (k, v) => k;

  const state = { session: null, data: null, busy: false, error: null };

  const bn = v => v == null ? '—' : (v / 1e6).toLocaleString('en-US',
    { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const num = v => v == null ? '—' : Number(v).toLocaleString('en-US',
    { maximumFractionDigits: 0 });
  const short = v => v == null ? '—' : (Math.abs(v) > 1e9 ? bn(v) : num(v));

  async function request(url, options) {
    const headers = { 'Content-Type': 'application/json' };
    if (window.alphaWorkspaceId) headers['X-Workspace-ID'] = window.alphaWorkspaceId;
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

  async function load() {
    if (state.busy) return;
    state.busy = true;
    state.error = null;
    try {
      const list = await request('/api/review/sessions');
      const latest = (list.sessions || [])[0];
      state.session = latest
        ? await request(`/api/review/sessions/${latest.session_id}`)
        : null;
      state.quality = latest
        ? await request(`/api/review/sessions/${latest.session_id}/quality`)
        : null;
      state.filings = state.filings || await request('/api/review/filings').then(r => r.filings);
      state.data = state.session
        ? (state.session.screening && state.session.screening.data_review) || null
        : null;
    } catch (error) {
      state.error = error.message;
    } finally {
      state.busy = false;
    }
    render();
  }

  function renderStatus() {
    const tag = q('#review-status-tag');
    const host = q('#review-status');
    if (!tag || !host) return;
    if (state.error) {
      tag.textContent = 'ERROR';
      host.innerHTML = esc(tr('review_failed', { error: state.error }));
      return;
    }
    if (!state.session) {
      tag.textContent = 'NONE';
      host.innerHTML = esc(tr('review_idle'));
      return;
    }
    const s = state.session;
    tag.textContent = s.status;
    host.innerHTML = `<b>${esc(s.session_id)}</b> · ${esc(s.company)} · ${esc(s.as_of_date)}`
      + ` · ${esc(tr('review_data_version'))} <b>${s.data_version}</b>`
      + ` · ${esc(tr('review_issues_count', { count: s.issues.length }))}`
      + ` · ${esc(tr('review_fingerprint'))} <small>${esc((s.source_fingerprint || '').slice(0, 16))}</small>`
      + (s.reviewer ? ` · ${esc(tr('review_reviewer'))}: ${esc(s.reviewer)}` : '')
      + ` · <span class="mini-tag">${esc(s.status)}</span>`;
  }

  function renderData() {
    const body = q('#review-data-table tbody');
    const tag = q('#review-data-tag');
    const summary = q('#review-data-summary');
    if (!body) return;
    const review = (state.session && state.session.screening && state.session.screening.data_review)
      || state.data;
    if (!review) {
      body.innerHTML = '';
      if (tag) tag.textContent = '—';
      if (summary) summary.innerHTML = esc(tr('review_no_data'));
      return;
    }
    if (tag) tag.textContent = `${review.rows.length} ${tr('review_rows')}`;
    if (summary) {
      summary.innerHTML = esc(tr('review_data_summary', {
        rows: review.rows.length,
        warnings: review.warnings.length,
        missing: (review.coverage.missing_anywhere || []).length,
      }));
    }
    const key = new Set(['revenue', 'cogs', 'operating_profit', 'net_profit', 'cash',
      'cash_end', 'accounts_receivable', 'inventory', 'accounts_payable',
      'total_assets', 'total_liabilities', 'total_equity', 'cfo', 'capex', 'da']);
    const rows = review.rows.filter(row => key.has(row.metric));
    body.innerHTML = `<tr><th>${esc(tr('review_year'))}</th><th>${esc(tr('review_metric'))}</th>
      <th>${esc(tr('review_value'))}</th><th>${esc(tr('review_unit'))}</th>
      <th>${esc(tr('review_page'))}</th><th>${esc(tr('review_basis'))}</th>
      <th>${esc(tr('review_verification'))}</th><th>${esc(tr('review_warning'))}</th></tr>` +
      rows.map(row => `<tr><td>${row.fiscal_year}</td><td>${esc(row.metric)}</td>
        <td>${num(row.value)}</td><td>${esc(row.unit)}</td><td>${row.source_page || '—'}</td>
        <td>${esc(row.accounting_basis)}</td><td>${esc(row.verification_status)}</td>
        <td>${esc(row.warning || '')}</td></tr>`).join('');
  }

  function issueCounts() {
    const issues = (state.session && state.session.issues) || [];
    const open = issues.filter(issue => issue.status !== 'EXPLAINED_DIFFERENCE');
    return { issues, open };
  }

  function renderIssues() {
    const host = q('#review-issues');
    const tag = q('#review-issue-tag');
    if (!host) return;
    if (!state.session) { host.innerHTML = ''; if (tag) tag.textContent = '—'; return; }
    const { issues, open } = issueCounts();
    if (tag) tag.textContent = `${open.length}/${issues.length}`;
    if (!issues.length) {
      host.innerHTML = `<div class="muted-box">${esc(tr('review_no_issues'))}</div>`;
      return;
    }
    host.innerHTML = `<table><tbody>
      <tr><th>${esc(tr('review_issue'))}</th><th>${esc(tr('review_status'))}</th>
      <th>${esc(tr('review_severity'))}</th><th>${esc(tr('review_trigger'))}</th>
      <th>${esc(tr('review_evidence'))}</th><th>${esc(tr('review_investigation'))}</th></tr>` +
      issues.map(issue => {
        const evidence = (issue.evidence || []).map(e => e.page || e.fiscal_year || '')
          .filter(Boolean).slice(0, 3).join(', ');
        const investigation = issue.investigation
          ? `${issue.investigation.verification_status} · run ${String(issue.investigation.run_id).slice(0, 10)}`
          : '—';
        return `<tr><td>${esc(issue.issue_id)}</td><td>${esc(issue.status)}</td>
          <td>${esc(issue.severity)}</td><td>${esc(issue.trigger)}</td>
          <td>${esc(evidence)}</td><td>${esc(investigation)}</td></tr>`;
      }).join('') + '</tbody></table>';
  }

  function renderDecision() {
    const tag = q('#review-decision-tag');
    if (!tag) return;
    tag.textContent = state.session ? state.session.status : '—';
    const open = q('#review-open-items');
    if (!open || !state.session) return;
    const { open: risky } = issueCounts();
    open.innerHTML = risky.length
      ? `<b>${esc(tr('review_open_heading'))}</b><ul class="tiny">` +
        risky.map(issue => `<li>${esc(issue.issue_id)} · ${esc(issue.status)} · ${esc(issue.trigger)}</li>`).join('') +
        '</ul>'
      : esc(tr('review_no_open'));
    const metricSelect = q('#review-ov-metric');
    if (metricSelect && !metricSelect.options.length) {
      const review = state.session.screening && state.session.screening.data_review;
      const metrics = review ? [...new Set(review.rows.map(r => r.metric))].sort() : [];
      metricSelect.innerHTML = metrics.map(m => `<option value="${esc(m)}">${esc(m)}</option>`).join('');
      const yearSelect = q('#review-ov-year');
      if (yearSelect) {
        yearSelect.innerHTML = (state.session.years || [])
          .map(y => `<option value="${y}">${y}</option>`).join('');
      }
    }
    const list = q('#review-ov-list');
    if (list) {
      const overrides = state.session.overrides || [];
      list.innerHTML = overrides.length
        ? `<table><tbody><tr><th>${esc(tr('review_metric'))}</th><th>${esc(tr('review_year'))}</th>
           <th>${esc(tr('review_original'))}</th><th>${esc(tr('review_new_value'))}</th>
           <th>${esc(tr('review_kind'))}</th><th>${esc(tr('review_status'))}</th></tr>` +
          overrides.map(o => `<tr><td>${esc(o.metric)}</td><td>${o.fiscal_year || '—'}</td>
            <td>${num(o.original_value)}</td><td>${num(o.new_value)}</td>
            <td>${esc(o.kind)}</td><td>${esc(o.status)}</td></tr>`).join('') + '</tbody></table>'
        : `<div class="muted-box">${esc(tr('review_no_corrections'))}</div>`;
    }
  }

  function renderModel() {
    const tag = q('#review-model-tag');
    const status = q('#review-model-status');
    const summary = q('#review-model-summary');
    if (!tag || !status) return;
    const accepted = state.session && state.session.status === 'REVIEW_ACCEPTED';
    const generated = state.session && state.session.status === 'MODEL_GENERATED';
    tag.textContent = generated ? 'MODEL_GENERATED' : (accepted ? 'READY' : 'LOCKED');
    if (!state.session) {
      status.innerHTML = esc(tr('review_model_locked'));
      if (summary) summary.innerHTML = '';
      return;
    }
    if (!generated) {
      status.innerHTML = accepted ? esc(tr('review_model_ready')) : esc(tr('review_model_locked'));
    } else {
      const payload = state.session.model_payload || {};
      const review = payload.review || {};
      status.innerHTML = `${esc(tr('review_model_generated'))} · ${esc(tr('review_data_version'))}
        <b>${review.data_version}</b> · ${esc(payload.input_basis || '')}
        · ${esc(tr('review_reviewer'))}: ${esc(review.reviewer || '')}`;
      if (summary) {
        const base = (payload.scenario_valuations || {}).base || {};
        summary.innerHTML = `<table><tbody>
          <tr><th>${esc(tr('review_check_balance'))}</th><td>${payload.checks.balance_sheet_balances ? 'PASS' : 'FAIL'}</td>
          <th>${esc(tr('review_check_cash'))}</th><td>${payload.checks.cash_flow_ties ? 'PASS' : 'FAIL'}</td></tr>
          <tr><th>${esc(tr('review_ev'))}</th><td>${bn(base.enterprise_value)}</td>
          <th>${esc(tr('review_per_share'))}</th><td>${base.value_per_share_cny == null ? '—' : base.value_per_share_cny}</td></tr>
          <tr><th>${esc(tr('review_corrections'))}</th><td colspan="3">${(review.corrections || []).length} / ${esc(tr('review_overrides_applied', { count: (payload.review_overrides || []).length }))}</td></tr>
        </tbody></table>`;
      }
    }
  }

  function renderSupplement() {
    const tag = q('#review-supp-tag');
    const status = q('#review-supp-status');
    const list = q('#review-missing-list');
    if (!tag || !status) return;
    const session = state.session;
    if (!session) {
      tag.textContent = '—';
      status.innerHTML = esc(tr('review_no_data'));
      if (list) list.innerHTML = '';
      return;
    }
    tag.textContent = session.status;
    const missing = session.missing || [];
    if (session.status === 'AWAITING_DOCUMENT_SUPPLEMENT') {
      status.innerHTML = `<b>${esc(tr('review_paused'))}</b>`;
    } else if (session.status === 'STOPPED_INSUFFICIENT_DATA') {
      status.innerHTML = `<b>${esc(tr('review_stopped'))}</b>`;
    } else {
      status.innerHTML = `${esc(tr('review_data_version'))} <b>${session.data_version}</b>`
        + ` · ${esc(tr('review_supp_heading'))}: ${missing.length ? missing.length : '0'}`;
    }
    if (list) {
      list.innerHTML = missing.length
        ? `<table><tbody><tr><th>${esc(tr('review_missing_field'))}</th><th>${esc(tr('review_year'))}</th>
           <th>${esc(tr('review_missing_reason'))}</th><th>${esc(tr('review_reason'))}</th>
           <th>${esc(tr('review_status'))}</th></tr>` +
          missing.map(item => `<tr><td>${esc(item.field)}</td><td>${item.fiscal_year || '—'}</td>
            <td>${esc(item.classification)}</td><td>${esc(item.reason || '')}</td>
            <td>${esc((item.affected_formulas || []).join(', '))}</td></tr>`).join('')
          + '</tbody></table>'
        : `<div class="muted-box">${esc(tr('review_no_missing'))}</div>`;
    }
    const select = q('#review-supp-filing');
    if (select && !select.options.length && state.filings) {
      select.innerHTML = state.filings.map(item =>
        `<option value="${esc(item.id)}">${item.year} · ${esc(item.kind)} · ${esc(item.published_at)}</option>`).join('');
    }
  }

  function renderQuality() {
    const tag = q('#review-quality-tag');
    const host = q('#review-quality');
    if (!tag || !host) return;
    const quality = state.quality || (state.session && state.session.quality);
    if (!quality) { tag.textContent = '—'; host.innerHTML = ''; return; }
    tag.textContent = quality.overall;
    host.innerHTML = `<table><tbody><tr><th>${esc(tr('review_quality_heading'))}</th><th>${esc(tr('review_status'))}</th></tr>` +
      quality.dimensions.map(d => `<tr><td>${esc(d.dimension)}</td><td>${esc(d.status)}</td></tr>`).join('')
      + `</tbody></table><p class="tiny">${esc(quality.note || '')}</p>`;
  }

  function renderImpact() {
    const select = q('#review-impact-issue');
    if (!select || !state.session) return;
    if (!select.options.length) {
      select.innerHTML = (state.session.issues || []).map(issue =>
        `<option value="${esc(issue.issue_id)}">${esc(issue.issue_id)} · ${esc(issue.status)}</option>`).join('');
    }
  }

  function wireModelJump() {
    const jump = q('#review-open-model');
    if (!jump || !state.session) return;
    const ready = state.session.status === 'REVIEW_ACCEPTED'
      || state.session.status === 'MODEL_GENERATED';
    jump.classList.toggle('hidden', !ready);
    const sessionId = state.session.session_id;
    jump.onclick = () => {
      const nav = document.querySelector('.nav-item[data-tab="model"]');
      if (nav) nav.click();
      // The modelling tab loads the standalone demo first; replace it with the
      // reviewed session payload so the page never silently shows demo numbers.
      setTimeout(() => {
        if (window.alphaLoadModelSession) {
          window.alphaLoadModelSession(sessionId).catch(error =>
            window.toast?.(error.message, true));
        }
      }, 80);
    };
  }

  function render() {
    renderStatus();
    renderData();
    renderIssues();
    renderDecision();
    renderModel();
    renderSupplement();
    renderQuality();
    renderImpact();
    wireModelJump();
  }

  async function action(fn, label) {
    try {
      await fn();
      await load();
    } catch (error) {
      show('#review-investigate-status', esc(tr('review_failed', { error: error.message })));
      window.toast?.(error.message, true);
    }
  }

  function reviewerName() {
    return (q('#review-reviewer')?.value || '').trim();
  }

  function wire() {
    const start = q('#review-start');
    if (start) start.onclick = () => action(async () => {
      state.session = await request('/api/review/sessions', {
        method: 'POST',
        body: JSON.stringify({ company: '000333', as_of_date: q('#asof')?.value || null }),
      });
    });
    const refresh = q('#review-refresh');
    if (refresh) refresh.onclick = () => load();

    const investigate = q('#review-investigate');
    if (investigate) investigate.onclick = () => action(async () => {
      if (!state.session) throw new Error(tr('review_need_session'));
      const paid = !!q('#review-paid')?.checked;
      state.session = await request(`/api/review/sessions/${state.session.session_id}/investigate`, {
        method: 'POST',
        body: JSON.stringify({ mode: paid ? 'deepseek' : 'offline',
                               confirm_paid: paid, max_rounds: 2 }),
      });
    });

    const accept = q('#review-accept');
    if (accept) accept.onclick = () => action(async () => {
      if (!state.session) throw new Error(tr('review_need_session'));
      state.session = await request(`/api/review/sessions/${state.session.session_id}/decision`, {
        method: 'POST',
        body: JSON.stringify({
          decision: 'ACCEPT', reviewer: reviewerName(),
          confirmation: {
            reviewed_issues: (state.session.issues || []).map(i => i.issue_id),
            reviewed_evidence: !!q('#review-confirm-evidence')?.checked,
            accepts_unresolved: !!q('#review-confirm-unresolved')?.checked,
          },
        }),
      });
    });

    const further = q('#review-further');
    if (further) further.onclick = () => action(async () => {
      if (!state.session) throw new Error(tr('review_need_session'));
      state.session = await request(`/api/review/sessions/${state.session.session_id}/decision`, {
        method: 'POST',
        body: JSON.stringify({ decision: 'FURTHER', reviewer: reviewerName() || 'analyst',
                               confirmation: { note: 'further investigation requested' } }),
      });
    });

    const submit = q('#review-ov-submit');
    if (submit) submit.onclick = () => action(async () => {
      if (!state.session) throw new Error(tr('review_need_session'));
      state.session = await request(`/api/review/sessions/${state.session.session_id}/overrides`, {
        method: 'POST',
        body: JSON.stringify({
          kind: q('#review-ov-kind')?.value || 'SOURCE_BACKED',
          metric: q('#review-ov-metric')?.value,
          fiscal_year: Number(q('#review-ov-year')?.value) || null,
          new_value: Number(q('#review-ov-value')?.value),
          reason: q('#review-ov-reason')?.value || '',
          source_page: Number(q('#review-ov-page')?.value) || null,
          reviewer: reviewerName() || 'analyst',
        }),
      });
      show('#review-ov-status', esc(tr('review_ov_submitted')));
    });

    const verify = q('#review-ov-verify');
    if (verify) verify.onclick = () => action(async () => {
      if (!state.session) throw new Error(tr('review_need_session'));
      state.session = await request(`/api/review/sessions/${state.session.session_id}/verify`, {
        method: 'POST',
        body: JSON.stringify({ decision: 'CORRECT', reviewer: reviewerName() || 'analyst' }),
      });
    });

    const generate = q('#review-generate');
    if (generate) generate.onclick = () => action(async () => {
      if (!state.session) throw new Error(tr('review_need_session'));
      const payload = await request(`/api/review/sessions/${state.session.session_id}/model`, {
        method: 'POST', body: JSON.stringify({ assumptions: {} }),
      });
      state.session = await request(`/api/review/sessions/${state.session.session_id}`);
      state.lastModel = payload;
    });

    const report = q('#review-report');
    if (report) report.onclick = () => {
      if (!state.session) return;
      const link = document.createElement('a');
      link.href = `/api/review/sessions/${state.session.session_id}/report`;
      link.download = 'midea-review-report.md';
      document.body.appendChild(link);
      link.click();
      link.remove();
    };

    const suppUpload = q('#review-supp-upload');
    if (suppUpload) suppUpload.onclick = () => action(async () => {
      if (!state.session) throw new Error(tr('review_need_session'));
      state.session = await request(`/api/review/sessions/${state.session.session_id}/supplements`, {
        method: 'POST',
        body: JSON.stringify({ filing_id: q('#review-supp-filing')?.value, note: 'ui supplement',
                               reviewer: reviewerName() || 'analyst' }),
      });
    });

    const manSubmit = q('#review-man-submit');
    if (manSubmit) manSubmit.onclick = () => action(async () => {
      if (!state.session) throw new Error(tr('review_need_session'));
      state.session = await request(`/api/review/sessions/${state.session.session_id}/manual-entry`, {
        method: 'POST',
        body: JSON.stringify({
          metric: q('#review-man-metric')?.value,
          fiscal_year: Number(q('#review-man-year')?.value) || null,
          new_value: Number(q('#review-man-value')?.value),
          reason: q('#review-man-reason')?.value || '',
          source_page: Number(q('#review-man-page')?.value) || null,
          source_note: q('#review-man-note')?.value || null,
          reviewer: reviewerName() || 'analyst',
        }),
      });
      show('#review-man-status', esc(tr('review_manual_submit')));
    });

    const decline = q('#review-decline');
    if (decline) decline.onclick = () => action(async () => {
      if (!state.session) throw new Error(tr('review_need_session'));
      state.session = await request(`/api/review/sessions/${state.session.session_id}/decline`, {
        method: 'POST',
        body: JSON.stringify({ reviewer: reviewerName() || 'analyst',
                               reason: 'declined in the UI',
                               confirmation: { confirmed: !!q('#review-decline-confirm')?.checked } }),
      });
    });

    const impactRun = q('#review-impact-run');
    if (impactRun) impactRun.onclick = async () => {
      if (!state.session) return;
      const growth = q('#review-impact-growth')?.value;
      const assumptions = {};
      if (growth !== '' && growth != null) {
        // The anchor year's Q4 is the editable near-term driver; later years follow
      // the frozen assumptions. This is a Q4 driver, not a full-year 2026 driver.
      assumptions.q4_revenue_growth = Number(growth) / 100;
      }
      try {
        const result = await request(`/api/review/sessions/${state.session.session_id}/impact`, {
          method: 'POST',
          body: JSON.stringify({ issue_id: q('#review-impact-issue')?.value, assumptions }),
        });
        show('#review-impact-result', `<b>${esc(tr('review_impact_result'))}</b>`
          + ` EV ${bn(result.baseline.enterprise_value)} → ${bn(result.adjusted.enterprise_value)}`
          + ` (Δ ${bn(result.delta.enterprise_value.absolute)})`
          + ` · ${esc(tr('review_per_share'))} ${result.baseline.value_per_share} → ${result.adjusted.value_per_share}`);
      } catch (error) {
        show('#review-impact-result', esc(tr('review_failed', { error: error.message })));
      }
    };
  }

  window.alphaLoadReview = load;
  window.alphaReviewState = state;
  // Test hook: render a session payload without touching the backend.
  window.alphaSetReviewSession = session => { state.session = session; render(); };
  document.addEventListener('DOMContentLoaded', () => { wire(); load(); });
})();
