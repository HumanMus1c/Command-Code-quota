"""Tests for the native mod package (spec M-1).

The two things worth pinning are the ones a hand-written fake would miss: that the
installed entry and package are byte-for-byte the sources the fixture stages, and that
a directory we do not own is never renamed, overwritten or deleted.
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

    def test_entry_is_installed_with_the_line_endings_git_stores(self) -> None:
        # Editing mod/index.ts with a Windows text-mode writer leaves CRLF in the file, and the
        # copy installed next to it then never matches `git show HEAD:mod/index.ts` byte for
        # byte. A parity check that quietly always fails is worse than no parity check.
        source = self.tmp / "entry.ts"
        # Bytes, not the text-mode helper: on Windows write_text() would turn the \n in this
        # fixture into \r\n and the test would compare against a file it made itself.
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"const a = 1;\r\nconst b = 2;\r\n")
        mod_install.build_mod(self.build, mod_install.WIDGET_SOURCE, source)
        built = (self.build / mod_install.ENTRY_NAME).read_bytes()
        self.assertEqual(built, b"const a = 1;\nconst b = 2;\n")

    def test_build_writes_exactly_the_native_artifacts(self) -> None:
        mod_install.build_mod(self.build)
        self.assertEqual(
            sorted(entry.name for entry in self.build.iterdir()),
            sorted(mod_install.ARTIFACTS),
        )
        self.assertFalse((self.build / mod_install.PAYLOAD_NAME).exists())
        self.assertEqual(
            (self.build / mod_install.PACKAGE_NAME).read_bytes(),
            mod_install.normalize(mod_install.PACKAGE_SOURCE.read_bytes()),
        )

    def test_manifest_stamps_both_versions(self) -> None:
        built = mod_install.build_mod(self.build)
        manifest = json.loads((self.build / mod_install.MANIFEST_NAME).read_text(encoding="utf-8"))
        self.assertEqual(manifest["name"], mod_install.MOD_NAME)
        self.assertEqual(manifest["version"], mod_install.mod_version())
        self.assertEqual(manifest["widget_version"], mod_install.widget_version())
        self.assertTrue(manifest["native"])
        self.assertEqual(manifest["entry_sha256"], built["entry_sha256"])
        self.assertEqual(
            manifest["entry_sha256"],
            mod_install.digest((self.build / mod_install.ENTRY_NAME).read_bytes()),
        )

    def test_a_package_that_does_not_declare_the_entry_is_rejected(self) -> None:
        package = write(
            self.tmp / "package.json",
            json.dumps({"version": "0.2.0", "commandcode": {"mods": ["./other.ts"]}}),
        )
        with self.assertRaises(ValueError):
            mod_install.build_mod(
                self.build, mod_install.WIDGET_SOURCE, mod_install.MOD_SOURCE, package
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
        self.assertEqual(again["previous_version"], again["version"])

    def test_upgrade_removes_the_payload_the_electron_leg_installed(self) -> None:
        self.target.mkdir(parents=True)
        legacy = {
            "name": mod_install.MOD_NAME,
            "widget_version": "20",
            "payload_sha256": "0" * 64,
            "entry_sha256": "0" * 64,
        }
        write(self.target / mod_install.MANIFEST_NAME, json.dumps(legacy))
        write(self.target / mod_install.PAYLOAD_NAME, "// old payload\n")
        result = mod_install.install(self.home, self.build)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["action"], "updated")
        self.assertFalse((self.target / mod_install.PAYLOAD_NAME).exists())
        self.assertTrue((self.target / mod_install.PACKAGE_NAME).exists())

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
        self.build = self.tmp / "build"
        self.widget = write(self.tmp / "widget.js", mod_install.WIDGET_SOURCE.read_text(encoding="utf-8"))
        self.entry = write(self.tmp / "index.ts", mod_install.MOD_SOURCE.read_text(encoding="utf-8"))
        self.package = write(self.tmp / "package.json", mod_install.PACKAGE_SOURCE.read_text(encoding="utf-8"))

    def status(self) -> dict:
        return mod_install.status(self.home, self.widget, self.entry, self.package)

    def install(self) -> dict:
        return mod_install.install(self.home, self.build, self.widget, self.entry, self.package)

    def test_reports_not_installed(self) -> None:
        report = self.status()
        self.assertTrue(report["ok"])
        self.assertFalse(report["installed"])
        self.assertEqual(report["reason"], "not-installed")

    def test_a_clean_install_matches_both_sources(self) -> None:
        self.install()
        clean = self.status()
        self.assertTrue(clean["native"], clean)
        self.assertEqual(clean["mod_version"], mod_install.mod_version(self.package))
        self.assertTrue(clean["entry_matches_source"], clean)
        self.assertTrue(clean["package_matches_source"], clean)
        self.assertTrue(clean["payload_matches_source"])
        self.assertNotIn("reason", clean)

    def test_flags_drift_between_the_installed_entry_and_current_source(self) -> None:
        self.install()
        write(self.entry, self.entry.read_text(encoding="utf-8") + "\n// edited after install\n")
        stale = self.status()
        self.assertFalse(stale["entry_matches_source"])
        self.assertTrue(stale["package_matches_source"])
        self.assertFalse(stale["payload_matches_source"])
        self.assertEqual(stale["reason"], "drift")

    def test_flags_drift_between_the_installed_package_and_current_source(self) -> None:
        self.install()
        write(self.package, self.package.read_text(encoding="utf-8").replace('"0.2.0"', '"0.3.0"'))
        stale = self.status()
        self.assertTrue(stale["entry_matches_source"])
        self.assertFalse(stale["package_matches_source"])
        self.assertEqual(stale["reason"], "drift")

    def test_lists_other_mods_without_touching_them(self) -> None:
        write(mod_install.mods_root(self.home) / "cmd-mod-hi.ts", "// user mod\n")
        self.install()
        report = self.status()
        self.assertEqual(report["others"], ["cmd-mod-hi.ts"])

    def test_a_foreign_directory_is_reported_not_adopted(self) -> None:
        write(mod_install.install_dir(self.home) / "index.ts", "// not ours\n")
        report = self.status()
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

    def test_only_a_pushing_live_stamp_counts_as_carrying(self) -> None:
        # A mounted board that cannot reach the service is a degraded board, and a
        # stale or dead stamp is a corpse left by a killed host. None of them may be
        # read as "someone is carrying", because --status is how the operator finds
        # out why the meters are empty.
        def probe_status() -> str:
            with mock.patch.object(self.watchdog, "backend_report", return_value={"reachable": False}):
                return self.watchdog.status(
                    capture=lambda argv: "", alive=lambda pid: True
                )["carrier"]

        self.write_mod_lock()
        self.assertEqual(probe_status(), "mod")
        self.write_mod_lock(push=False)
        self.assertEqual(probe_status(), "none")
        self.write_mod_lock(at=(time.time() - 3600) * 1000)
        self.assertEqual(probe_status(), "none")

    def test_a_stamp_whose_owner_died_is_not_carrying(self) -> None:
        self.write_mod_lock()
        with mock.patch.object(self.watchdog, "backend_report", return_value={"reachable": False}):
            report = self.watchdog.status(capture=lambda argv: "", alive=lambda pid: False)
        self.assertEqual(report["carrier"], "none", report)
        self.assertFalse(report["mod"]["alive"])


class PayloadContractTests(unittest.TestCase):
    """What the carrier fetches must be exactly what the service stamps."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="ccq-payload-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        environment = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(self.dir)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_build_payload_carries_the_version_the_widget_drops_everything_else_on(self) -> None:
        from app import mod_install
        from app.server import QuotaService, build_payload

        service = QuotaService(demo=True)
        try:
            payload = build_payload(service)
        finally:
            service.stop()
        self.assertEqual(payload["version"], mod_install.widget_version())
        self.assertEqual(payload["mode"], "demo")
        self.assertEqual(
            set(payload),
            {
                "version", "mode", "server_time", "host", "rates", "projections", "monthly",
                "windows", "fresh", "conversations", "focus",
            },
        )
        # A payload the readout can only paint wholesale is a payload whose every field is
        # re-checked on every push. The transcript totals travel as a map of numbers.
        self.assertIsInstance(payload["conversations"], dict)


if __name__ == "__main__":
    unittest.main()
