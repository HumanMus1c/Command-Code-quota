"""Undo the one shortcut patch this project used to make, and nothing else.

Earlier versions added ``--remote-debugging-port`` to the user's own Command Code Start
Menu shortcut so the readout could attach over DevTools. That leg was removed on
2026-10-16: the board is carried by the mod the host loads, so a debugging port is no
longer something we want open, and nothing here offers to add one.

What must survive is the way back. Both the original ``Arguments`` string and a byte
copy of each ``.lnk`` live in the runtime directory, and an uninstaller that cannot
restore them would leave the user's own launcher permanently opening a loopback port -
the exact state that once read as "the target program is still opening ports". Delete
this module only when no install can still hold those backups.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Callable

BACKUP_NAME = "launch-shortcut.json"

READ_SCRIPT = """$ErrorActionPreference = 'Stop'
try {{
  $shell = New-Object -ComObject WScript.Shell
  $link = $shell.CreateShortcut('{path}')
  'TARGET=' + $link.TargetPath
  'ARGS=' + $link.Arguments
  'WORKDIR=' + $link.WorkingDirectory
}} catch {{
  'ERR=' + $_.Exception.Message
}}
"""

WRITE_SCRIPT = """$ErrorActionPreference = 'Stop'
try {{
  $shell = New-Object -ComObject WScript.Shell
  $link = $shell.CreateShortcut('{path}')
  $link.Arguments = '{args}'
  $link.Save()
  'WROTE=' + $link.Arguments
}} catch {{
  'ERR=' + $_.Exception.Message
}}
"""


def scope_of(path: Path) -> str:
    return "user" if str(path).lower().startswith("c:\\users") else "machine"


def quote(value: str) -> str:
    """PowerShell single-quoted literal: the only escape inside is a doubled quote."""
    return value.replace("'", "''")


def _run(script: str, capture: Callable[[list[str]], str] | None) -> dict[str, str]:
    from .watchdog import hidden_flags

    argv = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script]
    raw = capture(argv) if capture else subprocess.run(
        argv, capture_output=True, text=True, errors="replace", timeout=30, **hidden_flags()
    ).stdout
    fields: dict[str, str] = {}
    for line in (raw or "").splitlines():
        if "=" in line:
            key, _, value = line.partition("=")
            fields[key.strip()] = value.strip()
    return fields


def read(shortcut: Path, capture: Callable[[list[str]], str] | None = None) -> dict[str, Any]:
    if not shortcut.exists():
        return {"state": "absent", "target": "", "arguments": ""}
    fields = _run(READ_SCRIPT.format(path=quote(str(shortcut))), capture)
    if fields.get("ERR"):
        return {"state": "error", "target": "", "arguments": "", "error": fields["ERR"]}
    return {"state": "ok", "target": fields.get("TARGET", ""), "arguments": fields.get("ARGS", "")}


def backup_path() -> Path:
    from .watchdog import runtime_dir

    return runtime_dir() / BACKUP_NAME


def lnk_backup_name(shortcut: Path) -> str:
    return f"launch-shortcut-{scope_of(shortcut)}.lnk.bak"


def _load_entries(record: Path) -> dict[str, Any]:
    if not record.exists():
        return {}
    try:
        payload = json.loads(record.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    entries = payload.get("entries") if isinstance(payload, dict) else None
    if isinstance(entries, dict):
        return {str(key): dict(value) for key, value in entries.items()}
    # First release stored a single shortcut at the top level.
    if isinstance(payload, dict) and "shortcut" in payload:
        return {str(payload["shortcut"]): {"arguments": payload.get("arguments", ""),
                                           "target": payload.get("target", "")}}
    return {}


def _save_entries(record: Path, entries: dict[str, Any]) -> None:
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(
        json.dumps({"entries": entries}, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8"
    )


def restore(*, capture: Callable[[list[str]], str] | None = None) -> dict[str, Any]:
    """Put back exactly the arguments we found before the first patch."""
    record = backup_path()
    entries = _load_entries(record)
    if not entries:
        return {"ok": True, "state": "nothing-to-restore"}
    results: list[dict[str, Any]] = []
    for raw_path, stored in list(entries.items()):
        shortcut = Path(raw_path)
        original = str(stored.get("arguments") or "")
        if not shortcut.exists():
            results.append({"shortcut": raw_path, "ok": True, "state": "gone"})
            del entries[raw_path]
            continue
        written = _run(WRITE_SCRIPT.format(path=quote(raw_path), args=quote(original)), capture)
        after = read(shortcut, capture=capture)
        exact = not written.get("ERR") and after.get("arguments", "") == original
        if exact:
            del entries[raw_path]
            (record.parent / lnk_backup_name(shortcut)).unlink(missing_ok=True)
        results.append({"shortcut": raw_path, "ok": exact,
                        "state": "restored" if exact else "differs",
                        "expected": original, "actual": after.get("arguments", "")})
    if entries:
        _save_entries(record, entries)
    else:
        record.unlink(missing_ok=True)
    return {"ok": all(item["ok"] for item in results), "state": "restored", "results": results}
