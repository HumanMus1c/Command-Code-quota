"""The always-on-top companion window: the choices that can be checked without a screen.

Nothing here opens a WebView2 window. The parts that matter are the ones that decide
whether the HUD appears, where it appears, whether it stays out of the taskbar, and what
the page is allowed to read. The real rendering is verified on the machine.
"""

from __future__ import annotations

import http.server
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from app import hud

REPO = Path(__file__).resolve().parent.parent


class _VersionHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/version":
            body = b'{"version":"22"}'
            self.send_response(200)
        elif self.path == "/api/theme":
            body = b'{"mode":"dark","effective":"dark"}'
            self.send_response(200)
        else:
            body = b"not found"
            self.send_response(404)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


class IsolatedHudTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(
            os.environ, {"COMMANDCODE_QUOTA_DATA": self._tmp.name}
        )
        patcher.start()
        self.addCleanup(patcher.stop)


class PageAndPathsTests(IsolatedHudTests):
    def test_the_page_is_served_by_the_service_on_the_same_origin(self) -> None:
        page = (REPO / "app" / "web" / "hud.html").read_text(encoding="utf-8")
        self.assertIn('fetchJson("/api/payload"', page)
        self.assertIn('fetchJson("/api/theme"', page)
        self.assertIn("payload.focus", page)
        self.assertNotIn("js_api", page)

    def test_the_profile_is_ours_and_not_the_panels(self) -> None:
        self.assertEqual(hud.storage_dir(), hud.data_dir() / "webview-hud-profile")
        self.assertNotIn("webview-profile", hud.storage_dir().name)

    def test_the_profile_can_be_relocated_for_an_operator(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"COMMANDCODE_QUOTA_HUD_PROFILE": str(Path(self._tmp.name) / "hud-profile")},
        ):
            self.assertEqual(
                hud.storage_dir(), Path(self._tmp.name).resolve() / "hud-profile"
            )

    def test_the_window_options_are_fixed_small_and_on_top(self) -> None:
        options = hud.window_options("#f7f8fa", 10, 20)
        self.assertEqual(options["width"], hud.WIDTH)
        self.assertEqual(options["height"], hud.HEIGHT)
        self.assertIs(options["resizable"], False)
        self.assertIs(options["on_top"], True)
        self.assertEqual(options["x"], 10)
        self.assertEqual(options["y"], 20)
        # pywebview 6.2 takes `minimized`/`maximized`, not `minimizable`/`maximizable`;
        # passing the wrong spelling is a TypeError before the window exists.
        self.assertNotIn("minimizable", options)
        self.assertNotIn("maximizable", options)
        self.assertNotIn("frameless", options, "the title bar is the drag handle")

    def test_it_is_a_tool_window_so_it_does_not_claim_a_taskbar_slot(self) -> None:
        source = (REPO / "app" / "hud.py").read_text(encoding="utf-8")
        self.assertIn("WS_EX_TOOLWINDOW", source)
        self.assertIn("SetWindowLongW", source)
        self.assertIn("DWMWA_USE_IMMERSIVE_DARK_MODE", source)


class PositionTests(IsolatedHudTests):
    def test_the_default_is_the_hosts_top_right_corner(self) -> None:
        with mock.patch.object(hud, "_work_area", return_value=(0, 0, 1920, 1080)):
            x, y = hud.default_position((0, 0, 1920, 1080), 1.0)
        self.assertEqual(x, 1920 - hud.WIDTH - 20)
        self.assertEqual(y, 52)

    def test_a_host_off_screen_is_clamped_back_onto_the_work_area(self) -> None:
        with mock.patch.object(hud, "_work_area", return_value=(0, 0, 1920, 1080)):
            x, y = hud.default_position((5000, 5000, 6000, 6000), 1.0)
        self.assertEqual(x, 1920 - hud.WIDTH - 20)
        self.assertEqual(y, 1080 - hud.HEIGHT - 20)

    def test_a_scaled_screen_is_converted_back_to_the_logical_position(self) -> None:
        with mock.patch.object(hud, "_work_area", return_value=(0, 0, 1920, 1080)):
            x, y = hud.default_position((0, 0, 1920, 1080), 1.25)
        self.assertEqual(y, 52)
        self.assertGreaterEqual(x, 0)
        self.assertLessEqual(x, 1920 - hud.WIDTH - 20)


class LaunchTests(IsolatedHudTests):
    def test_the_spawn_names_the_hud_flag_and_the_fixed_port(self) -> None:
        argv, cwd = hud.spawn_command("127.0.0.1", 18927)
        self.assertIn("--hud", argv)
        self.assertEqual(argv[argv.index("--port") + 1], "18927")
        self.assertEqual(Path(argv[argv.index("--hud") - 1]).name, "entry.py")
        self.assertEqual(cwd, REPO)

    def test_a_frozen_launcher_reuses_its_own_executable(self) -> None:
        exe = str(Path(self._tmp.name) / "CommandCodeQuota.exe")
        with mock.patch.object(sys, "frozen", True, create=True), mock.patch.object(
            sys, "executable", exe
        ):
            argv, cwd = hud.spawn_command("127.0.0.1", 18927)
        self.assertEqual(argv, [exe, "--hud", "--port", "18927"])
        self.assertEqual(cwd, Path(exe).resolve().parent)

    def test_an_existing_window_is_not_started_twice(self) -> None:
        with mock.patch.object(
            hud, "status", return_value={"ok": True, "running": True, "pid": 7}
        ), mock.patch.object(hud, "spawn") as spawn:
            result = hud.ensure_running()
        self.assertTrue(result["ok"])
        self.assertFalse(result["started"])
        spawn.assert_not_called()

    def test_the_operator_can_turn_the_companion_off(self) -> None:
        with mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_HUD": "0"}), mock.patch.object(
            hud, "status", return_value={"ok": True, "running": False, "pid": 0}
        ), mock.patch.object(hud, "spawn") as spawn:
            result = hud.ensure_running()
        self.assertFalse(result["ok"])
        self.assertEqual(result["skipped"], "disabled")
        spawn.assert_not_called()

    def test_a_missing_window_is_spawned_once(self) -> None:
        with mock.patch.object(
            hud, "status", return_value={"ok": True, "running": False, "pid": 0}
        ), mock.patch.object(hud, "spawn", return_value=4242) as spawn:
            result = hud.ensure_running("127.0.0.1", 18927)
        self.assertTrue(result["ok"])
        self.assertTrue(result["started"])
        self.assertEqual(result["pid"], 4242)
        spawn.assert_called_once_with("127.0.0.1", 18927)

    def test_a_zero_port_is_refused_before_the_webview_import(self) -> None:
        with mock.patch.object(hud, "install_error_sinks"), mock.patch.object(
            hud, "import_webview"
        ) as imported:
            self.assertEqual(hud.main(port=0), 2)
        imported.assert_not_called()

    def test_a_second_instance_focuses_instead_of_opening_another_window(self) -> None:
        with mock.patch.object(hud, "install_error_sinks"), mock.patch.object(
            hud, "acquire_single_instance", return_value=False
        ), mock.patch.object(hud, "focus_existing_window", return_value=True):
            self.assertEqual(hud.main(port=18927), 0)


class ReachabilityTests(IsolatedHudTests):
    def setUp(self) -> None:
        super().setUp()
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _VersionHandler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_the_probe_takes_a_base_url(self) -> None:
        # The first HUD build passed the page URL here, which requested
        # /hud.html/api/version and timed out for fifteen seconds.
        base = f"http://127.0.0.1:{self.port}"
        self.assertTrue(hud.service_reachable(base))
        self.assertFalse(hud.service_reachable(base + "/hud.html"))

    def test_the_probe_bypasses_the_system_proxy(self) -> None:
        with mock.patch.dict(
            os.environ,
            {"HTTP_PROXY": "http://127.0.0.1:9", "http_proxy": "http://127.0.0.1:9"},
        ):
            self.assertTrue(
                hud.service_reachable(f"http://127.0.0.1:{self.port}")
            )

    def test_the_theme_also_takes_a_base_url(self) -> None:
        # Passing the page URL made this request `/hud.html/api/theme`, and the window
        # fell back to the system theme while the page itself was dark.
        base = f"http://127.0.0.1:{self.port}"

        def resolve(mode: str) -> dict[str, str]:
            effective = "dark" if mode == "dark" else "light"
            return {"mode": mode, "effective": effective, "system": "light"}

        with mock.patch.object(hud.system_theme, "resolve", side_effect=resolve):
            self.assertEqual(hud.service_theme(base)["effective"], "dark")
            # The page URL answers 404, so the resolver sees "system" and stays light.
            self.assertEqual(
                hud.service_theme(base + "/hud.html")["effective"], "light"
            )


if __name__ == "__main__":
    unittest.main()
