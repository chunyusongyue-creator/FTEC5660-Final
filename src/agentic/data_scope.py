"""Workspace-specific source-data overlays; immutable bundled database remains shared.

Existing bundled filings/facts are common read-only research inputs. A new upload
creates an independent SQLite snapshot for that workspace, avoiding accidental
cross-session visibility or overwrite of source additions and curated facts.
"""
from __future__ import annotations
import os,re,sqlite3,threading,uuid
from pathlib import Path
from . import store

_lock=threading.Lock()

def _folder(workspace_id):
    if workspace_id!='default' and not re.fullmatch(r'[0-9a-f-]{36}',workspace_id):
        raise ValueError('Invalid workspace identifier')
    return store.ROOT/'data'/'workspaces'/workspace_id

def workspace_data_db(workspace_id='default',create=False):
    target=_folder(workspace_id)/'research.db'
    if target.is_file():return target
    if not create:return store.DATA_DB
    with _lock:
        if target.is_file():return target
        target.parent.mkdir(parents=True,exist_ok=True)
        temporary=target.parent/(f'copy-{uuid.uuid4().hex}.sqlite')
        try:
            # sqlite3's context manager commits but does NOT close the handle.
            # On Windows an unclosed handle blocks os.replace()/unlink() and
            # leaves -wal/-shm side files behind, so both connections are
            # closed explicitly before the atomic rename.
            source=sqlite3.connect(f'file:{store.DATA_DB.resolve()}?mode=ro',uri=True)
            try:
                dest=sqlite3.connect(temporary)
                try:
                    source.backup(dest)
                finally:
                    dest.close()
            finally:
                source.close()
            os.replace(temporary,target)
            with sqlite3.connect(target) as db:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('PRAGMA busy_timeout=30000')
            return target
        finally:
            temporary.unlink(missing_ok=True)
            for suffix in ('-wal','-shm'):
                target.parent.joinpath(temporary.name+suffix).unlink(missing_ok=True)
