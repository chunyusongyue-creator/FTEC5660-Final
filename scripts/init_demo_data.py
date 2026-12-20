"""Initialize the bundled demo research database from the compressed seed.

Clean clones do not contain a SQLite database (databases are ignored by Git).
This script restores only the read-only research facts used by the demo; it does
not create runs, Wiki entries, RAG hints or any user history.
"""
from __future__ import annotations

import gzip
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SEED_DB = ROOT / 'data' / 'seed' / 'research.db.gz'
TARGET_DB = ROOT / 'data' / 'processed' / 'research.db'
SEED_SNAPSHOT = ROOT / 'data' / 'seed' / 'midea_2025_forecast.json'
TARGET_SNAPSHOT = ROOT / 'outputs' / 'snapshots' / 'midea_2025_forecast.json'
ACTIVE_SNAPSHOT_DIR = ROOT / 'outputs' / 'snapshots'


def restore(force: bool = False) -> int:
    if not SEED_DB.exists():
        print(f'Seed database not found: {SEED_DB}')
        return 1
    TARGET_DB.parent.mkdir(parents=True, exist_ok=True)
    if TARGET_DB.exists() and not force:
        print(f'Research database already exists, leaving it untouched: {TARGET_DB}')
    else:
        temporary = TARGET_DB.with_suffix('.restoring')
        with gzip.open(SEED_DB, 'rb') as source, temporary.open('wb') as destination:
            shutil.copyfileobj(source, destination)
        temporary.replace(TARGET_DB)
        print(f'Restored research database: {TARGET_DB}')
    if SEED_SNAPSHOT.exists():
        TARGET_SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        if not TARGET_SNAPSHOT.exists() or force:
            shutil.copyfile(SEED_SNAPSHOT, TARGET_SNAPSHOT)
            print(f'Restored frozen demo snapshot: {TARGET_SNAPSHOT}')
    # Seed the current model-version snapshot. Older versioned and legacy
    # snapshots are retained as historical evidence and are never removed.
    try:
        sys.path.insert(0, str(ROOT))
        from src.finance import demo_eval, model
        active_snapshot = demo_eval.SNAPSHOT
        if force or not active_snapshot.exists():
            seed_active = ROOT / 'data' / 'seed' / active_snapshot.name
            active_snapshot.parent.mkdir(parents=True, exist_ok=True)
            if seed_active.exists():
                shutil.copyfile(seed_active, active_snapshot)
                print(f'Restored active versioned demo snapshot: {active_snapshot}')
            else:
                result = demo_eval.freeze_forecast(TARGET_DB)
                print(f'Generated active versioned demo snapshot: {active_snapshot} '
                      f'({result.get("snapshot_hash")})')
    except Exception as exc:  # pragma: no cover - environment specific
        print(f'WARNING: active versioned demo snapshot was not seeded: {exc}')
    with sqlite3.connect(f'file:{TARGET_DB.resolve()}?mode=ro', uri=True) as db:
        filings = db.execute('SELECT count(*) FROM filings').fetchone()[0]
        facts = db.execute('SELECT count(*) FROM facts').fetchone()[0]
        chunks = db.execute('SELECT count(*) FROM chunks').fetchone()[0]
        proposals = 0
        for table in ('ai_proposals', 'ai_forecast_proposals'):
            try:
                proposals += db.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
            except sqlite3.OperationalError:
                # A clean seed predates the scoped proposal table; that is expected.
                pass
    archive = ROOT / 'docs' / 'acceptance_artifacts' / 'G_ai_proposals.json'
    print(f'filings={filings} facts={facts} chunks={chunks} ai_proposals={proposals}')
    print(f'offline_replay_archive={archive.is_file()} path={archive}')
    if proposals:
        print('WARNING: seed contains AI proposals; expected 0 for a clean demo seed')
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(restore(force='--force' in sys.argv[1:]))
