"""Tests for the watchdog diagnostics and the one entry that starts them.

Spec L-1..L-6, N-6, D-5/D-8. The DevTools leg these files used to describe is gone:
the board is carried by the mod the host loads, so what is left to pin down is pid
liveness, who is serving the port, whether the carrier is still stamping, and that no
launcher in this repo opens a debugging port any more.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app import watchdog

REPO = Path(__file__).resolve().parent.parent
CSV_OURS = '"Command Code.exe","4242","Console","1","300,000 K"\n'
CSV_HEADER_ONLY = '"Image Name","PID","Session Name","Session#","Mem Usage"\n' + CSV_OURS


class ParseTests(unittest.TestCase):
    def test_process_name_reads_by_position_not_header(self) -> None:
        self.assertEqual(watchdog.parse_process_name(CSV_HEADER_ONLY, 4242), "Command Code.exe")
        self.assertEqual(watchdog.parse_process_name(CSV_OURS, 4242), "Command Code.exe")
        self.assertEqual(watchdog.parse_process_name(CSV_OURS, 77), "")

    def test_process_count(self) -> None:
        self.assertEqual(watchdog.parse_process_count(CSV_OURS * 3, "Command Code.exe"), 3)
        self.assertEqual(watchdog.parse_process_count(CSV_HEADER_ONLY, "Command Code.exe"), 1)


@unittest.skipUnless(os.name == "nt", "native probes are Windows-only")
class NativeProcessProbeTests(unittest.TestCase):
    """The production liveness probe is OpenProcess, not tasklist.

    tasklist cost about 0.23s per call, and /api/backend called it twice; that was half
    a second before the console card could paint. The fake-capture tests above still
    cover the fallback, which is what keeps the injection points working.
    """

    def test_the_current_process_is_alive(self) -> None:
        self.assertTrue(watchdog._native_pid_alive(os.getpid()))

    def test_pid_zero_is_not_a_live_process(self) -> None:
        self.assertFalse(watchdog._native_pid_alive(0))

    def test_the_snapshot_counts_this_interpreter(self) -> None:
        count = watchdog._native_host_processes(Path(sys.executable).name)
        self.assertIsNotNone(count)
        self.assertGreaterEqual(count, 1)

    def test_the_production_path_never_spawns_tasklist(self) -> None:
        with (
            mock.patch.object(watchdog, "_native_pid_alive", return_value=True),
            mock.patch.object(watchdog, "_capture", side_effect=AssertionError("tasklist used")),
        ):
            self.assertTrue(watchdog.pid_alive(4242))

    def test_the_production_count_never_spawns_tasklist(self) -> None:
        with (
            mock.patch.object(watchdog, "_native_host_processes", return_value=3),
            mock.patch.object(watchdog, "_capture", side_effect=AssertionError("tasklist used")),
        ):
            self.assertEqual(watchdog.host_processes(), 3)


class OwnershipTests(unittest.TestCase):
    def test_the_capture_fallback_never_sends_signal_zero(self) -> None:
        seen = []

        def capture(argv):
            seen.append(argv)
            return CSV_OURS

        self.assertTrue(watchdog.pid_alive(4242, capture=capture))
        self.assertFalse(watchdog.pid_alive(-1, capture=capture))
        self.assertTrue(seen and all("kill" not in " ".join(row).lower() for row in seen))

    def test_host_count_never_asks_netstat(self) -> None:
        # netstat was the debugging-port probe. Reading it back in would put a port
        # question into a module that no longer has one.
        def capture(argv):
            if argv[0] == "netstat":
                raise AssertionError("产品代码不该再查谁在监听端口")
            return CSV_OURS

        self.assertEqual(watchdog.host_processes(capture=capture), 1)


class RuntimeDirTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="ccq-watchdog-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.environment = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(self.dir)})
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_corrupt_file_reads_as_absent(self) -> None:
        broken = watchdog.runtime_dir() / "broken.json"
        broken.write_text('{"pid": 1', encoding="utf-8")
        self.assertIsNone(watchdog.read_json(broken))

    def test_file_logger_writes_and_never_raises(self) -> None:
        # pythonw has no console: without this line a silent death is invisible.
        path = watchdog.runtime_dir() / watchdog.LOG_NAME
        watchdog.file_logger(path)("服务启动：pid=1")
        self.assertIn("服务启动", path.read_text(encoding="utf-8"))
        broken = watchdog.file_logger(Path(self.dir) / "no" / "such" / "dir" / "x.log")
        broken("写不进去也不许抛")


class CarrierReportTests(unittest.TestCase):
    """The host's own mod says whether it is carrying the board, and how recently."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="ccq-carrier-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        environment = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(self.dir)})
        environment.start()
        self.addCleanup(environment.stop)
        self.lock = watchdog.runtime_dir() / watchdog.MOD_LOCK_NAME

    def _stamp(self, **fields) -> None:
        record = {"pid": os.getpid(), "token": "mod", "at": time.time() * 1000,
                  "version": "20", "carrier": True, "push": True, "injected": True}
        record.update(fields)
        self.lock.write_text(json.dumps(record), encoding="utf-8")

    def _status(self) -> dict:
        with mock.patch.object(watchdog, "backend_report", lambda **kwargs: {"reachable": False}):
            return watchdog.status(capture=lambda argv: CSV_OURS,
                                   alive=lambda pid: pid == os.getpid())

    def test_a_fresh_pushing_stamp_is_the_carrier(self) -> None:
        self._stamp()
        report = self._status()
        self.assertEqual(report["carrier"], "mod", report)
        self.assertTrue(report["mod"]["fresh"])

    def test_a_stamp_that_is_only_a_claim_is_not_a_carrier(self) -> None:
        # A stopped carrier, or one that never got electron, leaves a record behind.
        self._stamp(push=False, carrier=False)
        self.assertEqual(self._status()["carrier"], "none")

    def test_a_stale_stamp_is_not_a_carrier(self) -> None:
        self._stamp(at=(time.time() - 3600) * 1000)
        report = self._status()
        self.assertFalse(report["mod"]["fresh"], report["mod"])
        self.assertEqual(report["carrier"], "none")

    def test_a_stamp_measured_in_the_wrong_unit_is_never_fresh(self) -> None:
        # Comparing a Date.now() stamp against time.time() yields a huge negative age,
        # which reads as "fresh" forever and switches the staleness guard off.
        self._stamp(at=1000.0)
        self.assertFalse(self._status()["mod"]["fresh"])

    def test_status_reports_no_port_questions(self) -> None:
        self._stamp()
        report = self._status()
        for retired in ("debug_port", "debug_port_stale", "port_owner_is_host",
                        "inject_pid", "inject_mode", "watchdog_pid", "launch_shortcut"):
            self.assertNotIn(retired, report, retired)


class EntryCLITests(unittest.TestCase):
    """entry.py is the only CLI this repo offers, and every flag it takes must go somewhere.

    A flag that parses but is not wired is how ``--watch`` died before the first poll:
    every other mode worked when tried by hand, so nothing pointed at the broken path.
    """

    def parsed(self, argv: list[str]):
        import entry

        with mock.patch.object(sys, "argv", ["entry.py", *argv]):
            return entry.parse_args()

    def test_every_mode_flag_parses(self) -> None:
        for argv in (["--status"], ["--serve"], ["--chrome"], ["--panel"], ["--hud"],
                     ["--install-mod"], ["--uninstall-mod"], ["--mod-status"],
                     ["--uninstall-shortcut"]):
            flag = argv[0].lstrip("-").replace("-", "_")
            self.assertTrue(getattr(self.parsed(argv), flag), argv[0])

    def test_serve_keeps_the_port_status_probes(self) -> None:
        args = self.parsed(["--serve", "--demo"])
        self.assertTrue(args.serve and args.demo)
        self.assertEqual(args.port, 18927)

    def test_the_retired_port_flags_are_rejected(self) -> None:
        import entry

        for argv in (["--watch"], ["--launch"], ["--detach"], ["--probe"],
                     ["--inject"], ["--install-shortcut"], ["--auto-launch"]):
            with (
                mock.patch.object(sys, "argv", ["entry.py", *argv]),
                mock.patch("sys.stderr", new_callable=io.StringIO),
                self.assertRaises(SystemExit),
            ):
                entry.parse_args()

    def test_status_prints_the_report_and_leaves_zero(self) -> None:
        import entry

        with (
            mock.patch.object(sys, "argv", ["entry.py", "--status"]),
            mock.patch.object(watchdog, "status", lambda **kwargs: {"carrier": "none"}),
            mock.patch("sys.stdout", new_callable=io.StringIO) as out,
        ):
            with self.assertRaises(SystemExit) as raised:
                entry.main()
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(json.loads(out.getvalue()), {"carrier": "none"})

    def test_serve_calls_the_server_with_nothing_to_inject(self) -> None:
        import entry

        captured: dict = {}
        with (
            mock.patch.object(sys, "argv", ["entry.py", "--serve", "--port", "0"]),
            mock.patch("app.server.run_foreground", lambda **kwargs: captured.update(kwargs)),
        ):
            entry.main()
        self.assertEqual(captured, {"host": "127.0.0.1", "port": 0, "demo": False})

    def test_hud_reaches_the_companion_with_the_same_host_and_port(self) -> None:
        import entry

        captured: dict = {}
        with (
            mock.patch.object(sys, "argv", ["entry.py", "--hud", "--port", "18928"]),
            mock.patch("app.hud.main", lambda **kwargs: captured.update(kwargs) or 0),
        ):
            with self.assertRaises(SystemExit) as raised:
                entry.main()
        self.assertEqual(raised.exception.code, 0)
        self.assertEqual(captured, {"host": "127.0.0.1", "port": 18928})

    def test_uninstall_shortcut_reports_and_exits_with_its_own_code(self) -> None:
        import entry
        from app import launch_shortcut

        with (
            mock.patch.object(sys, "argv", ["entry.py", "--uninstall-shortcut"]),
            mock.patch.object(launch_shortcut, "restore",
                              lambda **kwargs: {"ok": True, "state": "nothing-to-restore"}),
            mock.patch("sys.stdout", new_callable=io.StringIO),
        ):
            with self.assertRaises(SystemExit) as raised:
                entry.main()
        self.assertEqual(raised.exception.code, 0)


class NoLoginAutostartTests(unittest.TestCase):
    """The readout follows Command Code, so nothing may register a login autostart.

    Two mechanisms existed at different times - the HKCU Run key and a 「启动」folder
    .lnk - and only a check that reads the scripts keeps them from coming back.
    """

    @staticmethod
    def _text(relative: str) -> str:
        return (REPO / relative).read_text(encoding="utf-8-sig")

    def test_installer_never_registers_the_run_key(self) -> None:
        install = self._text("install.ps1")
        self.assertNotIn("New-ItemProperty", install)
        self.assertNotIn("Register-Autostart", install)

    def test_shortcut_tool_never_registers_a_startup_entry(self) -> None:
        self.assertNotIn("GetFolderPath('Startup')", self._text("tools/make-shortcut.ps1"))

    def test_uninstaller_still_clears_both_legacy_registrations(self) -> None:
        # Dropping a feature without a removal path strands the entry forever:
        # an older machine would keep launching the gauge at login with nothing
        # in the current code that even knows it registered it.
        uninstall = self._text("uninstall.ps1")
        self.assertIn("Remove-ItemProperty", uninstall)
        self.assertIn("Command Code Quota Server.lnk", uninstall)


class PanelStarterTests(unittest.TestCase):
    """One double-click ensures the service and opens the panel; that decision has one home.

    Two copies of "is the service already running" is what once started a second
    instance on the same port. So these read the scripts rather than trusting a run.
    """

    @staticmethod
    def _text(relative: str) -> str:
        return (REPO / relative).read_text(encoding="utf-8-sig")

    def setUp(self) -> None:
        self.starter = self._text("open-panel.ps1")

    def test_the_retired_launchers_are_gone(self) -> None:
        for retired in ("quota-launch.cmd", "panel-window.cmd", "start-readout.ps1",
                        "launch.ps1", "start_chrome.bat", "start_server.bat",
                        "tools/start-widget.ps1", "app/inject.py"):
            self.assertFalse((REPO / retired).exists(), retired)

    def test_the_starter_serves_only_and_touches_no_process(self) -> None:
        self.assertIn("'--serve'", self.starter)
        # It must not touch the user's running session, and it has nothing to inject.
        self.assertNotIn("Stop-Process", self.starter)
        self.assertNotIn("Win32_Process", self.starter)
        self.assertNotIn("--inject", self.starter)

    def test_the_starter_asks_the_service_who_it_is(self) -> None:
        # An inject lock is not the question any more: reading "no injector" as
        # "nothing runs" is what let a second instance start alongside the first.
        self.assertIn("Get-ServingPid", self.starter)
        self.assertIn("/api/state", self.starter)
        self.assertIn("meta.pid", self.starter)

    def test_the_installer_delegates_instead_of_copying_the_decision(self) -> None:
        install = self._text("install.ps1")
        self.assertIn("open-panel.ps1", install)
        self.assertIn("-BackendOnly", install)
        self.assertNotIn("Get-ServiceArguments", install)

    def test_the_starter_probes_http_instead_of_starting_a_second_python(self) -> None:
        # The old warm path spent ~0.8 s in `entry.py --status` before opening the panel.
        # Health details (including version drift) now live in the panel's service card,
        # which the panel fetches itself.
        self.assertNotIn("EntryPy --status", self.starter)
        self.assertIn("Start-Sleep -Milliseconds 100", self.starter)
        self.assertNotIn("Start-Sleep -Milliseconds 1500", self.starter)
        self.assertIn("-Restart", self.starter)

    def test_the_window_is_not_stolen_by_the_venv_redirector(self) -> None:
        # .venv\Scripts\pythonw.exe re-execs the console interpreter named in
        # pyvenv.cfg, which is what popped a terminal window despite -WindowStyle Hidden.
        # Both detached processes (service and panel) go through one helper, so the
        # workaround exists once.
        self.assertIn("pyvenv.cfg", self.starter)
        self.assertIn("pythonw.exe", self.starter)
        self.assertIn("-FilePath (Get-WindowlessPython)", self.starter)
        self.assertNotIn("-FilePath $VenvPyw", self.starter)
        self.assertEqual(self.starter.count("Start-Process -FilePath"), 1)

    def test_the_starter_opens_the_panel_window_and_reads_its_exit(self) -> None:
        # A panel process that exits at once never showed a window; the launcher has to
        # say why instead of leaving the double-click silent.
        self.assertIn("'--panel'", self.starter)
        self.assertIn("WaitForExit", self.starter)
        self.assertIn("panel.log", self.starter)

    def test_the_panel_window_is_not_started_hidden(self) -> None:
        # -WindowStyle Hidden reaches the child as STARTF_USESHOWWINDOW/SW_HIDE, and the
        # WinForms form is then created *not visible*: the dashboard loads into a window
        # nobody can see, and the next launch cannot find it to focus. Measured, not
        # guessed - the first live run showed two invisible forms.
        self.assertIn("-Style 'Normal'", self.starter)
        self.assertIn("SW_SHOW", self._text("app/panel.py"))

    def test_it_feeds_the_venv_packages_and_keeps_output_on_disk(self) -> None:
        self.assertIn("PYTHONPATH", self.starter)
        self.assertIn("site-packages", self.starter)
        self.assertIn("-RedirectStandardOutput", self.starter)
        self.assertIn("-RedirectStandardError", self.starter)


class NoDebuggingPortLeftTests(unittest.TestCase):
    """The product may not open, launch, or attach to a debugging port.

    Kept as a text scan because the failure is invisible from Python: a stray flag in a
    launcher hands every local process a way to drive the host, and the single-instance
    lock then makes that state permanent. ``tools/`` is excluded on purpose - those rigs
    only work when the user starts the host with a port by hand, and deleting them would
    retire the freeze evidence along with the code.
    """

    def product_files(self) -> list[Path]:
        files = sorted(REPO.glob("*.ps1")) + sorted(REPO.glob("*.cmd")) + sorted(REPO.glob("*.bat"))
        files += sorted((REPO / "app").rglob("*.py"))
        files += [REPO / "entry.py", REPO / "mod" / "index.ts"]
        files += sorted((REPO / "app" / "web").glob("*.js"))
        return files

    def test_no_product_file_hands_the_host_a_debugging_port(self) -> None:
        # --remote-debugging-address=127.0.0.1 with port 0 was how we attached to the
        # host. Chrome's own 9333 credential port is a different question and stays,
        # so the scan looks for the host-launch flags, not for the word "debugging".
        offenders = []
        for path in self.product_files():
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            if "--remote-debugging-address" in text or "--remote-debugging-port=0" in text:
                offenders.append(path.relative_to(REPO).as_posix())
        self.assertEqual(offenders, [])

    def test_nothing_in_the_product_imports_the_devtools_module(self) -> None:
        offenders = [
            path.relative_to(REPO).as_posix() for path in self.product_files()
            if ".inject" in path.read_text(encoding="utf-8-sig", errors="replace")
        ]
        self.assertEqual(offenders, [])


@unittest.skipUnless(os.name == "nt", "the console window is a Windows behaviour")
class ConsoleHygieneTests(unittest.TestCase):
    """A service with no console must not hand one to every tool it probes with.

    ``windowsHide`` only applies to ``shell=True`` in this interpreter, so a
    ``tasklist``/``powershell`` probe from ``pythonw`` pops a window that flashes and
    closes - which is what the user reported seeing when opening a chat.
    """

    def test_capture_hides_the_child_console(self) -> None:
        seen = {}

        def fake_run(argv, **kwargs):
            seen.update(kwargs)
            return mock.Mock(stdout="")

        with mock.patch.object(watchdog.subprocess, "run", fake_run):
            watchdog._capture(["tasklist", "/FI", "PID eq 1"])
        self.assertIsNotNone(seen.get("startupinfo"), "no STARTUPINFO, so a console is created")
        self.assertTrue(seen["startupinfo"].dwFlags & watchdog.subprocess.STARTF_USESHOWWINDOW)
        self.assertEqual(seen["startupinfo"].wShowWindow, watchdog.subprocess.SW_HIDE)
        self.assertEqual(seen.get("creationflags"), watchdog.subprocess.CREATE_NO_WINDOW)

    def test_the_shortcut_probe_shares_the_same_hiding_helper(self) -> None:
        # powershell is the slowest of these probes, so its window is the most visible.
        from app import launch_shortcut

        source = Path(launch_shortcut.__file__).read_text(encoding="utf-8")
        self.assertIn("from .watchdog import hidden_flags", source)
        self.assertIn("**hidden_flags()", source)


class ServiceIdentityTests(unittest.TestCase):
    """Who is serving this port, and are they serving the version on disk.

    Both checks exist because of a real outage: a second instance bound the same port
    (SO_REUSEADDR) and a stale v19 server kept answering a v20 board, which dropped
    every payload and looked like a rendering bug.
    """

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="ccq-svcid-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        patcher = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(self.dir)})
        patcher.start()
        self.addCleanup(patcher.stop)
        from app import server

        self.server = server
        self.service = server.QuotaService(demo=True)
        _host, port = server.start_server(host="127.0.0.1", port=0, service=self.service)
        self.port = port
        self.addCleanup(server.stop_server)
        self.addCleanup(self.service.stop)

    def test_the_service_names_its_own_process(self) -> None:
        report = watchdog.backend_report(port=self.port)
        self.assertTrue(report["reachable"], report)
        self.assertEqual(report["pid"], os.getpid())
        self.assertEqual(report["mode"], "demo")

    def test_the_version_it_serves_is_the_one_in_the_widget_source(self) -> None:
        # There used to be a second copy of this number hand-written in the DevTools
        # module. One source means one way to drift.
        from app import mod_install

        expected = mod_install.widget_version()
        self.assertEqual(watchdog.backend_report(port=self.port)["widget_version"], expected)
        self.assertEqual(self.service.widget_version, expected)

    def test_the_payload_is_tagged_with_that_version(self) -> None:
        payload = self.server.build_payload(self.service)
        self.assertEqual(payload["version"], self.service.widget_version)
        self.assertEqual(
            set(payload["windows"]), {"five_hour", "weekly", "monthly"}
        )
        self.assertEqual(
            set(payload),
            {
                "version", "mode", "server_time", "host", "rates", "projections", "monthly",
                "windows", "fresh", "conversations", "focus",
            },
        )

    def test_drift_is_reported_against_the_source_on_disk(self) -> None:
        from app import mod_install

        served = watchdog.backend_report(port=self.port)["widget_version"]
        honest = watchdog._widget_drift(served)
        self.assertFalse(honest["drift"], honest)
        self.assertEqual(honest["source"], mod_install.widget_version())
        lying = watchdog._widget_drift("0")
        self.assertTrue(lying["drift"], lying)

    def test_a_second_instance_cannot_share_the_port(self) -> None:
        with self.assertRaises(self.server.PortInUseError):
            self.server.start_server(host="127.0.0.1", port=self.port, service=self.service)

    def test_run_foreground_refuses_a_busy_port_instead_of_double_binding(self) -> None:
        source = Path(self.server.__file__).read_text(encoding="utf-8")
        self.assertIn("except PortInUseError as exc:", source)
        self.assertIn("raise SystemExit(2) from exc", source)

    def test_run_foreground_signs_the_log_it_leaves_behind(self) -> None:
        # Started by pythonw: a service that only prints would vanish without a trace,
        # and the panel's log tail is the one place its operator can look.
        source = Path(self.server.__file__).read_text(encoding="utf-8")
        body = source[source.index("def run_foreground"):]
        self.assertIn("服务启动", body)
        self.assertIn("服务退出", body)


if __name__ == "__main__":
    unittest.main()
