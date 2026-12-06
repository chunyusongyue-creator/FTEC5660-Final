/* AI forecast assumptions panel.
 *
 * Presentation and orchestration only: the backend validates every proposal, and the
 * Python model recomputes the forecast from approved assumptions. Nothing here can
 * invent an assumption or bypass the paid authorisation check.
 */
(function () {
  'use strict';
  const q = window.qs || (s => document.querySelector(s));
  const esc = typeof window.clean === 'function' ? window.clean : (s => String(s ?? ''));
  const tr = typeof window.t === 'function' ? window.t : k => k;
  const mode = () => window.alphaModelMode || 'uploaded';
  // The fixed demo has an immutable research PIT on the server (2025-03-30). The
  // page must not forward an unrelated session date into that mode, otherwise the
  // request looks as if the demo used a different boundary.
  const pit = () => {
    if (mode() === 'fixed_demo') return null;
    const session = window.alphaReviewState && window.alphaReviewState.session;
    return session ? session.as_of_date : null;
  };
  const state = { proposals: [], assisted: false };

  async function request(url, options) {
    const response = await fetch(url, options);
    const text = await response.text();
    let body;
    try { body = JSON.parse(text); } catch { body = { detail: text }; }
    if (!response.ok) {
      throw new Error(typeof body.detail === 'string' ? body.detail
        : JSON.stringify(body.detail || body).slice(0, 240));
    }
    return body;
  }

  function show(id, html, visible = true) {
    const node = q(id);
    if (!node) return;
    node.innerHTML = html;
    node.classList.toggle('hidden', !visible);
  }

  function format(value) {
    if (value == null) return '—';
    return (Number(value) * 100).toFixed(2) + '%';
  }

  function statusLabel(row) {
    if (row.approval_status === 'APPROVED') return tr('ai_approved');
    if (row.approval_status === 'REJECTED') return tr('ai_rejected');
    if (row.validation_status === 'VERIFIED') return tr('ai_verified');
    return tr('ai_invalid');
  }

  function render() {
    const tag = q('#ai-mode-tag');
    if (tag) tag.textContent = tr(state.assisted ? 'ai_assisted_active'
      : 'ai_traditional_active');
    const toggle = q('#ai-toggle-model');
    if (toggle) {
      const key = state.assisted ? 'ai_traditional_model' : 'ai_assisted_model';
      toggle.setAttribute('data-i18n', key);
      toggle.textContent = tr(key);
    }
    const host = q('#ai-table');
    if (!host) return;
    if (!state.proposals.length) {
      host.innerHTML = `<div class="muted-box">${esc(tr('ai_no_proposals'))}</div>`;
      return;
    }
    const rows = state.proposals.map(row => {
      const trad = row.traditional == null ? null : Number(row.traditional);
      const proposed = row.proposed == null ? null : Number(row.proposed);
      const diff = (trad == null || proposed == null) ? null : proposed - trad;
      const decidable = row.validation_status === 'VERIFIED'
        && row.approval_status === 'PROPOSED';
      return `<tr>
        <td>${esc(row.driver)}</td>
        <td class="num">${format(trad)}</td>
        <td class="num">${format(proposed)}</td>
        <td class="num">${diff == null ? '—' : (diff >= 0 ? '+' : '')
          + (diff * 100).toFixed(2) + 'pp'}</td>
        <td><span class="mini-tag">${esc(statusLabel(row))}</span></td>
        <td>${decidable ? `<button class="outline small" data-apply="${esc(row.proposal_id)}">${esc(tr('ai_apply'))}</button>
          <button class="outline small" data-reject="${esc(row.proposal_id)}">${esc(tr('ai_reject'))}</button>`
          : '—'}</td></tr>`;
    }).join('');
    host.innerHTML = `<table><thead><tr><th>${esc(tr('ai_driver'))}</th>
      <th>${esc(tr('ai_traditional'))}</th><th>${esc(tr('ai_proposed'))}</th>
      <th>${esc(tr('ai_difference'))}</th><th>${esc(tr('ai_status'))}</th>
      <th>${esc(tr('ai_action'))}</th></tr></thead><tbody>${rows}</tbody></table>`;
    host.querySelectorAll('[data-apply]').forEach(button => {
      button.onclick = () => decide(button.dataset.apply, 'APPROVED');
    });
    host.querySelectorAll('[data-reject]').forEach(button => {
      button.onclick = () => decide(button.dataset.reject, 'REJECTED');
    });
  }

  async function load() {
    try {
      const params = new URLSearchParams({ mode: mode() });
      const asOf = pit();
      if (asOf) params.set('as_of', asOf);
      const payload = await request('/api/model/000333/ai-proposals?' + params);
      state.proposals = payload.proposals || [];
      render();
    } catch (error) {
      show('#ai-status', esc(error.message));
    }
  }

  async function investigate() {
    if (!q('#ai-confirm-paid')?.checked) {
      show('#ai-status', esc(tr('ai_not_authorised')));
      return;
    }
    show('#ai-status', esc(tr('ai_investigate')) + '…');
    try {
      const payload = await request('/api/model/000333/ai-investigate', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: mode(), as_of: pit(), confirm_paid: true }),
      });
      if (payload.status === 'AI_NOT_CONFIGURED') {
        show('#ai-status', esc(tr('ai_not_configured')));
        return;
      }
      if (payload.status === 'AI_NOT_AUTHORISED') {
        show('#ai-status', esc(tr('ai_not_authorised')));
        return;
      }
      show('#ai-status', esc(payload.status || 'OK'));
      await load();
    } catch (error) {
      show('#ai-status', esc(error.message));
    }
  }

  async function decide(proposalId, decision) {
    try {
      await request('/api/model/000333/ai-decide', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode: mode(), as_of: pit(),
                               decisions: { [proposalId]: decision } }),
      });
      await load();
    } catch (error) {
      show('#ai-status', esc(error.message));
    }
  }

  async function toggleModel() {
    if (!state.assisted) {
      const params = new URLSearchParams({ mode: mode() });
      const asOf = pit();
      if (asOf) params.set('as_of', asOf);
      try {
        const payload = await request('/api/model/000333/ai-model?' + params);
        if (window.alphaRenderModelPayload) window.alphaRenderModelPayload(payload);
        state.assisted = true;
      } catch (error) {
        show('#ai-status', esc(error.message));
        return;
      }
    } else if (window.alphaLoadModel) {
      await window.alphaLoadModel();
      state.assisted = false;
    }
    render();
  }

  document.addEventListener('DOMContentLoaded', () => {
    const investigateButton = q('#ai-investigate');
    if (investigateButton) investigateButton.onclick = investigate;
    const toggleButton = q('#ai-toggle-model');
    if (toggleButton) toggleButton.onclick = toggleModel;
    load();
  });

  window.alphaLoadAiProposals = load;
  window.alphaAiAssisted = () => state.assisted;
})();
