"""Download official CNINFO quarterly reports and ingest them as new filings.

The bundled research database is never overwritten: a timestamped backup is taken
first, and the import only appends new filing rows and their page chunks.
"""
from __future__ import annotations

import hashlib
import pathlib
import shutil
import time
import urllib.request

ROOT = pathlib.Path('.').resolve()
DB = ROOT / 'data' / 'processed' / 'research.db'
UPLOADS = ROOT / 'data' / 'uploads' / 'final'
BACKUPS = ROOT / 'data' / 'processed' / 'backups'

REPORTS = [
    ('q3', 2026, '2026-10-30', 'https://static.cninfo.com.cn/finalpage/2026-10-30/1225645132.PDF'),
    ('q3', 2025, '2025-10-30', 'https://static.cninfo.com.cn/finalpage/2025-10-30/1224767336.PDF'),
]


def download(url: str, target: pathlib.Path) -> dict:
    request = urllib.request.Request(url, headers={'User-Agent': 'AlphaResearch/1.0'})
    with urllib.request.urlopen(request, timeout=60) as response:
        data = response.read(60 * 1024 * 1024)
        status = response.status
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {'status': status, 'bytes': len(data),
            'sha256': hashlib.sha256(data).hexdigest(), 'path': str(target)}


def main() -> None:
    BACKUPS.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%dT%H%M%S')
    backup = BACKUPS / f'research.db.{stamp}.bak'
    if not backup.exists():
        shutil.copyfile(DB, backup)
        print('backup:', backup)

    from src.data_engine import DataEngine

    engine = DataEngine(str(DB))
    try:
        for kind, year, published_at, url in REPORTS:
            target = UPLOADS / f'midea_{year}_{kind}.pdf'
            if target.exists():
                info = {'status': 'cached', 'bytes': target.stat().st_size,
                        'sha256': hashlib.sha256(target.read_bytes()).hexdigest()}
            else:
                info = download(url, target)
            import pymupdf
            with pymupdf.open(target) as doc:
                pages = doc.page_count
                first = doc[0].get_text()[:200].replace('\n', ' ')
            print(f'{year} {kind}: bytes={info["bytes"]} pages={pages} sha={info["sha256"][:12]}')
            print('   first page:', first[:120])
            filing_id = engine.ingest(target, '000333', year, kind, published_at)
            print('   filing_id:', filing_id)
    finally:
        engine.db.close()


if __name__ == '__main__':
    main()
