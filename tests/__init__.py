"""Command Code Quota tests.

Nothing here may write into the user's real data directory. ``Store.__init__`` and
``runtime_dir`` create their directory on sight, so a single test that forgets to
redirect the environment is enough to plant a fresh empty ``CommandCodeQuota``
beside the live one - which is exactly what happened on 2026-10-14, where the
brand migration then reported a conflict and stopped reading the user's history.
Defaulting the variable for the whole session makes that class of mistake structural
instead of per-file, and an explicit value from a developer still wins.
"""

import atexit
import os
import shutil
import tempfile

if not os.environ.get("COMMANDCODE_QUOTA_DATA") and not os.environ.get("GOATGAUGE_DATA"):
    _sandbox = tempfile.mkdtemp(prefix="ccq-tests-")
    os.environ["COMMANDCODE_QUOTA_DATA"] = _sandbox
    atexit.register(shutil.rmtree, _sandbox, True)
