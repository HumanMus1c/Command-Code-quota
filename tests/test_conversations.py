"""Per-conversation metrics, recomputed from the host's own transcripts.

Three claims get pinned here, because each one has been the cause of a wrong board before:
a rescan must not double-count, the numbers must survive everything that prunes the rest,
and the whole path must work with no credential configured at all (the transcripts are on
this disk regardless of whether the billing API answers).
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from app import transcripts
from app.server import QuotaService
from app.store import Store


def entry(kind: str, stamp: str, **fields) -> str:
    return json.dumps({"type": kind, "timestamp": stamp, **fields})


def usage(stamp: str, *, model: str, out: int, inp: int = 1000, cost: float = 0.01, **extra) -> str:
    return entry(
        "message",
        stamp,
        model=model,
        message={"role": "assistant"},
        usage={"inputTokens": inp, "outputTokens": out,
               "cacheReadTokens": extra.get("cache_read", 0),
               "cacheWriteTokens": extra.get("cache_write", 0),
               "costUsd": cost},
    )


class TranscriptAggregateTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "projects"
        self.project = self.root / "d-x-demo"
        self.project.mkdir(parents=True)
        self.session = "11111111-2222-3333-4444-555555555555"

    def write(self, *lines: str, session: str | None = None) -> Path:
        path = self.project / f"{session or self.session}.jsonl"
        path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        return path

    def test_a_conversation_folds_into_totals(self) -> None:
        path = self.write(
            entry("session", "2026-10-18T01:00:00Z", id=self.session, cwd="C:/secret/path"),
            usage("2026-10-18T01:00:10Z", model="deepseek/deepseek-v4.1-flash", out=400, cost=0.02),
            usage("2026-10-18T01:00:40Z", model="deepseek/deepseek-v4.1-flash", out=600, cost=0.03),
            usage("2026-10-18T01:01:00Z", model="z-ai/glm-5.3-flash", out=100, inp=2000, cost=0.0),
        )
        row = transcripts.aggregate_transcript(path)
        self.assertIsNotNone(row)
        assert row
        self.assertEqual(row["session_id"], self.session, "the file name is the join key")
        self.assertEqual(row["project_slug"], "d-x-demo")
        self.assertEqual(row["requests"], 3)
        self.assertEqual(row["tokens_out"], 1100)
        self.assertEqual(row["tokens_in"], 4000)
        self.assertAlmostEqual(row["cost_usd"], 0.05, places=6)
        self.assertEqual(row["model"], "deepseek/deepseek-v4.1-flash", "the dominant model")
        self.assertEqual(row["models"], 2)
        # 10 s + 30 s + 20 s of parent-to-answer gaps, all inside the 30 min bound
        self.assertEqual(row["busy_ms"], 60_000)
        self.assertEqual(row["first_ms"], transcripts._to_ms("2026-10-18T01:00:00Z"))
        self.assertEqual(row["last_ms"], transcripts._to_ms("2026-10-18T01:01:00Z"))

    def test_no_absolute_path_is_kept(self) -> None:
        # The transcript's own `cwd` is a real filesystem path; the slug is enough to say
        # which project it was, and D-5 does not extend to exporting where the user keeps
        # their code.
        path = self.write(
            entry("session", "2026-10-18T01:00:00Z", cwd=str(self.project)),
            usage("2026-10-18T01:00:05Z", model="m/x", out=10),
        )
        row = transcripts.aggregate_transcript(path)
        assert row
        self.assertNotIn(str(self.root), json.dumps(row))
        self.assertEqual(row["project_slug"], "d-x-demo")

    def test_a_transcript_with_no_calls_produces_no_row(self) -> None:
        path = self.write(entry("session", "2026-10-18T01:00:00Z", id=self.session))
        self.assertIsNone(transcripts.aggregate_transcript(path))

    def test_a_half_written_line_is_tolerated(self) -> None:
        path = self.write(
            usage("2026-10-18T01:00:05Z", model="m/x", out=10),
            '{"type":"message","timestamp":"2026-10-18T01:0',
        )
        row = transcripts.aggregate_transcript(path)
        assert row
        self.assertEqual(row["requests"], 1)

    def test_a_gap_beyond_the_bound_is_not_billed_as_busy_time(self) -> None:
        path = self.write(
            usage("2026-10-18T01:00:05Z", model="m/x", out=10),
            usage("2026-10-18T09:00:05Z", model="m/x", out=10),  # eight hours later
        )
        row = transcripts.aggregate_transcript(path)
        assert row
        self.assertEqual(row["requests"], 2)
        self.assertEqual(row["busy_ms"], 0, "the user was away, the model was not writing")


class ConversationStoreTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.store = Store(Path(self._tmp.name) / "t.db")
        self.addCleanup(self.store.close)

    def row(self, **fields) -> dict:
        record = {
            "session_id": "s-1", "project_slug": "d-x", "model": "m/x", "models": 1,
            "requests": 2, "tokens_in": 2000, "tokens_out": 500,
            "cache_read": 10, "cache_write": 5, "cost_usd": 0.03,
            "first_ms": 1_790_000_000_000, "last_ms": 1_790_000_100_000, "busy_ms": 40_000,
            "transcript_bytes": 4096,
        }
        record.update(fields)
        return record

    def test_a_rescan_replaces_the_totals_instead_of_adding_them(self) -> None:
        # The double-count trap: the same conversation folded in twice must not read as
        # twice the traffic, because the scan recomputes from the whole file each time.
        self.store.upsert_conversation_usage(self.row(requests=2, tokens_out=500))
        self.store.upsert_conversation_usage(self.row(requests=3, tokens_out=900))
        rows = self.store.conversation_usage_list()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["requests"], 3)
        self.assertEqual(rows[0]["tokens_out"], 900)

    def test_a_conversation_survives_prune(self) -> None:
        # "指标数据不再自动清空": prune() shortens the quota history and must never take the
        # per-conversation table with it.
        self.store.upsert_conversation_usage(self.row())
        self.store.save_settings({"history_retention_days": 1})
        self.store.prune()
        self.assertEqual(len(self.store.conversation_usage_list()), 1)

    def test_list_orders_by_newest_and_filters_by_range(self) -> None:
        self.store.upsert_conversation_usage(self.row(session_id="old", last_ms=1_000, first_ms=900))
        self.store.upsert_conversation_usage(self.row(session_id="new", last_ms=9_000, first_ms=8_000))
        self.assertEqual([r["session_id"] for r in self.store.conversation_usage_list()], ["new", "old"])
        recent = self.store.conversation_usage_list(since_ms=5_000)
        self.assertEqual([r["session_id"] for r in recent], ["new"])

    def test_an_empty_session_id_is_not_a_row(self) -> None:
        self.store.upsert_conversation_usage(self.row(session_id="  "))
        self.assertEqual(self.store.conversation_usage_list(), [])


class ConversationScanTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": self._tmp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = Path(self._tmp.name) / "projects" / "d-x-demo"
        self.root.mkdir(parents=True)
        self.transcript = self.root / "aaaa.jsonl"
        self.transcript.write_text(
            entry("session", "2026-10-18T01:00:00Z", id="aaaa") + "\n"
            + usage("2026-10-18T01:00:10Z", model="m/x", out=100) + "\n",
            encoding="utf-8",
        )
        self.store = Store(Path(self._tmp.name) / "c.db")
        self.addCleanup(self.store.close)

    def test_scan_is_incremental_and_repeats_cleanly(self) -> None:
        first = transcripts.scan(self.store, root=self.transcript.parent.parent)
        self.assertTrue(first["ok"])
        self.assertEqual((first["changed"], first["sessions"], first["requests"]), (1, 1, 1))
        second = transcripts.scan(self.store, root=self.transcript.parent.parent)
        self.assertEqual((second["changed"], second["skipped"]), (0, 1), "unchanged file, no re-read")
        with self.transcript.open("a", encoding="utf-8") as stream:
            stream.write(usage("2026-10-18T01:01:00Z", model="m/x", out=250) + "\n")
        third = transcripts.scan(self.store, root=self.transcript.parent.parent)
        self.assertEqual(third["changed"], 1)
        rows = self.store.conversation_usage_list()
        self.assertEqual(len(rows), 1, "one conversation, not one row per scan")
        self.assertEqual(rows[0]["requests"], 2)
        self.assertEqual(rows[0]["tokens_out"], 350, "the appended call, without double-counting")

    def test_transcripts_past_the_first_page_are_not_starved(self) -> None:
        # The cap limits re-reads, not the enumeration. Slicing the sorted glob first used
        # to leave files 401+ unread forever, even when everything before them was settled.
        root = Path(self._tmp.name) / "many" / "d-bulk"
        root.mkdir(parents=True)
        for index in range(405):
            (root / f"c{index:04d}.jsonl").write_text(
                usage("2026-10-18T01:00:10Z", model="m/x", out=index + 1) + "\n",
                encoding="utf-8",
            )
        first = transcripts.scan(self.store, root=root.parent)
        self.assertEqual((first["files"], first["pending"], first["changed"]), (405, 405, 400))
        second = transcripts.scan(self.store, root=root.parent)
        self.assertEqual((second["pending"], second["changed"], second["skipped"]), (5, 5, 400))
        third = transcripts.scan(self.store, root=root.parent)
        self.assertEqual((third["pending"], third["changed"], third["skipped"]), (0, 0, 405))
        self.assertEqual(len(self.store.conversation_usage_list(limit=500)), 405)

    def test_the_root_can_be_pointed_at_a_fixture(self) -> None:
        with mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_TRANSCRIPTS": str(self.transcript.parent.parent)}):
            self.assertEqual(transcripts.transcript_root(), self.transcript.parent.parent)
        with mock.patch.dict(os.environ, {}):
            self.assertTrue(str(transcripts.transcript_root()).endswith(os.path.join(".commandcode", "projects")))


class ConversationServiceTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "projects"
        self.project = self.root / "d-x-demo"
        self.project.mkdir(parents=True)
        (self.project / "s1.jsonl").write_text(
            usage("2026-10-18T01:00:10Z", model="m/x", out=100, inp=2000, cost=0.02) + "\n"
            + usage("2026-10-18T01:00:30Z", model="m/x", out=300, inp=2000, cost=0.04) + "\n",
            encoding="utf-8",
        )
        # Pin the transcript root: a service test that forgets this scans the developer's own
        # ~/.commandcode/projects and passes for entirely the wrong reason.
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

    def test_conversations_are_computed_with_no_credential_at_all(self) -> None:
        # The whole point of reading transcripts: no billing session, no carrier, still an
        # answer about the past conversations.
        self.assertFalse(self.service.configured())
        result = self.service.scan_conversations(force=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["root"], str(self.root), "it must read the fixture, not the home dir")
        self.assertEqual(result["requests"], 2)
        payload = self.service.conversations()
        self.assertEqual(payload["totals"]["conversations"], 1)
        self.assertEqual(payload["conversations"][0]["tokens_out"], 400)
        self.assertAlmostEqual(payload["totals"]["cost_usd"], 0.06, places=6)

    def test_the_scan_throttles_itself_but_a_force_overrides_it(self) -> None:
        self.service.scan_conversations(force=True)
        throttled = self.service.scan_conversations()
        self.assertTrue(throttled.get("deferred"), "a tick that is not due must not re-read")
        forced = self.service.scan_conversations(force=True)
        self.assertNotIn("deferred", forced)

    def test_range_and_project_filters_reach_the_panel(self) -> None:
        self.service.scan_conversations(force=True)
        self.assertEqual(len(self.service.conversations(range_key="all")["conversations"]), 1)
        self.assertEqual(self.service.conversations(range_key="today")["range"], "today")
        self.assertEqual(self.service.conversations(range_key="bogus")["range"], "bogus")
        self.assertIn("d-x-demo", self.service.conversations()["projects"])

    def test_the_digest_answers_for_a_conversation_this_process_never_watched(self) -> None:
        # Measured on the real host: a conversation opened in a new process answers
        # `sessionStats.tokens = 0` while its transcript holds 1326 priced calls. The readout
        # cannot ask (page CSP), so these totals ride the payload, keyed by the very id the
        # board reads out of `getAppState()`.
        self.service.scan_conversations(force=True)
        digest = self.service.conversation_digest()
        self.assertEqual(list(digest), ["s1"])
        self.assertEqual(
            digest["s1"],
            {"tokens": 4400, "requests": 2, "cache_read": 0, "input": 4000, "cost": 0.06},
        )

    def test_a_row_carries_both_halves_of_its_own_cache_share(self) -> None:
        # The cache chip recomputes per conversation, so the row must ship the two counts
        # rather than a pre-divided ratio - a ratio could not be reconciled with the
        # account-wide number, and the two are meant to be the same formula over two pools.
        (self.project / "s-cache.jsonl").write_text(
            usage("2026-10-18T03:00:00Z", model="m/x", out=10, inp=200, cache_read=1800) + "\n",
            encoding="utf-8",
        )
        self.service.scan_conversations(force=True)
        row = self.service.conversation_digest()["s-cache"]
        self.assertEqual((row["cache_read"], row["input"]), (1800, 200))
        self.assertAlmostEqual(row["cache_read"] / (row["cache_read"] + row["input"]) * 100, 90.0, places=2)

    def test_the_digest_carries_numbers_only_and_stays_inside_its_bound(self) -> None:
        for index in range(6):
            (self.project / f"p{index}.jsonl").write_text(
                usage(f"2026-10-18T02:0{index}:00Z", model="m/x", out=10 + index, inp=100) + "\n",
                encoding="utf-8",
            )
        self.service.scan_conversations(force=True)
        digest = self.service.conversation_digest(limit=3)
        # The bound is real: this map is serialised into a host-side script call on every push.
        self.assertEqual(len(digest), 3, "only the newest conversations travel")
        for row in digest.values():
            self.assertEqual(set(row), {"tokens", "requests", "cache_read", "input", "cost"})
        self.assertEqual(max(row["tokens"] for row in digest.values()), 115)
        # A model name, a project slug or any message text here would be host data leaving the
        # database and entering a page this plugin does not own (spec D-5).
        blob = json.dumps(digest)
        self.assertNotIn("m/x", blob)
        self.assertNotIn("d-x-demo", blob)


class ConversationRouteTestCase(unittest.TestCase):
    """One HTTP round trip, because the panel and the service are separate processes."""

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="ccq-convs-route-"))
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

        self.server = server
        self.service = server.QuotaService()
        self.addCleanup(self.service.store.close)
        _host, port = server.start_server(host="127.0.0.1", port=0, service=self.service)
        self.port = port
        self.addCleanup(server.stop_server)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def get(self, path: str) -> dict:
        with self.opener.open(f"http://127.0.0.1:{self.port}{path}", timeout=5) as reply:
            return json.loads(reply.read().decode("utf-8"))

    def post(self, path: str) -> dict:
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=b"{}", method="POST")
        with self.opener.open(request, timeout=5) as reply:
            return json.loads(reply.read().decode("utf-8"))

    def test_scan_then_read(self) -> None:
        scanned = self.post("/api/conversations/scan")
        self.assertTrue(scanned["ok"], scanned)
        self.assertEqual(scanned["requests"], 1)
        payload = self.get("/api/conversations?range=all&limit=10")
        self.assertEqual(payload["totals"]["conversations"], 1)
        self.assertEqual(payload["conversations"][0]["tokens_out"], 120)
        self.assertEqual(payload["conversations"][0]["project_slug"], "d-route")


if __name__ == "__main__":
    unittest.main()
