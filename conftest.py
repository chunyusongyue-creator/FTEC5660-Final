"""Shared pytest configuration for the AlphaResearch AI test suite.

Environment facts handled here; none of them change application behaviour.

1. ``src`` must be importable no matter which directory pytest is started from.

2. On this Windows host (and inside the confined DSH sandbox used for the
   upgrade) a directory created with ``mode=0o700`` cannot be enumerated or
   traversed afterwards by the same process -- a plain ``os.mkdir(path, 0o700)``
   reproduces it, while ``0o777`` works. pytest and ``tempfile`` create **every**
   temporary directory with ``mode=0o700``, so without a shim the whole suite
   aborts during fixture setup with ``PermissionError: [WinError 5]`` before a
   single assertion runs.

   The shim forces ``mode=0o777`` only for callers that explicitly ask for
   ``0o700`` on Windows. Windows does not apply POSIX permission bits to
   directories anyway, so this changes no security property of the test run.
   ``tests/test_environment_contract.py`` asserts the shim is active and that
   ``tmp_path`` is actually usable.

3. The user's ``%TEMP%\\pytest-of-<user>`` directory on this host is a stale
   copy whose permissions exclude the sandbox token; even ``os.scandir`` on it
   blocks indefinitely. pytest reuses that exact directory name, so on Windows
   the pytest temp root is placed inside the repository (``.pytest-temp/``,
   git-ignored) unless the caller already chose one. This is a test-run
   location only; no application data is involved.
"""
from __future__ import annotations

import pytest

import os
import pathlib
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _install_windows_mkdir_mode_fix() -> bool:
    """Force 0o700 -> 0o777 for directory creation on Windows only."""
    if os.name != 'nt':
        return False
    original = pathlib.Path.mkdir
    if getattr(original, '_alpharesearch_mode_fix', False):
        return True

    def mkdir(self, mode=0o777, parents=False, exist_ok=False):
        if mode == 0o700:
            mode = 0o777
        return original(self, mode=mode, parents=parents, exist_ok=exist_ok)

    mkdir._alpharesearch_mode_fix = True
    pathlib.Path.mkdir = mkdir

    original_os_mkdir = os.mkdir

    def os_mkdir(path, mode=0o777, *, dir_fd=None):
        if mode == 0o700:
            mode = 0o777
        if dir_fd is None:
            return original_os_mkdir(path, mode)
        return original_os_mkdir(path, mode, dir_fd=dir_fd)

    os.mkdir = os_mkdir
    return True


def _relocate_temp_root() -> bool:
    """Force a repository-local temp root on Windows.

    Two host facts make the system temp directory unusable for the confined test
    process:

    * ``pytest-of-<user>`` may already exist with foreign permissions, so pytest
      cannot reuse it (it blocks rather than fails);
    * the DSH sandbox temp directory can be missing or non-writable for the
      sandbox token. SQLite then fails with
      ``OperationalError: unable to open database file`` on any query that needs
      a temporary B-tree (``ORDER BY``), which looks like an application bug but
      is purely environmental.

    Both are fixed by pointing pytest *and* SQLite at ``.pytest-temp/``.
    """
    if os.name != 'nt':
        return False
    if os.environ.get('ALPHARESEARCH_KEEP_SYSTEM_TEMP') == '1':
        return False
    base = ROOT / '.pytest-temp'
    os_temp = base / 'os-temp'
    os_temp.mkdir(parents=True, exist_ok=True)
    os.environ['PYTEST_DEBUG_TEMPROOT'] = str(base)
    # SQLite checks SQLITE_TMPDIR first, then TMPDIR/TMP/TEMP.
    for key in ('TMP', 'TEMP', 'TMPDIR', 'SQLITE_TMPDIR'):
        os.environ[key] = str(os_temp)
    tempfile.tempdir = str(os_temp)
    return True


TEMP_DIR_MODE_FIXED = _install_windows_mkdir_mode_fix()
TEMP_ROOT_RELOCATED = _relocate_temp_root()


@pytest.fixture(autouse=True)
def _ai_gate_off_for_data_layer_tests(monkeypatch):
    """Data-layer tests exercise review/versioning, not the AI gate.

    The formal endpoint keeps the gate on by default. The dedicated gate tests
    (tests/test_ai_gate.py) enable it explicitly. This switch is server-side only
    and cannot be set from the browser.
    """
    monkeypatch.setenv('ALPHA_REQUIRE_AI_REVIEW', '0')
