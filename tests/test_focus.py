"""The HUD's focus contract: which chat is on screen, and how full its context is.

The native mod is the only process that can see the host's focused session id, so it posts
a small heartbeat to ``POST /api/focus``. The service keeps it in memory and republishes it
inside ``/api/payload``; the HUD reads the chat's cost from the ``conversations`` map that
already travels there. A missing focus is absence, never a guessed conversation.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
import urllib.request
from unittest import mock

from app import server


class FocusRouteTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        patcher = mock.patch.dict(
            os.environ, {"COMMANDCODE_QUOTA_DATA": self._tmp.name}
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.service = server.QuotaService(demo=True)
        self.addCleanup(self.service.store.close)
        self.addCleanup(self.service.stop)
        _host, port = server.start_server(
            host="127.0.0.1", port=0, service=self.service
        )
        self.port = port
        self.addCleanup(server.stop_server)
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def post(self, body: object) -> tuple[int, dict]:
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/focus",
            data=json.dumps(body).encode("utf-8"),
            headers={"content-type": "application/json"},
            method="POST",
        )
        with self.opener.open(request, timeout=5) as reply:
            return reply.status, json.loads(reply.read().decode("utf-8"))

    def payload(self) -> dict:
        with self.opener.open(
            f"http://127.0.0.1:{self.port}/api/payload", timeout=5
        ) as reply:
            return json.loads(reply.read().decode("utf-8"))

    def test_a_heartbeat_lands_in_the_payload_with_the_hosts_context(self) -> None:
        session = "11111111-2222-3333-4444-555555555555"
        status, reply = self.post(
            {
                "session_id": session,
                "context": {"tokens": 68_000, "window": 200_000, "percent": 34},
            }
        )
        self.assertEqual(status, 200)
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["focus"]["session_id"], session)

        focus = self.payload()["focus"]
        self.assertEqual(focus["session_id"], session)
        self.assertEqual(focus["context_tokens"], 68_000)
        self.assertEqual(focus["context_window"], 200_000)
        self.assertAlmostEqual(focus["context_percent"], 34.0, places=1)
        self.assertGreater(focus["at"], 0)

    def test_counts_are_enough_when_the_host_reports_no_percent(self) -> None:
        # getContextUsage() can answer tokens and window while leaving percent to the
        # consumer; recomputing it here keeps the HUD's one number correct.
        status, reply = self.post(
            {
                "session_id": "session-2",
                "context": {"tokens": 50_000, "window": 200_000},
            }
        )
        self.assertEqual(status, 200)
        self.assertTrue(reply["ok"], reply)
        self.assertAlmostEqual(reply["focus"]["context_percent"], 25.0, places=1)

    def test_a_session_without_context_still_names_the_conversation(self) -> None:
        # The HUD can show that chat's cost from `conversations` even when the host cannot
        # answer the context question yet. The missing percent stays null, never zero.
        status, reply = self.post({"session_id": "session-3"})
        self.assertEqual(status, 200)
        focus = reply["focus"]
        self.assertEqual(focus["session_id"], "session-3")
        self.assertIsNone(focus["context_percent"])
        self.assertIsNone(focus["context_tokens"])
        self.assertIsNone(focus["context_window"])

    def test_a_bad_session_is_refused_with_a_reason_not_a_crash(self) -> None:
        status, reply = self.post({"session_id": "../not-a-session", "context": {}})
        self.assertEqual(status, 200)
        self.assertFalse(reply["ok"], reply)
        self.assertEqual(reply["error"], "session-id-invalid")

    def test_clear_removes_the_focus_from_the_payload(self) -> None:
        self.post({"session_id": "session-4", "context": {"percent": 12}})
        self.assertIsNotNone(self.payload()["focus"])
        status, reply = self.post({"clear": True})
        self.assertEqual(status, 200)
        self.assertTrue(reply["ok"], reply)
        self.assertIsNone(self.payload()["focus"])

    def test_an_old_heartbeat_expires_instead_of_describing_a_closed_chat(self) -> None:
        now = 1_000_000
        with mock.patch.object(server, "_now_ms", return_value=now):
            self.service.record_focus(
                {"session_id": "session-5", "context": {"percent": 40}}
            )
            self.assertIsNotNone(self.service.focus())
        with mock.patch.object(
            server, "_now_ms", return_value=now + server.FOCUS_STALE_MS + 1
        ):
            self.assertIsNone(self.service.focus())


if __name__ == "__main__":
    unittest.main()
