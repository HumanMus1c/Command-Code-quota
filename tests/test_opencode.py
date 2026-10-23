"""The OpenCode reader that feeds the console.

The wire formats and the reducer are ports of ``opencode-readout/src/collector.mjs``;
these tests pin the parts the console actually shows: discovery, credentials, the turn
denominators, and the promise that the password never reaches a response.
"""

from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app import opencode

TASKLIST = (
    '"opencode-cli.exe","18872","Console","1","273,984 K"\n'
    '"OpenCode.exe","7968","Console","1","79,008 K"\n'
)
NETSTAT = (
    "  TCP    127.0.0.1:28894        0.0.0.0:0              LISTENING       18872\n"
    "  TCP    127.0.0.1:43117        0.0.0.0:0              LISTENING       9999\n"
    "  TCP    127.0.0.1:28894        127.0.0.1:50000        ESTABLISHED     18872\n"
)


class ParseTests(unittest.TestCase):
    def test_only_the_cli_image_is_a_candidate(self) -> None:
        self.assertEqual(opencode.parse_cli_pids(TASKLIST), [18872])

    def test_only_loopback_listeners_owned_by_that_pid(self) -> None:
        self.assertEqual(opencode.parse_listening_ports(NETSTAT, 18872), [28894])

    def test_credentials_come_from_the_service_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "service.json"
            path.write_text(json.dumps({"password": "p"}), encoding="utf-8")
            self.assertEqual(
                opencode.load_auth(path), {"user": "opencode", "password": "p"}
            )

    def test_missing_or_empty_credentials_are_none(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "service.json"
            self.assertIsNone(opencode.load_auth(path))
            path.write_text(json.dumps({"password": ""}), encoding="utf-8")
            self.assertIsNone(opencode.load_auth(path))


class ReducerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.monitor = opencode.OpencodeMonitor(enabled=False)

    def test_a_two_step_turn_uses_per_request_spans(self) -> None:
        sid = "ses_test"
        ingest = self.monitor.ingest
        ingest({"type": "session.execution.started", "data": {"sessionID": sid}}, 1000)
        ingest({"type": "session.text.delta", "data": {"sessionID": sid}}, 1100)
        ingest(
            {
                "type": "session.step.ended",
                "data": {
                    "sessionID": sid,
                    "tokens": {"output": 100, "reasoning": 20},
                    "cost": 0.5,
                },
            },
            6200,
        )
        ingest({"type": "session.step.started", "data": {"sessionID": sid}}, 7000)
        ingest({"type": "session.text.delta", "data": {"sessionID": sid}}, 7100)
        ingest(
            {
                "type": "session.step.ended",
                "data": {"sessionID": sid, "tokens": {"output": 80}, "cost": 0.2},
            },
            8000,
        )
        ingest({"type": "session.execution.succeeded", "data": {"sessionID": sid}}, 8500)

        turn = self.monitor.snapshot()["turns"][0]
        view = turn["turn"]
        self.assertFalse(turn["running"])
        self.assertEqual(view["steps"], 2)
        self.assertEqual(view["generated"], 200)
        self.assertAlmostEqual(view["request_seconds"], 6.1)
        self.assertAlmostEqual(view["tps"], 200 / 6.1)
        self.assertEqual(view["ttft_ms"], 100)
        self.assertAlmostEqual(turn["cost"], 0.7)

    def test_usage_updated_replaces_session_tokens(self) -> None:
        sid = "ses_usage"
        self.monitor.ingest(
            {"type": "session.execution.started", "data": {"sessionID": sid}}, 900
        )
        self.monitor.ingest(
            {
                "type": "session.usage.updated",
                "data": {
                    "sessionID": sid,
                    "tokens": {"input": 10, "output": 20},
                    "cost": 0.7,
                },
            },
            1000,
        )
        snapshot = self.monitor.snapshot()
        turn = snapshot["turns"][0]
        self.assertEqual(turn["tokens"]["input"], 10)
        self.assertEqual(snapshot["sessions"][0]["cost"], 0.7)

    def test_a_part_payload_still_identifies_its_session(self) -> None:
        self.monitor.ingest(
            {
                "type": "session.text.delta",
                "data": {"part": {"sessionID": "ses_part"}},
            },
            1000,
        )
        self.assertEqual(self.monitor.snapshot()["turns"][0]["id"], "ses_part")

    def test_the_password_never_reaches_the_snapshot(self) -> None:
        self.monitor._auth = {"user": "opencode", "password": "top-secret"}
        encoded = json.dumps(self.monitor.snapshot(), ensure_ascii=False)
        self.assertNotIn("top-secret", encoded)
        self.assertNotIn("password", encoded)

    def test_a_demo_monitor_says_disabled(self) -> None:
        self.assertEqual(self.monitor.snapshot()["state"], "disabled")


class DiscoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.auth = Path(self._tmp.name) / "service.json"
        self.auth.write_text(json.dumps({"password": "p"}), encoding="utf-8")

    def _monitor(self) -> opencode.OpencodeMonitor:
        def capture(argv: list[str]) -> str:
            return TASKLIST if argv and argv[0] == "tasklist" else NETSTAT

        return opencode.OpencodeMonitor(
            enabled=True, auth_path=self.auth, capture=capture
        )

    def test_a_listener_that_answers_api_info_is_bound(self) -> None:
        monitor = self._monitor()
        monitor._api = mock.Mock(  # type: ignore[method-assign]
            return_value=({"version": "2.1.4", "pid": 18872}, None)
        )
        monitor.discover()
        snapshot = monitor.snapshot()
        self.assertEqual(snapshot["state"], "running")
        self.assertEqual(snapshot["status"]["servers"][0]["port"], 28894)
        self.assertEqual(snapshot["status"]["servers"][0]["version"], "2.1.4")

    def test_a_dead_listener_is_dropped_by_the_liveness_tick(self) -> None:
        monitor = self._monitor()
        monitor._api = mock.Mock(  # type: ignore[method-assign]
            return_value=({"version": "2.1.4", "pid": 18872}, None)
        )
        monitor.discover()
        with mock.patch.object(monitor, "_ensure_workers"), mock.patch.object(
            monitor, "_api", return_value=(None, "http 503")
        ):
            for server in monitor._servers.values():
                server["last_at"] = 0
            monitor._last_contact = 0
            monitor._tick()
        self.assertEqual(monitor.snapshot()["state"], "stopped")

    def test_ledger_and_session_rows_are_normalized(self) -> None:
        monitor = self._monitor()
        monitor._api = mock.Mock(return_value=({"version": "2.1.4", "pid": 1}, None))  # type: ignore[method-assign]
        monitor.discover()
        monitor._api = mock.Mock(  # type: ignore[method-assign]
            side_effect=[
                (
                    {
                        "data": {
                            "sessions": 3,
                            "prompts": 4,
                            "steps": 5,
                            "cost": 1.5,
                            "activeDays": 2,
                            "streak": 1,
                            "tokens": {"input": 10, "cache": {"read": 5}},
                            "activity": [
                                {"date": time.strftime("%Y-%m-%d"), "steps": 5}
                            ],
                        }
                    },
                    None,
                ),
                (
                    {
                        "data": [
                            {
                                "id": "ses_a",
                                "title": "Title",
                                "agent": "build",
                                "model": {"id": "m"},
                                "cost": 0.25,
                                "tokens": {"input": 1},
                                "time": {"updated": 200},
                            }
                        ]
                    },
                    None,
                ),
            ]
        )
        monitor._refresh_ledger()
        monitor._refresh_sessions()
        snapshot = monitor.snapshot()
        self.assertEqual(snapshot["ledger"]["steps"], 5)
        self.assertEqual(snapshot["ledger"]["today_steps"], 5)
        self.assertEqual(snapshot["sessions"][0]["model"], "m")
        self.assertEqual(snapshot["sessions"][0]["title"], "Title")


if __name__ == "__main__":
    unittest.main()
