"""The panel replaced the terminal as the operator view (2026-10-14).

Three things must hold together: /api/backend answers with what the drawer renders
and nothing else, every id the drawer touches exists in the markup, and the launcher
really starts a windowless interpreter.
"""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

from app.server import GaugeService

REPO = Path(__file__).resolve().parent.parent


class BackendStatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.service = GaugeService(demo=True)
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
            tail = GaugeService._log_tail(log)
            self.assertEqual(len(tail), 40)
            self.assertEqual(tail[-1], "line 499")

    def test_missing_log_is_a_state_not_a_crash(self) -> None:
        self.assertEqual(GaugeService._log_tail(Path(tempfile.gettempdir()) / "no-such-ccq.log"), [])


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
