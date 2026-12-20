/* Knowledge-base + investigation-transparency views.
 *
 * Loaded after app.js. It reuses app.js globals (`qs`, `all`, `clean`, `t`,
 * `fmt`, `toast`, `req`, `metricName`, `inp`) through the window scope, and it
 * never mutates or translates financial data returned by the API.
 */
(function () {
  // Prefer the shared helper exported by app.js; fall back to a local lookup so
  // this module still works if it is ever loaded on its own.
  const q = window.qs || (s => document.querySelector(s));
  const qa = s => [...document.querySelectorAll(s)];
  const esc = window.clean;
  const tr = window.t;
  const metricName = window.metricName || (key => tr('metric_' + key));
  const state = { tab: 'facts', facts: [], procedures: [], episodes: [], health: null, trace: [], rag: [], retrieval: null };

  const lang = () => document.querySelector('#language')?.value === 'zh' ? 'zh' : 'en';
  const isZh = () => lang() === 'zh';
  const companyLabel = code => { const key = 'company_' + ({ '000333': 'midea', '000651': 'gree', '002594': 'byd' })[code]; const value = tr(key); return value === key ? String(code || '') : value; };
  const money = n => n == null ? '—' : Number(n).toLocaleString(isZh() ? 'zh-CN' : 'en-US', { maximumFractionDigits: 0 });
  const statusClass = s => ['CONTESTED', 'REVOKED'].includes(s) ? 'bad' : ['SUPERSEDED', 'CANDIDATE'].includes(s) ? 'neutral' : 'warn';
  const knowledgeStatusLabel = s => { const map = { APPROVED: 'k_health_approved', VERIFIED_PENDING_APPROVAL: 'k_health_pending', CANDIDATE: 'k_health_candidate', CONTESTED: 'k_health_contested', SUPERSEDED: 'k_health_superseded', REVOKED: 'k_health_revoked' }; return map[s] ? tr(map[s]) : String(s || '—'); };

  async function api(path, options) {
    const headers = { 'X-Workspace-ID': window.alphaWorkspaceId, 'Content-Type': 'application/json' };
    const response = await fetch(path, { ...options, headers: { ...headers, ...(options?.headers || {}) } });
    const text = await response.text();
    let body; try { body = JSON.parse(text); } catch { body = { detail: text }; }
    if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : JSON.stringify(body.detail || body).slice(0, 300));
    return body;
  }

  /* ------------------------------------------------------------------ */
  /* Transparency panel (rendered from the already-loaded report)        */
  /* ------------------------------------------------------------------ */

  function renderKnowledgeRetrieval(report) {
    const trusted = report.trusted_knowledge || {};
    const hints = report.rag_hints || [];
    const warnings = report.rag_warnings || [];
    const md = report.metadata || {};
    const claims = report.claims || [];
    const facts = [];
    Object.values(trusted.candidates || {}).forEach(entry => {
      (entry.facts || []).forEach(f => facts.push(f));
    });

    const wikiRows = facts.length ? facts.map(f => `
      <div class="history-item"><div>
        <b>${esc(f.fact_id)} · ${esc(metricName(f.metric))} ${f.fiscal_year} · ${esc(f.accounting_basis)}</b>
        <small>${esc((f.statement || '').slice(0, 200))}</small>
        <small>${esc(tr('k_approved_at'))}: ${esc(f.approved_at || '—')} · ${esc(tr('k_approved_by'))}: ${esc(f.approved_by || '—')}</small>
      </div><span class="status-tag neutral">${esc(tr('kr_reused'))}</span></div>`).join('')
      : `<div class="muted-box">${esc(tr('kr_none'))}</div>`;

    const coverage = (trusted.fully_covered_claim_ids || []).length;
    const partial = (trusted.partially_covered_claim_ids || []).length;
    const uncovered = (trusted.uncovered_claim_ids || []).length;

    const ragRows = hints.length ? hints.map(h => `
      <div class="history-item"><div>
        <b>${esc(h.hint_id)} · ${esc(h.hint_type)}</b>
        <small>${esc(h.summary)}</small>
        <small>${esc(tr('k_rag_checks'))}: ${esc((h.suggested_checks || []).join('; ').slice(0, 220))}</small>
        <small>ground_truth_allowed=false · numeric_verification_allowed=false</small>
      </div><span class="status-tag warn">${esc(tr('k_rag_readonly'))}</span></div>`).join('')
      : `<div class="muted-box">${esc(tr('kr_none'))}</div>`;
    const warningRows = warnings.length ? warnings.map(h => `
      <div class="history-item"><div><b>${esc(h.hint_id)} · ${esc(tr('ui_false_positive_warning'))}</b>
      <small>${esc(h.summary)}</small></div></div>`).join('') : '';

    const actionRows = `
      <div class="muted-box">
        ${esc(tr('kr_order'))}<br>
        ${esc(tr('kr_wiki'))}: ${coverage} ${esc(tr('kr_coverage_full'))} ·
        ${partial} ${esc(tr('kr_coverage_partial'))} ·
        ${uncovered} ${esc(tr('kr_coverage_none'))}<br>
        ${esc(tr('kr_rag'))}: ${hints.length} ${esc(tr('ui_hints'))}, ${warnings.length} ${esc(tr('ui_warnings'))}<br>
        ${esc(md.rag_influenced_plan ? tr('kr_rag_influenced') : tr('kr_rag_not_influenced'))}<br>
        ${esc(tr('kr_new_evidence'))}: ${esc(md.evidence_records || 0)} ${esc(tr('ui_records'))}
      </div>
      ${claims.map(c => `<div class="history-item"><div>
          <b>${esc(c.claim_id)} · ${esc(c.provenance_label || '—')}</b>
          <small>${esc(tr('k_rag_status'))}: ${esc(window.labelStatus ? window.labelStatus(c.verification_status) : c.verification_status)}
          · ${esc(tr('kr_rag'))}: ${esc((c.rag_hints_considered || []).join(', ') || '—')}</small>
        </div></div>`).join('')}`;

    return `<div class="panel-head"><div><h3>${esc(tr('kr_heading'))}</h3>
        <p>${esc(tr('kr_order'))}</p></div><span class="mini-tag">${esc(tr('ui_wiki_rag_flow'))}</span></div>
      <div class="two-col tight">
        <div><h4>${esc(tr('kr_wiki'))}</h4>
          <p class="tiny">${esc(tr('kr_wiki_note'))}</p>${wikiRows}</div>
        <div><h4>${esc(tr('kr_rag'))}</h4>
          <p class="tiny">${esc(tr('kr_rag_note'))}</p>${ragRows}${warningRows}</div>
      </div>
      <h4>${esc(tr('kr_action'))}</h4>${actionRows}`;
  }

  function drawRag() {
    const host = q('#k-rag');
    if (!host) return;
    const rows = state.rag || [];
    host.innerHTML = rows.length ? rows.map(h => `
      <div class="report-card">
        <div class="claim-top"><h4>${esc(h.hint_id)} · ${esc(h.hint_type)}</h4>
          <span class="status-tag warn">${esc(window.labelStatus ? window.labelStatus(h.status) : h.status)}</span></div>
        <p>${esc(h.summary)}</p>
        <div class="claim-meta">${esc(tr('k_rag_trust'))}: ${esc(h.trust_level)} ·
          ${esc(tr('k_rag_source'))}: ${esc((h.source_run_id || '—').slice(0, 16))}</div>
        ${(h.suggested_checks || []).length ? `<div class="claim-meta">${esc(tr('k_rag_checks'))}: ${esc(h.suggested_checks.join('; ').slice(0, 260))}</div>` : ''}
        ${(h.suggested_tools || []).length ? `<div class="claim-meta">${esc(tr('k_rag_tools'))}: ${esc(h.suggested_tools.join(', '))}</div>` : ''}
        ${(h.known_false_positive || []).length ? `<div class="claim-meta">${esc(tr('k_rag_false_positive'))}: ${esc(h.known_false_positive.join('; ').slice(0, 220))}</div>` : ''}
        ${(h.missing_evidence || []).length ? `<div class="claim-meta">${esc(tr('k_rag_missing'))}: ${esc(h.missing_evidence.join('; ').slice(0, 200))}</div>` : ''}
        <div class="muted-box">${esc(tr('k_rag_readonly'))} · ground_truth_allowed=false ·
          numeric_verification_allowed=false</div>
      </div>`).join('') : `<div class="muted-box">${esc(tr('k_empty'))}</div>`;
  }

  function renderTransparency(report) {
    const host = q('#agent-transparency');
    if (!host || !report) return;
    const md = report.metadata || {};
    const plans = report.plans || [];
    const hypotheses = report.hypotheses || [];
    const rounds = report.reflection_rounds || [];
    const gates = report.gate_decisions || [];
    const claims = report.claims || [];
    const registry = report.evidence_registry || {};
    const stats = registry.statistics || {};

    const hypothesisHtml = hypotheses.length ? hypotheses.map(h =>
      `<div class="history-item"><div><b>${esc(h.hypothesis_id)} · v${h.hypothesis_version} · ${esc(h.kind)}</b>
       <small>${esc((h.statement || '').slice(0, 220))}</small></div>
       <span class="status-tag ${statusClass(h.status)}">${esc(window.labelStatus ? window.labelStatus(h.status) : h.status)}</span></div>`).join('')
      : `<div class="muted-box">${esc(tr('tr_none'))}</div>`;

    const plannerHtml = plans.length ? plans.map(p =>
      `<div class="round-card"><strong>${esc(tr('tr_round'))} ${p.round}</strong>
       <span>${esc(p.planner_mode)} · ${(p.tasks || []).length} ${esc(tr('tr_planned'))}</span>
       <p>${esc((p.rationale || '').slice(0, 320))}</p>
       ${(p.procedural_memory || []).length ? `<p><small>${esc(tr('k_procedures'))}: ${(p.procedural_memory || []).map(x => esc(x.title)).join(' · ')}</small></p>` : ''}
       ${(p.tasks || []).length ? `<p><small>${(p.tasks || []).map(x => esc((x.candidate_tools || [])[0] || '')).join(' → ')}</small></p>` : ''}
      </div>`).join('') : `<div class="muted-box">${esc(tr('tr_none'))}</div>`;

    const gainHtml = rounds.length ? rounds.map(r =>
      `<div class="history-item"><div><b>${esc(tr('tr_round'))} ${r.round} · ${esc(r.information_gain_class)}</b>
       <small>${esc(tr('tr_new_evidence'))}: ${(r.new_valid_evidence || []).length} ·
       ${esc(tr('tr_dup'))}: ${r.tool_duplication_count || 0} ·
       ${esc(tr('tr_decision'))}: ${esc(r.continue_decision)}</small></div>
       <span class="status-tag neutral">${esc(tr('ui_score'))} ${r.information_gain_score || 0}</span></div>`).join('')
      : `<div class="muted-box">${esc(tr('tr_none'))}</div>`;

    const verifierHtml = claims.length ? claims.map(c =>
      `<div class="history-item"><div><b>${esc(c.claim_id)}</b>
       <small>${esc(tr('ui_numeric'))}: ${esc(c.numeric_status || '—')} · ${esc(tr('ui_causal'))}: ${esc(c.causal_status || '—')} ·
       ${esc(tr('tr_status'))}: ${esc(window.labelStatus ? window.labelStatus(c.verification_status) : c.verification_status)}</small></div>
       <span class="status-tag ${statusClass(c.verification_status)}">${esc(window.labelStatus ? window.labelStatus(c.verification_status) : c.verification_status)}</span></div>`).join('')
      : `<div class="muted-box">${esc(tr('tr_none'))}</div>`;

    const gateHtml = gates.length ? (() => {
      const byGate = {};
      gates.forEach(g => {
        const key = g.gate + ':' + g.decision;
        byGate[key] = (byGate[key] || 0) + 1;
      });
      return Object.entries(byGate).map(([key, count]) => {
        const [gate, decision] = key.split(':');
        const blocked = decision === 'STOP' || decision === 'NEED_HUMAN';
        return `<div class="history-item"><div><b>${esc(gate)}</b><small>${esc(decision)}</small></div>
                <span class="status-tag ${blocked ? 'bad' : 'neutral'}">${count}</span></div>`;
      }).join('');
    })() : `<div class="muted-box">${esc(tr('tr_none'))}</div>`;

    const unresolved = claims.filter(c => ['INSUFFICIENT', 'UNRESOLVED_DISCLOSURE_CONFLICT'].includes(c.verification_status));
    const unresolvedHtml = unresolved.length ? unresolved.map(c =>
      `<div class="history-item"><div><b>${esc(c.claim_id)}</b><small>${esc((c.missing_evidence || []).join('; ').slice(0, 240))}</small></div>
       <span class="status-tag warn">${esc(window.labelStatus ? window.labelStatus(c.verification_status) : c.verification_status)}</span></div>`).join('')
      : `<div class="muted-box">${esc(tr('tr_none'))}</div>`;

    host.innerHTML = renderKnowledgeRetrieval(report) + `
      <div class="panel-head"><div><h3>${esc(tr('tr_heading'))}</h3>
      <p>${esc(report.summary || '')}</p></div>
      <span class="mini-tag">${esc(md.workflow || 'planner+investigator+verifier')}</span></div>
      <div class="two-col tight">
        <div><h4>${esc(tr('tr_planner'))}</h4>${plannerHtml}</div>
        <div><h4>${esc(tr('tr_hypotheses'))}</h4>${hypothesisHtml}</div>
      </div>
      <div class="two-col tight">
        <div><h4>${esc(tr('tr_verifier'))}</h4>${verifierHtml}</div>
        <div><h4>${esc(tr('tr_gain'))}</h4>${gainHtml}</div>
      </div>
      <div class="two-col tight">
        <div><h4>${esc(tr('tr_gates'))}</h4>${gateHtml}</div>
        <div><h4>${esc(tr('tr_unresolved'))}</h4>${unresolvedHtml}</div>
      </div>
      <div class="muted-box">
        <b>${esc(tr('tr_tools'))}</b>: ${md.tool_calls || 0} ·
        <b>${esc(tr('tr_cache'))}</b>: ${md.cache_hits || 0} ·
        <b>${esc(tr('tr_tokens'))}</b>: ${md.api_tokens || 0} (${md.api_requests || 0} ${esc(tr('ui_requests'))}) ·
        <b>${esc(tr('tr_wiki'))}</b>: ${md.wiki_reused_claim_count || 0} ${esc(tr('tr_reused'))} ·
        ${esc(tr('ui_evidence_records'))}: ${stats.literal_match_denominator || stats.total || 0}
        (${esc(tr('ui_digit_literal_match'))} ${stats.literal_match_count || 0}/${stats.literal_match_denominator || stats.total || 0}
        ${stats.traceable_percent == null ? '' : ' · ' + stats.traceable_percent + '%'})
        <small> · ${esc(tr('ui_levels'))} ${esc(JSON.stringify(stats.level_counts || {}))} ·
        ${esc(tr('ui_context_verified'))} ${stats.context_verified_count || 0} ·
        ${esc(tr('ui_human_verified'))} ${stats.human_verified_count || 0}</small>
      </div>
      <details><summary>${esc(tr('tr_evidence')) || 'Evidence localisation levels'}</summary>
        <div class="table-scroll"><table><thead><tr>
          <th>${esc(tr('ui_evidence'))}</th><th>${esc(tr('ui_metric'))}</th><th>${esc(tr('ui_page'))}</th><th>${esc(tr('ui_level'))}</th><th>${esc(tr('ui_status'))}</th>
        </tr></thead><tbody>
        ${(registry.evidence || []).slice(0, 60).map(e => `<tr>
          <td><code>${esc(String(e.evidence_id || '').slice(0, 12))}</code></td>
          <td>${esc(e.metric || '—')}</td><td>${esc(e.page == null ? '—' : e.page)}</td>
          <td>${esc(e.evidence_level || tr('ui_unlocated'))}</td>
          <td>${esc(e.verification_status ? (window.labelStatus ? window.labelStatus(e.verification_status) : e.verification_status) : '—')}</td></tr>`).join('')}
        </tbody></table></div>
        <p class="tiny">${esc(tr('ui_evidence_level_note'))}</p>
      </details>
      <details><summary>${esc(tr('tr_raw'))}</summary>
        <pre class="raw">${esc(JSON.stringify({ metadata: md, plans, hypotheses, reflection_rounds: rounds, gate_decisions: gates }, null, 1).slice(0, 40000))}</pre>
      </details>`;
    host.classList.remove('hidden');
  }
  window.ALPHA_RENDER_TRANSPARENCY = renderTransparency;

  /* ------------------------------------------------------------------ */
  /* Knowledge base tabs                                                */
  /* ------------------------------------------------------------------ */

  function drawHealth() {
    const host = q('#k-health');
    if (!host) return;
    const h = state.health;
    if (!h) { host.innerHTML = `<div class="muted-box">${esc(tr('tr_none'))}</div>`; return; }
    const facts = h.facts || {};
    const rows = [
      ['k_health_total', h.facts_total || 0],
      ['k_health_approved', facts.APPROVED || 0],
      ['k_health_pending', facts.VERIFIED_PENDING_APPROVAL || 0],
      ['k_health_candidate', facts.CANDIDATE || 0],
      ['k_health_contested', facts.CONTESTED || 0],
      ['k_health_superseded', facts.SUPERSEDED || 0],
      ['k_health_revoked', facts.REVOKED || 0],
    ];
    const fts = h.fts || {};
    host.innerHTML = `<div class="table-scroll"><table><thead><tr>
        <th>${esc(tr('k_status'))}</th><th>${esc(tr('ui_count'))}</th></tr></thead><tbody>
        ${rows.map(([k, v]) => `<tr><td>${esc(tr(k))}</td><td>${v}</td></tr>`).join('')}
        </tbody></table></div>
      <div class="muted-box">${esc(tr('k_fts'))}: ${esc(fts.available ? tr('k_fts_available') : tr('k_fts_unavailable'))}
        ${fts.tokenizer && fts.tokenizer !== 'none' ? ' · ' + esc(tr('ui_tokenizer')) + ': ' + esc(fts.tokenizer) : ''}</div>
      <div class="muted-box"><b>${esc(tr('k_procedures'))}</b>: ${JSON.stringify(h.procedures || {})} ·
        <b>${esc(tr('k_episodes'))}</b>: ${JSON.stringify(h.episodes || {})}</div>`;
  }

  function factCard(fact) {
    return `<div class="report-card" data-fact="${esc(fact.fact_id)}">
      <div class="claim-top"><h4>${esc(fact.fact_id)} · ${esc(metricName(fact.metric))} ${fact.fiscal_year} · ${esc(companyLabel(fact.company))}</h4>
        <span class="status-tag ${statusClass(fact.knowledge_status)}">${esc(knowledgeStatusLabel(fact.knowledge_status))}</span></div>
      <p>${esc(fact.statement)}</p>
      <div class="claim-meta">
        ${esc(tr('k_basis'))}: ${esc(fact.accounting_basis)} · ${esc(tr('k_scope'))}: ${esc(fact.accounting_scope)} ·
        ${esc(tr('k_value'))}: ${money(fact.numeric_value_cny)} ·
        ${esc(tr('k_period'))}: ${esc(fact.applicable_period || '—')}
      </div>
      <div class="claim-meta">
        ${esc(tr('k_publication'))}: ${esc((fact.source_publication_dates || []).join(', ') || '—')} ·
        ${esc(tr('k_sources'))}: ${esc((fact.source_ids || []).join(', ').slice(0, 160))}
      </div>
      <div class="claim-meta">
        ${esc(tr('k_approved_by'))}: ${esc(fact.approved_by || '—')} ·
        ${esc(tr('k_approved_at'))}: ${esc(fact.approved_at || '—')}
        ${fact.superseded_by ? ' · ' + esc(tr('k_superseded_by')) + ': ' + esc(fact.superseded_by) : ''}
      </div>
      <div class="report-buttons">
        ${fact.knowledge_status === 'VERIFIED_PENDING_APPROVAL' || fact.knowledge_status === 'CONTESTED'
          ? `<button class="outline approve-fact" data-id="${esc(fact.fact_id)}">${esc(tr('k_approve'))}</button>` : ''}
        ${['APPROVED', 'VERIFIED_PENDING_APPROVAL', 'CONTESTS'].includes(fact.knowledge_status) || fact.knowledge_status === 'CONTESTED'
          ? `<button class="outline revoke-fact" data-id="${esc(fact.fact_id)}">${esc(tr('k_revoke'))}</button>` : ''}
        <button class="outline detail-fact" data-id="${esc(fact.fact_id)}">${esc(tr('k_details'))}</button>
      </div>
      <div class="fact-detail hidden" id="fact-detail-${esc(fact.fact_id)}"></div>
    </div>`;
  }

  function drawFacts() {
    const host = q('#k-facts');
    if (!host) return;
    host.innerHTML = state.facts.length
      ? state.facts.map(factCard).join('')
      : `<div class="muted-box">${esc(tr('k_empty'))}</div>`;
    qa('#k-facts .approve-fact').forEach(b => b.onclick = () => actFact(b.dataset.id, 'approve'));
    qa('#k-facts .revoke-fact').forEach(b => b.onclick = () => actFact(b.dataset.id, 'revoke'));
    qa('#k-facts .detail-fact').forEach(b => b.onclick = () => showFact(b.dataset.id));
  }

  async function showFact(id) {
    const host = document.getElementById('fact-detail-' + id);
    if (!host) return;
    try {
      const detail = await api('/api/memory/facts/' + encodeURIComponent(id));
      host.innerHTML = `<div class="muted-box"><b>${esc(tr('k_relations'))}</b>
        ${(detail.relations || []).map(r => `<div>${esc(r.from_type)}:${esc(r.from_id)} → ${esc(r.relation)} → ${esc(r.to_type)}:${esc(r.to_id)}</div>`).join('') || '—'}
        </div><pre class="raw">${esc(JSON.stringify(detail.fact, null, 1))}</pre>`;
      host.classList.remove('hidden');
    } catch (error) { window.toast?.(error.message, true); }
  }

  async function actFact(id, action) {
    const reason = action === 'revoke' ? (window.prompt(tr('k_reason')) || '') : '';
    if (action === 'revoke' && !reason) return;
    try {
      await api(`/api/memory/facts/${encodeURIComponent(id)}/${action}`, {
        method: 'POST',
        body: JSON.stringify({ reason, approved_by: 'analyst:ui' }),
      });
      window.toast?.(tr('k_action_done'));
      await loadKnowledge();
    } catch (error) { window.toast?.(tr('k_action_failed', { error: error.message }), true); }
  }

  function drawProcedures() {
    const host = q('#k-procedures');
    if (!host) return;
    host.innerHTML = state.procedures.length ? state.procedures.map(p => `
      <div class="report-card">
        <div class="claim-top"><h4>${esc(p.title)}</h4>
          <span class="status-tag ${statusClass(p.review_status)}">${esc(knowledgeStatusLabel(p.review_status))}</span></div>
        <div class="claim-meta">${esc(tr('k_procedure_scenarios'))}: ${esc((p.applicable_scenarios || []).join(', '))}</div>
        <div class="claim-meta">${esc(tr('k_procedure_tools'))}: ${esc((p.recommended_tools || []).join(' → '))}</div>
        <div class="claim-meta">${esc(tr('k_procedure_uses'))}: ${p.successful_uses || 0} / ${p.unsuccessful_uses || 0} ·
          ${esc(tr('k_procedure_review'))}: ${esc(knowledgeStatusLabel(p.review_status))}</div>
        ${(p.known_failure_modes || []).length ? `<div class="claim-meta">${esc(tr('k_episode_gaps'))}: ${esc(p.known_failure_modes.join('; ').slice(0, 220))}</div>` : ''}
        ${p.review_status !== 'APPROVED' ? `<div class="report-buttons"><button class="outline approve-proc" data-id="${esc(p.procedure_id)}">${esc(tr('k_procedure_approve'))}</button></div>` : ''}
      </div>`).join('') : `<div class="muted-box">${esc(tr('k_empty'))}</div>`;
    qa('#k-procedures .approve-proc').forEach(b => b.onclick = async () => {
      try {
        await api(`/api/memory/procedures/${encodeURIComponent(b.dataset.id)}/approve`,
          { method: 'POST', body: JSON.stringify({ approved_by: 'analyst:ui' }) });
        window.toast?.(tr('k_action_done'));
        await loadKnowledge();
      } catch (error) { window.toast?.(tr('k_action_failed', { error: error.message }), true); }
    });
  }

  function drawEpisodes() {
    const host = q('#k-episodes');
    if (!host) return;
    host.innerHTML = state.episodes.length ? state.episodes.map(e => `
      <div class="report-card">
        <div class="claim-top"><h4>${esc(e.episode_id)} · ${esc(companyLabel(e.company))} ${e.year}</h4>
          <span class="status-tag ${statusClass(e.review_status)}">${esc(knowledgeStatusLabel(e.review_status))}</span></div>
        <div class="claim-meta">${esc(tr('k_episode_strategy'))}: ${esc((e.effective_strategy || '—').slice(0, 200))}</div>
        <div class="claim-meta">${esc(tr('k_episode_resolution'))}: ${esc((e.resolution || '—').slice(0, 240))}</div>
        <div class="claim-meta">${esc(tr('k_episode_cost'))}: ${e.tool_calls || 0} / ${e.tokens || 0} ·
          ${esc(tr('ui_run_short'))} ${esc((e.run_id || '').slice(0, 12))}</div>
        ${(e.missing_evidence || []).length ? `<div class="claim-meta">${esc(tr('k_episode_gaps'))}: ${esc(e.missing_evidence.join('; ').slice(0, 200))}</div>` : ''}
        <div class="muted-box">${esc(tr('k_episode_note'))}</div>
        <div class="report-buttons">
          <button class="outline approve-ep" data-id="${esc(e.episode_id)}">${esc(tr('k_episode_approve'))}</button>
          <button class="outline reject-ep" data-id="${esc(e.episode_id)}">${esc(tr('k_episode_reject'))}</button>
          ${e.review_status === 'APPROVED' ? `<button class="outline promote-ep" data-id="${esc(e.episode_id)}">${esc(tr('k_episode_promote'))}</button>` : ''}
        </div>
      </div>`).join('') : `<div class="muted-box">${esc(tr('k_empty'))}</div>`;

    qa('#k-episodes .approve-ep').forEach(b => b.onclick = () => reviewEpisode(b.dataset.id, 'APPROVED'));
    qa('#k-episodes .reject-ep').forEach(b => b.onclick = () => reviewEpisode(b.dataset.id, 'REJECTED'));
    qa('#k-episodes .promote-ep').forEach(b => b.onclick = async () => {
      try {
        await api(`/api/memory/episodes/${encodeURIComponent(b.dataset.id)}/promote`,
          { method: 'POST', body: JSON.stringify({ approved_by: 'analyst:ui' }) });
        window.toast?.(tr('k_action_done'));
        await loadKnowledge();
      } catch (error) { window.toast?.(tr('k_action_failed', { error: error.message }), true); }
    });
  }

  async function reviewEpisode(id, decision) {
    try {
      await api(`/api/memory/episodes/${encodeURIComponent(id)}/review`,
        { method: 'POST', body: JSON.stringify({ decision, reviewed_by: 'analyst:ui' }) });
      window.toast?.(tr('k_action_done'));
      await loadKnowledge();
    } catch (error) { window.toast?.(tr('k_action_failed', { error: error.message }), true); }
  }

  function drawTrace() {
    const host = q('#k-trace');
    if (!host) return;
    const retrievalBox = state.retrieval ? `
      <div class="muted-box"><b>${esc(tr('k_retrieval'))}</b> · ${esc(tr('k_fts'))}:
        ${esc(state.retrieval.fts?.available ? tr('k_fts_available') : tr('k_fts_unavailable'))} ·
        ${esc(tr('k_semantic'))}: ${esc(state.retrieval.semantic?.verdict || '—')}
        ${state.retrieval.semantic?.llm_used ? ' (' + esc(tr('ui_llm_call_one')) + ')' : ''}</div>
      ${(state.retrieval.candidates || []).map(c => `
        <div class="history-item"><div><b>${esc(c.fact.fact_id)} · ${esc(metricName(c.fact.metric))} ${c.fact.fiscal_year}</b>
          <small>${esc(tr('k_reasons'))}: ${esc((c.reasons || []).join(', '))}</small>
          <small>${esc(c.eligibility)}</small></div>
          <span class="status-tag ${c.eligible ? 'neutral' : 'warn'}">${esc(c.eligible ? tr('k_eligible') : tr('k_not_eligible'))}</span></div>`).join('')}` : '';

    host.innerHTML = retrievalBox + (state.trace.length ? state.trace.map(row => `
      <div class="history-item"><div>
        <b>${esc(row.memory_type)} · ${esc((row.query || '').slice(0, 120))}</b>
        <small>${esc(tr('k_trace_retrieved'))}: ${esc((row.retrieved_ids || []).join(', ').slice(0, 160))}</small>
        <small>${esc(tr('k_trace_selected'))}: ${esc((row.selection_reason || '').slice(0, 200))}</small>
        <small>${esc(tr('k_trace_llm'))}: ${row.llm_used ? esc(tr('ui_yes')) : esc(tr('ui_no'))} ·
          ${esc(tr('k_trace_saved'))}: ${row.tool_calls_saved || 0} ·
          ${esc(tr('k_reusable') || 'reused')}: ${esc((row.reused_fact_ids || []).join(', ').slice(0, 120))}</small>
      </div></div>`).join('') : `<div class="muted-box">${esc(tr('tr_none'))}</div>`);
  }

  async function searchKnowledge() {
    const input = q('#k-search-input');
    const query = (input?.value || '').trim();
    if (query.length < 2) { state.retrieval = null; drawTrace(); return; }
    try {
      const asof = q('#asof')?.value || '';
      const url = `/api/memory/retrieve?q=${encodeURIComponent(query)}&top_k=8`
        + (asof ? `&as_of_date=${encodeURIComponent(asof)}` : '');
      state.retrieval = await api(url);
      state.tab = 'trace';
      switchKnowledgeTab('trace');
      drawTrace();
    } catch (error) { window.toast?.(error.message, true); }
  }

  function switchKnowledgeTab(tab) {
    state.tab = tab;
    qa('[data-ktab]').forEach(node => node.classList.toggle('active', node.dataset.ktab === tab));
    qa('[data-kpanel]').forEach(node => node.classList.toggle('hidden', node.dataset.kpanel !== tab));
    if (tab === 'health') drawHealth();
    if (tab === 'facts') drawFacts();
    if (tab === 'procedures') drawProcedures();
    if (tab === 'episodes') drawEpisodes();
    if (tab === 'trace') drawTrace();
    if (tab === 'rag') drawRag();
  }

  async function loadKnowledge() {
    try {
      const [facts, procedures, episodes, health, trace, rag] = await Promise.all([
        api('/api/memory/facts?limit=200'),
        api('/api/memory/procedures?limit=200'),
        api('/api/memory/episodes?limit=200'),
        api('/api/memory/health'),
        api('/api/memory/reuse-trace?limit=100'),
        api('/api/memory/rag?limit=200'),
      ]);
      state.facts = facts.facts || [];
      state.procedures = procedures.procedures || [];
      state.episodes = episodes.episodes || [];
      state.health = health.health || null;
      state.trace = trace.trace || [];
      state.rag = rag.hints || [];
      switchKnowledgeTab(state.tab);
    } catch (error) { window.toast?.(error.message, true); }
  }

  function wire() {
    const nav = document.querySelector('.nav-item[data-tab="knowledge"]');
    if (nav) nav.addEventListener('click', () => { loadKnowledge(); });
    qa('[data-ktab]').forEach(node => node.addEventListener('click', () => switchKnowledgeTab(node.dataset.ktab)));
    const search = q('#k-search-btn');
    if (search) search.addEventListener('click', searchKnowledge);
    const input = q('#k-search-input');
    if (input) input.addEventListener('keydown', event => { if (event.key === 'Enter') searchKnowledge(); });
    const refresh = q('#k-refresh');
    if (refresh) refresh.addEventListener('click', () => loadKnowledge());
    const language = q('#language');
    if (language) language.addEventListener('change', () => {
      if (document.querySelector('#tab-knowledge')?.classList.contains('active')) loadKnowledge();
      if (window.alphaLastReport) renderTransparency(window.alphaLastReport);
    });
  }

  document.addEventListener('DOMContentLoaded', wire);
  window.alphaLoadKnowledge = loadKnowledge;
  window.alphaRenderTransparency = renderTransparency;
  window.alphaRedrawKnowledge = () => { if (state.facts.length || state.procedures.length || state.episodes.length || state.health || state.trace.length || state.rag.length) { if (state.tab === 'health') drawHealth(); else if (state.tab === 'facts') drawFacts(); else if (state.tab === 'procedures') drawProcedures(); else if (state.tab === 'episodes') drawEpisodes(); else if (state.tab === 'trace') drawTrace(); else if (state.tab === 'rag') drawRag(); } };
})();
