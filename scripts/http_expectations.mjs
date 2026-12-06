/**
 * Expected-negative HTTP accounting.
 *
 * A browser test sometimes intends to receive 404 or 409. Those responses must not be
 * reported as unexpected API failures, but nothing may be ignored by status code
 * alone. Each expectation is registered as (path, status) and absorbs exactly one
 * observed response; a second occurrence stays unexpected.
 */

export function pathOf(url) {
  try {
    return new URL(url, 'http://127.0.0.1').pathname;
  } catch {
    return String(url || '');
  }
}

export function consumeExpected(observed, expected) {
  const remaining = (expected || []).map(item => ({
    path: pathOf(item.url || item.path || ''),
    status: Number(item.status),
    used: false,
  }));
  const unexpected = [];
  for (const item of observed || []) {
    const path = pathOf(item.url);
    const status = Number(item.status);
    const slot = remaining.find(entry => !entry.used
      && entry.path === path && entry.status === status);
    if (slot) {
      slot.used = true;
      continue;
    }
    unexpected.push(item);
  }
  return { unexpected, matched: remaining.filter(entry => entry.used).length,
           unmatched: remaining.filter(entry => !entry.used) };
}
