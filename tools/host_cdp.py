"""The DevTools client the freeze rigs still drive the host with.

The product no longer owns a debugging-port leg: the readout is carried by the mod the
host loads itself, so nothing in ``app/`` attaches Chrome DevTools Protocol to Command
Code any more. These rigs are the exception, and they only work while the host is
started with ``--remote-debugging-port`` by hand — which is exactly how §6 of
``docs/CHAT-SWITCH-FREEZE.zh.md`` was measured. This copy lives here so deleting the
product leg cannot retire the evidence with it.

Same loopback rules as before: no Origin on the handshake (which is why the host never
needs --remote-allow-origins), and a target listing can never point off-loopback.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.store import setting  # noqa: E402

HOST_PROCESS = "Command Code"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})
MAX_PORT_FILE_BYTES = 1024
MAX_TARGETS_BYTES = 1_000_000
DISCOVERY_TIMEOUT = 2.0
CALL_TIMEOUT = 5.0


class InjectError(RuntimeError):
    pass


def commandcode_profile_dir() -> Path:
    configured = setting("COMMANDCODE_QUOTA_CC_PROFILE")
    if configured:
        return Path(configured).expanduser().resolve()
    if os.name == "nt":
        root = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(root) / "Command Code"
    return Path.home() / ".config" / "Command Code"


def find_host_exe() -> str | None:
    """Prefer an override, then the uninstall registry, then the usual install folders."""
    override = setting("COMMANDCODE_QUOTA_HOST_EXE")
    if override and os.path.isfile(override):
        return override
    try:
        import winreg

        for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
            with winreg.OpenKey(hive, r"Software\Microsoft\Windows\CurrentVersion\Uninstall") as root:
                for index in range(winreg.QueryInfoKey(root)[0]):
                    try:
                        with winreg.OpenKey(root, winreg.EnumKey(root, index)) as item:
                            values = winreg.QueryInfoKey(item)[1]
                            found = {
                                winreg.EnumValue(item, slot)[0]: winreg.EnumValue(item, slot)[1]
                                for slot in range(values)
                            }
                    except OSError:
                        continue
                    if str(found.get("DisplayName", "")).strip() != HOST_PROCESS:
                        continue
                    location = str(found.get("InstallLocation", "")).strip('"').strip()
                    if location:
                        candidate = os.path.join(location, f"{HOST_PROCESS}.exe")
                        if os.path.isfile(candidate):
                            return candidate
                    uninstall = str(found.get("UninstallString", ""))
                    marker = uninstall.lower().rfind("uninstall")
                    if marker > 0:
                        candidate = os.path.join(uninstall[:marker].strip('"'), f"{HOST_PROCESS}.exe")
                        if os.path.isfile(candidate):
                            return candidate
    except OSError:
        pass
    for candidate in (
        rf"D:\Program Files\{HOST_PROCESS}\{HOST_PROCESS}.exe",
        rf"C:\Program Files\{HOST_PROCESS}\{HOST_PROCESS}.exe",
        os.path.expandvars(rf"%LOCALAPPDATA%\Programs\{HOST_PROCESS}\{HOST_PROCESS}.exe"),
    ):
        if os.path.isfile(candidate):
            return candidate
    return None


@dataclass
class CdpTarget:
    page_id: str
    ws_url: str
    url: str
    origin: str
    title: str


def origin_of(url: str) -> str:
    """Rebuild the origin a page would report, or '' for an opaque one.

    Chrome reports ``location.origin === "null"`` for file:// documents, so a
    file page can only be matched by protocol.
    """
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme in ("http", "https"):
        host = parsed.hostname or ""
        if not host:
            return ""
        suffix = f":{parsed.port}" if parsed.port not in (None, 80, 443) else ""
        return f"{parsed.scheme}://{host}{suffix}"
    return ""


def _loopback_opener() -> urllib.request.OpenerDirector:
    """Never route the loopback DevTools endpoint through a proxy."""
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def devtools_port(profile: Path) -> int | None:
    path = profile / "DevToolsActivePort"
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:MAX_PORT_FILE_BYTES]
    except OSError:
        return None
    line = head.splitlines()[0].strip() if head.strip() else ""
    if not line.isdigit():
        return None
    port = int(line)
    return port if 1 <= port <= 65535 else None


def discover_targets(port: int) -> list[CdpTarget]:
    request = urllib.request.Request(f"http://127.0.0.1:{port}/json/list")
    try:
        with _loopback_opener().open(request, timeout=DISCOVERY_TIMEOUT) as response:
            raw = response.read(MAX_TARGETS_BYTES + 1)
    except (urllib.error.URLError, OSError) as exc:
        raise InjectError(f"DevTools 发现失败: {exc}") from exc
    if len(raw) > MAX_TARGETS_BYTES:
        raise InjectError("DevTools 目标列表过大，已放弃")
    try:
        rows = json.loads(raw.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise InjectError("DevTools 返回了非 JSON 内容") from exc
    targets: list[CdpTarget] = []
    for row in rows if isinstance(rows, list) else []:
        if row.get("type") != "page":
            continue
        ws_url = str(row.get("webSocketDebuggerUrl") or "")
        parsed = urllib.parse.urlparse(ws_url)
        # A stale or hostile listing must never point us off-loopback.
        if parsed.scheme != "ws" or parsed.hostname not in LOOPBACK_HOSTS:
            continue
        if parsed.port != port:
            continue
        url = str(row.get("url") or "")
        scheme = urllib.parse.urlsplit(url).scheme
        if scheme not in ("http", "https", "file"):
            continue
        targets.append(
            CdpTarget(
                page_id=str(row.get("id") or ""),
                ws_url=ws_url,
                url=url,
                origin=origin_of(url),
                title=str(row.get("title") or ""),
            )
        )
    return targets


class CdpConnection:
    """Synchronous JSON-RPC over the page WebSocket, matching ids to replies."""

    def __init__(self, ws_url: str, timeout: float = CALL_TIMEOUT) -> None:
        try:
            import websocket  # type: ignore
        except ImportError as exc:  # pragma: no cover - dependency guard
            raise InjectError("缺少 websocket-client 依赖") from exc
        # Chromium rejects a DevTools handshake that carries a disallowed Origin,
        # and websocket-client adds one by default. Sending no Origin at all keeps
        # the port closed to web pages without widening it with
        # --remote-allow-origins, which any local process could then abuse.
        self._socket = websocket.create_connection(ws_url, timeout=timeout, suppress_origin=True)
        self._next_id = 1
        self._timeout = timeout

    def close(self) -> None:
        try:
            self._socket.close()
        except Exception:  # noqa: BLE001
            pass

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        message_id = self._next_id
        self._next_id += 1
        payload: dict[str, Any] = {"id": message_id, "method": method}
        if params:
            payload["params"] = params
        self._socket.send(json.dumps(payload))
        deadline = time.time() + self._timeout
        while time.time() < deadline:
            try:
                reply = json.loads(self._socket.recv())
            except OSError:
                raise InjectError(f"{method}: DevTools 连接中断")
            if not isinstance(reply, dict) or reply.get("id") != message_id:
                continue  # events and other replies are the caller's business
            if reply.get("error"):
                raise InjectError(f"{method}: {reply['error'].get('message', reply['error'])}")
            return reply.get("result")
        raise InjectError(f"{method}: DevTools 响应超时")
