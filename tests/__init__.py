"""Command Code Quota tests.

Nothing here may write into the user's real data directory. ``Store.__init__`` and
``runtime_dir`` create their directory on sight, so a single test that forgets to
redirect the environment is enough to plant a fresh empty ``CommandCodeQuota``
beside the live one - which is exactly what happened on 2026-10-14, where the
brand migration then reported a conflict and stopped reading the user's history.
Defaulting the variable for the whole session makes that class of mistake structural
instead of per-file, and an explicit value from a developer still wins.

The sandbox is reclaimed twice: best effort at exit, and swept at import. Exit-time
cleanup alone is not enough - a database handle can still be open while the
interpreter shuts down, and on Windows that makes the directory undeletable, so
without the sweep every run would leave one directory behind forever.
"""

import atexit
import os
import shutil
import tempfile
import time
from pathlib import Path

SANDBOX_PREFIX = "ccq-tests-"
SANDBOX_MAX_AGE_SECONDS = 3600


def _reap(path: Path, attempts: int = 4) -> None:
    for _ in range(attempts):
        shutil.rmtree(path, ignore_errors=True)
        if not path.exists():
            return
        time.sleep(0.15)


def _sweep_stale_sandboxes() -> None:
    root = Path(tempfile.gettempdir())
    deadline = time.time() - SANDBOX_MAX_AGE_SECONDS
    try:
        candidates = list(root.glob(f"{SANDBOX_PREFIX}*"))
    except OSError:
        return
    for stale in candidates:
        try:
            if stale.is_dir() and stale.stat().st_mtime < deadline:
                _reap(stale)
        except OSError:
            continue


_sweep_stale_sandboxes()

if not os.environ.get("COMMANDCODE_QUOTA_DATA") and not os.environ.get("GOATGAUGE_DATA"):
    _sandbox = tempfile.mkdtemp(prefix=SANDBOX_PREFIX)
    os.environ["COMMANDCODE_QUOTA_DATA"] = _sandbox
    atexit.register(_reap, Path(_sandbox))
