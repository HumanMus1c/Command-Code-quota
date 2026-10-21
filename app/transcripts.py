"""Per-conversation usage, recomputed from the host's own transcripts.

Command Code writes every conversation as an append-only JSONL tree under
``~/.commandcode/projects/<slug>/<sessionId>.jsonl``. Each assistant entry carries
``{timestamp, model, usage: {inputTokens, outputTokens, cacheReadTokens,
cacheWriteTokens, costUsd}}`` - which makes this the only source on the machine that can
answer "what did that *past* conversation cost": the billing API needs a browser session,
and the carrier only sees the calls happening right now.

Only numbers, the session UUID, the model name and the project *directory slug* leave this
module. Message content is never read past the fields named above, and never stored
(spec D-5).
"""

from __future__ import annotations

import json
import os
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

# A conversation's own project directory, e.g. "d-documents-git-hub-win-win". The absolute
# cwd is deliberately not kept: the slug says which project it was without exporting a
# path that may carry an account name.
MAX_REREADS_PER_SCAN = 400
# One assistant entry may legitimately sit minutes behind its parent (a long tool run).
# Beyond this the gap is "the user was away", not "the model was writing".
BUSY_GAP_MAX_MS = 30 * 60_000


def transcript_root(override: Path | str | None = None) -> Path:
    """Where the host keeps its transcripts (``COMMANDCODE_QUOTA_TRANSCRIPTS`` overrides)."""
    if override:
        return Path(override)
    configured = os.environ.get("COMMANDCODE_QUOTA_TRANSCRIPTS", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".commandcode" / "projects"


def _to_ms(value: Any) -> int:
    """Entry timestamps are ISO-8601 strings; accept epoch seconds/millis too."""
    if isinstance(value, bool) or value is None:
        return 0
    if isinstance(value, (int, float)):
        number = float(value)
        if number <= 0:
            return 0
        return int(number if number > 1e11 else number * 1000)
    text = str(value).strip()
    if not text:
        return 0
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return 0
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int(parsed.timestamp() * 1000)


def _entries(path: Path) -> Iterator[dict[str, Any]]:
    try:
        stream = path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return
    with stream:
        for line in stream:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                # A half-written last line is normal in an append-only file that is being
                # written while we read it; the next scan sees it complete.
                continue
            if isinstance(entry, dict):
                yield entry


def aggregate_transcript(path: Path) -> dict[str, Any] | None:
    """Fold one transcript into a conversation's totals, or None if it holds no calls."""
    models: Counter[str] = Counter()
    row = {
        # The file name is the session id, which is also what the host's own
        # ``getAppState().state.threads[].id`` reports - that is the join the readout uses.
        "session_id": path.stem,
        "project_slug": path.parent.name,
        "requests": 0,
        "tokens_in": 0,
        "tokens_out": 0,
        "cache_read": 0,
        "cache_write": 0,
        "cost_usd": 0.0,
        "first_ms": 0,
        "last_ms": 0,
        "busy_ms": 0,
    }
    previous_ms = 0
    for entry in _entries(path):
        stamp = _to_ms(entry.get("timestamp"))
        if stamp:
            row["first_ms"] = min(row["first_ms"] or stamp, stamp)
            row["last_ms"] = max(row["last_ms"], stamp)
        usage = entry.get("usage")
        if isinstance(usage, dict) and ("outputTokens" in usage or "inputTokens" in usage):
            tokens_in = int(usage.get("inputTokens") or 0)
            tokens_out = int(usage.get("outputTokens") or 0)
            row["requests"] += 1
            row["tokens_in"] += max(0, tokens_in)
            row["tokens_out"] += max(0, tokens_out)
            row["cache_read"] += max(0, int(usage.get("cacheReadTokens") or 0))
            row["cache_write"] += max(0, int(usage.get("cacheWriteTokens") or 0))
            cost = usage.get("costUsd")
            if isinstance(cost, (int, float)) and not isinstance(cost, bool) and cost > 0:
                row["cost_usd"] += float(cost)
            model = str(entry.get("model") or "").strip()[:120]
            if model:
                models[model] += 1
            # The gap since the previous entry is an upper bound on this call: it also
            # contains any tool run in between. It is kept as busy_ms and never published
            # as a speed without that label.
            if stamp and previous_ms and 0 < stamp - previous_ms <= BUSY_GAP_MAX_MS:
                row["busy_ms"] += stamp - previous_ms
        if stamp:
            previous_ms = stamp
    if not row["requests"]:
        return None
    row["cost_usd"] = round(row["cost_usd"], 6)
    row["model"] = models.most_common(1)[0][0] if models else ""
    row["models"] = len(models)
    try:
        row["transcript_bytes"] = path.stat().st_size
    except OSError:
        row["transcript_bytes"] = 0
    return row


def scan(store: Any, *, root: Path | str | None = None, force: bool = False) -> dict[str, Any]:
    """Fold every changed transcript into ``conversation_usage``.

    A file is re-read only when its size or mtime moved, so keeping 116 conversations
    current costs a stat() per conversation plus the bytes of the ones that grew. At most
    ``MAX_REREADS_PER_SCAN`` files are re-read per run; the rest stay pending and are
    picked up by the next scan (never-scanned files first).
    """
    base = transcript_root(root)
    started = time.time()
    if not base.is_dir():
        return {"ok": False, "error": "no-transcript-dir", "root": str(base), "changed": 0}
    changed = 0
    sessions = 0
    requests = 0
    skipped = 0
    files = 0
    pending: list[tuple[Path, tuple[int, int], bool]] = []
    for path in sorted(base.glob("*/*.jsonl")):
        files += 1
        try:
            stat = path.stat()
        except OSError:
            continue
        stamp = (int(stat.st_size), int(stat.st_mtime * 1000))
        state = store.transcript_state(str(path))
        if not force and state == stamp:
            skipped += 1
            continue
        # Never-scanned files first. Slicing the sorted glob before this check used to
        # starve every transcript past the cap forever; limiting the re-reads instead
        # lets the next run pick up whatever this one did not reach.
        pending.append((path, stamp, state is not None))
    pending.sort(key=lambda item: item[2])
    for path, stamp, _scanned_before in pending[:MAX_REREADS_PER_SCAN]:
        row = aggregate_transcript(path)
        if row:
            store.upsert_conversation_usage(row)
            sessions += 1
            requests += int(row["requests"])
        store.transcript_mark(
            str(path),
            size=stamp[0],
            mtime_ms=stamp[1],
            session_id=str(row["session_id"]) if row else path.stem,
        )
        changed += 1
    return {
        "ok": True,
        "root": str(base),
        "files": files,
        "pending": len(pending),
        "changed": changed,
        "skipped": skipped,
        "sessions": sessions,
        "requests": requests,
        "scan_ms": int((time.time() - started) * 1000),
    }
