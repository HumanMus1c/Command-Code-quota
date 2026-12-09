"""Local HTTP server and live snapshot service."""

from __future__ import annotations

import json
import math
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from . import __version__, system_theme
from .commandcode_api import (
    CommandCodeAPIError,
    fetch_browser_snapshot,
    fetch_snapshot,
    fetch_usage_charts,
    fetch_usage_records,
)
from .credentials import (
    BrowserSessionStore,
    CredentialError,
    CredentialStore,
    detect_source,
    mask_key,
    validate_key,
)
from .mod_install import ModManager
from .opencode import OpencodeMonitor
from .service_health import evaluate as evaluate_health
from .store import DEFAULT_SETTINGS, Store

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PORT = 18927


MOD_REASON_TEXT = {
    "foreign-dir": "~/.commandcode/mods/ccq-gauge 已存在但不是本插件创建的，拒绝覆盖。",
    "foreign-dir-kept": "该目录不是本插件创建的，已原样保留。",
    "not-installed": "插件未安装，无需卸载。",
    "install-failed": "安装插件失败。",
    "uninstall-failed": "卸载插件失败。",
}


def _mod_reason_text(reason: Any) -> str:
    return MOD_REASON_TEXT.get(str(reason or ""), "插件操作失败。")


def _now_ms() -> int:
    return int(time.time() * 1000)


def _is_auth_error(exc: Exception) -> bool:
    """True when Command Code rejected the credential itself (not a network blip)."""
    return isinstance(exc, CommandCodeAPIError) and exc.status in (401, 403)


DEMO_MODELS = (
    "deepseek/deepseek-v4.1-flash",
    "qwen/qwen3.8-max",
    "moonshotai/kimi-k3",
    "minimax/MiniMax-M2.7",
)


def _demo_usage_records(count: int = 120) -> list[dict[str, Any]]:
    import random

    rng = random.Random(20260911)
    now = time.time()
    records: list[dict[str, Any]] = []
    for index in range(count):
        created = now - index * rng.uniform(120, 900)
        stamps = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(created))
        model = DEMO_MODELS[index % len(DEMO_MODELS)]
        tokens_in = rng.randint(8_000, 900_000)
        tokens_out = rng.randint(200, 12_000)
        cost = round(tokens_in / 1_000_000 * rng.uniform(0.8, 3.2) + tokens_out / 1_000_000 * 12, 6)
        records.append(
            {
                "id": f"demo-{index}",
                "created_at": f"{stamps}.000Z",
                "model": model,
                "provider": "demo",
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "cost_total": cost,
                "cost_input": round(cost * 0.72, 6),
                "cost_output": round(cost * 0.18, 6),
                "cost_cache": round(cost * 0.10, 6),
                "duration_ms": rng.randint(2_000, 40_000),
                "status": "completed" if index % 37 else "failed",
                "entry_type": "api",
                "mode": "api",
                "trace_id": f"demo-trace-{index}",
            }
        )
    return records


def _demo_usage_buckets(count: int = 120) -> list[dict[str, Any]]:
    import random

    rng = random.Random(20260912)
    now = datetime.now(timezone.utc)
    buckets: list[dict[str, Any]] = []
    for index in range(count):
        bucket = now - timedelta(minutes=5 * index)
        model = DEMO_MODELS[index % len(DEMO_MODELS)]
        tokens_in = rng.randint(200_000, 1_200_000)
        cache_read = int(tokens_in * rng.uniform(0.80, 0.97))
        buckets.append(
            {
                "model": model,
                "provider": "demo",
                "time_bucket": bucket.strftime("%Y-%m-%d %H:%M:%S"),
                "requests": rng.randint(1, 9),
                "tokens_in": tokens_in,
                "tokens_out": rng.randint(200, 9_000),
                "tokens_total": tokens_in + rng.randint(200, 9_000),
                "cache_read_tokens": cache_read,
                "cache_write_tokens": rng.randint(0, 40_000),
                "cost_total": round(tokens_in / 1_000_000 * 2.4, 6),
                "cost_cache": round(tokens_in / 1_000_000 * 0.3, 6),
                "cache_savings": round(tokens_in / 1_000_000 * 6.0, 6),
            }
        )
    return buckets


def _demo_snapshot() -> dict[str, Any]:
    now = _now_ms()
    phase = (time.time() % 3600) / 3600
    five_remaining = 68.0 + math.sin(phase * math.tau) * 8
    weekly_remaining = 83.0 + math.cos(phase * math.tau) * 4
    monthly_remaining = 55.0 + math.sin(phase * math.tau * 0.6) * 5

    def window(
        kind: str,
        label: str,
        cap: float,
        remaining_pct: float,
        reset_at: int,
    ) -> dict[str, Any]:
        used = cap * (1 - remaining_pct / 100)
        return {
            "kind": kind,
            "label": label,
            "used": round(used, 2),
            "cap": cap,
            "remaining": round(cap - used, 2),
            "remaining_pct": round(remaining_pct, 1),
            "exceeded": False,
            "reset_at": reset_at,
            "available": True,
            "note": "",
        }

    return {
        "fetched_at": now,
        "account": {
            "name": "GOAT Demo",
            "user_name": "demo",
            "user_id": "demo-user",
            "org_id": "demo-org",
            "org_login": "demo",
            "masked_key": "cc-*****DEMO",
        },
        "plan": {
            "plan_id": "individual-goat",
            "name": "GOAT",
            "status": "active",
            "monthly_credits": 70,
            "current_period_start": now - 6 * 86400 * 1000,
            "current_period_end": now + 24 * 86400 * 1000,
            "cancel_at_period_end": False,
        },
        "credits": {
            "monthly_remaining": round(70 * monthly_remaining / 100, 2),
            "purchased": 10,
            "free": 5,
            "below_threshold": False,
            "credit_threshold": 10,
        },
        "windows": {
            "five_hour": window("five_hour", "5 小时", 14, five_remaining, now + 2 * 3600 * 1000),
            "weekly": window("weekly", "本周", 35, weekly_remaining, now + 5 * 86400 * 1000),
            "monthly": window(
                "monthly",
                "本月",
                70,
                monthly_remaining,
                now + 24 * 86400 * 1000,
            ),
        },
        "usage": {
            "total_count": 186,
            "total_cost": 31.42,
            "average_cost": 0.1689,
            "success_rate": 98.4,
            "completed_count": 183,
            "failed_count": 3,
            "tokens_in": 8_420_000,
            "tokens_out": 612_000,
            "total_credits": 31.42,
            "period_basis": "billing-period",
        },
        "alerts": [],
        "studio_url": "https://commandcode.ai/demo/settings/usage",
        "api_base": "demo",
    }


# ----------------------------------------------------------------------
# 实时层: 一次轮询算出曲线、速率与耗尽预测
# ----------------------------------------------------------------------

LIVE_BURN_SPAN_MS = 20 * 60_000
LIVE_BURN_LOOKBACK_MS = 2 * 3_600_000

# POST /api/usage/local 的边界。写方是本机任意进程(载体只是第一个), 所以每一条都要过一遍
# 范围与字符检查, 而不是"内部代码可信"。
LOCAL_USAGE_MAX_ROWS = 200
LOCAL_USAGE_TOKEN_MAX = 10_000_000
LOCAL_USAGE_COST_MAX = 100.0
LOCAL_USAGE_DURATION_MAX = 3_600_000
LOCAL_USAGE_CLOCK_SLACK_MS = 60_000
LOCAL_USAGE_MAX_AGE_MS = 6 * 3_600_000
LOCAL_USAGE_ID = re.compile(r"^[A-Za-z0-9_:.#-]{1,80}$")
# The conversation a call belongs to. A session id is a UUID on this host; anything else is
# dropped rather than rejected, because losing a correctly timed token count to a bad label
# would cost the rate maths more than it protects it.
LOCAL_USAGE_SESSION = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# POST /api/focus lets the native mod say which conversation the host is showing. Only the
# session id and its context occupancy travel: the HUD reads the conversation's cost from the
# same payload's `conversations` map, so this route is one small heartbeat, not a second feed.
FOCUS_MAX_TOKENS = 10_000_000
FOCUS_STALE_MS = 5 * 60_000

# 转录扫描的节流：稳态只有一次 stat() 每对话，但也没必要每 5 秒都做
CONVERSATION_SCAN_SECONDS = 45
# The readout gets the per-conversation totals inside every payload the native mod polls, so
# the count is a bound on the JSON fetched every 2.5 s, not on what the panel can show (that
# route caps separately at 200). 200 covers every conversation this machine has transcripts
# for; past it the chip falls back to the host counter and then to a dash - never a wrong number.
CONVERSATION_PUSH_LIMIT = 200

# 跌幅超过窗口上限的这个比例才算重置; 更小的回落是上游四舍五入抖动,
# 若也当成重置, 燃烧率会毫无必要地退化成未知
RESET_DROP_RATIO = 0.2

BURN_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("five_hour", "five_used", "five_cap"),
    ("weekly", "weekly_used", "weekly_cap"),
    ("monthly", "monthly_used", "monthly_cap"),
)


def _float_or_none(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _burn_sample(
    points: list[dict[str, Any]],
    used_key: str,
    cap_key: str,
    *,
    span_ms: int,
) -> dict[str, Any] | None:
    """Credits burned per hour, time-weighted inside the current window.

    The walk-back restarts at any reset-sized drop so an earlier climb in the
    same sample set cannot be averaged in, while jitter below the threshold is
    ignored instead of being mistaken for a reset. The measured span is
    reported so the interface can label the figure rather than let it read as
    a window average.
    """
    rows = [
        (
            int(row.get("fetched_at") or 0),
            _float_or_none(row.get(used_key)),
            _float_or_none(row.get(cap_key)),
        )
        for row in points
    ]
    rows = [item for item in rows if item[0] > 0 and item[1] is not None]
    if len(rows) < 2:
        return None
    start = 0
    for index in range(1, len(rows)):
        drop = rows[index - 1][1] - rows[index][1]
        cap = rows[index][2] or 0.0
        if drop > 0 and (not cap or drop > cap * RESET_DROP_RATIO):
            start = index
    newest_stamp = rows[-1][0]
    floor_stamp = newest_stamp - max(60_000, int(span_ms))
    segment = [item for item in rows[start:] if item[0] >= floor_stamp]
    if len(segment) < 2:
        segment = rows[start:]
    if len(segment) < 2:
        return None
    first_stamp, first_used = segment[0][0], segment[0][1]
    last_stamp, last_used = segment[-1][0], segment[-1][1]
    elapsed_ms = last_stamp - first_stamp
    if elapsed_ms <= 0:
        return None
    per_hour = 0.0 if last_used <= first_used else (last_used - first_used) / (
        elapsed_ms / 3_600_000
    )
    return {
        "per_hour": round(per_hour, 4),
        "span_ms": elapsed_ms,
        "samples": len(segment),
    }


def _int_in_range(value: Any, low: int, high: int) -> int | None:
    """None when the value is not a number or falls outside the range.

    Deliberately not a clamp: a row claiming 10^12 tokens is a broken pairing, and storing
    it as the maximum would put a plausible-looking number in the dashboard's totals.
    """
    number = _float_or_none(value)
    if number is None or number < low or number > high:
        return None
    return int(number)


def _clean_label(value: Any, limit: int) -> str:
    """A host string that reaches the dashboard's tables must stay short and shapeless.

    Token counts and model ids travel over loopback from our own carrier, but the port is
    open to anything on this machine, so nothing from the body is trusted to be a label:
    control characters and oversized values are dropped rather than truncated (a truncated
    model id would read like a real, different model).
    """
    text = value if isinstance(value, str) else ""
    if len(text) > limit or any(ord(char) < 32 or ord(char) == 127 for char in text):
        # A non-string is not a label: str() of a dict would be stored as a model name that
        # looks like a real, different model in the dashboard's tables.
        return ""
    return text.strip()


def _local_usage_row(raw: Any, *, mode: str, now_ms: int) -> dict[str, Any] | None:
    """One row of POST /api/usage/local, or None when it proves nothing.

    The carrier reports a model call it watched finish, so the vocabulary is decided here
    and not in the body: `status` is always completed (the event only fires on a response),
    `entry_type` is always mod (which writer), and `mode` is this service's own demo/live
    judgement (D-11 - a caller cannot relabel a demo instance as live).
    """
    if not isinstance(raw, dict):
        return None
    record_id = _clean_label(raw.get("id"), 80)
    if not record_id or not LOCAL_USAGE_ID.match(record_id):
        # The id is the deduplication key, so a caller must not be able to smuggle a
        # separator or an overlong blob into it.
        return None
    model = _clean_label(raw.get("model"), 120) or "unknown"
    tokens_in = _int_in_range(raw.get("tokens_in"), 0, LOCAL_USAGE_TOKEN_MAX)
    tokens_out = _int_in_range(raw.get("tokens_out"), 0, LOCAL_USAGE_TOKEN_MAX)
    if tokens_in is None or tokens_out is None:
        return None
    # A turn that moved no tokens is not a measurement of anything, and storing it would
    # put a 0.0 tok/s-shaped row in front of the rate maths.
    if tokens_in + tokens_out <= 0:
        return None
    created_ms = _int_in_range(raw.get("created_ms"), 1, now_ms + LOCAL_USAGE_CLOCK_SLACK_MS)
    if created_ms is None or created_ms < now_ms - LOCAL_USAGE_MAX_AGE_MS:
        # A queued row from a carrier that could not reach us for hours would otherwise
        # draw a traffic spike at a moment the service cannot account for.
        return None
    duration = raw.get("duration_ms")
    if duration is None or duration == "":
        # No pairing (a request already in flight when the mod host mounted): the row still
        # counts as traffic, but `tokens_per_sec` needs a denominator and gets none from it.
        duration_ms = 0
    else:
        duration_ms = _int_in_range(duration, 0, LOCAL_USAGE_DURATION_MAX)
        if duration_ms is None:
            return None
    cost = _float_or_none(raw.get("cost_total"))
    session = _clean_label(raw.get("session"), 64)
    if not LOCAL_USAGE_SESSION.match(session or ""):
        session = ""
    # Cost is decoration on this path - the rate maths never reads it - so an out-of-range
    # cost becomes absence (0) instead of throwing away a correctly timed token count.
    # Tokens and duration are the opposite case above: a wrong one of those is a wrong rate.
    cost_total = cost if cost is not None and 0 < cost <= LOCAL_USAGE_COST_MAX else 0.0
    return {
        "id": record_id,
        "created_at": datetime.fromtimestamp(created_ms / 1000, timezone.utc).isoformat(
            timespec="milliseconds"
        ).replace("+00:00", "Z"),
        "model": model,
        "provider": "",
        "tokens_in": tokens_in,
        "tokens_out": tokens_out,
        "cost_total": cost_total,
        "cost_input": 0.0,
        "cost_output": 0.0,
        "cost_cache": 0.0,
        # duration_ms is the whole point of this writer: it is the only streaming time on
        # this machine that is measured around the request itself (D-7). A missing pairing
        # arrives as 0 and keeps `tokens_per_sec` unpublished rather than dividing by zero.
        "duration_ms": duration_ms,
        "status": "completed",
        "entry_type": "mod",
        "mode": mode,
        "trace_id": "",
        # Which conversation this timed call belongs to. Without it the measured durations
        # can only ever answer "how fast is the account going", never "how fast did *this*
        # chat run" - and the transcript gaps cannot substitute (measured 0.62x/3.86x/0.71x
        # against these same rows).
        "session_id": session,
    }


def _activity_rates(activity: dict[str, Any]) -> dict[str, Any]:
    """Throughput over the time requests actually spent streaming.

    The span-based figures (`requests_per_min` and its siblings) difference the
    first-to-last span of whatever sample was handed in; the readout's `tok/s`
    uses the streaming total instead, and `window_ms` says whether the sample was
    bounded (0 = the whole retained ledger).
    """
    requests = int(activity.get("requests") or 0)
    tokens = int(activity.get("tokens_total") or 0)
    tokens_out = int(activity.get("tokens_out") or 0)
    cost = float(activity.get("cost_total") or 0.0)
    active_ms = int(activity.get("active_ms") or 0)
    rates: dict[str, Any] = {
        "window_ms": int(activity.get("window_ms") or 0),
        "requests": requests,
        "tokens_in": int(activity.get("tokens_in") or 0),
        "tokens_out": tokens_out,
        "tokens_total": tokens,
        "cost_total": cost,
        "active_ms": active_ms,
        "duration_ms": int(activity.get("duration_ms") or 0),
        "first_ms": int(activity.get("first_ms") or 0),
        "last_ms": int(activity.get("last_ms") or 0),
        "requests_per_min": None,
        "tokens_per_min": None,
        "tokens_per_sec": None,
        "cost_per_hour": None,
        "basis": "none",
    }
    if requests <= 0:
        return rates
    # Generation speed is normalised by the time requests actually spent
    # streaming, not by the first-to-last span: the span folds idle gaps into
    # the denominator and reports a fraction of the real rate. It is also valid
    # for a single record, which carries its own tokens and duration, so it must
    # stay outside the span-based block below -- otherwise the figure flickers
    # out of the readout whenever the window holds one request.
    streaming_seconds = rates["duration_ms"] / 1000.0
    if streaming_seconds >= 1.0:
        rates["tokens_per_sec"] = round(tokens_out / streaming_seconds, 1)
    if requests < 2:
        rates["basis"] = "single"
        return rates
    minutes = max(60_000, active_ms) / 60_000
    rates["basis"] = "active_span"
    rates["requests_per_min"] = round(requests / minutes, 2)
    rates["tokens_per_min"] = round(tokens / minutes, 1)
    rates["cost_per_hour"] = round(cost / minutes * 60, 4)
    return rates


_WINDOW_KINDS = ("five_hour", "weekly", "monthly")


def _display_windows(windows: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The three quota windows in the shape the readout draws.

    The snapshot already carries labels, credits and reset stamps; this is a field
    whitelist, not a second calculation. The native widget ignores payload.version
    and must be able to tell "old service, no windows" from "window exhausted", so
    every field is nullable and available says whether the value is meaningful.
    """
    out: dict[str, dict[str, Any]] = {}
    for kind in _WINDOW_KINDS:
        raw = windows.get(kind) or {}
        out[kind] = {
            "kind": kind,
            "label": str(raw.get("label") or ""),
            "used": _float_or_none(raw.get("used")),
            "cap": _float_or_none(raw.get("cap")),
            "remaining": _float_or_none(raw.get("remaining")),
            "remaining_pct": _float_or_none(raw.get("remaining_pct")),
            "reset_at": int(raw.get("reset_at") or 0),
            "available": bool(raw.get("available")),
            "note": str(raw.get("note") or "")[:120],
        }
    return out


def _projection(
    window: dict[str, Any],
    burn: dict[str, Any] | None,
    now_ms: int,
) -> dict[str, Any]:
    """Where the current pace leaves this window relative to its reset."""
    remaining = _float_or_none(window.get("remaining"))
    reset_at = int(window.get("reset_at") or 0)
    per_hour = burn.get("per_hour") if burn else None
    out: dict[str, Any] = {
        "remaining": remaining,
        "reset_at": reset_at,
        "burn_per_hour": per_hour,
        "burn_span_ms": burn.get("span_ms") if burn else None,
        "minutes_left": None,
        "exhaust_at": None,
        "verdict": "unknown",
    }
    if remaining is None:
        return out
    if remaining <= 0:
        out["verdict"] = "exhausted"
        return out
    if per_hour is None:
        return out
    if per_hour <= 0:
        out["verdict"] = "idle"
        return out
    minutes_left = remaining / per_hour * 60.0
    out["minutes_left"] = round(minutes_left, 1)
    out["exhaust_at"] = int(now_ms + minutes_left * 60_000)
    if not reset_at:
        out["verdict"] = "open"
    elif out["exhaust_at"] < reset_at:
        out["verdict"] = "before_reset"
    else:
        out["verdict"] = "after_reset"
    return out


class QuotaService:
    def __init__(self, *, demo: bool = False, mod_manager: ModManager | None = None) -> None:
        self.demo = demo
        base_store = Store()
        self.store = Store(base_store.data_dir / "demo.db") if demo else base_store
        if demo:
            base_store.close()
        self.credential_store = CredentialStore(self.store.data_dir)
        self.browser_session_store = BrowserSessionStore(self.store.data_dir)
        # The console installs the host's own mod from here. The paths are injectable so
        # a test can point at a temporary home instead of the operator's ~/.commandcode.
        self.mod_manager = mod_manager or ModManager()
        # OpenCode's own metrics live outside Command Code; a demo instance has no
        # business reading the operator's real host, so it reports "disabled" instead.
        self.opencode = OpencodeMonitor(enabled=not demo)
        self._mod_lock = threading.Lock()
        self._restart_lock = threading.Lock()
        self._restart_requested_at = 0.0
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._stop_callback: Any = None
        self._open_browser_callback: Callable[[], Any] | None = None
        self._browser_session_reader: Callable[[], list[dict[str, Any]] | None] | None = None
        self._background_thread: threading.Thread | None = None
        self._api_key: str | None = None
        self._browser_cookie = ""
        self._browser_user_agent = "Mozilla/5.0"
        self._credential_mode = "none"
        self._key_source = "未配置"
        self._snapshot: dict[str, Any] | None = None
        self._last_error: str | None = None
        self._refreshing = False
        self._next_refresh_at = 0
        self._usage_synced_at = 0
        self._usage_synced_count = 0
        self._usage_error: str | None = None
        self._conversations_at = 0.0
        self._conversations_last: dict[str, Any] = {}
        # Last conversation the native mod reported as focused. In memory only: a service
        # restart should not make the HUD claim yesterday's chat is still on screen.
        self._focus: dict[str, Any] | None = None
        self._relogin_requested_at = 0.0
        # Read from the widget source once, at startup. The board drops any payload
        # whose version is not its own, so a service left running across a version bump
        # must keep saying the version it actually pushes - that difference is what
        # --status reports as widget_drift.
        self.widget_version = _read_widget_version()
        # The host's own theme, as the DevTools leg used to read it off the live
        # renderer for the preview page. That leg is gone, so this stays empty and the
        # preview page falls back to its own default tier.
        self.host_theme = ""
        # The panel is the only place to look once the backend runs without a console.
        self.started_at = time.time()
        self._load_initial_credential()

    @property
    def data_dir(self) -> str:
        return str(self.store.data_dir)

    @property
    def stop_event(self) -> threading.Event:
        return self._stop_event

    def _freshness(self, *, now: int | None = None) -> dict[str, Any]:
        """Whether the upstream snapshot is current, in one vocabulary.

        ``/api/live`` and the console's health card both describe the same snapshot, so
        they read this one function. A second copy of the state ladder is how "live" on
        the board and "stale" in the drawer drift apart.
        """
        now = _now_ms() if now is None else int(now)
        settings = self.store.get_settings()
        refresh_seconds = max(
            30, int(settings.get("refresh_seconds") or DEFAULT_SETTINGS["refresh_seconds"])
        )
        with self._lock:
            snapshot = self._snapshot or {}
            refreshing = self._refreshing
            last_error = self._last_error
            usage_error = self._usage_error
            is_configured = self.configured()

        fetched_at = int(snapshot.get("fetched_at") or 0)
        age_ms = max(0, now - fetched_at) if fetched_at else None
        if not is_configured:
            state = "unconfigured"
        elif last_error:
            state = "error"
        elif refreshing:
            state = "refreshing"
        elif not fetched_at:
            state = "empty"
        elif age_ms and age_ms > refresh_seconds * 1500:
            state = "stale"
        else:
            state = "live"
        return {
            "state": state,
            "configured": is_configured,
            "fetched_at": fetched_at,
            "age_ms": age_ms,
            "refresh_seconds": refresh_seconds,
            "refreshing": refreshing,
            "last_error": last_error,
            "usage_error": usage_error,
        }

    def theme(self) -> dict[str, str]:
        """The stored theme mode resolved against Windows, for the page and the panel.

        The panel asks this before ``create_window`` so WebView2's pre-paint background
        is already the operator's theme; the page reads the same answer injected into
        ``index.html`` so its first frame does not wait for JavaScript to sync.
        """
        mode = str(self.store.get_settings().get("theme_mode") or "system")
        return system_theme.resolve(mode)

    def opencode_snapshot(self) -> dict[str, Any]:
        return self.opencode.snapshot()

    def backend_status(self) -> dict[str, Any]:
        """Everything the terminal used to show, plus what the console can act on.

        Local-only and deliberately free of account data: pids, ports, counters and
        our own log lines - no keys, no emails, no thread titles.
        """
        from . import mod_install
        from .watchdog import LOG_NAME, host_processes, mod_report, runtime_dir

        now = _now_ms()
        fresh = self._freshness(now=now)
        with self._lock:
            configured = self.configured()
            credential_mode = self._credential_mode
            key_source = self._key_source

        try:
            source_version = mod_install.widget_version(self.mod_manager.widget_source)
            source_error = ""
        except Exception as exc:  # noqa: BLE001 - a broken source is a state, not a crash
            source_version = ""
            source_error = str(exc)[:200]

        try:
            with self._mod_lock:
                mod = self.mod_manager.status()
        except Exception as exc:  # noqa: BLE001 - the monitor must survive the thing it monitors
            mod = {
                "ok": False,
                "installed": False,
                "reason": "status-failed",
                "error": str(exc)[:200],
            }

        carrier = mod_report()
        hosts = host_processes()
        bounds = self.store.usage_record_bounds()
        bucket_bounds = self.store.bucket_bounds()
        port = int(_server.server_address[1]) if _server else 0
        health = evaluate_health(
            pid=os.getpid(),
            uptime_seconds=int(time.time() - self.started_at),
            port=port,
            demo=self.demo,
            frozen=bool(getattr(sys, "frozen", False)),
            configured=configured,
            credential_mode=credential_mode,
            key_source=key_source,
            upstream=fresh,
            service_version=self.widget_version,
            source_version=source_version,
            source_error=source_error,
            mod=mod,
            carrier=carrier,
            host_processes=hosts,
        )
        return {
            "pid": os.getpid(),
            "mode": "demo" if self.demo else "live",
            "frozen": bool(getattr(sys, "frozen", False)),
            "uptime_seconds": int(time.time() - self.started_at),
            "port": port,
            "data_dir": str(self.store.data_dir),
            # Compared with the carrier's own stamp below: the board drops every payload
            # whose version is not its own, so these two disagreeing is the whole
            # "meters went blank after an upgrade" failure.
            "widget_version": self.widget_version,
            "source_version": source_version,
            "source_error": source_error,
            "credential": {
                "configured": configured,
                "mode": credential_mode,
                "key_source": key_source,
            },
            "refresh": fresh,
            "store": {
                "usage_records": bounds["count"],
                "usage_oldest_ms": bounds["oldest_ms"],
                "usage_newest_ms": bounds["newest_ms"],
                "cache_buckets": bucket_bounds["count"],
                "cache_oldest_ms": bucket_bounds["oldest_ms"],
                "cache_newest_ms": bucket_bounds["newest_ms"],
            },
            # The only carrier left: the mod the host loads itself. Its stamp is the
            # host's own statement, so "the board is missing" is answerable here
            # instead of by whatever a DevTools session happened to register.
            "carrier": carrier,
            "host_processes": hosts,
            "mod": mod,
            "health": health,
            "controls": {
                "install": {"supported": True},
                "uninstall": {"supported": bool(mod.get("ok") and mod.get("installed"))},
                "restart": self.restart_support(),
            },
            "log_tail": self._log_tail(runtime_dir() / LOG_NAME),
        }

    def install_mod(self) -> dict[str, Any]:
        """Install or update the carrier from the console; the paths stay in one place."""
        with self._mod_lock:
            try:
                return self.mod_manager.install()
            except Exception as exc:  # noqa: BLE001 - reported to the caller, not raised
                return {"ok": False, "reason": "install-failed", "error": str(exc)[:300]}

    def uninstall_mod(self) -> dict[str, Any]:
        with self._mod_lock:
            try:
                return self.mod_manager.uninstall()
            except Exception as exc:  # noqa: BLE001
                return {"ok": False, "reason": "uninstall-failed", "error": str(exc)[:300]}

    def restart_support(self) -> dict[str, Any]:
        """Whether the console may replace this process, and why not when it may not.

        Restarting is delegated to ``open-panel.ps1 -Restart``: that file owns the only
        copy of "stop the old instance, wait for its PID to disappear, then start a
        windowless one". A second implementation here would recreate the double-bind
        failure the port guard exists for.
        """
        from .watchdog import runtime_dir

        script = ROOT / "open-panel.ps1"
        log = str(runtime_dir() / "restart.log")
        frozen = bool(getattr(sys, "frozen", False))
        if os.name != "nt":
            return {"supported": False, "reason": "重启只支持 Windows", "log": log}
        if self.demo:
            return {"supported": False, "reason": "演示实例不支持面板重启", "log": log}
        server = _server
        if server is None:
            return {"supported": False, "reason": "当前进程没有持有 HTTP 端口", "log": log}
        host, port = server.server_address[:2]
        if str(host) not in ("127.0.0.1", "localhost"):
            return {"supported": False, "reason": "只有监听环回地址的实例能从面板重启", "log": log}
        if frozen:
            # The exe carries both the service and the helper. Any loopback port is
            # restartable because the helper is told which one to bring back.
            return {"supported": True, "reason": "", "mode": "exe", "log": log}
        if not script.is_file():
            return {"supported": False, "reason": "找不到 open-panel.ps1", "log": log}
        if int(port) != DEFAULT_PORT:
            return {
                "supported": False,
                "reason": f"只有标准端口 {DEFAULT_PORT} 的实例能从面板重启",
                "log": log,
            }
        return {"supported": True, "reason": "", "mode": "source", "log": log}

    def restart_backend(self) -> dict[str, Any]:
        """Ask ``open-panel.ps1`` to replace this process, without blocking the reply.

        The helper calls ``/api/quit`` on us, waits for this PID to leave the process
        table, then starts a new windowless service. Its output goes to a file: a
        pythonw child has no console, and a restart that fails silently is
        indistinguishable from one that never ran.
        """
        support = self.restart_support()
        if not support.get("supported"):
            return {"ok": False, "error": support.get("reason") or "当前实例不支持重启"}
        with self._restart_lock:
            now = time.time()
            if now - self._restart_requested_at < 30:
                return {"ok": False, "error": "重启已经请求过，请等待新实例接管端口"}
            self._restart_requested_at = now

        server = _server
        port = int(server.server_address[1]) if server else 0
        if support.get("mode") == "exe":
            # The frozen exe contains the helper too. It asks this process to quit,
            # waits for the PID to disappear, then starts `--service` again.
            argv = [
                sys.executable,
                "--restart-helper",
                str(os.getpid()),
                str(port),
                "demo" if self.demo else "live",
            ]
            cwd = str(Path(sys.executable).resolve().parent)
            helper = "CommandCodeQuota.exe --restart-helper"
            # The helper must unpack its own onefile copy; inheriting _PYI_* would make
            # it share this service's extraction directory, which disappears with us.
            restart_env: dict[str, str] | None = dict(os.environ)
            restart_env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        else:
            powershell = shutil.which("powershell.exe")
            if not powershell:
                fallback = Path(os.environ.get("SystemRoot", r"C:\Windows")) / (
                    "System32/WindowsPowerShell/v1.0/powershell.exe"
                )
                powershell = str(fallback) if fallback.is_file() else ""
            if not powershell:
                self._restart_requested_at = 0.0
                return {"ok": False, "error": "找不到 powershell.exe，无法重启后端"}
            argv = [
                powershell,
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ROOT / "open-panel.ps1"),
                "-BackendOnly",
                "-Restart",
            ]
            cwd = str(ROOT)
            helper = "open-panel.ps1 -BackendOnly -Restart"
            restart_env = None

        log_path = Path(str(support.get("log") or ""))
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("ab") as stream:
                subprocess.Popen(
                    argv,
                    cwd=cwd,
                    env=restart_env,
                    stdin=subprocess.DEVNULL,
                    stdout=stream,
                    stderr=stream,
                    creationflags=flags,
                    close_fds=True,
                )
        except OSError as exc:
            self._restart_requested_at = 0.0
            return {"ok": False, "error": f"无法启动重启助手：{exc}"}

        from .watchdog import LOG_NAME, file_logger, runtime_dir

        file_logger(runtime_dir() / LOG_NAME)(
            f"重启请求：{helper}（当前 pid={os.getpid()}，端口 {port}，日志 {log_path}）"
        )
        return {
            "ok": True,
            "restarting": True,
            "pid": os.getpid(),
            "helper": helper,
            "log": str(log_path),
        }

    @staticmethod
    def _log_tail(path: Path, lines: int = 40, max_bytes: int = 65536) -> list[str]:
        """Read the end of the log without loading a file that can grow for weeks."""
        try:
            with path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                handle.seek(max(0, handle.tell() - max_bytes))
                chunk = handle.read().decode("utf-8", errors="replace")
        except OSError:
            return []
        return [line for line in chunk.splitlines() if line.strip()][-lines:]

    def _load_initial_credential(self) -> None:
        if self.demo:
            self._snapshot = _demo_snapshot()
            self._key_source = "演示数据"
            self._next_refresh_at = _now_ms() + 60_000
            return

        cached = self.store.latest_snapshot()
        with self._lock:
            self._snapshot = cached

        detected_key, detected_source = detect_source()
        if detected_key and (detected_source or "").startswith("环境变量"):
            self._api_key = detected_key
            self._credential_mode = "api_key"
            self._key_source = detected_source or "环境变量"
            self._restore_browser_session()
            return

        saved_key = self.credential_store.load()
        if saved_key:
            self._api_key = saved_key
            self._credential_mode = "api_key"
            self._key_source = "本地加密凭据"
            self._restore_browser_session()
            return

        if detected_key:
            self._api_key = detected_key
            self._credential_mode = "api_key"
            self._key_source = detected_source or "本地配置文件"
            self._restore_browser_session()
            return

        self._restore_browser_session()

    def _restore_browser_session(self) -> bool:
        """Reuse the last captured browser session so a restart needs no Chrome.

        The session is kept alongside an API key because Command Code only
        exposes per-request usage records to a signed-in browser.
        """
        session = self.browser_session_store.load()
        if not session:
            return False
        cookie, user_agent = session
        with self._lock:
            self._browser_cookie = cookie
            self._browser_user_agent = user_agent
            if not self._api_key:
                self._credential_mode = "browser"
                self._key_source = "本地加密会话"
        return True

    def _persist_browser_session(self, cookie_header: str, user_agent: str) -> None:
        try:
            self.browser_session_store.save(cookie_header, user_agent)
        except OSError:
            pass

    def _drop_browser_session(self) -> None:
        with self._lock:
            self._browser_cookie = ""
            self._browser_user_agent = "Mozilla/5.0"
            if self._credential_mode == "browser":
                self._credential_mode = "none"
                self._key_source = "未配置"
        self.browser_session_store.delete()

    def _request_relogin(self) -> None:
        """Open the Command Code sign-in page at most once a minute."""
        callback = self._open_browser_callback
        if callback is None:
            return
        now = time.time()
        with self._lock:
            if now - self._relogin_requested_at < 60:
                return
            self._relogin_requested_at = now
        try:
            callback()
        except Exception:  # noqa: BLE001
            pass

    def set_stop_callback(self, callback: Any) -> None:
        self._stop_callback = callback

    def set_open_browser_callback(self, callback: Callable[[], Any]) -> None:
        self._open_browser_callback = callback

    def set_browser_session_reader(
        self,
        callback: Callable[[], list[dict[str, Any]] | None],
    ) -> None:
        self._browser_session_reader = callback

    def configured(self) -> bool:
        return self.demo or bool(self._api_key) or bool(self._browser_cookie)

    def masked_key(self) -> str:
        if self.demo:
            return "cc-*****DEMO"
        if self._credential_mode == "browser":
            return "Chrome 登录态"
        return mask_key(self._api_key or "")

    def state(self) -> dict[str, Any]:
        settings = self.store.get_settings()
        with self._lock:
            synced_at = self._usage_synced_at
            synced_count = self._usage_synced_count
            usage_error = self._usage_error
        bounds = self.store.usage_record_bounds()
        bucket_bounds = self.store.bucket_bounds()
        with self._lock:
            return {
                "configured": self.configured(),
                "snapshot": self._snapshot,
                "meta": {
                    "demo": self.demo,
                    "pid": os.getpid(),
                    "refreshing": self._refreshing,
                    "last_error": self._last_error,
                    "next_refresh_at": self._next_refresh_at,
                    "key_source": self._key_source,
                    "masked_key": self.masked_key(),
                    "credential_mode": self._credential_mode,
                    "browser_session_active": bool(self._browser_cookie),
                    "data_dir": self.data_dir,
                    # Which build owns this service: the onefile exe or a source checkout.
                    # The console shows it so "I launched the exe but the restart still
                    # called open-panel.ps1" is answerable instead of surprising.
                    "frozen": bool(getattr(sys, "frozen", False)),
                    "server_time": _now_ms(),
                    # The constant this *running process* holds. A payload whose version
                    # does not match the mounted widget is dropped by the widget, so a
                    # service left running across a version bump silently stops feeding
                    # the board - and looks like a rendering bug. --status compares this
                    # against the source on disk.
                    "widget_version": self.widget_version,
                    "api_base": settings.get("api_base", DEFAULT_SETTINGS["api_base"]),
                    "usage_synced_at": synced_at,
                    "usage_synced_count": synced_count,
                    "usage_error": usage_error,
                    "usage_records": bounds["count"],
                    "usage_oldest_ms": bounds["oldest_ms"],
                    "usage_newest_ms": bounds["newest_ms"],
                    "cache_buckets": bucket_bounds["count"],
                    "cache_oldest_ms": bucket_bounds["oldest_ms"],
                    "cache_newest_ms": bucket_bounds["newest_ms"],
                },
                "settings": settings,
            }

    def _upstream_usage_totals(self) -> dict[str, Any] | None:
        """Billing-period aggregate from the latest upstream snapshot.

        The API key can read ``/alpha/usage/summary`` even when no browser
        session is available, which is exactly the case where the local
        per-request store has nothing to show.
        """
        with self._lock:
            snapshot = self._snapshot or {}
        usage = snapshot.get("usage") or {}
        if not isinstance(usage, dict):
            return None
        requests = int(usage.get("total_count") or 0)
        if requests <= 0:
            return None
        tokens_in = int(usage.get("tokens_in") or 0)
        tokens_out = int(usage.get("tokens_out") or 0)
        return {
            "requests": requests,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_total": tokens_in + tokens_out,
            "cost_total": float(usage.get("total_cost") or 0.0),
            "average_cost": float(usage.get("average_cost") or 0.0),
            "cost_cache": 0.0,
            "completed": int(usage.get("completed_count") or 0),
            "failed": int(usage.get("failed_count") or 0),
            "success_rate": float(usage.get("success_rate") or 0.0),
            "cache_read": 0,
            "cache_write": 0,
            "cache_miss": 0,
            "hit_rate": 0.0,
            "detail_records": 0,
            "source": "upstream",
            "period": str(usage.get("period_basis") or "billing-period"),
        }

    def dashboard(self, range_key: str = "today") -> dict[str, Any]:
        valid = range_key if range_key in ("today", "7d", "30d", "all") else "today"
        record_totals = self.store.usage_totals(valid)
        bucket_totals = self.store.bucket_totals(valid)
        cache = self.store.cache_stats(valid)
        has_buckets = int(bucket_totals.get("requests") or 0) > 0

        # 聚合指标优先用上游聚合桶 (覆盖完整窗口); 无桶时回退本地明细
        totals = dict(bucket_totals if has_buckets else record_totals)
        totals["completed"] = record_totals.get("completed", 0)
        totals["failed"] = record_totals.get("failed", 0)
        totals["success_rate"] = record_totals.get("success_rate", 0.0)
        if not has_buckets:
            totals["cache_read"] = cache["cache_read"]
            totals["cache_write"] = cache["cache_write"]
            totals["cache_miss"] = cache["cache_miss"]
            totals["hit_rate"] = cache["hit_rate"]
            totals["cache_savings"] = cache["cache_savings"]
        totals["detail_records"] = record_totals.get("requests", 0)
        totals["source"] = "aggregate" if has_buckets else "records"
        if not has_buckets and not int(record_totals.get("requests") or 0):
            # Without a signed-in browser session there are no per-request
            # records at all, so fall back to the billing-period aggregate
            # that the API key can still read instead of showing zeros.
            upstream = self._upstream_usage_totals()
            if upstream:
                totals.update(upstream)

        models = self.store.model_stats(valid)
        cache_by_model = self.store.model_cache_stats(valid)
        for item in models:
            extra = cache_by_model.get(item["model"])
            if extra:
                item["cache_read"] = extra["cache_read"]
                item["cache_write"] = extra["cache_write"]
                item["cache_miss"] = extra["cache_miss"]
                item["hit_rate"] = extra["hit_rate"]
                if extra["tokens_in"]:
                    item["tokens_in"] = extra["tokens_in"]
                    item["tokens_out"] = extra["tokens_out"]
                    item["tokens_total"] = extra["tokens_in"] + extra["tokens_out"]
                if extra["cost_total"]:
                    item["cost_total"] = extra["cost_total"]
                    item["cost_cache"] = extra["cost_cache"]
            else:
                item["cache_read"] = 0
                item["cache_write"] = 0
                item["cache_miss"] = 0
                item["hit_rate"] = 0.0
        models.sort(key=lambda item: item.get("tokens_total", 0), reverse=True)

        return {
            "range": valid,
            "totals": totals,
            "cache": cache,
            "has_buckets": has_buckets,
            "models": models,
            "daily": self.store.daily_stats("30d" if valid == "today" else valid),
            "models_list": self.store.list_models(),
            "bounds": self.store.usage_record_bounds(),
            "cache_bounds": self.store.bucket_bounds(),
            "server_time": _now_ms(),
        }

    def usage_page(
        self,
        *,
        page: int,
        page_size: int,
        model: str | None,
        range_key: str,
    ) -> dict[str, Any]:
        records, total = self.store.usage_records_page(
            page=page,
            page_size=page_size,
            model=model,
            range_key=range_key,
        )
        return {
            "records": records,
            "total": total,
            "page": page,
            "page_size": page_size,
            "models": self.store.list_models(),
            "range": range_key,
        }

    def sync_usage_records(self) -> dict[str, Any]:
        """Pull the newest upstream usage records into the local store."""
        if self.demo:
            inserted = self.store.insert_usage_records(_demo_usage_records())
            bucket_count = self.store.insert_usage_buckets(_demo_usage_buckets())
            bounds = self.store.usage_record_bounds()
            with self._lock:
                self._usage_synced_at = _now_ms()
                self._usage_synced_count = bounds["count"]
                self._usage_error = None
            return {"ok": True, "inserted": inserted, "buckets": bucket_count, **bounds}

        with self._lock:
            cookie = self._browser_cookie
            user_agent = self._browser_user_agent
        if not cookie:
            return {"ok": False, "error": "usage-records-requires-browser-session"}

        settings = self.store.get_settings()
        try:
            records, meta = fetch_usage_records(
                cookie,
                user_agent=user_agent,
                api_base=str(settings.get("api_base") or DEFAULT_SETTINGS["api_base"]),
            )
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._usage_error = str(exc)
            if _is_auth_error(exc):
                self._drop_browser_session()
            raise

        inserted = self.store.insert_usage_records(records)
        bucket_count = 0
        try:
            buckets = fetch_usage_charts(
                cookie,
                user_agent=user_agent,
                api_base=str(settings.get("api_base") or DEFAULT_SETTINGS["api_base"]),
            )
            bucket_count = self.store.insert_usage_buckets(buckets)
        except Exception as exc:  # noqa: BLE001
            # 缓存桶是附加指标, 失败不应影响主记录同步
            with self._lock:
                self._usage_error = f"缓存同步失败: {exc}"
        bounds = self.store.usage_record_bounds()
        with self._lock:
            self._usage_synced_at = _now_ms()
            self._usage_synced_count = bounds["count"]
            if bucket_count or not self._usage_error:
                self._usage_error = None
        return {
            "ok": True,
            "inserted": inserted,
            "buckets": bucket_count,
            "fetched": meta.get("fetched", 0),
            "window": meta.get("window", {}),
            **bounds,
        }

    def record_local_usage(self, body: dict[str, Any]) -> dict[str, Any]:
        """Accept rows the carrier watched happen, and make them a rate source.

        This is M-4's write side: upstream only gives per-request records when a browser
        session exists, so without it `rates.basis` is structurally "none" and every
        per-second figure on the board is a dash. The carrier can see the request happen,
        so it reports duration and tokens and this method owns everything else about the
        row - status, entry_type, mode - because a caller over a loopback socket does not
        get to decide what the local vocabulary means (D-11).
        """
        rows = body.get("records")
        if not isinstance(rows, list) or not rows:
            return {"ok": False, "error": "records-must-be-a-non-empty-list", "inserted": 0}
        with self._lock:
            cookie = self._browser_cookie
        if cookie:
            # Upstream sync is the authoritative writer when it works; accepting both would
            # describe the same call twice and the rate would read double the real traffic.
            return {"ok": False, "error": "upstream-sync-active", "inserted": 0}
        now_ms = _now_ms()
        mode = "demo" if self.demo else "live"
        accepted = [
            record
            for record in (
                _local_usage_row(raw, mode=mode, now_ms=now_ms)
                for raw in rows[:LOCAL_USAGE_MAX_ROWS]
            )
            if record
        ]
        if not accepted:
            return {"ok": False, "error": "no-usable-rows", "inserted": 0, "received": len(rows)}
        inserted = self.store.insert_usage_records(accepted)
        return {
            "ok": True,
            "received": len(rows),
            "accepted": len(accepted),
            "inserted": inserted,
            "mode": mode,
            **self.store.usage_record_bounds(),
        }

    def record_focus(self, body: dict[str, Any]) -> dict[str, Any]:
        """Remember which conversation the host has on screen, for the HUD only.

        The mod is the only thing that can see the focused chat id. It posts a small
        heartbeat while that chat stays active; the context numbers come from the host's
        own ``getContextUsage()`` rather than being recomputed here. A missing context is
        still a useful focus record because the HUD can then show that chat's cost from
        ``conversations``.
        """
        if body.get("clear") is True:
            with self._lock:
                self._focus = None
            return {"ok": True, "cleared": True}

        session_id = _clean_label(body.get("session_id"), 64)
        if not session_id or not LOCAL_USAGE_SESSION.match(session_id):
            return {"ok": False, "error": "session-id-invalid"}

        context = body.get("context")
        context = context if isinstance(context, dict) else {}
        tokens = _int_in_range(context.get("tokens"), 0, FOCUS_MAX_TOKENS)
        window = _int_in_range(context.get("window"), 0, FOCUS_MAX_TOKENS)
        if window == 0:
            window = None
        percent = _float_or_none(context.get("percent"))
        if percent is not None and not 0 <= percent <= 100:
            percent = None
        if percent is None and tokens is not None and window:
            percent = tokens / window * 100.0

        focus = {
            "session_id": session_id,
            "context_percent": round(percent, 1) if percent is not None else None,
            "context_tokens": tokens,
            "context_window": window,
            "at": _now_ms(),
        }
        with self._lock:
            self._focus = focus
        return {"ok": True, "focus": dict(focus)}

    def focus(self) -> dict[str, Any] | None:
        """The freshest focus record, or None once the mod has stopped heartbeating."""
        with self._lock:
            focus = dict(self._focus) if self._focus else None
        if not focus:
            return None
        if _now_ms() - int(focus.get("at") or 0) > FOCUS_STALE_MS:
            return None
        return focus

    def live(self, *, since_ms: int = 0) -> dict[str, Any]:
        """One lightweight poll: freshness, quota curve, throughput, new rows.

        Deliberately reads only local SQLite plus the in-memory snapshot, so the
        browser can poll it aggressively without reaching upstream.
        """
        now = _now_ms()
        fresh = self._freshness(now=now)
        with self._lock:
            snapshot = self._snapshot or {}

        burn_points = self.store.history_window(now - LIVE_BURN_LOOKBACK_MS)
        windows = snapshot.get("windows") or {}
        projections: dict[str, Any] = {}
        for kind, used_key, cap_key in BURN_COLUMNS:
            burn = _burn_sample(burn_points, used_key, cap_key, span_ms=LIVE_BURN_SPAN_MS)
            projections[kind] = _projection(windows.get(kind) or {}, burn, now)

        # The fallback throughput reads the whole retained ledger, not a trailing
        # half hour: a chip that goes blank because the account sat idle for forty
        # minutes reads as a broken meter, and the number it last showed was real.
        # Per-conversation pace still comes from `conversation_digest()` and outranks
        # this - `rates.window_ms = 0` is how the payload says "unbounded".
        rates = _activity_rates(self.store.usage_activity())
        # Cache hit rate comes from the aggregate buckets rather than the record
        # sample, and both the HTTP endpoint and the injected readout read it
        # from here so they cannot drift apart. An empty sample answers None:
        # a 0.0% hit rate is a measurement, absence is not (spec D-2).
        cache = self.store.cache_stats("today")
        rates["hit_rate_pct"] = (
            round(float(cache.get("hit_rate") or 0.0), 2) if cache.get("tokens_in") else None
        )
        rates["cache_basis"] = "buckets" if cache.get("tokens_in") else None
        rates["cache_window"] = "today" if cache.get("tokens_in") else None
        if rates["hit_rate_pct"] is None:
            # The buckets only fill from the browser-session leg, so an api-key credential left
            # this chip a permanent dash while every transcript entry recorded
            # `cacheReadTokens`. Same share, same pool - `cache_read / (input + cache_read)` is
            # how the widget already reads one thread's cache, and the bucket table's
            # `cache_read / tokens_in` where its `tokens_in` is the whole prompt.
            #
            # Today first, then a week: at 00:30 the day holds no calls yet, and a chip that
            # dashes for the first half of every day is not measuring anything either. The
            # window travels with the number and the readout puts it in the tooltip, so the
            # wider slice is stated rather than smuggled in (D-11/D-12).
            for window_key in ("today", "7d"):
                since = self.store.usage_range_ms(window_key)
                totals = self.store.conversation_cache_totals(since)
                prompt = totals["tokens_in"] + totals["cache_read"]
                if prompt > 0:
                    rates["hit_rate_pct"] = round(totals["cache_read"] / prompt * 100.0, 2)
                    rates["cache_basis"] = "transcripts"
                    rates["cache_window"] = window_key
                    break

        records, new_count = self.store.usage_records_newer_than(
            max(0, int(since_ms)),
            limit=25,
        )
        monthly = windows.get("monthly") or {}
        return {
            "server_time": now,
            # The host's own overview carries no monthly ceiling, so the plan
            # cap travels alongside the remaining credits to keep the meter
            # honest instead of drawing a bar from an invented denominator.
            "monthly": {
                "cap": _float_or_none(monthly.get("cap")),
                "remaining": _float_or_none(monthly.get("remaining")),
                "reset_at": int(monthly.get("reset_at") or 0),
            },
            "fresh": fresh,
            "mode": "demo" if self.demo else "live",
            "windows": _display_windows(windows),
            "rates": rates,
            "projections": projections,
            "host": {"theme": self.host_theme},
            "stream": {
                "new_count": new_count,
                "watermark_ms": int(self.store.usage_record_bounds()["newest_ms"] or 0),
                "records": records,
            },
        }

    def history(self, *, hours: int = 24, limit: int = 480) -> dict[str, Any]:
        return {
            "points": self.store.history(hours=hours, limit=limit),
            "recent": self.store.recent(10),
        }

    def save_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        clean: dict[str, Any] = {}
        if "refresh_seconds" in values:
            try:
                clean["refresh_seconds"] = max(
                    30, min(3600, int(values["refresh_seconds"]))
                )
            except (TypeError, ValueError):
                pass
        if "history_retention_days" in values:
            try:
                clean["history_retention_days"] = max(
                    1, min(365, int(values["history_retention_days"]))
                )
            except (TypeError, ValueError):
                pass
        if "api_base" in values:
            text = str(values["api_base"]).strip().rstrip("/")
            if text.startswith("https://") or text.startswith("http://"):
                clean["api_base"] = text
        if "currency" in values:
            currency = str(values["currency"]).strip().upper()
            if currency in {"USD", "CNY"}:
                clean["currency"] = currency
        if "usd_to_cny" in values:
            try:
                rate = float(values["usd_to_cny"])
            except (TypeError, ValueError):
                rate = None
            if rate is not None and 0.1 <= rate <= 20:
                clean["usd_to_cny"] = round(rate, 4)
        if "theme_mode" in values:
            mode = str(values["theme_mode"]).strip().lower()
            if mode in system_theme.MODES:
                clean["theme_mode"] = mode
        return self.store.save_settings(clean)

    def set_key(self, api_key: str, *, remember: bool = True) -> dict[str, Any]:
        key = validate_key(api_key)
        settings = self.store.get_settings()
        snapshot = fetch_snapshot(
            key,
            api_base=str(settings.get("api_base") or DEFAULT_SETTINGS["api_base"]),
        )
        if remember:
            self.credential_store.save(key)
        else:
            self.credential_store.delete()
        with self._lock:
            self._api_key = key
            self._credential_mode = "api_key"
            self._key_source = "本地加密凭据" if remember else "本次运行"
            self._snapshot = snapshot.to_dict()
            self._last_error = None
            self._next_refresh_at = _now_ms() + int(settings["refresh_seconds"]) * 1000
        self.store.save_snapshot(snapshot.to_dict())
        return self.state()

    def clear_key(self) -> dict[str, Any]:
        self.credential_store.delete()
        self.browser_session_store.delete()
        with self._lock:
            self._api_key = None
            self._browser_cookie = ""
            self._credential_mode = "none"
            self._key_source = "未配置"
            self._last_error = None
            self._next_refresh_at = 0
        return self.state()

    def detect_credentials(self) -> dict[str, Any]:
        key, source = detect_source()
        if key:
            return self.set_key(key, remember=False)
        if self._browser_session_reader:
            cookies = self._browser_session_reader()
            if cookies:
                return self.set_browser_session(cookies)
        raise CredentialError("没有检测到 API Key 或 Chrome 登录态。")

    def set_browser_session(
        self,
        cookies: list[dict[str, Any]],
        *,
        user_agent: str = "Mozilla/5.0",
        persist: bool = True,
        replace_api_key: bool = False,
    ) -> dict[str, Any]:
        pairs: list[str] = []
        for cookie in cookies:
            name = str(cookie.get("name") or "").strip()
            value = str(cookie.get("value") or "")
            if not name or not value:
                continue
            domain = str(cookie.get("domain") or "")
            if "commandcode.ai" not in domain:
                continue
            pairs.append(f"{name}={value}")
        if not pairs:
            raise CredentialError("Chrome 当前没有可用的 Command Code 登录 Cookie。")
        cookie_header = "; ".join(dict.fromkeys(pairs))
        settings = self.store.get_settings()
        snapshot = fetch_browser_snapshot(
            cookie_header,
            user_agent=user_agent or "Mozilla/5.0",
            api_base=str(settings.get("api_base") or DEFAULT_SETTINGS["api_base"]),
        )
        payload = snapshot.to_dict()
        with self._lock:
            self._browser_cookie = cookie_header
            self._browser_user_agent = user_agent or "Mozilla/5.0"
            # A long-lived API key stays the primary credential; the browser
            # session is only attached for per-request usage records.
            if replace_api_key or not self._api_key:
                self._credential_mode = "browser"
                self._key_source = "本机 Chrome 登录态"
            self._snapshot = payload
            self._last_error = None
            self._next_refresh_at = _now_ms() + int(settings["refresh_seconds"]) * 1000
        self.store.save_snapshot(payload)
        if persist:
            self._persist_browser_session(cookie_header, user_agent or "Mozilla/5.0")
        try:
            self.sync_usage_records()
        except Exception:
            pass
        return self.state()

    def _wait_for_refresh(self) -> None:
        while True:
            with self._lock:
                refreshing = self._refreshing
            if not refreshing:
                return
            time.sleep(0.05)

    def refresh(self, *, force: bool = False) -> dict[str, Any]:
        if self.demo:
            snapshot = _demo_snapshot()
            with self._lock:
                self._snapshot = snapshot
                self._last_error = None
                self._next_refresh_at = _now_ms() + int(
                    self.store.get_settings()["refresh_seconds"]
                ) * 1000
            self.store.save_snapshot(snapshot)
            return self.state()

        wait_for_active = False
        with self._lock:
            if self._refreshing:
                wait_for_active = True
            elif self._credential_mode == "browser" and not self._browser_cookie:
                raise CredentialError("Chrome 登录态不可用，请重新打开浏览器。")
            elif self._credential_mode != "browser" and not self._api_key:
                raise CredentialError("尚未配置 Command Code API Key。")
            else:
                self._refreshing = True

        if wait_for_active:
            self._wait_for_refresh()
            return self.state()

        try:
            settings = self.store.get_settings()
            snapshot = fetch_snapshot(
                self._api_key or "",
                api_base=str(settings.get("api_base") or DEFAULT_SETTINGS["api_base"]),
            ) if self._credential_mode != "browser" else fetch_browser_snapshot(
                self._browser_cookie,
                user_agent=self._browser_user_agent,
                api_base=str(settings.get("api_base") or DEFAULT_SETTINGS["api_base"]),
            )
            payload = snapshot.to_dict()
            with self._lock:
                self._snapshot = payload
                self._last_error = None
            self.store.save_snapshot(payload)
            try:
                self.sync_usage_records()
            except Exception:
                pass
            return self.state()
        except Exception as exc:  # noqa: BLE001
            with self._lock:
                self._last_error = str(exc)
                mode = self._credential_mode
            if mode == "browser" and _is_auth_error(exc):
                self._drop_browser_session()
                self._request_relogin()
            raise
        finally:
            with self._lock:
                self._refreshing = False
                interval = int(self.store.get_settings()["refresh_seconds"])
                self._next_refresh_at = _now_ms() + interval * 1000

    def scan_conversations(self, *, force: bool = False) -> dict[str, Any]:
        """Fold the host's transcripts into per-conversation totals.

        Independent of credentials on purpose: the transcripts are on this disk whether or
        not the billing API is reachable, and "what did that past conversation cost" must
        not depend on a session that expired. The scan re-reads only files whose size or
        mtime moved, so the steady-state cost is one stat() per conversation.
        """
        from . import transcripts

        now = time.time()
        with self._lock:
            recent = now - self._conversations_at < CONVERSATION_SCAN_SECONDS
        if recent and not force:
            # `deferred`, not `skipped`: the scan result already reports how many files it
            # skipped because they had not changed, and reusing that word for "we did not
            # even look" makes the two indistinguishable to the panel.
            return {**self._conversations_last, "deferred": True}
        try:
            result = transcripts.scan(self.store, force=force)
        except Exception as exc:  # noqa: BLE001 - a broken transcript must not take the loop with it
            result = {"ok": False, "error": str(exc)[:200], "changed": 0}
        with self._lock:
            self._conversations_at = now
            self._conversations_last = result
        return result

    def conversation_digest(
        self, limit: int = CONVERSATION_PUSH_LIMIT
    ) -> dict[str, dict[str, Any]]:
        """Per-conversation totals for the readout, keyed by conversation id - values only.

        The board cannot ask for this: the host's page CSP pins `connect-src 'self'`, so the
        only route from this database to the readout is the payload the carrier already pushes.
        The transcripts know what a conversation cost even when the running host process never
        watched it, which is exactly the case `sessionStats` cannot answer (D-13).

        Bounded on purpose: this map is serialised into a `__ccqUpdate(...)` call on the host's
        main thread on every push, so only the most recent `limit` conversations travel, and
        nothing but numbers does - no titles, paths or message content.
        """
        digest: dict[str, dict[str, Any]] = {}
        activity = self.store.usage_activity_by_session()
        for row in self.store.conversation_usage_list(limit=limit):
            session_id = str(row.get("session_id") or "")
            if not session_id:
                continue
            entry: dict[str, float] = {
                "tokens": int(row.get("tokens_in") or 0) + int(row.get("tokens_out") or 0),
                "requests": int(row.get("requests") or 0),
                # The two halves of the cache share, not the ratio: a chip that switches
                # conversations has to recompute over this row, and a pre-divided number
                # could not be reconciled with the account-wide one.
                "cache_read": int(row.get("cache_read") or 0),
                "input": int(row.get("tokens_in") or 0),
                # Per-conversation cost, straight from the transcript's own `costUsd`. This is
                # dollars, not credits - credits have no per-conversation attribution at all,
                # which is why the `c/m` chip stays on the account pool.
                "cost": round(float(row.get("cost_usd") or 0.0), 6),
            }
            measured = activity.get(session_id)
            if measured:
                # Timed by the carrier around the request itself: the only honest per-chat
                # denominator there is. Absent means never measured, never "measured as zero".
                entry["out"] = int(measured["tokens_out"])
                entry["active_ms"] = int(measured["duration_ms"])
                activity.pop(session_id)
            digest[session_id] = entry
        # A conversation the carrier has timed but the scanner has not read yet still gets a
        # row: its measured pace is knowable from the records alone, and dropping it here
        # would make the newest chat on the machine the one conversation with no reading.
        # Only the fields the records actually support - no `tokens`, no `cost`: those would
        # read as a measured zero rather than as not yet known (D-2).
        for session_id, measured in activity.items():
            digest[session_id] = {
                "requests": int(measured["requests"]),
                "out": int(measured["tokens_out"]),
                "active_ms": int(measured["duration_ms"]),
            }
        return digest

    def conversations(
        self,
        *,
        range_key: str = "all",
        project: str = "",
        limit: int = 60,
    ) -> dict[str, Any]:
        """The per-conversation table for the panel, with the totals it was built from."""
        since = None if range_key == "all" else self.store.usage_range_ms(range_key)
        rows = self.store.conversation_usage_list(
            limit=limit, since_ms=since, project=project or None
        )
        with self._lock:
            last = dict(self._conversations_last)
        return {
            "ok": True,
            "conversations": rows,
            "projects": self.store.conversation_projects(),
            "totals": self.store.conversation_usage_bounds(),
            "range": range_key,
            "scan": last,
        }

    def usage_history(self, *, range_key: str = "30d") -> dict[str, Any]:
        """Per-day local usage, folded from transcripts; no credential is involved.

        Deliberately separate from dashboard(): that one answers the billing API's
        question and falls back to its aggregate. This one answers "what does this
        machine's own log say", and the two are never added together.
        """
        valid = range_key if range_key in ("today", "7d", "30d", "90d", "all") else "30d"
        summary = self.store.usage_ledger_summary(since_ms=self.store.usage_range_ms(valid))
        conversations = self.store.conversation_usage_bounds()
        with self._lock:
            last = dict(self._conversations_last)
        remaining = max(0, int(last.get("pending") or 0) - int(last.get("changed") or 0))
        return {
            "ok": True,
            "range": valid,
            "source": "local-transcripts",
            "models": summary["models"],
            "days": summary["days"],
            "totals": summary["totals"],
            "unknown": summary["unknown"],
            "bounds": summary["bounds"],
            "conversations": int(conversations["conversations"]),
            "scanned_at": int(conversations["scanned_at"]),
            "ledger_backfill_remaining": remaining,
            "scan_ms": int(last.get("scan_ms") or 0),
        }

    def _scan_conversations_safely(self) -> None:
        try:
            self.scan_conversations()
        except Exception:  # noqa: BLE001 - diagnostics only; the scan reports its own errors
            pass

    def ensure_fresh(self) -> None:
        if not self.configured():
            return
        settings = self.store.get_settings()
        interval_ms = int(settings["refresh_seconds"]) * 1000
        with self._lock:
            fetched_at = int((self._snapshot or {}).get("fetched_at") or 0)
            stale = _now_ms() - fetched_at >= interval_ms
            refreshing = self._refreshing
        if stale and not refreshing:
            threading.Thread(
                target=self._refresh_safely,
                daemon=True,
                name="ccq-refresh",
            ).start()

    def _refresh_safely(self) -> None:
        try:
            self.refresh(force=True)
        except Exception:
            pass

    def start_background(self) -> None:
        if self._background_thread and self._background_thread.is_alive():
            return

        def loop() -> None:
            # The transcripts sit on this disk whether or not a credential works, so the
            # per-conversation scan runs outside ensure_fresh()'s configured() gate. It
            # throttles itself; a tick that is not due returns immediately.
            self._scan_conversations_safely()
            if self.configured():
                self._refresh_safely()
            while not self._stop_event.wait(5.0):
                self._scan_conversations_safely()
                self.ensure_fresh()

        self._background_thread = threading.Thread(
            target=loop,
            daemon=True,
            name="ccq-background",
        )
        self._background_thread.start()
        self.opencode.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.opencode.stop()
        thread = self._background_thread
        if thread and thread.is_alive():
            thread.join(timeout=2)
        self.store.close()

    def request_stop(self) -> None:
        """Shut the service down, whether or not a host installed a callback.

        The service owns the stop flag. Only Chrome mode ever supplied a callback,
        so on the plain --serve path /api/quit answered {"ok":true} while nothing
        stopped - the process kept holding the port and the injection lock.
        """
        self._stop_event.set()
        if self._stop_callback:
            self._stop_callback()


def _read_widget_version() -> str:
    """The version stamped in ``widget.js`` itself, read once when a service starts.

    There used to be a second copy of this number hand-written in the DevTools module,
    and the two drifted apart often enough to be a standing rule: read it from the
    source the board is built from, never from a constant someone has to remember.
    """
    from .mod_install import widget_version

    try:
        return str(widget_version())
    except Exception:  # noqa: BLE001 - an unreadable source is a state, not a crash
        return ""


def build_payload(service: QuotaService) -> dict[str, Any]:
    """Reuse the live endpoint's maths so the board needs no computation of its own.

    The native mod polls ``/api/payload`` for exactly this shape, so it has one author.
    """
    live = service.live()
    fresh = live.get("fresh") or {}
    return {
        # The tag still identifies the browser preview's version for diagnostics;
        # the native mod no longer discards a payload when it differs.
        "version": service.widget_version,
        # Synthetic and real numbers must never be indistinguishable on the host:
        # a demo payload that silently replaces a live one is how a 70-credit
        # synthetic pool ended up read as the account's real ceiling.
        "mode": live.get("mode") or ("demo" if service.demo else "live"),
        "server_time": live.get("server_time"),
        "host": live.get("host") or {},
        "rates": live.get("rates") or {},
        # 5h/weekly/monthly in one place: the native widget draws all three, and
        # monthly stays for the older browser preview and any legacy consumer.
        "windows": live.get("windows") or {},
        "projections": live.get("projections") or {},
        "monthly": live.get("monthly") or {},
        # Values keyed by conversation id: the readout's own route to "what did this
        # conversation cost" when the host's counters are empty because the calls happened
        # before this process saw them (D-13).
        "conversations": service.conversation_digest(),
        # Which chat the host has on screen, plus the context occupancy it reports. None
        # when no mod has reported one recently - the HUD draws a dash, never a guess.
        "focus": service.focus(),
        "fresh": {
            "state": fresh.get("state"),
            "age_ms": fresh.get("age_ms"),
            "last_error": fresh.get("last_error"),
        },
    }


class PortInUseError(RuntimeError):
    """Another instance already serves this port - refuse to share it."""


class QuotaHTTPServer(ThreadingHTTPServer):
    # No SO_REUSEADDR. On Windows that flag lets a second process bind the *same*
    # port and leaves the kernel to decide which one answers - which is exactly how a
    # stale instance kept serving v19 payloads to a board that had mounted v20 and was
    # therefore dropping every push. A busy port has to fail loudly instead.
    allow_reuse_address = False

    def __init__(self, address: tuple[str, int], service: QuotaService) -> None:
        super().__init__(address, QuotaHandler)
        self.service = service


def _resource_path(relative: str) -> Path:
    return Path(__file__).resolve().parent / "web" / relative


def _json_response(
    handler: BaseHTTPRequestHandler,
    data: Any,
    *,
    status: int = 200,
) -> None:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _static_response(handler: BaseHTTPRequestHandler, relative: str) -> None:
    relative = relative.lstrip("/") or "index.html"
    parts = Path(relative).parts
    if ".." in parts:
        handler.send_error(403)
        return
    path = _resource_path(relative)
    if not path.is_file():
        handler.send_error(404)
        return
    content_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
    if relative.replace("\\", "/").endswith("index.html"):
        body = _index_html(handler).encode("utf-8")
        content_type = "text/html; charset=utf-8"
    else:
        body = path.read_bytes()
    handler.send_response(200)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-cache")
    handler.end_headers()
    handler.wfile.write(body)


def _index_html(handler: BaseHTTPRequestHandler) -> str:
    """The dashboard, with the pre-window theme already decided server-side.

    Doing it here rather than in a script means the very first style calculation already
    has the operator's theme, even before ``app.js`` loads. Manual modes come from the
    settings table; "system" comes from the same registry read the panel uses.
    """
    html = _resource_path("index.html").read_text(encoding="utf-8")
    service = getattr(handler.server, "service", None)
    theme = service.theme() if service is not None else system_theme.resolve("system")
    html = re.sub(
        r"<html\b[^>]*>",
        '<html lang="zh-CN" data-theme="{}" data-theme-mode="{}">'.format(
            theme["effective"], theme["mode"]
        ),
        html,
        count=1,
    )
    color = "#14121a" if theme["effective"] == "dark" else "#7c5cf6"
    return re.sub(
        r'<meta name="theme-color" content="[^"]*">',
        f'<meta name="theme-color" content="{color}">',
        html,
        count=1,
    )


def _read_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    try:
        length = int(handler.headers.get("Content-Length") or 0)
    except ValueError:
        return {}
    if length <= 0 or length > 1_000_000:
        return {}
    try:
        value = json.loads(handler.rfile.read(length).decode("utf-8", errors="replace"))
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


class QuotaHandler(BaseHTTPRequestHandler):
    server_version = "CommandCodeQuota/0.1"

    @property
    def service(self) -> QuotaService:
        return self.server.service  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args: Any) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        if parsed.path.startswith("/api/"):
            self._handle_api("GET", parsed.path, query)
            return
        _static_response(self, "index.html" if parsed.path == "/" else parsed.path)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        self._handle_api("POST", parsed.path, parse_qs(parsed.query))

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        self._handle_api("PUT", parsed.path, parse_qs(parsed.query))

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        self._handle_api("DELETE", parsed.path, parse_qs(parsed.query))

    def _handle_api(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
    ) -> None:
        try:
            self._dispatch_api(method, path, query)
        except CredentialError as exc:
            _json_response(self, {"ok": False, "error": str(exc)}, status=400)
        except CommandCodeAPIError as exc:
            _json_response(
                self,
                {"ok": False, "error": str(exc), "code": exc.code, "status": exc.status},
                status=exc.status if exc.status in (400, 401, 403, 429) else 502,
            )
        except Exception as exc:  # noqa: BLE001
            _json_response(self, {"ok": False, "error": str(exc)}, status=500)

    def _dispatch_api(
        self,
        method: str,
        path: str,
        query: dict[str, list[str]],
    ) -> None:
        if path == "/api/version" and method == "GET":
            _json_response(self, {"version": __version__})
            return

        if path == "/api/theme" and method == "GET":
            _json_response(self, self.service.theme())
            return

        if path == "/api/opencode" and method == "GET":
            _json_response(self, self.service.opencode_snapshot())
            return

        if path == "/api/state" and method == "GET":
            _json_response(self, self.service.state())
            return

        if path == "/api/backend" and method == "GET":
            _json_response(self, self.service.backend_status())
            return

        if path in ("/api/mod/install", "/api/mod/uninstall") and method == "POST":
            # A local page could form-post this endpoint without reading the reply.
            # Requiring a JSON body turns that into a 400: a cross-site form cannot set
            # application/json, and the console's fetch() sends this field explicitly.
            if _read_body(self).get("confirm") is not True:
                _json_response(
                    self, {"ok": False, "error": "改动插件目录前需要确认。"}, status=400
                )
                return
            if path.endswith("/install"):
                result = self.service.install_mod()
            else:
                result = self.service.uninstall_mod()
            payload = dict(result)
            if not payload.get("ok"):
                payload.setdefault("error", _mod_reason_text(payload.get("reason")))
            payload["status"] = self.service.backend_status()
            _json_response(self, payload, status=200 if payload.get("ok") else 409)
            return

        if path == "/api/backend/restart" and method == "POST":
            if _read_body(self).get("confirm") is not True:
                _json_response(self, {"ok": False, "error": "重启后端前需要确认。"}, status=400)
                return
            result = self.service.restart_backend()
            _json_response(self, result, status=200 if result.get("ok") else 409)
            return

        if path == "/api/snapshot" and method == "GET":
            _json_response(self, self.service.state())
            return

        if path == "/api/history" and method == "GET":
            try:
                hours = max(1, min(168, int(query.get("hours", ["24"])[0])))
            except ValueError:
                hours = 24
            _json_response(self, self.service.history(hours=hours))
            return

        if path == "/api/live" and method == "GET":
            try:
                since_ms = max(0, int((query.get("since") or ["0"])[0]))
            except ValueError:
                since_ms = 0
            _json_response(self, self.service.live(since_ms=since_ms))
            return

        if path == "/api/payload" and method == "GET":
            # The native mod polls this rather than /api/live so the readout's payload
            # shape keeps exactly one author: a second field-by-field mapping written
            # in TypeScript is how the two eventually stop matching.
            _json_response(self, build_payload(self.service))
            return

        if path == "/api/focus" and method == "POST":
            # The mod's heartbeat is fire-and-forget: an invalid body is a 200 with a
            # reason, not a transport error it would retry for the life of the chat.
            _json_response(self, self.service.record_focus(_read_body(self)))
            return

        if path == "/api/dashboard" and method == "GET":
            range_key = (query.get("range") or ["today"])[0]
            _json_response(self, self.service.dashboard(range_key))
            return

        if path == "/api/usage/records" and method == "GET":
            try:
                page = max(1, int(query.get("page", ["1"])[0]))
            except ValueError:
                page = 1
            try:
                page_size = max(1, min(200, int(query.get("page_size", ["20"])[0])))
            except ValueError:
                page_size = 20
            model = (query.get("model") or [""])[0] or None
            range_key = (query.get("range") or ["today"])[0]
            _json_response(
                self,
                self.service.usage_page(
                    page=page,
                    page_size=page_size,
                    model=model,
                    range_key=range_key,
                ),
            )
            return

        if path == "/api/usage/sync" and method == "POST":
            result = self.service.sync_usage_records()
            _json_response(self, {"ok": True, **result})
            return

        if path == "/api/usage/local" and method == "POST":
            # The carrier's write path (M-4). Answered with 200 even when it refuses the
            # body: the caller is a fire-and-forget observer inside the user's host, and a
            # reason in the JSON is something it can log instead of an exception to retry.
            result = self.service.record_local_usage(_read_body(self))
            _json_response(self, result)
            return

        if path == "/api/usage/history" and method == "GET":
            # Local transcripts, not the billing API: this route answers without a key.
            range_key = (query.get("range") or ["30d"])[0]
            _json_response(self, self.service.usage_history(range_key=range_key))
            return

        if path == "/api/conversations" and method == "GET":
            range_key = (query.get("range") or ["all"])[0]
            project = (query.get("project") or [""])[0]
            try:
                limit = max(1, min(200, int((query.get("limit") or ["60"])[0])))
            except ValueError:
                limit = 60
            _json_response(
                self,
                self.service.conversations(range_key=range_key, project=project, limit=limit),
            )
            return

        if path == "/api/conversations/scan" and method == "POST":
            # The panel's "重新计算": the scan is incremental, so forcing it after the user
            # just finished a conversation costs the bytes of that one transcript.
            _json_response(self, self.service.scan_conversations(force=True))
            return

        if path == "/api/refresh" and method == "POST":
            state = self.service.refresh(force=True)
            _json_response(self, {"ok": True, **state})
            return

        if path == "/api/credentials" and method == "POST":
            body = _read_body(self)
            key = str(body.get("api_key") or "")
            remember = body.get("remember", True) is not False
            state = self.service.set_key(key, remember=remember)
            _json_response(self, {"ok": True, **state})
            return

        if path == "/api/credentials" and method == "DELETE":
            _json_response(self, {"ok": True, **self.service.clear_key()})
            return

        if path == "/api/credentials/detect" and method == "POST":
            state = self.service.detect_credentials()
            _json_response(self, {"ok": True, **state})
            return

        if path == "/api/browser-session" and method == "POST":
            body = _read_body(self)
            cookies = body.get("cookies")
            if not isinstance(cookies, list):
                raise CredentialError("浏览器会话数据格式不正确。")
            state = self.service.set_browser_session(
                cookies,
                user_agent=str(body.get("user_agent") or "Mozilla/5.0"),
                replace_api_key=True,
            )
            _json_response(self, {"ok": True, **state})
            return

        if path == "/api/settings" and method == "GET":
            _json_response(self, self.service.store.get_settings())
            return

        if path == "/api/settings" and method == "PUT":
            body = _read_body(self)
            _json_response(self, self.service.save_settings(body))
            return

        if path == "/api/open-usage" and method == "POST":
            snapshot = self.service.state().get("snapshot") or {}
            url = str(snapshot.get("studio_url") or "https://commandcode.ai/settings/usage")
            webbrowser.open(url)
            _json_response(self, {"ok": True, "url": url})
            return

        if path == "/api/open-login" and method == "POST":
            if self.service._open_browser_callback:
                self.service._open_browser_callback()
            _json_response(self, {"ok": True})
            return

        if path == "/api/quit" and method == "POST":
            _json_response(self, {"ok": True})
            threading.Thread(
                target=self.service.request_stop,
                daemon=True,
                name="ccq-quit",
            ).start()
            return

        _json_response(self, {"ok": False, "error": "not found"}, status=404)


_server: QuotaHTTPServer | None = None
_server_thread: threading.Thread | None = None


def start_server(
    *,
    host: str = "127.0.0.1",
    port: int = 0,
    service: QuotaService,
) -> tuple[str, int]:
    global _server, _server_thread
    try:
        _server = QuotaHTTPServer((host, port), service)
    except OSError as exc:
        _server = None
        raise PortInUseError(f"{host}:{port} 已被另一个实例占用") from exc
    _server_thread = threading.Thread(
        target=_server.serve_forever,
        daemon=True,
        name="ccq-http",
    )
    _server_thread.start()
    bound_host, bound_port = _server.server_address[:2]
    return str(bound_host), int(bound_port)


def stop_server() -> None:
    global _server, _server_thread
    if _server:
        _server.shutdown()
        _server.server_close()
        _server = None
    if _server_thread and _server_thread.is_alive():
        _server_thread.join(timeout=2)
        _server_thread = None


def run_foreground(*, host: str, port: int, demo: bool) -> None:
    service = QuotaService(demo=demo)
    # Started by pythonw, so nothing printed here would be seen by anyone. The log the
    # panel tails is the only trace a headless service is allowed to leave.
    from .watchdog import LOG_NAME, file_logger, runtime_dir

    log = file_logger(runtime_dir() / LOG_NAME)
    try:
        bound_host, bound_port = start_server(host=host, port=port, service=service)
    except PortInUseError as exc:
        service.stop()
        log(f"启动失败：{exc}")
        print(
            f"{exc}。先跑 entry.py --status 看是谁在服务，或用 CommandCodeQuota.exe / "
            "open-panel.ps1 -Restart 重启那一份；"
            "不要再起第二个：两个实例同时监听会让请求落到谁身上由内核决定，"
            "上一轮就是这样把旧版本载荷推给了新版本看板。",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(2) from exc
    service.start_background()
    log(
        f"服务启动：pid={os.getpid()} mode={'demo' if demo else 'live'} "
        f"url=http://{bound_host}:{bound_port}/ widget={service.widget_version or '?'}"
    )
    print(f"Command Code Quota: http://{bound_host}:{bound_port}/", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    try:
        # /api/quit sets the stop flag; sleeping forever in this loop would keep the
        # process alive holding the port.
        while not service.stop_event.is_set():
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        log("服务退出。")
        stop_server()
        service.stop()
