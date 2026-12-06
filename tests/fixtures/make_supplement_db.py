"""Build an isolated research database for supplement tests.

The database is a real copy of the bundled one with two deliberate changes:

* the 2025 annual report's cash-flow chunk that carries ``capex`` is edited so the
  extractor genuinely cannot find it (this is a data state, not a mocked function);
* a supplementary correction filing is inserted whose text contains the missing
  ``capex`` line with its page number.

Everything downstream (``load_year``, ``extract_from_filing``, page verification,
completeness, model) runs unchanged against this file, so a passing test proves the
supplement really feeds the model.
"""
from __future__ import annotations

import hashlib
import shutil
import sqlite3
from pathlib import Path

CAPEX_LINE = ('  购建固定资产、无形资产和其他长期资产支付的现金'
              '                    (11,141,889)   (7,839,636)'
              '     (386,032)     (570,950)')


def build(target: Path, base: Path, *, keep_capex: bool = False,
          strip: tuple[str, ...] = ()) -> Path:
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        target.unlink()
    for suffix in ('-wal', '-shm'):
        Path(str(target) + suffix).unlink(missing_ok=True)
    shutil.copyfile(base, target)
    db = sqlite3.connect(target)
    try:
        db.execute('PRAGMA journal_mode=WAL')
        annual = db.execute("SELECT id,year FROM filings WHERE company='000333' "
                            "AND year=2025 AND kind='annual'").fetchone()
        if not annual:
            raise RuntimeError('the bundled database has no Midea 2025 annual report')
        annual_id, year = annual
        if not keep_capex:
            rows = db.execute('SELECT source_id,text FROM chunks WHERE filing_id=?',
                              (annual_id,)).fetchall()
            for source_id, text in rows:
                if '购建固定资产' not in text:
                    continue
                trimmed = '\n'.join(
                    line for line in text.splitlines()
                    if '购建固定资产' not in line and '现金  ' not in line)
                db.execute('UPDATE chunks SET text=? WHERE source_id=?',
                           (trimmed, source_id))
        for field, marker in (('da', '?????'),
                            ('cfi', '????')):
            if field not in strip:
                continue
            rows = db.execute('SELECT source_id,text FROM chunks WHERE filing_id=?',
                              (annual_id,)).fetchall()
            for source_id, text in rows:
                if marker not in text:
                    continue
                db.execute('UPDATE chunks SET text=? WHERE source_id=?',
                           ('\n'.join(line for line in text.splitlines()
                                       if marker not in line), source_id))
        # Supplementary correction filing: same company/year, published after the
        # annual report but before the test as-of date.
        correction_id = 'fixture-correction-2025'
        db.execute("DELETE FROM chunks WHERE filing_id=?", (correction_id,))
        db.execute("DELETE FROM filings WHERE id=?", (correction_id,))
        body = ('美的集团股份有限公司\n'
                '2025 年度财务报表补充公告\n'
                '(除特别注明外，金额单位为人民币千元)\n'
                '合并现金流量表（补充披露）\n'
                f'{CAPEX_LINE}\n')
        db.execute('''INSERT INTO filings(id,company,year,kind,published_at,path,sha256)
                      VALUES(?,?,?,?,?,?,?)''',
                   (correction_id, '000333', year, 'correction', '2026-06-30',
                    str(target.name),
                    hashlib.sha256(body.encode()).hexdigest()))
        db.execute('''INSERT INTO chunks(filing_id,source_id,page,text)
                      VALUES(?,?,?,?)''',
                   (correction_id, f'{correction_id}:1:0', 1, body))
        db.commit()
    finally:
        db.close()
    return target
