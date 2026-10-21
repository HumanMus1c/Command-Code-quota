# Command Code Quota

**English** | [简体中文](README.zh-CN.md)

Command Code Quota is a local-first usage dashboard for **Command Code GOAT**. It reads the
same account and billing endpoints as the Command Code CLI, folds in the host's own
conversation transcripts, and keeps everything on your machine: a loopback web service, a
SQLite database, and an optional readout bar inside the Command Code desktop app.

It shows the rolling 5-hour, weekly, and monthly quota, reset countdowns, credit balances,
billing-period statistics, per-model usage, daily trends, paged request records, local
history by day/model, and per-conversation totals. The service binds `127.0.0.1`, stores
history locally, and encrypts saved credentials with Windows DPAPI.

> An unofficial community project. Not affiliated with Command Code or its operators.

## Screenshots

| Dashboard (light) | Dashboard (dark) |
|:---:|:---:|
| ![Dashboard light](docs/screenshots/dashboard-light.png) | ![Dashboard dark](docs/screenshots/dashboard-dark.png) |

| Local usage history | Per-conversation usage |
|:---:|:---:|
| ![Local usage history](docs/screenshots/history-usage.png) | ![Conversations](docs/screenshots/conversations.png) |

| Model usage by cost | Usage records |
|:---:|:---:|
| ![Model usage by cost](docs/screenshots/models-cost.png) | ![Usage records](docs/screenshots/records.png) |

| Service and plugin card | Readout bar in Command Code |
|:---:|:---:|
| ![Service and plugin card](docs/screenshots/service-panel.png) | ![Readout bar](docs/screenshots/readout-bar.png) |

All screenshots use synthetic data: the dashboard and history images come from `--demo` with
synthetic transcripts, and the readout bar is the real Command Code composer with demo values
substituted for the account fields. No real account, key, or usage history appears in them.
The service card is from a fresh demo instance where the readout mod is not installed, so it
is showing its "attention" state. The dashboard UI is currently Simplified Chinese; the
injected readout follows the host's language (`zh-*` → Chinese, anything else → English, as in
this capture).

## How it reads your account

The dashboard uses the same endpoints as the Command Code CLI:

- `GET /alpha/whoami`
- `GET /alpha/billing/credits`
- `GET /alpha/billing/subscriptions`
- `GET /alpha/usage/summary`

Account-level per-request records and cache buckets come from the `/internal/*` endpoints,
which only answer for a signed-in browser session. Everything else works with an API key
alone. The per-conversation table and local history are computed from transcripts on this
machine and need no credential at all.

## Run

### Packaged exe (recommended)

Build it once, then double-click the result:

```powershell
python tools\build_exe.py
.\CommandCodeQuota.exe
```

`CommandCodeQuota.exe` is a GUI-subsystem, onefile PyInstaller build. Double-clicking it
opens no console. It asks `127.0.0.1:18927` whether a backend is already running; if not, it
starts one through its own `--service` mode (windowless), waits for `/api/state`, then opens
the dashboard in the same process through `pywebview` on the system **WebView2 runtime**.

Onefile means the first launch extracts the bundle to `%TEMP%` before the window appears.
The backend stays up after the window closes, so the next launch only extracts the panel.
On the development machine a warm launch shows the window in about 1.4 s and the page in
about 2.2 s; a cold first launch is a few seconds longer. The source helper measures about
1.7 s / 2.4 s.

The window is only a shell. It has no Python bridge (`js_api`) and no DevTools entry point,
so the page cannot reach anything beyond the loopback service. Closing the panel does
**not** stop the backend; use `服务与插件 → 退出` to stop it, or `重启后端` to replace it.

If the panel refuses to open, the reason is named rather than implied:

| Exit code | Meaning |
|---|---|
| 2 | `pywebview` is missing (run `pip install -r requirements.txt`) or the panel was given an invalid port |
| 3 | No WebView2 runtime on this machine |
| 4 | Nothing is serving the requested port |
| 5 | The exe could not bring the backend up, or the window could not be created |

Details go to `%LOCALAPPDATA%\CommandCodeQuota\panel.log`, `watchdog.log`, or
`service.err.log`.

If a **source backend** is already running on 18927, the exe reuses it instead of starting a
second one, and the service card's backend row says `源码版`. Use the card's `退出` once if
you want the exe to own the backend.

### From source

```powershell
python -m pip install -r requirements.txt
python entry.py --serve --port 18927
```

Then open <http://127.0.0.1:18927>. The backend refuses to share the port with a second
instance.

Useful source-side commands:

```powershell
python entry.py --panel --port 18927           # panel window only, against a running service
.\open-panel.ps1 -BackendOnly                  # start a windowless source backend
.\open-panel.ps1 -Restart                      # replace a stale source instance
.\install.ps1                                  # create .venv, install dependencies, start once
```

### Demo

Preview the UI without an account or API key:

```powershell
python entry.py --serve --demo
```

Demo mode uses synthetic quota data and its own `demo.db` in the data directory. It never
contacts the upstream API. Local transcripts are still read unless you point
`COMMANDCODE_QUOTA_TRANSCRIPTS` at another directory.

### Build the exe

```powershell
python -m pip install -r requirements-build.txt
python tools\build_exe.py
```

The output is `CommandCodeQuota.exe` in the repository root: a PyInstaller onefile build
with `console=False` (GUI subsystem). The script runs the unit tests and JavaScript syntax
check first, verifies the PE subsystem, runs the frozen `--selftest`, and starts the bundled
backend on an isolated port with a temporary data directory to prove the frozen service
answers and quits cleanly. It never touches the service on 18927. Build artifacts stay out
of Git (`build/` and the root exe).

The bundle contains both the panel and the `--service` backend. The system **WebView2
runtime** is the one external requirement.

### Optional browser session

Command Code only exposes per-request usage records and cache buckets to a signed-in
browser. The capture path uses a dedicated Chrome profile and its own Chrome DevTools port
(9333); this is the only debugging port left in the project, and it belongs to Chrome, not
to Command Code:

```powershell
python entry.py --chrome
```

The first run opens that profile at the Command Code sign-in page. Sign in once; Command
Code Quota captures the authenticated session over Chrome DevTools, saves it encrypted, and
starts refreshing account-level detail. If you prefer not to use browser sign-in, the
onboarding screen also accepts a Command Code API key, and the optional browser entry lives
in `设置 → 浏览器会话（可选）`.

## Desktop shortcut

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\make-shortcut.ps1
```

This creates a **Command Code Quota** shortcut on the desktop and registers
`assets/command-code-quota.ico`. It targets `CommandCodeQuota.exe` directly, with no hidden
`powershell.exe` or `cmd.exe` shim, so there is no console flash and the shortcut keeps its
own icon and taskbar identity when pinned. Right-click the shortcut and choose **Pin to
taskbar** (on Windows 11, open *Show more options* first).

The panel is its own process and names its taskbar identity with
`SetCurrentProcessExplicitAppUserModelID` (`CommandCodeQuota.Panel`). The WebView2 profile
sits at `%LOCALAPPDATA%\CommandCodeQuota\webview-profile`, so the chosen theme survives a
restart. Nothing registers at login: the readout follows Command Code, so starting the
service stays a deliberate action.

## Credentials

Command Code Quota reads a **local API key first** and only falls back to an optional
browser session for account-level detail. It checks, in order:

1. `COMMAND_CODE_API_KEY`
2. `COMMANDCODE_API_KEY`
3. The encrypted key saved by Command Code Quota
4. Known values in `%USERPROFILE%\.commandcode\auth.json` or
   `%USERPROFILE%\.commandcode\config.json`
5. The Command Code provider stored by [CC Switch](https://github.com/farion1231/cc-switch)
   in `%USERPROFILE%\.cc-switch\cc-switch.db`

Step 5 only reads providers that actually point at Command Code, so keys belonging to other
vendors in the same database are never used. Run the settings drawer's `自动检测` button to
re-scan.

### API key plus optional browser session

The two credentials do not have equal weight:

- The **API key** drives quota, credits, plan, and summary figures. It does not expire the
  way a browser session does, so the dashboard always has live data.
- The **browser session is optional**. It is required only for account-wide per-request
  records, durations, status, and upstream cache costs. The per-conversation table and local
  history are computed from this machine's transcripts and need no credential.

### Staying signed in

- A Command Code API key from CC Switch is reused when available, which does not expire like
  a browser session.
- A captured browser session is stored in `browser-session.bin`, encrypted with Windows
  DPAPI, and restored at startup without needing Chrome.
- Every `commandcode.ai` cookie is captured instead of a fixed list of names, so a renamed
  sign-in cookie does not break detection.
- Session cookies survive Chrome restarts by enabling `Continue where you left off` in the
  dedicated profile.
- A session rejected with `401`/`403` is cleared and the Command Code sign-in page is
  reopened when the browser path is in use.

## Data and storage

Runtime data defaults to `%LOCALAPPDATA%\CommandCodeQuota`. Set
`COMMANDCODE_QUOTA_DATA` to use a portable data directory.

The SQLite database, saved API key, browser session, and logs live there. The dashboard
stores quota snapshots, usage records, cache buckets, the local usage ledger, and
per-conversation totals. The API key and browser session are encrypted with Windows DPAPI.

### Currency

The settings drawer can show costs in `USD` (default) or `CNY`. Costs are always fetched and
stored in USD, so switching currency only changes display. In CNY mode an editable rate
field controls the conversion (default `1 USD = 7.2 CNY`), which keeps the app working
offline.

Conversion applies to real cost fields only (`cost_total`, `cost_input`, `cost_output`,
`cost_cache`, and average cost). Quota and credit figures such as `monthly_remaining` or
window usage are Command Code credits, not dollars, and are never converted.

### Proxy support

Upstream requests follow the `*_proxy` environment variables and the Windows system proxy.
The opener is rebuilt on every request, so a proxy client such as Clash or mihomo may start,
stop, or change ports while Command Code Quota keeps running; the dashboard picks the change
up without a restart. When a proxy is configured but unreachable, the request is retried once
over a direct connection, and loopback traffic to the DevTools port always bypasses the
proxy.

This matters on machines where DNS resolves upstream hosts to a proxy-only fake IP range
such as `198.18.0.0/15`: direct connections there time out, and a dashboard that cached the
"no proxy" decision at startup would freeze until restarted.

### Upstream limits

Command Code's usage endpoint only exposes the newest bounded window (currently 1 day / 100
entries) and ignores range query parameters. Command Code Quota therefore keeps every record
it has seen in local SQLite, and the 7-day / 30-day / all views are assembled from that local
history. Wider ranges fill in as the app runs.

The same endpoint returns no session identifier, so upstream per-session cost is not
available. The local transcript table does provide per-conversation totals for this machine.

Per-request records and cache buckets come from the `/internal/*` endpoints, which only
answer for a signed-in browser session. When that session is missing, the overview falls
back to the billing-period aggregate that the API key can still read
(`/alpha/usage/summary`) and labels those cards `本计费周期上游汇总`, so period totals are
never mistaken for the selected range.

### Cache metrics

Cache tokens come from `/internal/usage/charts`, which accepts an explicit `from`/`to`
window (roughly one day) and reports `cacheReadInputTokens` / `cacheCreationInputTokens` per
model and time bucket. Command Code Quota stores those buckets locally and computes:

- hit rate = cache read tokens / input tokens
- miss tokens = input tokens - cache read tokens

Aggregate KPIs prefer these upstream buckets because they cover the full upstream window;
the record table is a narrower sample (the newest ~100 entries), and the dashboard labels the
difference. When the bucket table is empty, the hit-rate chip falls back to the transcript
side (`cache_read / (input + cache_read)`), first for today and then for the last 7 days,
with the source and window in the tooltip.

The browser-session capture uses Chrome DevTools port `9333` by default, so it can run
alongside tools that use `9222`. Override it with `COMMANDCODE_QUOTA_CHROME_CDP_PORT`.

## The readout bar in Command Code

Besides the standalone panel, Command Code Quota can mount a compact readout directly above
the Command Code input box (screenshot above; values are demo values). It is not an overlay:
it is a real layout node in the composer's flex column, and it never covers the host's
buttons. It has no charts, uses the host's own CSS variables and two themes (light/dark),
aligns numbers in monospace, and follows the host's language.

The chips are grouped into two pools, and the same-looking name in different pools is
intentional:

- **Conversation pool** (the conversation on screen; changes when you switch chats and is
  kept for good): conversation tokens, conversation cost in USD, request count, hit rate,
  throughput (`tok/s`), and context usage. Conversation tokens take the larger of the host's
  `sessionStats.tokens` and the transcript-side total; both are the same accounting pool and
  never move backwards. When neither source has a value, the chip shows a dash rather than a
  fabricated zero.
- **Account pool** (the whole billing period; does not change when switching chats):
  remaining 5-hour / weekly / monthly quota with reset or period countdowns, credit burn
  rate (`c/m`), and the account-level fallbacks used when the conversation has no data.

Throughput is a window average. The carrier records `model_request_start` →
`model_request_end`, which includes queueing and waiting, and the service normalises by
`Σ duration_ms`. A single long request can therefore lower the whole window's `tok/s`; the
figure is not a peak generation speed. The panel's own local-usage writer records those
request timings via `POST /api/usage/local`; transcripts contain no per-request duration, so
old conversations cannot be backfilled with a speed.

### Installation and updates

Command Code is an Electron app with a page CSP that blocks injected `<script>` tags. The
readout therefore arrives as a **mod the host loads itself**. Install it from the
`服务与插件` card, or from the command line:

```powershell
python entry.py --install-mod      # write the payload into ~/.commandcode/mods/ccq-gauge/
python entry.py --mod-status       # check installation and version drift
python entry.py --uninstall-mod    # remove only our directory
```

The files go to `~/.commandcode/mods/ccq-gauge/` (not the host's install directory, so app
updates cannot wipe them). If a directory with that name was not created by this project
(it has no matching `manifest.json`), it is refused and left untouched. Other mods are never
touched.

`重载` only rewrites the files on disk; it does **not** hot-swap a bar already mounted in the
current conversation. The host reads the mod once per conversation, so a reload or install
takes effect in the next new conversation, or after a host restart. The service card reports
"service pushes vX / source on disk vY / installed vZ" separately, and the fix for each is
restart backend, reload plugin, or start a new conversation respectively.

### Layout editor

The gear at the end of the row enters edit mode. In edit mode the bar never clips; each chip
gets a dashed outline and a `×`, and the row end shows three buttons:

- **添加** — restore any hidden metric from a dropdown;
- **取消** — discard the draft (the `order`/`hidden` snapshot taken on entry);
- **保存** — write `localStorage` key `command-code-quota-layout-v2` and exit.

Drag a chip left/right to reorder. The status dot is also a board member: it can be dragged
and used as a drop target, but it is not a metric, so it has no `×`, never appears in the
"add" list, and cannot be hidden. Older saved layouts without a `status` entry append it at
the end, which is where it was already drawn, so an upgrade does not reorder the user's
layout. A layout saved before a new metric existed appends that metric at the end rather
than dropping it.

Width only affects **presentation**, never *which* metrics are shown: single line →
wrapped (up to three lines) → drop countdowns and progress bars, keep numbers → give up even
the high-budget layout (`tall`). The whole bar is hidden (`visibility:hidden` plus `inert`)
only when it would overlap the input or is too narrow for one chip.

### Preview page

To check placement, colours, and degradation without restarting the host, open the built-in
preview. It reproduces Command Code's composer DOM and theme variables and runs the same
`app/web/widget.js`:

```powershell
python entry.py --serve --port 18927 --demo
# then open http://127.0.0.1:18927/widget-preview.html
# ?late=1 reproduces the real mount order (script before composer)
# ?pace=1 advances the simulated output counter so the tok/s shape can be seen
```

The preview uses a synthetic host bridge and the real `/api/live` derived metrics. It is a
visual harness, not the injection path.

## Per-conversation usage

The panel's `对话用量` table has one row per conversation: project, dominant model, requests,
input/output tokens, cost, duration, and last activity. It does not come from the billing
API. The service recomputes it from the host's own append-only transcripts under
`~/.commandcode/projects/<project>/<sessionId>.jsonl`.

- **No login required.** The transcripts are already on disk. The table lives outside the
  account-gated dashboard for exactly this reason.
- **It is not cleared automatically.** Results go to an independent `conversation_usage`
  table; `prune()` only removes quota snapshots.
- **Rescans are idempotent.** A file is recomputed and its rows replaced, so scanning again
  does not double-count.
- **Duration is a lower bound.** Transcripts only carry the time each record was written;
  the gap between records includes tool execution (median around 20 s), so this column is
  called `耗时` and never used for `tok/s`.
- **Incremental.** Only files whose size or mtime changed are re-read. A full rescan of 116
  conversations takes about a second; steady state is about 10 ms. At most 400 files are
  re-read per pass, with never-scanned files first.
- Point `COMMANDCODE_QUOTA_TRANSCRIPTS` elsewhere to use a different tree.
- The `重新计算` button calls `POST /api/conversations/scan`; the service also scans
  incrementally every 45 seconds.

## Local usage history

The same transcripts are also folded **per call** into the `usage_ledger`, which answers
"how much did a day or a model cost". The `历史用量` block sits above the conversation table
and is also available without a login.

- **Source:** `~/.commandcode/projects/**/*.jsonl` assistant records; the API returns
  `source: "local-transcripts"`. Only numbers, model names, and session UUIDs are stored,
  never message content.
- **Separate from billing:** the dashboard KPIs and trend come from billing endpoints and
  their aggregate buckets; this block reads the local ledger only. The two are not merged,
  even when the numbers differ.
- Ranges 7 / 30 / 90 days and all; the chart is stacked daily TOKEN by model, and legend
  entries can be toggled.
- **Absence is not drawn as zero.** Records without a timestamp go into an `unknown` total
  above the chart, not into a day. Empty states distinguish "no readable transcripts yet",
  "no records in range", and "history is still backfilling".
- **Upgrades backfill automatically.** `transcript_scan.ledger_at` is a separate checkpoint,
  so transcripts from an older database are re-read once, up to 400 files per pass, with
  progress shown in the block.
- The page refreshes quietly every 45 seconds, in step with the service's incremental scan;
  `重新计算` refreshes both the conversation table and this block.

## Daily use and the service card

Double-click `CommandCodeQuota.exe`. It reuses a running backend or starts one, then opens
the panel. There is no cmd window, no PowerShell window, and no second Python process. The
backend stays in the background after the window closes, so the next launch only rebuilds
the panel.

The panel starts with a permanent `服务与插件` card, visible even when no account is
connected. It refreshes `/api/backend` every 15 seconds (60 seconds when the page is hidden)
and reports six checks separately instead of a single "offline":

| Check | What it reads | What to do when it fails |
| --- | --- | --- |
| Backend service | PID, port, mode, source/frozen, uptime | Double-click `CommandCodeQuota.exe` again |
| Account connection | API key or browser session configured | `连接账户` in settings |
| Quota sync | Snapshot age, refresh interval, last error | Read the error or `watchdog.log` |
| Version | Service version vs source on disk | Restart the backend when the service is old |
| Readout mod | `~/.commandcode/mods/ccq-gauge/` installed and matching source | Install / reload plugin |
| Host carrier | `mod.lock` PID, heartbeat, pushes, version | New conversation / restart host / restart backend |

The card also has four actions:

- **安装 / 重载插件** — rewrite `app/web/widget.js` and `mod/index.ts` into
  `~/.commandcode/mods/ccq-gauge/`. A foreign directory is refused. A reload only rewrites
  disk files; the new version takes effect in a new conversation.
- **卸载插件** — remove only our directory. A bar already mounted in the host disappears
  after the host restarts or a new conversation starts. `uninstall.ps1` keeps the same
  removal path.
- **重启后端** — available only on Windows, in live mode, on `127.0.0.1:18927`. It delegates
  to a restart helper, waits for the old PID to exit, and starts a new windowless instance;
  the page waits up to 45 seconds and reloads. Demo instances and non-standard ports show
  the reason instead.
- **退出** — stop the backend. Closing the panel window does not.

The backend runs without a terminal; stdout/stderr go to `service.*.log` in the data
directory, and diagnostics land in `watchdog.log`. The panel has no debugging port and no
Python bridge. For host bridge inspection after a host update, start the host yourself with
`--remote-debugging-port` and run `tools\probe_host_bridge.py`; the readout's own mount path
does not need it.

`python entry.py --status` reports what is left: host processes, who is serving the port, and
how long the carrier has been silent.

## Tests

```powershell
python -m unittest discover -s tests -v
```

The suite covers API normalisation, storage, credentials, proxy handling, the panel, the
launcher, service health, transcripts/history, the readout widget, and the mod carrier. The
exe build script runs it before packaging.

## Project layout

| Path | Purpose |
| --- | --- |
| `entry.py` | Source entry: serve, panel, Chrome capture, status, mod install/uninstall |
| `exe_entry.py` | PyInstaller entry point; the packaged modes live in `app/exelaunch.py` |
| `app/` | Backend, SQLite store, panel shell, launcher, mod installer, transcripts, health, watchdog |
| `app/web/` | Dashboard (`index.html`, `app.js`, `styles.css`) and readout (`widget.js`) |
| `mod/index.ts` | Host-side mod payload that mounts the readout |
| `tools/` | Build, shortcuts, host probes, diagnostics, and widget tests |
| `tests/` | `unittest` suite |
| `docs/` | Design notes, investigation records, and screenshots |
| `assets/` | Application icon |

## Documentation

Start at [docs/README.md](docs/README.md). The main design record is
[docs/DESIGN.md](docs/DESIGN.md); the injection history is in
[docs/MODS-INJECTION.md](docs/MODS-INJECTION.md).

## Acknowledgements

Command Code Quota is derived from **[GOAT Gauge](https://github.com/langjinusi985360/goat-gauge)**
by **langjinusi985360**. The upstream project established the local-first dashboard, the quota
model, and the local storage approach on which this repository builds. Many thanks to the
upstream author and contributors.

It also interoperates with [CC Switch](https://github.com/farion1231/cc-switch) for credential
discovery.

## License

MIT. See [LICENSE](LICENSE). The upstream copyright notice is retained.

Command Code and GOAT are names or trademarks of their respective owners. This project is an
independent, unofficial tool and is not affiliated with or endorsed by Command Code.
