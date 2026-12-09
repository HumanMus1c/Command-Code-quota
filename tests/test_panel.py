"""The pywebview shell that hosts the panel window.

Nothing here opens a window: the choices that matter are the ones that decide whether a
double-click shows a dashboard, shows nothing, or shows a window some other local process
can drive. Each is checked where it is decided.
"""

from __future__ import annotations

import http.server
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from app import panel
from app.store import data_dir

REPO = Path(__file__).resolve().parent.parent


class IsolatedDataTests(unittest.TestCase):
    """Nothing here may write into whatever ``data_dir()`` happens to resolve to.

    The session sandbox in ``tests/__init__`` is only the default when no override is
    already in the environment, and the panel writes its log and crash file there on
    sight. A full ``discover`` run proved the difference: the same assertions that are
    clean module-alone land real files in the operator's directory. So the pin is local
    to these tests rather than inherited, and the process-wide exception hooks are not
    installed by a test that only wants an exit code.
    """

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": self._tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        hooks = mock.patch.object(panel, "install_error_sinks", lambda: None)
        hooks.start()
        self.addCleanup(hooks.stop)


class IsolationTests(IsolatedDataTests):
    def test_the_isolation_itself_keeps_the_operator_directory_out_of_it(self) -> None:
        # The ambient session sandbox failed once under a full discover run and the only
        # evidence was files in the user's directory. Pin the isolation as an assertion so
        # the next leak is a red test instead of a stray log.
        root = Path(self._tmp.name).resolve()
        self.assertEqual(panel._log_path().resolve().parent, root)
        self.assertEqual(panel._crash_path().resolve().parent, root)
        self.assertEqual(panel.storage_dir().resolve().parent, root)


class _VersionHandler(http.server.BaseHTTPRequestHandler):
    """Answers like the service, and like nothing else on the machine."""

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/version":
            body = b'{"version":"22"}'
            self.send_response(200)
        else:
            body = b"not found"
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:  # silence the test output
        pass


class UrlAndPathsTests(IsolatedDataTests):
    def test_the_shell_loads_the_service_over_loopback(self) -> None:
        self.assertEqual(panel.panel_url("127.0.0.1", 18927), "http://127.0.0.1:18927/")

    def test_every_path_the_panel_writes_lives_in_the_data_directory(self) -> None:
        # A temp unpack directory is deleted on exit, and the repo is not the operator's
        # machine: either one turns "what went wrong" into "there is no evidence".
        root = data_dir()
        self.assertEqual(panel.storage_dir(), root / "webview-profile")
        self.assertEqual(panel._log_path().parent, root)
        self.assertEqual(panel._crash_path().parent, root)

    def test_the_profile_follows_the_relocated_data_directory(self) -> None:
        with mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(Path(data_dir()) / "elsewhere")}):
            self.assertEqual(panel.storage_dir(), data_dir() / "webview-profile")

    def test_the_icon_is_the_shipped_one(self) -> None:
        icon = panel.icon_path()
        self.assertEqual(icon.name, "command-code-quota.ico")
        self.assertTrue(icon.is_file(), str(icon))


class SessionOptionTests(IsolatedDataTests):
    def test_the_backend_is_named_because_autodetect_fails_here(self) -> None:
        # pywebview 6.2.1 leaves webview.guilib None on this machine and start() hangs
        # without a window and without an error - the worst possible failure shape.
        options = panel.start_options(Path("C:/profile"), panel.icon_path())
        self.assertEqual(options["gui"], "edgechromium")
        self.assertIs(options["debug"], False)
        self.assertIs(options["private_mode"], False)
        self.assertEqual(options["storage_path"], "C:\\profile" if os.name == "nt" else "C:/profile")

    def test_the_session_persists_so_the_theme_survives_a_restart(self) -> None:
        options = panel.start_options(panel.storage_dir(), panel.icon_path())
        self.assertIs(options["private_mode"], False)
        self.assertTrue(str(options["storage_path"]).endswith("webview-profile"))

    def test_a_missing_icon_does_not_become_a_start_failure(self) -> None:
        # create_window() has no icon parameter, so the icon arrives through start();
        # an absent file must drop the key rather than raise inside the GUI bootstrap.
        options = panel.start_options(Path("/tmp/profile"), Path("/tmp/no-such-icon.ico"))
        self.assertNotIn("icon", options)

    def test_the_window_has_no_bridge_into_the_service(self) -> None:
        options = panel.window_options()
        self.assertNotIn("js_api", options)
        self.assertIs(options["text_select"], True)


class ServiceProbeTests(IsolatedDataTests):
    def setUp(self) -> None:
        super().setUp()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _VersionHandler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        # Cleanups run LIFO: close must be added first so shutdown runs before it.
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_it_accepts_a_service_that_answers_as_ours(self) -> None:
        self.assertTrue(panel.service_reachable(panel.panel_url("127.0.0.1", self.port)))

    def test_a_closed_port_is_not_reachable(self) -> None:
        port = self.port
        self.server.shutdown()
        self.server.server_close()
        self.assertFalse(panel.service_reachable(panel.panel_url("127.0.0.1", port), timeout=0.5))

    def test_a_port_nothing_listens_on_is_not_reachable(self) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        self.assertFalse(panel.service_reachable(panel.panel_url("127.0.0.1", free), timeout=0.5))

    def test_the_probe_bypasses_the_system_proxy(self) -> None:
        # A machine-level proxy would otherwise answer for 127.0.0.1 and the panel would
        # report "no service" while the service is running two ports away.
        with mock.patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9",
                                          "http_proxy": "http://127.0.0.1:9"}):
            self.assertTrue(panel.service_reachable(panel.panel_url("127.0.0.1", self.port)))


class ExitCodeTests(IsolatedDataTests):
    """Every refusal has its own code, because the launcher narrates it to the operator."""

    def setUp(self) -> None:
        super().setUp()
        patcher = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_PANEL_QUIET": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_random_port_is_refused_before_anything_is_imported(self) -> None:
        self.assertEqual(panel.main(port=0), 2)

    def test_missing_pywebview_is_two(self) -> None:
        with mock.patch.object(panel, "import_webview", side_effect=ImportError("no pywebview")):
            self.assertEqual(panel.main(port=18927), 2)

    def test_missing_webview2_runtime_is_three(self) -> None:
        with mock.patch.object(panel, "import_webview", return_value=object()), \
                mock.patch.object(panel, "webview2_runtime_version", return_value=""):
            self.assertEqual(panel.main(port=18927), 3)

    def test_a_service_that_is_not_there_is_four(self) -> None:
        with mock.patch.object(panel, "import_webview", return_value=object()), \
                mock.patch.object(panel, "webview2_runtime_version", return_value="120.0.0.0"), \
                mock.patch.object(panel, "service_reachable", return_value=False):
            self.assertEqual(panel.main(port=18927), 4)

    def test_the_reachability_check_never_launches_a_window(self) -> None:
        reachable = mock.Mock(return_value=True)
        start = mock.patch.object(panel, "service_reachable", reachable)
        with mock.patch.object(panel, "import_webview", return_value=object()), \
                mock.patch.object(panel, "webview2_runtime_version", return_value="120.0.0.0"), \
                start, mock.patch.object(panel, "acquire_single_instance") as claim:
            self.assertEqual(panel.main(port=18927, open_window=False), 0)
        claim.assert_not_called()

    def test_a_panel_launch_also_asks_for_the_companion(self) -> None:
        # The native mod is loaded per conversation; opening the dashboard is the one
        # launch path that can make the readout exist before the first message.
        with mock.patch.object(panel, "import_webview", return_value=object()), \
                mock.patch.object(panel, "webview2_runtime_version", return_value="120.0.0.0"), \
                mock.patch.object(panel, "service_reachable", return_value=True), \
                mock.patch("app.hud.ensure_running", return_value={"ok": True}) as ensure, \
                mock.patch.object(panel, "acquire_single_instance", return_value=False), \
                mock.patch.object(panel, "focus_existing_window", return_value=True):
            self.assertEqual(panel.main(port=18927), 0)
        ensure.assert_called_once_with("127.0.0.1", 18927)

    def test_the_operator_can_keep_the_companion_off(self) -> None:
        with mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_HUD": "0"}), \
                mock.patch.object(panel, "import_webview", return_value=object()), \
                mock.patch.object(panel, "webview2_runtime_version", return_value="120.0.0.0"), \
                mock.patch.object(panel, "service_reachable", return_value=True), \
                mock.patch("app.hud.ensure_running") as ensure, \
                mock.patch.object(panel, "acquire_single_instance", return_value=False), \
                mock.patch.object(panel, "focus_existing_window", return_value=True):
            self.assertEqual(panel.main(port=18927), 0)
        ensure.assert_not_called()


class SingleInstanceTests(IsolatedDataTests):
    def test_the_mutex_is_claimed_once_per_process(self) -> None:
        # Second double-click must focus the window that exists, not stack another shell.
        self.assertTrue(panel.acquire_single_instance())
        self.assertFalse(panel.acquire_single_instance())

    def test_finding_no_window_is_reported_not_assumed(self) -> None:
        self.assertIsInstance(panel.focus_existing_window(), bool)


class WebviewImportTests(IsolatedDataTests):
    def test_the_module_imports_without_pywebview_present(self) -> None:
        # entry.py --serve and --status must keep working on a venv that never installed
        # pywebview, so the import lives inside the function that opens the window.
        source = (REPO / "app" / "panel.py").read_text(encoding="utf-8")
        head = source.split("def panel_url", 1)[0]
        self.assertNotIn("import webview", head)

    def test_the_named_backend_is_what_the_module_documents(self) -> None:
        source = (REPO / "app" / "panel.py").read_text(encoding="utf-8")
        self.assertIn('gui="edgechromium"', source)


class RuntimeLookupTests(IsolatedDataTests):
    def test_the_runtime_answer_is_a_version_or_nothing(self) -> None:
        value = panel.webview2_runtime_version()
        self.assertIsInstance(value, str)
        if value:
            self.assertTrue(value[0].isdigit(), value)

    def test_status_reports_the_paths_an_operator_would_ask_for(self) -> None:
        status = panel.status()
        self.assertEqual(set(status), {"runtime", "profile", "log", "icon"})


if __name__ == "__main__":
    unittest.main()
