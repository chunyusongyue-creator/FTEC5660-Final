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
  const metricLabel = key => (window.metricName ? window.metricName(key) : tr('metric_' + key));
  const codeLabel = (prefix, code) => { const value = tr(prefix + String(code || '').toLowerCase()); return value === prefix + String(code || '').toLowerCase() ? String(code || '—') : value; };
  const unitLabel = unit => { const key = ({ CNY_thousand: 'unit_thousand', CNY_yuan: 'unit_yuan', CNY_ten_thousand: 'unit_ten_thousand', CNY_million: 'unit_million', CNY_hundred_million: 'unit_hundred_million' })[unit] || ''; if (!key) return String(unit || '—'); const value = tr(key); return value === key ? String(unit) : value; };
  const trimPercent = (value, digits = 2) => {
    if (value == null || !Number.isFinite(Number(value))) return '—';
    let text = (Number(value) * 100).toFixed(digits);
    text = text.replace(/\.?0+$/, '');
    return text + '%';
  };
  const reviewStatusKey = {
    SCREENED: 'review_status_screened', INVESTIGATING: 'review_status_investigating',
    AWAITING_FINANCIAL_REVIEW: 'review_status_awaiting',
    CORRECTION_PENDING_VERIFICATION: 'review_status_correction',
    REVIEW_ACCEPTED: 'review_status_accepted',
    STOPPED_INSUFFICIENT_DATA: 'review_status_stopped',
    AWAITING_DOCUMENT_SUPPLEMENT: 'review_status_supplement',
    MODEL_GENERATED: 'review_status_model_generated', DATA_READY: 'review_status_data_ready',
  };
  const statusLabel = value => {
    const key = reviewStatusKey[value];
    if (key) return tr(key);
    if (window.labelStatus) {
      const translated = window.labelStatus(value);
      if (translated && translated !== String(value)) return translated;
    }
    return String(value || '—');
  };
  const modelStatusLabel = value => {
    const key = ({ LOCKED: 'review_model_status_locked', READY: 'review_model_status_ready',
      MODEL_GENERATED: 'review_model_status_generated' })[value];
    return key ? tr(key) : String(value || '—');
  };
  const verificationLabel = value => {
    const key = ({
      EXTRACTED_NOT_MANUALLY_VERIFIED: 'review_verification_extracted_not_manually_verified',
      PENDING_VERIFICATION: 'review_verification_pending_verification',
      VERIFIED: 'review_verification_verified',
      UNVERIFIED: 'review_verification_unverified',
      ANALYST_ASSUMPTION: 'review_verification_analyst_assumption',
      INVALID_CITATION: 'review_verification_invalid_citation',
      INVALID_PAGE: 'review_verification_invalid_page',
      SUPPORTED: 'review_verification_supported',
    })[value];
    if (key) return tr(key);
    if (window.labelStatus) {
      const translated = window.labelStatus(value);
      if (translated && translated !== String(value)) return translated;
    }
    return String(value || '—');
  };
  const severityLabel = value => {
    const key = ({ HIGH: 'review_severity_high', MEDIUM: 'review_severity_medium',
      LOW: 'review_severity_low' })[value];
    return key ? tr(key) : String(value || '—');
  };
  const categoryLabel = value => codeLabel('review_category_', value);
  const ruleKey = value => 'review_rule_' + String(value || '');
  const ruleLabel = value => {
    const key = ruleKey(value);
    const translated = tr(key);
    return translated === key ? String(value || '—') : translated;
  };
  const warningLabel = value => codeLabel('review_warning_', value);
  const basisLabel = value => codeLabel('review_basis_', value);
  const classificationLabel = value => codeLabel('review_classification_', value);
  const inputBasisLabel = value => codeLabel('review_input_basis_', value);
  const qualityNoteLabel = value => {
    const key = ({
      'Overall status is never a single confidence percentage.': 'review_quality_note_overall',
      'NOT_TESTABLE is not a pass.': 'review_quality_note_accounting',
      'Agent-verified evidence and human-approved Wiki facts are different things and are reported separately.': 'review_quality_note_evidence',
      'WACC and terminal growth are illustrative analyst inputs; the terminal value is a large share of EV and the horizon is three years.': 'review_quality_note_assumption',
    })[value];
    return key ? tr(key) : String(value || '');
  };
  const missingReasonLabel = value => {
    const key = ({
      'No annual report is available for this fiscal year': 'review_missing_reason_no_annual_report',
      'Value extracted without a traceable source chunk': 'review_missing_reason_no_traceable_source',
      'Several values matched this label on the statement pages': 'review_missing_reason_multiple_values',
      'The label was not found in the consolidated statement': 'review_missing_reason_label_not_found',
      'The label was found but no unambiguous number could be parsed': 'review_missing_reason_unparsable',
      'Conditional input missing; the related formula degrades but still runs': 'review_missing_reason_conditional',
      'Optional disclosure; not required by any model formula': 'review_missing_reason_optional',
    })[value];
    return key ? tr(key) : String(value || '');
  };
  const issueTitle = issue => {
    const key = ruleKey(issue && issue.rule);
    const translated = tr(key);
    return translated === key ? categoryLabel(issue && issue.category) : translated;
  };
  const triggerLabel = issue => {
    const rule = issue && issue.rule;
    const metric = metricLabel(issue && issue.metric);
    const gap = trimPercent(issue && (issue.difference ?? issue.compared_value));
    const residual = num(issue && issue.difference);
    if (['revenue_cashflow', 'receivables_revenue', 'inventory_revenue'].includes(rule)) {
      return tr('review_trigger_growth', {
        rule: ruleLabel(rule), gap,
        threshold: trimPercent(issue.threshold == null ? 0.2 : issue.threshold),
      });
    }
    if (rule === 'profit_cashflow') {
      return tr('review_trigger_profit_cashflow', {
        profit: trimPercent(issue.original_value), cash: trimPercent(issue.compared_value), gap,
      });
    }
    if (rule === 'assets_equals_liabilities_plus_equity') {
      return tr('review_trigger_assets_equals_liabilities_plus_equity', { residual });
    }
    if (rule === 'cash_roll_forward') {
      return tr('review_trigger_cash_roll_forward', { residual });
    }
    if (rule === 'cross_filing_comparative') {
      return tr('review_trigger_cross_filing_comparative', {
        metric, original: num(issue.original_value),
        comparative: num(issue.compared_value), difference: num(issue.difference),
      });
    }
    if (rule === 'unit_consistency') return tr('review_trigger_unit_consistency');
    if (rule === 'sign_convention') return tr('review_trigger_sign_convention', { metric });
    if (rule === 'driver_plausibility') return tr('review_trigger_driver_plausibility', { metric });
    if (['balance_sheet_balances', 'cash_flow_ties', 'cfo_reconciles_from_detail',
      'drivers_within_bounds'].includes(rule)) {
      return tr('review_trigger_model_check', { rule: ruleLabel(rule) });
    }
    if (['operating_other_liab_ratio_stable', 'cash_basis_gap_constant',
      'unclassified_liabilities_held_constant'].includes(rule)) {
      return tr('review_trigger_model_validation', {
        rule: ruleLabel(rule), status: statusLabel(issue.status),
        deviation: issue.difference == null ? '—' : num(issue.difference),
      });
    }
    return String(issue && issue.trigger || '—');
  };

  const state = { session: null, data: null, busy: false, pendingLoad: false, error: null };

  const fixedDemo = () => (window.alphaModelMode || 'uploaded') === 'fixed_demo';
  const reviewScope = () => fixedDemo()
    ? { company: '000333', as_of_date: '2025-03-30' }
    : {
      company: String(q('#external-company')?.value || q('#company')?.value || '').trim(),
      as_of_date: q('#asof')?.value || '',
    };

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
    if (state.busy) { state.pendingLoad = true; return; }
    state.busy = true;
    state.error = null;
    const scope = reviewScope();
    try {
      const query = new URLSearchParams();
      if (scope.company) query.set('company', scope.company);
      if (scope.as_of_date) query.set('as_of_date', scope.as_of_date);
      const list = await request('/api/review/sessions' + (query.toString() ? '?' + query : ''));
      const latest = (list.sessions || [])[0];
      state.session = latest
        ? await request(`/api/review/sessions/${latest.session_id}`)
        : null;
      state.quality = latest
        ? await request(`/api/review/sessions/${latest.session_id}/quality`)
        : null;
      const company = state.session?.company || scope.company;
      const asOf = state.session?.as_of_date || scope.as_of_date;
      const filingQuery = new URLSearchParams();
      if (company) filingQuery.set('company', company);
      if (asOf) filingQuery.set('as_of_date', asOf);
      state.filings = await request('/api/review/filings' +
        (filingQuery.toString() ? '?' + filingQuery : '')).then(r => r.filings);
      const select = q('#review-supp-filing');
      if (select) select.innerHTML = '';
      state.data = state.session
        ? (state.session.screening && state.session.screening.data_review) || null
        : null;
    } catch (error) {
      state.error = error.message;
    } finally {
      state.busy = false;
    }
    render();
    if (state.pendingLoad) {
      state.pendingLoad = false;
      setTimeout(load, 0);
    }
  }

  function renderStatus() {
    const tag = q('#review-status-tag');
    const host = q('#review-status');
    if (!tag || !host) return;
    if (!state.session) {
      const scopeTag = q('#review-range-tag');
      const scope = reviewScope();
      if (scopeTag) scopeTag.textContent = [scope.company, scope.as_of_date].filter(Boolean).join(' · ') || '—';
    }
    if (state.error) {
      tag.textContent = tr('review_error');
      host.innerHTML = esc(tr('review_failed', { error: state.error }));
      return;
    }
    if (!state.session) {
      tag.textContent = tr('review_none');
      host.innerHTML = esc(tr('review_idle'));
      return;
    }
    const s = state.session;
    const scopeTag = q('#review-range-tag');
    if (scopeTag) scopeTag.textContent = `${s.company} · ${s.as_of_date}`;
    const displayStatus = statusLabel(s.status);
    tag.textContent = displayStatus;
    tag.dataset.statusCode = s.status;
    host.innerHTML = `<b>${esc(s.session_id)}</b> · ${esc(s.company)} · ${esc(s.as_of_date)}`
      + ` · ${esc(tr('review_data_version'))} <b>${s.data_version}</b>`
      + ` · ${esc(tr('review_issues_count', { count: s.issues.length }))}`
      + ` · ${esc(tr('review_fingerprint'))} <small>${esc((s.source_fingerprint || '').slice(0, 16))}</small>`
      + (s.reviewer ? ` · ${esc(tr('review_reviewer'))}: ${esc(s.reviewer)}` : '')
      + ` · <span class="mini-tag"${s.status ? ` data-status-code="${esc(s.status)}"` : ''}>${esc(displayStatus)}</span>`;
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
      rows.map(row => `<tr><td>${row.fiscal_year}</td><td>${esc(metricLabel(row.metric))}</td>
        <td>${num(row.value)}</td><td>${esc(unitLabel(row.unit))}</td><td>${row.source_page || '—'}</td>
        <td>${esc(basisLabel(row.accounting_basis))}</td><td>${esc(verificationLabel(row.verification_status))}</td>
        <td>${esc(warningLabel(row.warning) || '')}</td></tr>`).join('');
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
          ? `${verificationLabel(issue.investigation.verification_status)} · ${tr('review_run')} ${String(issue.investigation.run_id).slice(0, 10)}`
          : '—';
        const title = issueTitle(issue) || issue.issue_id;
        return `<tr><td><b>${esc(title)}</b><br><small>${esc(issue.issue_id)}</small></td>
          <td>${esc(codeLabel('review_issue_status_', issue.status))}</td>
          <td>${esc(severityLabel(issue.severity))}</td><td>${esc(triggerLabel(issue))}</td>
          <td>${esc(evidence)}</td><td>${esc(investigation)}</td></tr>`;
      }).join('') + '</tbody></table>';
  }

  function renderDecision() {
    const tag = q('#review-decision-tag');
    if (!tag) return;
    tag.textContent = state.session ? statusLabel(state.session.status) : '—';
    if (state.session) tag.dataset.statusCode = state.session.status;
    const open = q('#review-open-items');
    if (!open || !state.session) return;
    const { open: risky } = issueCounts();
    open.innerHTML = risky.length
      ? `<b>${esc(tr('review_open_heading'))}</b><ul class="tiny">` +
        risky.map(issue => `<li><b>${esc(issueTitle(issue) || issue.issue_id)}</b> · ${esc(issue.issue_id)} · ${esc(codeLabel('review_issue_status_', issue.status))} · ${esc(triggerLabel(issue))}</li>`).join('') +
        '</ul>'
      : esc(tr('review_no_open'));
    const metricSelect = q('#review-ov-metric');
    if (metricSelect && !metricSelect.options.length) {
      const review = state.session.screening && state.session.screening.data_review;
      const metrics = review ? [...new Set(review.rows.map(r => r.metric))].sort() : [];
      metricSelect.innerHTML = metrics.map(m => `<option value="${esc(m)}">${esc(metricLabel(m))}</option>`).join('');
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
          overrides.map(o => `<tr><td>${esc(metricLabel(o.metric))}</td><td>${o.fiscal_year || '—'}</td>
            <td>${num(o.original_value)}</td><td>${num(o.new_value)}</td>
            <td>${esc(codeLabel('review_kind_', o.kind))}</td><td>${esc(codeLabel('review_override_status_', o.status))}</td></tr>`).join('') + '</tbody></table>'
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
    const modelStatus = generated ? 'MODEL_GENERATED' : (accepted ? 'READY' : 'LOCKED');
    tag.textContent = modelStatusLabel(modelStatus);
    tag.dataset.statusCode = modelStatus;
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
        <b>${review.data_version}</b> · ${esc(inputBasisLabel(payload.input_basis || ''))}
        · ${esc(tr('review_reviewer'))}: ${esc(review.reviewer || '')}`;
      if (summary) {
        const base = (payload.scenario_valuations || {}).base || {};
        summary.innerHTML = `<table><tbody>
          <tr><th>${esc(tr('review_check_balance'))}</th><td>${payload.checks.balance_sheet_balances ? tr('review_pass') : tr('review_fail')}</td>
          <th>${esc(tr('review_check_cash'))}</th><td>${payload.checks.cash_flow_ties ? tr('review_pass') : tr('review_fail')}</td></tr>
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
    const manYear = q('#review-man-year');
    if (manYear && Array.isArray(session.years) && session.years.length) {
      const reviewedYears = session.years.map(Number);
      if (!manYear.value || !reviewedYears.includes(Number(manYear.value))) {
        manYear.value = String(Math.max(...reviewedYears));
      }
    }
    tag.textContent = statusLabel(session.status);
    tag.dataset.statusCode = session.status;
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
          missing.map(item => `<tr><td>${esc(metricLabel(item.field))}</td><td>${item.fiscal_year || '—'}</td>
            <td>${esc(classificationLabel(item.classification))}</td><td>${esc(missingReasonLabel(item.reason || ''))}</td>
            <td>${esc((item.affected_formulas || []).join(', '))}</td></tr>`).join('')
          + '</tbody></table>'
        : `<div class="muted-box">${esc(tr('review_no_missing'))}</div>`;
    }
    const select = q('#review-supp-filing');
    if (select && state.filings) {
      select.innerHTML = state.filings.map(item => {
        const kind = String(item.kind || '').toLowerCase();
        const kindText = tr(kind) === kind ? item.kind : tr(kind);
        return `<option value="${esc(item.id)}">${item.year} · ${esc(kindText)} · ${esc(item.published_at)}</option>`;
      }).join('');
    }
  }

  function renderQuality() {
    const tag = q('#review-quality-tag');
    const host = q('#review-quality');
    if (!tag || !host) return;
    const quality = state.quality || (state.session && state.session.quality);
    if (!quality) { tag.textContent = '—'; host.innerHTML = ''; return; }
    tag.textContent = codeLabel('review_quality_status_', quality.overall);
    host.innerHTML = `<table><tbody><tr><th>${esc(tr('review_quality_heading'))}</th><th>${esc(tr('review_status'))}</th></tr>` +
      quality.dimensions.map(d => `<tr><td>${esc(codeLabel('review_dimension_', d.dimension))}</td><td>${esc(codeLabel('review_quality_status_', d.status))}</td></tr>`).join('')
      + `</tbody></table><p class="tiny">${esc(qualityNoteLabel(quality.note || ''))}</p>`;
  }

  function renderImpact() {
    const select = q('#review-impact-issue');
    if (!select || !state.session) return;
    if (!select.options.length) {
      select.innerHTML = (state.session.issues || []).map(issue =>
        `<option value="${esc(issue.issue_id)}">${esc(issueTitle(issue) || issue.issue_id)} · ${esc(codeLabel('review_issue_status_', issue.status))}</option>`).join('');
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
      const scope = reviewScope();
      if (!scope.company) throw new Error(tr('external_company') + ' is required');
      state.session = await request('/api/review/sessions', {
        method: 'POST',
        body: JSON.stringify({ company: scope.company, as_of_date: scope.as_of_date || null }),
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
      const filename = `${typeof window.alphaCompanySlug === 'function'
        ? window.alphaCompanySlug(state.session.company) : state.session.company}-review-report.md`;
      if (typeof window.alphaDownload === 'function') {
        window.alphaDownload(`/api/review/sessions/${state.session.session_id}/report`, filename)
          .catch(error => window.toast?.(error.message, true));
        return;
      }
      // Fallback keeps the workspace header on the request (a plain <a> would lose it).
      fetch(`/api/review/sessions/${state.session.session_id}/report`, {
        headers: window.alphaWorkspaceId ? { 'X-Workspace-ID': window.alphaWorkspaceId } : {},
      }).then(async response => {
        if (!response.ok) throw new Error((await response.text()).slice(0, 250));
        const blob = await response.blob();
        const url = URL.createObjectURL(blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = filename;
        document.body.appendChild(link);
        link.click();
        link.remove();
        setTimeout(() => URL.revokeObjectURL(url), 10000);
      }).catch(error => window.toast?.(error.message, true));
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
          unit: (q('#review-man-unit')?.value || '').trim() || null,
          manual_confirmed: !!q('#review-man-confirm')?.checked,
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
  window.alphaRenderReview = render;
  window.alphaReviewState = state;
  // Test hook: render a session payload without touching the backend.
  window.alphaSetReviewSession = session => { state.session = session; render(); };
  document.addEventListener('DOMContentLoaded', () => { wire(); load(); });
})();
