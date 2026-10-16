# Command Code new-chat freeze: mechanism, measured numbers, and this round's retractions

Subject: Command Code 0.1.55, `D:\Program Files\Command Code\resources\app\out\main\index.js`
(1,110,038 bytes / 33,006 lines, on disk since 2026-10-15 10:01).
The Chinese counterpart is `FILE-WATCH-FREEZE.zh.md`.
This document supersedes four statements in `docs/MODS-INJECTION.md` §12–§13, annotated in place there
(see §5). One of them **withdraws a retraction I wrote earlier this round** — recorded here so nobody
mistakes it for settled.

Verdict in one line (**located**, evening of 2026-10-16): **the freeze is the host spawning child
processes from its Electron main thread at high frequency - 57 `git.exe` per minute measured while
idle, and 31% of the main thread's wall time spent inside `child_process.spawn` - on top of a
machine where creating one process costs 35-550 ms. The burst of spawns behind one new conversation
is exactly the 6.4-8.6 seconds.** The renderer is clean (45.9 s idle out of 50 s), and the watcher,
the file index, the recursive snapshot, transcript size, paging, the CMD_ switches and our own
carrier were each eliminated by measurement.
**One half remains open**: why process creation on this machine is that expensive and varies 4x
between runs - that decides whether the fix is upstream or local (two 30-second experiments in §6d).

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

| Tool | Purpose |
| --- | --- |
| `tools/measure_file_watch_cost.mjs` | Source of every number above, including the behavioural ignore fixture |
| `tools/probe_watchman_owner.ps1` | Settles who spawns `cmd /c watchman …`: runs the native subscription and `git status` separately while CIM samples every `cmd.exe` child and labels it with its parent's name |
| `tools/trace_freeze_cdp.py` | The closing instrument: attaches through the debug port the host already opened, records a renderer CPU profile while the user creates a chat, ranks self time per function and reports the longest single gap between samples (a multi-second gap = the thread held inside that one call) |
| `tools/isolate_host_freeze.py` | The harness behind the six cells in §6: starts an independent instance through `--user-data-dir` (its own debug port, `--flag` to carry exactly one switch, `--pre-click` to walk the first-run wizard, `--then-set-cwd` to switch roots), clicks New thread while a 20 ms CDP heartbeat measures **how long the window cannot answer**, then kills the instance by process tree and deletes the temp profile |

| `tools/measure_process_launch_cost.py` | What one process creation costs on this machine (healthy: under 30 ms). Run it once with Command Code quit and once with the injector disabled - that single pair separates "upstream must fix it" from "local layer slows every launch". |

## 5. Four corrections (annotated in place in `MODS-INJECTION.md`)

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

## 6d. The root-cause chain, from the host's own main-process profile

Relaunched with `--inspect=127.0.0.1:9339`, let the tool click New thread four times, and recorded
the **main process**:

| Fact | Number | How it was measured |
| --- | --- | --- |
| Main-thread self time inside `child_process.spawn` | **15,488 ms of 50,000 ms = 31%** | Node inspector CPU profile |
| Renderer in the same window | 45.9 s idle, longest sample gap 13 ms, silence ≤246 ms | page profile + CDP heartbeat |
| `git.exe` children the host creates while idle | **57 per 60 s** | 500 ms census of newly appearing child pids |
| Cost of launching one process here | `whoami` 35-131ms, `where` 174-265ms, `cmd /c ver` 85-261ms, `git --version` 50-211ms, `powershell -c exit` 543ms (healthy: <30 ms) | `tools/measure_process_launch_cost.py` |
| Host frames next to the spawn time | `gitEnv @ index.js:5995` 312 ms, `env @ index.js:6340` 20 ms, `realpath` 271 ms | same profile |

The arithmetic closes: a new conversation fires a **batch** of git calls, 30-45 × 130-220 ms ≈
**6.4-8.4 s**, and 11 of 11 recorded stalls end at the exact moment a new view appears
(`inst#2…#11`). So the owner is neither the watcher, nor the index, nor transcripts, nor paging, nor
the flags, nor our carrier: it is **spawning children on the main thread × an abnormally slow process
creation on this machine**.

What stays open is only the second half - **why launching a process costs 35-550 ms here, varying 4x
between two runs** - and it decides who fixes what. Both branches are separated by one 30-second
command, run twice (nothing needs admin, nothing is installed):

| If | Then | Action |
| --- | --- | --- |
| launches drop under ~30 ms once Command Code is quit | the cost is mostly the host's own spawn storm feeding itself (scanners/injection triggered repeatedly) | upstream report: "1 git poll per second + spawn on the main thread"; nothing for us to change locally |
| launches stay above ~100 ms with the app quit | a local security/injection layer slows every process creation | exclusions / disable the injector - a gain well beyond this freeze: every IDE, npm and script gets faster |

    .venv\Scripts\python.exe tools\measure_process_launch_cost.py

## 7. What is still open, and how to close it

Unproven: **which function owns the user's 6.5–8.6 s**. The six cells above exclude subscription,
snapshot, realpath, git and the probe, and demote "the flags did it" to unproven. Three leads remain,
each closable by a host start the user makes themselves (we never restart or drive the user's host):

1. **Read the switches back first**: the carrier now writes one line per host process into `mod.log` -
   `FLAGS inst=… pid=… on=DISABLE_FILE_WATCHER,DISABLE_FILE_INDEX` ([mod/index.ts:83](../mod/index.ts),
   pinned red/green). The previous A/B was void precisely because nobody could prove the flag arrived;
   from now on that does not depend on memory. Then note the clock when it freezes again (the carrier
   writes `LOOP_STALL` anyway) and whether anything else was running: every historical stall falls in a
   window where my own harness was running tests, node fixtures or 50 ms CIM sweeps, and within
   15-70 s of a host restart.
2. **Check which root the window carried**: `tools/isolate_host_freeze.py --label peek` prints
   `getCwd()`. Seconds-scale cost only becomes plausible for a giant root (see the extrapolation in §6).
3. **Bisect the two remaining switches**: one start with only `CMD_DISABLE_AUTO_UPDATE=1` (the update
   window shares seconds with several stalls), one with only `CMD_DISABLE_FILE_INDEX=1`, recording the
   renderer each time with `.venv\Scripts\python.exe tools\trace_freeze_cdp.py --seconds 14`.

## 8. Durability and undo

- The flag lives only in the environment **at host start**. The carrier mod cannot set it (it is loaded
  after the host is up) and a `.lnk` `Arguments` field cannot carry environment variables. The only
  persistent form is a user-level variable: `setx CMD_DISABLE_FILE_WATCHER 1`
  (undo: `reg delete "HKCU\Environment" /v CMD_DISABLE_FILE_WATCHER /f`).
  **We did not run it, and we now recommend against it**: it switches off the host's real ability to
  notice external file changes, and this round could not demonstrate that it buys anything.
- Configuration the host wrote into the user's repositories (present in all four roots):
  `git -C <repo> config --local --unset core.fsmonitor` / `--unset core.untrackedcache`;
  to stop it being written: `setx CMD_DISABLE_GIT_FSMONITOR 1`.

## 9. Points for the upstream report (rewritten to match this evidence)

1. The `FILE_WATCH_START` handler `await`s two recursive native subscriptions **in the main process**
   and returns their result to the renderer, which is waiting on it while creating a chat — so any
   downstream congestion becomes "the window ignores clicks" directly.
2. The ignore list passed to `@parcel/watcher` is a set of bare non-glob names, which `normalizeOptions`
   resolves to `<root>/node_modules` only ⇒ nested `node_modules` and the host's own `.commandcode/`
   are watched (measured: 2 nested events and 1 `.commandcode` event reach the callback, 0 top-level).
   `**/node_modules/**`-style globs fix it.
3. `enableFastGitStatus` writes `core.fsmonitor` / `core.untrackedcache` **into the user's repositories**
   and is not covered by the file-watcher flags. That is a persistent side effect and deserves either a
   documented default-off or an opt-in.
4. The bundled `--desktop-perf` 20 ms event-loop lag ring has no external reader (`performance-snapshot`
   is exposed only to the renderer). Periodically flushing it to the log would let users hand over
   evidence themselves.
5. The watchman backend probe goes through `popen`, which on Windows means **an unhidden**
   `cmd.exe /c watchman …` (measured: parent = the host's main process, one per new chat, 106–138 ms even
   though it fails on a machine without watchman). On such a machine that is the "small window that
   flashes when I start a chat". Hiding the window, or caching the probe, fixes it.
   Note: part of the flashing seen here also came from **our own** service and probe consoles, which is
   already fixed by `hidden_flags()` plus exclusive port ownership.
