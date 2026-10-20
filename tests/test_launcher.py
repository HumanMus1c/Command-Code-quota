"""The packaged launcher's decisions, with the network and the exe faked out.

The onefile smoke test is the integration proof; these pin the pieces it cannot explain
when it fails: reuse versus spawn, and the `PYINSTALLER_RESET_ENVIRONMENT` that keeps a
spawned service from sharing (and then losing) the parent's extraction directory.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from unittest import mock

from app import launcher


class EnsureBackendTests(unittest.TestCase):
    def test_a_running_service_is_reused_without_spawning(self) -> None:
        spawn = mock.Mock()
        with mock.patch.object(launcher, "service_state", return_value={"pid": 11}):
            result = launcher.ensure_backend("127.0.0.1", 18927, spawn)
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["started"])
        spawn.assert_not_called()

    def test_a_missing_service_is_started_and_waited_for(self) -> None:
        spawn = mock.Mock()
        states = [None, {"pid": 12}]
        with mock.patch.object(
            launcher, "service_state", side_effect=lambda *a, **k: states.pop(0) if states else {"pid": 12}
        ):
            result = launcher.ensure_backend("127.0.0.1", 18927, spawn, timeout=1)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["started"])
        spawn.assert_called_once()

    def test_a_spawn_failure_is_reported_not_raised(self) -> None:
        def spawn():
            raise OSError("no exe")

        with mock.patch.object(launcher, "service_state", return_value=None):
            result = launcher.ensure_backend("127.0.0.1", 18927, spawn, timeout=0.1)
        self.assertFalse(result["ok"])
        self.assertIn("no exe", result["error"])


class SpawnFrozenTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="ccq-launcher-")
        self.addCleanup(self.tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": self.tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_service_gets_its_own_extraction_directory(self) -> None:
        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(launcher.subprocess, "Popen") as popen,
        ):
            launcher.spawn_frozen_service(18998, demo=True)
        argv = popen.call_args.args[0]
        self.assertEqual(argv[0], sys.executable)
        self.assertIn("--service", argv)
        self.assertIn("--port", argv)
        self.assertIn("--demo", argv)
        env = popen.call_args.kwargs["env"]
        self.assertEqual(env["PYINSTALLER_RESET_ENVIRONMENT"], "1")
        self.assertNotIn("shell", popen.call_args.kwargs)

    def test_source_mode_refuses_to_spawn_a_frozen_service(self) -> None:
        with mock.patch.object(sys, "frozen", False, create=True):
            with self.assertRaises(RuntimeError):
                launcher.spawn_frozen_service()


if __name__ == "__main__":
    unittest.main()
