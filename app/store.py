"""SQLite persistence for snapshots and settings."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


# The project was called GOAT Gauge before 2026-10-14. Environment variables are
# external state: a user or a script that sets the old name must not silently get
# the default directory instead, so the old prefix keeps working for one cycle.
ENV_PREFIX = "COMMANDCODE_QUOTA_"
LEGACY_ENV_PREFIX = "GOATGAUGE_"
DATA_DIRNAME = "CommandCodeQuota"
LEGACY_DATA_DIRNAME = "GOATGauge"
DATABASE_NAME = "quota.db"
LEGACY_DATABASE_NAME = "gauge.db"
_warned_legacy: set[str] = set()


def setting(name: str, default: str = "") -> str:
    """Read ``COMMANDCODE_QUOTA_*``, falling back to the retired ``GOATGAUGE_*`` alias."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    if name.startswith(ENV_PREFIX):
        legacy = f"{LEGACY_ENV_PREFIX}{name[len(ENV_PREFIX):]}"
        alias = os.environ.get(legacy, "").strip()
        if alias:
            if legacy not in _warned_legacy:
                _warned_legacy.add(legacy)
                print(f"提示：{legacy} 已停用，请改用 {name}（本次仍然生效）。",
                      file=sys.stderr, flush=True)
            return alias
    return default


def migrate_legacy_data_dir(base: Path | None = None) -> tuple[str, str]:
    """Move the old ``GOATGauge`` folder onto the new name once, before anything opens it.

    The directory holds the history database, encrypted credentials, logs and the
    byte-for-byte ``.lnk`` backups the uninstaller restores - losing it is not a
    cosmetic rename. Only the default location is touched: an explicit env override
    means the user picked a directory, and relocating that would be a guess.
    """
    if setting("COMMANDCODE_QUOTA_DATA") and base is None:
        return ("skipped", "env override")
    if base is None and os.name != "nt":
        return ("skipped", "posix default")
    root = base or Path(os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local"))
    legacy, current = root / LEGACY_DATA_DIRNAME, root / DATA_DIRNAME
    if not legacy.exists():
        return ("none", "")
    if current.exists():
        return ("conflict", str(legacy))
    try:
        os.replace(legacy, current)
    except OSError as exc:
        return ("failed", f"{exc}")
    return ("moved", str(current))


def migrate_legacy_database(directory: Path | None = None) -> str:
    """Rename the store's own file once: ``quota.db`` takes over from ``gauge.db``.

    The WAL sidecars have to travel with the main file - a journal left pointing at
    a name that no longer exists is a corrupt database, not a cosmetic mismatch -
    and a partial move is rolled back rather than left half-renamed.
    """
    root = directory or data_dir()
    legacy, current = root / LEGACY_DATABASE_NAME, root / DATABASE_NAME
    if not legacy.exists() or current.exists():
        return "none"
    for suffix in ("-wal", "-shm", ""):
        side = root / f"{LEGACY_DATABASE_NAME}{suffix}"
        if side.exists():
            try:
                os.replace(side, root / f"{DATABASE_NAME}{suffix}")
            except OSError:
                for back in ("-wal", "-shm", ""):
                    moved = root / f"{DATABASE_NAME}{back}"
                    if moved.exists() and not (root / f"{LEGACY_DATABASE_NAME}{back}").exists():
                        try:
                            os.replace(moved, root / f"{LEGACY_DATABASE_NAME}{back}")
                        except OSError:
                            pass
                return "failed"
    return "moved"


def default_database_path() -> Path:
    """The file to open: the new name, unless the old one still holds the history.

    The rename can lose a race - the previous process may still hold the file open
    while it shuts down, and Windows refuses to move a locked database. Falling back
    to the legacy file is the difference between "the rename will happen next time"
    and silently starting on a brand new empty database, which looks exactly like the
    user lost their history.
    """
    root = data_dir()
    current = root / DATABASE_NAME
    if current.exists() or not (root / LEGACY_DATABASE_NAME).exists():
        return current
    return root / LEGACY_DATABASE_NAME


def data_dir() -> Path:
    configured = setting("COMMANDCODE_QUOTA_DATA")
    if configured:
        return Path(configured).expanduser().resolve()
    if os.name == "nt":
        root = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(root) / DATA_DIRNAME
    return Path.home() / ".local" / "share" / "command-code-quota"


DEFAULT_SETTINGS: dict[str, Any] = {
    "refresh_seconds": 60,
    "history_retention_days": 30,
    "api_base": "https://api.commandcode.ai",
    "currency": "USD",
    "usd_to_cny": 7.2,
    "theme_mode": "system",
}


class Store:
    def __init__(self, path: Path | None = None) -> None:
        self.data_dir = data_dir()
        self.path = Path(path) if path else default_database_path()
        # Only the directory that actually holds this database is created. Creating
        # the ambient data directory here planted an empty CommandCodeQuota beside the
        # user's live one during 2026-10-14 test runs, which then made the brand
        # migration report a conflict and stop reading their history.
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    fetched_at INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    five_used REAL,
                    five_cap REAL,
                    five_remaining_pct REAL,
                    weekly_used REAL,
                    weekly_cap REAL,
                    weekly_remaining_pct REAL,
                    monthly_remaining REAL,
                    monthly_used REAL,
                    monthly_cap REAL,
                    monthly_remaining_pct REAL,
                    total_cost REAL,
                    total_count INTEGER,
                    tokens_in INTEGER,
                    tokens_out INTEGER
                );
                CREATE INDEX IF NOT EXISTS idx_snapshots_fetched
                    ON snapshots(fetched_at DESC);
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS usage_records (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    created_ms INTEGER NOT NULL,
                    model TEXT NOT NULL DEFAULT '',
                    provider TEXT NOT NULL DEFAULT '',
                    tokens_in INTEGER NOT NULL DEFAULT 0,
                    tokens_out INTEGER NOT NULL DEFAULT 0,
                    cost_total REAL NOT NULL DEFAULT 0,
                    cost_input REAL NOT NULL DEFAULT 0,
                    cost_output REAL NOT NULL DEFAULT 0,
                    cost_cache REAL NOT NULL DEFAULT 0,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT '',
                    entry_type TEXT NOT NULL DEFAULT '',
                    mode TEXT NOT NULL DEFAULT '',
                    trace_id TEXT NOT NULL DEFAULT '',
                    session_id TEXT NOT NULL DEFAULT '',
                    synced_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_usage_created
                    ON usage_records(created_ms DESC);
                CREATE INDEX IF NOT EXISTS idx_usage_model
                    ON usage_records(model);
                CREATE TABLE IF NOT EXISTS usage_buckets (
                    model TEXT NOT NULL,
                    time_bucket TEXT NOT NULL,
                    provider TEXT NOT NULL DEFAULT '',
                    requests INTEGER NOT NULL DEFAULT 0,
                    tokens_in INTEGER NOT NULL DEFAULT 0,
                    tokens_out INTEGER NOT NULL DEFAULT 0,
                    tokens_total INTEGER NOT NULL DEFAULT 0,
                    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
                    cost_total REAL NOT NULL DEFAULT 0,
                    cost_cache REAL NOT NULL DEFAULT 0,
                    cache_savings REAL NOT NULL DEFAULT 0,
                    bucket_ms INTEGER NOT NULL DEFAULT 0,
                    synced_at INTEGER NOT NULL,
                    PRIMARY KEY (model, time_bucket)
                );
                CREATE INDEX IF NOT EXISTS idx_bucket_ms
                    ON usage_buckets(bucket_ms DESC);
                /* Per-conversation totals, recomputed from the host's own transcripts.
                   Its own table on purpose: usage_records already has two writers (the
                   billing API and the carrier's live per-request rows), and a third one
                   describing the same calls under a different id would double-count the
                   rate. Nothing here is ever deleted by prune() - a conversation's
                   numbers outlive the board that showed them. */
                CREATE TABLE IF NOT EXISTS conversation_usage (
                    session_id TEXT PRIMARY KEY,
                    project_slug TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    models INTEGER NOT NULL DEFAULT 0,
                    requests INTEGER NOT NULL DEFAULT 0,
                    tokens_in INTEGER NOT NULL DEFAULT 0,
                    tokens_out INTEGER NOT NULL DEFAULT 0,
                    cache_read INTEGER NOT NULL DEFAULT 0,
                    cache_write INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0,
                    first_ms INTEGER NOT NULL DEFAULT 0,
                    last_ms INTEGER NOT NULL DEFAULT 0,
                    busy_ms INTEGER NOT NULL DEFAULT 0,
                    transcript_bytes INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_conversation_last
                    ON conversation_usage(last_ms DESC);
                /* Per-request rows folded out of the same transcripts. A separate table
                   on purpose: the billing records and the carrier's live rows already
                   describe the same calls under their own identities, and a ledger that
                   an aggregate summed would double-count. Stores only numbers, the
                   session id and the model - never a prompt or a reply (D-5). Replace
                   semantics are per session, matching conversation_usage. */
                CREATE TABLE IF NOT EXISTS usage_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    at_ms INTEGER NOT NULL DEFAULT 0,
                    model TEXT NOT NULL DEFAULT '',
                    tokens_in INTEGER NOT NULL DEFAULT 0,
                    tokens_out INTEGER NOT NULL DEFAULT 0,
                    cache_read INTEGER NOT NULL DEFAULT 0,
                    cache_write INTEGER NOT NULL DEFAULT 0,
                    cost_usd REAL NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS idx_ledger_at
                    ON usage_ledger(at_ms);
                CREATE INDEX IF NOT EXISTS idx_ledger_session
                    ON usage_ledger(session_id);
                /* Which transcripts were already folded in, so a rescan costs one stat()
                   per conversation instead of one re-read of every megabyte. `ledger_at`
                   is a separate checkpoint: a database upgraded from before the ledger
                   has rows here but zero there, and the next scan re-reads those files
                   once to backfill. */
                CREATE TABLE IF NOT EXISTS transcript_scan (
                    path TEXT PRIMARY KEY,
                    size INTEGER NOT NULL,
                    mtime_ms INTEGER NOT NULL,
                    session_id TEXT NOT NULL DEFAULT '',
                    scanned_at INTEGER NOT NULL,
                    ledger_at INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            # A database from before per-conversation attribution has nowhere to put it.
            # ALTER keeps the history: dropping the file to pick up the schema would erase
            # every measured rate the user has already earned, which is the one thing the
            # carrier's rows exist to build.
            columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(usage_records)")}
            if "session_id" not in columns:
                self._conn.execute(
                    "ALTER TABLE usage_records ADD COLUMN session_id TEXT NOT NULL DEFAULT ''"
                )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_usage_session ON usage_records(session_id, created_ms)"
            )
            scan_columns = {
                row["name"] for row in self._conn.execute("PRAGMA table_info(transcript_scan)")
            }
            if "ledger_at" not in scan_columns:
                # A database from before the ledger keeps its conversation totals; the
                # zero checkpoint makes the next scan re-read each file once.
                self._conn.execute(
                    "ALTER TABLE transcript_scan ADD COLUMN ledger_at INTEGER NOT NULL DEFAULT 0"
                )
            for key, value in DEFAULT_SETTINGS.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
                    (key, json.dumps(value)),
                )
            self._conn.commit()

    # ------------------------------------------------------------------
    # 使用记录
    # ------------------------------------------------------------------

    @staticmethod
    def _to_ms(created_at: str) -> int:
        text = (created_at or "").strip()
        if not text:
            return 0
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return 0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)

    def insert_usage_records(self, records: list[dict[str, Any]]) -> int:
        if not records:
            return 0
        inserted = 0
        now_ms = int(time.time() * 1000)
        with self._lock:
            for record in records:
                record_id = str(record.get("id") or "").strip()
                created_at = str(record.get("created_at") or "").strip()
                if not record_id or not created_at:
                    continue
                created_ms = self._to_ms(created_at)
                cursor = self._conn.execute(
                    "SELECT 1 FROM usage_records WHERE id = ?",
                    (record_id,),
                ).fetchone()
                self._conn.execute(
                    """
                    INSERT INTO usage_records (
                        id, created_at, created_ms, model, provider,
                        tokens_in, tokens_out, cost_total, cost_input, cost_output,
                        cost_cache, duration_ms, status, entry_type, mode,
                        trace_id, session_id, synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        tokens_in = excluded.tokens_in,
                        tokens_out = excluded.tokens_out,
                        cost_total = excluded.cost_total,
                        cost_input = excluded.cost_input,
                        cost_output = excluded.cost_output,
                        cost_cache = excluded.cost_cache,
                        status = excluded.status,
                        session_id = CASE WHEN usage_records.session_id = ''
                                          THEN excluded.session_id
                                          ELSE usage_records.session_id END,
                        synced_at = excluded.synced_at
                    """,
                    (
                        record_id,
                        created_at,
                        created_ms,
                        str(record.get("model") or ""),
                        str(record.get("provider") or ""),
                        int(record.get("tokens_in") or 0),
                        int(record.get("tokens_out") or 0),
                        float(record.get("cost_total") or 0.0),
                        float(record.get("cost_input") or 0.0),
                        float(record.get("cost_output") or 0.0),
                        float(record.get("cost_cache") or 0.0),
                        int(record.get("duration_ms") or 0),
                        str(record.get("status") or ""),
                        str(record.get("entry_type") or ""),
                        str(record.get("mode") or ""),
                        str(record.get("trace_id") or ""),
                        str(record.get("session_id") or ""),
                        now_ms,
                    ),
                )
                if cursor is None:
                    inserted += 1
            self._conn.commit()
        return inserted

    def usage_range_ms(self, range_key: str) -> int | None:
        if range_key == "all":
            return None
        if range_key == "today":
            # 用本机时区的自然日, 避免 UTC 边界把凌晨记录算到昨天
            start = datetime.now().astimezone().replace(
                hour=0,
                minute=0,
                second=0,
                microsecond=0,
            )
            return int(start.timestamp() * 1000)
        days = {"7d": 7, "30d": 30, "90d": 90}.get(range_key, 1)
        return int((time.time() - days * 86400) * 1000)

    def usage_totals(self, range_key: str = "today") -> dict[str, Any]:
        since = self.usage_range_ms(range_key)
        where = "WHERE created_ms >= ?" if since is not None else ""
        params: tuple[Any, ...] = (since,) if since is not None else ()
        with self._lock:
            row = self._conn.execute(
                f"""
                SELECT COUNT(*) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cost_total), 0) AS cost_total,
                       COALESCE(SUM(cost_cache), 0) AS cost_cache,
                       COALESCE(SUM(duration_ms), 0) AS duration_total,
                       SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
                       SUM(CASE WHEN status <> 'completed' AND status <> '' THEN 1 ELSE 0 END) AS failed
                FROM usage_records {where}
                """,
                params,
            ).fetchone()
            if not row or not row["requests"]:
                return {
                    "requests": 0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "tokens_total": 0,
                    "cost_total": 0.0,
                    "cost_cache": 0.0,
                    "average_cost": 0.0,
                    "success_rate": 0.0,
                    "completed": 0,
                    "failed": 0,
                    "duration_total": 0,
                }
        requests = int(row["requests"] or 0)
        completed = int(row["completed"] or 0)
        failed = int(row["failed"] or 0)
        tokens_in = int(row["tokens_in"] or 0)
        tokens_out = int(row["tokens_out"] or 0)
        cost_total = float(row["cost_total"] or 0.0)
        return {
            "requests": requests,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_total": tokens_in + tokens_out,
            "cost_total": cost_total,
            "cost_cache": float(row["cost_cache"] or 0.0),
            "average_cost": cost_total / requests if requests else 0.0,
            "success_rate": (completed / requests * 100.0) if requests else 0.0,
            "completed": completed,
            "failed": failed,
            "duration_total": int(row["duration_total"] or 0),
        }

    def model_stats(self, range_key: str = "today") -> list[dict[str, Any]]:
        since = self.usage_range_ms(range_key)
        where = "WHERE created_ms >= ?" if since is not None else ""
        params: tuple[Any, ...] = (since,) if since is not None else ()
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT model,
                       COUNT(*) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cost_total), 0) AS cost_total,
                       COALESCE(SUM(cost_cache), 0) AS cost_cache
                FROM usage_records {where}
                GROUP BY model
                ORDER BY (SUM(tokens_in) + SUM(tokens_out)) DESC
                """,
                params,
            ).fetchall()
        return [
            {
                "model": row["model"] or "unknown",
                "requests": int(row["requests"] or 0),
                "tokens_in": int(row["tokens_in"] or 0),
                "tokens_out": int(row["tokens_out"] or 0),
                "tokens_total": int(row["tokens_in"] or 0) + int(row["tokens_out"] or 0),
                "cost_total": float(row["cost_total"] or 0.0),
                "cost_cache": float(row["cost_cache"] or 0.0),
            }
            for row in rows
        ]

    def daily_stats(self, range_key: str = "30d") -> list[dict[str, Any]]:
        since = self.usage_range_ms(range_key)
        where = "WHERE created_ms >= ?" if since is not None else ""
        params: tuple[Any, ...] = (since,) if since is not None else ()
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT strftime('%Y-%m-%d', created_ms / 1000, 'unixepoch', 'localtime') AS day,
                       COUNT(*) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cost_total), 0) AS cost_total
                FROM usage_records {where}
                GROUP BY day
                ORDER BY day ASC
                """,
                params,
            ).fetchall()
        return [
            {
                "day": row["day"],
                "requests": int(row["requests"] or 0),
                "tokens_in": int(row["tokens_in"] or 0),
                "tokens_out": int(row["tokens_out"] or 0),
                "tokens_total": int(row["tokens_in"] or 0) + int(row["tokens_out"] or 0),
                "cost_total": float(row["cost_total"] or 0.0),
            }
            for row in rows
            if row["day"]
        ]

    def list_models(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT model FROM usage_records WHERE model <> '' ORDER BY model"
            ).fetchall()
        return [row["model"] for row in rows]

    def usage_records_page(
        self,
        page: int = 1,
        page_size: int = 20,
        model: str | None = None,
        range_key: str = "today",
    ) -> tuple[list[dict[str, Any]], int]:
        since = self.usage_range_ms(range_key)
        clauses: list[str] = []
        params: list[Any] = []
        if since is not None:
            clauses.append("created_ms >= ?")
            params.append(since)
        if model:
            clauses.append("model = ?")
            params.append(model)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        offset = max(0, (page - 1) * page_size)
        with self._lock:
            total = int(
                self._conn.execute(
                    f"SELECT COUNT(*) AS c FROM usage_records {where}",
                    tuple(params),
                ).fetchone()["c"]
            )
            rows = self._conn.execute(
                f"""
                SELECT id, created_at, created_ms, model, tokens_in, tokens_out,
                       cost_total, cost_input, cost_output, cost_cache,
                       duration_ms, status, entry_type, mode
                FROM usage_records {where}
                ORDER BY created_ms DESC
                LIMIT ? OFFSET ?
                """,
                (*params, page_size, offset),
            ).fetchall()
        return [dict(row) for row in rows], total

    def usage_record_bounds(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c, MIN(created_ms) AS oldest, MAX(created_ms) AS newest "
                "FROM usage_records"
            ).fetchone()
        return {
            "count": int(row["c"] or 0),
            "oldest_ms": int(row["oldest"] or 0),
            "newest_ms": int(row["newest"] or 0),
        }

    def usage_activity(self, *, window_ms: int | None = None) -> dict[str, Any]:
        """Per-request throughput inside a trailing wall-clock window, or all of it.

        ``active_ms`` spans the first and last record rather than the whole
        window, so an idle tail does not dilute the rate; the caller keeps the
        window too and reports how much of it actually carried traffic.

        ``window_ms=None`` reads the whole retained ledger: the readout's fallback
        number has to survive an idle afternoon, and a trailing window that expires
        looks exactly like a broken meter. `window_ms` then reports 0 - "no bound" -
        so the payload itself says which of the two readings is on screen (D-12).
        """
        now_ms = int(time.time() * 1000)
        bounded = window_ms is not None
        since = now_ms - max(60_000, int(window_ms)) if bounded else 0
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cost_total), 0) AS cost_total,
                       COALESCE(SUM(duration_ms), 0) AS duration_total,
                       MIN(created_ms) AS first_ms,
                       MAX(created_ms) AS last_ms
                FROM usage_records
                WHERE created_ms >= ?
                """,
                (since,),
            ).fetchone()
        requests = int(row["requests"] or 0)
        first_ms = int(row["first_ms"] or 0)
        last_ms = int(row["last_ms"] or 0)
        tokens_in = int(row["tokens_in"] or 0)
        tokens_out = int(row["tokens_out"] or 0)
        return {
            "window_ms": max(60_000, int(window_ms)) if bounded else 0,
            "since_ms": since,
            "requests": requests,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_total": tokens_in + tokens_out,
            "cost_total": float(row["cost_total"] or 0.0),
            "duration_ms": int(row["duration_total"] or 0),
            "first_ms": first_ms,
            "last_ms": last_ms,
            "active_ms": max(0, last_ms - first_ms) if requests > 1 else 0,
        }

    def usage_activity_by_session(self) -> dict[str, dict[str, int]]:
        """Per-conversation measured activity: output tokens over timed wall span.

        Only rows the carrier timed (`duration_ms > 0`) and that carry a session id count
        here, so a conversation with no measured call is **absent** rather than present with
        zeros - the readout has to be able to tell "never measured" from "measured as none".
        The denominator is the sum of per-request spans, not the conversation's elapsed wall
        clock: the transcript's gaps were measured against the carrier's own timings and came
        out wrong in both directions (0.62x, 3.86x, 0.71x), which is why no rate is built
        from them (D-12/D-13).
        """
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT session_id,
                       COUNT(*) AS requests,
                       SUM(tokens_out) AS tokens_out,
                       SUM(duration_ms) AS duration_ms,
                       MAX(created_ms) AS last_ms
                FROM usage_records
                WHERE session_id <> '' AND duration_ms > 0
                GROUP BY session_id
                """
            ).fetchall()
        activity: dict[str, dict[str, int]] = {}
        for row in rows:
            session_id = str(row["session_id"] or "")
            if not session_id:
                continue
            activity[session_id] = {
                "requests": int(row["requests"] or 0),
                "tokens_out": int(row["tokens_out"] or 0),
                "duration_ms": int(row["duration_ms"] or 0),
                "last_ms": int(row["last_ms"] or 0),
            }
        return activity

    def usage_records_newer_than(
        self,
        since_ms: int,
        *,
        limit: int = 25,
    ) -> tuple[list[dict[str, Any]], int]:
        """Records newer than ``since_ms``: newest page plus the true count."""
        floor = max(0, int(since_ms))
        with self._lock:
            total = int(
                self._conn.execute(
                    "SELECT COUNT(*) AS c FROM usage_records WHERE created_ms > ?",
                    (floor,),
                ).fetchone()["c"]
            )
            rows = self._conn.execute(
                """
                SELECT id, created_ms, model, tokens_in, tokens_out,
                       cost_total, cost_cache, duration_ms, status
                FROM usage_records
                WHERE created_ms > ?
                ORDER BY created_ms DESC
                LIMIT ?
                """,
                (floor, max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(row) for row in rows], total

    # ------------------------------------------------------------------
    # 缓存聚合桶 (来自 /internal/usage/charts)
    # ------------------------------------------------------------------

    @staticmethod
    def _bucket_ms(value: str) -> int:
        text = (value or "").strip()
        if not text:
            return 0
        normalized = text.replace(" ", "T")
        if not normalized.endswith("Z"):
            normalized += "Z"
        try:
            parsed = datetime.fromisoformat(normalized.replace("Z", "+00:00"))
        except ValueError:
            return 0
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        # 上游桶时间戳是 UTC; charts from/to 用 UTC 边界
        return int(parsed.timestamp() * 1000)

    def insert_usage_buckets(self, buckets: list[dict[str, Any]]) -> int:
        if not buckets:
            return 0
        inserted = 0
        now_ms = int(time.time() * 1000)
        with self._lock:
            for bucket in buckets:
                model = str(bucket.get("model") or "").strip()
                time_bucket = str(bucket.get("time_bucket") or "").strip()
                if not model or not time_bucket:
                    continue
                exists = self._conn.execute(
                    "SELECT 1 FROM usage_buckets WHERE model = ? AND time_bucket = ?",
                    (model, time_bucket),
                ).fetchone()
                self._conn.execute(
                    """
                    INSERT INTO usage_buckets (
                        model, time_bucket, provider, requests,
                        tokens_in, tokens_out, tokens_total,
                        cache_read_tokens, cache_write_tokens,
                        cost_total, cost_cache, cache_savings,
                        bucket_ms, synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(model, time_bucket) DO UPDATE SET
                        requests = excluded.requests,
                        tokens_in = excluded.tokens_in,
                        tokens_out = excluded.tokens_out,
                        tokens_total = excluded.tokens_total,
                        cache_read_tokens = excluded.cache_read_tokens,
                        cache_write_tokens = excluded.cache_write_tokens,
                        cost_total = excluded.cost_total,
                        cost_cache = excluded.cost_cache,
                        cache_savings = excluded.cache_savings,
                        bucket_ms = excluded.bucket_ms,
                        synced_at = excluded.synced_at
                    """,
                    (
                        model,
                        time_bucket,
                        str(bucket.get("provider") or ""),
                        int(bucket.get("requests") or 0),
                        int(bucket.get("tokens_in") or 0),
                        int(bucket.get("tokens_out") or 0),
                        int(bucket.get("tokens_total") or 0),
                        int(bucket.get("cache_read_tokens") or 0),
                        int(bucket.get("cache_write_tokens") or 0),
                        float(bucket.get("cost_total") or 0.0),
                        float(bucket.get("cost_cache") or 0.0),
                        float(bucket.get("cache_savings") or 0.0),
                        self._bucket_ms(time_bucket),
                        now_ms,
                    ),
                )
                if exists is None:
                    inserted += 1
            self._conn.commit()
        return inserted

    def cache_stats(self, range_key: str = "today") -> dict[str, Any]:
        """缓存读/写与命中率; 口径: 命中率 = 缓存读 / 输入 (与上游一致)."""
        since = self.usage_range_ms(range_key)
        where = "WHERE bucket_ms >= ?" if since is not None else ""
        params: tuple[Any, ...] = (since,) if since is not None else ()
        with self._lock:
            row = self._conn.execute(
                f"""
                SELECT COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cache_read_tokens), 0) AS cache_read,
                       COALESCE(SUM(cache_write_tokens), 0) AS cache_write,
                       COALESCE(SUM(cost_cache), 0) AS cost_cache,
                       COALESCE(SUM(cache_savings), 0) AS cache_savings,
                       COALESCE(SUM(requests), 0) AS requests,
                       COUNT(*) AS buckets
                FROM usage_buckets {where}
                """,
                params,
            ).fetchone()
        tokens_in = int(row["tokens_in"] or 0)
        cache_read = int(row["cache_read"] or 0)
        cache_write = int(row["cache_write"] or 0)
        miss = max(0, tokens_in - cache_read)
        return {
            "tokens_in": tokens_in,
            "tokens_out": int(row["tokens_out"] or 0),
            "cache_read": cache_read,
            "cache_write": cache_write,
            "cache_miss": miss,
            "hit_rate": (cache_read / tokens_in * 100.0) if tokens_in else 0.0,
            "cost_cache": float(row["cost_cache"] or 0.0),
            "cache_savings": float(row["cache_savings"] or 0.0),
            "requests": int(row["requests"] or 0),
            "buckets": int(row["buckets"] or 0),
        }

    def model_cache_stats(self, range_key: str = "today") -> dict[str, dict[str, Any]]:
        since = self.usage_range_ms(range_key)
        where = "WHERE bucket_ms >= ?" if since is not None else ""
        params: tuple[Any, ...] = (since,) if since is not None else ()
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT model,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cache_read_tokens), 0) AS cache_read,
                       COALESCE(SUM(cache_write_tokens), 0) AS cache_write,
                       COALESCE(SUM(cost_total), 0) AS cost_total,
                       COALESCE(SUM(cost_cache), 0) AS cost_cache
                FROM usage_buckets {where}
                GROUP BY model
                """,
                params,
            ).fetchall()
        result: dict[str, dict[str, Any]] = {}
        for row in rows:
            tokens_in = int(row["tokens_in"] or 0)
            cache_read = int(row["cache_read"] or 0)
            result[row["model"]] = {
                "tokens_in": tokens_in,
                "tokens_out": int(row["tokens_out"] or 0),
                "cache_read": cache_read,
                "cache_write": int(row["cache_write"] or 0),
                "cache_miss": max(0, tokens_in - cache_read),
                "hit_rate": (cache_read / tokens_in * 100.0) if tokens_in else 0.0,
                "cost_total": float(row["cost_total"] or 0.0),
                "cost_cache": float(row["cost_cache"] or 0.0),
            }
        return result

    def bucket_bounds(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS c, MIN(bucket_ms) AS oldest, MAX(bucket_ms) AS newest "
                "FROM usage_buckets"
            ).fetchone()
        return {
            "count": int(row["c"] or 0),
            "oldest_ms": int(row["oldest"] or 0),
            "newest_ms": int(row["newest"] or 0),
        }

    def bucket_totals(self, range_key: str = "today") -> dict[str, Any]:
        """上游聚合口径的窗口总计 (比本地明细样本更完整)."""
        since = self.usage_range_ms(range_key)
        where = "WHERE bucket_ms >= ?" if since is not None else ""
        params: tuple[Any, ...] = (since,) if since is not None else ()
        with self._lock:
            row = self._conn.execute(
                f"""
                SELECT COALESCE(SUM(requests), 0) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cache_read_tokens), 0) AS cache_read,
                       COALESCE(SUM(cache_write_tokens), 0) AS cache_write,
                       COALESCE(SUM(cost_total), 0) AS cost_total,
                       COALESCE(SUM(cost_cache), 0) AS cost_cache,
                       COALESCE(SUM(cache_savings), 0) AS cache_savings
                FROM usage_buckets {where}
                """,
                params,
            ).fetchone()
        requests = int(row["requests"] or 0)
        tokens_in = int(row["tokens_in"] or 0)
        tokens_out = int(row["tokens_out"] or 0)
        cache_read = int(row["cache_read"] or 0)
        cost_total = float(row["cost_total"] or 0.0)
        return {
            "requests": requests,
            "tokens_in": tokens_in,
            "tokens_out": tokens_out,
            "tokens_total": tokens_in + tokens_out,
            "cache_read": cache_read,
            "cache_write": int(row["cache_write"] or 0),
            "cache_miss": max(0, tokens_in - cache_read),
            "hit_rate": (cache_read / tokens_in * 100.0) if tokens_in else 0.0,
            "cost_total": cost_total,
            "cost_cache": float(row["cost_cache"] or 0.0),
            "cache_savings": float(row["cache_savings"] or 0.0),
            "average_cost": (cost_total / requests) if requests else 0.0,
        }

    # ------------------------------------------------------------------
    # 按对话的用量（由转录重算）
    # ------------------------------------------------------------------

    @staticmethod
    def _conversation_row_values(row: dict[str, Any], now_ms: int) -> tuple[Any, ...] | None:
        session_id = str(row.get("session_id") or "").strip()
        if not session_id:
            return None
        return (
            session_id,
            str(row.get("project_slug") or "")[:120],
            str(row.get("model") or "")[:120],
            int(row.get("models") or 0),
            int(row.get("requests") or 0),
            int(row.get("tokens_in") or 0),
            int(row.get("tokens_out") or 0),
            int(row.get("cache_read") or 0),
            int(row.get("cache_write") or 0),
            float(row.get("cost_usd") or 0.0),
            int(row.get("first_ms") or 0),
            int(row.get("last_ms") or 0),
            int(row.get("busy_ms") or 0),
            int(row.get("transcript_bytes") or 0),
            now_ms,
        )

    def _write_conversation_usage(self, row: dict[str, Any], now_ms: int) -> bool:
        values = self._conversation_row_values(row, now_ms)
        if values is None:
            return False
        self._conn.execute(
            """
            INSERT INTO conversation_usage (
                session_id, project_slug, model, models, requests,
                tokens_in, tokens_out, cache_read, cache_write, cost_usd,
                first_ms, last_ms, busy_ms, transcript_bytes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                project_slug = excluded.project_slug,
                model = excluded.model,
                models = excluded.models,
                requests = excluded.requests,
                tokens_in = excluded.tokens_in,
                tokens_out = excluded.tokens_out,
                cache_read = excluded.cache_read,
                cache_write = excluded.cache_write,
                cost_usd = excluded.cost_usd,
                first_ms = excluded.first_ms,
                last_ms = excluded.last_ms,
                busy_ms = excluded.busy_ms,
                transcript_bytes = excluded.transcript_bytes,
                updated_at = excluded.updated_at
            """,
            values,
        )
        return True

    def upsert_conversation_usage(self, row: dict[str, Any]) -> None:
        """One conversation's totals, replaced wholesale from its own transcript.

        The aggregate is recomputed rather than accumulated, so a rescan of a file that
        shrank or was rewritten cannot leave stale tokens behind.
        """
        now_ms = int(time.time() * 1000)
        with self._lock:
            if self._write_conversation_usage(row, now_ms):
                self._conn.commit()

    def replace_conversation_usage(
        self, row: dict[str, Any], ledger_rows: list[dict[str, Any]] | None
    ) -> None:
        """Totals and per-request rows for one conversation, replaced in one transaction.

        A file that grew is folded again from byte zero, so the delete is what makes the
        ledger idempotent. A failure rolls back both halves: the previous revision stays
        readable rather than leaving a conversation whose totals and rows disagree.
        """
        session_id = str(row.get("session_id") or "").strip()
        if not session_id:
            return
        values = [
            (
                session_id,
                max(0, int(item.get("at_ms") or 0)),
                str(item.get("model") or "")[:120],
                max(0, int(item.get("tokens_in") or 0)),
                max(0, int(item.get("tokens_out") or 0)),
                max(0, int(item.get("cache_read") or 0)),
                max(0, int(item.get("cache_write") or 0)),
                round(max(0.0, float(item.get("cost_usd") or 0.0)), 6),
            )
            for item in (ledger_rows or [])
        ]
        now_ms = int(time.time() * 1000)
        with self._lock:
            try:
                self._write_conversation_usage(row, now_ms)
                self._conn.execute("DELETE FROM usage_ledger WHERE session_id = ?", (session_id,))
                if values:
                    self._conn.executemany(
                        """
                        INSERT INTO usage_ledger (
                            session_id, at_ms, model, tokens_in, tokens_out,
                            cache_read, cache_write, cost_usd
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        values,
                    )
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def remove_conversation_usage(self, session_id: str) -> None:
        """Drop a conversation whose transcript no longer holds any calls."""
        clean = str(session_id or "").strip()
        if not clean:
            return
        with self._lock:
            self._conn.execute("DELETE FROM conversation_usage WHERE session_id = ?", (clean,))
            self._conn.execute("DELETE FROM usage_ledger WHERE session_id = ?", (clean,))
            self._conn.commit()

    def conversation_usage_list(
        self,
        *,
        limit: int = 100,
        since_ms: int | None = None,
        project: str | None = None,
    ) -> list[dict[str, Any]]:
        where = []
        params: list[Any] = []
        if since_ms:
            where.append("last_ms >= ?")
            params.append(int(since_ms))
        if project:
            where.append("project_slug = ?")
            params.append(str(project))
        clause = f"WHERE {' AND '.join(where)}" if where else ""
        params.append(max(1, min(500, int(limit))))
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT session_id, project_slug, model, models, requests, tokens_in, tokens_out,
                       cache_read, cache_write, cost_usd, first_ms, last_ms, busy_ms,
                       transcript_bytes, updated_at
                FROM conversation_usage {clause}
                ORDER BY last_ms DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
        return [dict(row) for row in rows]

    def conversation_cache_totals(self, since_ms: int | None = None) -> dict[str, int]:
        """Prompt-side cache totals over the transcripts, for one natural day or all of them.

        `tokens_in` here is the host's `inputTokens`, which **excludes** cached reads, so the
        hit rate is `cache_read / (tokens_in + cache_read)`. That is the same share the bucket
        table reports as `cache_read / tokens_in`, because its `tokens_in` is the whole prompt:
        one口径, two sources, so the chip never changes meaning when it falls back.
        """
        clause, params = ("WHERE last_ms >= ?", (int(since_ms),)) if since_ms else ("", ())
        with self._lock:
            row = self._conn.execute(
                f"""
                SELECT COALESCE(SUM(cache_read), 0) AS cache_read,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in
                FROM conversation_usage {clause}
                """,
                params,
            ).fetchone()
        return {
            "cache_read": int(row["cache_read"] or 0),
            "tokens_in": int(row["tokens_in"] or 0),
        }

    def conversation_usage_bounds(self) -> dict[str, Any]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT COUNT(*) AS conversations,
                       COALESCE(SUM(requests), 0) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cost_usd), 0) AS cost_usd,
                       MAX(last_ms) AS newest_ms,
                       MAX(updated_at) AS scanned_at
                FROM conversation_usage
                """
            ).fetchone()
        return {
            "conversations": int(row["conversations"] or 0),
            "requests": int(row["requests"] or 0),
            "tokens_in": int(row["tokens_in"] or 0),
            "tokens_out": int(row["tokens_out"] or 0),
            "cost_usd": float(row["cost_usd"] or 0.0),
            "newest_ms": int(row["newest_ms"] or 0),
            "scanned_at": int(row["scanned_at"] or 0),
        }

    def usage_ledger_summary(self, *, since_ms: int | None = None) -> dict[str, Any]:
        """Per-day, per-model totals folded out of the transcript ledger.

        Undated rows (``at_ms <= 0``) cannot be placed on a day. They are reported
        separately and never folded into ``totals``, so a day chart cannot silently
        claim them.
        """
        where = ["at_ms > 0"]
        params: list[Any] = []
        if since_ms:
            where.append("at_ms >= ?")
            params.append(int(since_ms))
        clause = " AND ".join(where)
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT strftime('%Y-%m-%d', at_ms / 1000, 'unixepoch', 'localtime') AS day,
                       model,
                       COUNT(*) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cache_read), 0) AS cache_read,
                       COALESCE(SUM(cache_write), 0) AS cache_write,
                       COALESCE(SUM(cost_usd), 0) AS cost_usd
                FROM usage_ledger
                WHERE {clause}
                GROUP BY day, model
                ORDER BY day ASC, model ASC
                """,
                tuple(params),
            ).fetchall()
            totals_row = self._conn.execute(
                f"""
                SELECT COUNT(*) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out,
                       COALESCE(SUM(cache_read), 0) AS cache_read,
                       COALESCE(SUM(cache_write), 0) AS cache_write,
                       COALESCE(SUM(cost_usd), 0) AS cost_usd
                FROM usage_ledger WHERE {clause}
                """,
                tuple(params),
            ).fetchone()
            unknown_row = self._conn.execute(
                """
                SELECT COUNT(*) AS requests,
                       COALESCE(SUM(tokens_in), 0) AS tokens_in,
                       COALESCE(SUM(tokens_out), 0) AS tokens_out
                FROM usage_ledger WHERE at_ms <= 0
                """
            ).fetchone()
            bounds_row = self._conn.execute(
                "SELECT MIN(at_ms) AS first_ms, MAX(at_ms) AS last_ms "
                "FROM usage_ledger WHERE at_ms > 0"
            ).fetchone()

        days: dict[str, dict[str, Any]] = {}
        model_totals: dict[str, int] = {}
        for row in rows:
            day = str(row["day"] or "")
            if not day:
                continue
            model = str(row["model"] or "")
            tokens_in = int(row["tokens_in"] or 0)
            tokens_out = int(row["tokens_out"] or 0)
            bucket = {
                "requests": int(row["requests"] or 0),
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "cache_read": int(row["cache_read"] or 0),
                "cache_write": int(row["cache_write"] or 0),
                "total": tokens_in + tokens_out,
                "cost": round(float(row["cost_usd"] or 0.0), 6),
            }
            entry = days.setdefault(
                day,
                {
                    "day": day,
                    "models": {},
                    "requests": 0,
                    "tokens_in": 0,
                    "tokens_out": 0,
                    "cache_read": 0,
                    "cache_write": 0,
                    "total": 0,
                    "cost": 0.0,
                },
            )
            entry["models"][model] = bucket
            entry["requests"] += bucket["requests"]
            entry["tokens_in"] += bucket["tokens_in"]
            entry["tokens_out"] += bucket["tokens_out"]
            entry["cache_read"] += bucket["cache_read"]
            entry["cache_write"] += bucket["cache_write"]
            entry["total"] += bucket["total"]
            entry["cost"] = round(entry["cost"] + bucket["cost"], 6)
            model_totals[model] = model_totals.get(model, 0) + bucket["total"]

        tokens_in = int(totals_row["tokens_in"] or 0) if totals_row else 0
        tokens_out = int(totals_row["tokens_out"] or 0) if totals_row else 0
        return {
            "models": sorted(model_totals, key=lambda name: (-model_totals[name], name)),
            "days": list(days.values()),
            "totals": {
                "requests": int(totals_row["requests"] or 0) if totals_row else 0,
                "tokens_in": tokens_in,
                "tokens_out": tokens_out,
                "tokens_total": tokens_in + tokens_out,
                "cache_read": int(totals_row["cache_read"] or 0) if totals_row else 0,
                "cache_write": int(totals_row["cache_write"] or 0) if totals_row else 0,
                "cost_usd": round(float(totals_row["cost_usd"] or 0.0), 6) if totals_row else 0.0,
            },
            "unknown": {
                "requests": int(unknown_row["requests"] or 0) if unknown_row else 0,
                "tokens_total": (
                    int(unknown_row["tokens_in"] or 0) + int(unknown_row["tokens_out"] or 0)
                    if unknown_row
                    else 0
                ),
            },
            "bounds": {
                "first_ms": int(bounds_row["first_ms"] or 0) if bounds_row else 0,
                "last_ms": int(bounds_row["last_ms"] or 0) if bounds_row else 0,
            },
        }

    def conversation_projects(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT DISTINCT project_slug FROM conversation_usage WHERE project_slug <> '' ORDER BY project_slug"
            ).fetchall()
        return [str(row["project_slug"]) for row in rows]

    def transcript_state(self, path: str) -> tuple[int, int, int] | None:
        """(size, mtime_ms, ledger_at) of the last scan of this transcript, or None."""
        with self._lock:
            row = self._conn.execute(
                "SELECT size, mtime_ms, ledger_at FROM transcript_scan WHERE path = ?", (path,)
            ).fetchone()
        if not row:
            return None
        return int(row["size"]), int(row["mtime_ms"]), int(row["ledger_at"])

    def transcript_mark(
        self,
        path: str,
        *,
        size: int,
        mtime_ms: int,
        session_id: str,
        ledger_at: int | None = None,
    ) -> None:
        """Record a completed read; `ledger_at=0` leaves the ledger marked as missing."""
        stamp = int(time.time() * 1000)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO transcript_scan (path, size, mtime_ms, session_id, scanned_at, ledger_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    size = excluded.size,
                    mtime_ms = excluded.mtime_ms,
                    session_id = excluded.session_id,
                    scanned_at = excluded.scanned_at,
                    ledger_at = excluded.ledger_at
                """,
                (
                    path,
                    int(size),
                    int(mtime_ms),
                    str(session_id or ""),
                    stamp,
                    stamp if ledger_at is None else int(ledger_at),
                ),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
        result = dict(DEFAULT_SETTINGS)
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value"])
            except json.JSONDecodeError:
                result[row["key"]] = row["value"]
        return result

    def save_settings(self, values: dict[str, Any]) -> dict[str, Any]:
        allowed = set(DEFAULT_SETTINGS)
        with self._lock:
            for key, value in values.items():
                if key not in allowed:
                    continue
                self._conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, json.dumps(value)),
                )
            self._conn.commit()
        return self.get_settings()

    def save_snapshot(self, snapshot: dict[str, Any]) -> None:
        windows = snapshot.get("windows") or {}
        five = windows.get("five_hour") or {}
        weekly = windows.get("weekly") or {}
        monthly = windows.get("monthly") or {}
        usage = snapshot.get("usage") or {}
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO snapshots (
                    fetched_at, payload,
                    five_used, five_cap, five_remaining_pct,
                    weekly_used, weekly_cap, weekly_remaining_pct,
                    monthly_remaining, monthly_used, monthly_cap, monthly_remaining_pct,
                    total_cost, total_count, tokens_in, tokens_out
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(snapshot.get("fetched_at") or time.time() * 1000),
                    json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
                    five.get("used"),
                    five.get("cap"),
                    five.get("remaining_pct"),
                    weekly.get("used"),
                    weekly.get("cap"),
                    weekly.get("remaining_pct"),
                    monthly.get("remaining"),
                    monthly.get("used"),
                    monthly.get("cap"),
                    monthly.get("remaining_pct"),
                    usage.get("total_cost"),
                    usage.get("total_count"),
                    usage.get("tokens_in"),
                    usage.get("tokens_out"),
                ),
            )
            self._conn.commit()
        self.prune()

    def latest_snapshot(self) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT payload FROM snapshots ORDER BY fetched_at DESC LIMIT 1"
            ).fetchone()
        if not row:
            return None
        try:
            return json.loads(row["payload"])
        except json.JSONDecodeError:
            return None

    def history_window(self, since_ms: int) -> list[dict[str, Any]]:
        """Raw snapshot points after ``since_ms``, oldest first, no sampling.

        Slopes and reset detection need every point, not a thinned copy.
        """
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT fetched_at, five_used, five_cap, five_remaining_pct,
                       weekly_used, weekly_cap, weekly_remaining_pct,
                       monthly_remaining, monthly_used, monthly_cap,
                       monthly_remaining_pct, total_cost, total_count,
                       tokens_in, tokens_out
                FROM snapshots
                WHERE fetched_at >= ?
                ORDER BY fetched_at ASC
                """,
                (max(0, int(since_ms)),),
            ).fetchall()
        return [dict(row) for row in rows]

    def history(self, *, hours: int = 24, limit: int = 480) -> list[dict[str, Any]]:
        since = int((time.time() - max(1, hours) * 3600) * 1000)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT fetched_at, five_used, five_cap, five_remaining_pct,
                       weekly_used, weekly_cap, weekly_remaining_pct,
                       monthly_remaining, monthly_used, monthly_cap, monthly_remaining_pct,
                       total_cost, total_count, tokens_in, tokens_out
                FROM snapshots
                WHERE fetched_at >= ?
                ORDER BY fetched_at ASC
                """,
                (since,),
            ).fetchall()
        points = [dict(row) for row in rows]
        if len(points) > limit:
            step = max(1, len(points) // limit)
            sampled = points[::step]
            if sampled[-1] != points[-1]:
                sampled.append(points[-1])
            points = sampled
        return points

    def recent(self, limit: int = 12) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT payload FROM snapshots ORDER BY fetched_at DESC LIMIT ?",
                (max(1, min(limit, 50)),),
            ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            try:
                result.append(json.loads(row["payload"]))
            except json.JSONDecodeError:
                continue
        return result

    def prune(self) -> None:
        retention = int(self.get_settings().get("history_retention_days") or 30)
        cutoff = int((time.time() - max(1, retention) * 86400) * 1000)
        with self._lock:
            self._conn.execute("DELETE FROM snapshots WHERE fetched_at < ?", (cutoff,))
            self._conn.commit()
