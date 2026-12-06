/* Financial Modelling demo: historical three statements, forecast, DCF.
 *
 * Presentation only. Every number comes from GET/POST /api/model/000333; this
 * module never computes or adjusts a financial figure, it only formats it.
 * Decimals/percent conversion happens on the way in and out of the form.
 */
(function () {
  'use strict';
  const q = window.qs || (s => document.querySelector(s));
  const esc = typeof window.clean === 'function' ? window.clean : (s => String(s ?? ''));
  const tr = typeof window.t === 'function' ? window.t : (k, v) => k;

  const state = { data: null, scenario: 'base', loading: false, error: null };

  const bn = v => v == null ? '—' : (v / 1e6).toLocaleString('en-US',
    { maximumFractionDigits: 1, minimumFractionDigits: 1 });
  const pct = v => v == null ? '—' : (v * 100).toFixed(2) + '%';
  const money = v => v == null ? '—' : Number(v).toLocaleString('en-US',
    { maximumFractionDigits: 0 });

  const INPUT_ROWS = [
    { key: 'revenue_growth', label: 'Revenue growth', perYear: true },
    { key: 'gross_margin', label: 'Gross margin', perYear: true },
    { key: 'opex_ratio', label: 'Operating expense ratio', perYear: true },
    { key: 'capex_ratio', label: 'CapEx / revenue', perYear: true },
    { key: 'tax_rate', label: 'Effective tax rate', perYear: true },
  ];
  const SCALARS = [
    { key: 'wacc', label: 'WACC' },
    { key: 'terminal_growth', label: 'Terminal growth' },
  ];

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
    if (state.loading) return;
    if (state.data && !force) { render(); return; }
    state.loading = true;
    state.error = null;
    try {
      state.data = await request('/api/model/000333?mode=' + currentMode());
    } catch (error) {
      state.error = error.message;
    } finally {
      state.loading = false;
    }
    render();
  }

  function renderChecks() {
    const host = q('#model-checks');
    const badge = q('#model-check-badge');
    if (!host) return;
    if (state.error) {
      host.className = 'muted-box';
      host.innerHTML = esc(tr('model_load_failed', { error: state.error }));
      if (badge) badge.textContent = 'ERROR';
      return;
    }
    if (!state.data || !state.data.checks) {
      host.className = 'muted-box';
      host.innerHTML = state.error
        ? esc(tr('model_load_failed', { error: state.error }))
        : esc(tr('model_loading'));
      if (badge) badge.textContent = state.error ? 'ERROR' : '—';
      return;
    }
    const d = state.data;
    const checks = d.checks || {};
    const ok = checks.balance_sheet_balances && checks.cash_flow_ties;
    host.className = 'muted-box';
    host.innerHTML = [
      `${esc(tr('model_balance'))}: <b>${checks.balance_sheet_balances ? 'PASS' : 'FAIL'}</b>`,
      `(${esc(tr('model_residual'))} ${money(checks.max_balance_residual)})`,
      ` · ${esc(tr('model_cashflow'))}: <b>${checks.cash_flow_ties ? 'PASS' : 'FAIL'}</b>`,
      `(${esc(tr('model_residual'))} ${money(checks.max_cash_flow_residual)})`,
      ` · ${esc(tr('model_coverage'))}: ${d.coverage && d.coverage.all_available ? 'COMPLETE' : 'MISSING ' + ((d.coverage && d.coverage.missing_anywhere) || []).join(', ')}`,
    ].join(' ');
    if (badge) badge.textContent = ok ? 'PASS' : 'FAIL';
  }

  function renderAssumptions() {
    const host = q('#model-assumptions');
    if (!host || !state.data) return;
    const a = state.data.assumptions;
    const years = state.data.forecast_years;
    const cards = [];
    for (const row of INPUT_ROWS) {
      // One card per driver: the label sits above three aligned year inputs so a
      // year can never wrap away from its field.
      const cells = years.map(year => `
        <label class="assumption-cell">
          <span class="assumption-year">${year}</span>
          <input type="number" step="0.01" data-key="${row.key}" data-year="${year}"
            value="${((a[row.key] || {})[year] == null ? '' : ((a[row.key][year]) * 100).toFixed(2))}">
        </label>`).join('');
      cards.push(`<div class="assumption-card">
        <div class="assumption-label">${esc(tr('model_' + row.key) || row.label)} (%)</div>
        <div class="assumption-cells">${cells}</div>
      </div>`);
    }
    host.innerHTML = `<div class="assumption-grid">${cards.join('')}</div>`
      + `<div class="assumption-grid assumption-grid-scalars">`
      + SCALARS.map(scalar => `
        <div class="assumption-card">
          <div class="assumption-label">${esc(tr('model_' + scalar.key) || scalar.label)} (%)</div>
          <div class="assumption-cells">
            <label class="assumption-cell">
              <span class="assumption-year">${esc(tr('model_value'))}</span>
              <input type="number" step="0.01" data-scalar="${scalar.key}"
                value="${((a[scalar.key] || 0) * 100).toFixed(2)}">
            </label>
          </div>
        </div>`).join('')
      + `</div><p class="tiny">${esc(tr('model_assumption_note'))}</p>`;
  }

  function renderScenarioButtons() {
    const host = q('#model-scenarios');
    if (!host || !state.data) return;
    host.innerHTML = ['base', 'bull', 'bear'].map(name => `
      <button class="outline small ${state.scenario === name ? 'active' : ''}"
        data-scenario="${name}">${esc((state.data.scenarios[name] || {}).scenario_label || name)}</button>`).join(' ');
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
    host.innerHTML = `<p class="tiny">${esc(basis.note || '')}</p>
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
      .map(([key, value]) => `<li>${esc((labels && labels[key]) || key)}: <b>${bn(value)}</b></li>`)
      .join('');
    host.innerHTML = `<p class="tiny">${esc(info.note || '')}</p>
      <div class="two-col tight">
        <div><h4>${esc(tr('model_operating_liab'))}: ${bn(info.operating_other)}</h4>
          <ul class="tiny">${list(base.operating_other_items)}</ul></div>
        <div><h4>${esc(tr('model_debt'))}: ${bn(info.debt)}</h4>
          <ul class="tiny">${list(base.debt_items)}</ul></div>
      </div>
      <div><h4>${esc(tr('model_unclassified_liab'))}: ${bn(info.unclassified)}
        (${pct(info.unclassified_ratio)} of revenue)</h4>
        <ul class="tiny">${list(base.unclassified_items)}</ul></div>`;
  }

  function renderRestatement() {
    const host = q('#model-restatement');
    if (!host || !state.data) return;
    const report = state.data.restatement || { rows: [] };
    const rows = (report.rows || []).map(row => row.differences.length
      ? row.differences.map(diff => `<tr><td>${row.year} ? ${row.comparative_in}</td>` +
        `<td>${esc(diff.label)}</td><td>${bn(diff.original)}</td>` +
        `<td>${bn(diff.comparative)}</td><td>${bn(diff.difference)}</td></tr>`).join('')
      : `<tr><td>${row.year} ? ${row.comparative_in}</td><td colspan="4">${esc(tr('model_no_restatement'))}</td></tr>`).join('');
    host.innerHTML = `<p class="tiny">${esc(report.note || '')}</p>
      <table><tbody><tr><th>${esc(tr('model_year'))}</th><th>${esc(tr('model_item'))}</th>
      <th>${esc(tr('model_original'))}</th><th>${esc(tr('model_comparative'))}</th>
      <th>${esc(tr('model_difference'))}</th></tr>${rows}</tbody></table>`;
  }

  function renderLimitations() {
    const host = q('#model-limitations');
    if (!host || !state.data) return;
    host.innerHTML = `<ul class="tiny">` +
      (state.data.limitations || []).map(item => `<li>${esc(item)}</li>`).join('') + '</ul>';
  }

  function renderAnchor() {
    const data = state.data;
    if (!data || !data.anchor) return;
    const anchor = data.anchor;
    const modeBadge = q('#model-mode-badge');
    if (modeBadge) {
      modeBadge.textContent = tr(data.mode === 'fixed_demo'
        ? 'model_mode_demo_badge' : 'model_mode_upload_badge');
    }
    const rangeTag = q('#model-range-tag');
    if (rangeTag) {
      const historyYears = data.history_years || [];
      const forecastYears = data.forecast_years || [];
      const actualEnd = anchor.latest_actual_period
        ? String(anchor.latest_actual_period).slice(0, 7) : '';
      rangeTag.textContent = (historyYears.length ? historyYears[0] + '?' : '')
        + actualEnd + ' ? ' + (forecastYears.length
          ? forecastYears[0] + '?' + forecastYears[forecastYears.length - 1] : '');
    }
    const bar = q('#model-anchor-bar');
    const tag = q('#model-anchor-tag');
    if (tag) tag.textContent = anchor.mode || anchor.status || '';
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
        const metrics = [
          ['revenue', tr('model_revenue')], ['net_profit', tr('model_net_profit')],
          ['cfo', tr('model_cfo')], ['capex', tr('model_capex')],
        ];
        host.innerHTML = `<table><thead><tr><th>${esc(year.fiscal_year)}</th>
          <th>${esc(tr('model_ytd_actual'))}</th><th>${esc(tr('model_q4_estimate'))}</th>
          <th>${esc(tr('model_fy_composed'))}</th></tr></thead><tbody>` +
          metrics.map(([key, label]) => `<tr><td>${esc(label)}</td>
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
            ? 'warn' : ''}">${esc(flag.code)}</span> ${esc(flag.message)}</li>`).join('')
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
        const title = meta ? `pdf p.${meta.page} · ${meta.source_id || ''} · ${meta.published_at}` : '';
        return `<td title="${esc(title)}">${key === 'cogs' || key === 'capex' ? bn(Math.abs(value)) : bn(value)}</td>`;
      }).join('');
      return `<tr><td>${esc(label)}</td>${cells}</tr>`;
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
    if (tag) tag.textContent = state.scenario.toUpperCase();
    const head = `<tr><th>${esc(tr('model_item'))}</th>${years.map(y => `<th>${y}</th>`).join('')}</tr>`;
    // [section, key, label, isForecastAssumption]
    const groups = [
      ['Income statement', [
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
      ['Balance sheet', [
        ['balance_sheet', 'monetary_funds', 'Monetary funds (????)', false],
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
      ['Cash flow ? operating', [
        ['cash_flow', 'net_profit', 'Net profit', false],
        ['cash_flow', 'da', 'Add: D&A', true],
        ['cash_flow', 'delta_ar', 'Less: increase in receivables', true],
        ['cash_flow', 'delta_inventory', 'Less: increase in inventory', true],
        ['cash_flow', 'delta_ap', 'Add: increase in payables', true],
        ['cash_flow', 'delta_operating_other_liabilities', 'Add: increase in operating other liabilities', true],
        ['cash_flow', 'cfo', 'Operating cash flow (CFO)', false],
      ]],
      ['Cash flow ? investing and financing', [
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
        html += `<tr><td>${esc(label)}${assumption ? ' <span class="mini-tag">A</span>' : ''}</td>` +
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
    if (d.error) { host.innerHTML = esc(d.error); return; }
    host.innerHTML = `
      <div class="two-col tight">
        <div>
          <p>WACC <b>${pct(d.wacc)}</b> · ${esc(tr('model_terminal_growth'))} <b>${pct(d.terminal_growth)}</b> · tax <b>${pct(d.tax_rate)}</b></p>
          <p>${esc(tr('model_pv_explicit'))}: <b>${bn(d.sum_pv_fcff)}</b> · ${esc(tr('model_pv_terminal'))}: <b>${bn(d.pv_terminal_value)}</b> (${pct(d.terminal_value_share)} of EV)</p>
          <p>${esc(tr('model_ev'))}: <b>${bn(d.enterprise_value)}</b> · ${esc(tr('model_net_debt'))}: <b>${bn(d.net_debt)}</b></p>
          <p>${esc(tr('model_equity'))}: <b>${bn(d.equity_value)}</b> · ${esc(tr('model_per_share'))}: <b>${d.value_per_share_cny == null ? '—' : d.value_per_share_cny.toFixed(2)} CNY</b></p>
        </div>
        <div>
          <table><tbody>
            <tr><th>${esc(tr('model_year'))}</th><th>FCFF</th><th>PV</th></tr>
            ${d.forecast.map(row => `<tr><td>${row.year}</td><td>${bn(row.fcff)}</td><td>${bn(row.pv_fcff)}</td></tr>`).join('')}
          </tbody></table>
        </div>
      </div>
      <p class="tiny">${esc(d.note || '')}</p>`;
  }

  function renderSensitivity() {
    const body = q('#model-sensitivity tbody');
    if (!body || !state.data) return;
    const s = state.data.sensitivity;
    const head = `<tr><th>WACC \\ g</th>${s.growth_axis.map(g => `<th>${pct(g)}</th>`).join('')}</tr>`;
    const rows = s.grid.map((row, index) => `<tr><th>${pct(s.wacc_axis[index])}</th>` +
      row.map(cell => `<td>${cell.value_per_share_cny == null ? '—' : cell.value_per_share_cny.toFixed(2)}</td>`).join('') + '</tr>').join('');
    body.innerHTML = head + rows;
  }

  function renderScenarios() {
    const host = q('#model-scenario-table');
    if (!host || !state.data) return;
    const names = Object.keys(state.data.scenario_valuations);
    host.innerHTML = `<table><tbody>
      <tr><th>${esc(tr('model_scenario'))}</th><th>EV (CNY bn)</th><th>${esc(tr('model_equity'))} (CNY bn)</th><th>${esc(tr('model_per_share'))} (CNY)</th></tr>
      ${names.map(name => {
        const v = state.data.scenario_valuations[name];
        return `<tr><td>${esc(name)}</td><td>${bn(v.enterprise_value)}</td><td>${bn(v.equity_value)}</td><td>${v.value_per_share_cny == null ? '—' : v.value_per_share_cny.toFixed(2)}</td></tr>`;
      }).join('')}
    </tbody></table>`;
  }

  function renderProvenance() {
    const host = q('#model-provenance');
    if (!host || !state.data) return;
    const statements = state.data.historical.statements;
    const missing = state.data.coverage.missing_anywhere || [];
    let html = `<p class="tiny">${esc(tr('model_missing_note'))}: ${missing.length ? missing.map(esc).join(', ') : '—'}</p>`;
    html += '<table><tbody><tr><th>Year</th><th>Item</th><th>Page</th><th>Source chunk</th><th>Published</th></tr>';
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

  function collectAssumptions() {
    const assumptions = {};
    for (const input of document.querySelectorAll('#model-assumptions [data-key]')) {
      const key = input.dataset.key;
      const year = Number(input.dataset.year);
      const value = Number(input.value);
      if (!Number.isFinite(value)) continue;
      assumptions[key] = assumptions[key] || {};
      assumptions[key][year] = value / 100;
    }
    for (const input of document.querySelectorAll('#model-assumptions [data-scalar]')) {
      const key = input.dataset.scalar;
      const value = Number(input.value);
      if (!Number.isFinite(value)) continue;
      assumptions[key] = value / 100;
    }
    return assumptions;
  }

  async function recalculate() {
    const status = q('#model-status');
    show(status, esc(tr('model_recalculating')));
    try {
      state.data = await request('/api/model/000333?mode=' + currentMode(), {
        method: 'POST',
        body: JSON.stringify({ assumptions: collectAssumptions(), scenarios: ['base', 'bull', 'bear'] }),
      });
      render();
      show(status, esc(tr('model_recalculated')));
    } catch (error) {
      show(status, esc(tr('model_failed', { error: error.message })));
    }
  }

  function download(url, filename) {
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  function wire() {
    const recalc = q('#model-recalculate');
    if (recalc) recalc.onclick = () => recalculate().catch(() => {});
    const reset = q('#model-reset');
    if (reset) reset.onclick = () => load(true);
    const exportQuery = format =>
      `/api/model/000333/export?format=${format}&mode=${encodeURIComponent(currentMode())}`;
    const md = q('#model-download-md');
    if (md) md.onclick = () => download(exportQuery('markdown'), 'midea-model.md');
    const json = q('#model-download-json');
    if (json) json.onclick = () => download(exportQuery('json'), 'midea-model.json');
  }

  // Load the model produced by a reviewed session instead of the standalone demo.
  async function loadSession(sessionId) {
    const session = await request(`/api/review/sessions/${sessionId}`);
    if (!session.model_payload) {
      throw new Error(tr('review_model_locked'));
    }
    state.data = session.model_payload;
    state.session = session;
    state.scenario = 'base';
    const badge = q('#model-demo-badge');
    if (badge) badge.textContent = tr('model_review_bound');
    const hint = q('#model-session-hint');
    if (hint) {
      hint.textContent = tr('model_review_bound_hint',
                            { version: session.data_version });
      hint.classList.remove('hidden');
    }
    render();
  }

  // Render an externally supplied payload (e.g. the AI-assisted model) through the
  // exact same formatter used for the traditional model.
  window.alphaRenderModelPayload = (payload) => { state.data = payload; state.session = null; render(); };
  window.alphaLoadModel = load;
  window.alphaLoadModelSession = loadSession;
  window.alphaRenderModel = render;
  document.addEventListener('DOMContentLoaded', wire);
})();
