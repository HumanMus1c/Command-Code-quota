"""The panel replaced the terminal as the operator view (2026-10-14).

Three things must hold together: /api/backend answers with what the drawer renders,
every id the drawer touches exists in the markup, and the panel window is our own
WebView2 shell - not a debuggable one and not a borrowed browser window.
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
            {"pid", "mode", "uptime_seconds", "port", "data_dir", "widget_version",
             "carrier", "log_tail"},
        )
        self.assertEqual(status["mode"], "demo")
        # The carrier is the host's own mod: whether it is up, whether it says it is
        # carrying, and when it last said so. Nothing about DevTools is left to report.
        self.assertEqual(
            set(status["carrier"]),
            {"present", "pid", "alive", "version", "carrier", "push", "injected",
             "age_seconds", "fresh", "rows"},
        )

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

    def test_the_drawer_names_the_carrier_and_no_longer_a_port(self) -> None:
        script = (REPO / "app" / "web" / "app.js").read_text(encoding="utf-8")
        html = (REPO / "app" / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("status.carrier", script)
        self.assertIn('id="backend-carrier"', html)
        self.assertNotIn("backend-host-port", html)
        self.assertNotIn("backend-attached", html)


class PanelWindowTests(unittest.TestCase):
    """The window the panel opens must not be a window any local page can drive."""

    def setUp(self) -> None:
        self.panel = (REPO / "open-panel.ps1").read_text(encoding="utf-8-sig")
        self.shell = (REPO / "app" / "panel.py").read_text(encoding="utf-8-sig")

    def test_every_id_the_panel_touches_exists_in_the_markup(self) -> None:
        # The panel has no browser test of its own, and a mistyped id is a boot-time
        # TypeError that leaves the page half-rendered. Comparing the two files catches it.
        script = (REPO / "app" / "web" / "app.js").read_text(encoding="utf-8")
        html = (REPO / "app" / "web" / "index.html").read_text(encoding="utf-8")
        referenced = set(re.findall(r'\$\("([A-Za-z0-9_-]+)"\)', script))
        self.assertGreater(len(referenced), 50, "no ids found - did the $() helper get renamed?")
        missing = sorted(name for name in referenced if f'id="{name}"' not in html)
        self.assertEqual(missing, [])

    def test_the_conversation_table_is_not_behind_the_credential_gate(self) -> None:
        # #dashboard is hidden while no account is connected, and recomputing past
        # conversations is exactly the thing that works without one.
        html = (REPO / "app" / "web" / "index.html").read_text(encoding="utf-8")
        gate = html.index('<main class="dashboard" id="dashboard"')
        self.assertNotIn("conversations-panel", html[gate:html.index("</main>", gate)])
        self.assertIn('<main class="dashboard conversations-shell"', html)

    def test_the_panel_asks_the_conversation_endpoints_that_exist(self) -> None:
        script = (REPO / "app" / "web" / "app.js").read_text(encoding="utf-8")
        server = (REPO / "app" / "server.py").read_text(encoding="utf-8")
        self.assertIn("/api/conversations", script)
        self.assertIn('path == "/api/conversations" and method == "GET"', server)
        self.assertIn('path == "/api/conversations/scan" and method == "POST"', server)

    def test_the_panel_window_is_not_debuggable(self) -> None:
        # A debugging port or --remote-allow-origins hands the window to any local
        # process; the panel only reads data. Judge the code, not the help block that
        # explains why the flags are gone.
        code = self.panel.split("#>", 1)[1]
        for source in (code, self.shell):
            self.assertNotIn("--remote-allow-origins", source)
            self.assertNotIn("--remote-debugging-port", source)
        self.assertIn("'--panel'", code)

    def test_the_window_is_ours_not_the_browser_s(self) -> None:
        # The Chrome/Edge leg is gone: no borrowed taskbar identity, no app-id branch,
        # and nothing that requires a browser binary to be installed.
        code = self.panel.split("#>", 1)[1]
        for retired in ("chrome.exe", "msedge.exe", "--app=", "--app-id", "_crx_", "chrome_proxy"):
            self.assertNotIn(retired, code)
        self.assertIn('gui="edgechromium"', self.shell)
        self.assertIn("SetCurrentProcessExplicitAppUserModelID", self.shell)

    def test_the_shell_loads_the_served_dashboard_and_keeps_no_bridge(self) -> None:
        # It is a shell: the dashboard stays the only renderer. No js_api means the page
        # can reach nothing beyond the loopback service it was loaded from.
        self.assertIn("storage_path", self.shell)
        self.assertIn('f"http://{host}:{port}/"', self.shell)
        self.assertNotIn("js_api", self.shell)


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


if __name__ == "__main__":
    unittest.main()
