/* Financial Modelling demo: historical three statements, forecast, DCF.
 *
 * Presentation only. Every number comes from GET/POST /api/model/<company>; this
 * module never computes or adjusts a financial figure, it only formats it.
 * Decimals/percent conversion happens on the way in and out of the form.
 */
(function () {
  'use strict';
  const q = window.qs || (s => document.querySelector(s));
  const esc = typeof window.clean === 'function' ? window.clean : (s => String(s ?? ''));
  const tr = typeof window.t === 'function' ? window.t : (k, v) => k;
  const metricLabel = key => {
    const translated = tr('metric_' + key);
    return translated === 'metric_' + key ? String(key || '') : translated;
  };
  const flagLabel = flag => {
    const key = 'model_flag_' + String(flag.code || '').toLowerCase();
    const translated = tr(key);
    return translated === key ? (flag.message || flag.code || '') : translated;
  };

  const state = {
    data: null, scenario: 'base', loading: false, pendingLoad: false, mode: null,
    error: null, session: null,
    wacc: {
      context: null, draft: null, calc: null, applied: null,
      stale: false, loading: false, error: null, requestId: 0,
    },
    fundamentals: {
      data: null, loading: false, error: null, requestId: 0,
      market: { share_price: '', share_price_date: '', shares_outstanding: '', market_cap: '' },
    },
  };

  const bn = v => v == null ? '—' : (v / 1e6).toLocaleString('en-US',
    { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const pct = v => v == null ? '—' : (v * 100).toFixed(2) + '%';
  const money = v => v == null ? '—' : Number(v).toLocaleString('en-US',
    { maximumFractionDigits: 0 });

  const INPUT_ROWS = [
    { key: 'revenue_growth', unit: 'percent' },
    { key: 'gross_margin', unit: 'percent' },
    { key: 'opex_ratio', unit: 'percent' },
    { key: 'taxes_ratio', unit: 'percent' },
    { key: 'other_operating_ratio', unit: 'percent' },
    { key: 'net_finance_ratio', unit: 'percent' },
    { key: 'nonop_ratio', unit: 'percent' },
    { key: 'tax_rate', unit: 'percent' },
    { key: 'ar_days', unit: 'days' },
    { key: 'inv_days', unit: 'days' },
    { key: 'ap_days', unit: 'days' },
    { key: 'capex_ratio', unit: 'percent' },
    { key: 'da_ratio', unit: 'percent' },
    { key: 'payout_ratio', unit: 'percent' },
    { key: 'net_debt_issue', unit: 'cny_thousand' },
  ];
  const Q4_ROWS = [
    { key: 'q4_revenue_growth', unit: 'percent' },
    { key: 'q4_gross_margin', unit: 'percent' },
    { key: 'q4_net_margin', unit: 'percent' },
    { key: 'q4_cfo_margin', unit: 'percent' },
  ];
  const SCALARS = [
    { key: 'wacc', unit: 'percent' },
    { key: 'terminal_growth', unit: 'percent' },
    { key: 'cash_availability_ratio', unit: 'percent' },
    { key: 'shares_outstanding', unit: 'shares' },
  ];
  const INPUT_BY_KEY = Object.fromEntries(
    [...INPUT_ROWS, ...Q4_ROWS].map(row => [row.key, row]));
  const SCALAR_BY_KEY = Object.fromEntries(SCALARS.map(row => [row.key, row]));
  const UNIT_KEY = { percent: 'model_unit_percent', days: 'model_unit_days',
    cny_thousand: 'model_unit_cny_thousand', shares: 'model_unit_shares',
    cny_million: 'model_unit_cny_million', cny_per_share: 'model_unit_cny_per_share',
    ratio: 'model_unit_ratio', decimal: 'model_unit_decimal',
    multiple: 'model_unit_multiple', thousand_shares: 'model_unit_thousand_shares',
    cny_per_10_shares: 'model_unit_cny_per_10_shares' };
  const inputStep = unit => unit === 'percent' ? '0.01'
    : unit === 'cny_thousand' ? '1000' : '1';
  const parseUnit = (unit, raw) => unit === 'percent' ? raw / 100 : raw;
  const displayUnit = (unit, value) => value == null ? ''
    : unit === 'percent' ? (value * 100).toFixed(2)
    : Number(value).toLocaleString('en-US', { maximumFractionDigits: 6 });
  const unitLabel = unit => tr(UNIT_KEY[String(unit || '').toLowerCase()]
    || 'model_unit_decimal');
  const language = () => (document.documentElement.lang || 'en')
    .toLowerCase().startsWith('zh') ? 'zh' : 'en';
  const inputLabel = row => tr('model_' + row.key) === 'model_' + row.key
    ? row.key : tr('model_' + row.key);

  function show(node, html) {
    if (node) { node.innerHTML = html; node.classList.remove('hidden'); }
  }

  const currentMode = () => window.alphaModelMode || 'uploaded';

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

  async function load(force) {
    const requestedMode = currentMode();
    if (state.loading) {
      if (force || state.mode !== requestedMode) state.pendingLoad = true;
      return;
    }
    if (state.data && !force && state.mode === requestedMode) { render(); return; }
    state.loading = true;
    state.mode = requestedMode;
    state.error = null;
    // A standalone preview is not the reviewed dataset. Clear the old binding so
    // the AI panel can never reuse a review session from another data scope.
    state.session = null;
    window.alphaModelDataset = null;
    const sessionHint = q('#model-session-hint');
    if (sessionHint) sessionHint.classList.add('hidden');
    try {
      state.data = await request(window.alphaModelBase() + '?mode=' + requestedMode);
    } catch (error) {
      state.error = error.message;
    } finally {
      state.loading = false;
      if (state.pendingLoad) {
        state.pendingLoad = false;
        setTimeout(() => load(true), 0);
      }
    }
    render();
    resetWaccForNewPage();
    resetFundamentalsForNewPage();
    window.alphaSetAiAssisted?.(false);
    window.alphaResetAiState?.();
  }

  function renderChecks() {
    const host = q('#model-checks');
    const badge = q('#model-check-badge');
    if (!host) return;
    if (state.error) {
      host.className = 'muted-box';
      host.innerHTML = esc(tr('model_load_failed', { error: state.error }));
      if (badge) badge.textContent = tr('model_error');
      return;
    }
    if (!state.data || !state.data.checks) {
      host.className = 'muted-box';
      host.innerHTML = state.error
        ? esc(tr('model_load_failed', { error: state.error }))
        : esc(tr('model_loading'));
      if (badge) badge.textContent = state.error ? tr('model_error') : '—';
      return;
    }
    const d = state.data;
    const checks = d.checks || {};
    const ok = checks.balance_sheet_balances && checks.cash_flow_ties;
    host.className = 'muted-box';
    host.innerHTML = [
      `${esc(tr('model_balance'))}: <b>${checks.balance_sheet_balances ? esc(tr('model_pass')) : esc(tr('model_fail'))}</b>`,
      `(${esc(tr('model_residual'))} ${money(checks.max_balance_residual)})`,
      ` · ${esc(tr('model_cashflow'))}: <b>${checks.cash_flow_ties ? esc(tr('model_pass')) : esc(tr('model_fail'))}</b>`,
      `(${esc(tr('model_residual'))} ${money(checks.max_cash_flow_residual)})`,
      ` · ${esc(tr('model_coverage'))}: ${d.coverage && d.coverage.all_available ? esc(tr('model_complete')) : esc(tr('model_missing')) + ' ' + ((d.coverage && d.coverage.missing_anywhere) || []).join(', ')}`,
    ].join(' ');
    if (badge) badge.textContent = ok ? tr('model_pass') : tr('model_fail');
  }

  function renderAssumptions() {
    const host = q('#model-assumptions');
    if (!host || !state.data) return;
    const a = state.data.assumptions || {};
    const years = state.data.forecast_years || [];
    const cards = INPUT_ROWS.map(row => {
      const values = a[row.key] || {};
      const cells = years.map(year => {
        const value = values[year];
        return `<label class="assumption-cell">
          <span class="assumption-year">${year}</span>
          <input type="number" step="${inputStep(row.unit)}"
            data-key="${row.key}" data-year="${year}" data-unit="${row.unit}"
            value="${value == null ? '' : displayUnit(row.unit, value)}">
        </label>`;
      }).join('');
      return `<div class="assumption-card">
        <div class="assumption-label">${esc(inputLabel(row))} (${esc(unitLabel(row.unit))})</div>
        <div class="assumption-cells">${cells}</div>
      </div>`;
    });
    const anchorMode = (state.data.anchor && state.data.anchor.mode) || '';
    const showQ4 = anchorMode === 'QUARTERLY' || Q4_ROWS.some(row => a[row.key] != null);
    const q4Cards = showQ4 ? Q4_ROWS.map(row => {
      const value = a[row.key];
      return `<div class="assumption-card">
        <div class="assumption-label">${esc(inputLabel(row))} (${esc(unitLabel(row.unit))})</div>
        <div class="assumption-cells">
          <label class="assumption-cell">
            <span class="assumption-year">${esc(tr('model_q4'))}</span>
            <input type="number" step="${inputStep(row.unit)}" data-q4="${row.key}"
              data-unit="${row.unit}" value="${value == null ? '' : displayUnit(row.unit, value)}">
          </label>
        </div>
      </div>`;
    }).join('') : '';
    const scalarCards = SCALARS.map(scalar => {
      const value = a[scalar.key];
      return `<div class="assumption-card">
        <div class="assumption-label">${esc(inputLabel(scalar))} (${esc(unitLabel(scalar.unit))})</div>
        <div class="assumption-cells">
          <label class="assumption-cell">
            <span class="assumption-year">${esc(tr('model_value'))}</span>
            <input type="number" step="${inputStep(scalar.unit)}" data-scalar="${scalar.key}"
              data-unit="${scalar.unit}" value="${value == null ? '' : displayUnit(scalar.unit, value)}">
          </label>
        </div>
      </div>`;
    }).join('');
    host.innerHTML = `<div class="assumption-grid">${cards.join('')}</div>`
      + (q4Cards ? `<div class="assumption-grid">${q4Cards}</div>` : '')
      + `<div class="assumption-grid assumption-grid-scalars">${scalarCards}</div>`
      + `<p class="tiny">${esc(tr('model_assumption_note'))}</p>`
      + `<p class="tiny">${esc(tr('model_assumption_units_note'))}</p>`;
    renderDriverDefinitions();
  }

  function renderDriverDefinitions() {
    const host = q('#model-driver-definitions');
    if (!host || !state.data) return;
    const definitions = state.data.driver_definitions || {};
    const zh = language() === 'zh';
    const rows = Object.entries(definitions).map(([key, item]) => {
      const bounds = Array.isArray(item.bounds) ? item.bounds : [];
      const modelBounds = Array.isArray(item.model_bounds) ? item.model_bounds : [];
      return `<tr>
        <td>${esc(inputLabel({ key }))}<br><code>${esc(key)}</code></td>
        <td><code>${esc(item.formula || '—')}</code></td>
        <td>${esc(unitLabel(item.unit))}</td>
        <td>${esc(bounds.length ? JSON.stringify(bounds) : '—')}</td>
        <td>${esc(modelBounds.length ? JSON.stringify(modelBounds) : '—')}</td>
        <td>${esc((zh ? item.definition_zh : item.definition_en) || '—')}</td>
      </tr>`;
    }).join('');
    host.innerHTML = `<details>
      <summary>${esc(tr('model_driver_definitions_heading'))}</summary>
      <p class="tiny">${esc(tr('model_driver_definitions_note'))}</p>
      <div class="table-scroll"><table><thead><tr>
        <th>${esc(tr('model_driver'))}</th><th>${esc(tr('model_formula'))}</th>
        <th>${esc(tr('model_unit'))}</th><th>${esc(tr('model_ai_range'))}</th>
        <th>${esc(tr('model_edit_range'))}</th><th>${esc(tr('model_definition'))}</th>
      </tr></thead><tbody>${rows}</tbody></table></div></details>`;
  }

  function renderScenarioButtons() {
    const host = q('#model-scenarios');
    if (!host || !state.data) return;
    host.innerHTML = ['base', 'bull', 'bear'].map(name => `
      <button class="outline small ${state.scenario === name ? 'active' : ''}"
        data-scenario="${name}">${esc(tr('model_scenario_' + name))}</button>`).join(' ');
    [...host.querySelectorAll('[data-scenario]')].forEach(button => {
      button.onclick = () => { state.scenario = button.dataset.scenario; render(); };
    });
  }

  const HISTORY_ROWS = [
    ['revenue', 'Revenue'], ['cogs', 'Cost of sales'],
    ['operating_profit', 'Operating profit'], ['net_profit', 'Net profit'],
    ['cash', 'Cash'], ['accounts_receivable', 'Receivables'], ['inventory', 'Inventory'],
    ['accounts_payable', 'Payables'], ['total_assets', 'Total assets'],
    ['total_liabilities', 'Total liabilities'], ['total_equity', 'Total equity'],
    ['cfo', 'CFO'], ['cfi', 'CFI'], ['cff', 'CFF'], ['capex', 'CapEx'], ['da', 'D&A'],
  ];

  function renderCashBasis() {
    const host = q('#model-cash-basis');
    if (!host || !state.data) return;
    const basis = state.data.cash_basis || { rows: [] };
    const rows = (basis.rows || []).map(row => `<tr><td>${row.year}</td>` +
      `<td>${bn(row.monetary_funds)}</td><td>${bn(row.cash_equivalents)}</td>` +
      `<td>${bn(row.difference)}</td></tr>`).join('');
    host.innerHTML = `<p class="tiny">${esc(tr('model_note_basis'))}</p>
      <table><tbody><tr><th>${esc(tr('model_year'))}</th><th>${esc(tr('model_monetary'))}</th>
      <th>${esc(tr('model_cce'))}</th><th>${esc(tr('model_basis_gap'))}</th></tr>${rows}</tbody></table>
      <p class="tiny">${esc(tr('model_basis_base'))}: ${bn(basis.gap)} (${basis.base_year})</p>`;
  }

  function renderLiabilities() {
    const host = q('#model-liabilities');
    if (!host || !state.data) return;
    const info = state.data.liability_classification || {};
    const byYear = (state.data.historical && state.data.historical.liability_classification) || {};
    const base = byYear[String(info.base_year)] || byYear[info.base_year] || {};
    const list = (items, labels) => Object.entries(items || {})
      .filter(([, value]) => value != null)
      .map(([key, value]) => `<li>${esc(metricLabel(key))}: <b>${bn(value)}</b></li>`)
      .join('');
    host.innerHTML = `<p class="tiny">${esc(tr('model_note_liability'))}</p>
      <div class="two-col tight">
        <div><h4>${esc(tr('model_operating_liab'))}: ${bn(info.operating_other)}</h4>
          <ul class="tiny">${list(base.operating_other_items)}</ul></div>
        <div><h4>${esc(tr('model_debt'))}: ${bn(info.debt)}</h4>
          <ul class="tiny">${list(base.debt_items)}</ul></div>
      </div>
      <div><h4>${esc(tr('model_unclassified_liab'))}: ${bn(info.unclassified)}
        (${pct(info.unclassified_ratio)} ${esc(tr('model_of_revenue'))})</h4>
        <ul class="tiny">${list(base.unclassified_items)}</ul></div>`;
  }

  function renderRestatement() {
    const host = q('#model-restatement');
    if (!host || !state.data) return;
    const report = state.data.restatement || { rows: [] };
    const rows = (report.rows || []).map(row => row.differences.length
      ? row.differences.map(diff => `<tr><td>${row.year} → ${row.comparative_in}</td>` +
        `<td>${esc(metricLabel(diff.field || diff.label))}</td><td>${bn(diff.original)}</td>` +
        `<td>${bn(diff.comparative)}</td><td>${bn(diff.difference)}</td></tr>`).join('')
      : `<tr><td>${row.year} → ${row.comparative_in}</td><td colspan="4">${esc(tr('model_no_restatement'))}</td></tr>`).join('');
    host.innerHTML = `<p class="tiny">${esc(tr('model_note_restatement'))}</p>
      <table><tbody><tr><th>${esc(tr('model_year'))}</th><th>${esc(tr('model_item'))}</th>
      <th>${esc(tr('model_original'))}</th><th>${esc(tr('model_comparative'))}</th>
      <th>${esc(tr('model_difference'))}</th></tr>${rows}</tbody></table>`;
  }

  function renderLimitations() {
    const host = q('#model-limitations');
    if (!host || !state.data) return;
    host.innerHTML = `<ul class="tiny">` +
      (state.data.limitations || []).map((item, index) => {
        const key = 'model_limitation_' + index;
        const translated = tr(key);
        return `<li>${esc(translated === key ? item : translated)}</li>`;
      }).join('') + '</ul>';
  }

  function renderAnchor() {
    const data = state.data;
    const ctx = (data && data.model_context) || {};
    const bound = !!(state.session || window.alphaModelDataset);
    const reviewed = !!ctx.reviewed || bound;
    const preview = !!ctx.preview;
    const demoBadge = q('#model-demo-badge');
    if (demoBadge) {
      demoBadge.textContent = preview ? tr('model_preview_badge')
        : reviewed ? tr('model_review_bound') : tr('model_demo_badge');
      demoBadge.classList.toggle('warn', preview || (!reviewed && !bound));
    }
    const source = ctx.model_source || (
      data && data.assumptions_source === 'AI_ASSISTED' ? 'AI_ASSISTED' : 'TRADITIONAL');
    const baseSource = ctx.base_model_source || 'TRADITIONAL';
    const sourceBadge = q('#model-source-badge');
    if (sourceBadge) {
      sourceBadge.textContent = source === 'AI_ASSISTED'
        ? tr('model_source_ai_assisted')
        : source === 'WHAT_IF'
          ? tr('model_source_what_if') + ' · ' + tr('model_base_' + baseSource.toLowerCase())
          : tr('model_source_traditional');
      sourceBadge.classList.toggle('warn', source === 'WHAT_IF');
    }
    const formalBadge = q('#model-formal-badge');
    if (formalBadge) {
      formalBadge.textContent = ctx.what_if ? tr('model_formal_what_if')
        : ctx.formal ? tr('model_formal_label') : tr('model_preview_badge');
      formalBadge.classList.toggle('warn', !ctx.formal);
    }
    const contextTag = q('#model-context-tag');
    if (contextTag) {
      contextTag.textContent = ctx.context_hash
        ? tr('model_context_tag', { hash: String(ctx.context_hash).slice(0, 8) })
        : '—';
    }
    const sessionHint = q('#model-session-hint');
    if (sessionHint) {
      let text = '';
      if (preview) text = tr('model_preview_hint');
      else if (reviewed) {
        const version = ctx.data_version
          || (window.alphaModelDataset && window.alphaModelDataset.data_version)
          || (state.session && state.session.data_version) || '—';
        text = tr('model_review_bound_hint', { version });
      }
      if (ctx.what_if) {
        text = [text, tr('model_what_if_hint')].filter(Boolean).join(' · ');
      }
      sessionHint.textContent = text;
      sessionHint.classList.toggle('hidden', !text);
    }
    if (!data) return;
    const rangeTag = q('#model-range-tag');
    if (rangeTag) {
      const historyYears = data.history_years || [];
      const forecastYears = data.forecast_years || [];
      const history = historyYears.length
        ? `${historyYears[0]}–${historyYears[historyYears.length - 1]}` : '';
      const forecast = forecastYears.length
        ? `${forecastYears[0]}–${forecastYears[forecastYears.length - 1]}` : '';
      const company = data.company
        ? (data.company_name && data.company_name !== data.company
          ? `${data.company_name} (${data.company})` : data.company) : '';
      const years = [history, forecast].filter(Boolean).join(' → ');
      rangeTag.textContent = [company, years].filter(Boolean).join(' · ');
    }
    if (!data.anchor) return;
    const anchor = data.anchor;
    const modeBadge = q('#model-mode-badge');
    if (modeBadge) {
      modeBadge.textContent = tr(data.mode === 'fixed_demo'
        ? 'model_mode_demo_badge' : 'model_mode_upload_badge');
    }
    const bar = q('#model-anchor-bar');
    const tag = q('#model-anchor-tag');
    if (tag) {
      const modeKey = 'model_anchor_mode_' + String(anchor.mode || '').toLowerCase();
      const translated = tr(modeKey);
      tag.textContent = translated === modeKey
        ? (anchor.mode || anchor.status || '') : translated;
    }
    if (bar) {
      const items = [
        ['model_latest_actual', anchor.latest_actual_period || '—'],
        ['model_published', anchor.filing_published_at || '—'],
        ['model_as_of', anchor.research_as_of || '—'],
        ['model_forecast_start', anchor.forecast_start || '—'],
        ['model_valuation_date', anchor.valuation_date || '—'],
      ];
      bar.innerHTML = items.map(([key, value]) =>
        `<div class="anchor-item"><span class="anchor-label">${esc(tr(key))}</span>
         <strong>${esc(value)}</strong></div>`).join('');
    }
    const host = q('#model-anchor-year');
    const year = data.anchor_year;
    if (host) {
      if (!year) {
        host.innerHTML = '';
      } else {
        const status = (year.value_status || {});
        const metrics = ['revenue', 'net_profit', 'cfo', 'capex'];
        host.innerHTML = `<table><thead><tr><th>${esc(year.fiscal_year)}</th>
          <th>${esc(tr('model_ytd_actual'))}</th><th>${esc(tr('model_q4_estimate'))}</th>
          <th>${esc(tr('model_fy_composed'))}</th></tr></thead><tbody>` +
          metrics.map(key => `<tr><td>${esc(metricLabel(key))}</td>
            <td>${bn(year.ytd_values[key])}</td>
            <td>${bn(year.q4_estimate[key])}</td>
            <td><strong>${bn(year.fy_values[key])}</strong></td></tr>`).join('')
          + `</tbody></table>
          <p class="tiny">${esc(tr('model_status_note'))}</p>
          <p class="tiny">${esc(status.revenue ? JSON.stringify(status.revenue) : '')}</p>`;
      }
    }
    const flags = q('#model-flags');
    if (flags) {
      const list = data.quality_flags || [];
      if (list.length) {
        flags.innerHTML = `<strong>${esc(tr('model_flags_heading'))}</strong><ul>` +
          list.map(flag => `<li><span class="mini-tag ${flag.severity === 'ATTENTION'
            ? 'warn' : ''}">${esc(flag.code)}</span> ${esc(flagLabel(flag))}</li>`).join('')
          + `</ul>`;
        flags.classList.remove('hidden');
      } else {
        flags.classList.add('hidden');
      }
    }
  }

  function renderHistory() {
    const body = q('#model-history tbody');
    if (!body || !state.data) return;
    const statements = state.data.historical.statements;
    const years = state.data.history_years;
    const head = `<tr><th>${esc(tr('model_item'))}</th>${years.map(y => `<th>${y}</th>`).join('')}</tr>`;
    const rows = HISTORY_ROWS.map(([key, label]) => {
      const cells = years.map(year => {
        const payload = statements[String(year)] || statements[year] || {};
        const value = (payload.values || {})[key];
        const meta = (payload.fields || {})[key];
        const title = meta ? `${tr('model_pdf_page', { page: meta.page })} · ${meta.source_id || ''} · ${meta.published_at}` : '';
        return `<td title="${esc(title)}">${key === 'cogs' || key === 'capex' ? bn(Math.abs(value)) : bn(value)}</td>`;
      }).join('');
      return `<tr><td>${esc(metricLabel(key))}</td>${cells}</tr>`;
    }).join('');
    body.innerHTML = head + rows;
  }

  function renderForecast() {
    const body = q('#model-forecast tbody');
    const tag = q('#model-forecast-tag');
    if (!body || !state.data) return;
    const payload = state.data.scenarios[state.scenario];
    if (!payload || !payload.years || !payload.years.length) {
      body.innerHTML = `<tr><td>${esc(tr('model_no_forecast'))}</td></tr>`;
      return;
    }
    const years = payload.years.map(y => y.year);
    if (tag) tag.textContent = tr('model_scenario_' + state.scenario).toUpperCase();
    const head = `<tr><th>${esc(tr('model_item'))}</th>${years.map(y => `<th>${y}</th>`).join('')}</tr>`;
    // [section, key, label, isForecastAssumption]
    const groups = [
      [tr('model_section_income'), [
        ['income_statement', 'revenue', 'Revenue', true],
        ['income_statement', 'cogs', 'Cost of sales', true],
        ['income_statement', 'gross_profit', 'Gross profit', false],
        ['income_statement', 'opex', 'Operating expenses', true],
        ['income_statement', 'ebit_core', 'EBIT (core)', false],
        ['income_statement', 'net_finance', 'Net finance income', true],
        ['income_statement', 'pbt', 'Profit before tax', false],
        ['income_statement', 'income_tax', 'Tax', true],
        ['income_statement', 'net_profit', 'Net profit', false],
      ]],
      [tr('model_section_balance'), [
        ['balance_sheet', 'monetary_funds', 'Monetary funds', false],
        ['balance_sheet', 'cash_equivalents', 'Cash and cash equivalents', false],
        ['balance_sheet', 'accounts_receivable', 'Receivables', true],
        ['balance_sheet', 'inventory', 'Inventory', true],
        ['balance_sheet', 'other_assets', 'Other assets', true],
        ['balance_sheet', 'total_assets', 'Total assets', false],
        ['balance_sheet', 'accounts_payable', 'Payables', true],
        ['balance_sheet', 'operating_other_liabilities', 'Operating other liabilities', true],
        ['balance_sheet', 'debt', 'Debt (incl. leases)', true],
        ['balance_sheet', 'unclassified_liabilities', 'Unclassified liabilities (held flat)', true],
        ['balance_sheet', 'total_liabilities', 'Total liabilities', false],
        ['balance_sheet', 'equity', 'Equity', false],
      ]],
      [tr('model_section_operating'), [
        ['cash_flow', 'net_profit', 'Net profit', false],
        ['cash_flow', 'da', 'Add: D&A', true],
        ['cash_flow', 'delta_ar', 'Less: increase in receivables', true],
        ['cash_flow', 'delta_inventory', 'Less: increase in inventory', true],
        ['cash_flow', 'delta_ap', 'Add: increase in payables', true],
        ['cash_flow', 'delta_operating_other_liabilities', 'Add: increase in operating other liabilities', true],
        ['cash_flow', 'cfo', 'Operating cash flow (CFO)', false],
      ]],
      [tr('model_section_investing_financing'), [
        ['cash_flow', 'capex', 'CapEx (cash outflow)', true],
        ['cash_flow', 'cfi', 'Investing cash flow (CFI)', false],
        ['cash_flow', 'debt_change', 'Net debt issued', true],
        ['cash_flow', 'dividends', 'Dividends paid', true],
        ['cash_flow', 'cff', 'Financing cash flow (CFF)', false],
        ['cash_flow', 'unclassified_liability_change', 'Unclassified liability change (not operating)', false],
        ['cash_flow', 'net_change', 'Net change in cash equivalents', false],
        ['cash_flow', 'cash_equivalents_begin', 'Cash equivalents, beginning', false],
        ['cash_flow', 'cash_equivalents_end', 'Cash equivalents, ending', false],
      ]],
    ];
    let html = head;
    for (const [title, rows] of groups) {
      html += `<tr><td colspan="${years.length + 1}"><b>${esc(title)}</b></td></tr>`;
      for (const [section, key, label, assumption] of rows) {
        html += `<tr><td>${esc(metricLabel(key))}${assumption ? ' <span class="mini-tag">A</span>' : ''}</td>` +
          payload.years.map(year => `<td>${bn(year[section][key])}</td>`).join('') + '</tr>';
      }
    }
    html += `<tr><td><b>${esc(tr('model_cfo_recheck'))}</b></td>` +
      payload.years.map(year => {
        const cf = year.cash_flow;
        const total = cf.net_profit + cf.da + cf.delta_ar + cf.delta_inventory
          + cf.delta_ap + cf.delta_operating_other_liabilities;
        return `<td>${bn(total)} / ${bn(cf.cfo)}</td>`;
      }).join('') + '</tr>';
    html += `<tr><td><b>${esc(tr('model_check_row'))}</b></td>` +
      payload.years.map(year => `<td>${money(year.checks.balance_residual)} / ${money(year.checks.cash_flow_residual)}</td>`).join('') + '</tr>';
    html += `<tr><td colspan="${years.length + 1}"><small>${esc(tr('model_assumption_legend'))}</small></td></tr>`;
    body.innerHTML = html;
  }

  function renderDcf() {
    const host = q('#model-dcf');
    if (!host || !state.data) return;
    const d = state.data.valuation;
    if (d.error) {
      const match = String(d.error).match(/non-finite FCFF input in (\d{4})/);
      const debtNonfinite = String(d.error).match(/non-finite net debt issuance in (\d{4})/);
      const debtNegative = String(d.error).match(/net debt issuance makes interest-bearing debt negative in (\d{4})/);
      const errorKey = match ? 'model_error_nonfinite_fcff'
        : debtNonfinite ? 'model_error_net_debt_nonfinite'
        : debtNegative ? 'model_error_net_debt_negative'
        : String(d.error).startsWith('base year revenue is zero') ? 'model_error_base_revenue'
        : ({
        'WACC must be positive': 'model_error_wacc_positive',
        'WACC must exceed terminal growth': 'model_error_wacc_growth',
        'Terminal FCFF must be positive and finite for Gordon growth': 'model_error_terminal_fcff',
        'non-finite DCF output': 'model_error_nonfinite_dcf',
        'Enterprise value must be positive': 'model_error_ev_positive',
        'base-year monetary funds and cash equivalents are required': 'model_error_base_cash',
        'cash_availability_ratio must be between 0 and 1': 'model_error_cash_ratio',
        'base-year interest-bearing debt is required': 'model_error_base_debt',
        'shares_outstanding must be positive and finite': 'model_error_shares',
        'non-finite equity value': 'model_error_nonfinite_equity',
        'base year incomplete': 'model_error_base_incomplete',
        'forecast assumptions incomplete': 'model_error_assumptions_incomplete',
        'no forecast years': 'model_error_no_forecast',
      })[d.error];
      const year = match ? match[1] : debtNonfinite ? debtNonfinite[1]
        : debtNegative ? debtNegative[1] : '';
      host.innerHTML = esc(errorKey ? tr(errorKey, { year }) : d.error);
      return;
    }
    const waccBasis = (state.data.model_context && state.data.model_context.wacc_basis) || {};
    const waccMethod = waccBasis.method || 'manual';
    const cashRatio = (state.data.assumptions || {}).cash_availability_ratio;
    host.innerHTML = `
      <div class="two-col tight">
        <div>
          <p>WACC <b>${pct(d.wacc)}</b> · ${esc(tr('model_wacc_method'))}: <b>${esc(tr('wacc_mode_' + waccMethod))}</b> · ${esc(tr('model_terminal_growth'))} <b>${pct(d.terminal_growth)}</b></p>
          <p>${esc(tr('model_pv_explicit'))}: <b>${bn(d.sum_pv_fcff)}</b> · ${esc(tr('model_pv_terminal'))}: <b>${bn(d.pv_terminal_value)}</b> (${pct(d.terminal_value_share)} ${esc(tr('model_of_ev'))})</p>
          <p>${esc(tr('model_ev'))}: <b>${bn(d.enterprise_value)}</b> · ${esc(tr('model_net_debt'))}: <b>${bn(d.net_debt)}</b></p>
          <p>${esc(tr('model_nci'))}: <b>${bn(d.nci)}</b> · ${esc(tr('model_nci_deducted'))}: <b>${d.nci_deducted ? esc(tr('model_yes')) : esc(tr('model_no'))}</b></p>
          <p>${esc(tr('model_available_cash'))}: <b>${bn(d.available_cash)}</b> · ${esc(tr('model_cash_availability_ratio'))}: <b>${pct(cashRatio)}</b></p>
          <p>${esc(tr('model_equity'))}: <b>${bn(d.equity_value)}</b> · ${esc(tr('model_per_share'))}: <b>${d.value_per_share_cny == null ? '—' : d.value_per_share_cny.toFixed(2)} ${esc(tr('model_cny'))}</b></p>
          <p class="tiny">${esc(tr('model_tax'))}: ${(d.forecast || []).map(row => `${row.year} ${pct(row.tax_rate)}`).join(' · ') || '—'}</p>
        </div>
        <div>
          <table><tbody>
            <tr><th>${esc(tr('model_year'))}</th><th>${esc(tr('model_fcff'))}</th><th>${esc(tr('model_pv'))}</th></tr>
            ${d.forecast.map(row => `<tr><td>${row.year}</td><td>${bn(row.fcff)}</td><td>${bn(row.pv_fcff)}</td></tr>`).join('')}
          </tbody></table>
        </div>
      </div>
      <p class="tiny">${esc(tr('model_note_dcf'))}</p>
      <p class="tiny">${esc(tr(waccMethod === 'capm' ? 'model_wacc_capm_note' : 'model_wacc_manual_note'))}</p>`;
  }

  function renderSensitivity() {
    const body = q('#model-sensitivity tbody');
    if (!body || !state.data) return;
    const s = state.data.sensitivity || {};
    const axes = s.wacc_axis || [];
    const growths = s.growth_axis || [];
    const grid = s.grid || [];
    const current = s.current || {};
    if (!axes.length || !growths.length) { body.innerHTML = ''; return; }
    const head = `<tr><th>${esc(tr('model_wacc_g'))}</th>${growths.map((g, index) =>
      `<th class="${current.growth_index === index ? 'sensitivity-current' : ''}">${pct(g)}</th>`).join('')}</tr>`;
    const rows = grid.map((row, index) => `<tr><th class="${current.wacc_index === index ? 'sensitivity-current' : ''}">${pct(axes[index])}</th>` +
      row.map((cell, column) => {
        const isCurrent = current.wacc_index === index && current.growth_index === column;
        const value = cell.value_per_share_cny == null ? 'N/A' : cell.value_per_share_cny.toFixed(2);
        return `<td class="${isCurrent ? 'sensitivity-current' : ''}" title="${esc(cell.error || '')}">${value}</td>`;
      }).join('') + '</tr>').join('');
    body.innerHTML = head + rows;
  }

  function currentSessionId() {
    return (window.alphaModelDataset && window.alphaModelDataset.session_id)
      || (state.session && state.session.session_id)
      || (state.data && state.data.model_context
        && state.data.model_context.review_session_id) || null;
  }

  function currentAsOf() {
    return (state.data && state.data.model_context
      && state.data.model_context.research_pit)
      || (window.alphaModelDataset && window.alphaModelDataset.as_of_date)
      || (state.session && state.session.as_of_date) || null;
  }

  function currentExecution() {
    const ctx = (state.data && state.data.model_context) || {};
    return window.alphaAiExecution?.()
      || (ctx.ai_info && ctx.ai_info.execution_mode) || 'live_api';
  }

  function modelBaseSource() {
    const ctx = (state.data && state.data.model_context) || {};
    if (ctx.model_source === 'AI_ASSISTED') return 'AI_ASSISTED';
    if (ctx.model_source === 'WHAT_IF' && ctx.base_model_source === 'AI_ASSISTED') {
      return 'AI_ASSISTED';
    }
    return 'TRADITIONAL';
  }

  function currentAppliedBasis() {
    return (state.data && state.data.model_context
      && state.data.model_context.wacc_basis) || null;
  }

  const waccPct = value => value == null || !Number.isFinite(Number(value)) ? ''
    : String(+(Number(value) * 100).toFixed(6));
  const waccRaw = value => value == null ? '' : String(value);
  const waccDate = value => value ? String(value) : '';

  function waccDraftFromBasis(context, applied) {
    const ctx = context || {};
    const reviewed = ctx.reviewed_data || {};
    const baseBasis = ctx.base_wacc_basis || {};
    const basis = applied || baseBasis || {};
    const method = basis.method || basis.mode || 'manual';
    const capmBasis = method === 'capm' ? basis
      : ((baseBasis.method || baseBasis.mode) === 'capm' ? baseBasis : {});
    const inputs = capmBasis.inputs || {};
    const sources = capmBasis.sources || {};
    const dates = capmBasis.dates || {};
    const assumptions = (state.data && state.data.assumptions) || {};
    const tax = reviewed.tax_rate || {};
    const debt = reviewed.interest_bearing_debt || {};
    const shares = reviewed.shares_outstanding || {};
    const formWacc = mainScalarValue('wacc');
    const formGrowth = mainScalarValue('terminal_growth');
    return {
      mode: method,
      terminal_growth: waccPct(formGrowth != null ? formGrowth / 100
        : (assumptions.terminal_growth ?? basis.terminal_growth)),
      manual_wacc: waccPct(formWacc != null ? formWacc / 100
        : (assumptions.wacc ?? basis.wacc)),
      risk_free_rate: waccPct(inputs.risk_free_rate),
      risk_free_rate_date: waccDate(inputs.risk_free_rate_date || dates.risk_free_rate),
      risk_free_rate_source: String(sources.risk_free_rate || ''),
      beta: waccRaw(inputs.beta),
      beta_date: waccDate(inputs.beta_date || dates.beta),
      beta_source: String(sources.beta || ''),
      equity_risk_premium: waccPct(inputs.equity_risk_premium),
      equity_risk_premium_date: waccDate(inputs.equity_risk_premium_date
        || dates.equity_risk_premium),
      equity_risk_premium_source: String(sources.equity_risk_premium || ''),
      pre_tax_cost_of_debt: waccPct(inputs.pre_tax_cost_of_debt),
      pre_tax_cost_of_debt_date: waccDate(inputs.pre_tax_cost_of_debt_date
        || dates.pre_tax_cost_of_debt),
      pre_tax_cost_of_debt_source: String(sources.pre_tax_cost_of_debt || ''),
      market_data_source: String(inputs.market_data_source
        || sources.market_data_source || ''),
      use_reviewed_tax_rate: inputs.use_reviewed_tax_rate !== undefined
        ? !!inputs.use_reviewed_tax_rate : !!tax.available,
      tax_rate: waccPct(inputs.tax_rate ?? (tax.available ? tax.value : null)),
      tax_rate_date: waccDate(inputs.tax_rate_date || dates.tax_rate
        || (tax.available ? tax.date : '')),
      use_reviewed_debt: inputs.use_reviewed_debt !== undefined
        ? !!inputs.use_reviewed_debt : !!debt.available,
      interest_bearing_debt: waccRaw(inputs.interest_bearing_debt
        ?? (debt.available ? debt.value : null)),
      debt_date: waccDate(inputs.debt_date || dates.interest_bearing_debt
        || (debt.available ? debt.date : '')),
      use_reviewed_shares: inputs.use_reviewed_shares !== undefined
        ? !!inputs.use_reviewed_shares : !!shares.available,
      shares_outstanding: waccRaw(inputs.shares_outstanding
        ?? (shares.available ? shares.value : null)),
      shares_date: waccDate(inputs.shares_date || dates.shares_outstanding
        || (shares.available ? shares.date : '')),
      share_price: waccRaw(inputs.share_price),
      share_price_date: waccDate(inputs.share_price_date || dates.share_price),
      share_price_source: String(sources.share_price || ''),
      equity_value_mode: inputs.equity_value_mode || 'price_times_shares',
    };
  }

  function setMainScalar(key, percentValue) {
    const input = document.querySelector(`#model-assumptions [data-scalar="${key}"]`);
    if (input) input.value = String(percentValue);
  }

  function mainScalarValue(key) {
    const input = document.querySelector(`#model-assumptions [data-scalar="${key}"]`);
    if (!input || input.value === '') return null;
    const value = Number(input.value);
    return Number.isFinite(value) ? value : null;
  }

  function captureWaccDraft() {
    if (!state.wacc.draft) return;
    const host = q('#model-wacc');
    if (!host) return;
    for (const input of host.querySelectorAll('[data-wacc]')) {
      state.wacc.draft[input.dataset.wacc] = input.type === 'checkbox'
        ? input.checked : input.value;
    }
  }

  function waccDraftFromDom() {
    if (state.wacc.draft) captureWaccDraft();
    return state.wacc.draft;
  }

  function waccPayload() {
    const d = waccDraftFromDom() || {};
    const num = value => {
      if (value === '' || value == null) return null;
      const parsed = Number(value);
      return Number.isFinite(parsed) ? parsed : null;
    };
    const decimal = value => {
      const parsed = num(value);
      return parsed == null ? null : parsed / 100;
    };
    const text = value => value == null || value === '' ? null : String(value);
    return {
      mode: d.mode === 'capm' ? 'capm' : 'manual',
      manual_wacc: decimal(d.manual_wacc),
      terminal_growth: decimal(d.terminal_growth),
      risk_free_rate: decimal(d.risk_free_rate),
      risk_free_rate_date: text(d.risk_free_rate_date),
      risk_free_rate_source: text(d.risk_free_rate_source),
      beta: num(d.beta),
      beta_date: text(d.beta_date),
      beta_source: text(d.beta_source),
      equity_risk_premium: decimal(d.equity_risk_premium),
      equity_risk_premium_date: text(d.equity_risk_premium_date),
      equity_risk_premium_source: text(d.equity_risk_premium_source),
      pre_tax_cost_of_debt: decimal(d.pre_tax_cost_of_debt),
      pre_tax_cost_of_debt_date: text(d.pre_tax_cost_of_debt_date),
      pre_tax_cost_of_debt_source: text(d.pre_tax_cost_of_debt_source),
      market_data_source: d.market_data_source || '',
      use_reviewed_tax_rate: !!d.use_reviewed_tax_rate,
      tax_rate: decimal(d.tax_rate),
      tax_rate_date: text(d.tax_rate_date),
      use_reviewed_debt: !!d.use_reviewed_debt,
      interest_bearing_debt: num(d.interest_bearing_debt),
      debt_date: text(d.debt_date),
      use_reviewed_shares: !!d.use_reviewed_shares,
      shares_outstanding: num(d.shares_outstanding),
      shares_date: text(d.shares_date),
      share_price: num(d.share_price),
      share_price_date: text(d.share_price_date),
      share_price_source: text(d.share_price_source),
      equity_value_mode: 'price_times_shares',
      weight_mode: 'calculated',
    };
  }

  function waccReviewedSource(reviewed) {
    if (!reviewed || !reviewed.available) return tr('wacc_reviewed_unavailable');
    return [reviewed.source || '', reviewed.date || '',
      reviewed.fiscal_year ? String(reviewed.fiscal_year) : '']
      .filter(Boolean).join(' · ');
  }

  function waccMarketCard(label, key, value, date, source, step) {
    return `<div class="wacc-card">
      <div class="wacc-card-title">${esc(label)}</div>
      <label class="wacc-field"><span>${esc(tr('wacc_value'))}</span>
        <input type="number" step="${step}" data-wacc="${key}" value="${esc(value)}"></label>
      <label class="wacc-field"><span>${esc(tr('wacc_date'))}</span>
        <input type="date" data-wacc="${key}_date" value="${esc(date)}"></label>
      <label class="wacc-field"><span>${esc(tr('wacc_source'))}</span>
        <input type="text" data-wacc="${key}_source" value="${esc(source)}"></label>
    </div>`;
  }

  function waccReviewedCard(kind, label, reviewed, draft) {
    const useKey = `use_reviewed_${kind}`;
    const manualKey = kind === 'tax' ? 'tax_rate'
      : kind === 'debt' ? 'interest_bearing_debt' : 'shares_outstanding';
    const dateKey = kind === 'tax' ? 'tax_rate_date'
      : kind === 'debt' ? 'debt_date' : 'shares_date';
    const available = !!(reviewed && reviewed.available);
    const checked = available && !!draft[useKey];
    const display = !available ? tr('wacc_reviewed_unavailable')
      : kind === 'tax' ? pct(reviewed.value)
      : kind === 'debt' ? `${money(reviewed.value)} ${tr('model_unit_cny_million')}`
      : `${money(reviewed.value)} ${tr('model_unit_shares')}`;
    const manualClass = checked && available ? 'hidden' : '';
    return `<div class="wacc-card wacc-reviewed-card" data-wacc-reviewed="${kind}">
      <div class="wacc-card-title">${esc(label)}</div>
      <label class="tiny"><input type="checkbox" data-wacc="${useKey}"
        ${checked ? 'checked' : ''} ${available ? '' : 'disabled'}>
        ${esc(tr('wacc_use_reviewed_' + kind))}</label>
      <div class="wacc-reviewed-value" title="${esc(waccReviewedSource(reviewed))}">
        <b>${esc(display)}</b><br><small>${esc(waccReviewedSource(reviewed))}</small>
      </div>
      <div data-wacc-manual="${manualKey}" class="${manualClass}">
        <label class="wacc-field"><span>${esc(tr('wacc_manual_' + kind))}</span>
          <input type="number" step="${kind === 'tax' ? '0.01' : '1'}"
            data-wacc="${manualKey}" value="${esc(draft[manualKey] || '')}"></label>
        <label class="wacc-field"><span>${esc(tr('wacc_date'))}</span>
          <input type="date" data-wacc="${dateKey}" value="${esc(draft[dateKey] || '')}"></label>
      </div>
    </div>`;
  }

  function waccResultHtml(calc, stale, mode) {
    if (!calc) return `<p class="tiny">${esc(tr('wacc_not_calculated'))}</p>`;
    const derived = calc.derived || {};
    const method = calc.method || calc.mode || 'manual';
    const staleNote = stale || method !== mode;
    const rows = [
      [tr('model_wacc'), pct(calc.wacc)],
      [tr('model_terminal_growth'), pct(calc.terminal_growth)],
      [tr('wacc_classification'), tr('wacc_class_' + method)],
      [tr('wacc_example_only'), calc.example_only ? tr('model_yes') : tr('model_no')],
    ];
    if (method === 'capm') {
      rows.push(
        [tr('wacc_cost_equity'), pct(derived.cost_of_equity)],
        [tr('wacc_after_tax_debt'), pct(derived.after_tax_cost_of_debt)],
        [tr('wacc_equity_weight'), pct(derived.equity_weight)],
        [tr('wacc_debt_weight'), pct(derived.debt_weight)],
        [tr('wacc_equity_value'), `${money(derived.equity_value)} ${tr('model_unit_cny_million')}`],
        [tr('wacc_debt_value'), `${money(derived.debt_value)} ${tr('model_unit_cny_million')}`],
      );
    }
    const sources = calc.sources || {};
    const dates = calc.dates || {};
    const sourceLabels = {
      risk_free_rate: tr('wacc_rf'), beta: tr('wacc_beta'),
      equity_risk_premium: tr('wacc_erp'), pre_tax_cost_of_debt: tr('wacc_kd'),
      market_data_source: tr('wacc_market_source'), share_price: tr('wacc_share_price'),
      tax_rate: tr('wacc_tax_rate'), interest_bearing_debt: tr('wacc_debt'),
      shares_outstanding: tr('model_shares_outstanding'), equity_value: tr('wacc_equity_value'),
    };
    const sourceRows = Object.entries(sources).filter(([key]) => sourceLabels[key])
      .map(([key, source]) => `<tr><td>${esc(sourceLabels[key])}</td>
        <td>${esc(source || '—')}</td><td>${esc(dates[key] || '—')}</td></tr>`).join('');
    const warnings = (document.documentElement.lang || '').toLowerCase().startsWith('zh')
      ? (calc.warnings_zh || calc.warnings || []) : (calc.warnings_en || calc.warnings || []);
    const limitations = (document.documentElement.lang || '').toLowerCase().startsWith('zh')
      ? (calc.limitations_zh || calc.limitations || []) : (calc.limitations_en || calc.limitations || []);
    const formulas = Object.values(calc.formula || {}).filter(Boolean);
    return `<div class="wacc-result-head">
        <strong>${esc(tr('wacc_current'))}: ${esc(pct(calc.wacc))}</strong>
        <span class="mini-tag">${esc(tr('wacc_mode_' + method))}</span>
        <span class="mini-tag">${esc(tr('wacc_class_' + method))}</span>
        <span class="mini-tag warn ${staleNote ? '' : 'hidden'}" id="wacc-stale-note">${esc(tr('wacc_stale'))}</span>
      </div>
      <div class="two-col tight"><div><table><tbody>
        ${rows.map(([label, value]) => `<tr><th>${esc(label)}</th><td>${esc(value)}</td></tr>`).join('')}
      </tbody></table></div>
      <div><table><thead><tr><th>${esc(tr('wacc_source_label'))}</th>
        <th>${esc(tr('wacc_source'))}</th><th>${esc(tr('wacc_date'))}</th></tr></thead>
        <tbody>${sourceRows || `<tr><td colspan="3">${esc(tr('wacc_no_sources'))}</td></tr>`}</tbody>
        </table></div></div>
      ${formulas.length ? `<p class="tiny"><b>${esc(tr('wacc_formula'))}</b>: ${esc(formulas.join(' · '))}</p>` : ''}
      ${warnings.length ? `<p class="tiny"><b>${esc(tr('wacc_warnings'))}</b></p><ul class="tiny">${warnings.map(item => `<li>${esc(item)}</li>`).join('')}</ul>` : ''}
      ${limitations.length ? `<p class="tiny"><b>${esc(tr('wacc_limitations'))}</b></p><ul class="tiny">${limitations.map(item => `<li>${esc(item)}</li>`).join('')}</ul>` : ''}`;
  }

  function waccApplyReady() {
    const calc = state.wacc.calc;
    const draft = state.wacc.draft || {};
    return !!calc && !state.wacc.stale && (calc.method || calc.mode) === draft.mode;
  }

  function applyWaccModeVisibility() {
    const draft = state.wacc.draft || {};
    const mode = draft.mode === 'capm' ? 'capm' : 'manual';
    const manual = q('#wacc-manual-section');
    const capm = q('#wacc-capm-section');
    if (manual) manual.classList.toggle('hidden', mode !== 'manual');
    if (capm) capm.classList.toggle('hidden', mode !== 'capm');
    const modeSelect = q('#wacc-mode');
    if (modeSelect) modeSelect.value = mode;
    const badge = q('#wacc-method-badge');
    if (badge) badge.textContent = tr('wacc_mode_' + mode);
  }

  function refreshWaccReviewedVisibility() {
    const draft = state.wacc.draft || {};
    for (const kind of ['tax', 'debt', 'shares']) {
      const checkbox = q(`[data-wacc="use_reviewed_${kind}"]`);
      const manual = q(`[data-wacc-manual="${kind === 'tax' ? 'tax_rate'
        : kind === 'debt' ? 'interest_bearing_debt' : 'shares_outstanding'}"]`);
      const checked = checkbox && checkbox.checked && !checkbox.disabled;
      if (manual) manual.classList.toggle('hidden', !!checked);
    }
  }

  function setWaccStatus(message, error) {
    const status = q('#wacc-status');
    if (!status) return;
    status.textContent = message || '';
    status.classList.toggle('hidden', !message);
    status.classList.toggle('warn', !!error);
  }

  function renderWacc() {
    const host = q('#model-wacc');
    if (!host || !state.data) return;
    if (!state.wacc.context) {
      host.innerHTML = state.wacc.loading
        ? `<p class="tiny">${esc(tr('wacc_loading'))}</p>`
        : `<p class="tiny">${esc(tr('wacc_context_unavailable'))}</p>`;
      return;
    }
    if (!state.wacc.draft) {
      state.wacc.draft = waccDraftFromBasis(state.wacc.context, state.wacc.applied);
      state.wacc.calc = state.wacc.calc || state.wacc.applied;
    }
    const d = state.wacc.draft;
    const mode = d.mode === 'capm' ? 'capm' : 'manual';
    const reviewed = state.wacc.context.reviewed_data || {};
    host.innerHTML = `
      <div class="form-inline">
        <label class="tiny"><span>${esc(tr('wacc_mode'))}</span>
          <select id="wacc-mode" data-wacc="mode">
            <option value="manual" ${mode === 'manual' ? 'selected' : ''}>${esc(tr('wacc_mode_manual'))}</option>
            <option value="capm" ${mode === 'capm' ? 'selected' : ''}>${esc(tr('wacc_mode_capm'))}</option>
          </select></label>
        <label class="tiny"><span>${esc(tr('wacc_terminal_growth'))} (%)</span>
          <input type="number" step="0.01" data-wacc="terminal_growth"
            value="${esc(d.terminal_growth)}"></label>
        <span class="tiny">${esc(tr('wacc_terminal_growth_note'))}</span>
      </div>
      <div id="wacc-manual-section" class="${mode === 'manual' ? '' : 'hidden'}">
        <div class="form-inline">
          <label class="tiny"><span>${esc(tr('wacc_manual_wacc'))} (%)</span>
            <input type="number" step="0.01" data-wacc="manual_wacc"
              value="${esc(d.manual_wacc)}"></label>
          <span class="tiny">${esc(tr('wacc_manual_note'))}</span>
        </div>
      </div>
      <div id="wacc-capm-section" class="${mode === 'capm' ? '' : 'hidden'}">
        <p class="tiny">${esc(tr('wacc_capm_note'))}</p>
        <div class="form-inline">
          <label class="tiny"><span>${esc(tr('wacc_market_source'))}</span>
            <input type="text" size="48" data-wacc="market_data_source"
              value="${esc(d.market_data_source)}" placeholder="${esc(tr('wacc_market_source_placeholder'))}"></label>
          <button class="outline small" id="wacc-example">${esc(tr('wacc_example_load'))}</button>
        </div>
        <p class="tiny">${esc(tr('wacc_example_note'))}</p>
        <div class="wacc-grid">
          ${waccMarketCard(tr('wacc_rf'), 'risk_free_rate', d.risk_free_rate, d.risk_free_rate_date, d.risk_free_rate_source, '0.01')}
          ${waccMarketCard(tr('wacc_beta'), 'beta', d.beta, d.beta_date, d.beta_source, '0.01')}
          ${waccMarketCard(tr('wacc_erp'), 'equity_risk_premium', d.equity_risk_premium, d.equity_risk_premium_date, d.equity_risk_premium_source, '0.01')}
          ${waccMarketCard(tr('wacc_kd'), 'pre_tax_cost_of_debt', d.pre_tax_cost_of_debt, d.pre_tax_cost_of_debt_date, d.pre_tax_cost_of_debt_source, '0.01')}
          ${waccMarketCard(tr('wacc_share_price'), 'share_price', d.share_price, d.share_price_date, d.share_price_source, '0.01')}
        </div>
        <div class="wacc-grid">
          ${waccReviewedCard('tax', tr('wacc_tax_rate'), reviewed.tax_rate, d)}
          ${waccReviewedCard('debt', tr('wacc_debt'), reviewed.interest_bearing_debt, d)}
          ${waccReviewedCard('shares', tr('model_shares_outstanding'), reviewed.shares_outstanding, d)}
        </div>
        <p class="tiny">${esc(tr('wacc_equity_note'))}</p>
        <p class="tiny">${esc(tr('wacc_weights_note'))}</p>
      </div>
      <div class="row-actions">
        <button class="outline" id="wacc-calculate">${esc(tr('wacc_calculate'))}</button>
        <button class="outline" id="wacc-apply" ${waccApplyReady() ? '' : 'disabled'}>${esc(tr('wacc_apply'))}</button>
        <button class="outline" id="wacc-reset">${esc(tr('wacc_reset'))}</button>
      </div>
      <div id="wacc-status" class="muted-box hidden"></div>
      <div id="wacc-result" class="muted-box">${waccResultHtml(state.wacc.calc, state.wacc.stale, mode)}</div>`;
    applyWaccModeVisibility();
    refreshWaccReviewedVisibility();
  }

  async function loadWaccContext(resetDraft) {
    const requestId = ++state.wacc.requestId;
    state.wacc.loading = true;
    const params = new URLSearchParams();
    params.set('mode', currentMode());
    if (currentAsOf()) params.set('as_of', currentAsOf());
    if (currentSessionId()) params.set('session_id', currentSessionId());
    try {
      const context = await request(window.alphaModelBase()+'/wacc/context?' + params.toString());
      if (requestId !== state.wacc.requestId) return;
      state.wacc.context = context;
      state.wacc.error = null;
      state.wacc.loading = false;
      state.wacc.applied = currentAppliedBasis();
      if (resetDraft || !state.wacc.draft) {
        state.wacc.draft = waccDraftFromBasis(context, state.wacc.applied);
        state.wacc.calc = state.wacc.applied;
        state.wacc.stale = false;
      }
    } catch (error) {
      if (requestId !== state.wacc.requestId) return;
      state.wacc.context = null;
      state.wacc.loading = false;
      state.wacc.error = error.message;
    }
    renderWacc();
  }

  function markWaccStale() {
    state.wacc.stale = true;
    const note = q('#wacc-stale-note');
    if (note) note.classList.remove('hidden');
    const apply = q('#wacc-apply');
    if (apply) apply.disabled = true;
  }

  async function waccCalculate() {
    captureWaccDraft();
    const payload = waccPayload();
    const params = new URLSearchParams();
    params.set('mode', currentMode());
    if (currentAsOf()) params.set('as_of', currentAsOf());
    if (currentSessionId()) params.set('session_id', currentSessionId());
    setWaccStatus(tr('wacc_calculating'), false);
    try {
      const result = await request(window.alphaModelBase()+'/wacc/calculate?' + params.toString(), {
        method: 'POST', body: JSON.stringify(payload),
      });
      state.wacc.calc = result;
      state.wacc.stale = false;
      renderWacc();
      setWaccStatus(tr('wacc_calculated'), false);
    } catch (error) {
      setWaccStatus(tr('wacc_calc_failed', { error: error.message }), true);
    }
  }

  async function waccApply() {
    if (!waccApplyReady()) {
      setWaccStatus(tr('wacc_apply_need_calc'), true);
      return;
    }
    const calc = state.wacc.calc;
    setMainScalar('wacc', calc.wacc * 100);
    setMainScalar('terminal_growth', calc.terminal_growth * 100);
    const assumptions = collectAssumptions();
    assumptions.wacc = calc.wacc;
    assumptions.terminal_growth = calc.terminal_growth;
    const baseSource = modelBaseSource();
    setWaccStatus(tr('wacc_applying'), false);
    try {
      const result = await request(window.alphaModelBase()+'?mode=' + currentMode(), {
        method: 'POST',
        body: JSON.stringify({
          mode: currentMode(), as_of_date: currentAsOf(), session_id: currentSessionId(),
          execution: currentExecution(), base_model_source: baseSource,
          assumptions, scenarios: ['base', 'bull', 'bear'], wacc_basis: calc,
        }),
      });
      state.data = result;
      state.wacc.applied = currentAppliedBasis();
      state.wacc.calc = state.wacc.applied;
      state.wacc.draft = null;
      state.wacc.stale = false;
      render();
      window.alphaSetAiAssisted?.(baseSource === 'AI_ASSISTED');
      window.alphaRefreshComparison?.();
      await loadWaccContext(true);
      await loadFundamentals(true);
      setWaccStatus(tr('wacc_applied'), false);
    } catch (error) {
      setWaccStatus(tr('wacc_apply_failed', { error: error.message }), true);
    }
  }

  function waccReset() {
    state.wacc.draft = null;
    state.wacc.calc = null;
    state.wacc.stale = false;
    state.wacc.applied = currentAppliedBasis();
    if (state.wacc.context) {
      state.wacc.draft = waccDraftFromBasis(state.wacc.context, state.wacc.applied);
      state.wacc.calc = state.wacc.applied;
    }
    renderWacc();
  }

  function syncWaccToApplied() {
    state.wacc.applied = currentAppliedBasis();
    state.wacc.calc = state.wacc.applied;
    state.wacc.stale = false;
    if (state.wacc.context) {
      state.wacc.draft = waccDraftFromBasis(state.wacc.context, state.wacc.applied);
    }
    renderWacc();
  }

  function resetWaccForNewPage() {
    state.wacc.context = null;
    state.wacc.draft = null;
    state.wacc.calc = null;
    state.wacc.stale = false;
    state.wacc.error = null;
    state.wacc.applied = currentAppliedBasis();
    loadWaccContext(true);
  }

  function renderScenarios() {
    const host = q('#model-scenario-table');
    if (!host || !state.data) return;
    const names = Object.keys(state.data.scenario_valuations);
    host.innerHTML = `<table><tbody>
      <tr><th>${esc(tr('model_scenario'))}</th><th>${esc(tr('model_ev_short'))}</th><th>${esc(tr('model_equity'))} (${esc(tr('model_cny_bn'))})</th><th>${esc(tr('model_per_share'))} (${esc(tr('model_cny'))})</th></tr>
      ${names.map(name => {
        const v = state.data.scenario_valuations[name];
        return `<tr><td>${esc(tr('model_scenario_' + name))}</td><td>${bn(v.enterprise_value)}</td><td>${bn(v.equity_value)}</td><td>${v.value_per_share_cny == null ? '—' : v.value_per_share_cny.toFixed(2)}</td></tr>`;
      }).join('')}
    </tbody></table>`;
  }

  function renderProvenance() {
    const host = q('#model-provenance');
    if (!host || !state.data) return;
    const statements = state.data.historical.statements;
    const missing = state.data.coverage.missing_anywhere || [];
    let html = `<p class="tiny">${esc(tr('model_missing_note'))}: ${missing.length ? missing.map(esc).join(', ') : '—'}</p>`;
    const share = (state.data.valuation_basis && state.data.valuation_basis.share_capital) || {};
    if (share.shares) {
      html += `<p class="tiny"><b>${esc(tr('model_share_capital_source'))}</b>: ` +
        `${esc(tr('model_share_capital_disclosed'))} · ${money(share.shares)} · ` +
        `${esc(share.filing_id || '')} · ${esc(tr('model_page'))} ${esc(share.page ?? '—')} · ` +
        `${esc(tr('model_published'))} ${esc(share.published_at || '—')}</p>`;
    } else {
      html += `<p class="tiny"><b>${esc(tr('model_share_capital_source'))}</b>: ` +
        `${esc(tr('model_share_capital_default'))}</p>`;
    }
    const basis = state.data.valuation_basis || {};
    const nci = basis.nci || {};
    if (state.data.valuation) {
      html += `<p class="tiny"><b>${esc(tr('model_nci'))}</b>: ${bn(state.data.valuation.nci)} · ` +
        `${esc(tr(state.data.valuation.nci_deducted ? 'model_nci_deducted' : 'model_nci_not_deducted'))} · ` +
        `${esc(nci.source || '')}</p>`;
    }
    const provenance = state.data.assumption_provenance || {};
    html += `<p class="tiny"><b>${esc(tr('model_cash_availability_ratio'))}</b>: ` +
      `${pct((state.data.assumptions || {}).cash_availability_ratio)} · ` +
      `${esc((provenance.cash_availability_ratio || {}).source || tr('model_cash_availability_source'))}</p>`;
    for (const key of ['payout_ratio', 'net_debt_issue']) {
      const item = provenance[key];
      if (!item) continue;
      html += `<p class="tiny"><b>${esc(inputLabel({ key }))}</b>: ` +
        `${esc(item.classification || '')} · ${esc(item.source || '')}` +
        (item.definition ? ` · ${esc(item.definition)}` : '') + `</p>`;
    }
    const waccBasis = (state.data.model_context && state.data.model_context.wacc_basis) || {};
    html += `<p class="tiny"><b>${esc(tr('model_wacc_method'))}</b>: ` +
      `${esc(tr('wacc_mode_' + (waccBasis.method || 'manual')))} · ${esc(waccBasis.classification || '')}` +
      (waccBasis.wacc != null ? ` · ${pct(waccBasis.wacc)}` : '') + `</p>`;
    html += `<table><tbody><tr><th>${esc(tr('model_year'))}</th><th>${esc(tr('model_item'))}</th><th>${esc(tr('model_page'))}</th><th>${esc(tr('model_source_chunk'))}</th><th>${esc(tr('model_published'))}</th></tr>`;
    for (const year of state.data.history_years) {
      const payload = statements[String(year)] || statements[year] || {};
      for (const [key, meta] of Object.entries(payload.fields || {})) {
        html += `<tr><td>${year}</td><td>${esc(key)}</td><td>${meta.page}</td>` +
          `<td><small>${esc(meta.source_id || '')}</small></td><td>${esc(meta.published_at)}</td></tr>`;
      }
    }
    host.innerHTML = html + '</tbody></table>';
  }

  function render() {
    try {
    renderAnchor();
    renderChecks();
    renderAssumptions();
    renderScenarioButtons();
    renderHistory();
    renderForecast();
    renderDcf();
    renderWacc();
    renderFundamentals();
    renderCashBasis();
    renderLiabilities();
    renderRestatement();
    renderLimitations();
    renderSensitivity();
    renderScenarios();
    renderProvenance();
    } catch (error) {
      window.__modelRenderError = String(error && error.stack || error);
      throw error;
    }
  }

  function captureAssumptionDraft() {
    const fields = [];
    for (const input of document.querySelectorAll('#model-assumptions [data-key]')) {
      fields.push({ selector: `[data-key="${input.dataset.key}"][data-year="${input.dataset.year}"]`,
        value: input.value });
    }
    for (const input of document.querySelectorAll('#model-assumptions [data-scalar]')) {
      fields.push({ selector: `[data-scalar="${input.dataset.scalar}"]`, value: input.value });
    }
    for (const input of document.querySelectorAll('#model-assumptions [data-q4]')) {
      fields.push({ selector: `[data-q4="${input.dataset.q4}"]`, value: input.value });
    }
    return { fields, scenario: state.scenario, session: state.session };
  }

  function restoreAssumptionDraft(draft) {
    if (!draft) return;
    for (const field of draft.fields || []) {
      const input = document.querySelector('#model-assumptions ' + field.selector);
      if (input) input.value = field.value;
    }
    state.scenario = draft.scenario || state.scenario;
  }

  window.alphaRenderModelLanguage = () => {
    const draft = captureAssumptionDraft();
    captureWaccDraft();
    render();
    restoreAssumptionDraft(draft);
  };

  window.alphaRenderModel = render;

  function collectAssumptions() {
    const assumptions = {};
    for (const input of document.querySelectorAll('#model-assumptions [data-key]')) {
      if (input.value === '') continue;
      const key = input.dataset.key;
      const year = Number(input.dataset.year);
      const value = Number(input.value);
      if (!Number.isFinite(value)) continue;
      assumptions[key] = assumptions[key] || {};
      assumptions[key][year] = input.dataset.unit === 'percent' ? value / 100 : value;
    }
    for (const input of document.querySelectorAll('#model-assumptions [data-scalar]')) {
      if (input.value === '') continue;
      const key = input.dataset.scalar;
      const value = Number(input.value);
      if (!Number.isFinite(value)) continue;
      assumptions[key] = input.dataset.unit === 'percent' ? value / 100 : value;
    }
    for (const input of document.querySelectorAll('#model-assumptions [data-q4]')) {
      if (input.value === '') continue;
      const key = input.dataset.q4;
      const value = Number(input.value);
      if (!Number.isFinite(value)) continue;
      assumptions[key] = input.dataset.unit === 'percent' ? value / 100 : value;
    }
    return assumptions;
  }

  function currentWaccBasisForRecalc(assumptions) {
    const basis = currentAppliedBasis();
    if (!basis || (basis.method || basis.mode) !== 'capm') return null;
    const formWacc = assumptions.wacc;
    if (formWacc == null || Math.abs(Number(formWacc) - Number(basis.wacc)) > 1e-7) {
      return null;
    }
    // Terminal growth may be edited without discarding the CAPM provenance: the
    // server revalidates the same market inputs against the new growth assumption.
    return basis;
  }

  async function recalculate() {
    const status = q('#model-status');
    show(status, esc(tr('model_recalculating')));
    const assumptions = collectAssumptions();
    const baseSource = modelBaseSource();
    const body = {
      mode: currentMode(), as_of_date: currentAsOf(), session_id: currentSessionId(),
      execution: currentExecution(), base_model_source: baseSource,
      assumptions, scenarios: ['base', 'bull', 'bear'],
      wacc_basis: currentWaccBasisForRecalc(assumptions),
    };
    try {
      state.data = await request(window.alphaModelBase()+'?mode=' + currentMode(), {
        method: 'POST', body: JSON.stringify(body),
      });
      render();
      syncWaccToApplied();
      window.alphaSetAiAssisted?.(baseSource === 'AI_ASSISTED');
      window.alphaRefreshComparison?.();
      await loadFundamentals(true);
      show(status, esc(tr('model_recalculated')));
    } catch (error) {
      show(status, esc(tr('model_failed', { error: error.message })));
    }
  }

  async function resetAssumptions() {
    const status = q('#model-status');
    const baseSource = modelBaseSource();
    const params = new URLSearchParams();
    params.set('mode', currentMode());
    if (currentAsOf()) params.set('as_of', currentAsOf());
    if (currentSessionId()) params.set('session_id', currentSessionId());
    try {
      if (baseSource === 'AI_ASSISTED') {
        params.set('execution', currentExecution());
        state.data = await request(window.alphaModelBase()+'/ai-model?' + params.toString());
      } else {
        state.data = await request(window.alphaModelBase()+'?' + params.toString());
      }
      render();
      resetWaccForNewPage();
      resetFundamentalsForNewPage();
      window.alphaSetAiAssisted?.(baseSource === 'AI_ASSISTED');
      window.alphaRefreshComparison?.();
      show(status, esc(tr('model_reset_done')));
    } catch (error) {
      show(status, esc(tr('model_reset_failed', { error: error.message })));
    }
  }

  function exportRequest(format) {
    const data = state.data || {};
    const ctx = data.model_context || {};
    const source = ctx.model_source || (data.assumptions_source === 'AI_ASSISTED'
      ? 'AI_ASSISTED' : 'TRADITIONAL');
    let baseSource = ctx.base_model_source || 'TRADITIONAL';
    if (source === 'AI_ASSISTED') baseSource = 'AI_ASSISTED';
    else if (source === 'TRADITIONAL') baseSource = 'TRADITIONAL';
    else if (source === 'WHAT_IF') baseSource = ctx.base_model_source || 'TRADITIONAL';
    const market = state.fundamentals.market;
    const marketNumber = text => text !== '' && Number.isFinite(Number(text))
      ? Number(text) : null;
    return {
      mode: currentMode(), as_of_date: currentAsOf(), session_id: currentSessionId(),
      execution: currentExecution(), model_source: source, base_model_source: baseSource,
      assumptions: data.assumption_inputs || collectAssumptions(),
      scenarios: ['base', 'bull', 'bear'], wacc_basis: ctx.wacc_basis || null,
      expected_context_hash: ctx.context_hash || null, scenario: state.scenario,
      language: language(), format,
      share_price: marketNumber(market.share_price),
      share_price_date: market.share_price_date || null,
      shares_outstanding: marketNumber(market.shares_outstanding),
      market_cap: marketNumber(market.market_cap) == null ? null
        : marketNumber(market.market_cap) * 1e6,
    };
  }

  async function downloadExport(format) {
    const status = q('#model-status');
    try {
      const response = await fetch(window.alphaModelBase()+'/export', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(window.alphaWorkspaceId ? { 'X-Workspace-ID': window.alphaWorkspaceId } : {}),
        },
        body: JSON.stringify(exportRequest(format)),
      });
      if (!response.ok) {
        let detail;
        const text = await response.text();
        try { detail = JSON.parse(text).detail; } catch { detail = text; }
        const message = typeof detail === 'string' ? detail
          : (detail && (detail.reason || detail.message)) || JSON.stringify(detail || {});
        show(status, esc(tr('model_export_failed', { error: message })));
        return;
      }
      const blob = await response.blob();
      const disposition = response.headers.get('Content-Disposition') || '';
      const match = disposition.match(/filename="?([^";]+)"?/i);
      const extension = format === 'markdown' ? 'md' : format;
      const company = window.alphaModelCompany();
      const filename = match ? match[1]
        : `${window.alphaCompanySlug ? window.alphaCompanySlug(company) : company}-model.${extension}`;
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = filename;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
      show(status, esc(tr('model_export_ready', { file: filename })));
    } catch (error) {
      show(status, esc(tr('model_export_failed', { error: error.message })));
    }
  }

  function fundamentalPick(en, zh) {
    return language() === 'zh' ? (zh || en) : en;
  }

  function fundamentalMetric(metric) {
    return metric ? fundamentalPick(metric.label_en, metric.label_zh) : '';
  }

  function fundamentalStatus(value) {
    const key = 'fundamental_status_' + String(value || '').toLowerCase();
    const translated = tr(key);
    return translated === key ? String(value || '—') : translated;
  }

  function fundamentalInputStatus(value) {
    const key = 'fundamental_input_status_' + String(value || '').toLowerCase();
    const translated = tr(key);
    return translated === key ? String(value || '—') : translated;
  }

  function fundamentalSourceCode(value) {
    const key = 'fundamental_source_' + String(value || '').toLowerCase();
    const translated = tr(key);
    return translated === key ? String(value || '—') : translated;
  }

  function fundamentalUnit(unit) {
    const display = {
      ratio: tr('fundamental_unit_percent'),
      CNY_thousand: tr('model_cny_bn'),
      multiple: tr('model_unit_multiple'),
      thousand_shares: tr('model_unit_thousand_shares'),
      CNY_per_10_shares: tr('model_unit_cny_per_10_shares'),
    };
    return display[unit] || unitLabel(unit);
  }

  function fundamentalValue(unit, value) {
    if (value == null || !Number.isFinite(Number(value))) return '—';
    if (unit === 'ratio') return pct(Number(value));
    if (unit === 'CNY_thousand') return bn(Number(value));
    if (unit === 'shares') return money(Number(value));
    if (unit === 'thousand_shares') return money(Number(value));
    if (unit === 'days') return Number(value).toFixed(2);
    if (unit === 'multiple') return Number(value).toFixed(2) + 'x';
    if (unit === 'CNY_per_share') return Number(value).toFixed(4);
    if (unit === 'CNY_per_10_shares') return Number(value).toFixed(2);
    return Number(value).toLocaleString('en-US', { maximumFractionDigits: 4 });
  }

  function fundamentalDelta(unit, value) {
    if (value == null || !Number.isFinite(Number(value))) return '—';
    const sign = Number(value) > 0 ? '+' : '';
    if (unit === 'ratio') return sign + (Number(value) * 100).toFixed(2) + ' pp';
    if (unit === 'CNY_thousand') return sign + bn(Number(value)) + ' bn';
    if (unit === 'shares' || unit === 'thousand_shares') {
      return sign + money(Number(value));
    }
    if (unit === 'multiple') return sign + Number(value).toFixed(2) + 'x';
    if (unit === 'days') return sign + Number(value).toFixed(2) + ' d';
    if (unit === 'CNY_per_share') return sign + Number(value).toFixed(4);
    return sign + Number(value).toFixed(2);
  }

  function fundamentalSource(sources) {
    const list = (sources || []).filter(item => item);
    if (!list.length) return '—';
    return list.map(item => String(item.field || '') +
      (item.page != null ? ':p' + item.page : '')).join(', ');
  }

  function fundamentalSparkline(metric, years) {
    if (!metric) return '';
    const values = years.map(year => {
      const value = (metric.values || {})[year];
      return value == null || !Number.isFinite(Number(value)) ? null : Number(value);
    });
    const present = values.filter(value => value != null);
    const latestYear = years.length ? years[years.length - 1] : null;
    const latest = latestYear == null ? null : (metric.values || {})[latestYear];
    const changes = metric.yoy || {};
    const chart = (() => {
      if (!present.length) return '<div class="tiny">—</div>';
      const min = Math.min(...present);
      const max = Math.max(...present);
      const span = max - min || Math.max(Math.abs(max), 1);
      const width = 260, height = 64, pad = 10;
      const step = years.length > 1 ? (width - 2 * pad) / (years.length - 1) : 0;
      const points = values.map((value, index) => {
        if (value == null) return null;
        const x = pad + index * step;
        const y = height - pad - ((value - min) / span) * (height - 2 * pad);
        return x.toFixed(1) + ',' + y.toFixed(1);
      }).filter(Boolean).join(' ');
      return '<svg viewBox="0 0 ' + width + ' ' + height + '" class="fundamental-spark" role="img">' +
        '<polyline fill="none" stroke="currentColor" stroke-width="2" points="' + points + '"></polyline>' +
        values.map((value, index) => value == null ? '' :
          '<circle cx="' + (pad + index * step).toFixed(1) + '" cy="' +
          (height - pad - ((value - min) / span) * (height - 2 * pad)).toFixed(1) +
          '" r="2.5" fill="currentColor"></circle>').join('') +
        '</svg>';
    })();
    return `<div class="fundamental-trend-card">
      <div class="fundamental-trend-head"><span>${esc(fundamentalMetric(metric))}</span>
        <strong>${esc(fundamentalValue(metric.unit, latest))}</strong></div>
      <div class="fundamental-trend-sub">${esc(fundamentalUnit(metric.unit))} · ${esc(fundamentalDelta(metric.unit, changes[latestYear]))}</div>
      ${chart}
      <div class="fundamental-trend-years">${years.map(year => `<span>${year}</span>`).join('')}</div>
    </div>`;
  }

  function fundamentalMetricRows(keys, byKey, years, latest, prior) {
    return keys.map(key => {
      const metric = byKey.get(key);
      if (!metric) return '';
      const values = metric.values || {};
      const source = fundamentalSource(metric.sources);
      return `<tr title="${esc(source)}">
        <td>${esc(fundamentalMetric(metric))}</td>
        <td class="num">${esc(fundamentalValue(metric.unit, values[latest]))}</td>
        <td class="num">${prior == null ? '—' : esc(fundamentalValue(metric.unit, values[prior]))}</td>
        <td class="num">${esc(fundamentalDelta(metric.unit, (metric.yoy || {})[latest]))}</td>
        <td>${esc(fundamentalUnit(metric.unit))}</td>
        <td>${esc(fundamentalStatus(metric.status))}</td>
      </tr>`;
    }).join('');
  }

  function fundamentalDefinitions(keys, byKey, years) {
    return keys.map(key => {
      const metric = byKey.get(key);
      if (!metric) return '';
      return `<tr><td>${esc(fundamentalMetric(metric))}</td>
        <td>${esc(metric.formula || '')}</td>
        <td>${esc(fundamentalPick(metric.definition_en, metric.definition_zh))}</td>
        <td><small>${esc(fundamentalSource(metric.sources))}</small></td></tr>`;
    }).join('');
  }

  function renderFundamentals() {
    const host = q('#model-fundamentals');
    if (!host) return;
    const stateF = state.fundamentals;
    const data = stateF.data;
    const market = stateF.market;
    const mi = (data && data.market_inputs) || {};
    const years = (data && data.years) || [];
    const latest = data && data.base_year;
    const prior = latest != null && years.indexOf(latest) > 0
      ? years[years.indexOf(latest) - 1] : null;
    const byKey = new Map(((data && data.metrics) || []).map(metric => [metric.key, metric]));
    const zh = language() === 'zh';
    const valueOrResolved = (user, resolved) => user !== '' ? user : (resolved == null ? '' : resolved);
    const sharePriceValue = valueOrResolved(market.share_price, mi.share_price);
    const shareDateValue = market.share_price_date !== '' ? market.share_price_date
      : (mi.share_price_date || '');
    const sharesValue = valueOrResolved(market.shares_outstanding, mi.shares_outstanding);
    const marketCapValue = market.market_cap !== '' ? market.market_cap
      : (mi.market_cap == null ? '' : Number(mi.market_cap) / 1e6);
    const badge = q('#fundamentals-badge');
    if (badge) {
      badge.textContent = data
        ? fundamentalPick('READY', '已计算') + (data.wacc && data.wacc.method
          ? ' · ' + tr('wacc_mode_' + data.wacc.method) : '')
        : (stateF.loading ? fundamentalPick('LOADING', '计算中') : fundamentalPick('N/A', '不可用'));
    }
    let html = `<div class="fundamental-market">
      <div class="fundamental-market-head">
        <div><strong>${esc(tr('fundamentals_market_heading'))}</strong>
          <p class="tiny">${esc(tr('fundamentals_market_note'))}</p></div>
        <button class="outline small" id="fundamental-refresh">${esc(tr('fundamentals_refresh'))}</button>
      </div>
      <div class="fundamental-market-grid">
        <label class="fundamental-field"><span>${esc(tr('fundamentals_share_price'))}</span>
          <input type="number" step="0.01" min="0" data-fundamental="share_price"
            value="${esc(sharePriceValue)}"></label>
        <label class="fundamental-field"><span>${esc(tr('fundamentals_share_price_date'))}</span>
          <input type="date" data-fundamental="share_price_date" value="${esc(shareDateValue)}"></label>
        <label class="fundamental-field"><span>${esc(tr('fundamentals_shares'))}</span>
          <input type="number" step="1" min="1" data-fundamental="shares_outstanding"
            value="${esc(sharesValue)}"></label>
        <label class="fundamental-field"><span>${esc(tr('fundamentals_market_cap'))}</span>
          <input type="number" step="0.1" min="0" data-fundamental="market_cap"
            value="${esc(marketCapValue)}" placeholder="${esc(tr('fundamentals_market_cap_placeholder'))}"></label>
      </div>
      <p class="tiny">${esc(tr('fundamentals_market_sources'))}: ${esc(fundamentalSourceCode(mi.share_price_source))} · ${esc(fundamentalSourceCode(mi.shares_source))} · ${esc(fundamentalSourceCode(mi.market_cap_source))}</p>
      <p class="tiny">${esc(tr('fundamentals_market_cap_note'))}</p>
    </div>`;
    if (stateF.error) {
      html += `<div class="muted-box fundamental-status-row">${esc(tr('fundamentals_error', { error: stateF.error }))}</div>`;
    }
    html += `<div class="muted-box fundamental-status-row">${stateF.loading
      ? esc(tr('fundamentals_refreshing')) : (data
        ? esc(tr('fundamentals_updated', { version: data.model_version || '—' })) : esc(tr('fundamentals_loading')))}</div>`;
    if (!data) {
      host.innerHTML = html;
      return;
    }
    if (data.status !== 'OK') {
      html += `<div class="muted-box">${esc(tr('fundamentals_unavailable'))} · ${esc(data.reason || data.status || '')}</div>`;
      host.innerHTML = html;
      return;
    }
    const overview = ['revenue_growth', 'gross_margin', 'roe', 'roic', 'economic_spread',
      'net_debt_to_ebitda', 'cfo_to_net_profit', 'fcf_margin', 'pe', 'pb', 'market_cap',
      'ev_ebitda'].map(key => byKey.get(key)).filter(Boolean);
    html += `<div class="fundamental-section"><h4>${esc(tr('fundamentals_overview'))}</h4>
      <div class="fundamental-kpis">${overview.map(metric => `<div class="fundamental-kpi">
        <div class="fundamental-kpi-label">${esc(fundamentalMetric(metric))}</div>
        <div class="fundamental-kpi-value">${esc(fundamentalValue(metric.unit, (metric.values || {})[latest]))}</div>
        <div class="fundamental-kpi-sub">${esc(fundamentalUnit(metric.unit))} · ${esc(fundamentalDelta(metric.unit, (metric.yoy || {})[latest]))}</div>
      </div>`).join('')}</div></div>`;
    const trends = ['revenue_growth', 'gross_margin', 'roe', 'fcf_margin']
      .map(key => byKey.get(key)).filter(Boolean);
    html += `<details class="fundamental-details"><summary>${esc(tr('fundamentals_trends'))}</summary>
      <div class="fundamental-trends">${trends.map(metric => fundamentalSparkline(metric, years)).join('')}</div>
      <p class="tiny">${esc(tr('fundamentals_trends_note'))}</p></details>`;
    const dupontKeys = ['dupont_net_margin', 'dupont_asset_turnover',
      'dupont_equity_multiplier', 'dupont_roe', 'roe'].map(key => byKey.get(key)).filter(Boolean);
    html += `<details class="fundamental-details"><summary>${esc(tr('fundamentals_dupont'))}</summary>
      <div class="table-scroll"><table><thead><tr><th>${esc(tr('fundamentals_metric'))}</th>
        ${years.map(year => `<th>${year}</th>`).join('')}<th>${esc(tr('fundamentals_unit'))}</th></tr></thead><tbody>
        ${dupontKeys.map(metric => `<tr><td>${esc(fundamentalMetric(metric))}</td>
          ${years.map(year => `<td class="num">${esc(fundamentalValue(metric.unit, (metric.values || {})[year]))}</td>`).join('')}
          <td>${esc(fundamentalUnit(metric.unit))}</td></tr>`).join('')}
      </tbody></table></div>
      <p class="tiny">${esc(tr('fundamentals_dupont_note'))}</p></details>`;
    const valueKeys = ['roic', 'wacc_used', 'economic_spread', 'eva'].map(key => byKey.get(key)).filter(Boolean);
    const waccData = data.wacc || {};
    html += `<details class="fundamental-details"><summary>${esc(tr('fundamentals_value_creation'))}</summary>
      <div class="table-scroll"><table><thead><tr><th>${esc(tr('fundamentals_metric'))}</th>
        ${years.map(year => `<th>${year}</th>`).join('')}<th>${esc(tr('fundamentals_unit'))}</th></tr></thead><tbody>
        ${valueKeys.map(metric => `<tr><td>${esc(fundamentalMetric(metric))}</td>
          ${years.map(year => `<td class="num">${esc(fundamentalValue(metric.unit, (metric.values || {})[year]))}</td>`).join('')}
          <td>${esc(fundamentalUnit(metric.unit))}</td></tr>`).join('')}
      </tbody></table></div>
      <p class="tiny">${esc(tr('fundamentals_wacc_note'))}: ${esc(fundamentalSourceCode(waccData.classification))} · ${esc(fundamentalSourceCode(waccData.status))}${waccData.example_only ? ' · ' + esc(tr('fundamental_example_only')) : ''}</p>
      <p class="tiny">${esc(tr('fundamentals_value_creation_note'))}</p></details>`;
    const skip = new Set(['dupont', 'value_creation']);
    html += (data.categories || []).filter(category => !skip.has(category.key)).map(category => {
      const categoryLabel = fundamentalPick(category.label_en, category.label_zh);
      const keys = category.metrics || [];
      return `<details class="fundamental-details"><summary>${esc(categoryLabel)}
        <span class="mini-tag">${keys.length}</span></summary>
        <div class="table-scroll"><table class="fundamental-table"><thead><tr>
          <th>${esc(tr('fundamentals_metric'))}</th><th>${esc(tr('fundamentals_latest'))}</th>
          <th>${esc(tr('fundamentals_prior'))}</th><th>${esc(tr('fundamentals_yoy'))}</th>
          <th>${esc(tr('fundamentals_unit'))}</th><th>${esc(tr('fundamentals_status'))}</th>
        </tr></thead><tbody>${fundamentalMetricRows(keys, byKey, years, latest, prior)}</tbody></table></div>
        <details class="fundamental-definitions"><summary>${esc(tr('fundamentals_formula_definitions'))}</summary>
          <div class="table-scroll"><table class="fundamental-table"><thead><tr>
            <th>${esc(tr('fundamentals_metric'))}</th><th>${esc(tr('fundamentals_formula'))}</th>
            <th>${esc(tr('fundamentals_definition'))}</th><th>${esc(tr('fundamentals_source'))}</th>
          </tr></thead><tbody>${fundamentalDefinitions(keys, byKey, years)}</tbody></table></div>
        </details></details>`;
    }).join('');
    const inputs = data.statement_inputs || [];
    html += `<details class="fundamental-details"><summary>${esc(tr('fundamentals_statement_inputs'))}</summary>
      <div class="table-scroll"><table class="fundamental-table"><thead><tr>
        <th>${esc(tr('fundamentals_metric'))}</th>
        ${years.map(year => `<th>${year}</th>`).join('')}
        <th>${esc(tr('fundamentals_unit'))}</th><th>${esc(tr('fundamentals_status'))}</th>
        <th>${esc(tr('fundamentals_source'))}</th></tr></thead><tbody>
        ${inputs.map(item => `<tr><td>${esc(fundamentalPick(item.label_en, item.label_zh))}</td>
          ${years.map(year => `<td class="num">${esc(fundamentalValue(item.unit, (item.values || {})[year]))}</td>`).join('')}
          <td>${esc(fundamentalUnit(item.unit))}</td>
          <td>${esc(fundamentalInputStatus((item.input_status || {})[latest]))}</td>
          <td><small>${esc(fundamentalSource(item.sources))}</small></td></tr>`).join('')}
      </tbody></table></div></details>`;
    html += `<div class="fundamental-section fundamental-notes"><h4>${esc(tr('fundamentals_notes'))}</h4><ul class="tiny">
      ${(zh ? (data.notes_zh || data.notes) : data.notes || []).map(note => `<li>${esc(note)}</li>`).join('')}
    </ul></div>`;
    host.innerHTML = html;
  }

  async function loadFundamentals(force) {
    if (!state.data) return;
    if (!force && state.fundamentals.data) { renderFundamentals(); return; }
    const requestId = ++state.fundamentals.requestId;
    state.fundamentals.loading = true;
    state.fundamentals.error = null;
    renderFundamentals();
    try {
      const data = await request(window.alphaModelBase()+'/fundamentals', {
        method: 'POST', body: JSON.stringify(exportRequest('json')),
      });
      if (requestId !== state.fundamentals.requestId) return;
      state.fundamentals.data = data;
    } catch (error) {
      if (requestId !== state.fundamentals.requestId) return;
      state.fundamentals.error = error.message;
      state.fundamentals.data = null;
    } finally {
      if (requestId === state.fundamentals.requestId) {
        state.fundamentals.loading = false;
        renderFundamentals();
      }
    }
  }

  function resetFundamentalsForNewPage() {
    state.fundamentals.data = null;
    state.fundamentals.error = null;
    state.fundamentals.requestId++;
    loadFundamentals(true);
  }

  function handleFundamentalInput(event) {
    const target = event.target.closest('[data-fundamental]');
    if (!target) return;
    const key = target.dataset.fundamental;
    state.fundamentals.market[key] = target.value;
    if (key === 'share_price' && !state.fundamentals.market.share_price_date) {
      const dateInput = q('#model-fundamentals [data-fundamental="share_price_date"]');
      if (dateInput && dateInput.value) {
        state.fundamentals.market.share_price_date = dateInput.value;
      }
    }
    if (event.type === 'change') loadFundamentals(true);
  }

  function handleFundamentalClick(event) {
    if (event.target.closest('#fundamental-refresh')) loadFundamentals(true);
  }

  function loadWaccExample() {
    if (!state.wacc.draft) {
      state.wacc.draft = waccDraftFromBasis(state.wacc.context, state.wacc.applied);
    }
    const d = state.wacc.draft;
    const date = currentAsOf() || '';
    d.mode = 'capm';
    d.market_data_source = 'EXAMPLE_ONLY_NOT_REAL_MARKET_DATA';
    d.risk_free_rate = '2.5';
    d.risk_free_rate_date = date;
    d.risk_free_rate_source = 'EXAMPLE_ONLY_NOT_REAL_MARKET_DATA';
    d.beta = '1.0';
    d.beta_date = date;
    d.beta_source = 'EXAMPLE_ONLY_NOT_REAL_MARKET_DATA';
    d.equity_risk_premium = '6.0';
    d.equity_risk_premium_date = date;
    d.equity_risk_premium_source = 'EXAMPLE_ONLY_NOT_REAL_MARKET_DATA';
    d.pre_tax_cost_of_debt = '3.5';
    d.pre_tax_cost_of_debt_date = date;
    d.pre_tax_cost_of_debt_source = 'EXAMPLE_ONLY_NOT_REAL_MARKET_DATA';
    d.share_price = '50';
    d.share_price_date = date;
    d.share_price_source = 'EXAMPLE_ONLY_NOT_REAL_MARKET_DATA';
    state.wacc.stale = true;
    renderWacc();
    setWaccStatus(tr('wacc_example_loaded'), false);
  }

  function handleWaccClick(event) {
    const button = event.target.closest('button');
    if (!button || !event.currentTarget.contains(button)) return;
    if (button.id === 'wacc-calculate') waccCalculate();
    else if (button.id === 'wacc-apply') waccApply();
    else if (button.id === 'wacc-reset') waccReset();
    else if (button.id === 'wacc-example') loadWaccExample();
  }

  function handleWaccInput(event) {
    const target = event.target.closest('[data-wacc]');
    if (!target) return;
    if (!state.wacc.draft) {
      state.wacc.draft = waccDraftFromBasis(state.wacc.context, state.wacc.applied);
    }
    const key = target.dataset.wacc;
    state.wacc.draft[key] = target.type === 'checkbox' ? target.checked : target.value;
    if (key === 'mode') applyWaccModeVisibility();
    if (key === 'terminal_growth') setMainScalar('terminal_growth', target.value);
    if (key === 'manual_wacc') setMainScalar('wacc', target.value);
    if (key.startsWith('use_reviewed_')) refreshWaccReviewedVisibility();
    markWaccStale();
  }

  function handleModelInput(event) {
    const target = event.target.closest('[data-scalar]');
    if (!target) return;
    const key = target.dataset.scalar;
    if (key !== 'wacc' && key !== 'terminal_growth') return;
    if (!state.wacc.draft) return;
    if (key === 'wacc') {
      state.wacc.draft.mode = 'manual';
      state.wacc.draft.manual_wacc = target.value;
      const mode = q('#wacc-mode');
      if (mode) mode.value = 'manual';
      applyWaccModeVisibility();
    } else {
      state.wacc.draft.terminal_growth = target.value;
    }
    const field = q(`#model-wacc [data-wacc="${key === 'wacc' ? 'manual_wacc' : 'terminal_growth'}"]`);
    if (field) field.value = target.value;
    markWaccStale();
  }

  function wire() {
    const recalc = q('#model-recalculate');
    if (recalc) recalc.onclick = () => recalculate();
    const reset = q('#model-reset');
    if (reset) reset.onclick = () => resetAssumptions();
    const md = q('#model-download-md');
    if (md) md.onclick = () => downloadExport('markdown');
    const json = q('#model-download-json');
    if (json) json.onclick = () => downloadExport('json');
    const xlsx = q('#model-download-xlsx');
    if (xlsx) xlsx.onclick = () => downloadExport('xlsx');
    const wacc = q('#model-wacc');
    if (wacc) {
      wacc.addEventListener('click', handleWaccClick);
      wacc.addEventListener('input', handleWaccInput);
      wacc.addEventListener('change', handleWaccInput);
    }
    const assumptions = q('#model-assumptions');
    if (assumptions) assumptions.addEventListener('input', handleModelInput);
    const fundamentalsHost = q('#model-fundamentals');
    if (fundamentalsHost) {
      fundamentalsHost.addEventListener('click', handleFundamentalClick);
      fundamentalsHost.addEventListener('input', handleFundamentalInput);
      fundamentalsHost.addEventListener('change', handleFundamentalInput);
    }
  }

  // Load the model produced by a reviewed session instead of the standalone demo.
  async function loadSession(sessionId) {
    const session = await request(`/api/review/sessions/${sessionId}`);
    if (!session.model_payload) {
      throw new Error(tr('review_model_locked'));
    }
    state.data = session.model_payload;
    state.session = session;
    state.mode = 'uploaded';
    state.scenario = 'base';
    window.alphaModelMode = 'uploaded';
    window.alphaModelDataset = {
      session_id: session.session_id, data_version: session.data_version,
      as_of_date: session.as_of_date, company: session.company,
      status: session.status, source_fingerprint: session.source_fingerprint,
      snapshot_hash: (session.snapshot && session.snapshot.snapshot_hash) || null,
    };
    const badge = q('#model-demo-badge');
    if (badge) badge.textContent = tr('model_review_bound');
    const hint = q('#model-session-hint');
    if (hint) {
      hint.textContent = tr('model_review_bound_hint',
                            { version: session.data_version });
      hint.classList.remove('hidden');
    }
    render();
    resetWaccForNewPage();
    resetFundamentalsForNewPage();
    window.alphaSetAiAssisted?.(false);
    window.alphaResetAiState?.();
  }

  // Render an externally supplied payload (e.g. the AI-assisted model) through the
  // exact same formatter used for the traditional model. A reviewed dataset binding
  // is preserved; a standalone preview has no review binding.
  window.alphaRenderModelPayload = (payload) => {
    state.data = payload;
    if (!window.alphaModelDataset) state.session = null;
    render();
    resetWaccForNewPage();
    resetFundamentalsForNewPage();
    const ctx = (payload && payload.model_context) || {};
    const aiBase = ctx.model_source === 'AI_ASSISTED'
      || (ctx.model_source === 'WHAT_IF' && ctx.base_model_source === 'AI_ASSISTED')
      || (payload && payload.assumptions_source === 'AI_ASSISTED');
    window.alphaSetAiAssisted?.(!!aiBase);
  };
  window.alphaGetModelPayload = () => state.data;
  window.alphaClearModelContext = () => {
    state.session = null;
    window.alphaModelDataset = null;
    const hint = q('#model-session-hint');
    if (hint) hint.classList.add('hidden');
  };
  window.alphaLoadModel = load;
  window.alphaLoadModelSession = loadSession;
  window.alphaRenderModel = render;
  document.addEventListener('DOMContentLoaded', wire);
})();
