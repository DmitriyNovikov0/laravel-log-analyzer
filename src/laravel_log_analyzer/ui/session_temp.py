"""Private, per-session temporary storage for logs downloaded over SSH.

Production logs often contain personal data, so they must not pile up in a
shared, never-cleaned folder. Each app session gets its own directory that is
removed when the application exits.
"""

from __future__ import annotations

import atexit
import shutil
import tempfile
from pathlib import Path
from typing import Optional

_LEGACY_DIR_NAME = "laravel_log_analyzer_ssh"  # used by versions <= 1.0.0
_session_dir: Optional[Path] = None


def ssh_download_dir() -> Path:
    """Return this session's private download directory (created on first use)."""
    global _session_dir
    if _session_dir is None or not _session_dir.is_dir():
        _session_dir = Path(tempfile.mkdtemp(prefix="laravel_log_analyzer_ssh_"))
        atexit.register(cleanup_session_dir)
    return _session_dir


def cleanup_session_dir() -> None:
    global _session_dir
    if _session_dir is not None:
        shutil.rmtree(_session_dir, ignore_errors=True)
        _session_dir = None


def cleanup_legacy_dir() -> None:
    """Remove the shared download folder left behind by older versions."""
    legacy = Path(tempfile.gettempdir()) / _LEGACY_DIR_NAME
    if legacy.is_dir():
        shutil.rmtree(legacy, ignore_errors=True)
