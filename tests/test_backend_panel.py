"""The console is the operator view: it monitors the service and manages the carrier.

Three things must hold together: /api/backend answers with what the card renders, every
id the card touches exists in the markup, and the two write endpoints (install/restart)
are guarded. The panel window remains our own WebView2 shell - not a debuggable one and
not a borrowed browser window.

Every test here points the mod manager at a temporary home. The console's own default is
the operator's ``~/.commandcode/mods``, and a test that reads or writes that directory
would make the result depend on what this machine happens to have installed.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from app import server as server_module
from app.mod_install import ModManager
from app.server import QuotaService
from app.store import data_dir, default_database_path, migrate_legacy_database

REPO = Path(__file__).resolve().parent.parent


class ServiceCase(unittest.TestCase):
    """A demo service with its data and mod homes inside one temporary directory."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="ccq-panel-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self._previous_data = os.environ.get("COMMANDCODE_QUOTA_DATA")
        os.environ["COMMANDCODE_QUOTA_DATA"] = str(self.root / "data")
        self.addCleanup(self._restore_data_env)
        self.manager = ModManager(home=self.root / "home", build_dir=self.root / "build")

    def _restore_data_env(self) -> None:
        if self._previous_data is None:
            os.environ.pop("COMMANDCODE_QUOTA_DATA", None)
        else:
            os.environ["COMMANDCODE_QUOTA_DATA"] = self._previous_data

    def make_service(self) -> QuotaService:
        service = QuotaService(demo=True, mod_manager=self.manager)
        self.addCleanup(service.store.close)
        return service

    def serve(self) -> QuotaService:
        service = self.make_service()
        _host, port = server_module.start_server(host="127.0.0.1", port=0, service=service)
        self.addCleanup(server_module.stop_server)
        self.port = port
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return service

    def request(self, path: str, *, method: str = "GET", payload: object = None) -> tuple[int, dict]:
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=data,
            method=method,
            headers={"content-type": "application/json"} if data is not None else {},
        )
        try:
            with self.opener.open(request, timeout=20) as reply:
                return reply.status, json.loads(reply.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            return exc.code, json.loads(body) if body else {}


class BackendStatusTests(ServiceCase):
    def test_shape_matches_what_the_card_renders(self) -> None:
        status = self.make_service().backend_status()
        self.assertEqual(
            set(status),
            {
                "pid", "mode", "frozen", "uptime_seconds", "port", "data_dir", "widget_version",
                "source_version", "source_error", "credential", "refresh", "store",
                "carrier", "host_processes", "mod", "health", "controls", "log_tail",
            },
        )
        self.assertEqual(status["mode"], "demo")
        self.assertEqual(
            set(status["credential"]), {"configured", "mode", "key_source"}
        )
        self.assertEqual(
            set(status["refresh"]),
            {
                "state", "configured", "fetched_at", "age_ms", "refresh_seconds",
                "refreshing", "last_error", "usage_error",
            },
        )
        self.assertEqual(
            set(status["store"]),
            {
                "usage_records", "usage_oldest_ms", "usage_newest_ms",
                "cache_buckets", "cache_oldest_ms", "cache_newest_ms",
            },
        )
        # The carrier is the host's own mod: whether it is up, whether it says it is
        # carrying, and when it last said so. Nothing about DevTools is left to report.
        self.assertEqual(
            set(status["carrier"]),
            {"present", "pid", "alive", "version", "carrier", "push", "injected",
             "native", "surface", "age_seconds", "fresh", "rows"},
        )
        self.assertEqual(set(status["health"]), {"state", "checks"})
        self.assertEqual(set(status["controls"]), {"install", "uninstall", "restart"})
        self.assertEqual(
            [check["id"] for check in status["health"]["checks"]],
            ["backend", "credentials", "upstream", "version", "plugin", "carrier"],
        )

    def test_the_health_state_is_taken_from_the_worst_check(self) -> None:
        status = self.make_service().backend_status()
        self.assertFalse(status["mod"]["installed"])
        by_id = {check["id"]: check for check in status["health"]["checks"]}
        self.assertEqual(by_id["plugin"]["level"], "warn")
        self.assertEqual(by_id["plugin"]["action"], "install")
        self.assertEqual(by_id["credentials"]["level"], "info")
        self.assertEqual(status["health"]["state"], "warn")

    def test_no_account_data_leaks_into_the_operator_view(self) -> None:
        # The card is loopback-only, but the endpoint must not become a way to read the
        # key or the account identity out of a running service.
        text = json.dumps(self.make_service().backend_status(), ensure_ascii=False)
        for forbidden in ("api_key", "masked_key", "email", "cc-"):
            self.assertNotIn(forbidden, text)

    def test_log_tail_is_bounded_and_reads_the_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "watchdog.log"
            log.write_text("\n".join(f"line {n}" for n in range(500)), encoding="utf-8")
            tail = QuotaService._log_tail(log)
            self.assertEqual(len(tail), 40)
            self.assertEqual(tail[-1], "line 499")

    def test_missing_log_is_a_state_not_a_crash(self) -> None:
        self.assertEqual(QuotaService._log_tail(Path(tempfile.gettempdir()) / "no-such-ccq.log"), [])


class ModRoutesTests(ServiceCase):
    def test_install_and_uninstall_are_guarded_and_reversible(self) -> None:
        self.serve()
        target = self.root / "home" / ".commandcode" / "mods" / "ccq-gauge"

        status, body = self.request("/api/mod/install", method="POST", payload={})
        self.assertEqual(status, 400, body)
        self.assertFalse(target.exists(), "an unconfirmed request must not write")

        status, body = self.request(
            "/api/mod/install", method="POST", payload={"confirm": True}
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["action"], "installed")
        self.assertTrue(body["native"], body)
        self.assertEqual(body["mod_version"], body["version"])
        self.assertTrue(target.is_dir())
        self.assertEqual(
            sorted(entry.name for entry in target.iterdir()),
            ["index.ts", "manifest.json", "package.json"],
        )
        self.assertTrue(body["status"]["mod"]["installed"])
        self.assertEqual(body["status"]["mod"]["widget_version"], body["widget_version"])
        self.assertTrue(body["status"]["mod"]["payload_matches_source"])

        status, body = self.request(
            "/api/mod/uninstall", method="POST", payload={"confirm": True}
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(body["ok"], body)
        self.assertEqual(body["reason"], "removed")
        self.assertFalse(target.exists())
        self.assertFalse(body["status"]["mod"]["installed"])

    def test_a_foreign_directory_is_reported_and_left_alone(self) -> None:
        self.serve()
        target = self.root / "home" / ".commandcode" / "mods" / "ccq-gauge"
        target.mkdir(parents=True)
        foreign = target / "somebody-elses.ts"
        foreign.write_text("// not ours\n", encoding="utf-8")

        status, body = self.request(
            "/api/mod/install", method="POST", payload={"confirm": True}
        )
        self.assertEqual(status, 409, body)
        self.assertFalse(body["ok"])
        self.assertIn("不是本插件创建的", body["error"])
        self.assertTrue(foreign.exists())

    def test_uninstall_keeps_the_users_own_mods(self) -> None:
        self.serve()
        sibling = self.root / "home" / ".commandcode" / "mods" / "user-mod.ts"
        sibling.parent.mkdir(parents=True)
        sibling.write_text("// mine\n", encoding="utf-8")
        self.request("/api/mod/install", method="POST", payload={"confirm": True})
        status, body = self.request(
            "/api/mod/uninstall", method="POST", payload={"confirm": True}
        )
        self.assertEqual(status, 200, body)
        self.assertTrue(sibling.exists())

    def test_the_status_reads_the_injected_home_not_the_operators(self) -> None:
        status = self.make_service().backend_status()
        self.assertTrue(status["mod"]["path"].startswith(str(self.root)))
        self.assertEqual(status["controls"]["uninstall"]["supported"], False)


class RestartTests(ServiceCase):
    def fake_server(self) -> mock.Mock:
        fake = mock.Mock()
        fake.server_address = ("127.0.0.1", 18927)
        return fake

    def test_a_demo_instance_cannot_be_restarted_from_the_panel(self) -> None:
        service = self.make_service()
        support = service.restart_support()
        self.assertFalse(support["supported"])
        self.assertIn("演示", support["reason"])

    @unittest.skipUnless(os.name == "nt", "the restart helper is PowerShell")
    def test_the_standard_instance_is_allowed(self) -> None:
        service = self.make_service()
        service.demo = False
        with mock.patch.object(server_module, "_server", self.fake_server()):
            support = service.restart_support()
            self.assertTrue(support["supported"], support)
            self.assertTrue(support["log"].endswith("restart.log"))

    @unittest.skipUnless(os.name == "nt", "the restart helper is PowerShell")
    def test_the_helper_is_invoked_without_a_shell(self) -> None:
        service = self.make_service()
        service.demo = False
        with (
            mock.patch.object(server_module, "_server", self.fake_server()),
            mock.patch.object(server_module.shutil, "which", return_value="powershell.exe"),
            mock.patch.object(server_module.subprocess, "Popen") as popen,
        ):
            result = service.restart_backend()
        self.assertTrue(result["ok"], result)
        argv = popen.call_args.args[0]
        self.assertEqual(argv[-2:], ["-BackendOnly", "-Restart"])
        self.assertTrue(any(str(part).endswith("open-panel.ps1") for part in argv))
        self.assertNotIn("shell", popen.call_args.kwargs)

    @unittest.skipUnless(os.name == "nt", "the restart helper is a Windows exe")
    def test_the_frozen_exe_uses_its_own_restart_helper(self) -> None:
        service = self.make_service()
        service.demo = False
        with (
            mock.patch.object(sys, "frozen", True, create=True),
            mock.patch.object(server_module, "_server", self.fake_server()),
            mock.patch.object(server_module.subprocess, "Popen") as popen,
        ):
            support = service.restart_support()
            self.assertTrue(support["supported"], support)
            self.assertEqual(support["mode"], "exe")
            result = service.restart_backend()
        self.assertTrue(result["ok"], result)
        argv = popen.call_args.args[0]
        self.assertEqual(argv[0], sys.executable)
        self.assertIn("--restart-helper", argv)
        self.assertIn(str(os.getpid()), argv)
        self.assertIn("18927", argv)
        self.assertIn("live", argv)
        self.assertNotIn("shell", popen.call_args.kwargs)

    @unittest.skipUnless(os.name == "nt", "the restart helper is PowerShell")
    def test_a_second_request_while_one_is_pending_is_refused(self) -> None:
        service = self.make_service()
        service.demo = False
        with (
            mock.patch.object(server_module, "_server", self.fake_server()),
            mock.patch.object(server_module.shutil, "which", return_value="powershell.exe"),
            mock.patch.object(server_module.subprocess, "Popen"),
        ):
            first = service.restart_backend()
            second = service.restart_backend()
        self.assertTrue(first["ok"], first)
        self.assertFalse(second["ok"])
        self.assertIn("重启", second["error"])

    def test_a_non_standard_port_is_refused(self) -> None:
        service = self.make_service()
        service.demo = False
        fake = mock.Mock()
        fake.server_address = ("127.0.0.1", 18999)
        with mock.patch.object(server_module, "_server", fake):
            support = service.restart_support()
        self.assertFalse(support["supported"])
        self.assertIn("18927", support["reason"])

    def test_the_restart_route_requires_confirmation(self) -> None:
        self.serve()
        status, body = self.request("/api/backend/restart", method="POST", payload={})
        self.assertEqual(status, 400, body)
        self.assertFalse(body["ok"])

    def test_the_restart_route_refuses_a_demo_instance(self) -> None:
        self.serve()
        status, body = self.request(
            "/api/backend/restart", method="POST", payload={"confirm": True}
        )
        self.assertEqual(status, 409, body)
        self.assertFalse(body["ok"])
        self.assertIn("演示", body["error"])


class PanelWiringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.script = (REPO / "app" / "web" / "app.js").read_text(encoding="utf-8")
        self.html = (REPO / "app" / "web" / "index.html").read_text(encoding="utf-8")
        self.server = (REPO / "app" / "server.py").read_text(encoding="utf-8")

    def test_every_id_the_service_card_touches_exists_in_the_markup(self) -> None:
        referenced = set(re.findall(r'\$\("([A-Za-z0-9_-]+)"\)', self.script))
        self.assertGreater(len(referenced), 50, "no ids found - did the $() helper get renamed?")
        missing = sorted(name for name in referenced if f'id="{name}"' not in self.html)
        self.assertEqual(missing, [])

    def test_the_card_asks_the_endpoints_that_exist(self) -> None:
        # The install/uninstall URL is assembled from the action name, so the script
        # carries the prefix rather than either literal path.
        for endpoint in ("/api/backend", "/api/mod/", "/api/backend/restart"):
            self.assertIn(endpoint, self.script)
        for endpoint in ("/api/backend", "/api/mod/install", "/api/mod/uninstall",
                         "/api/backend/restart"):
            self.assertIn(f'"{endpoint}"', self.server)

    def test_the_card_is_not_behind_the_credential_gate(self) -> None:
        # #dashboard is hidden while no account is connected; installing the carrier and
        # watching the backend is exactly the work that must not require a login.
        gate = self.html.index('<main class="dashboard" id="dashboard"')
        gate_end = self.html.index("</main>", gate)
        self.assertNotIn('id="service-shell"', self.html[gate:gate_end])
        self.assertIn('id="service-shell"', self.html[:gate])

    def test_the_service_card_names_the_carrier_and_the_plugin(self) -> None:
        for name in (
            "service-state", "service-summary", "service-backend", "service-upstream",
            "service-plugin", "service-carrier", "health-list", "mod-install",
            "mod-uninstall", "backend-restart", "service-refresh", "backend-log",
        ):
            self.assertIn(f'id="{name}"', self.html)
        self.assertIn("status.carrier", self.script)
        self.assertIn("status.mod", self.script)
        self.assertNotIn("backend-pid", self.html)

    def test_the_installed_plugin_action_says_reload_and_names_its_timing(self) -> None:
        # 重载, not 更新: the action rewrites the files; an open conversation keeps the
        # code it loaded. The note names a full restart instead of implying a hot swap,
        # and the desktop has no /mods reload IPC, so the note must not promise one.
        self.assertIn('"重载插件"', self.script)
        self.assertIn("不热替换已经加载旧版 mod 的对话", self.script)
        self.assertIn("完全退出并重启 Command Code", self.script)
        self.assertNotIn("/mods reload", self.script)
        self.assertNotIn('"更新插件"', self.script)

    def test_the_sidebar_switches_the_two_monitored_pages(self) -> None:
        # Command Code and OpenCode are two views of the same console; the service,
        # history and conversation cards stay on the Command Code side.
        for page in ("commandcode", "opencode"):
            self.assertIn(f'data-page="{page}"', self.html)
            self.assertIn(f'data-page-view="{page}"', self.html)
        self.assertIn('<main class="dashboard opencode-shell" data-page-view="opencode"', self.html)
        for name in ("cc-dot", "opencode-dot", "cc-side-hint", "opencode-side-hint"):
            self.assertIn(f'id="{name}"', self.html)
        for token in ("function setPage(", "function savedPage(", "localStorage.setItem(PAGE_KEY",
                      'allowNotOk: true'):
            self.assertIn(token, self.script)

    def test_the_old_drawer_section_is_gone(self) -> None:
        # The card replaced "设置 → 后端运行"; leaving both would be two renderers for the
        # same facts, which is how one of them ends up stale.
        self.assertNotIn("后端运行", self.html)
        self.assertNotIn("loadBackendStatus", self.script)

    def test_every_check_action_has_a_handler(self) -> None:
        # The health list renders buttons from the server's `action` field. A new action
        # name with no branch here would render a button that does nothing.
        for action in ("connect", "install", "reload", "restart"):
            self.assertIn(f'case "{action}"', self.script)


class PanelWindowTests(unittest.TestCase):
    """The window the panel opens must not be a window any local page can drive."""

    def setUp(self) -> None:
        self.panel = (REPO / "open-panel.ps1").read_text(encoding="utf-8-sig")
        self.shell = (REPO / "app" / "panel.py").read_text(encoding="utf-8-sig")

    def test_the_conversation_table_is_not_behind_the_credential_gate(self) -> None:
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

    def test_the_history_section_is_not_behind_the_credential_gate(self) -> None:
        # It reads the same local transcripts as the conversation table; the billing
        # dashboard is the part that disappears without a login.
        html = (REPO / "app" / "web" / "index.html").read_text(encoding="utf-8")
        gate = html.index('<main class="dashboard" id="dashboard"')
        self.assertNotIn("history-panel", html[gate:html.index("</main>", gate)])
        self.assertIn('<main class="dashboard history-shell"', html)
        self.assertIn('id="history-range"', html)

    def test_the_history_section_asks_the_local_endpoint_that_exists(self) -> None:
        script = (REPO / "app" / "web" / "app.js").read_text(encoding="utf-8")
        server = (REPO / "app" / "server.py").read_text(encoding="utf-8")
        self.assertIn("/api/usage/history", script)
        self.assertIn('path == "/api/usage/history" and method == "GET"', server)
        # The section must name its source explicitly; the billing aggregate is a
        # different answer and the two are never added together.
        self.assertIn('"local-transcripts"', server)
        self.assertIn("不合并", (REPO / "app" / "web" / "index.html").read_text(encoding="utf-8"))

    def test_the_onboarding_leads_with_local_credentials(self) -> None:
        # The panel already reads ~/.commandcode/auth.json before anything else. Leading
        # with "sign in to Chrome" made the optional detail path look mandatory.
        html = (REPO / "app" / "web" / "index.html").read_text(encoding="utf-8")
        self.assertIn("启动时会先检测本机已有的 Command Code 凭据", html)
        self.assertIn("浏览器会话是可选的", html)
        self.assertNotIn("推荐直接登录 Command Code", html)
        self.assertLess(
            html.index('id="connect-button"'),
            html.index('id="chrome-login-button"'),
            "the API-key path must come before the optional browser session",
        )

    def test_the_browser_session_is_demoted_to_a_settings_option(self) -> None:
        html = (REPO / "app" / "web" / "index.html").read_text(encoding="utf-8")
        script = (REPO / "app" / "web" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="browser-session-badge"', html)
        self.assertIn('id="settings-chrome-login"', html)
        self.assertIn("只影响账户级逐请求明细", html)
        self.assertIn("逐条记录依赖可选的浏览器会话", html)
        # The dashboard must not nag on every load; the entry point is the settings
        # section, and the records note explains what is missing when it matters.
        self.assertNotIn("模型明细、缓存命中与逐条记录需要", script)
        self.assertNotIn('action: "chrome-login"', script)
        self.assertIn("renderBrowserSessionBadge", script)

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
