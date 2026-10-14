"""Tests for the mod carrier (spec M-1).

The two things worth pinning are the ones a hand-written fake would miss: that the
installed payload is byte-for-byte the widget the fixture serves, and that a directory
we do not own is never renamed, overwritten or deleted.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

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
    def test_mod_source_parses_as_a_module(self) -> None:
        # A syntax error here would only ever surface inside the user's running host,
        # as one info row in a chat - so it is checked before it ships.
        url = mod_install.MOD_SOURCE.resolve().as_uri()
        reply = subprocess.run(
            ["node", "--input-type=module", "-e", f"await import({json.dumps(url)});"],
            capture_output=True, text=True, errors="replace", timeout=120,
        )
        self.assertEqual(reply.returncode, 0, reply.stderr[-400:])


if __name__ == "__main__":
    unittest.main()
