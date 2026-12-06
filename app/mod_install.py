"""Build and install the Command Code mod that carries the readout (spec M-1).

Command Code 0.2.0 loads mods itself from ``~/.commandcode/mods`` and renders them
through the native UI surface, so the installed artifact is now a real mod package:
``index.ts`` plus the ``package.json`` that declares it. ``payload.js`` belonged to the
Electron/CDP leg and is only recognized here so an upgrade can clean it up.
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
ENTRY_NAME = "index.ts"
PACKAGE_NAME = "package.json"
MANIFEST_NAME = "manifest.json"
# Legacy only: old installs shipped this file and their manifest identifies the
# directory with payload_sha256. It is never written again.
PAYLOAD_NAME = "payload.js"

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
PACKAGE_SOURCE = REPO / "mod" / "package.json"
BUILD_DIR = _default_build_dir()

ARTIFACTS = (ENTRY_NAME, PACKAGE_NAME, MANIFEST_NAME)
VERSION_PATTERN = re.compile(r'const VERSION = "([^"]+)"')


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def normalize(data: bytes) -> bytes:
    """Compare and install what git stores, not what a Windows editor wrote."""
    return data.replace(b"\r\n", b"\n")


def widget_version(source: Path = WIDGET_SOURCE) -> str:
    """The browser preview's version; the service stamps it into /api/state."""
    match = VERSION_PATTERN.search(source.read_text(encoding="utf-8"))
    if not match:
        raise ValueError(f"{source} 里找不到 const VERSION")
    return match.group(1)


def read_package(source: Path = PACKAGE_SOURCE) -> dict:
    try:
        loaded = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"读不到 {source}：{exc}") from exc
    if not isinstance(loaded, dict):
        raise ValueError(f"{source} 不是 JSON 对象")
    return loaded


def declared_entries(source: Path = PACKAGE_SOURCE) -> list[str]:
    block = read_package(source).get("commandcode")
    mods = block.get("mods") if isinstance(block, dict) else None
    return [str(item) for item in mods] if isinstance(mods, list) else []


def mod_version(source: Path = PACKAGE_SOURCE) -> str:
    version = str(read_package(source).get("version") or "").strip()
    if not version:
        raise ValueError(f"{source} 没有 version")
    return version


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
    return bool(
        manifest
        and manifest.get("name") == MOD_NAME
        # New installs are identified by the entry; legacy installs only ever had the
        # payload stamp. Either one is ours, and nothing else is.
        and (manifest.get("entry_sha256") or manifest.get("payload_sha256"))
    )


def build_mod(
    build_dir: Path = BUILD_DIR,
    widget_source: Path = WIDGET_SOURCE,
    mod_source: Path = MOD_SOURCE,
    package_source: Path = PACKAGE_SOURCE,
) -> dict:
    """Stage the three files the host and the installer both read.

    The entry and the package are normalized to LF so "what is installed" can be
    compared byte-for-byte with what git stores; a Windows text-mode writer otherwise
    leaves CRLF in the copy and a parity check that quietly never matches is worse than
    no check at all.
    """
    entry = normalize(mod_source.read_bytes())
    package = normalize(package_source.read_bytes())
    if f"./{ENTRY_NAME}" not in declared_entries(package_source):
        raise ValueError(f"{package_source} 的 commandcode.mods 没有声明 ./{ENTRY_NAME}")
    version = mod_version(package_source)
    preview = widget_version(widget_source)
    build_dir.mkdir(parents=True, exist_ok=True)
    (build_dir / ENTRY_NAME).write_bytes(entry)
    (build_dir / PACKAGE_NAME).write_bytes(package)
    # An old staging dir can still hold the Electron leg's artifact; leaving it there
    # would make the next "exactly these three files" check depend on history.
    (build_dir / PAYLOAD_NAME).unlink(missing_ok=True)
    manifest = {
        "name": MOD_NAME,
        "version": version,
        "native": True,
        "widget_version": preview,
        "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "entry_sha256": digest(entry),
        "package_sha256": digest(package),
    }
    (build_dir / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return {
        "ok": True,
        "dir": str(build_dir),
        "version": version,
        "mod_version": version,
        "widget_version": preview,
        "native": True,
        "entry_sha256": manifest["entry_sha256"],
        "package_sha256": manifest["package_sha256"],
    }


def install(
    home: Path | None = None,
    build_dir: Path = BUILD_DIR,
    widget_source: Path = WIDGET_SOURCE,
    mod_source: Path = MOD_SOURCE,
    package_source: Path = PACKAGE_SOURCE,
) -> dict:
    built = build_mod(build_dir, widget_source, mod_source, package_source)
    target = install_dir(home)
    if target.exists() and not owned_by_us(target):
        # A directory of that name the user owns is theirs to keep; renaming or
        # deleting it would be the exact thing this project got burned for.
        return {"ok": False, "reason": "foreign-dir", "path": str(target)}

    previous = read_manifest(target) or {} if target.exists() else {}
    previous_version = str(previous.get("version") or previous.get("widget_version") or "") or None
    target.mkdir(parents=True, exist_ok=True)
    for name in ARTIFACTS:
        shutil.copyfile(build_dir / name, target / name)
    # The old leg's artifact is deliberately removed on upgrade: leaving it behind
    # would ship a copy of widget.js the native mod never reads.
    (target / PAYLOAD_NAME).unlink(missing_ok=True)
    return {
        "ok": True,
        "action": "updated" if previous else "installed",
        "path": str(target),
        "previous_version": previous_version,
        "version": built["version"],
        "mod_version": built["version"],
        "widget_version": built["widget_version"],
        "native": True,
        "entry_sha256": built["entry_sha256"],
        "package_sha256": built["package_sha256"],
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


def status(
    home: Path | None = None,
    widget_source: Path = WIDGET_SOURCE,
    mod_source: Path = MOD_SOURCE,
    package_source: Path = PACKAGE_SOURCE,
) -> dict:
    target = install_dir(home)
    manifest = read_manifest(target) if target.exists() else None
    report: dict = {
        "ok": True,
        "path": str(target),
        "installed": bool(manifest and manifest.get("name") == MOD_NAME),
        "native": bool(manifest and manifest.get("native")),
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

    report["version"] = str(manifest.get("version") or "")
    report["mod_version"] = report["version"]
    report["widget_version"] = manifest.get("widget_version")
    # A manifest with a payload stamp and no native marker is the 0.1.x leg; it still
    # runs, but it is not the surface this repository now ships.
    report["legacy"] = not report["native"]

    try:
        report["source_version"] = widget_version(widget_source)
        report["source_mod_version"] = mod_version(package_source)
    except (OSError, ValueError) as exc:
        report["source_readable"] = False
        report["reason"] = f"source-unreadable: {exc}"
        return report

    try:
        entry = normalize(mod_source.read_bytes())
        package = normalize(package_source.read_bytes())
    except OSError as exc:
        report["source_readable"] = False
        report["reason"] = f"source-unreadable: {exc}"
        return report

    report["entry_matches_source"] = digest(entry) == manifest.get("entry_sha256")
    report["package_matches_source"] = digest(package) == manifest.get("package_sha256")
    # Kept as the aggregate the console already reads; the two halves are reported
    # separately so a drifted package is not mistaken for a drifted entry.
    report["payload_matches_source"] = bool(
        report["entry_matches_source"] and report["package_matches_source"]
    )
    if not report["payload_matches_source"]:
        # The failure mode this stamp exists for: the host on screen is an older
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
        package_source: Path = PACKAGE_SOURCE,
    ) -> None:
        self.home = home
        self.build_dir = Path(build_dir)
        self.widget_source = Path(widget_source)
        self.mod_source = Path(mod_source)
        self.package_source = Path(package_source)

    def status(self) -> dict:
        return status(self.home, self.widget_source, self.mod_source, self.package_source)

    def install(self) -> dict:
        return install(
            self.home,
            self.build_dir,
            self.widget_source,
            self.mod_source,
            self.package_source,
        )

    def uninstall(self) -> dict:
        return uninstall(self.home)