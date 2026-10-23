"""Read OpenCode's own metrics for the console.

This is the data leg of ``opencode-readout/src/collector.mjs`` ported to Python so the
panel needs no Node process and no sibling repository. It is read-only: it discovers the
``opencode-cli`` listener, reads ``~/.config/opencode/service.json`` for the Basic
password, polls the ledger and session list, and keeps one SSE subscription to turn
events so the console can show the live turn's speed.

Nothing here writes to OpenCode, and the password never leaves this module.
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from .watchdog import hidden_flags

SERVICE_USER = "opencode"
DEFAULT_SERVICE_JSON = Path.home() / ".config" / "opencode" / "service.json"
LEDGER_SECONDS = 30.0
SESSIONS_SECONDS = 20.0
QUIET_PROBE_SECONDS = 15.0
BUSY_WAIT_SECONDS = 2.0
IDLE_WAIT_SECONDS = 5.0
EMPTY_WAIT_SECONDS = 5.0
MAX_SESSIONS = 64
MAX_STEPS = 300
MAX_ERRORS = 5

_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _capture(argv: list[str]) -> str:
    """Run a console probe without flashing a window; never raise."""
    try:
        result = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=10,
            **hidden_flags(),
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout or ""


def parse_cli_pids(text: str) -> list[int]:
    pids: list[int] = []
    for row in text.splitlines():
        match = re.match(r'^"([^"]*)","(\d+)",', row)
        if match and match.group(1).lower() == "opencode-cli.exe":
            pids.append(int(match.group(2)))
    return pids


def parse_listening_ports(text: str, pid: int) -> list[int]:
    ports: list[int] = []
    for line in text.splitlines():
        cols = line.split()
        if len(cols) < 5:
            continue
        if cols[0] != "TCP" or cols[3] != "LISTENING" or cols[4] != str(pid):
            continue
        address = cols[1]
        if not address.startswith("127.0.0.1:"):
            continue
        try:
            port = int(address.rsplit(":", 1)[1])
        except ValueError:
            continue
        if port not in ports:
            ports.append(port)
    return ports


def load_auth(path: Path | None = None) -> dict[str, str] | None:
    """Basic credentials from OpenCode's own service file, or None."""
    target = Path(path) if path else DEFAULT_SERVICE_JSON
    try:
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    password = str(parsed.get("password") or "")
    if not password:
        return None
    return {"user": SERVICE_USER, "password": password}


def _auth_header(auth: dict[str, str] | None) -> dict[str, str]:
    if not auth:
        return {}
    token = base64.b64encode(
        f"{auth['user']}:{auth['password']}".encode("utf-8")
    ).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def _new_turn(at: int) -> dict[str, Any]:
    return {"started_at": at, "first_token_at": 0, "steps": [], "ended_at": 0}


def _open_step(turn: dict[str, Any], at: int) -> dict[str, Any]:
    steps = turn["steps"]
    last = steps[-1] if steps else None
    if last and not last["ended_at"]:
        return last
    step = {
        "started_at": at,
        "first_token_at": 0,
        "streamed_at": 0,
        "ended_at": 0,
        "generated": 0,
        "cost": 0.0,
    }
    steps.append(step)
    if len(steps) > MAX_STEPS:
        steps.pop(0)
    return step


def turn_view(turn: dict[str, Any]) -> dict[str, Any]:
    """Same denominators as the readout band: per-step request spans, not wall clock."""
    generated = 0
    request_seconds = 0.0
    cost = 0.0
    for step in turn["steps"]:
        generated += int(step.get("generated") or 0)
        cost += float(step.get("cost") or 0)
        if step["ended_at"] > step["started_at"]:
            request_seconds += (step["ended_at"] - step["started_at"]) / 1000.0
    wall_seconds = (
        (turn["ended_at"] - turn["started_at"]) / 1000.0
        if turn["ended_at"] > turn["started_at"]
        else 0.0
    )
    tps = generated / request_seconds if request_seconds > 0.5 and generated > 0 else None
    effective = generated / wall_seconds if wall_seconds > 0.5 and generated > 0 else None
    ttft = (
        turn["first_token_at"] - turn["started_at"]
        if turn["first_token_at"] and turn["started_at"]
        else None
    )
    return {
        "started_at": turn["started_at"],
        "ended_at": turn["ended_at"] or None,
        "steps": len(turn["steps"]),
        "generated": generated,
        "cost": cost,
        "request_seconds": round(request_seconds, 2),
        "wall_seconds": round(wall_seconds, 2),
        "tps": tps,
        "effective": effective,
        "ttft_ms": ttft,
    }


def pick_session_id(data: Any) -> str | None:
    if not isinstance(data, dict):
        return None
    for key in ("sessionID", "session_id", "id"):
        value = data.get(key)
        if isinstance(value, str) and value.startswith("ses_"):
            return value
    info = data.get("info")
    if isinstance(info, dict) and isinstance(info.get("id"), str):
        if info["id"].startswith("ses_"):
            return info["id"]
    part = data.get("part")
    if isinstance(part, dict) and isinstance(part.get("sessionID"), str):
        return part["sessionID"]
    return None


class _SseWorker(threading.Thread):
    """One ``/api/event`` subscription; reconnects without ever unbinding its server."""

    def __init__(self, monitor: "OpencodeMonitor", base: str) -> None:
        super().__init__(daemon=True, name="ccq-opencode-sse")
        self._monitor = monitor
        self._base = base
        self._stop = threading.Event()
        self._response: Any = None

    def stop(self) -> None:
        self._stop.set()
        response = self._response
        if response is not None:
            try:
                response.close()
            except OSError:
                pass

    def run(self) -> None:
        auth = self._monitor.auth
        headers = {
            "Accept": "text/event-stream",
            "Cache-Control": "no-cache",
            **_auth_header(auth),
        }
        while not self._stop.is_set():
            try:
                request = urllib.request.Request(
                    self._base + "/api/event", headers=headers
                )
                response = _OPENER.open(request, timeout=60)
                self._response = response
                self._monitor.mark_sse(self._base, True)
                try:
                    for raw in response:
                        if self._stop.is_set():
                            break
                        text = raw.decode("utf-8", "replace").strip()
                        if not text.startswith("data:"):
                            continue
                        payload = text[5:].strip()
                        if not payload:
                            continue
                        try:
                            event = json.loads(payload)
                        except ValueError:
                            continue
                        if isinstance(event, dict):
                            self._monitor.ingest(event, int(time.time() * 1000))
                finally:
                    try:
                        response.close()
                    except OSError:
                        pass
                    self._response = None
            except Exception as exc:  # noqa: BLE001 - a broken stream is a state
                if not self._stop.is_set():
                    self._monitor.mark_sse(self._base, False, str(exc)[:200])
            if self._stop.wait(2.0):
                return


class OpencodeMonitor:
    """Background reader with a bounded, JSON-safe snapshot for ``GET /api/opencode``."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        auth_path: Path | None = None,
        capture: Callable[[list[str]], str] | None = None,
    ) -> None:
        self.enabled = enabled
        self._auth_path = Path(auth_path) if auth_path else None
        self._capture = capture or _capture
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None
        self._auth: dict[str, str] | None = None
        self._servers: dict[str, dict[str, Any]] = {}
        self._ledger: dict[str, Any] | None = None
        self._ledger_at = 0
        self._ledger_error: str | None = None
        self._sessions: list[dict[str, Any]] = []
        self._sessions_at = 0
        self._slots: dict[str, dict[str, Any]] = {}
        self._events = {"total": 0, "last_at": 0, "types": {}}
        self._errors: list[dict[str, Any]] = []
        self._last_contact = 0
        self._discoveries = 0
        self._discovered_at = 0
        self._started_at = int(time.time() * 1000)

    # ---------- lifecycle ----------

    @property
    def auth(self) -> dict[str, str] | None:
        with self._lock:
            return self._auth

    def start(self) -> None:
        if not self.enabled:
            return
        with self._lock:
            if self._thread and self._thread.is_alive():
                return
            self._auth = load_auth(self._auth_path)
            self._thread = threading.Thread(
                target=self._loop, daemon=True, name="ccq-opencode"
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=3)
        with self._lock:
            workers = [
                server.get("worker")
                for server in self._servers.values()
                if server.get("worker")
            ]
        for worker in workers:
            worker.stop()
        for worker in workers:
            if worker.is_alive():
                worker.join(timeout=1)

    def wake(self) -> None:
        """Ask the loop for a fresh tick without waiting out its idle interval."""
        self._wake.set()

    # ---------- discovery ----------

    def discover(self) -> None:
        with self._lock:
            self._discoveries += 1
        pids = parse_cli_pids(
            self._capture(
                [
                    "tasklist",
                    "/FI",
                    "IMAGENAME eq opencode-cli.exe",
                    "/FO",
                    "CSV",
                    "/NH",
                ]
            )
        )
        candidates: list[int] = []
        if pids:
            netstat = self._capture(["netstat", "-ano", "-p", "TCP"])
            for pid in pids:
                candidates.extend(parse_listening_ports(netstat, pid))
        hint = os.environ.get("COMMANDCODE_QUOTA_OPENCODE_PORT")
        if hint:
            try:
                candidates.insert(0, int(hint))
            except ValueError:
                pass

        auth = load_auth(self._auth_path)
        found: dict[str, dict[str, Any]] = {}
        now = int(time.time() * 1000)
        for port in dict.fromkeys(candidates):
            base = f"http://127.0.0.1:{port}"
            with self._lock:
                existing = self._servers.get(base)
            if existing is not None:
                found[base] = existing
                continue
            info, _error = self._api(base, "/api/info", auth, timeout=2.5)
            if info:
                found[base] = {
                    "base": base,
                    "port": port,
                    "info": info,
                    "sse": False,
                    "last_at": now,
                    "worker": None,
                }
                with self._lock:
                    self._discovered_at = now

        with self._lock:
            self._auth = auth
            removed = [
                server for base, server in self._servers.items() if base not in found
            ]
            self._servers = found
        for server in removed:
            worker = server.get("worker")
            if worker is not None:
                worker.stop()

    # ---------- HTTP ----------

    def _api(
        self,
        base: str,
        route: str,
        auth: dict[str, str] | None = None,
        *,
        timeout: float = 8.0,
    ) -> tuple[Any | None, str | None]:
        if auth is None:
            with self._lock:
                auth = self._auth
        request = urllib.request.Request(
            base + route, headers=_auth_header(auth)
        )
        try:
            with _OPENER.open(request, timeout=timeout) as response:
                body = response.read()
        except urllib.error.HTTPError as exc:
            return None, f"http {exc.code}"
        except (OSError, ValueError) as exc:
            return None, f"{type(exc).__name__}: {exc}"[:200]
        try:
            parsed = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            return None, "unreadable JSON"
        with self._lock:
            self._last_contact = int(time.time() * 1000)
        return parsed, None

    # ---------- reducer ----------

    def _slot(self, session_id: str) -> dict[str, Any]:
        slot = self._slots.get(session_id)
        if slot is None:
            slot = {
                "id": session_id,
                "meta": None,
                "tokens": None,
                "cost": None,
                "running": False,
                "turn": None,
                "turn_at": 0,
                "refreshed_at": 0,
                "refresh_due": False,
            }
            self._slots[session_id] = slot
            if len(self._slots) > MAX_SESSIONS:
                for key in list(self._slots):
                    if key != session_id:
                        self._slots.pop(key, None)
                        break
        return slot

    def ingest(self, event: dict[str, Any], at: int | None = None) -> None:
        """Port of the collector's reducer; timestamps stay explicit so tests replay."""
        event_type = str(event.get("type") or "")
        now = int(at if at is not None else time.time() * 1000)
        data = event.get("data")
        data = data if isinstance(data, dict) else {}
        with self._lock:
            self._events["total"] += 1
            self._events["last_at"] = now
            types = self._events["types"]
            types[event_type] = int(types.get(event_type) or 0) + 1
        if event_type in ("server.connected", "") or "heartbeat" in event_type:
            return
        session_id = pick_session_id(data)
        if not session_id:
            return
        with self._lock:
            slot = self._slot(session_id)
            if event_type == "session.execution.started":
                slot["turn"] = _new_turn(now)
                slot["turn_at"] = now
                slot["running"] = True
                return
            if event_type == "session.step.started":
                slot["turn"] = slot["turn"] or _new_turn(now)
                _open_step(slot["turn"], now)
                slot["turn_at"] = now
                slot["running"] = True
                return
            if event_type in (
                "session.reasoning.started",
                "session.reasoning.delta",
                "session.text.started",
                "session.text.delta",
            ):
                slot["turn"] = slot["turn"] or _new_turn(now)
                step = _open_step(slot["turn"], now)
                if not step["first_token_at"]:
                    step["first_token_at"] = now
                if not slot["turn"]["first_token_at"]:
                    slot["turn"]["first_token_at"] = now
                slot["turn_at"] = now
                slot["running"] = True
                return
            if event_type == "session.step.streamed":
                if slot["turn"]:
                    step = _open_step(slot["turn"], now)
                    if not step["streamed_at"]:
                        step["streamed_at"] = now
                return
            if event_type == "session.step.ended":
                slot["turn"] = slot["turn"] or _new_turn(now)
                step = _open_step(slot["turn"], now)
                step["ended_at"] = now
                tokens = data.get("tokens") if isinstance(data.get("tokens"), dict) else {}
                step["generated"] = int(tokens.get("output") or 0) + int(
                    tokens.get("reasoning") or 0
                )
                step["cost"] = float(data.get("cost") or 0)
                slot["turn_at"] = now
                return
            if event_type == "session.usage.updated":
                tokens = data.get("tokens")
                if isinstance(tokens, dict):
                    slot["tokens"] = tokens
                if data.get("cost") is not None:
                    slot["cost"] = data.get("cost")
                return
            if re.match(
                r"^session\.execution\.(succeeded|failed|interrupted)$", event_type
            ):
                slot["running"] = False
                if slot["turn"]:
                    slot["turn"]["ended_at"] = now
                    slot["turn_at"] = now
                slot["refresh_due"] = True
                return

    # ---------- polling ----------

    def _first_base(self) -> str | None:
        with self._lock:
            for base in self._servers:
                return base
        return None

    def _refresh_ledger(self) -> None:
        base = self._first_base()
        if base is None:
            return
        data, error = self._api(base, "/api/experimental/session/stats")
        with self._lock:
            if data is not None:
                body = data.get("data") if isinstance(data, dict) else data
                self._ledger = body if isinstance(body, dict) else None
                self._ledger_at = int(time.time() * 1000)
                self._ledger_error = None
            else:
                self._ledger_error = error

    def _refresh_sessions(self) -> None:
        base = self._first_base()
        if base is None:
            return
        data, _error = self._api(base, "/api/session")
        if not isinstance(data, dict):
            return
        rows = data.get("data")
        if not isinstance(rows, list):
            return
        normalized: list[dict[str, Any]] = []
        for raw in rows:
            if not isinstance(raw, dict) or not raw.get("id"):
                continue
            model = raw.get("model") if isinstance(raw.get("model"), dict) else {}
            times = raw.get("time") if isinstance(raw.get("time"), dict) else {}
            normalized.append(
                {
                    "id": str(raw["id"]),
                    "title": str(raw.get("title") or ""),
                    "model": str(model.get("id") or ""),
                    "agent": str(raw.get("agent") or ""),
                    "cost": float(raw.get("cost") or 0),
                    "tokens": raw.get("tokens") if isinstance(raw.get("tokens"), dict) else {},
                    "updated": int(times.get("updated") or times.get("created") or 0),
                    "created": int(times.get("created") or 0),
                }
            )
        normalized.sort(key=lambda row: row["updated"], reverse=True)
        with self._lock:
            self._sessions = normalized[:40]
            self._sessions_at = int(time.time() * 1000)

    def _refresh_session(self, session_id: str) -> None:
        base = self._first_base()
        if base is None:
            return
        data, _error = self._api(base, f"/api/session/{session_id}")
        if not isinstance(data, dict):
            return
        body = data.get("data") if isinstance(data.get("data"), dict) else data
        with self._lock:
            slot = self._slot(session_id)
            slot["meta"] = body
            if isinstance(body.get("tokens"), dict):
                slot["tokens"] = body["tokens"]
            if "cost" in body and body.get("cost") is not None:
                slot["cost"] = body.get("cost")
            slot["refreshed_at"] = int(time.time() * 1000)
            slot["refresh_due"] = False

    def mark_sse(self, base: str, connected: bool, error: str | None = None) -> None:
        with self._lock:
            server = self._servers.get(base)
            if server is not None:
                server["sse"] = bool(connected)
                if connected:
                    server["last_at"] = int(time.time() * 1000)
        if error:
            self._record_error(error)

    def _record_error(self, message: str) -> None:
        now = int(time.time() * 1000)
        with self._lock:
            if self._errors and self._errors[-1]["message"] == message:
                if now - int(self._errors[-1]["at"]) < 30_000:
                    return
            self._errors.append({"at": now, "message": message})
            del self._errors[:-MAX_ERRORS]

    def _drop(self, bases: list[str]) -> None:
        removed = []
        with self._lock:
            for base in bases:
                server = self._servers.pop(base, None)
                if server is not None:
                    removed.append(server)
        for server in removed:
            worker = server.get("worker")
            if worker is not None:
                worker.stop()

    def _ensure_workers(self) -> None:
        with self._lock:
            servers = list(self._servers.values())
            auth_missing = self._auth is None
        if auth_missing:
            return
        for server in servers:
            worker = server.get("worker")
            if worker is not None and worker.is_alive():
                continue
            worker = _SseWorker(self, server["base"])
            server["worker"] = worker
            worker.start()

    def _tick(self) -> None:
        with self._lock:
            servers = list(self._servers.values())
        if not servers:
            self.discover()
            with self._lock:
                servers = list(self._servers.values())
            if not servers:
                return
        self._ensure_workers()

        now = int(time.time() * 1000)
        with self._lock:
            last_contact = self._last_contact
        lost: list[str] = []
        for server in servers:
            last = max(int(server.get("last_at") or 0), last_contact)
            if server.get("sse"):
                continue
            if now - last <= QUIET_PROBE_SECONDS * 1000:
                continue
            info, _error = self._api(server["base"], "/api/info", timeout=2.5)
            if info:
                server["last_at"] = now
            else:
                lost.append(server["base"])
        if lost:
            self._drop(lost)

        with self._lock:
            have_servers = bool(self._servers)
            ledger_due = now - self._ledger_at > LEDGER_SECONDS * 1000
            sessions_due = now - self._sessions_at > SESSIONS_SECONDS * 1000
            due = [
                session_id
                for session_id, slot in self._slots.items()
                if slot.get("running") or slot.get("refresh_due")
            ]
        if not have_servers:
            return
        if ledger_due:
            self._refresh_ledger()
        if sessions_due:
            self._refresh_sessions()
        for session_id in due:
            self._refresh_session(session_id)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:  # noqa: BLE001 - the monitor must survive its subject
                self._record_error(f"{type(exc).__name__}: {exc}"[:200])
            with self._lock:
                busy = any(slot.get("running") for slot in self._slots.values())
                empty = not self._servers
            delay = (
                EMPTY_WAIT_SECONDS
                if empty
                else BUSY_WAIT_SECONDS
                if busy
                else IDLE_WAIT_SECONDS
            )
            self._wake.wait(delay)
            self._wake.clear()

    # ---------- snapshot ----------

    def snapshot(self) -> dict[str, Any]:
        now = int(time.time() * 1000)
        with self._lock:
            servers = [
                {
                    "base": server["base"],
                    "port": server.get("port"),
                    "pid": (server.get("info") or {}).get("pid"),
                    "version": (server.get("info") or {}).get("version"),
                    "sse": bool(server.get("sse")),
                }
                for server in self._servers.values()
            ]
            ledger = dict(self._ledger) if self._ledger else None
            ledger_at = self._ledger_at
            ledger_error = self._ledger_error
            sessions = [dict(row) for row in self._sessions]
            slots = {key: dict(value) for key, value in self._slots.items()}
            events = {
                "total": self._events["total"],
                "last_at": self._events["last_at"],
                "types": sorted(
                    self._events["types"].items(),
                    key=lambda item: item[1],
                    reverse=True,
                )[:12],
            }
            errors = [dict(item) for item in self._errors]
            auth = self._auth is not None
            discoveries = self._discoveries
            discovered_at = self._discovered_at
            last_contact = self._last_contact
            started_at = self._started_at
            sessions_at = self._sessions_at
            # Built under the lock: the SSE thread appends steps to the same turn.
            turns = []
            for session_id, slot in self._slots.items():
                turn = slot.get("turn")
                if not turn:
                    continue
                meta = slot.get("meta") if isinstance(slot.get("meta"), dict) else {}
                model = meta.get("model") if isinstance(meta.get("model"), dict) else {}
                view = turn_view(turn)
                turns.append(
                    {
                        "id": session_id,
                        "title": str(meta.get("title") or ""),
                        "model": str(model.get("id") or ""),
                        "agent": str(meta.get("agent") or ""),
                        "running": bool(slot.get("running")),
                        "tokens": slot.get("tokens") or {},
                        "cost": view["cost"],
                        "turn": view,
                    }
                )
            turns.sort(
                key=lambda item: item["turn"]["started_at"] or 0, reverse=True
            )

        if not self.enabled:
            state = "disabled"
        elif not auth:
            state = "no-auth"
        elif not servers:
            state = "stopped"
        else:
            state = "running"

        running_ids = {
            session_id for session_id, slot in slots.items() if slot.get("running")
        }
        for row in sessions:
            row["running"] = row["id"] in running_ids
            slot = slots.get(row["id"])
            if slot is not None and slot.get("tokens"):
                row["tokens"] = slot["tokens"]
            if slot is not None and slot.get("cost") is not None:
                row["cost"] = slot["cost"]
        known = {row["id"] for row in sessions}
        for session_id, slot in slots.items():
            if session_id in known:
                continue
            meta = slot.get("meta") if isinstance(slot.get("meta"), dict) else {}
            model = meta.get("model") if isinstance(meta.get("model"), dict) else {}
            sessions.insert(
                0,
                {
                    "id": session_id,
                    "title": str(meta.get("title") or ""),
                    "model": str(model.get("id") or ""),
                    "agent": str(meta.get("agent") or ""),
                    "cost": float(slot.get("cost") or 0),
                    "tokens": slot.get("tokens") or {},
                    "updated": int(slot.get("turn_at") or 0),
                    "created": 0,
                    "running": bool(slot.get("running")),
                },
            )

        turns = turns[:4]

        if ledger is not None:
            ledger["fetched_at"] = ledger_at
            ledger["age_ms"] = max(0, now - ledger_at)
            activity = ledger.get("activity")
            if not isinstance(activity, list):
                activity = []
            today = time.strftime("%Y-%m-%d")
            ledger["today_steps"] = sum(
                int(row.get("steps") or 0)
                for row in activity
                if isinstance(row, dict) and row.get("date") == today
            )
            ledger["activity"] = activity[-30:]

        return {
            "ok": state == "running",
            "state": state,
            "now": now,
            "status": {
                "auth": auth,
                "sse": any(server["sse"] for server in servers),
                "servers": servers,
                "discoveries": discoveries,
                "discovered_at": discovered_at or None,
                "last_contact_at": last_contact or None,
                "events": events,
                "ledger_at": ledger_at or None,
                "ledger_error": ledger_error,
                "sessions_at": sessions_at or None,
                "errors": errors,
            },
            "ledger": ledger,
            "sessions": sessions[:8],
            "turns": turns,
            "monitor": {
                "enabled": self.enabled,
                "started_at": started_at,
                "now": now,
                "port_hint": bool(os.environ.get("COMMANDCODE_QUOTA_OPENCODE_PORT")),
            },
        }
