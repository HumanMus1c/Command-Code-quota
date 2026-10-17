# Command Code freeze when switching conversations: mechanism, measured numbers, and this round's retractions

Naming note: this document used to be called `FILE-WATCH-FREEZE`, because the freeze seen when
switching conversations was first blamed on the host's per-session file watcher. That attribution was
withdrawn (see §5); the watcher is only one of the suspects measured out of the picture, so it no
longer belongs in the title.

Subject: Command Code 0.1.55, `D:\Program Files\Command Code\resources\app\out\main\index.js`
(1,110,038 bytes / 33,006 lines, on disk since 2026-10-15 10:01).
The Chinese counterpart is `CHAT-SWITCH-FREEZE.zh.md`.
This document supersedes four statements in `docs/MODS-INJECTION.md` §12–§13, annotated in place there
(see §5). One of them **withdraws a retraction I wrote earlier this round** — recorded here so nobody
mistakes it for settled.

Verdict in one line (**not located**, but the prime suspect is now **machine load** - see §6e; the earlier
"located" verdict was withdrawn late on 2026-10-16): what survives is **phenomenology**. All 28
`LOOP_STALL` lines of 6.4-8.6 s belong to just 6 host processes, while six other processes that each opened
3-11 views **never stalled once** - so "a new view" is a necessary condition, not the switch. The renderer
is clean (45.9 s idle out of 50 s), and the watcher subscription / recursive snapshot, the file index,
transcript size, paging, the CMD_ switches and our own carrier were each eliminated by measurement.
**The newest cell is decisive (§6e)**: the user opened 10 views in 42 s on their own long-running instance
with **zero** stalls, `factory_ms=0-1`, and a 25 s main-process window whose longest sample gap was 63 ms -
with my harness stopped. Against that, all five stall bursts of instance 3204 fall inside windows where I
was running isolated replicas concurrently, walking 400,000 entries and sweeping the process table every
250-500 ms. **Leading hypothesis, unproven**: system-wide I/O/CPU contention stretches the host's
serial-per-view main-process path.
**The last cell (§6g, 22:09) lit the load from the user's own first gesture and still recorded zero stalls
over fifteen gestures under pressure - but it cannot kill the hypothesis, because the load I produced
(disk 17 %, page-in 13,000/s) was smaller than the peaks this machine reaches by itself while idle
(24 %, 118,978/s, 700 MB/s): the independent variable never reached the region where the hypothesis predicts
failure.** The user chose **B4 - stop**, so no further load is applied; the instruments (`FLAGS` /
`LOOP_STALL` / `LOOP_IDLE` / `PAGE_SLOW`) stay in the carrier and will record evidence by themselves the
next time it happens naturally. **State of play: not located, not reproducing, not fixed.**
**Two pieces of evidence that were written into the verdict have since collapsed.** (a) "creating one
process on this machine costs 35-550 ms" was **my own harness contaminating the reading** - a clean retest
gives p50 20 ms / max 31 ms, and even during a concurrent burst of six new conversations the samples stayed
at 18-26 ms, so process creation here is **healthy**. (b) The profile showing 31 % of the main thread's wall
time inside `child_process.spawn` contained **zero stalls**, so it describes the host's idle behaviour
(57 `git.exe` per minute - still worth reporting upstream) and is not a freeze marker. The arithmetic
closure derived from (a) - "30-45 spawns x 130-220 ms = 6.4-8.4 s" - is void with it. A third casualty:
"every stall falls 15-70 s after a host restart" - recomputed per process, the latest came 87.8 minutes
after start.

---

## 1. The code path (line numbers verified)

| Location | Fact |
| --- | --- |
| `:22097` `registerFileWatchIpc` | The renderer IPC `FILE_WATCH_START` handler reads `const result = await startProjectWatch(...)` ⇒ **creating a chat waits on it** |
| `:20652` `startProjectWatch` | One watch per `webContents.id`; `:20656` `if (desktopFlagOn("DISABLE_FILE_WATCHER")) return` |
| from `:20700` | **Two native subscriptions**: `subscribe(projectRoot, …, {ignore: IGNORED})`, then `subscribeGitDir()` → `subscribe(projectRoot\.git, …)` |
| `:2637` `WATCH_IGNORED_DIRS` | `.git node_modules dist out build .next .turbo .cache coverage .DS_Store` — **no `.commandcode`** |
| `:20847` `INDEX_SKIP` | The same names **plus `.commandcode`** (comment: the host's own session data, not project files) |
| `@parcel/watcher/wrapper.js` `normalizeOptions` | Any non-glob string becomes `path.resolve(dir, value)` ⇒ one absolute path, nothing else |
| `:20894` `indexDisabled()` | `DISABLE_FILE_INDEX` gates the layer that *consumes* watcher events (from `:21449`) |
| `:6207` `enableFastGitStatus` | The host writes `core.fsmonitor=true` + `core.untrackedcache=true` into every project root; gated only by `DISABLE_GIT_FSMONITOR` (`:6205`), **not** by either flag we used |
| `DESKTOP_ENV_PREFIX = "CMD_"` (`:42`) | The environment name must be `CMD_DISABLE_FILE_WATCHER`; the bare name does nothing |

## 2. Numbers measured this round

Harness: `tools/measure_file_watch_cost.mjs` — `createRequire` anchored inside the host install loads
**the host's own** `@parcel/watcher` 2.6.0 (`watcher.node`), passes the host's two ignore arrays
verbatim, against four real project roots. A 50 ms heartbeat in the same process shows whether a step
holds the JS thread (worst gap observed: 201 ms).

| Step | antigrative-dashboard | Make-GitHub-Great-Again | MoePlayer | WinWin |
| --- | --- | --- | --- | --- |
| recursive entries | 723 | 7,862 | 5,726 | **15,797** |
| `realpath` | 1 ms | 1 ms | 1 ms | 0 ms |
| `subscribe(root)` | 69 ms | 1 ms | 1 ms | 1 ms |
| `subscribe(.git)` | 1 ms | 1 ms | 2 ms | 1 ms |
| cold full-tree walk | 41 ms | 372 ms | 188 ms | **569 ms** |
| warm full-tree walk | 10 ms | 61 ms | 42 ms | 90 ms |
| `git status` | 134 ms | 134 ms | 168 ms | 163 ms |

Also measured separately:
- Eight consecutive subscriptions (small directory) = **64–73 ms each**, constant ⇒ that 65 ms is the
  fixed cost of a native subscription, not a one-off probe.
- **Scope of the ignore list, proved behaviourally rather than read off the code**: subscribe to a temp
  fixture containing all three shapes with the host's exact list, write one file in each, and count what
  reaches the callback: `src` 1, **top-level `node_modules` 0**, **nested
  `packages/inner/node_modules` 2**, **`.commandcode/projects/…` 1**. So nested dependency trees and the
  host's own session-data directory are both watched — and `.commandcode` is exactly where every agent
  tool call writes.
- `writeSnapshot` (query mode) **does not apply `ignore` at all**: all three variants returned identical
  record counts. The "recursive entries" column is therefore the complete tree, not a filtered subset.
- `watcher.node` does contain the string `watchman --output-encoding=bser get-sockname`; `git.exe`
  contains `get-sockname` **zero** times.

## 3. One live trace with full child coverage (420 s, host pid 27712)

`tools/trace_console_spawns.ps1` (the upgraded version catches **every** child of the host, not only
console hosts). Window 01:50:40–01:57:38 local.

- Children of the host: three of its own Electron helpers + five `git.exe`; `cmd.exe` processes
  containing watchman: **zero**.
- Process names seen in the window: conhost 143, bash 43, powershell 36, cmd 17, git 18, node 4,
  tasklist 3. Those 17 `cmd.exe` belonged to `python.exe` and `Qoder CN.exe` — **not to the host**.
- **No chat was created during this window**: `mod.log` holds **zero** `CHAT-EVENT` lines for it (only
  `TICK_SLOW ms=705` at 17:57:08Z). ⇒ This window neither proves nor disproves "one watchman probe per
  new chat"; it only says the host started no console children in those hours. **Using it to overturn the
  §12.1 recording was a mistake**, and an earlier draft of this document did exactly that.
- Back to that recording (2026-10-15 21:57, host pid 22088, parent explicitly `Command Code.exe`, command
  line `C:\WINDOWS\system32\cmd.exe /c watchman --output-encoding=bser get-sockname`): each probe lands
  **4.9–6.1 seconds before** a `CHAT-EVENT`, and 4.9–6.1 s is the unresponsiveness the user reports. This
  remains the strongest correlation available on this machine.

## 4. New tools

> Note (2026-10-16): the product's DevTools leg has been removed (`docs/DESIGN.md` §11). The rigs
> below still run - the host debugging-port client they use moved to `tools/host_cdp.py`, and
> `find_host_exe` lives there too. The precondition is unchanged: **you start the host yourself with
> `--remote-debugging-port`**; no script in this repo will do it for you any more.

| Tool | Purpose |
| --- | --- |
| `tools/measure_file_watch_cost.mjs` | Source of every number above, including the behavioural ignore fixture |
| `tools/probe_watchman_owner.ps1` | Settles who spawns `cmd /c watchman …`: runs the native subscription and `git status` separately while CIM samples every `cmd.exe` child and labels it with its parent's name |
| `tools/trace_freeze_cdp.py` | The closing instrument: attaches through the debug port the host already opened, records a renderer CPU profile while the user creates a chat, ranks self time per function and reports the longest single gap between samples (a multi-second gap = the thread held inside that one call) |
| `tools/isolate_host_freeze.py` | The harness behind the six cells in §6: starts an independent instance through `--user-data-dir` (its own debug port, `--flag` to carry exactly one switch, `--pre-click` to walk the first-run wizard, `--then-set-cwd` to switch roots), clicks New thread while a 20 ms CDP heartbeat measures **how long the window cannot answer**, then kills the instance by process tree and deletes the temp profile |

| `tools/measure_process_launch_cost.py` | What one process creation costs on this machine (healthy: under 30 ms). Clean value 18-31 ms, p50 20 ms, and 18-26 ms during a concurrent spawn burst; the 35-550 ms I first recorded was my own harness polluting it (§6d). |
| `tools/stall_history_by_instance.py` | Where the §6e table comes from: reads `mod.log` only, re-keys every stall to its host process and to the offset from that process's first log line. Re-runnable, so the numbers in this document are checkable. |
| `tools/catch_freeze_profile.py` | Keeps the main-process profile chunk that covers a `LOOP_STALL` as it happens, and counts the trigger lines in the window so an empty window is never mistaken for a negative result (`--probe` is an 8 s self-test). |

## 5. Corrections (annotated in place in `MODS-INJECTION.md`)

1. **"The host spawns a `cmd /c watchman … get-sockname` child per new chat, and that is the flashing
   window" — the retraction I wrote earlier this round is itself withdrawn; the original finding stands.**
   I used the 01:50–01:57 trace ("zero host `cmd.exe` children") to overturn it, but that window contained
   no new chat at all, so it overturned nothing. §12.1's recording — parent = the host's main process,
   command line matching `watcher.node`'s string verbatim — remains valid.
   What this round **adds**, and has not explained: eight standalone subscriptions through the same
   `watcher.node` (`tools/probe_watchman_owner.ps1`) did not reproduce the probe. Two readings stay open —
   the probe is cached per process and only the very first subscription pays it, or the host's call carries
   a condition our replica does not. Either way **its magnitude is 106–138 ms, which was never a candidate
   for the 6.5–8.6 seconds.**
2. **"The freeze is the cost of `startProjectWatch`'s subscription / recursive snapshot"** — retracted.
   1–69 ms to subscribe and 569 ms for a cold walk of 15,797 entries cannot add up to 6.5–8.6 seconds.
3. **"LOOP_STALL is the freeze the user sees"** — downgraded to an indirect measure. It reports the **main
   process's JS thread** being held; the unresponsiveness the user describes lives in the renderer. Both
   sides have now been measured directly in the renderer (§6's heartbeat) and neither reached seconds.
4. **New, and the most consequential: "the flags removed the freeze" is not evidence.** That A/B changed
   two variables at once — the flags, and the machine's load (my harness had gone quiet and the host had
   just been restarted). Re-measuring in an isolated instance with **every switch left off** still produced
   no seconds-long stall, so "the flags worked" cannot be separated from "the machine went quiet".
5. **Self-withdrawn late on 2026-10-16: I wrote "root cause located = main-thread spawning x process
   creation costing 35-550 ms on this machine", and that verdict is void; both documents now say
   "not located".** Two failures, both of discipline rather than of data:
   (a) the 35-550 ms launch-cost readings were taken **while my own harness was walking 400,000 files and
   launching isolated instances** — I explained a latency symptom with a reading my own load had polluted,
   which is exactly the two-variable error item 4 criticises, with me as the contaminant this time.
   A clean retest with the harness idle gives p50 20 ms / max 31 ms, and 18-26 ms even during a concurrent
   spawn burst of six new conversations, so process creation on this machine is healthy.
   (b) The profile with 31 % self time in `child_process.spawn` contained **no `LOOP_STALL` at all**, so it
   cannot link spawning to freezing; it only proves the host really does start 57 `git.exe` per minute while
   idle (that half is still worth reporting upstream).
   Lesson: **state whether my own harness was running whenever I report a latency measurement** — I forgot
   to do that twice in one round.

One defect that would have made the historical log lie is also fixed: an overnight laptop sleep was
recorded as `LOOP_STALL ms=29565002`. A late tick over 60 s is now `LOOP_IDLE` (suspended is not
blocked), pinned red/green in `tests/test_mod_carrier.py`.

## 6. Six cells measured in an isolated instance (launched, driven and torn down by us)

`tools/isolate_host_freeze.py` starts a second instance with `--user-data-dir` (the app makes no
`setPath` call and `requestSingleInstanceLock` keys on the user data directory, so a separate profile
is a separate instance) and gives it a debugging port on its own command line. The profile is seeded
from the user's real one - caches, locks and the port file skipped - so login and the project list match
the working machine. The user's own window was never read, written or restarted.

Two things are measured: **how long the window cannot answer** (a CDP `Runtime.evaluate` heartbeat every
20 ms; CDP evaluates on the renderer's main thread, so the reply gap *is* the unresponsiveness), and
**self time per function** from a CPU profile.

| # | Condition that run | Root the app ended on | Worst renderer silence | Main-thread `LOOP_STALL` |
| --- | --- | --- | --- | --- |
| 1 | empty profile, stopped on the first-run wizard | none | — | — |
| 2 | all switches off, clicked New thread directly | MoePlayer (5,726 entries) | 211 ms | 0 |
| 3 | switches off, `setCwd(WinWin)` before the click | reverted to MoePlayer | **39 ms** | 0 |
| 4 | switches off, root untouched | MoePlayer | 231 / 218 ms | 0 |
| 5 | switches off **while** the full unittest suite and the node carrier fixture run | MoePlayer | 171 ms | 0 |
| 6 | switches off, `setCwd(home)` immediately after the click | reverted to MoePlayer | **772 / 744 / 675 ms** | 0 |

Three readings without which this table gets misread:

- The control is called **New thread**; in cell 1 there is no project root, so `startProjectWatch`
  returns at `:20656` and no watch exists to measure.
- **`setCwd` does not stick**: the app reverted to its own remembered project in cells 3 and 6, so all
  six cells really measured the same root. A giant root could not be attached programmatically - that
  needs the native "Open folder" dialog, which I did not click on the user's behalf.
- Cell 2's heartbeat was unthrottled (~0.4 ms between pings, n=50299) while cells 3-6 used 20 ms, so
  **211 ms vs 39 ms is not "it got faster"**. The only claim this table supports is: **every cell sits in
  the hundreds-of-milliseconds range; none approaches the 6-8 seconds the user reported.**

In the same window the instance's children were sampled once per second: only its own
`Command Code.exe` (225 sightings) and **one `git.exe`** - no `cmd /c watchman` child.

For "what would it cost to index the home directory if it ever became the root": one capped recursive
enumeration on this machine took **26.6 s** for 59,989 directories and 340,012 files (13 unreadable
directories, 2,348 still unvisited at the cap) — roughly **7.8 s** per the host index's own 100,000-file
limit, which is the magnitude the user reported. **But the app never treated home as its root**, so this
is a reason to keep looking, not a conclusion.

The host's own `main.log` (recovered from the seeded copy) adds one more lead: several stalls land
**inside the auto-update check** (the 01:42:19 stall is in the same second as
`updater checking → up-to-date`; the 01:00:32 stall falls in the 01:00:21→01:00:33 window), and
**every stall falls within 15–70 s of a host restart**.

## 6b. Two cells with the switches removed, in **the user's own instance** (decisive)

`tools/run_host_flag_ab.py` first checks that no agent turn is in flight (no `node/git/bash/rg` under the
host tree), then closes the running instance with `taskkill` *without* `/F` — WM_CLOSE, the app's own quit
path — relaunches it with every `CMD_/CC_` variable stripped and a debugging port on the command line
(the shortcut is untouched), measures, and **leaves the instance running**.

The proof that the flags really were absent comes from the carrier itself, not from memory:

```
[2026-10-16T08:07:52.402Z] FLAGS inst=1156#1 pid=1156 on=none
```

`on=none` means file watcher, file index, auto-update, realpath cache and fsmonitor were **all enabled**.

| Cell | Project root | Root size | Worst renderer silence per new thread | Main-thread stall |
| --- | --- | --- | --- | --- |
| A | antigrative-dashboard (the session starts on the home dir, lands here on the first click) | 723 entries | 214 / 42 / 42 / 41 ms | 0 |
| B | **WinWin** (sidebar project switch, confirmed by `getCwd()`) | **15,797 entries** | 36 / 37 ms | 0 |

CPU profiles agree: longest single sample gap 84 ms (A) and 37 ms (B); no function exceeds 50 ms of self
time anywhere.

⇒ Six isolated cells plus two real-instance cells, all with the switches **off**, never reproduce a
seconds-long stall. But those two real-instance cells measured **creating** a thread; the gesture the
user reported - switching to an existing conversation - had not been measured at all until §6c.

## 6c. The switch path measured properly: a 13 MB transcript is still under 300 ms - and the user's instance stalled 7.2 s with `on=none`

The first attempt was void: the twelve threads offered by the state were the **empty** ones I had
created myself that afternoon (`messages: []`). Selecting by on-disk transcript size instead
(`--open-heaviest`) gives:

| Thread opened | Its transcript | Project transcript total | Worst renderer silence |
| --- | --- | --- | --- |
| Miuix Migration (WinWin) | **13.1 MB** | 82.2 MB | **261 ms** |
| AutoCrop Setting Control (MoePlayer) | 4.4 MB | 21.1 MB | 222 ms |
| Analyze Userscript Project (MGGA) | 0.1 MB | 0.1 MB | 242 ms |
| Project Analysis (antigrative-dashboard) | 0.0 MB | 0.0 MB | 175 ms |

The CPU profile of the same instance shows a 54 ms longest sample gap and 97 ms maximum self time in
any function. So the switch path is quiet here too.

Yet the user's own instance recorded `LOOP_STALL ms=7194` at 16:24:01 - twelve seconds after a start
that carried **no** switches (`FLAGS … on=none`), at the same instant as a second view
(`inst=3204#2`). The two results do not contradict each other: the difference is **state**, not code.
My instance is a *copy* of the profile with no windows already open, no session mid-run and no manually
built layout.

So this round adds the instrument that can tell the two threads apart without asking anything of
anyone: **`PAGE_SLOW`**. Every tick, the carrier already writes the readings into the page, and only
the renderer's main thread can answer that write - so timing it measures "how long the window could not
answer" from outside. No gauge code inside the widget, no version bump, no frozen board in the window
that is already open.

- `LOOP_STALL` large, `PAGE_SLOW` small ⇒ the **main process** was held (menus, IPC, other windows).
- Both large ⇒ the page the user is looking at was held - the reported symptom.
- Both small and it still feels stuck ⇒ look at the compositor/GPU (this machine's card has a WHEA/TDR
  fault history), which no JS-level gauge can see.

## 6d. How the "root-cause chain" was written, and how it collapsed (a withdrawal record)

Relaunched with `--inspect=127.0.0.1:9339`, let the tool click New thread four times, and recorded
the **main process**. Two of the five rows below were promoted into a conclusion at the time; each row
now states whether it still holds:

| Fact | Number | How it was measured | Standing verdict |
| --- | --- | --- | --- |
| Main-thread self time inside `child_process.spawn` | 15,488 ms of 50,000 ms = 31% | Node inspector CPU profile (`ccq-main-*.cpuprofile`) | **Background only, not a freeze marker**: that 50 s window contains **zero** `LOOP_STALL`, so the 31% may simply be what "not frozen" looks like |
| Renderer in the same window | 45.9 s idle, longest sample gap 13 ms, silence ≤246 ms | page profile + CDP heartbeat | Holds (renderer is clean) |
| `git.exe` children the host creates while idle | 57 per 60 s | 500 ms census of newly appearing child pids | Holds - the host's idle behaviour, worth reporting upstream |
| Cost of launching one process here | ~~`whoami` 35-131ms, `where` 174-265ms, `cmd /c ver` 85-261ms, `git --version` 50-211ms, `powershell -c exit` 543ms~~ | `tools/measure_process_launch_cost.py` | **Void - contaminated by my own harness**: those samples were taken while I was walking 400k files and launching isolated instances |
| Host frames next to the spawn time | `gitEnv @ index.js:5995` 312 ms, `env @ index.js:6340` 20 ms, `realpath` 271 ms | same profile | Holds at the hundreds-of-ms scale, but cannot be inverted into an explanation of the whole freeze |

Clean retests (late on 2026-10-16, same script, same machine, two cells):

| Condition | Readings | Conclusion |
| --- | --- | --- |
| Host running, harness **doing nothing**, `--watch 70 --interval 3` | min 18 ms / **p50 20 ms** / max 31 ms | Process creation on this machine is **healthy** (threshold <30 ms) |
| Same probe while six new conversations are being created concurrently (`--isolated --private-runtime --threads 6 --seconds-per 5`) | every sample 18-26 ms, p50 21 ms | It does not get expensive during a spawn storm - **the "spawn x costly process creation" chain does not hold** |

That concurrent run logged the silence after each click itself as `242/206/241/202/227/265 ms`, which also
confirms §6: **an isolated instance never produces a seconds-long freeze**. So the arithmetic that "closed"
the case - 30-45 spawns x 130-220 ms ≈ 6.4-8.4 s - was fake; both sides of that equation came from polluted
samples.

The three-branch table that used to sit here ("do launches fall back under ~30 ms once Command Code is
quit?") has lost its premise and is removed. **What is genuinely missing now is two observations**, each
with its price stated, your call:

1. **Profile the freeze as it happens**: one restart of your long-running instance with
   `--inspect=127.0.0.1:9339` (it closes the window you have open), then
   `.venv\Scripts\python.exe tools\run_host_flag_ab.py --main-profile --click` puts a real 6 seconds onto
   functions.
2. **Introduce the last untested variable**: one real agent turn actually streaming (it spends your quota).
   I have never sent a message, so all nine "idle / clicks only" cells cannot claim to cover the path you
   use the app on.

**§6e reorders these two**: a live capture catches nothing while there is no freeze to catch, so the load
A/B (cells B/C in §6e) comes first - it needs no quota, no restart, and controls the variables better than
either item above, because it changes only the machine load inside one and the same instance.

## 6e. The decisive cell: ten real gestures on a quiet machine, zero stalls (2026-10-16 18:43)

All 28 `LOOP_STALL` lines in `mod.log` were re-keyed by "which host process they belong to, and how long
after that process first logged they happened". Nobody had computed this table before (local times,
instances with at least two views):

| Host pid | boot | views | stalls | each stall, offset from that process's start |
| --- | --- | --- | --- | --- |
| 17376 | 10-15 18:01:56 | 7 | **0** | - |
| 26732 | 10-15 19:04:27 | 6 | **0** | - |
| 22088 | 10-15 21:51:10 | 6 | **0** | - |
| 31268 | 10-15 23:17:30 | 4 | 5 | +4.9 / +6.9 / +7.7 / +12.0 / +15.6 min |
| 30112 | 10-16 00:09:45 | 4 | 3 | +1.2 / +1.4 / +1.6 min |
| 27392 | 10-16 00:59:54 | 3 | 2 | +0.6 / +1.8 min |
| 3512 | 10-16 01:15:29 | 5 | 4 | +2.1 / +2.5 / +7.6 / +7.7 min |
| 27712 | 10-16 01:41:46 | 4 | 4 | +0.2 / +0.5 / +1.1 min (plus one at +513 min, which was the laptop sleeping - now logged as `LOOP_IDLE`) |
| 12208 | 10-16 10:45:35 | 8 | **0** | - |
| 1156 | 10-16 16:07:52 | 3 | **0** | - |
| 3204 | 10-16 16:23:49 | 11 | 10 | +0.2 / **+55.5 / +55.6 / +59.4 / +62.5 / +79.7 / +87.8** min |
| 15468 | 10-16 16:47:25 | 5 | **0** | (isolated replica) |
| **31820** | 10-16 17:55:41 | **11** | **0** | the user opened **10 views in 42 s** at 18:43:44→18:44:26, `factory_ms=0-1` |

Three hard conclusions:

1. **"Every stall falls 15-70 s after a host restart" is dead** - inside one and the same instance the
   latest stall came **87.8 minutes** after start (the sentence in §6 is corrected in place).
2. **View count does not predict stalls**: six instances opened 3-11 views each and never stalled, while
   3204 stalled 10 times out of 11. So "a new view" is one necessary condition, not the switch.
3. **The eras that stalled coincide with my own harness**: 3204's five bursts (17:19 / 17:23 / 17:26 /
   17:43 / 17:51) sit right against my tool's output timestamps - `ccq-ab-carrier.txt` 17:25:49,
   `ccq-corr.txt` 17:35:18, `ccq-corr2.txt` 17:41:41, `ccq-corr4.txt` 17:44:25, `ccq-mainprof.txt` 17:54:47,
   `ccq-burst.txt` 18:19:50. 31820's 10-views-in-42-seconds happened at 18:43, with my harness fully
   stopped since 18:42:13.
   **How strong that evidence is, stated plainly**: I copied those timestamps into the session log *before*
   deleting the files themselves under "leave no experiment traces", so they can no longer be re-checked and
   count as a correlation I observed, not as independent evidence. That is precisely why
   `tools/stall_history_by_instance.py` exists now - this table can be recomputed from the log at any time.

**Leading hypothesis now (the sixth, still unproven)**: the freeze is **system-wide I/O/CPU contention**
stretching the host's per-view path, where every new conversation awaits a serial chain of main-process
work; on a quiet machine the same gesture costs under 300 ms. This also answers the user's original
question - "why do I only hit front-end freezes in Command Code?" - because the host is one of the few
programs here that asks its main process for git / index / watcher information *per view*, which is about
the most contention-sensitive shape there is.

The experiment that splits it is cheap and its controls are cleaner than any previous round - **same
instance, same profile, same process with `--inspect` attached; only the machine load changes**:

| Cell | Load | Gesture | Expectation |
| --- | --- | --- | --- |
| A (done) | harness idle | user opens/switches 10 views | 0 stalls - already measured |
| B | a **bounded, named** load from me (400k-entry walk + two isolated replicas creating threads + a 250 ms CIM sweep) while the user opens/switches 10 more | user gesture | stalls return ⇒ hypothesis holds |
| C | sampled alongside B: disk busy seconds, commit charge, hard faults per second | - | if it holds, names *which* resource is contended |

B and C spend the user's I/O as well as their time, so they are asked for before being run; neither needs
a restart, a flag, or a sent message.

## 6f. Two empty windows, and a free baseline proving this machine is never really idle

Cells B/C were armed twice and both times nobody touched the app: the catcher ran 5.5 min then 10 min
with `trigger lines: 0 / views seen: NONE`, and the load waited out its 540 s gesture gate and exited 3
(**it pressed on nothing and spent nothing**). By the rule stated up front in §6e, neither window counts
as a result. They did, however, measure two things nobody had recorded:

| Idle baseline (127 samples / 10 min, my load never started) | mean | peak |
| --- | --- | --- |
| free physical memory | 2,726 MB | 2,846 MB |
| commit charge / commit limit | 32.68 GB / 53.59 GB | 32.96 GB |
| disk read | 12.2 MB/s | **700 MB/s** |
| `% Disk Time` | 1% | **24%** |
| `Pages Input/sec` (hard faults from disk) | 2,342 | **118,978** |
| page-fault rate of the host's four processes | 86 /s | 2,386 /s |
| host main thread (catcher, 15 s window) | **15,022 ms of 15,101 ms idle = 99.5 %**, longest sample gap 74 ms | - |

**The important row is the 700 MB/s disk peak and the 118,978/s page-in peak: during those ten minutes my
harness ran nothing at all.** Contention on this machine has sources that are not me, and when they happen
to fire is what decides whether the host's serial per-view await chain stretches into 6 seconds. That cuts
against reading the whole freeze as "Qoder's tooling crushed the host", and it gives §6e's load hypothesis
its first non-self-inflicted candidate.

Process fix, written down so it does not repeat: **cells B/C are never armed blind again.** Either the user
says "go" and I arm the instruments, or the user runs one command themselves; waiting costs nothing
(`--gate-only`, the load exits on its own at the timeout, and it aborts if free memory drops under 700 MB).

## 6g. The B/C cell, measured: valid, negative, and not enough to kill the hypothesis (2026-10-16 22:09; the user chose B4 - stop)

The instruments were armed on the user's word, and the load was lit by **the user's first gesture**
(`SLAVE inst=31820#12 -> hammering now`, 0.5 s later):

| What | This cell |
| --- | --- |
| real user gestures | **15 views** between 22:09:22 and 22:10:42 (`inst=31820#12…#26`), `factory_ms=0-1` |
| carrier log | `LOOP_STALL` **0**, `PAGE_SLOW` **0**, one `TICK_SLOW ms=439` (sub-second, our own leg) |
| the load | 39 x 6 s passes, **5,021 MB of cold reads** (21 MB/s), 147,696 file reads, plus a WMI full-process sweep every 200 ms; free memory bottomed at 2,182 MB, so its own abort guard never fired |
| sampler (proof the load was real) | CPU **27-68 %** (idle 6-24 %), `Pages Input/sec` **3,500-13,000** (idle mean 2,342), host page-fault rate peaking at **24,112/s**, `% Disk Time` 2-17 % |

By the criteria declared before the run, **the cell is valid** (at least five gestures, and pressure clearly
above the idle floor), and its result is negative: **fifteen gestures under load, still zero freezes.**

**I refuse to write that as "contention falsified"**, and the reason is a number: the load I generated was
*smaller than the peaks this machine reaches on its own while idle* (idle baseline peaks: `disk 24 %`,
`Pages Input 118,978/s`, disk read **700 MB/s**, versus my 17 % / 13,000 / 21 MB/s). The independent variable
was never pushed into the region where the hypothesis predicts failure, so the negative result says "my load
was not enough", not "load is irrelevant". Recording B4 (stop) here is what keeps a later reader from turning
this cell into a refutation it does not support.

One loose end that survived the whole night: **the same instance** (pid 31820, the same 65-conversation
profile) accumulated **26 view attachments today with zero stalls**, while pid 3204 yesterday and this
afternoon stalled 10 times out of 11. The difference is not in the code, not in the flags, not in transcript
size - and not in any load I was able to produce.

## 6h. 2026-10-17 01:04 retest: the visible end point of the freeze is the status row under the composer, and three gauges went in the same day

**The user's new fact**: after a double-click start it still froze, and their own reading was "you can see it is
waiting for the little `Mod status: CCQ · 服务在推` row under the input box, while the board loads fast". That is
the first time the 6-8 s block has a **marker a person can see on screen**.

### Root-cause analysis (where this round got to)
The two logs line up to the millisecond (host `main.log` is local, carrier `mod.log` is UTC; local below):

| Local | Event | Source |
| --- | --- | --- |
| 01:04:40.5 | `Command Code starting — v0.1.55` | host `main.log` |
| 01:04:41.7 | `[startup] … main.ready-to-show +617ms (3338ms)` - window is showable | host `main.log` |
| 01:04:49.25 | `[thread-index] ready (66 threads…)` | host `main.log` |
| 01:04:49.42 | `FLAGS on=none` + `LOAD inst=37752#1 factory_ms=16` (first session's mod host ⇒ the row becomes writable) | `mod.log` |
| 01:04:49.52 | `INJECT ok` (readout mounted) | `mod.log` |
| 01:04:54.02 | `SLAVE inst=37752#2` | `mod.log` |
| 01:05:04.18 | **`LOOP_STALL ms=7219`** - the main process did not answer for 7.2 s | `mod.log` |
| 01:05:04.29 | `SLAVE inst=37752#3` - the new view's row lands 105 ms later | `mod.log` |
| 01:05:10.47 | `RELEASE` + `Command Code quitting` | both |

The status row travels `setStatus → publishModStatus → IPC_PUSH.MOD_STATUS` and is replayed level-triggered on
subscribe, so "the row has not appeared yet" is a human-readable form of "the main process has not reached it".
The board being fast is expected: it is a separate window over the local 18927 service and never queues behind
the host's main thread.

### Excluded this round (all measured today)
- **Not our carrier**: `factory_ms=16`, and that process logged **zero** `TICK_SLOW` / `STAMP_SLOW` / `PAGE_SLOW`.
- **Not the registered roots**: largest is 13,209 files (WinWin); the one mounted today, Make-GitHub-Great-Again,
  has 6,932 files (5 nested `node_modules`, 4,265 files inside them) and walks in 0.5 s warm.
- **Not git**: `git status` is 180-245 ms per root (with `core.fsmonitor` and `untrackedcache` already on).
- **Not transcript size**: the active session is 136 KB; the 13 MB one lives in WinWin, off this path.
- **⚠ A hypothesis I raised and then killed myself**: the startup gap `ready-to-show → [thread-index] ready`
  is bimodal (1.2-3.4 s vs 6.1-7.5 s) and I took it for the freeze's other face. Pairing 27 launches against
  `mod.log`: a 6.25 s slow start opened 7 views with **zero stalls**, a 1.73 s fast start had **4 stalls**
  ⇒ slow startup does **not** predict the freeze; the idea is withdrawn, do not cite it as a lead.
- The `v19` in the user's message was checked too: what is installed is **v20** (manifest built 10-16 16:54,
  log says `v=20`, `--mod-status` reports no drift).

### The plan = three gauges (this round installs instruments and changes no behaviour)
| Gauge | What it adds | Cost | Bounds and failure modes |
| --- | --- | --- | --- |
| A witness | appends to the `LOOP_STALL` line: `witness main_cpu_ms=… of_wall_ms=… machine_busy=…% free_mb=…->… rss_mb=…->… electron_ws=… views=…` | one `process.cpuUsage()` + `os.cpus()` + `app.getAppMetrics()` per tick, all cumulative diffs; **no spawn, no network, no page write** | `LOOP_IDLE` (suspend) deliberately gets no witness - a diff across a sleep is a lie |
| B the host's own 20 ms ring | `STALL_RING … interval_ms=20 max_lag_ms=… samples=… over_200ms=…`, resolution the carrier's 2.5 s clock cannot reach | **one** `executeJavaScript` calling `electronAPI.performanceSnapshot()` after a stall; requires the host to start with `COMMANDCODE_DESKTOP_PERF=1` (set on this machine via `setx`) | with the switch off the line is not written at all; the once-per-process `FLAGS … perf=on/off` says "the ring never existed" instead of leaving a silent absence |
| C one-shot sampling profiler | `PROFILE stop=captured … top=[fn@file:line Nms\|…]` - the **only** leg that names a function, and it runs on the plain double-click path with no debugging port | V8 sampling at 2 ms, opened only inside a 45 s window that every mount re-arms | at most 3 captures per process; `session.disconnect()` in `finally`; when nothing was armed it writes `PROFILE none captures=N window_left_ms=…` rather than staying quiet |

**Judgement written down in advance**: `main_cpu_ms ≈ ms` ⇒ the main process was burning CPU (read C's top frame);
`main_cpu_ms ≈ 0` with low `machine_busy` ⇒ a synchronous wait (I/O or an IPC round trip), not contention;
high `machine_busy` with another Electron process ballooning `electron_ws` ⇒ contention, and it names who.

**Observer effect, stated plainly**: the B switch adds the host's own 20 ms probe (50/s) to its main process and C
costs roughly 1-3% CPU while armed. Both are paid for attribution - neither reading may be treated as a
zero-load baseline.

### Verification
- Fixture (this project's "compile" cell): `node tools/check_mod_carrier.mjs` **37/37**, of which 5 assertions are
  new (witness fields paired, `electron_ws=tab:215MB+gpu:90MB`, ring read back with `max_lag_ms=6980`, no ring
  line while the switch is off, and a named top frame present).
- Unit tests: `.venv\Scripts\python.exe -m unittest discover -s tests -t .` **188 OK**; `tests.test_mod_carrier`
  **21 OK** (new `StallWitnessTests`, 7 cases). No warnings, no failures.
- Red/green: deleting the witness tail ⇒ 2 FAILs; breaking the ring gate ⇒ ring FAIL; deleting
  `stopProfiler("captured")` ⇒ PROFILE FAIL; dropping `perf=` from FLAGS ⇒ 2 FAILs. Each mutation was reverted and
  the run re-greened.
- Install check: `entry.py --install-mod` ⇒ `action=updated`; `--mod-status` ⇒ `payload_matches_source=true`,
  `widget_version=20` (**no version bump, so the service does not need a restart** - an open board would not be
  rejected by its own version guard).
- **On the real machine: still to do.** The host reads `~/.commandcode/mods` only at start and `setx` only reaches
  new processes, so both cells land on the user's next host restart.

### Reading it back and undoing it
- After the next freeze: `grep -a -E "FLAGS|LOOP_STALL|STALL_RING|PROFILE" "$LOCALAPPDATA/CommandCodeQuota/mod.log" | tail -20`,
  or recompute history with `.venv\Scripts\python.exe tools\stall_history_by_instance.py`.
- Undo B: `reg delete "HKCU\Environment" /v COMMANDCODE_DESKTOP_PERF /f`.
- Undo A/C: `git revert 39a774e`, re-run `--install-mod`, restart the host.
- Pre-change checkpoint: `539e791` (tree was clean); exact rollback `git reset --hard 539e791`.

### Summary of the round
The single sentence "it is waiting for the little row under the composer" turned a main-process block into
something visible on screen, and for the first time let the carrier log and the host's `[startup]` chain be aligned
to the millisecond - at the price of killing a hypothesis I had just raised. The freeze is **still unfound and
unfixed**, but three independent gauges now watch the same stall: who burned CPU, the host's own 20 ms timeline,
and the function name.

### Commits
- `39a774e` `[diag] Explain a freeze instead of only timing it` (gauges A/B/C, 5 fixture assertions, 7 carrier tests)

## 6i. 2026-10-17 11:07 - the user restarted and reproduced: the gauges ran for real, and the reading changed direction

### Numbers (pid 24688, `FLAGS … perf=on` ⇒ new carrier and new switch both live)
| Local | `LOOP_STALL` | `main_cpu_ms` / `of_wall_ms` | `machine_busy` | hottest `PROFILE` frames | 0.1-0.4 s later |
| --- | --- | --- | --- | --- | --- |
| 11:08:24.156 | 6227 | **265** / 6227 | 10% | `(idle) 24949ms`, **`(anon)@?:-1 5686ms`** | `SLAVE #2` |
| 11:08:31.841 | 7686 | **1360** / 7686 | 17% | **`(anon)@?:-1 5727ms`**, `(idle) 1141ms` | `SLAVE #3` |
| 11:08:40.014 | 8173 | **1234** / 8174 | 14% | **`(anon)@?:-1 5686ms`**, `(idle) 1838ms` | `SLAVE #4` |
| 11:18:30.424 | 7820 | **391** / 7820 | 14% | `PROFILE none captures=3` (bound hit; now raised to 5) | `SLAVE #5` |

### What the numbers say
1. **The host process was not working, in CPU (Central Processing Unit) terms**: 0.26-1.36 s of CPU inside
   6.2-8.2 s of wall time.
2. **The machine was not busy**: `machine_busy` 10-17%, below the *idle* peak measured in §6f (24%).
3. **The hot 5.7 s sits in `(anon)@?:-1`** - a V8 frame with no url and line -1, i.e. time with no JS script of
   its own, which is what native (C++) code looks like from the sampler. Combined with (1): **a native wait on
   the main thread** (kernel wait: synchronous child process / synchronous socket / `Atomics.wait` class),
   not computation and not contention.
4. **5686 / 5727 / 5686 ms - a 41 ms spread across three freezes**. Contention makes the duration drift with
   load; a fixed duration looks like a **timeout**. This machine has a known DNS-hijacking noise source
   (S302, GitHub intermittent), so a fixed-magnitude candidate now exists that is worth checking.
5. **The instruments clear themselves**: `post@node:inspector:114` cost 115-135 ms over a 31 s window (~0.4%),
   `spawn@?:-1` 20-32 ms ⇒ "my sampler is causing the freeze" does not survive contact with the log.
6. Every stall is followed 0.1-0.4 s later by `SLAVE inst=…#N` ⇒ view creation stays a **necessary condition**
   (§6e), but the cause is the native wait *before* the view, not mod loading (`factory_ms` 0-6 ms).

⇒ **The leading hypothesis changes**: "system-wide I/O-CPU contention amplifying the per-view serial await" is
weakened on shape (readings 1, 2, 4). The new lead is **one native blocking wait of about 5.7 s, timeout-shaped**.
Still unproven, still unfixed.

### Two mistakes of mine (both are the "green does not mean it runs" lesson, live)
- The bridge method is **`electronAPI.getPerformanceSnapshot()`**. I read a truncated grep line and wrote
  `performanceSnapshot`, so all four stalls returned `STALL_RING unusable {"ccq":"no-bridge"}` - which looked
  like a perfectly reasonable "the page has no bridge". The expression now uses the real name, `no-bridge`
  self-reports `hasApi` / `perfKeys` / `href`, and the fixture's stub only answers the exact name.
- Two assertions I wrote searched for `]<=` where the format is `<=`, so they could never have passed. Both now
  have a mutation that turns them red.

### Plan (second iteration this round)
Each hot frame in `PROFILE` now carries its caller chain: `<=[named ancestor < ancestor …]`, because a native
frame has no url of its own and only its callers say which JS put the thread there. Capture bound raised 3 → 5:
the freezes come in bursts and the fourth one hit the limit.

### Verification
- Fixture **38/38** (new assertion for the caller chain), unit tests **188 OK**, `tests.test_mod_carrier` **21 OK**.
- Red/green: renaming the method back ⇒ the ring check FAILs; dropping the chain ⇒ the chain check FAILs; both
  reverted and re-greened.
- Install check: `--install-mod` ⇒ `action=updated`; the installed `index.ts` and `HEAD:mod/index.ts` share byte
  SHA `4fb3b740…`.
- **Real machine: still to do** - today's numbers came from the previous carrier build, so the caller chain and
  the fixed ring leg have not yet been exercised on the user's host.

### Summary of the round
First positive readings in this whole investigation: not our code, not CPU, not contention - one ~5.7 s native
wait with a timeout's shape. The price was catching two of my own errors that were green while doing nothing.

### Commits
- `537259a` `[diag] Name the caller behind a hot frame, and call the bridge by its real name`

## 6j. 2026-10-17 12:29, second real-machine run: the host's own 20 ms ring speaks and contention is measured dead

### Numbers (pid 29328, `perf=on`; the ring produced data on the user's machine for the first time)
| Local | our wall clock | `main_cpu_ms` | `machine_busy` | **the host ring's own block** | samples >200 ms |
| --- | --- | --- | --- | --- | --- |
| 12:39:08 | 6471ms | 140 | **10%** | **5937.9ms** | 1 |
| 12:43:27 | 6722ms | 375 | **29%** | **6029.9ms** | 1 |
| 12:48:27 | 7063ms | 188 | **39%** | **6038.1ms** | 1 |

### The four hardest conclusions of the whole investigation
1. **Contention as the driver is quantitatively falsified**: `machine_busy` went 10% → 29% → 39% (4x the load)
   while the block barely moved (5938/6030/6038 ms). The load hypothesis predicts the duration drifts with load,
   and that prediction **failed**. §6g could only say "my synthetic load was not enough"; here the machine's own
   load varied and the freeze did not, which is a stronger falsification than anything I can manufacture.
2. **It is one clean stall, not a stutter**: exactly **one** sample above 200 ms per freeze at 20 ms resolution
   ⇒ a single ~6.0 s block, not a chain of small hitches (which is what GC / microtask storms look like).
3. **Not computation**: 140/375/188 ms of CPU (Central Processing Unit) against 6.5-7.1 s of wall time ⇒ the host
   spent 2-5% of the window working and the rest waiting.
4. **Consistent with §6i's native frame**: `(anon)@?:-1` was 5686/5727/5686 ms there and the ring says
   5938/6030/6038 ms here ⇒ about 5.7 s of a ~6.0 s block sits in native code with no JS script of its own, and
   **across two sessions and six freezes the number is the same number**.
5. **A new necessary-condition observation**: these three freezes landed 4-9 minutes after the most recent mount and
   recurred roughly every 4.3-5.0 minutes ⇒ this particular await does **not** wait for a view, it is
   **periodic**. Nothing measured before this ran long enough to see that shape.

### My third mistake (same lesson, third time)
**Gauge C captured nothing this run** - all three wrote `PROFILE none … window_left_ms=0`. I had sized the window
as "30 s after a mount" while the freezes arrived 4-9 minutes after one: **the window followed the trigger I had
assumed (mounts) instead of the one already on record**. The leg that can name a function idled for a whole round,
and last round I shipped it as "to be verified" rather than noticing the shape was wrong.

### Plan (third iteration)
- **Arm from the sighting**: any `LOOP_STALL` immediately opens a **5-minute** window (`PROFILE_SIGHT_ARM_MS`),
  still capped at 5 captures per process, and a successful capture re-arms, because these come in bursts.
- `STALL_RING` now carries `host_block=[from->to]`: the host's own probe gives the second the thread resumed,
  which is the only timestamp worth aligning other evidence against.
- Two new fixture rules: `sight_arm` must sit between 120 and 600 s (otherwise it cannot cover minute-scale
  spacing), and **at least two captures in one process** (the bound must not blind the sampler during a burst).

### Verification
- Fixture **39/39**, `tests.test_mod_carrier` **23 OK**, full suite **190 OK**.
- Red/green: `PROFILE_SIGHT_ARM_MS=60_000` ⇒ the bound check FAILs; deleting the sighting arm ⇒ the carrier test
  FAILs; reverted and re-greened.
- Install check: `--install-mod` ⇒ `action=updated`; installed `index.ts` shares the byte SHA `6dd9b74b…` with `HEAD`.
- **Real machine: still to do** (a third host restart is required) - the numbers above came from the previous build,
  so the sighting arm and `host_block` have not yet run on the user's host.

### Summary of the round
"About 6 seconds" now has three independent, mutually consistent sources (our tick, the host's 20 ms ring, the V8
sampling frame), constant across sessions and immune to a 4x load swing. Contention and computation are both
measured dead; what is left is **one ~5.7 s native wait, recurring roughly every 4-5 minutes**. The function name
is still missing, and the reason is my own window shape - now fixed to follow the sighting.

### Commits
- `8fca8ce` `[diag] Arm the hunt from a sighting, because the freezes do not wait for mounts`

## 6k. 2026-10-17 13:05, third real-machine run: the freeze waits for no view and no sighting; the sampler goes always-on - and one of my checks could never have failed

### Reading (pid 26908, started 13:05:30, `perf=on`, the "arm from a sighting" build)
| Local | since start | wall | `main_cpu_ms` | `machine_busy` | host ring | samples >200 ms | gauge C |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 13:18:13.192 | **12 min 43 s** | 7249ms | 468 | 35% | **6104.1ms** | **1** | `PROFILE none … window_left_ms=299996` |

For contrast: the 29328 freeze landed 9 min 49 s after start, and that process only printed
`main.ready-to-show` at 12:39:00 - 9.7 minutes after `window-created`.

### Three conclusions
1. **The ring confirmed on a second run, and it is the harder number**: 6104.1 ms with
   `over_200ms=1` - one clean ~6.0 s block again. `host_block=[1792214287085->1792214293189]` now
   pins the second the thread resumed, so any outside evidence can be aligned to it.
2. **"Creating a view is a necessary condition" no longer holds either**: this freeze landed 12.7
   minutes into a process that held **one** view, and `SLAVE #2` appeared 0.2 s **after** the block
   ended. The mount looks like the consequence, not the trigger.
   ⚠ One thing I do not know: **whether the user touched anything around 13:18**. Without that
   answer, "no gesture needed" is "not yet falsified", not measured.
3. **Gauge C idled again, and the reason is that twice in a row I sized the window around my
   assumed trigger**: first "30 s after a mount" (§6j), then "5 min after a sighting" (this section).
   **The first freeze of any process necessarily falls outside both** - that is structural, not bad
   luck. The sampler is now always on: 10 ms sampling, buffer rotated every 60 s so memory stays one
   minute deep, rotations silent, capture bound still 5 per process. Cost was measured, not assumed:
   at 2 ms the inspector leg cost 115-135 ms over 31 s (~0.4%); 10 ms is cheaper still.

### My fourth mistake of the same shape, and the uglier one
I wrote "the installed `index.ts` matches `HEAD` byte for byte" **three times in a row**. That check
**could not fail**: my patch scripts wrote the file in text mode, so the tree was CRLF; the installer
copied those bytes verbatim, so the installed copy was CRLF; and git stores LF. At the moments I
compared, both sides came from the same source, so it "passed" while checking nothing.
⇒ `build_mod` normalizes the entry to LF (the mod runs on either ending, but the check has to be
able to fail), and the test writes its fixture in **bytes** - producing CRLF with `write_text()` and
then "detecting" it would be setting my own exam paper.

### Verification
- Fixture **43/43**, full suite **191 OK**, `tests.test_mod_carrier` **23 OK**, `tests.test_mod_install` **22 OK**.
- Mutations run this round, each turning exactly one check red: rotation window 5 s ⇒ bound FAIL;
  sampling 500 µs ⇒ bound FAIL; deleting the rotation call ⇒ "the capture reads a rolled window" FAIL
  (`ran_ms=2793`); making a rotation write a line ⇒ "silent rotation" FAIL (five extra lines);
  deleting the LF normalization ⇒ the byte-parity test FAIL.
- Rotation is really exercised: the fixture gained a carrier copy whose `PROFILE_ROTATE_MS` is 300 ms, so
  five windows roll by inside 1.5 s, and the freeze after them is still captured (`ran_ms=1061`).
- Install check, now meaningful: `git show HEAD:mod/index.ts` and `~/.commandcode/mods/ccq-gauge/index.ts`
  share SHA `8f73e83c…`.
- **Real machine: still to do (fourth restart)** - this build samples from the first second of the
  process, so the *first* freeze should produce the function name.

### Summary of the round
The attributable picture is sharper: **one ~6.0 s whole-block native wait on the main thread, almost no
CPU burned, invariant to machine load, and not requiring a new view**. The name is still missing, and the
reason was my window following my assumption. It now follows the measurements.

### Commits
- `153e590` `[diag] Keep the sampler open for the whole session, because the freeze is unscheduled`
- `9dd4bb6` `[fix] Make the installed carrier comparable byte-for-byte with what git stores`

## 6l. 2026-10-17 13:53, fourth real-machine run: **found it** - the freeze is inside `startProjectWatch` → `@parcel/watcher`'s native `subscribe`, and the trigger is **switching project**

### The user's discrimination first (a better cell than anything my tooling built)
> Switching between chats **in different projects** freezes; switching chats **inside the same project** does not.

That closes the question §6k left open ("was there a gesture?"): yes, and it is specifically the *change of project root*.

### Numbers (pid 20804, started 13:53:47, the always-on sampler build)
| Local | wall | `main_cpu_ms` | `machine_busy` | host ring | **`PROFILE` top frame with its caller chain** |
| --- | --- | --- | --- | --- | --- |
| 13:54:17.748 | 7918 | 516 | 42% | 6120 | `(anon) 5884ms <= [subscribe@wrapper.js:68 < startProjectWatch@index.js:20651]` |
| 13:54:47.593 | 7337 | 422 | 46% | 6075.2 | `(anon) 5852ms <= [same]` |
| 13:54:59.018 | 6424 | 360 | 33% | 6001.7 | `(anon) 5748ms <= [same]` |

All three are the **same chain**, 5748-5884 ms. The always-on design paid for itself immediately: the
*first* freeze of the process (30 s after start) is the one that got named.

### Source check (`out/main/index.js`, the installed 0.1.55)
- `:20652 async function startProjectWatch(webContents, projectPath, displayPath)`
- `:20656 if (desktopFlagOn("DISABLE_FILE_WATCHER")) return { success: true, active: false };` ⇒ **there is a switch**
- `:20662 if (existing && existing.projectPath === projectPath) return { active: true };` ⇒ **this is why staying in one project is free**
- `:20706 await watcher.subscribe(projectPath, …, { ignore: IGNORED })` with
  `IGNORED = [".git","node_modules","dist","out","build",".next",".turbo",".cache","coverage",".DS_Store"]` (bare names, see §9.2)
- `:20766` a second `subscribe(<root>/.git, …)` right after ⇒ one project change costs **two native subscriptions**
- `wrapper.js:68` (`@parcel/watcher` 2.6.0) is `await binding.subscribe(dir, fn, opts)` ⇒ **the time is inside native
  code**, which is exactly why V8 has no url for it and why CPU (Central Processing Unit) never rises.
- Corroborates §9.6 in passing: the profile also shows `spawn@… < runGit@index.js:6014` at 90-180 ms - the host's git
  polling really does sit on the main thread.

### My own probe (the host's own `@parcel/watcher`, the same `ignore` list, all four registered roots)
| Root | first subscribe | unsubscribe | second subscribe | `.git` subscribe |
| --- | --- | --- | --- | --- |
| MoePlayer | 85ms | 0ms | 69ms | 65ms |
| WinWin | 65ms | 0ms | 64ms | 63ms |
| antigrative-dashboard | 65ms | 0ms | 67ms | 72ms |
| Make-GitHub-Great-Again | 65ms | 1ms | 71ms | 63ms |

⇒ **Same binary, same directories, same arguments: 65-85 ms outside the host, ~5.8 s inside it.** So the 5.8 s is
**not** the size of the root - independently ruled out by the durations differing by 136 ms across roots that differ
25x in file count - it is **state inside the host process**. Unproven mechanism candidates: `watches` is keyed by
`webContents.id`, so every session keeps its own subscription until that webContents is destroyed, and each new
`subscribe` pays for the accumulated ones; or the native backend's lock/event drain on the main thread. **That is what
the next cell has to bisect.**

### My fourth withdrawn conclusion
§6 listed "subscription / snapshot / realpath / watchman probe" as **excluded**, measured in an isolated instance that
only ever clicked `New thread`. **Wrong scope again (third time)**: the change-project path was never exercised. §6l
withdraws it formally.

### Verification
- Fixture **43/43**, full suite **191 OK** (no code changed this round; source reading plus a probe).
- Probe discipline: 4 subscribe + 4 unsubscribe + 4 `.git` subscriptions, all released in the same run; the script
  lived in `%LOCALAPPDATA%\Temp` and was deleted (0 leftovers confirmed).
  ⚠ The host was **running** (4 processes) during the probe, so 65-85 ms is a "host present" reading, not an idle baseline.

### Summary of the round
**Trigger**: changing project (staying in one project hits the `:20662` fast path). **Where the time goes**:
`@parcel/watcher`'s native `subscribe` inside `startProjectWatch`, ~5.8 s, one whole block of the main thread,
almost no CPU, independent of machine load and of directory size. **Mitigation exists**: `CMD_DISABLE_FILE_WATCHER=1`
skips the whole function at `:20656` (functional cost documented in §8). **Unproven**: why it costs 90x more inside the host.

### Commits
- No code change this round (previous: `9dd4bb6`).

## 6m. 2026-10-17 afternoon: A1 killed all three candidates, B's mitigation flag is set, and two experiments remain for the "90x"

### A1 results (all measured outside the host, with the host's own `@parcel/watcher` 2.6.0 and its exact `ignore` list)
| Candidate | How it was tested | Reading | Verdict |
| --- | --- | --- | --- |
| Subscription pile-up (the host keys `watches` by `webContents.id`) | subscribe the same root 8 times | 1st = 80ms, **2nd-8th = 0-1ms** | **refuted** |
| An event backlog makes a later subscribe queue | write 4000 files into a **nested** `node_modules` (8 listeners received **32,024** events), then subscribe another root | **38ms, then 0ms** | **refuted** |
| Directory size | subscribe `C:\Users\SilverT1ger` (~340k files), the install dir, `AppData\Roaming` | **83 / 66 / 63ms** | **refuted** |
| The same call inside the host | three profiles from the user's machine | **5884 / 5852 / 5748ms** | fact |

⇒ **The 90x is not subscription count, not an event backlog, and not directory size.** What is left lives inside the
host process (Electron main-process napi/libuv conditions, or the call overlapping an `unsubscribe`/earlier
subscription) and cannot be measured from outside.

### Instrument added for this (`ab606bd`)
The stall page read now fetches the ring **and** `getAppState`, producing:
```
STALL_ROOT inst=… project=<the host's projectPath at that moment> name=<projectName> threads=<sessions> projects=<registered roots>
```
so the next real freeze states which directory it was subscribing instead of leaving me to guess. On the fixture
side the mechanism changed too: it no longer answers the page expression with a canned object, it **evaluates the
carrier's real bytes against a fake `window.electronAPI`**, so a mistake inside the expression itself goes red -
three mutations confirm that.

### B is in place
`setx CMD_DISABLE_FILE_WATCHER 1` was run and read back (`HKCU\Environment` = `REG_SZ 1`). It lands exactly on
`out/main/index.js:20656`, which skips `startProjectWatch` whole. Cost and undo are in §8.

### Not finished (stated so nobody reads it as done)
"Why 90x more expensive inside the host" is still open. Only two routes remain:
1. **Drive the project-switch gesture in an isolated instance** (mine, seeded profile, own debugging port). New code
   needed: sidebar project rows are **not** `button/a/[role=button]`, so the click has to be "deepest element whose text
   starts with the name + dispatched mousedown/mouseup/click"; and the carrier in that instance would **stand down**
   behind the user's running instance's claim, so it needs its own `LOCALAPPDATA` to get a `mod.log` of its own.
2. **Time one `subscribe` from inside the host process** (the carrier `createRequire`s the same module, subscribes the
   current root once, unsubscribes immediately). ⚠ **This really costs the user another ~5.8 s**, because that call
   blocks in-process - so it needs explicit consent first. If it is ever built, the shape should be one probe per
   process, always unsubscribed.

### Verification
- Fixture **44/44**, full suite **192 OK**, `tests.test_mod_carrier` **24 OK** (new: a stall must name the root).
- Mutations: expression drops the root ⇒ root check FAIL; wrong bridge method name ⇒ both ring and root FAIL;
  misspelled sample key ⇒ ring FAIL.
- Install check: `--install-mod` ⇒ `action=updated`; disk copy shares byte SHA `4f1f55bd…` with `HEAD`.
- **Real machine: still to do.** Both `STALL_ROOT` and B's mitigation need the user to restart the host (mods are read
  once at start; environment variables only reach new processes).
- Probe leftovers: 0 ccq probe files or sandboxes under `%LOCALAPPDATA%\Temp`; all 8 subscriptions and 4 `.git`
  subscriptions were released.

### Commits
- `ab606bd` `[diag] Name the root being subscribed, and make the fixture run the real page expression`

## 6n. 2026-10-17 17:59 - mitigation confirmed: changing projects no longer freezes, and my verdict on A2

### Reading (pid 26536, started 17:59:47 local)
```
[17:59:47.179] FLAGS inst=26536#1 pid=26536 on=DISABLE_FILE_WATCHER perf=on
[17:59:47.184] LOAD ... factory_ms=7          <- the carrier is the new build (STALL_ROOT is in it)
[17:59:47.283] INJECT ok
[17:59:51 / 17:59:54 / 17:59:58 / 18:00:22 / 18:00:23] SLAVE inst=26536#2...#6
(LOOP_STALL in this process: none)
```
`on=DISABLE_FILE_WATCHER` is the carrier's own report, not my memory; the 13:53 build froze three times in a row for
5.7-7.9 s on the same gesture.

### Why this negative observation has only indirect opportunity evidence
With `startProjectWatch` skipped at `:20656`, changing roots leaves **no trace at all** in the carrier log (no stall,
therefore no `STALL_ROOT`). That the session really did change roots rests on outside evidence: `app-state.json`
(written 18:04:53) now reports the active root as `antigrative-dashboard`, where it was
`Make-GitHub-Great-Again` at 13:53, with all four roots expanded.
⇒ **The conclusion holds, the witness is indirect.** A direct witness would need a "log every root change" line, which
costs one extra page round trip per tick - I did not add it unasked (the §6f rule: instruments that add load get asked
first).

### Should A2 still be done? My verdict: **no** - unless one of two things changes
1. **It no longer affects use**: trigger (changing project), location (`binding.subscribe` inside `startProjectWatch`),
   and mitigation (`:20656`) are all settled, and the mitigation is confirmed on the real machine.
2. **"Why 90x inside the host" is upstream's question.** The call sits in `@parcel/watcher`'s native binding, invoked by
   the host's own function. A1 already eliminated the three candidates reachable from our side - subscription count,
   event backlog, directory size - and **that is what makes the upstream report credible**: we are not handing them
   "probably your big repository" as a conclusion. Going further needs the binding/main-process internals we cannot see
   and they can log in one line.
3. **Both remaining routes add little**: A2-1 (isolated instance) has never reproduced and is likely another empty cell;
   A2-2 (timed `subscribe` inside their process) **costs the user another real ~5.8 s freeze** to restate a fact we
   already measured.

**What would reopen A2**: ① you decide the loss of immediacy is unacceptable and drop the flag - then `STALL_ROOT`
names the subscribed directory on the next freeze and A2's value jumps back up; ② upstream asks for a minimal
reproduction - then A2-1 is worth building as a deliverable, not as an investigation.

### Commits
- No code change this round; documentation only (and §8 twice corrected - first overstating, then stating the real cost).

## 6o. 2026-10-17 19:47 clean-environment retest: **the subscribed root finally has a name**, and 13x the size costs the same time

§6n was an empty cell (`reg delete` does not broadcast, so that host still carried the flag). This time the instance was
launched from a shell that never saw the variable, and the carrier self-reports `on=none` - only now does the cell count.

### Readings (pid 39132, local times; `perf=off`, so no `STALL_RING` this round)
| project changed to | wall | main-process CPU | machine busy | `(anon)` native frame |
| --- | --- | --- | --- | --- |
| `antigrative-dashboard` (**524 files**) | 6178ms | 328 | 14% | **5850ms** |
| `MoePlayer` (4,773) | 6164ms | 468 | 34% | 5772ms |
| `Make-GitHub-Great-Again` (6,932) | 6355ms | 391 | 15% | 5687ms |
| `antigrative-dashboard` (**524**) | 6728ms | 485 | 13% | 5682ms |

⇒ three new facts:
1. **`STALL_ROOT` produced data**: the subscribed path is **the project root itself** - not the home directory, not the
   install directory. Directory size is now ruled out **inside** the app too: **13x the file count, 5.68-5.85 s, the same
   number every time**.
2. **Removing the flag brings the freeze straight back** (4 of 4), so §6n's "no freeze" was the flag's causal effect.
3. `main_cpu_ms` 328-485 ms against 6.2-6.7 s of wall (5-8%) and `machine_busy` 13-34% ⇒ consistent with a native wait
   that is neither computation nor contention.

### A small mistake of mine in this cell
Writing the new table through a Python string turned backslash+a into a BEL (byte 0x07), so `antigrative` lost its leading `a` and two
0x07 bytes went into the files. Fixed, and the whole tree was scanned for control characters. **Lesson: do not put
Windows paths in non-raw strings** - third time I broke source material that was correct before I touched it.

### The last cell still missing
**Switch projects twice with the plugin removed** (`entry.py --uninstall-mod`) - that turns the user's original question
("would it freeze without your plugin?") from inference into measurement. It needs two more gestures from them, so it
awaits their go-ahead; `--install-mod` restores everything after.

## 6p. 2026-10-17 22:17, the last cell: **it freezes without our plugin too** - measured from another process

**Conditions**: `entry.py --uninstall-mod` had been run; `mod.log` has not gained a single line since 21:57:41, so the
carrier really was absent; `main.log` shows nothing after 22:00:56, so the app was not restarted; `app-state.json`
records two root changes at 22:17:02 and 22:17:14, so the gestures really happened.

**Observation** (`tools/watch_window_response.py`, a separate process polling with `SendMessageTimeout(WM_NULL,
SMTO_ABORTIFHUNG)` every 50 ms):

```
22:17:02 ROOT -> ...\GitHub\MoePlayer
22:17:08..22:17:13  25 consecutive STALL / no reply lines (wait_ms~200 = our own timeout ceiling)
22:17:14 ROOT -> ...\GitHub\Make-GitHub-Great-Again
done: polls=11489 stall_reports=134
```

⇒ **The window stopped answering for about 5.5 s between the two root changes** - the same magnitude as the
`startProjectWatch` native wait (5.68-5.85 s) in §6l/§6o. **The freeze has nothing to do with our plugin**: what was
previously an inference ("our own frames cost 0.4%") is now a measured falsification.

### My mistakes in these two cells - all the same shape: building something that cannot fail
1. The first 7-minute watch had **no witness of any gesture**, and `main.log` shows a separate `starting` at 22:00:16,
   so I could not prove which window was being polled. I refuse to record that cell's `0 stalls` as a result.
2. I ran the background command as `... | tail -40`, so the pipe buffered and only the last 40 lines survived.
   Background jobs must write to a file directly.
3. The tool read `GetLastError()` after other calls, so it always printed 0 - a made-up field. It is read at the call now.
4. The tool pinned its window handle at start; it now re-scans every second and prints `ROOT ->` into the same output,
   so an empty window cannot be mistaken for a negative result again.

### Verification / commits
- Both upstream report copies gained the "reproduces with no extension installed" line; the probe is committed as a tool.
- The plugin is reinstalled with `--install-mod` (takes effect on the next host start).
- 22:40, on the user's instruction, **the mitigation is restored**: `setx CMD_DISABLE_FILE_WATCHER 1`, read back as
  `REG_SZ 1`. `setx` cannot reach a running process, so it needs a full quit and restart of the host; the check after
  that is the carrier's own `FLAGS ... on=DISABLE_FILE_WATCHER` line, not the registry.

## 7. What is still open, and how to close it

Unproven: **which function owns the user's 6.5-8.6 s**. The cells above exclude subscription, snapshot,
realpath, git and the probe, and demote "the flags did it" to unproven. The leads below are all closable
by a host start the user makes themselves (we never restart or drive the user's host):

1. **Read the switches back first**: the carrier now writes one line per host process into `mod.log` -
   `FLAGS inst=… pid=… on=<which CMD_ switches were in effect> perf=on|off`
   ([mod/index.ts:183](../mod/index.ts), pinned red/green; the `perf=` field is the sixth cell, added 2026-10-17,
   and it decides whether the 20 ms ring exists at all). The previous A/B was void precisely because nobody could
   prove the flag arrived; from now on that does not depend on memory.
   **Since §6h the clock no longer has to be written down by hand either**: the `LOOP_STALL` line carries its own
   witness, `STALL_RING` hands over the host's 20 ms timeline and `PROFILE` names the function.
   The correlation is still real - every stall I found overlaps a window in which my own harness was running
   tests, node fixtures or CIM sweeps - **but it must not be read backwards as "my harness causes the freeze"**:
   §6e has a same-instance contrast (10 views, harness idle, zero stalls), so the honest statement is "load is the
   leading candidate and is testable", not "load is proven". The "15-70 s after a restart" half-sentence is
   withdrawn (the latest stall came 87.8 minutes after start).
2. **Check which root the window carried**: `tools/isolate_host_freeze.py --label peek` prints
   `getCwd()`. **§6h weakened this lead**: the four registered roots are at most 13,209 files, a warm walk costs
   0.5 s and `git status` costs 180-245 ms, so none of them reaches seconds unless the root really is
   home-directory scale.
3. **Bisect the two remaining switches**: one start with only `CMD_DISABLE_AUTO_UPDATE=1` (the update
   window shares seconds with several stalls), one with only `CMD_DISABLE_FILE_INDEX=1`, recording the
   renderer each time with `.venv\Scripts\python.exe tools\trace_freeze_cdp.py --seconds 14`.

## 8. Durability and undo

- The flag lives only in the environment **at host start**. The carrier mod cannot set it (it is loaded
  after the host is up) and a `.lnk` `Arguments` field cannot carry environment variables. The only
  persistent form is a user-level variable: `setx CMD_DISABLE_FILE_WATCHER 1`
  (undo: `reg delete "HKCU\Environment" /v CMD_DISABLE_FILE_WATCHER /f`).
  **The "recommend against it" in this section is withdrawn (2026-10-17), and the flag is now set and confirmed on the
  real machine (§6n)**: §6l pinned the 5.8 s inside `startProjectWatch`, and `:20656` skips that function whole.
  The cost is smaller than first written: the two consumers in the live renderer chunk
  (`workspace-screen-CtG66O44.js`) - the file tree/change list and the git branch/status indicator - are wired to
  `onAgentState(state === "idle")` and `window.addEventListener("focus", …)` as well as to `FILE_CHANGES_TICK`.
  ⇒ what is lost is **immediacy when another program edits files** (it now refreshes when the agent finishes a turn or
  the window is refocused), which is close to invisible for the "ask the agent, look after it's done" loop. The `.git`
  subscription also disappears with it, and `clearRealpathCache()` inside `emitWatcherEvents` is no longer event-driven.
- Configuration the host wrote into the user's repositories (present in all four roots):
  `git -C <repo> config --local --unset core.fsmonitor` / `--unset core.untrackedcache`;
  to stop it being written: `setx CMD_DISABLE_GIT_FSMONITOR 1`.

## 9. Points for the upstream report (rewritten to match this evidence)

1. The `FILE_WATCH_START` handler `await`s two recursive native subscriptions **in the main process**
   (`out/main/index.js:20706` for the project root, `:20766` for `.git`) and returns their result to the renderer.
   **This is no longer an inference**: three in-process CPU (Central Processing Unit) profiles from the user's own
   machine all land on `(anon) ≈ 5.75-5.88 s <= [subscribe@wrapper.js:68 < startProjectWatch@index.js:20651]`
   (`wrapper.js:68` is `await binding.subscribe(dir, fn, opts)` in `@parcel/watcher` 2.6.0). The trigger is
   **changing project**: the fast path at `:20662` (same `webContents`, same `projectPath`) returns immediately, which
   is why switching chats inside one project never freezes. Two concrete asks: ① do not wait for these two
   subscriptions on the main thread (move them to a worker, or return first and attach later); ② `watches` is keyed by
   `webContents.id`, so subscriptions accumulate with the number of sessions and are only released when that
   webContents is destroyed - that is the first candidate for why one subscribe costs 5.8 s inside the host but
   65-85 ms outside it, using the same binary and the same arguments.
2. The ignore list passed to `@parcel/watcher` is a set of bare non-glob names, which `normalizeOptions`
   resolves to `<root>/node_modules` only ⇒ nested `node_modules` and the host's own `.commandcode/`
   are watched (measured: 2 nested events and 1 `.commandcode` event reach the callback, 0 top-level).
   `**/node_modules/**`-style globs fix it.
3. `enableFastGitStatus` writes `core.fsmonitor` / `core.untrackedcache` **into the user's repositories**
   and is not covered by the file-watcher flags. That is a persistent side effect and deserves either a
   documented default-off or an opt-in.
4. The bundled `--desktop-perf` 20 ms event-loop lag ring (6,000 samples = two minutes) **does** have an
   external reader: the preload exposes `electronAPI.performanceSnapshot()` (main-side handler
   `registerAppStateIpc` → `getMainPerformanceSnapshot()`). ⚠ This point previously claimed the opposite and
   was wrong; corrected on 2026-10-17 after reading the installed bundle. The real gaps are (a) no ring at
   all when the switch is off - the snapshot then returns `enabled:false` with no `eventLoopLag` - and (b) it
   is only computed when a renderer asks, never flushed. Keep the ring by default and write it to `main.log`
   periodically, so a user can hand over "what froze, when, for how long" without any tooling.
5. The watchman backend probe goes through `popen`, which on Windows means **an unhidden**
   `cmd.exe /c watchman …` (measured: parent = the host's main process, one per new chat, 106–138 ms even
   though it fails on a machine without watchman). On such a machine that is the "small window that
   flashes when I start a chat". Hiding the window, or caching the probe, fixes it.
   Note: part of the flashing seen here also came from **our own** service and probe consoles, which is
   already fixed by `hidden_flags()` plus exclusive port ownership.
6. **A row that survived this round's withdrawal**: even while idle the host starts 57 `git.exe` per
   minute **from its main process**, and the CPU profile attributes 31 % of that window's main-thread self
   time to `child_process.spawn`. It was **not** proven to cause the 6-8 s freeze (§6d), but "one git poll
   per second on the main thread, via spawn" is worth re-evaluating on its own — a worker/thread-pool or a
   configurable poll interval would cut main-thread occupancy on any machine.
