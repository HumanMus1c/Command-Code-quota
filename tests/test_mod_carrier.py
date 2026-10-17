"""M-3: the carrier stays one per machine, not one per chat.

tools/check_mod_carrier.mjs is what makes this checkable without the user's host: it
loads the real mod source against a stub electron and counts intervals, page writes,
lock writes and temp files. These tests run it and pin the shapes the fixture cannot
see - the two constants that exist in duplicate, and the rule that liveness is judged by
the stamp instead of by probing a pid.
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
    """Strip comments, because the guard below looks for a call site and the source
    explains in a comment why that call is forbidden."""
    without_blocks = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return "\n".join(line.split("//")[0] for line in without_blocks.splitlines())


@unittest.skipIf(shutil.which("node") is None, "node is needed to run the carrier fixture")
class CarrierFixtureTests(unittest.TestCase):
    def test_the_carrier_stays_single_flight_across_sessions_and_processes(self) -> None:
        reply = subprocess.run(
            ["node", "tools/check_mod_carrier.mjs"],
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


class ClaimJudgementTests(unittest.TestCase):
    def setUp(self) -> None:
        self.source = mod_install.MOD_SOURCE.read_text(encoding="utf-8")
        self.code = code_only(self.source)

    def test_the_staleness_window_is_the_same_number_on_both_sides(self) -> None:
        # Written twice on purpose (the carrier cannot import Python), which is exactly
        # why it needs a pin: a drift makes the DevTools leg yield while the carrier
        # already believes it was replaced. Same class of bug as SERVICE_PORT.
        # The carrier writes the literal with a digit separator, so 30_000 has to parse.
        match = re.search(r"const CARRIER_STALE_MS = ([\d_]+);", self.source)
        self.assertIsNotNone(match, "mod/index.ts no longer declares CARRIER_STALE_MS")
        self.assertEqual(int(match.group(1).replace("_", "")), watchdog.MOD_STALE_MS)

    def test_liveness_is_judged_by_the_stamp_and_never_by_probing_a_pid(self) -> None:
        # process.kill(pid, 0) is not a read-only existence check on Windows, and neither
        # is os.kill in Python: both can terminate the target.
        self.assertNotIn("process.kill", self.code)
        self.assertNotIn(".kill(", self.code)

    def test_a_standing_down_carrier_says_so_instead_of_claiming_to_carry(self) -> None:
        row = re.search(r'state\.standby \? "([^"]+)"', self.source)
        self.assertIsNotNone(row, "the status row has no standby wording")
        self.assertIn("承载", row.group(1))
        self.assertIn("state.standby = true", self.source)

    def test_the_claim_is_confirmed_by_reading_it_back(self) -> None:
        # Two processes starting in the same instant can both pass the freshness gate;
        # the loser has to notice before it puts a second painter on the board.
        self.assertIn("back.token !== token", self.source)
        self.assertIn("STAND-DOWN", self.source)

    def test_the_claim_is_identified_by_token_not_by_pid(self) -> None:
        # The pid only says which process wrote the record. Judging "is this mine" by it
        # let a foreign claim pass when the pid field happened to line up - found by the
        # fixture, not by reading the code.
        self.assertIn("held.token !== token && fresh(held.at)", self.code)

    def test_a_standing_down_process_still_watches_for_a_vacant_claim(self) -> None:
        # Without the retry, a carrier that dies without handing back leaves every later
        # process standing down for its whole life: the board never comes back.
        match = re.search(r"const CLAIM_RETRY_MS = ([\d_]+);", self.source)
        self.assertIsNotNone(match, "mod/index.ts no longer declares CLAIM_RETRY_MS")
        retry = int(match.group(1).replace("_", ""))
        self.assertLess(retry, watchdog.MOD_STALE_MS, "the retry must fit inside the staleness window")
        self.assertIn("PROMOTE", self.source)

    def test_the_claim_is_handed_back_on_a_clean_quit_and_on_a_failure(self) -> None:
        # Both paths matter: will-quit makes a normal restart instant, and the catch is
        # what keeps a throw out of the user's main process instead of into a chat row.
        self.assertIn('once?.("will-quit", releaseClaim)', self.code)
        self.assertIn("CARRIER_FAILED", self.code)
        self.assertIn("catch (error: any)", self.code)

    def test_nothing_between_ticks_can_reject_unhandled(self) -> None:
        # The host turns an unhandled rejection into a modal crash dialog
        # (out/main/index.js:32487), and pickWindow()/attachNavigationHook() call Electron
        # outside the per-stage guards, so they need the tick-level one.
        self.assertIn("TICK_FAILED", self.code)
        self.assertIn("tickFailures > 4", self.code)

    def test_a_window_is_marked_watched_only_after_the_listener_landed(self) -> None:
        # Marking first let one throwing registration skip that window forever: the
        # board would never come back after a refresh, and the failure counter never grew.
        body = self.code.split("const attachNavigationHook")[1]
        self.assertLess(body.index('win.webContents.on("did-finish-load"'), body.index("watched.add(win)"))

    def test_the_carrier_can_measure_the_hosts_main_thread_being_held(self) -> None:
        # "Opening a chat freezes the app" is only arguable once the stall has a number.
        # A late tick is that number, and it must be derived from the push interval so
        # the two cannot drift apart.
        self.assertIn("LOOP_STALL", self.code)
        match = re.search(r"const LOOP_STALL_MS = ([^;]+);", self.source)
        self.assertIsNotNone(match, "mod/index.ts no longer derives LOOP_STALL_MS")
        self.assertIn("PUSH_INTERVAL_MS", match.group(1))
        # A suspended laptop also fires late: 29565002 ms of "stall" was one night of
        # sleep. Suspended and blocked must not share a name, or every count of real
        # freezes lifted from mod.log is wrong.
        idle = re.search(r"const LOOP_IDLE_MS = ([\d_]+);", self.source)
        self.assertIsNotNone(idle, "mod/index.ts no longer bounds the idle case")
        self.assertGreater(int(idle.group(1).replace("_", "")), 10_000)
        self.assertIn('LOOP_IDLE', self.code)
        self.assertRegex(self.code, r'gap > LOOP_IDLE_MS \? "LOOP_IDLE" : "LOOP_STALL"')

    def test_the_carrier_times_its_own_page_write(self) -> None:
        # The symptom the user reports lives in the renderer, and a main-thread gauge is blind
        # to it. A page write is answered by that thread, so timing it measures "the window
        # could not answer for N ms" with no page-side code, no version bump and no ask.
        self.assertIn("PAGE_SLOW", self.code)
        # Not just the constant's name: the line that must reach the log.
        self.assertRegex(self.code, r'PAGE_SLOW ms=\$\{pageMs\}')
        bound = re.search(r"const PAGE_SLOW_MS = ([\d_]+);", self.source)
        self.assertIsNotNone(bound, "mod/index.ts no longer bounds the page-write warning")
        self.assertLessEqual(int(bound.group(1).replace("_", "")), 5_000)
        self.assertIn("Date.now() - wroteAt", self.code)

    def test_the_carrier_records_which_switches_the_host_started_with(self) -> None:
        # The freeze A/B was void once because a missing CMD_ prefix meant the flag never
        # applied and nobody could tell afterwards. The carrier is the only witness that is
        # inside the process at start, so it has to write what it saw.
        self.assertIn('FLAGS inst=', self.code)
        self.assertIn('process.env[`CMD_${name}`]', self.code)
        for switch in ("DISABLE_FILE_WATCHER", "DISABLE_FILE_INDEX", "DISABLE_AUTO_UPDATE",
                       "DISABLE_REALPATH_CACHE", "DISABLE_GIT_FSMONITOR"):
            self.assertIn(switch, self.code, f"mod no longer reports {switch}")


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

    def test_a_stopped_carrier_is_visible_as_a_record_that_is_not_carrying(self) -> None:
        carried = self.report(carrier=True, push=True, injected=True)
        self.assertTrue(carried["carrier"], "the claim is what --status reads")
        self.assertTrue(carried["push"], "a mounted board with no service behind it is not carrying")

        parked = self.report(carrier=False, push=False, injected=False, stopped="window destroyed")
        self.assertFalse(parked["carrier"])
        self.assertTrue(parked["fresh"], "the record is still there, it just does not claim")


class StallWitnessTests(unittest.TestCase):
    """What turns "ms=7219" into an answer. The fixture blocks this very loop and reads the
    lines back; these pins keep the numbers from being dropped by a later edit that the
    fixture's own clock would not notice."""

    def setUp(self) -> None:
        self.source = mod_install.MOD_SOURCE.read_text(encoding="utf-8")
        self.code = code_only(self.source)

    def test_a_stall_says_who_was_burning_cpu(self):
        # Without this diff the log cannot tell "the host was working" apart from "the host
        # was waiting", and those are two different bugs with two different owners.
        self.assertIn("process.cpuUsage()", self.code)
        self.assertIn("os.cpus()", self.code)
        self.assertRegex(self.code, r"witness main_cpu_ms=\$\{")
        self.assertIn("machine_busy=", self.code)
        self.assertIn("free_mb=", self.code)

    def test_the_stall_names_every_electron_process(self):
        # "The renderer was the busy one" has to be a reading from the host's own metrics,
        # not an inference from where the symptom is visible.
        self.assertIn("getAppMetrics", self.code)
        self.assertIn("electron_ws=", self.code)

    def test_a_suspended_machine_gets_no_witness(self):
        # A suspend spans hours of counters: diffing across it would print a number that
        # means nothing, in a field whose name says it means something.
        self.assertIn('kind === "LOOP_STALL" ? describeWitness(witness, sample)', self.code)
        self.assertIn("sleep=suspended", self.code)

    def test_the_carrier_reports_the_hosts_diagnostics_switch(self):
        # The 20ms ring only exists under the switch, so a stall log without a ring line has
        # to be readable as "the ring was never there" rather than "the ring found nothing".
        match = re.search(r'const PERF_SWITCH = "([^"]+)";', self.source)
        self.assertIsNotNone(match, "mod/index.ts no longer names the diagnostics switch")
        self.assertEqual(match.group(1), "COMMANDCODE_DESKTOP_PERF")
        self.assertIn('perf=${perfOn ? "on" : "off"}', self.code)
        self.assertIn('--desktop-perf', self.code)

    def test_the_ring_is_only_written_when_it_can_exist(self):
        # The host's method is `getPerformanceSnapshot`; the shorter name does not exist on
        # the bridge, and calling it used to come back as a plausible-looking "no-bridge".
        self.assertIn("getPerformanceSnapshot", self.code)
        self.assertNotIn("typeof api.performanceSnapshot", self.code)
        self.assertIn("STALL_RING", self.code)
        # Absence is carried by the payload now: `ring: null` means "the host started without
        # the switch", and FLAGS perf=on|off says that once per process.
        self.assertIn("if (!reply.ring) {", self.code)
        self.assertIn("hasApi: false", self.code)
        # A witness may never delay the push it is watching, nor leave a rejection behind:
        # the host turns an unhandled rejection into a modal crash dialog.
        self.assertIn('executeJavaScript(STALL_CONTEXT_EXPRESSION, true).catch(() => null)', self.code)
        self.assertIn("Promise.race([settled, lapse])", self.code)
        bound = re.search(r"const RING_TIMEOUT_MS = ([\d_]+);", self.source)
        self.assertIsNotNone(bound, "mod/index.ts no longer bounds the ring read")
        self.assertLessEqual(int(bound.group(1).replace("_", "")), 5_000)

    def test_the_ring_names_the_hosts_own_block_window(self):
        # The ring's late sample carries the moment the thread came back, which is the one
        # timestamp worth aligning other evidence against.
        self.assertIn("host_block=[", self.code)
        self.assertIn("worst?.atEpochMs", self.code)

    def test_the_sampler_stays_open_because_the_freeze_does_not_wait(self):
        # Two rounds of window-shaped arming each missed the first freeze of every process:
        # 30 s after a mount (12:39-12:48) then 5 min after a sighting (13:18, which landed
        # 12.6 minutes into a session with one view). Arming must not depend on a trigger.
        self.assertNotIn("profiler.until", self.code)
        self.assertNotIn("PROFILE_WINDOW_MS", self.code)
        self.assertIn('void stopProfiler("rotated")', self.code)
        # Rotation is the normal case; only a capture is news, and the log has a line budget.
        self.assertIn("PROFILE stop=captured inst=", self.code)
        self.assertNotIn("PROFILE stop=${", self.code)


    def test_a_stall_names_the_root_being_subscribed(self):
        # The wait is inside startProjectWatch's native subscribe, and the same call costs
        # 65 ms outside the host: the directory is the remaining variable, so a stall has to
        # say which root the host was on.
        self.assertIn("getAppState", self.code)
        self.assertIn("STALL_ROOT", self.code)
        self.assertIn("threads=${reply.threads} projects=${reply.projects}", self.code)

    def test_the_profiler_is_bounded_and_always_closed(self):
        # The only leg that can name a function, running inside the user's own process: the
        # sampler's cost is theirs, so it needs a window, a capture bound, and one close.
        self.assertIn('("node:inspector")', self.code)
        self.assertIn('"Profiler.start"', self.code)
        self.assertIn('"Profiler.stop"', self.code)
        self.assertIn("active.session.disconnect()", self.code)
        self.assertIn("void stopProfiler(", self.code)
        # A native block has no url of its own; without the caller chain the line would read
        # "(anon) 5686ms" and name nothing.
        self.assertIn("parents.set(", self.code)
        self.assertIn("<=[", self.code)
        for name, low, high in (
            ("PROFILE_ROTATE_MS", 10_000, 180_000),
            ("PROFILE_SAMPLING_US", 5_000, 50_000),
            ("PROFILE_CAPTURES_MAX", 1, 5),
        ):
            match = re.search(rf"const {name} = ([\d_]+);", self.source)
            self.assertIsNotNone(match, f"mod/index.ts no longer declares {name}")
            value = int(match.group(1).replace("_", ""))
            self.assertGreaterEqual(value, low, name)
            self.assertLessEqual(value, high, name)

    def test_the_sampler_state_is_per_process_not_per_mod_host(self):
        # jiti re-evaluates the module for every chat, so module scope would hand each view
        # its own profiler and the bound would not bound anything.
        self.assertIn("globalThis.__ccqGaugeProfiler ??=", self.code)
        self.assertNotIn("registry.profiling", self.code)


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

    def test_the_observers_are_registered_before_every_leader_gate(self) -> None:
        # One mod host per chat. Registering inside the carrier would report the first
        # session's calls and go silent for every other chat - the same trap the status row
        # already fell into (docs/MODS-INJECTION.md).
        registered = self.code.index('cmd.on("model_request_end"')
        self.assertLess(registered, self.code.index("if (registry.leaderToken)"), "the in-process passenger would not report")
        self.assertLess(registered, self.code.index("const yielded = claimCarrier()"), "the standing-down process would not report")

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
        self.assertIn("if (USAGE_REPORTING && typeof cmd.on ===", self.code)

    def test_the_row_count_reaches_the_status_report(self) -> None:
        # Without this the only way to know M-4 is reporting is to watch the screen.
        self.assertIn("rows: usage.rows", self.code)
        watchdog = (mod_install.REPO / "app" / "watchdog.py").read_text(encoding="utf-8")
        self.assertIn('rows = int(record.get("rows") or 0)', watchdog)
        self.assertIn('"rows": rows,', watchdog)


if __name__ == "__main__":
    unittest.main()
