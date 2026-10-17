# Upstream issue (English) — changing project freezes the main process for ~6 s inside `startProjectWatch`

> Paste-ready. Measured on the user's own machine with an in-process CPU profiler and the app's
> own `--desktop-perf` event-loop ring; every number below is a reading, not an estimate.

**Environment**

- App: Command Code **0.1.55** (packaged; `Command Code starting — v0.1.55` in `logs/main.log`)
- Runtime: Electron 43.3.0 / Chromium 150.0.7871.212 as measured on the previous build (0.1.54) of
  the same app on this machine — not re-read for 0.1.55
- OS: Windows 11.0 (build 26300), x64, 16 GB
- Workspace: 4 registered project roots, 524 / 4,773 / 6,932 / 13,209 files; 66 stored threads

**Symptom**

Switching between chats that live in **different projects** makes the whole window unresponsive for
6.0–7.9 seconds. The visible end point is the composer area: the mod-status row under the input box
appears only after the block ends. Switching between chats inside the **same** project never freezes.

**Reproduction**

1. Register at least two projects in the sidebar, open a chat in each.
2. Switch chats from a chat of project A to a chat of project B.
3. The window stops answering for ~6 s. Repeat: it reproduces on every project change, and not once
   within a single project.
4. **No extension needed**: with the only third-party mod in `~/.commandcode/mods` uninstalled, an external probe
   (`SendMessageTimeout(WM_NULL, SMTO_ABORTIFHUNG)` every 50 ms from another process) recorded 25 consecutive
   no-reply samples - about **5.5 s** of an unanswering window - between two project changes.

**Measurements (same process, minutes apart)**

| gesture | our tick (wall) | host ring `max_lag_ms` | main-process CPU | machine busy |
| --- | --- | --- | --- | --- |
| project change | 6471 ms | **5937.9** | 140 ms | 10% |
| project change | 6722 ms | **6029.9** | 375 ms | 29% |
| project change | 7063 ms | **6038.1** | 188 ms | 39% |
| project change | 7918 ms | 6120.0 | 516 ms | 42% |
| project change | 7337 ms | 6075.2 | 422 ms | 46% |
| project change | 6423 ms | 6001.7 | 360 ms | 33% |

- The ring reports **exactly one sample above 200 ms per freeze** ⇒ one whole block, not a stutter.
- Machine load swung 10% → 46% and the duration moved 5938 → 6038 ms ⇒ **not contention**.
- CPU time of the main process inside those windows is 140–516 ms of 6.4–7.9 s ⇒ **not computation**, it is waiting.

**Where it is**

An in-process V8 CPU profile (started from inside the app, no debugging port) attributes the wait to
one and the same chain on all three captures:

```
(anon) 5884 ms <= [ subscribe@wrapper.js:68 < startProjectWatch@index.js:20651 ]
(anon) 5852 ms <= [ subscribe@wrapper.js:68 < startProjectWatch@index.js:20651 ]
(anon) 5748 ms <= [ subscribe@wrapper.js:68 < startProjectWatch@index.js:20651 ]
```

`wrapper.js:68` (0-based) is `@parcel/watcher` 2.6.0's wrapper around `await binding.subscribe(dir, fn, opts)`.
The frame has no url because the time is in native code, which is why CPU never rises.

In `out/main/index.js`:

- `:20652 async function startProjectWatch(webContents, projectPath, displayPath)`
- `:20656 if (desktopFlagOn("DISABLE_FILE_WATCHER")) return { success: true, active: false };`
- `:20662 if (existing && existing.projectPath === projectPath) return { success: true, active: true };`
  — **this fast path is exactly why staying in one project is free and changing project is not**
- `:20706 await watcher.subscribe(projectPath, …, { ignore: IGNORED })`
- `:20766` a second `await watcher.subscribe(path.join(projectPath, ".git"), …)` — one project change costs **two** native subscriptions
- `WATCH_IGNORED_DIRS = [".git","node_modules","dist","out","build",".next",".turbo",".cache","coverage",".DS_Store"]`

**What we ruled out** (all measured outside the app, with the app's own `@parcel/watcher` 2.6.0 and its exact `ignore` list)

| candidate | test | result |
| --- | --- | --- |
| subscriptions piling up (`watches` is keyed by `webContents.id`, so each session holds its own) | subscribe the same root 8 times in one process | 1st = 80 ms, **2nd-8th = 0–1 ms** |
| an event backlog making a later subscribe queue | write 4000 files into a **nested** `node_modules` (8 listeners received 32,024 events), then subscribe another root | **38 ms, then 0 ms** |
| directory size | subscribe `%USERPROFILE%` (~340k files), the app's own install dir, `%APPDATA%\Roaming` | **83 / 66 / 63 ms** |
| the same call inside the app | four profiles, four different roots | **5682-5850 ms** |

And the subscribed root is now named by the app itself, read from inside the frozen process:

| project change | subscribed root (`getAppState().state.projectPath`) | files in it | the `(anon)` native frame |
| --- | --- | --- | --- |
| 1 | `...\GitHub\antigrative-dashboard` | **524** | 5850 ms |
| 2 | `...\GitHub\MoePlayer` | 4,773 | 5772 ms |
| 3 | `...\GitHub\Make-GitHub-Great-Again` | 6,932 | 5687 ms |
| 4 | `...\GitHub\antigrative-dashboard` | **524** | 5682 ms |

**13x the file count, the same 5.7 s.** The wait is a fixed cost per project change, paid on whatever that
project root happens to be - so "the repository is too big" is now ruled out *inside* the app as well as
outside it, and the path being subscribed is an ordinary project root (not a fallback to the home directory
or to the install directory).

So it is neither subscription count, nor backlog, nor size. **The remaining difference lives inside the
app's main process**, which is why we are asking: what is it about Electron's main process (napi setup,
libuv loop, the `unsubscribe` of the previous root still in flight) that turns a 65 ms call into a 5.8 s one?

**Workaround in use, and its cost**

`CMD_DISABLE_FILE_WATCHER=1` (user environment variable) hits `:20656` and the freeze disappears —
confirmed: 6 session mounts in 36 s with zero stall lines, where the same gestures froze three times
before. The measured cost of the flag is smaller than it looks: the two consumers in the live renderer
chunk (`workspace-screen-*.js`) — the file tree / changed-files list and the git branch+status indicator —
are also wired to `onAgentState(state === "idle")` and to the window `focus` event, so what is lost is
**immediacy when another program edits files**, not refreshes. The `.git` subscription and the
`clearRealpathCache()` call inside `emitWatcherEvents` go away with it.

**Requests**

1. Do not `await` the two `subscribe()` calls on the main process thread. Move them to a worker, or
   return to the renderer first and attach the watch when it is ready — the renderer is already waiting
   on this value, which converts any congestion in it directly into "the window ignores clicks".
2. Key watches by `(projectPath)` and share them across `webContents`, or release the previous watch
   before subscribing the next one, so that N sessions do not each hold their own subscription.
3. Make the ignore list glob-shaped (`**/node_modules/**`) instead of bare names: `normalizeOptions`
   resolves `"node_modules"` to `<root>/node_modules` only, so nested `node_modules` and the app's own
   `.commandcode/` are watched (measured: nested directories do deliver events to the callback).
4. Keep the `--desktop-perf` event-loop ring on by default and flush it periodically to `logs/main.log`.
   Today it is only readable through `electronAPI.performanceSnapshot()` from a renderer, and only when
   the switch was set at start — with it we could hand users a way to produce evidence themselves.
5. Secondary, same thread: `runGit@index.js:6014` spawns ~57 `git.exe` per 60 s **while the app is idle**,
   and the profile shows those `spawn` calls taking 90–180 ms of main-thread time. Worth moving off the
   main thread or making the cadence configurable.
6. `enableFastGitStatus` writes `core.fsmonitor` / `core.untrackedcache` **into the user's repositories**
   and is not covered by the file-watcher flag. That is a persistent side effect; it deserves a documented
   default-off or an opt-in.

**How to collect the same evidence**

Set `COMMANDCODE_DESKTOP_PERF=1` (or start with `--desktop-perf`), change project, then call
`window.electronAPI.performanceSnapshot()` from the renderer: `eventLoopLag.samples` is a 20 ms ring of
`{atEpochMs, lagMs}`, and the stall shows up as one sample of ~6000 ms. `events` carries the `[startup]`
marks. A CPU profile of the main process is what named `startProjectWatch`; we took it from inside the
app through `node:inspector` (no debugging port needed).
