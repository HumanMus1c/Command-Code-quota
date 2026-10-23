"""Theme resolution shared by the page and the pre-window background.

Two flashes are possible and only one is visible: the page can paint light for a frame,
and WebView2 can paint its own background before the page exists. Both must read the
same answer, decided before ``create_window`` runs.
"""

from __future__ import annotations

import http.server
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from app import panel, server, system_theme
from app.server import QuotaService

REPO = Path(__file__).resolve().parent.parent


class ResolveTests(unittest.TestCase):
    def test_system_mode_follows_the_registry(self) -> None:
        with mock.patch.object(system_theme, "is_dark", return_value=True):
            resolved = system_theme.resolve("system")
        self.assertEqual(resolved["effective"], "dark")
        self.assertEqual(resolved["system"], "dark")
        with mock.patch.object(system_theme, "is_dark", return_value=False):
            resolved = system_theme.resolve("system")
        self.assertEqual(resolved["effective"], "light")

    def test_manual_modes_ignore_the_registry(self) -> None:
        with mock.patch.object(system_theme, "is_dark", return_value=False):
            self.assertEqual(system_theme.resolve("dark")["effective"], "dark")
        with mock.patch.object(system_theme, "is_dark", return_value=True):
            self.assertEqual(system_theme.resolve("light")["effective"], "light")

    def test_an_unknown_mode_is_treated_as_system(self) -> None:
        with mock.patch.object(system_theme, "is_dark", return_value=True):
            self.assertEqual(system_theme.resolve("purple")["mode"], "system")


class ServiceThemeTests(unittest.TestCase):
    def setUp(self) -> None:
        # ``discover -s tests`` imports this module top-level, so tests/__init__'s
        # sandbox is not installed. Pin the directory here or this test saves theme
        # choices into the operator's real database.
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._previous = os.environ.get("COMMANDCODE_QUOTA_DATA")
        os.environ["COMMANDCODE_QUOTA_DATA"] = self._tmp.name
        self.addCleanup(self._restore_data_dir)
        self.service = QuotaService()

    def _restore_data_dir(self) -> None:
        if self._previous is None:
            os.environ.pop("COMMANDCODE_QUOTA_DATA", None)
        else:
            os.environ["COMMANDCODE_QUOTA_DATA"] = self._previous

    def tearDown(self) -> None:
        self.service.store.close()

    def test_the_setting_is_the_source_of_truth(self) -> None:
        self.service.save_settings({"theme_mode": "dark"})
        with mock.patch.object(system_theme, "is_dark", return_value=False):
            self.assertEqual(self.service.theme()["effective"], "dark")

    def test_an_unknown_value_is_not_persisted(self) -> None:
        settings = self.service.save_settings({"theme_mode": "purple"})
        self.assertEqual(settings["theme_mode"], "system")

    def test_index_html_carries_the_theme_before_any_script(self) -> None:
        self.service.save_settings({"theme_mode": "dark"})
        handler = SimpleNamespace(server=SimpleNamespace(service=self.service))
        with mock.patch.object(system_theme, "is_dark", return_value=False):
            html = server._index_html(handler)
        self.assertIn('data-theme="dark"', html)
        self.assertIn('data-theme-mode="dark"', html)
        self.assertIn('name="theme-color" content="#14121a"', html)

    def test_light_is_injected_with_the_light_background(self) -> None:
        self.service.save_settings({"theme_mode": "light"})
        handler = SimpleNamespace(server=SimpleNamespace(service=self.service))
        html = server._index_html(handler)
        self.assertIn('data-theme="light"', html)
        self.assertIn('name="theme-color" content="#7c5cf6"', html)


class _ThemeEndpoint(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/theme":
            body = json.dumps({"mode": "dark", "effective": "dark"}).encode()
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


class PanelPreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _ThemeEndpoint)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def test_the_panel_reads_the_service_mode(self) -> None:
        theme = panel.service_theme(panel.panel_url("127.0.0.1", self.port))
        self.assertEqual(theme["effective"], "dark")

    def test_a_missing_endpoint_falls_back_to_the_registry(self) -> None:
        spare = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MissingEndpoint)
        port = spare.server_address[1]
        thread = threading.Thread(target=spare.serve_forever, daemon=True)
        thread.start()
        try:
            with mock.patch.object(system_theme, "is_dark", return_value=True):
                theme = panel.service_theme(
                    panel.panel_url("127.0.0.1", port), timeout=0.5
                )
        finally:
            spare.shutdown()
            spare.server_close()
            thread.join(timeout=1)
        self.assertEqual(theme["mode"], "system")
        self.assertEqual(theme["effective"], "dark")

    def test_background_matches_the_effective_theme(self) -> None:
        self.assertEqual(panel.background_for({"effective": "dark"}), panel.BACKGROUND_DARK)
        self.assertEqual(panel.background_for({"effective": "light"}), panel.BACKGROUND_LIGHT)
        self.assertEqual(panel.window_options(panel.BACKGROUND_DARK)["background_color"], "#14121a")

    def test_the_theme_is_read_before_the_window_is_created(self) -> None:
        source = (REPO / "app" / "panel.py").read_text(encoding="utf-8")
        self.assertLess(
            source.index("theme = service_theme(url)"),
            source.index("webview.create_window("),
        )


class _MissingEndpoint(http.server.BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        body = b"not found"
        self.send_response(404)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args) -> None:
        pass


if __name__ == "__main__":
    unittest.main()
