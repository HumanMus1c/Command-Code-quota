# Command Code new-chat freeze: mechanism, measured numbers, and this round's retractions

Subject: Command Code 0.1.55, `D:\Program Files\Command Code\resources\app\out\main\index.js`
(1,110,038 bytes / 33,006 lines, on disk since 2026-10-15 10:01).
The Chinese counterpart is `FILE-WATCH-FREEZE.zh.md`.
This document supersedes three statements in `docs/MODS-INJECTION.md` §12–§13, annotated in place there
(see §5). One of them **withdraws a retraction I wrote earlier this round** — recorded here so nobody
mistakes it for settled.

Verdict in one line: **the 6–8 second freeze on "new chat" is real and is eliminated by the two `CMD_`
flags; this round ruled out one explanation for it — the cost of the subscription and the recursive
snapshot — by running the host's own native module with the host's own arguments against the same real
project roots.** The remaining attribution needs one host start with a debugging port; the protocol is §6.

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

## 5. Three corrections (annotated in place in `MODS-INJECTION.md`)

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
   process's JS thread** being held; the unresponsiveness the user describes lives in the renderer. No
   window on this machine yet combines "new chat + live child trace + mod.log", so the two have never been
   tied together by measurement. The strongest link remains §12.1's timeline (probe 4.9–6.1 s before
   `CHAT-EVENT`). Only the CPU profile in §6 joins them properly.

One defect that would have made the historical log lie is also fixed: an overnight laptop sleep was
recorded as `LOOP_STALL ms=29565002`. A late tick over 60 s is now `LOOP_IDLE` (suspended is not
blocked), pinned red/green in `tests/test_mod_carrier.py`.

## 6. What is still open, and how to close it

Unproven: **which function owns the 6.5–8.6 s**, and **which of the two flags does the work** (they
were set together). Both close with one user-started host (we never restart or drive the user's host):

1. Give the user's own shortcut the debugging port, then let them start the host:
   `powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithShortcut`
2. Record once **without** any `CMD_` flag: `.venv\Scripts\python.exe tools\trace_freeze_cdp.py --seconds 14`,
   creating a chat during the countdown. Then record again with only `CMD_DISABLE_FILE_WATCHER=1`.
   The difference between the two self-time tables is the attribution, and the largest sample gap is
   where those seconds went. Carrying a single flag also completes the bisection.

## 7. Durability and undo

- The flag lives only in the environment **at host start**. The carrier mod cannot set it (it is loaded
  after the host is up) and a `.lnk` `Arguments` field cannot carry environment variables. The only
  persistent form is a user-level variable: `setx CMD_DISABLE_FILE_WATCHER 1`
  (undo: `reg delete "HKCU\Environment" /v CMD_DISABLE_FILE_WATCHER /f`). **We did not run it.**
- Configuration the host wrote into the user's repositories (present in all four roots):
  `git -C <repo> config --local --unset core.fsmonitor` / `--unset core.untrackedcache`;
  to stop it being written: `setx CMD_DISABLE_GIT_FSMONITOR 1`.

## 8. Points for the upstream report (rewritten to match this evidence)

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
