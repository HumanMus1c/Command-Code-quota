"""M-4: the carrier's per-request records turn into a rate source.

`POST /api/usage/local` is the write side of the only streaming time this machine can
know about: the host's account counters are cached aggregates and its bridge carries no
durations, so without this writer `rates.basis` is structurally "none" and every
per-second figure on the board is a dash. The caller is our own carrier, but the port is
open to anything on this machine, so these tests treat the body as untrusted: the service
owns the local vocabulary and refuses rows that would publish a rate nobody measured.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from app.server import QuotaService, _activity_rates, _now_ms


class LocalUsageWriterTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._previous_data = os.environ.get("COMMANDCODE_QUOTA_DATA")
        os.environ["COMMANDCODE_QUOTA_DATA"] = self._tmp.name
        self.service = QuotaService()
        self.service.clear_key()
        self.now = _now_ms()

    def tearDown(self) -> None:
        self.service.store.close()
        if self._previous_data is None:
            os.environ.pop("COMMANDCODE_QUOTA_DATA", None)
        else:
            os.environ["COMMANDCODE_QUOTA_DATA"] = self._previous_data
        self._tmp.cleanup()

    def row(self, **fields) -> dict:
        record = {
            "id": "11111#1-1",
            "model": "deepseek/deepseek-v4.1-flash",
            "tokens_in": 40_000,
            "tokens_out": 600,
            "duration_ms": 5_000,
            "created_ms": self.now - 20_000,
            "cost_total": 0,
        }
        record.update(fields)
        return record

    def post(self, *records: dict) -> dict:
        return self.service.record_local_usage({"records": list(records)})

    def stored(self) -> list[dict]:
        page, _total = self.service.store.usage_records_page(page=1, page_size=20, range_key="today")
        return page

    def test_a_posted_row_carries_its_conversation_into_the_push(self) -> None:
        # The pace the board shows for THIS chat is Σ output over Σ measured span for this
        # session id alone. Without the label every measured call belongs to nobody, and
        # "how fast did this conversation run" has no answer anywhere on the machine.
        session = "11111111-2222-3333-4444-555555555555"
        self.post(self.row(session=session),
                  self.row(id="11111#1-2", tokens_out=300, duration_ms=3_000,
                           created_ms=self.now - 4_000, session=session))
        entry = self.service.conversation_digest()[session]
        self.assertEqual((entry["out"], entry["active_ms"], entry["requests"]), (900, 8_000, 2))
        # A conversation the scanner has not read yet carries no cost and no token total:
        # those would read as a measured zero rather than as not yet known (D-2).
        self.assertNotIn("cost", entry)
        self.assertNotIn("tokens", entry)

    def test_a_bad_session_label_drops_the_label_not_the_measurement(self) -> None:
        # A correctly timed call is worth more than the label attached to it, and the rate
        # maths must not lose a row because a caller sent something that is not an id.
        self.post(self.row(session="../../etc/passwd"))
        self.assertEqual(self.stored()[0]["tokens_out"], 600)
        self.assertEqual(self.service.conversation_digest(), {})

    def test_a_caller_cannot_write_the_stored_column_directly(self) -> None:
        # The body field is `session`; `session_id` is this service's own column name and is
        # not a knob. Same rule as `status`/`entry_type`/`mode` above.
        self.post(self.row(session_id="injected", session=""))
        self.assertEqual(self.service.conversation_digest(), {})

    def test_two_calls_become_a_real_throughput(self) -> None:
        # This is M-4's acceptance figure: the basis leaves "none" and tok/s is divided by
        # the time the carrier actually watched the calls take (D-7).
        self.post(self.row(), self.row(id="11111#1-2", tokens_out=900, duration_ms=8_000,
                                       created_ms=self.now - 4_000))
        rates = self.service.live()["rates"]
        self.assertEqual(rates["basis"], "active_span")
        self.assertEqual(rates["requests"], 2)
        self.assertAlmostEqual(rates["tokens_per_sec"], 1500 / 13, delta=0.2)
        self.assertIsNotNone(rates["requests_per_min"])

    def test_one_call_publishes_a_speed_but_no_request_rate(self) -> None:
        # A single request has a real duration, so tok/s is meaningful; requests/minute is
        # not, and saying so is the difference between a rate and a guess.
        self.post(self.row())
        rates = self.service.live()["rates"]
        self.assertEqual(rates["basis"], "single")
        self.assertAlmostEqual(rates["tokens_per_sec"], 120.0, delta=0.1)
        self.assertIsNone(rates["requests_per_min"])

    def test_the_service_owns_the_local_vocabulary(self) -> None:
        # A caller cannot relabel this service, mark its own rows as upstream billing, or
        # claim a request failed - those are judgements made here, not fields to be sent.
        self.post(self.row(status="failed", entry_type="api", mode="api", provider="upstream"))
        rows = self.stored()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["entry_type"], "mod")
        self.assertEqual(rows[0]["mode"], "live")
        self.assertEqual(rows[0]["status"], "completed")
        self.assertEqual(rows[0]["model"], "deepseek/deepseek-v4.1-flash")

    def test_a_row_without_a_model_name_is_not_a_blank_in_the_table(self) -> None:
        # The dashboard groups by model, and an empty label reads as "somebody's usage with
        # no owner" rather than as a host that did not name the call.
        self.post(self.row(model=""))
        self.assertEqual(self.stored()[0]["model"], "unknown")

    def test_a_structured_label_is_refused_rather_than_stringified(self) -> None:
        # str({"output": 5}) would be stored as a model name that looks like a real,
        # different model. A label is either a short string or it is absent.
        self.post(self.row(id="shape-model", model={"inputTokens": 5}))
        self.assertEqual(self.stored()[0]["model"], "unknown")
        self.assertFalse(self.post(self.row(id={"x": 1}))["ok"])

    def test_local_rows_never_read_as_failed_traffic(self) -> None:
        # The dashboard's success rate counts any status that is not "completed" as a
        # failure, so a stopReason written verbatim would have shown every local call as
        # one failed request.
        self.post(self.row(), self.row(id="11111#1-2", created_ms=self.now - 3_000))
        totals = self.service.store.usage_totals("today")
        self.assertEqual(totals["requests"], 2)
        self.assertEqual(totals["success_rate"], 100.0)
        self.assertEqual(totals["failed"], 0)

    def test_a_call_that_moved_no_tokens_is_absence(self) -> None:
        reply = self.post(self.row(tokens_in=0, tokens_out=0))
        self.assertFalse(reply["ok"])
        self.assertEqual(self.stored(), [])

    def test_out_of_range_numbers_are_dropped_not_clamped(self) -> None:
        # Clamping would keep the row alive with a plausible number nobody measured, which
        # is the failure shape this whole writer exists to avoid.
        bad_id = self.row(id="bad-id")
        bad_id["id"] = "11111#1 2\n3"  # a separator smuggled into the deduplication key
        bogus = [
            self.row(id="bad-tokens", tokens_in=10**12),
            self.row(id="bad-duration", duration_ms=10**9),
            self.row(id="bad-future", created_ms=self.now + 3_600_000),
            self.row(id="bad-stale", created_ms=self.now - 8 * 3_600_000),
            self.row(id="bad-negative", tokens_out=-5),
            self.row(id="bad-number", tokens_in="lots"),
            bad_id,
        ]
        for record in bogus:
            self.assertFalse(self.post(record)["ok"], record["id"])
        self.assertEqual(self.stored(), [])

    def test_an_absent_duration_is_kept_as_traffic_without_a_speed(self) -> None:
        # A request that was already in flight when the mod host mounted has tokens and no
        # pairing. It counts as traffic; it must not contribute to the denominator.
        reply = self.post(self.row(duration_ms=0))
        self.assertTrue(reply["ok"])
        rates = self.service.live()["rates"]
        self.assertEqual(rates["tokens_out"], 600)
        self.assertIsNone(rates["tokens_per_sec"])

    def test_a_cost_the_host_does_not_report_stays_absent(self) -> None:
        self.post(self.row(cost_total=1e9))
        self.assertEqual(self.stored()[0]["cost_total"], 0.0)

    def test_the_same_call_is_not_counted_twice(self) -> None:
        # The carrier retries a POST that did not land; the id is the only thing standing
        # between a retry and a doubled request count.
        self.post(self.row())
        again = self.post(self.row())
        self.assertEqual(again["inserted"], 0)
        self.assertEqual(len(self.stored()), 1)

    def test_upstream_sync_wins_when_it_can_write(self) -> None:
        # Per-request records arrive from the billing API too once a browser session
        # exists. Accepting both would describe every call twice and publish double the
        # real traffic, so the local writer stands down outright.
        self.service._browser_cookie = "session=abc"
        reply = self.post(self.row())
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "upstream-sync-active")
        self.assertEqual(self.stored(), [])

    def test_a_demo_instance_stamps_its_rows_demo(self) -> None:
        # D-11: synthetic and real must be machine-distinguishable, and the caller is not
        # the one that decides which it was.
        demo = QuotaService(demo=True)
        try:
            reply = demo.record_local_usage({"records": [self.row()]})
            self.assertTrue(reply["ok"])
            self.assertEqual(reply["mode"], "demo")
        finally:
            # Closed here, not in a cleanup: tearDown removes the temp directory, and on
            # Windows an open demo.db makes that removal fail two tests later.
            demo.store.close()

    def test_a_body_without_a_record_list_is_refused(self) -> None:
        for body in ({}, {"records": "x"}, {"records": []}, {"records": [None, 3, "s"]}):
            self.assertFalse(self.service.record_local_usage(body)["ok"], body)


class LocalUsageRouteTestCase(unittest.TestCase):
    """The route itself: one POST over loopback, answered in JSON, like the carrier sends it."""

    def setUp(self) -> None:
        self._tmp = Path(tempfile.mkdtemp(prefix="ccq-usage-route-"))
        self.addCleanup(shutil.rmtree, self._tmp, True)
        patcher = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(self._tmp)})
        patcher.start()
        self.addCleanup(patcher.stop)
        from app import server

        self.server = server
        self.service = server.QuotaService()
        self.addCleanup(self.service.store.close)
        _host, port = server.start_server(host="127.0.0.1", port=0, service=self.service)
        self.port = port
        self.addCleanup(server.stop_server)

    def send(self, payload: object) -> tuple[int, dict]:
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/usage/local",
            data=json.dumps(payload).encode("utf-8"),
            headers={"content-type": "application/json"},
            method="POST",
        )
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=5) as reply:
            return reply.status, json.loads(reply.read().decode("utf-8"))

    def test_a_posted_record_answers_and_shows_up_in_the_rate(self) -> None:
        now = _now_ms()
        status, reply = self.send({"records": [{"id": "route-1", "tokens_in": 1000, "tokens_out": 100,
                                               "duration_ms": 2000, "created_ms": now}]})
        self.assertEqual(status, 200)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(_activity_rates(
            self.service.store.usage_activity(window_ms=30 * 60_000)
        )["tokens_out"], 100)

    def poll(self, path: str) -> dict:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{self.port}{path}", timeout=5) as reply:
            return json.loads(reply.read().decode("utf-8"))

    def test_a_posted_call_reaches_the_board_as_tok_per_sec(self) -> None:
        # The whole point of M-4 in one assertion: a call the carrier watched becomes the
        # number the readout paints, with no widget change and no version bump in between.
        now = _now_ms()
        _status, reply = self.send({"records": [{"id": "route-2", "tokens_in": 1000, "tokens_out": 100,
                                                 "duration_ms": 2000, "created_ms": now}]})
        self.assertTrue(reply["ok"], reply)
        rates = self.poll("/api/payload")["rates"]
        self.assertAlmostEqual(rates["tokens_per_sec"], 50.0, delta=0.1)
        self.assertEqual(rates["basis"], "single")

    def test_a_refusal_is_a_200_with_the_reason(self) -> None:
        # The carrier is a fire-and-forget observer inside the user's host: a reason in the
        # JSON is something it can log, where a 4xx would look like a transport failure and
        # be retried forever.
        status, reply = self.send({"records": []})
        self.assertEqual(status, 200)
        self.assertFalse(reply["ok"])
        self.assertEqual(reply["error"], "records-must-be-a-non-empty-list")


if __name__ == "__main__":
    unittest.main()
