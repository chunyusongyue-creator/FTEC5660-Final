/* Bridge an investigation run into the review workspace.
 *
 * It only links records that already exist: the run id comes from the page state, and
 * the review session is created unapproved. Nothing here approves data or writes Wiki.
 */
(function () {
  'use strict';
  const q = s => document.querySelector(s);
  const tr = typeof window.t === 'function' ? window.t : k => k;
  const esc = typeof window.clean === 'function' ? window.clean : s => String(s ?? '');

  function currentRunId() {
    const input = q('#load-run-id');
    if (input && input.value) return input.value.trim();
    const last = q('#last-run-card');
    const text = last ? last.textContent : '';
    const match = text && text.match(/[0-9a-f]{16,}/i);
    return match ? match[0] : '';
  }

  function insertButton() {
    const detail = q('#report-detail');
    if (!detail || q('#review-from-run')) return;
    if (!detail.textContent || detail.textContent.length < 40) return;
    const runId = currentRunId();
    if (!runId) return;
    const host = document.createElement('div');
    host.className = 'row-actions';
    host.innerHTML = `<button class="primary" id="review-from-run">`
      + `${esc(tr('bridge_review'))}</button>`
      + `<span class="tiny" id="bridge-note">${esc(tr('bridge_note'))}</span>`;
    detail.parentNode.insertBefore(host, detail);
    q('#review-from-run').onclick = () => openReview(runId);
  }

  async function openReview(runId) {
    const note = q('#bridge-note');
    if (note) note.textContent = tr('bridge_working');
    try {
      const headers = { 'Content-Type': 'application/json' };
      if (window.alphaWorkspaceId) headers['X-Workspace-ID'] = window.alphaWorkspaceId;
      const response = await fetch('/api/review/sessions', {
        method: 'POST', headers,
        body: JSON.stringify({ run_id: runId }),
      });
      const body = await response.json();
      if (!response.ok) throw new Error(body.detail || ('HTTP ' + response.status));
      window.alphaReviewState = window.alphaReviewState || {};
      window.alphaReviewState.session = body;
      window.alphaReviewRunId = runId;
      q('.nav-item[data-tab="review"]')?.click();
      if (window.alphaLoadReview) await window.alphaLoadReview();
      if (note) {
        note.textContent = `${tr('bridge_created')} ${body.session_id} · `
          + `${tr('bridge_pit')} ${body.as_of_date} · ${body.status}`;
      }
    } catch (error) {
      if (note) note.textContent = error.message;
    }
  }

  document.addEventListener('DOMContentLoaded', () => {
    const detail = q('#report-detail');
    if (detail) {
      new MutationObserver(insertButton).observe(detail, { childList: true, subtree: true });
    }
    document.querySelectorAll('.nav-item[data-tab="reports"]').forEach(button => {
      button.addEventListener('click', () => setTimeout(insertButton, 400));
    });
  });

  window.alphaReviewFromRun = openReview;
})();
