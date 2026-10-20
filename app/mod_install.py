"""Build and install the Command Code mod that carries the readout (spec M-1).

The host loads mods itself from ``~/.commandcode/mods``, so a readout delivered by a
mod needs no debugging port at all. M-1 ships the carrier only: the payload is built,
stamped and installed, and nothing is injected until M-2.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

MOD_NAME = "ccq-gauge"
PAYLOAD_NAME = "payload.js"
ENTRY_NAME = "index.ts"
MANIFEST_NAME = "manifest.json"

REPO = Path(__file__).resolve().parents[1]


def _default_build_dir() -> Path:
    if getattr(sys, "frozen", False):
        # In the onefile exe this module lives under the temporary extraction directory,
        # which is deleted when the process exits. The staged payload must live beside
        # the history and logs instead, or an install would write artifacts into a
        # directory nobody can find afterwards.
        from .watchdog import runtime_dir

        return runtime_dir() / "build" / "mod"
    return REPO / "build" / "mod"


WIDGET_SOURCE = REPO / "app" / "web" / "widget.js"
MOD_SOURCE = REPO / "mod" / "index.ts"
BUILD_DIR = _default_build_dir()

ARTIFACTS = (ENTRY_NAME, PAYLOAD_NAME, MANIFEST_NAME)
VERSION_PATTERN = re.compile(r'const VERSION = "([^"]+)"')


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def widget_version(source: Path = WIDGET_SOURCE) -> str:
    """The version lives in the widget itself; reading it here keeps the stamp from
    drifting the way the hand-copied inject.WIDGET_VERSION constant already can."""
    match = VERSION_PATTERN.search(source.read_text(encoding="utf-8"))
    if not match:
        raise ValueError(f"{source} 里找不到 const VERSION")
    return match.group(1)


def mods_root(home: Path | None = None) -> Path:
    return Path(home or Path.home()) / ".commandcode" / "mods"


def install_dir(home: Path | None = None) -> Path:
    return mods_root(home) / MOD_NAME


def read_manifest(directory: Path) -> dict | None:
    try:
        loaded = json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return loaded if isinstance(loaded, dict) else None


def owned_by_us(directory: Path) -> bool:
    manifest = read_manifest(directory)
    return bool(manifest and manifest.get("name") == MOD_NAME and manifest.get("payload_sha256"))


def build_mod(
    build_dir: Path = BUILD_DIR,
    widget_source: Path = WIDGET_SOURCE,
    mod_source: Path = MOD_SOURCE,
) -> dict:
    """Copy the widget verbatim. One payload, two delivery paths (I-1): the bytes the
    fixture serves and the bytes the host will execute must not differ by a character,
    so there is no wrapper here to keep in sync."""
    payload = widget_source.read_bytes()
    # The entry is normalized to LF so "what is installed" can be compared byte-for-byte with
    # what git stores. Editing this file with a Windows text-mode writer otherwise leaves CRLF
    # in the copy, and a parity check that quietly never matches is worse than no check.
    entry = mod_source.read_bytes().replace(b"\r\n", b"\n")
    version = widget_version(widget_source)
    build_dir.mkdir(parents=True, exist_ok=True)
    (build_dir / PAYLOAD_NAME).write_bytes(payload)
    (build_dir / ENTRY_NAME).write_bytes(entry)
    manifest = {
        "name": MOD_NAME,
        "widget_version": version,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_sha256": digest(payload),
        "payload_sha256": digest((build_dir / PAYLOAD_NAME).read_bytes()),
        "entry_sha256": digest((build_dir / ENTRY_NAME).read_bytes()),
    }
    (build_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return {"ok": True, "dir": str(build_dir), **manifest}


def install(
    home: Path | None = None,
    build_dir: Path = BUILD_DIR,
    widget_source: Path = WIDGET_SOURCE,
    mod_source: Path = MOD_SOURCE,
) -> dict:
    built = build_mod(build_dir, widget_source, mod_source)
    target = install_dir(home)
    if target.exists() and not owned_by_us(target):
        # A directory of that name the user owns is theirs to keep; renaming or
        # deleting it would be the exact thing this project got burned for.
        return {"ok": False, "reason": "foreign-dir", "path": str(target)}

    previous = (read_manifest(target) or {}).get("widget_version") if target.exists() else None
    target.mkdir(parents=True, exist_ok=True)
    for name in ARTIFACTS:
        shutil.copyfile(build_dir / name, target / name)
    return {
        "ok": True,
        "action": "updated" if previous else "installed",
        "path": str(target),
        "previous_version": previous,
        "widget_version": built["widget_version"],
        "payload_sha256": built["payload_sha256"],
    }


def uninstall(home: Path | None = None) -> dict:
    target = install_dir(home)
    if not target.exists():
        return {"ok": True, "reason": "not-installed", "path": str(target)}
    if not owned_by_us(target):
        return {"ok": False, "reason": "foreign-dir-kept", "path": str(target)}
    shutil.rmtree(target)
    # The mods root is left alone on purpose: it holds the user's own mods.
    return {"ok": True, "reason": "removed", "path": str(target)}


def status(home: Path | None = None, widget_source: Path = WIDGET_SOURCE) -> dict:
    target = install_dir(home)
    manifest = read_manifest(target) if target.exists() else None
    report: dict = {
        "ok": True,
        "path": str(target),
        "installed": bool(manifest and manifest.get("name") == MOD_NAME),
    }
    root = mods_root(home)
    report["others"] = sorted(
        entry.name for entry in root.iterdir()
        if entry.name != MOD_NAME and not entry.name.startswith(".")
    ) if root.exists() else []

    if target.exists() and not report["installed"]:
        report["ok"] = False
        report["reason"] = "foreign-dir"
        return report
    if not report["installed"]:
        report["reason"] = "not-installed"
        return report

    report["widget_version"] = manifest.get("widget_version")
    try:
        current = digest(widget_source.read_bytes())
    except OSError as exc:
        report["source_readable"] = False
        report["reason"] = f"source-unreadable: {exc}"
        return report
    report["source_sha256"] = current
    report["payload_matches_source"] = current == manifest.get("payload_sha256")
    report["source_version"] = widget_version(widget_source)
    if not report["payload_matches_source"]:
        # The failure mode this stamp exists for: the board on screen is an older
        # build than the source in the repo, which reads as a rendering bug.
        report["reason"] = "drift"
    return report


class ModManager:
    """The three operations, bound to one set of paths.

    The service owns one of these so the console can install into a test home instead of
    the operator's ``~/.commandcode/mods`` - the same isolation the CLI gets from its
    ``home`` argument. The functions above stay the single implementation: this class only
    remembers which arguments to pass.
    """

    def __init__(
        self,
        home: Path | None = None,
        build_dir: Path = BUILD_DIR,
        widget_source: Path = WIDGET_SOURCE,
        mod_source: Path = MOD_SOURCE,
    ) -> None:
        self.home = home
        self.build_dir = Path(build_dir)
        self.widget_source = Path(widget_source)
        self.mod_source = Path(mod_source)

    def status(self) -> dict:
        return status(self.home, self.widget_source)

    def install(self) -> dict:
        return install(self.home, self.build_dir, self.widget_source, self.mod_source)

    def uninstall(self) -> dict:
        return uninstall(self.home)
