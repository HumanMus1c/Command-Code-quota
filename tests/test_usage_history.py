"""Local usage ledger: per-request rows folded from the host's own transcripts.

The ledger exists because a per-conversation total cannot answer "which day/model
spent it". Four claims are pinned here: the ledger is replace-not-append, it never
carries message text, a truncated transcript removes what it used to contribute, and
a database upgraded from before the ledger backfills without a manual command.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
import urllib.request
from datetime import datetime
from pathlib import Path
from unittest import mock

from app import transcripts
from app.server import QuotaService
from app.store import Store


def entry(kind: str, stamp: str, **fields) -> str:
    return json.dumps({"type": kind, "timestamp": stamp, **fields})


def usage(
    stamp: str,
    *,
    model: str,
    out: int,
    inp: int = 1000,
    cost: float = 0.01,
    cache_read: int = 0,
    cache_write: int = 0,
) -> str:
    return entry(
        "message",
        stamp,
        model=model,
        message={"role": "assistant", "content": "SECRET-TEXT-MUST-NOT-LEAVE"},
        usage={
            "inputTokens": inp,
            "outputTokens": out,
            "cacheReadTokens": cache_read,
            "cacheWriteTokens": cache_write,
            "costUsd": cost,
        },
    )


def local_day(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d")


class LedgerReadTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.project = Path(self._tmp.name) / "d-x-demo"
        self.project.mkdir(parents=True)
        self.path = self.project / "s1.jsonl"
        self.path.write_text(
            usage("2026-10-18T01:00:10Z", model="m/a", out=300, cost=0.02) + "\n"
            + usage("2026-10-18T01:05:10Z", model="m/a", out=200, cost=0.01, cache_read=500) + "\n"
            + usage("2026-10-18T01:06:10Z", model="m/b", out=100, inp=2000, cost=0.0) + "\n",
            encoding="utf-8",
        )

    def test_one_row_per_call_carries_the_same_numbers_as_the_total(self) -> None:
        row, ledger = transcripts.read_transcript(self.path)
        assert row
        self.assertEqual(len(ledger), row["requests"])
        self.assertEqual(sum(item["tokens_in"] for item in ledger), row["tokens_in"])
        self.assertEqual(sum(item["tokens_out"] for item in ledger), row["tokens_out"])
        self.assertEqual(sum(item["cache_read"] for item in ledger), row["cache_read"])
        self.assertAlmostEqual(sum(item["cost_usd"] for item in ledger), row["cost_usd"], places=6)
        self.assertEqual({item["model"] for item in ledger}, {"m/a", "m/b"})
        self.assertEqual(ledger[0]["at_ms"], transcripts._to_ms("2026-10-18T01:00:10Z"))

    def test_the_aggregate_wrapper_is_unchanged(self) -> None:
        self.assertEqual(
            transcripts.aggregate_transcript(self.path),
            transcripts.read_transcript(self.path)[0],
        )

    def test_an_undated_call_keeps_its_row_but_no_day(self) -> None:
        self.path.write_text(
            entry("message", "", model="m/x", usage={"outputTokens": 7}) + "\n",
            encoding="utf-8",
        )
        row, ledger = transcripts.read_transcript(self.path)
        assert row
        self.assertEqual(ledger[0]["at_ms"], 0)
        self.assertEqual(row["requests"], 1)


class LedgerStoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = Store(Path(self._tmp.name) / "l.db")
        self.addCleanup(self.store.close)

    def row(self, **fields) -> dict:
        record = {
            "session_id": "s-1",
            "project_slug": "d-x",
            "model": "m/a",
            "models": 1,
            "requests": 2,
            "tokens_in": 2000,
            "tokens_out": 500,
            "cache_read": 0,
            "cache_write": 0,
            "cost_usd": 0.03,
            "first_ms": 1_792_285_210_000,
            "last_ms": 1_792_285_270_000,
            "busy_ms": 0,
            "transcript_bytes": 10,
        }
        record.update(fields)
        return record

    def ledger(self, **overrides) -> list[dict]:
        rows = [
            {"at_ms": 1_792_285_210_000, "model": "m/a", "tokens_in": 1000,
             "tokens_out": 300, "cost_usd": 0.02},
            {"at_ms": 1_792_285_270_000, "model": "m/b", "tokens_in": 1000,
             "tokens_out": 200, "cost_usd": 0.01, "cache_read": 500},
        ]
        for item, extra in zip(rows, overrides.get("patches", [{}, {}])):
            item.update(extra)
        return rows

    def test_replace_is_idempotent_and_sums_match_the_total(self) -> None:
        self.store.replace_conversation_usage(self.row(), self.ledger())
        self.store.replace_conversation_usage(self.row(), self.ledger())
        summary = self.store.usage_ledger_summary()
        self.assertEqual(summary["totals"]["requests"], 2)
        self.assertEqual(summary["totals"]["tokens_in"], 2000)
        self.assertEqual(summary["totals"]["tokens_out"], 500)
        self.assertEqual(summary["totals"]["cache_read"], 500)
        self.assertAlmostEqual(summary["totals"]["cost_usd"], 0.03, places=6)
        total = self.store.conversation_usage_list()[0]
        self.assertEqual(total["requests"], summary["totals"]["requests"])
        self.assertEqual(total["tokens_out"], summary["totals"]["tokens_out"])

    def test_days_and_models_are_grouped_and_range_filtered(self) -> None:
        self.store.replace_conversation_usage(self.row(), self.ledger())
        summary = self.store.usage_ledger_summary()
        day = local_day(1_792_285_210_000)
        self.assertEqual([item["day"] for item in summary["days"]], [day])
        self.assertEqual(set(summary["days"][0]["models"]), {"m/a", "m/b"})
        self.assertEqual(summary["days"][0]["total"], 2500)
        self.assertEqual(summary["models"], ["m/a", "m/b"])
        self.assertEqual(
            self.store.usage_ledger_summary(since_ms=1_792_285_260_000)["totals"]["requests"], 1
        )

    def test_undated_rows_stay_out_of_totals_and_days(self) -> None:
        rows = self.ledger()
        rows.append({"at_ms": 0, "model": "m/x", "tokens_in": 50, "tokens_out": 5})
        self.store.replace_conversation_usage(self.row(), rows)
        summary = self.store.usage_ledger_summary()
        self.assertEqual(summary["totals"]["requests"], 2)
        self.assertEqual(summary["unknown"], {"requests": 1, "tokens_total": 55})
        self.assertEqual(sum(item["requests"] for item in summary["days"]), 2)

    def test_prune_never_takes_the_ledger(self) -> None:
        self.store.replace_conversation_usage(self.row(), self.ledger())
        self.store.save_settings({"history_retention_days": 1})
        self.store.prune()
        self.assertEqual(self.store.usage_ledger_summary()["totals"]["requests"], 2)

    def test_remove_deletes_totals_and_rows_together(self) -> None:
        self.store.replace_conversation_usage(self.row(), self.ledger())
        self.store.remove_conversation_usage("s-1")
        self.assertEqual(self.store.conversation_usage_list(), [])
        self.assertEqual(self.store.usage_ledger_summary()["totals"]["requests"], 0)

    def test_the_table_holds_no_message_text(self) -> None:
        self.store.replace_conversation_usage(self.row(), self.ledger())
        with self.store._lock:
            rows = self.store._conn.execute("SELECT * FROM usage_ledger").fetchall()
        self.assertNotIn("SECRET", json.dumps([dict(row) for row in rows]))


class LedgerScanTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(
            os.environ,
            {
                "COMMANDCODE_QUOTA_DATA": self._tmp.name,
                "COMMANDCODE_QUOTA_TRANSCRIPTS": str(Path(self._tmp.name) / "projects"),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.project = Path(self._tmp.name) / "projects" / "d-x-demo"
        self.project.mkdir(parents=True)
        self.transcript = self.project / "s1.jsonl"
        self.transcript.write_text(
            usage("2026-10-18T01:00:10Z", model="m/a", out=100) + "\n"
            + usage("2026-10-18T01:01:10Z", model="m/b", out=200) + "\n",
            encoding="utf-8",
        )
        self.store = Store(Path(self._tmp.name) / "s.db")
        self.addCleanup(self.store.close)

    def test_scan_writes_rows_and_marks_the_ledger_checkpoint(self) -> None:
        first = transcripts.scan(self.store)
        self.assertEqual((first["ledger_rows"], first["ledger_backfill_remaining"]), (2, 0))
        self.assertEqual(self.store.usage_ledger_summary()["totals"]["requests"], 2)
        second = transcripts.scan(self.store)
        self.assertEqual((second["changed"], second["skipped"], second["ledger_rows"]), (0, 1, 0))

    def test_an_old_checkpoint_backfills_without_a_manual_rescan(self) -> None:
        transcripts.scan(self.store)
        # Simulate a database written before usage_ledger existed: the file is settled
        # but its ledger checkpoint is still zero.
        with self.store._lock:
            self.store._conn.execute("UPDATE transcript_scan SET ledger_at = 0")
            self.store._conn.execute("DELETE FROM usage_ledger")
            self.store._conn.commit()
        again = transcripts.scan(self.store)
        self.assertEqual((again["changed"], again["ledger_rows"]), (1, 2))
        self.assertEqual(self.store.usage_ledger_summary()["totals"]["requests"], 2)
        third = transcripts.scan(self.store)
        self.assertEqual(third["changed"], 0, "backfill happens exactly once")

    def test_a_transcript_rewritten_without_calls_drops_its_rows(self) -> None:
        transcripts.scan(self.store)
        self.transcript.write_text(
            entry("session", "2026-10-18T02:00:00Z", id="s1") + "\n", encoding="utf-8"
        )
        result = transcripts.scan(self.store)
        self.assertEqual(result["changed"], 1)
        self.assertEqual(self.store.conversation_usage_list(), [])
        self.assertEqual(self.store.usage_ledger_summary()["totals"]["requests"], 0)


class UsageHistoryServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "projects"
        self.project = self.root / "d-x-demo"
        self.project.mkdir(parents=True)
        (self.project / "s1.jsonl").write_text(
            usage("2026-10-18T01:00:10Z", model="m/a", out=100, cost=0.02) + "\n"
            + usage("2026-10-18T01:01:10Z", model="m/b", out=200, cost=0.03) + "\n",
            encoding="utf-8",
        )
        patcher = mock.patch.dict(
            os.environ,
            {
                "COMMANDCODE_QUOTA_DATA": self._tmp.name,
                "COMMANDCODE_QUOTA_TRANSCRIPTS": str(self.root),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        self.service = QuotaService()
        self.service.clear_key()
        self.addCleanup(self.service.store.close)

    def test_history_answers_with_no_credential(self) -> None:
        self.assertFalse(self.service.configured())
        self.service.scan_conversations(force=True)
        payload = self.service.usage_history(range_key="all")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["source"], "local-transcripts")
        self.assertEqual(payload["totals"]["requests"], 2)
        self.assertAlmostEqual(payload["totals"]["cost_usd"], 0.05, places=6)
        self.assertEqual(payload["conversations"], 1)
        self.assertEqual(set(payload["models"]), {"m/a", "m/b"})
        self.assertEqual(len(payload["days"]), 1)
        self.assertEqual(payload["days"][0]["models"]["m/a"]["tokens_out"], 100)
        self.assertEqual(payload["ledger_backfill_remaining"], 0)

    def test_ranges_are_whitelisted_and_ninety_days_is_real(self) -> None:
        self.assertEqual(self.service.usage_history(range_key="bogus")["range"], "30d")
        self.assertEqual(self.service.usage_history(range_key="90d")["range"], "90d")


class UsageHistoryRouteTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="ccq-history-route-"))
        self.addCleanup(shutil.rmtree, self._tmp, True)
        patcher = mock.patch.dict(
            os.environ,
            {
                "COMMANDCODE_QUOTA_DATA": str(self._tmp),
                "COMMANDCODE_QUOTA_TRANSCRIPTS": str(self._tmp / "projects"),
            },
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        project = self._tmp / "projects" / "d-route"
        project.mkdir(parents=True)
        (project / "r1.jsonl").write_text(
            usage("2026-10-18T01:00:10Z", model="m/x", out=120) + "\n", encoding="utf-8"
        )
        from app import server

        self.service = server.QuotaService()
        self.addCleanup(self.service.store.close)
        _host, port = server.start_server(host="127.0.0.1", port=0, service=self.service)
        self.port = port
        self.addCleanup(server.stop_server)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, path: str) -> dict:
        with self.opener.open(f"http://127.0.0.1:{self.port}{path}", timeout=5) as reply:
            return json.loads(reply.read().decode("utf-8"))

    def test_history_reads_over_http_without_a_key(self) -> None:
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/conversations/scan", data=b"{}", method="POST"
        )
        with self.opener.open(request, timeout=5) as reply:
            self.assertTrue(json.loads(reply.read().decode("utf-8"))["ok"])
        payload = self.get("/api/usage/history?range=all")
        self.assertEqual(payload["source"], "local-transcripts")
        self.assertEqual(payload["totals"]["requests"], 1)
        self.assertEqual(payload["days"][0]["models"]["m/x"]["tokens_out"], 120)


if __name__ == "__main__":
    unittest.main()
