"""The panel replaced the terminal as the operator view (2026-10-14).

Three things must hold together: /api/backend answers with what the drawer renders
and nothing else, every id the drawer touches exists in the markup, and the launcher
really starts a windowless interpreter.
"""

from __future__ import annotations

import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.server import QuotaService
from app.store import data_dir, default_database_path, migrate_legacy_database

REPO = Path(__file__).resolve().parent.parent


class BackendStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = QuotaService(demo=True)
        # A service opens its database on construction; leaving it unclosed trips
        # ResourceWarning and, on Windows, keeps the file handle alive past the test.
        self.addCleanup(self.service.store.close)

    def test_shape_matches_what_the_drawer_renders(self) -> None:
        status = self.service.backend_status()
        self.assertEqual(
            set(status),
            {"pid", "mode", "uptime_seconds", "port", "data_dir",
             "host_debug_port", "injection", "log_tail"},
        )
        self.assertEqual(status["mode"], "demo")
        self.assertEqual(
            set(status["injection"]),
            {"owner_pid", "owner_mode", "mine", "attached", "last_error"},
        )
        self.assertEqual(status["injection"]["attached"], 0)

    def test_no_account_data_leaks_into_the_operator_view(self) -> None:
        # The drawer is loopback-only, but the endpoint must not become a way to
        # read the key or the account identity out of a running service.
        status = self.service.backend_status()
        self.assertNotIn("api_key", status)
        self.assertNotIn("credential", status)
        self.assertNotIn("email", str(status))
        self.assertNotIn("cc-", str(status))

    def test_log_tail_is_bounded_and_reads_the_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "watchdog.log"
            log.write_text("\n".join(f"line {n}" for n in range(500)), encoding="utf-8")
            tail = QuotaService._log_tail(log)
            self.assertEqual(len(tail), 40)
            self.assertEqual(tail[-1], "line 499")

    def test_missing_log_is_a_state_not_a_crash(self) -> None:
        self.assertEqual(QuotaService._log_tail(Path(tempfile.gettempdir()) / "no-such-ccq.log"), [])


class PanelWiringTests(unittest.TestCase):
    def test_every_id_the_drawer_touches_exists_in_the_markup(self) -> None:
        script = (REPO / "app" / "web" / "app.js").read_text(encoding="utf-8")
        html = (REPO / "app" / "web" / "index.html").read_text(encoding="utf-8")
        body = script[script.index("async function loadBackendStatus"):]
        referenced = set(re.findall(r'\$\("([a-z-]+)"\)', body[: body.index("\n}\n") + 3]))
        self.assertTrue(referenced, "no ids found - did the loader get renamed?")
        missing = {name for name in referenced if f'id="{name}"' not in html}
        self.assertEqual(missing, set())

    def test_the_drawer_asks_the_endpoint_that_exists(self) -> None:
        script = (REPO / "app" / "web" / "app.js").read_text(encoding="utf-8")
        server = (REPO / "app" / "server.py").read_text(encoding="utf-8")
        self.assertIn('api("/api/backend")', script)
        self.assertIn('path == "/api/backend"', server)


class PanelEntryTests(unittest.TestCase):
    """The manual panel-window entry: one start decision, and no debug port."""

    def setUp(self) -> None:
        self.panel = (REPO / "open-panel.ps1").read_text(encoding="utf-8-sig")
        self.wrapper = (REPO / "panel-window.cmd").read_text(encoding="utf-8")
        self.chrome = (REPO / "launch.ps1").read_text(encoding="utf-8-sig")

    def test_it_reuses_the_single_start_decision(self) -> None:
        self.assertIn("start-readout.ps1", self.panel)
        # A second copy of "is the backend running" is how two injectors appear.
        self.assertNotIn("--serve", self.panel)
        self.assertNotIn("Start-Process -FilePath $pythonw", self.panel)

    def test_the_panel_window_is_not_debuggable(self) -> None:
        # --remote-allow-origins=* hands the window to any local page; the panel
        # only reads data, so it must not carry the credential mode's flags.
        # Judge the code, not the help block that explains why the flags are gone.
        code = self.panel.split("#>", 1)[1]
        self.assertNotIn("--remote-allow-origins", code)
        self.assertNotIn("--remote-debugging-port", code)
        self.assertIn("--app=", code)

    def test_pwa_detection_does_not_depend_on_the_icon_name(self) -> None:
        # The icon file is named after the display name at install time, so a brand
        # rename silently degrades the PWA branch unless the directory is the test.
        self.assertIn("_crx_", self.panel)
        self.assertNotIn(".ico", self.panel)
        marker = next(line for line in self.chrome.splitlines() if "$PwaMarker" in line)
        self.assertIn("_crx_", marker)
        self.assertNotIn(".ico", marker)

    def test_the_double_click_wrapper_delegates_and_keeps_the_exit_code(self) -> None:
        self.assertIn("open-panel.ps1", self.wrapper)
        self.assertIn("exit /b %RC%", self.wrapper)
        self.assertEqual(sum(1 for ch in self.wrapper if ord(ch) > 127), 0,
                         "cmd.exe decodes this file in the OEM codepage")


class LegacyDatabaseNameTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def test_renames_the_store_file_with_its_wal_sidecars(self) -> None:
        (self.root / "gauge.db").write_text("history", encoding="utf-8")
        (self.root / "gauge.db-wal").write_text("journal", encoding="utf-8")
        self.assertEqual(migrate_legacy_database(self.root), "moved")
        self.assertEqual((self.root / "quota.db").read_text(encoding="utf-8"), "history")
        self.assertEqual((self.root / "quota.db-wal").read_text(encoding="utf-8"), "journal")
        self.assertFalse((self.root / "gauge.db").exists())
        self.assertFalse((self.root / "gauge.db-wal").exists())

    def test_leaves_a_database_that_already_has_the_new_name_alone(self) -> None:
        (self.root / "gauge.db").write_text("old", encoding="utf-8")
        (self.root / "quota.db").write_text("live", encoding="utf-8")
        self.assertEqual(migrate_legacy_database(self.root), "none")
        self.assertEqual((self.root / "quota.db").read_text(encoding="utf-8"), "live")

    def test_nothing_to_rename_is_not_an_event(self) -> None:
        self.assertEqual(migrate_legacy_database(self.root), "none")


class DatabaseFallbackTests(unittest.TestCase):
    """The rename losing a lock race must not silently start on an empty database."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        patcher = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(self.root)})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_legacy_file_wins_when_it_is_the_only_holder_of_the_history(self) -> None:
        (self.root / "gauge.db").write_text("history", encoding="utf-8")
        self.assertEqual(default_database_path(), data_dir() / "gauge.db")

    def test_new_name_wins_once_it_exists(self) -> None:
        (self.root / "gauge.db").write_text("history", encoding="utf-8")
        (self.root / "quota.db").write_text("live", encoding="utf-8")
        self.assertEqual(default_database_path(), data_dir() / "quota.db")

    def test_a_first_run_still_uses_the_new_name(self) -> None:
        self.assertEqual(default_database_path(), data_dir() / "quota.db")


class WindowlessLauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.script = (REPO / "start-readout.ps1").read_text(encoding="utf-8-sig")

    def test_it_resolves_the_base_gui_interpreter_not_the_redirector(self) -> None:
        # .venv\Scripts\pythonw.exe re-execs the console interpreter named in
        # pyvenv.cfg, which is what popped a terminal window despite -WindowStyle Hidden.
        self.assertIn("pyvenv.cfg", self.script)
        self.assertIn("pythonw.exe", self.script)
        spawn_line = next(line for line in self.script.splitlines() if "Start-Process" in line)
        self.assertIn("$pythonw", spawn_line)
        self.assertNotIn("-FilePath $VenvPyw", self.script)

    def test_it_feeds_the_venv_packages_and_keeps_output_on_disk(self) -> None:
        self.assertIn("PYTHONPATH", self.script)
        self.assertIn("site-packages", self.script)
        self.assertIn("-RedirectStandardOutput", self.script)
        self.assertIn("-RedirectStandardError", self.script)

    def test_the_start_decision_is_still_the_lock_owner(self) -> None:
        self.assertIn("inject_pid", self.script)
        self.assertIn("--serve", self.script)
        self.assertIn("--inject", self.script)


if __name__ == "__main__":
    unittest.main()
