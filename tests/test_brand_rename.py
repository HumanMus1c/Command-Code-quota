"""The GOAT Gauge → Command Code Quota rename (2026-10-14) must not lose user state.

Two directions are guarded: the retired names may only survive where they are doing
real work (alias reads, adoption of stored values, sweeping residue an old build
created, uninstall clearing a value the old installer wrote), and the alias window
itself has to behave.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.store import (
    DATA_DIRNAME,
    LEGACY_DATA_DIRNAME,
    data_dir,
    migrate_legacy_data_dir,
    setting,
)

RETIRED = ("__goat", "GOATGAUGE_", "goat-gauge-", "goat-widget-harness", "goat-height-trace", "GOATGauge")

# file -> retired tokens that legitimately still appear there
ALLOWED: dict[str, tuple[str, ...]] = {
    "app/store.py": ("GOATGAUGE_", "GOATGauge"),          # env alias + legacy dir name
    "app/web/widget.js": ("goat-gauge-",),                 # adopts the stored layout/period
    "app/web/app.js": ("goat-gauge-",),                    # adopts the stored theme
    "tools/check_widget.py": ("goat-widget-harness", "goat-height-trace", "goat-"),
    "uninstall.ps1": ("GOATGaugeWatchdog",),               # anchor for the legacy Run value
    "install.ps1": ("GOATGaugeWatchdog",),                  # reports the leftover under its real name
    "start-readout.ps1": ("GOATGAUGE_",),                   # the log dir must honour the alias too
}
CODE_ROOTS = ("app", "tools")
CODE_FILES = ("entry.py", "install.ps1", "uninstall.ps1", "start-readout.ps1", "quota-launch.cmd")


class RetiredNameSweepTests(unittest.TestCase):
    def _sources(self) -> list[Path]:
        repo = Path(__file__).resolve().parent.parent
        files = [repo / name for name in CODE_FILES]
        for root in CODE_ROOTS:
            files += [p for p in (repo / root).rglob("*")
                      if p.is_file() and p.suffix in {".py", ".js", ".html", ".ps1", ".css"}
                      and "__pycache__" not in p.parts]
        return [f for f in files if f.exists()]

    def test_retired_names_only_remain_where_they_do_work(self) -> None:
        repo = Path(__file__).resolve().parent.parent
        offenders: list[str] = []
        for path in self._sources():
            # relative_to() yields backslashes on Windows; the allowlist is written POSIX.
            allowed = ALLOWED.get(path.relative_to(repo).as_posix(), ())
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            for line_number, line in enumerate(text.splitlines(), 1):
                for token in RETIRED:
                    if token in line and not any(a in line for a in allowed):
                        offenders.append(f"{path.name}:{line_number}: {line.strip()[:90]}")
        self.assertEqual(offenders, [], "\n".join(offenders))

    def test_widget_code_uses_the_new_globals(self) -> None:
        repo = Path(__file__).resolve().parent.parent
        source = (repo / "app" / "web" / "widget.js").read_text(encoding="utf-8")
        for name in ("__ccqUpdate", "__ccqProbe", "__ccqDispose", "__ccqWidgetVersion"):
            self.assertIn(name, source)
        self.assertIn('"command-code-quota-widget"', source)


class EnvAliasTests(unittest.TestCase):
    def test_new_name_wins_when_both_are_set(self) -> None:
        with mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": "D:\\new",
                                          "GOATGAUGE_DATA": "D:\\old"}):
            self.assertEqual(setting("COMMANDCODE_QUOTA_DATA"), "D:\\new")

    def test_retired_name_still_honoured_for_one_cycle(self) -> None:
        # Someone who set GOATGAUGE_DATA must not silently land on the default dir
        # and conclude their history and credentials are gone.
        with mock.patch.dict(os.environ, {"GOATGAUGE_DATA": "D:\\old"}, clear=False):
            os.environ.pop("COMMANDCODE_QUOTA_DATA", None)
            self.assertEqual(setting("COMMANDCODE_QUOTA_DATA"), "D:\\old")
            self.assertEqual(data_dir(), Path("D:\\old"))

    def test_unrelated_setting_keeps_the_default(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertEqual(setting("COMMANDCODE_QUOTA_NOTHING", "fallback"), "fallback")


class MigrateLegacyDirTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        # An explicit override must switch the move off, wherever the base comes from.
        patcher = mock.patch.dict(os.environ, {}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("COMMANDCODE_QUOTA_DATA", None)
        os.environ.pop("GOATGAUGE_DATA", None)

    def test_moves_the_old_directory_once(self) -> None:
        legacy = self.base / LEGACY_DATA_DIRNAME
        legacy.mkdir()
        (legacy / "gauge.db").write_text("history", encoding="utf-8")
        action, detail = migrate_legacy_data_dir(self.base)
        self.assertEqual(action, "moved")
        self.assertTrue((Path(detail) / "gauge.db").exists())
        self.assertFalse(legacy.exists())

    def test_refuses_when_both_exist(self) -> None:
        (self.base / LEGACY_DATA_DIRNAME).mkdir()
        current = self.base / DATA_DIRNAME
        current.mkdir()
        (current / "gauge.db").write_text("live", encoding="utf-8")
        action, _ = migrate_legacy_data_dir(self.base)
        self.assertEqual(action, "conflict")
        # Two directories means a merge decision belongs to the user, not to us.
        self.assertEqual((current / "gauge.db").read_text(encoding="utf-8"), "live")

    def test_nothing_to_move_is_silent(self) -> None:
        self.assertEqual(migrate_legacy_data_dir(self.base)[0], "none")

    def test_explicit_env_override_skips_the_move(self) -> None:
        (self.base / LEGACY_DATA_DIRNAME).mkdir()
        os.environ["COMMANDCODE_QUOTA_DATA"] = str(self.base / "elsewhere")
        try:
            self.assertEqual(migrate_legacy_data_dir()[0], "skipped")
            self.assertTrue((self.base / LEGACY_DATA_DIRNAME).exists())
        finally:
            os.environ.pop("COMMANDCODE_QUOTA_DATA", None)


class ScriptedEditDamageTests(unittest.TestCase):
    """A bulk rename once wrote NUL placeholders straight into the files.

    It also rewrote GOATGaugeWatchdog - the value name uninstall.ps1 looks for -
    into a name that never existed, so the legacy Run key would have silently stayed.
    Both are invisible to a parser and to a diff that renders the file as binary.
    """

    TEXT_SUFFIXES = {".py", ".ps1", ".md", ".cmd", ".bat", ".js", ".html", ".css"}
    SKIP_DIRS = {".venv", ".git", "__pycache__", ".demo", "node_modules"}

    def _text_files(self):
        repo = Path(__file__).resolve().parent.parent
        for path in repo.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in self.TEXT_SUFFIXES:
                continue
            if self.SKIP_DIRS & set(path.parts):
                continue
            yield path

    def _text(self, relative: str) -> str:
        path = Path(__file__).resolve().parent.parent / relative
        return path.read_text(encoding="utf-8-sig")

    def test_no_text_file_contains_placeholder_bytes(self) -> None:
        repo = Path(__file__).resolve().parent.parent
        offenders = [str(p.relative_to(repo)) for p in self._text_files()
                     if b"\x00" in p.read_bytes()]
        self.assertEqual(offenders, [])

    def test_the_legacy_run_key_anchor_survived_the_rename(self) -> None:
        for name in ("install.ps1", "uninstall.ps1"):
            text = self._text(name)
            self.assertIn("$RunValue = 'GOATGaugeWatchdog'", text, name)
            self.assertNotIn("CommandCodeQuotaWatchdog", text, name)


if __name__ == "__main__":
    unittest.main()
