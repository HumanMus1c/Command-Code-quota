"""Tests for the mod carrier (spec M-1).

The two things worth pinning are the ones a hand-written fake would miss: that the
installed payload is byte-for-byte the widget the fixture serves, and that a directory
we do not own is never renamed, overwritten or deleted.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from app import mod_install


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class BuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ccq-mod-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.build = self.tmp / "build"

    def test_payload_is_the_widget_byte_for_byte(self) -> None:
        mod_install.build_mod(self.build)
        installed = (self.build / mod_install.PAYLOAD_NAME).read_bytes()
        self.assertEqual(installed, mod_install.WIDGET_SOURCE.read_bytes())

    def test_manifest_stamps_the_version_read_from_the_widget(self) -> None:
        built = mod_install.build_mod(self.build)
        manifest = json.loads((self.build / mod_install.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], mod_install.MOD_NAME)
        self.assertEqual(manifest["widget_version"], mod_install.widget_version())
        self.assertEqual(built["payload_sha256"], mod_install.digest(mod_install.WIDGET_SOURCE.read_bytes()))
        self.assertEqual(
            manifest["entry_sha256"],
            mod_install.digest((self.build / mod_install.ENTRY_NAME).read_bytes()),
        )

    def test_version_parser_rejects_a_source_without_a_version(self) -> None:
        with self.assertRaises(ValueError):
            mod_install.widget_version(write(self.tmp / "plain.js", "const ID = 'x';\n"))


class InstallTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ccq-mod-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.build = self.tmp / "build"
        self.target = mod_install.install_dir(self.home)

    def test_install_writes_exactly_our_three_files(self) -> None:
        result = mod_install.install(self.home, self.build)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["action"], "installed")
        self.assertEqual(
            sorted(entry.name for entry in self.target.iterdir()),
            sorted(mod_install.ARTIFACTS),
        )

    def test_install_refuses_a_foreign_directory_and_leaves_it_intact(self) -> None:
        foreign = write(self.target / "somebody-elses.ts", "// not ours\n")
        result = mod_install.install(self.home, self.build)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "foreign-dir")
        self.assertTrue(foreign.exists())
        self.assertFalse((self.target / mod_install.PAYLOAD_NAME).exists())

    def test_reinstall_updates_and_reports_the_previous_version(self) -> None:
        mod_install.install(self.home, self.build)
        again = mod_install.install(self.home, self.build)
        self.assertEqual(again["action"], "updated")
        self.assertEqual(again["previous_version"], again["widget_version"])

    def test_uninstall_removes_ours_and_keeps_the_users_own_mods(self) -> None:
        mod_install.install(self.home, self.build)
        sibling = write(mod_install.mods_root(self.home) / "review-guard.ts", "// user mod\n")
        result = mod_install.uninstall(self.home)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["reason"], "removed")
        self.assertFalse(self.target.exists())
        self.assertTrue(sibling.exists())
        self.assertTrue(mod_install.mods_root(self.home).exists())

    def test_uninstall_refuses_to_delete_a_directory_we_do_not_own(self) -> None:
        write(self.target / "payload.js", "// not ours\n")
        result = mod_install.uninstall(self.home)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "foreign-dir-kept")
        self.assertTrue(self.target.exists())

    def test_uninstall_is_quiet_when_nothing_was_installed(self) -> None:
        result = mod_install.uninstall(self.home)
        self.assertTrue(result["ok"])
        self.assertEqual(result["reason"], "not-installed")


class StatusTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ccq-mod-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = self.tmp / "home"
        self.source = write(self.tmp / "widget.js", mod_install.WIDGET_SOURCE.read_text(encoding="utf-8"))

    def test_reports_not_installed(self) -> None:
        report = mod_install.status(self.home, self.source)
        self.assertTrue(report["ok"])
        self.assertFalse(report["installed"])
        self.assertEqual(report["reason"], "not-installed")

    def test_flags_drift_between_installed_payload_and_current_source(self) -> None:
        mod_install.install(self.home, self.tmp / "build", self.source)
        clean = mod_install.status(self.home, self.source)
        self.assertTrue(clean["payload_matches_source"], clean)
        self.assertNotIn("reason", clean)

        write(self.source, self.source.read_text(encoding="utf-8") + "\n// edited after install\n")
        stale = mod_install.status(self.home, self.source)
        self.assertFalse(stale["payload_matches_source"])
        self.assertEqual(stale["reason"], "drift")

    def test_lists_other_mods_without_touching_them(self) -> None:
        write(mod_install.mods_root(self.home) / "cmd-mod-hi.ts", "// user mod\n")
        mod_install.install(self.home, self.tmp / "build", self.source)
        report = mod_install.status(self.home, self.source)
        self.assertEqual(report["others"], ["cmd-mod-hi.ts"])

    def test_a_foreign_directory_is_reported_not_adopted(self) -> None:
        write(mod_install.install_dir(self.home) / "index.ts", "// not ours\n")
        report = mod_install.status(self.home, self.source)
        self.assertFalse(report["ok"])
        self.assertEqual(report["reason"], "foreign-dir")


@unittest.skipIf(shutil.which("node") is None, "node is needed to syntax-check the mod source")
class ModSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="ccq-modsrc-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_mod_source_parses_as_a_module(self) -> None:
        # A syntax error here would only ever surface inside the user's running host,
        # as one info row in a chat - so it is checked before it ships.
        url = mod_install.MOD_SOURCE.resolve().as_uri()
        reply = subprocess.run(
            ["node", "--input-type=module", "-e", f"await import({json.dumps(url)});"],
            capture_output=True, text=True, errors="replace", timeout=120,
        )
        self.assertEqual(reply.returncode, 0, reply.stderr[-400:])

    def test_payload_still_parses_after_the_carrier_wrapper(self) -> None:
        # The mod evaluates `try{<payload>}catch{}`. A wrapper that breaks the syntax
        # would only ever be visible inside the user's running host, so the exact
        # shape is checked here against the real payload.
        source = mod_install.WIDGET_SOURCE.read_text(encoding="utf-8")
        wrapped = f"(()=>{{try{{{source}}}catch(error){{console.error(error)}}}})()"
        check = self.tmp / "wrapped.js"
        check.write_text(wrapped, encoding="utf-8")
        reply = subprocess.run(
            ["node", "--check", str(check)], capture_output=True, text=True, errors="replace", timeout=60,
        )
        self.assertEqual(reply.returncode, 0, reply.stderr[-400:])

    def test_carrier_polls_the_same_port_the_cli_defaults_to(self) -> None:
        # The port is written twice - once in Python, once in TypeScript - and a drift
        # shows up as "the board never gets service numbers" with no error anywhere.
        match = re.search(r"const SERVICE_PORT = (\d+);", mod_install.MOD_SOURCE.read_text(encoding="utf-8"))
        self.assertIsNotNone(match, "mod/index.ts no longer declares SERVICE_PORT")
        with mock.patch.object(sys, "argv", ["entry.py"]):
            import entry

            self.assertEqual(int(match.group(1)), entry.parse_args().port)


class ModLegTests(unittest.TestCase):
    """The host-loaded carrier and the rule that makes the DevTools leg stand down."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="ccq-modleg-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        environment = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(self.dir)})
        environment.start()
        self.addCleanup(environment.stop)
        from app import watchdog

        self.watchdog = watchdog
        self.lock = watchdog.runtime_dir() / watchdog.MOD_LOCK_NAME

    def write_mod_lock(self, **fields: object) -> None:
        # `at` is epoch milliseconds because that is what Date.now() writes in the
        # carrier; a seconds-based stamp here would hide a unit bug in both places.
        record = {"pid": 4242, "token": "host", "at": time.time() * 1000, "version": "19",
                  "push": True, "injected": True}
        record.update(fields)
        self.lock.write_text(json.dumps(record), encoding="utf-8")

    def test_freshness_is_measured_in_the_units_the_carrier_stamps(self) -> None:
        def fresh() -> bool:
            return self.watchdog.mod_report(alive=lambda pid: True)["fresh"]

        self.write_mod_lock()
        self.assertTrue(fresh())
        self.write_mod_lock(at=(time.time() - 3600) * 1000)
        self.assertFalse(fresh())
        self.write_mod_lock(at=(time.time() + 3600) * 1000)
        self.assertFalse(fresh(), "a stamp in the future is not the same thing as fresh")

    def test_absent_carrier_is_reported_without_probing_any_pid(self) -> None:
        probe = mock.Mock()
        report = self.watchdog.mod_report(alive=probe)
        self.assertFalse(report["present"])
        self.assertFalse(report["push"])
        probe.assert_not_called()

    def test_push_capable_carrier_makes_the_devtools_leg_stand_down(self) -> None:
        self.write_mod_lock()
        self.assertIsNone(self.watchdog.claim_inject_lock(alive=lambda pid: True))
        self.assertFalse(self.lock.with_name("inject.lock").exists())

    def test_carrier_without_push_keeps_the_devtools_leg_available(self) -> None:
        # A mounted board that cannot reach the service is a degraded board; standing
        # the other leg down for it would be a regression, not a switch.
        self.write_mod_lock(push=False)
        self.assertIsNotNone(self.watchdog.claim_inject_lock(alive=lambda pid: True))

    def test_stale_or_dead_carrier_releases_the_devtools_leg(self) -> None:
        self.write_mod_lock(at=(time.time() - 3600) * 1000)
        self.assertIsNotNone(self.watchdog.claim_inject_lock(alive=lambda pid: True))
        self.write_mod_lock(at=time.time() * 1000)
        self.assertIsNotNone(self.watchdog.claim_inject_lock(alive=lambda pid: False))

    def test_carrier_field_names_the_leg_actually_carrying_the_board(self) -> None:
        def probe_status() -> dict:
            with mock.patch.object(self.watchdog, "backend_report", return_value={"reachable": False}):
                return self.watchdog.status(
                    profile=self.dir / "profile", capture=lambda argv: "", alive=lambda pid: True
                )["carrier"]

        self.write_mod_lock()
        self.assertEqual(probe_status(), "mod")
        self.write_mod_lock(push=False)
        self.assertEqual(probe_status(), "none")
        (self.watchdog.runtime_dir() / self.watchdog.INJECT_LOCK_NAME).write_text(
            json.dumps({"pid": 4242, "token": "svc", "mode": "live"}), encoding="utf-8"
        )
        self.assertEqual(probe_status(), "cdp")

    def test_devtools_leg_notices_a_carrier_that_arrived_after_the_claim(self) -> None:
        # The lock is claimed at startup, when no service exists yet for the carrier to
        # reach, so the only way the two legs do not both drive one board is the loop
        # noticing the carrier later and standing down on its own.
        from app.inject import WidgetInjector

        self.write_mod_lock()
        builder = mock.Mock(side_effect=AssertionError("built a payload after yielding"))
        with mock.patch.object(self.watchdog, "pid_alive", return_value=True):
            injector = WidgetInjector(profile=self.dir / "profile", payload_builder=builder,
                                      yield_to_carrier=True)
            injector.serve(threading.Event(), interval=0.01)
        self.assertTrue(injector.yielded)
        builder.assert_not_called()

    def test_carrier_decision_follows_the_stamp(self) -> None:
        from app.inject import WidgetInjector

        def carrying() -> bool:
            return WidgetInjector(profile=self.dir / "profile", payload_builder=dict).carrier_is_carrying()

        with mock.patch.object(self.watchdog, "pid_alive", return_value=True):
            self.assertFalse(carrying())
            self.write_mod_lock(push=False)
            self.assertFalse(carrying())
            self.write_mod_lock()
            self.assertTrue(carrying())
            self.write_mod_lock(at=(time.time() - 3600) * 1000)
            self.assertFalse(carrying())


class PayloadContractTests(unittest.TestCase):
    """What the carrier fetches must be exactly what the DevTools leg pushes."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="ccq-payload-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        environment = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(self.dir)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_build_payload_carries_the_version_the_widget_drops_everything_else_on(self) -> None:
        from app import inject
        from app.server import QuotaService

        service = QuotaService(demo=True)
        try:
            payload = inject.build_payload(service)
        finally:
            service.stop()
        self.assertEqual(payload["version"], inject.WIDGET_VERSION)
        self.assertEqual(payload["mode"], "demo")
        self.assertEqual(
            set(payload),
            {"version", "mode", "server_time", "host", "rates", "projections", "monthly", "fresh"},
        )


if __name__ == "__main__":
    unittest.main()
