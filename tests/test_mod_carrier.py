"""M-3 on the native leg: one poller per engine process, one claim per machine.

tools/check_mod_native.mjs is what makes this checkable without the user's host: it
loads the real mod source against a stub cmd/fetch/clock and counts widgets, panes,
status writes, polls, timers and lock records. These tests run it and pin the shapes
the fixture cannot see - the staleness number that exists in two languages, the rule
that liveness is judged by the stamp rather than by probing a pid, and the M-4 wire
contract that is also written twice.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from app import mod_install, watchdog


def code_only(source: str) -> str:
    """Strip comments, because a guard below looks for a call site and the source
    explains in a comment why that call is forbidden."""
    without_blocks = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return "\n".join(line.split("//")[0] for line in without_blocks.splitlines())


@unittest.skipIf(shutil.which("node") is None, "node is needed to run the native fixture")
class NativeFixtureTests(unittest.TestCase):
    def test_the_native_surface_stays_single_flight_and_three_lines(self) -> None:
        reply = subprocess.run(
            ["node", "tools/check_mod_native.mjs"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=300,
            cwd=str(mod_install.REPO),
        )
        head = (reply.stdout or "").strip().splitlines()
        summary = json.loads(head[0]) if head else {}
        self.assertTrue(summary.get("ok", False), f"{reply.stdout}\n{reply.stderr[-600:]}")
        self.assertGreaterEqual(summary.get("total", 0), 30, summary)
        self.assertEqual(reply.returncode, 0, reply.stderr[-600:])


class NativeSurfaceTests(unittest.TestCase):
    """What replaced the Electron injection leg, and what must not come back with it."""

    def setUp(self) -> None:
        self.source = mod_install.MOD_SOURCE.read_text(encoding="utf-8")
        self.code = code_only(self.source)

    def test_the_injection_leg_is_gone(self) -> None:
        for forbidden in (
            "BrowserWindow",
            "executeJavaScript",
            "webContents",
            "node:inspector",
            "remote-debugging",
            "payload.js",
            "PROFILE_ROTATE_MS",
        ):
            self.assertNotIn(forbidden, self.code, f"the native mod still contains {forbidden}")

    def test_widget_pane_and_status_are_the_three_outputs(self) -> None:
        self.assertIn("cmd.ui.widget(", self.code)
        self.assertIn("cmd.ui.pane(", self.code)
        self.assertIn("cmd.ui.setStatus(", self.code)
        self.assertIn('placement: "above-editor"', self.code)
        self.assertIn("isFullWidth: true", self.code)
        self.assertIn('cmd.state.set("ccq.frame"', self.code)

    def test_registering_a_surface_is_not_gated_by_the_claim(self) -> None:
        # Every host must draw; only one process may poll and hold mod.lock. Moving the
        # registrations inside the claim was the bug that made a second chat blank.
        hook = self.code.split("onSessionStart:", 1)[1].split("onSessionEnd:", 1)[0]
        self.assertIn("registerSurfaces();", hook)
        self.assertIn("bindUsage();", hook)
        start = self.code.index("const registerSurfaces")
        end = self.code.index("const usage =", start)
        body = self.code[start:end]
        self.assertNotIn("holding", body)
        self.assertNotIn("pollerToken", body)

    def test_a_capability_that_turns_true_after_mount_still_starts_the_ui(self) -> None:
        # capabilities are getters: a factory can see false and the same host can answer
        # true once the surface subscription lands. onSessionStart starts the clocks when
        # it can, and watchSurface retries the getter for a host that was opened without
        # a run. Neither path may wait for a fresh message.
        hook = self.code.split("onSessionStart:", 1)[1].split("onSessionEnd:", 1)[0]
        self.assertIn("if (interactive())", hook)
        self.assertIn("startUi();", hook)
        self.assertIn("watchSurface();", hook)
        self.assertIn("const startUi =", self.code)
        self.assertIn("startPoller();", self.code)
        self.assertIn("ticker = every(UI_MS, uiTick);", self.code)
        self.assertIn("const watchSurface =", self.code)
        self.assertIn("SURFACE_RETRY_MS", self.code)
        self.assertIn("const capabilities = ()", self.code)
        self.assertIn("caps?.surface !== false", self.code)

    def test_the_factory_draws_before_any_session_start(self) -> None:
        # The host creates a mod host when a chat is opened; a run is not required for
        # the widget to exist. The factory calls both functions as a pair, while the
        # onSessionStart hook has comments between its own bindUsage() and registration.
        self.assertIn("bindUsage();\n  registerSurfaces();", self.code)
        self.assertIn("if (interactive()) {\n    startUi();\n  } else {\n    watchSurface();\n  }", self.code)

    def test_the_process_wide_snapshot_lives_on_global_this(self) -> None:
        # cmd.events is per-host, so it cannot wake another chat. globalThis is the one
        # place two sessions in one engine process share.
        self.assertIn("globalThis.__ccqGaugeNative ??=", self.code)
        self.assertIn("registry.pollerToken", self.code)
        self.assertIn("native.rev += 1", self.code)

    def test_a_foreign_payload_version_is_not_a_gate(self) -> None:
        # The service stamps the payload version; the mod may only label it. A mismatch
        # used to empty the board during a hot upgrade.
        self.assertNotRegex(self.code, r"(?:native\.body|payload)\??\.version\s*[!=]=")

    def test_missing_data_is_a_dash_not_a_zero(self) -> None:
        self.assertIn('return "—";', self.code)
        self.assertIn('? "—"', self.code)


class ClaimJudgementTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = mod_install.MOD_SOURCE.read_text(encoding="utf-8")
        self.code = code_only(self.source)

    def test_the_staleness_window_is_the_same_number_on_both_sides(self) -> None:
        # Written twice on purpose (the mod cannot import Python), which is exactly why
        # it needs a pin: a drift makes the watchdog call a live claim a corpse.
        match = re.search(r"const CARRIER_STALE_MS = ([\d_]+);", self.source)
        self.assertIsNotNone(match, "mod/index.ts no longer declares CARRIER_STALE_MS")
        self.assertEqual(int(match.group(1).replace("_", "")), watchdog.MOD_STALE_MS)

    def test_liveness_is_judged_by_the_stamp_and_never_by_probing_a_pid(self) -> None:
        # process.kill(pid, 0) is not a read-only existence check on Windows, and neither
        # is os.kill in Python: both can terminate the target.
        self.assertNotIn("process.kill", self.code)
        self.assertNotIn(".kill(", self.code)

    def test_the_claim_is_confirmed_by_reading_it_back(self) -> None:
        # Two processes starting in the same instant can both pass the freshness gate;
        # the loser has to notice before it puts a second poller on the board.
        self.assertIn("back.token !== token", self.source)
        self.assertIn("认领被", self.source)

    def test_the_claim_is_identified_by_token_not_by_pid(self) -> None:
        # The pid only says which process wrote the record. Judging "is this mine" by it
        # let a foreign claim pass when the pid field happened to line up.
        self.assertIn("held.token !== token && fresh(held.at)", self.code)

    def test_a_late_process_keeps_retrying_the_claim(self) -> None:
        # Without the retry, a process that dies without handing back leaves every later
        # host standing down for its whole life: the board never comes back.
        match = re.search(r"const CLAIM_RETRY_MS = ([\d_]+);", self.source)
        self.assertIsNotNone(match, "mod/index.ts no longer declares CLAIM_RETRY_MS")
        retry = int(match.group(1).replace("_", ""))
        self.assertLess(retry, watchdog.MOD_STALE_MS, "the retry must fit inside the staleness window")
        self.assertIn("CLAIM-LATE", self.source)

    def test_the_claim_is_handed_back_on_shutdown_and_on_process_exit(self) -> None:
        # The normal restart is instant, and a host that disappears without a session end
        # still must not leave a fresh-looking corpse in mod.lock.
        self.assertIn('reason === "reload" || reason === "shutdown"', self.source)
        self.assertIn('process.once?.("exit", releaseClaim)', self.code)
        self.assertIn("fs.rmSync(lockPath", self.code)
        self.assertIn("RELEASE", self.source)

    def test_a_dead_poller_is_replaced_by_the_next_chat(self) -> None:
        self.assertIn("POLLER-STALE", self.source)
        match = re.search(r"const POLLER_STALE_MS = ([\d_]+);", self.source)
        self.assertIsNotNone(match, "mod/index.ts no longer declares POLLER_STALE_MS")
        self.assertLess(int(match.group(1).replace("_", "")), watchdog.MOD_STALE_MS)

    def test_nothing_between_ticks_can_reject_unhandled(self) -> None:
        # The host turns an unhandled rejection into a modal dialog; a UI tick that throws
        # must be a log line, not the end of the chat.
        self.assertIn("UI_TICK_FAILED", self.code)
        self.assertIn("catch (error: any)", self.code)


class ClaimReportTests(unittest.TestCase):
    """What --status has to be able to tell apart: a claim, a passenger, a corpse."""

    def setUp(self) -> None:
        self.dir = Path(tempfile.mkdtemp(prefix="ccq-claim-report-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        environment = mock.patch.dict(os.environ, {"COMMANDCODE_QUOTA_DATA": str(self.dir)})
        environment.start()
        self.addCleanup(environment.stop)
        self.lock = watchdog.runtime_dir() / watchdog.MOD_LOCK_NAME

    def report(self, **fields: object) -> dict:
        record = {"pid": 4242, "token": "4242#1", "at": time.time() * 1000, "version": "19"}
        record.update(fields)
        self.lock.write_text(json.dumps(record), encoding="utf-8")
        with mock.patch.object(watchdog, "pid_alive", return_value=True):
            return watchdog.mod_report()

    def test_a_native_stamp_reports_the_leg_and_its_surface(self) -> None:
        report = self.report(native=True, surface="native", carrier=True, push=True, injected=True)
        self.assertTrue(report["native"])
        self.assertEqual(report["surface"], "native")
        self.assertTrue(report["injected"])

    def test_a_legacy_stamp_is_not_read_as_native(self) -> None:
        report = self.report(carrier=True, push=True, injected=True)
        self.assertFalse(report["native"])
        self.assertEqual(report["surface"], "")

    def test_a_stopped_carrier_is_visible_as_a_record_that_is_not_carrying(self) -> None:
        carried = self.report(carrier=True, push=True, injected=True)
        self.assertTrue(carried["carrier"], "the claim is what --status reads")
        self.assertTrue(carried["push"], "a mounted board with no service behind it is not carrying")

        parked = self.report(carrier=False, push=False, injected=False, stopped="window destroyed")
        self.assertFalse(parked["carrier"])
        self.assertTrue(parked["fresh"], "the record is still there, it just does not claim")


class UsageReportingTests(unittest.TestCase):
    """M-4's wire contract: the same URL and the same field names, written in two languages."""

    def setUp(self) -> None:
        self.mod = mod_install.MOD_SOURCE.read_text(encoding="utf-8")
        self.code = code_only(self.mod)
        self.server = (mod_install.REPO / "app" / "server.py").read_text(encoding="utf-8")

    def carrier_fields(self) -> set[str]:
        block = self.code.split("usageQueue.push({", 1)[1].split("});", 1)[0]
        return set(re.findall(r"^\s+([a-z_]+):", block, flags=re.M))

    def server_fields(self) -> set[str]:
        body = self.server.split("def _local_usage_row", 1)[1].split("\ndef ", 1)[0]
        return set(re.findall(r'raw\.get\("([a-z_]+)"', body))

    def test_the_route_is_the_same_string_on_both_sides(self) -> None:
        # Written twice, in TypeScript and in Python, for one socket: this is the drift that
        # makes a feature look implemented while it silently 404s.
        posted = re.search(r'const USAGE_PATH = "([^"]+)";', self.mod)
        registered = re.search(r'path == "(/api/usage/local)" and method == "POST"', self.server)
        self.assertIsNotNone(posted, "mod/index.ts no longer names the usage route")
        self.assertIsNotNone(registered, "server.py no longer registers the usage route")
        self.assertEqual(posted.group(1), registered.group(1))

    def test_the_fields_the_carrier_sends_are_the_fields_the_server_reads(self) -> None:
        sent, read = self.carrier_fields(), self.server_fields()
        self.assertEqual(sent, read, f"carrier sends {sorted(sent - read)}, server reads {sorted(read - sent)}")

    def test_the_carrier_never_sends_the_local_vocabulary(self) -> None:
        # status / entry_type / mode are the service's judgements; a carrier that started
        # sending them would make a demo instance look live (D-11).
        for forbidden in ("status", "entry_type", "mode", "provider"):
            self.assertNotIn(f"{forbidden}:", self.code.split("usageQueue.push({", 1)[1].split("});", 1)[0], forbidden)

    def test_the_observers_are_rebound_for_every_chat(self) -> None:
        # One mod host per chat, and cmd.on is session-scoped. Registering only in the
        # factory reports the first chat and goes silent for every rebind.
        binding = self.code.split("const bindUsage", 1)[1]
        self.assertIn('cmd.on("model_request_end"', binding)
        hook = self.code.split("onSessionStart:", 1)[1].split("onSessionEnd:", 1)[0]
        self.assertIn("bindUsage();", hook)
        self.assertIn("usageDisposables", self.code)
        self.assertIn("disposable?.dispose?.()", self.code)

    def test_the_queue_and_the_request_are_bounded_because_they_run_in_the_users_process(self) -> None:
        for name, low, high in (
            ("USAGE_QUEUE_MAX", 10, 500),
            ("USAGE_POST_TIMEOUT_MS", 500, 10_000),
            ("USAGE_REQUEST_MAX_MS", 10_000, 3_600_000),
        ):
            match = re.search(rf"const {name} = ([\d_]+);", self.mod)
            self.assertIsNotNone(match, f"mod/index.ts no longer declares {name}")
            value = int(match.group(1).replace("_", ""))
            self.assertGreaterEqual(value, low, name)
            self.assertLessEqual(value, high, name)

    def test_the_roll_back_switch_is_the_one_the_plan_promised(self) -> None:
        # M-4's rollback was specified as "one switch on the mod side, no hook registered".
        self.assertIn("const USAGE_REPORTING = true;", self.mod)
        self.assertIn("if (!USAGE_REPORTING || typeof cmd.on", self.code)

    def test_the_row_count_reaches_the_status_report(self) -> None:
        # Without this the only way to know M-4 is reporting is to watch the screen.
        self.assertIn("rows: usage.rows", self.code)
        watchdog = (mod_install.REPO / "app" / "watchdog.py").read_text(encoding="utf-8")
        self.assertIn('rows = int(record.get("rows") or 0)', watchdog)
        self.assertIn('"rows": rows,', watchdog)


if __name__ == "__main__":
    unittest.main()