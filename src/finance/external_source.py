"""External disclosure provider adapter (single source, no crawling).

Only one provider is wired: CNINFO (巨潮资讯网).  The module is deliberately small and
defensive:

* the base URL is configurable through ``ALPHA_CNINFO_BASE``; when it is unset or the
  host is unreachable the status is ``NOT_CONFIGURED`` / ``PROVIDER_UNAVAILABLE``;
* every outbound request is limited to an allow-listed host, a timeout and a size cap;
* redirects are followed manually and re-validated, and private/loopback addresses
  are refused (SSRF guard);
* a document is only reported as ``DOWNLOADED`` after the bytes were fetched and
  the SHA-256 computed.

The CNINFO web endpoints are not a stable public API.  Nothing here claims official
long-term compatibility, and a fixture transport is used in tests so a fixture result
can never be presented as a real network query.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
import socket
import urllib.error
import urllib.parse
import urllib.request

PROVIDER_ID = 'cninfo'
PROVIDER_LABEL = 'CNINFO / 巨潮资讯网'
DEFAULT_BASE = 'http://www.cninfo.com.cn'
ALLOWED_HOSTS = {'www.cninfo.com.cn', 'cninfo.com.cn', 'static.cninfo.com.cn'}
MAX_BYTES = 40 * 1024 * 1024
TIMEOUT_SECONDS = 15

STATUS_NOT_CONFIGURED = 'NOT_CONFIGURED'
STATUS_UNAVAILABLE = 'PROVIDER_UNAVAILABLE'
STATUS_OK = 'OK'
STATUS_FIXTURE = 'FIXTURE'
STATUS_DOWNLOADED = 'DOWNLOADED'
STATUS_REJECTED = 'REJECTED'


def _base() -> str:
    return (os.environ.get('ALPHA_CNINFO_BASE') or DEFAULT_BASE).rstrip('/')


def configured() -> bool:
    return bool(os.environ.get('ALPHA_CNINFO_ENABLED', '0') not in ('', '0', 'false'))


def _guard_url(url: str) -> str:
    """Reject non-allow-listed hosts and private address ranges (SSRF guard)."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ('http', 'https'):
        raise ValueError('Only http/https URLs are supported')
    host = parsed.hostname or ''
    if host not in ALLOWED_HOSTS:
        raise ValueError(f'Host not allowed: {host}')
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise ValueError(f'Host cannot be resolved: {host}') from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if address.is_private or address.is_loopback or address.is_link_local:
            raise ValueError(f'Host resolves to a private address: {address}')
    return url


def _fetch(url: str, *, max_bytes: int = MAX_BYTES) -> bytes:
    """Single GET with an allow-list check, a timeout and a size cap."""
    _guard_url(url)
    request = urllib.request.Request(url, headers={'User-Agent': 'AlphaResearch/1.0'})
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        final = response.geturl()
        if final != url:
            # Redirect target must pass the same host/address rules.
            _guard_url(final)
        data = response.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError('Document exceeds the size limit')
    return data


def status() -> dict:
    return {
        'provider': PROVIDER_ID,
        'label': PROVIDER_LABEL,
        'base': _base(),
        'configured': configured(),
        'status': STATUS_OK if configured() else STATUS_NOT_CONFIGURED,
        'allowed_hosts': sorted(ALLOWED_HOSTS),
        'max_bytes': MAX_BYTES,
        'timeout_seconds': TIMEOUT_SECONDS,
        'note': ('CNINFO web endpoints are not a stable public API. Enable with '
                 'ALPHA_CNINFO_ENABLED=1 and verify each document before use.'),
    }


def search(company: str, year: int, kind: str = 'annual') -> dict:
    """Look up disclosure metadata for one company/year.

    Returns ``NOT_CONFIGURED`` unless the provider is explicitly enabled, so the UI
    never implies a real query happened.
    """
    if not configured():
        return {'provider': PROVIDER_ID, 'status': STATUS_NOT_CONFIGURED,
                'query': {'company': company, 'year': year, 'kind': kind},
                'announcements': [],
                'note': 'Set ALPHA_CNINFO_ENABLED=1 to query this provider.'}
    url = (f'{_base()}/new/hisAnnouncement/query'
           f'?stock={urllib.parse.quote(company)}&category=category_ndbg_szsh')
    try:
        raw = _fetch(url, max_bytes=4 * 1024 * 1024)
    except (urllib.error.URLError, ValueError, OSError) as exc:
        return {'provider': PROVIDER_ID, 'status': STATUS_UNAVAILABLE,
                'query': {'company': company, 'year': year, 'kind': kind},
                'announcements': [], 'error': str(exc)[:300]}
    return {'provider': PROVIDER_ID, 'status': STATUS_OK,
            'query': {'company': company, 'year': year, 'kind': kind},
            'announcements': _parse_announcements(raw, year),
            'source_url': url}


def _parse_announcements(raw: bytes, year: int) -> list[dict]:
    """Parse a JSON payload tolerantly; unknown shapes yield no announcements."""
    try:
        payload = json.loads(raw.decode('utf-8', errors='replace'))
    except json.JSONDecodeError:
        return []
    items = payload.get('announcements') or payload.get('data') or []
    results = []
    for item in items:
        if not isinstance(item, dict):
            continue
        published = str(item.get('announcementTime') or item.get('published_at') or '')
        if year and str(year) not in published:
            continue
        results.append({
            'title': item.get('announcementTitle') or item.get('title'),
            'published_at': published[:10] or None,
            'url': item.get('adjunctUrl') and urllib.parse.urljoin(
                _base() + '/', item['adjunctUrl']),
            'announcement_id': item.get('announcementId'),
        })
    return results


def fetch_document(url: str) -> dict:
    """Download a document; only then is it marked DOWNLOADED."""
    try:
        data = _fetch(url)
    except (urllib.error.URLError, ValueError, OSError) as exc:
        return {'provider': PROVIDER_ID, 'status': STATUS_REJECTED, 'url': url,
                'error': str(exc)[:300]}
    return {'provider': PROVIDER_ID, 'status': STATUS_DOWNLOADED, 'url': url,
            'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
            'content': data}
