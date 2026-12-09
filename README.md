<div align="center">

# Command Code Quota

**Local-first usage dashboard for Command Code GOAT**

Quota, credits, costs, and history stay on your machine — and the composer readout is delivered as a Command Code MOD.

[English](README.md) | [简体中文](README.zh-CN.md)

[![License: MIT](https://img.shields.io/badge/License-MIT-8B5CF6?style=flat&logo=opensourceinitiative&logoColor=white)](LICENSE)
[![GUI: Windows](https://img.shields.io/badge/GUI-Windows-0078D4?style=flat&logo=windows&logoColor=white)](#-quick-start)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Local-only](https://img.shields.io/badge/Local--only-127.0.0.1-10B981?style=flat)](#-security-and-privacy)
[![Based on upstream](https://img.shields.io/badge/upstream-langjinusi985360%2Fgoat--gauge-F59E0B?style=flat&logo=github&logoColor=white)](https://github.com/langjinusi985360/goat-gauge)

</div>

## 🧩 The readout bar in Command Code (MOD)

<p align="center">
  <a href="docs/screenshots/readout-bar.png"><img src="docs/screenshots/readout-bar.png" alt="Readout bar above the Command Code composer" width="100%"></a>
</p>

<p align="center">
  <sub>The real Command Code composer (dark theme) with demo values; <code>Ctx</code> is a dash because a new conversation has no session stats yet.</sub>
</p>

Command Code exposes an **official mod (plugin) extension surface that is still immature**. This project uses it directly: `ccq-gauge` is installed under `~/.commandcode/mods/ccq-gauge/`, loaded by the host's engine, and drawn as a **native surface** through `cmd.ui.widget`, `cmd.ui.pane`, and `cmd.ui.setStatus`. Nothing is injected into a page.

- **No host patch and no debug port.** The mod never touches the Command Code install directory and does not require `--remote-debugging-port`.
- **Install / reload from the panel.** The `服务与插件` card writes `index.ts`, `package.json`, and `manifest.json`, or run `python entry.py --install-mod`. The host reads the mod once per conversation and does not hot-swap conversations that are already open: quit and restart Command Code. A conversation started after the install also loads the new file; one opened before it keeps the old code until the restart. The host loads a mod when a conversation's engine session starts (on a turn), so a restored conversation that is only displayed shows no bar until its next message. The companion HUD below covers exactly that case.
- **Built around an experimental API.** The host's mod surface is not stable yet; when it changes, versions can drift. The service card reports "service pushes vX / source vY / installed vZ" and names the fix. The panel and local history keep working without the mod.

<p align="center">
  <a href="docs/screenshots/dashboard-light.png"><img src="docs/screenshots/dashboard-hero.png" alt="Command Code Quota console (light)" width="100%"></a>
</p>

<p align="center">
  <sub>The console (light): quota rings, KPIs, model usage, daily trend, and usage records. Click for full size; the screenshot uses <code>--demo</code> data.</sub>
</p>

> This project is derived from [langjinusi985360/goat-gauge](https://github.com/langjinusi985360/goat-gauge).
>
> The upstream project provided the local-first dashboard, quota model, SQLite storage, and base interface. This repository adds the **WebView2 desktop panel**, a **single-file GUI exe**, the **Command Code readout-bar mod**, an **always-on-top companion HUD**, **local transcript history and per-conversation usage**, and the **service and plugin card**.
>
> This is an unofficial community tool, not affiliated with or endorsed by Command Code or its operators.

---

## 🎯 Project positioning

| Capability | Upstream GOAT Gauge | Command Code Quota |
|---|---|---|
| Local-first quota / cost dashboard | ✅ | ✅ Extended |
| 5-hour / weekly / monthly windows and resets | ✅ | ✅ |
| SQLite history and billing API | ✅ | ✅ |
| Standalone WebView2 desktop panel | — | ✅ |
| Single-file GUI exe | — | ✅ |
| Readout bar in Command Code (mod) | — | ✅ No host debug port needed |
| Always-on-top companion HUD | — | ✅ Visible before the first message |
| Local transcript history / per-conversation usage | — | ✅ No login needed |
| Service, plugin, and native-surface card | — | ✅ |
| CC Switch credential discovery | — | ✅ |

The console does not add any private server API:

- **Read-only** against the account and billing endpoints used by the Command Code CLI; per-request detail comes from an optional browser session.
- **Local history** is recomputed from the host's own transcripts. It changes no protocol and uploads nothing.

Endpoints read:

- `GET /alpha/whoami`
- `GET /alpha/billing/credits`
- `GET /alpha/billing/subscriptions`
- `GET /alpha/usage/summary`
- `/internal/*` only when the optional browser session exists, for per-request records and cache buckets

---

## ✨ Features

### 🖥️ A single-file desktop console

- The product is `CommandCodeQuota.exe` in the repository root: a PyInstaller **onefile GUI-subsystem** build with no console flash.
- Built on **pywebview + the system WebView2 runtime**; no frontend build step and no Node runtime dependency.
- The backend runs windowless in `--service` mode, stays alive after the window closes, and the next launch only extracts the panel.
- Only one panel exists at a time: a named mutex brings the existing window forward. The taskbar and title bar use their own icon and `CommandCodeQuota.Panel` identity.
- A warm launch measured about 1.4 s to the window and 2.2 s to a usable page; a cold launch pays one extra onefile extraction.
- The panel has no Python bridge (`js_api`) and no DevTools entry point; the page can only reach `127.0.0.1:18927`.
- The console follows the Windows app theme by default. A stored `system / light / dark` choice is resolved **before `create_window`**, so WebView2's pre-paint background and the page's first frame already match the chosen theme.

### 📊 Quota, cost, and cache at a glance

- Three quota cards: 5-hour / weekly / monthly, with remaining percent, used / cap, and a reset or period countdown.
- Six KPIs: total cost, requests, total tokens, cache hit rate, cache read/write, and monthly balance.
- The model donut switches between **TOKEN / cost / requests**; the daily trend switches between cost / requests / TOKEN.
- The usage table pages through time, model, input/output, cache cost, total cost, and duration; it is a sample of the newest upstream records.
- Cache accounting: hit rate = cache-read tokens / input tokens; miss = input - cache-read. When the bucket table is empty, the number falls back to transcript records, and the tooltip names the source and window.

### 🧩 A readout bar above the composer

- Three rows above the composer, rendered by the host itself: 5-hour / weekly / monthly meters with reset times, throughput, cache rate, context usage, and the current conversation's cost, tokens, and requests.
- The last row ends with the plugin's own service state (`svc ok / wait / down`), so a stopped backend is visible in the same place as the numbers.
- **Native surface, not an overlay.** The host lays the rows out above the editor; the mod supplies text and does not move or cover the composer's buttons.
- **`/ccq` opens a details pane** with the full quota table, conversation figures, rates, and service freshness.
- The rows use ASCII labels and are clipped to the available width; on desktop the widget reports a stable 80-column layout. Missing values are `—`, never `0`.
- One poller per engine process feeds every chat in that process; two chats do not double the loopback traffic.

### 📌 An always-on-top companion HUD

- The host loads a mod when a conversation's engine session starts; a restored conversation that is only displayed does not load it until its next turn. The companion window makes the readout visible before that first message.
- A fixed 470×138 always-on-top tool window: 5-hour / weekly / monthly meters with reset times, `tok/s`, cache rate, context usage, the current conversation's cost, and the service state. It takes no taskbar slot; drag it anywhere and the position is remembered in `hud-position.json`.
- It polls the service's own `/api/payload` and `/api/theme` on loopback every 2.5 seconds. It does not copy the quota math and does not touch Command Code. Missing values are `—`, never `0`.
- `ctx` and `本对话` come from the native mod's focus heartbeat (`POST /api/focus`): only the mod can see which chat the host has focused. Keep the mod installed. When no heartbeat has arrived for five minutes the service stops publishing focus and the HUD returns to `—`.
- It starts automatically when the panel or exe opens while the service answers. `python entry.py --hud --port 18927` opens it alone, and `COMMANDCODE_QUOTA_HUD=0` disables the automatic start.

### 🗂️ Local history and per-conversation usage

- Reads `~/.commandcode/projects/**/*.jsonl` and recomputes each conversation's requests, input/output tokens, cost, and duration.
- **No login required**: the transcripts are already on disk, so history works offline and without a browser session.
- Independent `conversation_usage` and `usage_ledger` tables; `prune()` only clears quota snapshots, so history is never wiped automatically.
- History covers 7 / 30 / 90 days and all time; daily TOKEN is stacked by model, and legend entries can be toggled.
- Incremental scanning: only files whose size or mtime changed are re-read; every 45 seconds, at most 400 files per pass.
- Duration is a lower bound: the gap between transcript records includes tool execution, so it is never used for `tok/s`.

### ⚙️ Built-in service diagnostics

- A permanent `服务与插件` card at the top, visible even with no account connected.
- Six checks reported separately: backend service, account connection, quota sync, version, native plugin, and its registered surface.
- Four actions: **install / reload plugin**, **uninstall plugin**, **restart backend**, and **quit**.
- When versions drift, the card names "service pushes vX / source on disk vY / installed vZ"; the fixes are restart backend, reload plugin, and restart Command Code respectively.

### 🔭 OpenCode monitoring

- A second local card reads OpenCode's own CLI: process/port discovery, `~/.config/opencode/service.json` Basic auth, `/api/info`, and the whole-machine ledger.
- Cumulative metrics: sessions, prompts, steps, cost, active days/streak, input/output/reasoning tokens, cache read/write, cache hit rate, tool success/failure, and the last 14 days of step activity.
- Live monitoring subscribes to OpenCode's `/api/event` stream: the current (or last) turn's `tok/s`, time to first token, steps, generated tokens, request time, and turn cost, plus the recent sessions list.
- Read-only by design: no config writes, no host patches, no credentials or transcripts leave the machine. Without `opencode-cli` running the card says so and keeps polling quietly.
- The same metric definitions as the opencode-readout band: `tok/s` divides by per-step request spans, not wall clock, and cache hit rate divides cache reads by all five token buckets.

### 🔐 Credentials and privacy

- Uses a local API key first and falls back to an optional browser session only for account-level per-request detail.
- Checks environment variables, the locally encrypted credential, `~/.commandcode` config, and the CC Switch database in order.
- API key and browser session are encrypted with Windows DPAPI; the frontend only returns masked content.
- Registers nothing at login; the readout follows Command Code's lifecycle.

### 🛡️ Stability and data rules

- **Absence is not zero**: a missing value shows a dash rather than a fabricated reading.
- The local service binds `127.0.0.1` only; a second instance cannot take the same port.
- The proxy opener is rebuilt per request; an unreachable proxy is retried once over a direct connection, and loopback traffic always bypasses it.
- The upstream returns only the newest 100 records; 30-day / all-time views come from local history. Upstream aggregates and local samples are labelled separately and never added together.
- The upstream returns no session identifier, so per-session cost is never guessed; per-conversation figures come only from this machine's transcripts.

---

## 📦 Upstream capabilities (still provided)

| | Capability |
|:---:|---|
| ✅ | **Local-first dashboard** — quota, credits, cost, and history stay on this machine |
| ✅ | **Quota windows** — 5-hour / weekly / monthly limits, reset countdowns, monthly balance |
| ✅ | **Billing endpoints** — the account and usage endpoints used by the Command Code CLI |
| ✅ | **Local history** — SQLite snapshots, usage records, and cache buckets |
| ✅ | **Base interface** — quota rings, KPIs, model donut, daily trend, and usage records |
| ✅ | **MIT license** — free to fork, modify, and distribute |

This repository keeps the upstream data model and license; the additions are listed above. Upstream code can still be merged.

---

## 🚀 Quick start

### Prerequisites

- **Command Code desktop** for the readout bar and transcript history; demo mode does not require it.
- **Windows 10 / 11** for the desktop panel and packaged service.
- **WebView2 Runtime**: usually present on Windows 11; on Windows 10, install the Microsoft Edge WebView2 Evergreen Runtime if missing.
- **Python 3.10+** only for running from source or building the exe; not needed to run the packaged build.
- Optional: **Chrome** for browser-session capture; optional: **CC Switch** for local credential discovery.

### Option A: run the packaged build (recommended)

Build it once, then double-click:

```powershell
python tools\build_exe.py
.\CommandCodeQuota.exe
```

On double-click:

1. It asks `GET /api/state` whether a backend is already serving `127.0.0.1:18927`.
2. If not, it starts one through the same exe's `--service` mode and waits for the port to answer.
3. It opens the panel in the same process with pywebview and loads `http://127.0.0.1:18927/`.

If a **source backend** is already running on 18927, the exe reuses it and the card's backend row says `源码版`. Closing the panel does **not** stop the backend; use the card's `退出` to stop it.

When the window refuses to open, the reason is named:

| Exit code | Meaning |
|---|---|
| 2 | `pywebview` is missing, or the panel received an invalid port |
| 3 | No WebView2 runtime on this machine |
| 4 | Nothing is serving the requested port |
| 5 | The exe could not start the backend, or the window could not be created |

Details go to `%LOCALAPPDATA%\CommandCodeQuota\panel.log`, `watchdog.log`, or `service.err.log`.

### Option B: run from source

```powershell
git clone https://github.com/HumanMus1c/Command-Code-quota.git
cd Command-Code-quota
python -m pip install -r requirements.txt
python entry.py --serve --port 18927
```

Then open <http://127.0.0.1:18927>. Useful source-side commands:

```powershell
python entry.py --panel --port 18927           # panel window only, against a running service
python entry.py --hud --port 18927             # always-on-top readout only
.\open-panel.ps1 -BackendOnly                  # start a windowless source backend
.\open-panel.ps1 -Restart                      # replace a stale source instance
.\install.ps1                                  # create .venv, install dependencies, start once
```

### Build the exe

```powershell
python -m pip install -r requirements-build.txt
python tools\build_exe.py
```

The build script runs the unit tests and JavaScript syntax check, verifies the PE subsystem, runs the frozen `--selftest`, and starts the bundled backend on an isolated port with a temporary data directory. Build artifacts stay out of Git.

### First run

1. Double-click `CommandCodeQuota.exe` (or start it from source).
2. Wait for the `服务与插件` card to show the backend and quota-sync state.
3. Click `连接账户`, let it detect a local credential, or enter a Command Code API key.
4. For account-wide per-request detail, enable `设置 → 浏览器会话（可选）`, or run `python entry.py --chrome`.
5. Click `安装 / 重载插件`, then quit and restart Command Code. A new conversation shows the three-row readout when it opens or sends its first message; a restored conversation shows it after its next turn. The companion HUD covers the gap before that turn.
6. Closing the panel does not affect the backend; use the card's `退出` to stop the service.

### Optional: desktop shortcut

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\make-shortcut.ps1
```

This creates a **Command Code Quota** shortcut on the desktop and registers `assets/command-code-quota.ico`. It targets `CommandCodeQuota.exe` directly, with no hidden PowerShell or cmd shim, and keeps its own icon and `CommandCodeQuota.Panel` identity when pinned. The chosen theme (`system / light / dark`) is stored in `quota.db` settings and resolved before the panel window is created, so the window's first frame does not flash the wrong background. Nothing registers at login.

### Demo mode

Preview the UI without an account or API key:

```powershell
python entry.py --serve --demo
```

Demo mode uses synthetic quota data and its own `demo.db` in the data directory, and never contacts the upstream API.

### Optional browser session

Command Code only exposes per-request records and cache buckets to a signed-in browser. Capture uses a dedicated Chrome profile and Chrome's own DevTools port (9333 by default):

```powershell
python entry.py --chrome
```

The first run opens the Command Code sign-in page; sign in once and the session is saved encrypted. This session is **optional**: quota, local history, and per-conversation usage do not depend on it.

---

## 🖥️ Console page guide

| Area | What it shows |
|---|---|
| **Service and plugin** | PID, port, mode, source/frozen, uptime, six health checks, install / reload / uninstall, restart, and quit |
| **OpenCode monitoring** | CLI version/port/PID, event-stream state, ledger age, cumulative KPIs, live turn speed, 14-day activity, and recent sessions |
| **Quota overview** | 5-hour / weekly / monthly: remaining percent, used / cap, reset or period countdown |
| **Usage overview** | Total cost, requests, total tokens, cache hit rate, cache read/write, monthly balance |
| **Model usage** | Donut and per-model detail by TOKEN / cost / requests |
| **Daily trend** | Cost / requests / TOKEN chart |
| **Usage records** | Newest upstream sample: time, model, input/output, cache cost, cost, duration; model filter and paging |
| **Local history** | Local ledger: daily TOKEN stacked by model; 7 / 30 / 90 days and all time |
| **Conversations** | Project, dominant model, requests, input/output, cost, duration, and last activity |

### Service and plugin card

The card reads `/api/backend` every 15 seconds (60 seconds when the page is hidden) and reports six checks separately:

| Check | What it reads | What to do when it fails |
|---|---|---|
| Backend service | PID, port, mode, source/frozen, uptime | Double-click `CommandCodeQuota.exe` again |
| Account connection | API key or browser session configured | Click `连接账户` |
| Quota sync | Snapshot age, refresh interval, last error | Read the error or `watchdog.log` |
| Version | Service version vs source on disk | Restart the backend when the service is old |
| Native plugin | `~/.commandcode/mods/ccq-gauge/` installed and matching source | Install / reload plugin |
| Native surface | `mod.lock` PID, heartbeat, surface registration, version | Restart Command Code / restart backend |

Card actions:

- **Install / reload plugin**: writes `index.ts`, `package.json`, and `manifest.json` into `~/.commandcode/mods/ccq-gauge/`; an old `payload.js` from the injection leg is removed. A directory not created by this project is refused and left untouched; other mods are never touched.
- **Uninstall plugin**: removes only our directory. A bar already mounted in the host disappears after a host restart or a new conversation.
- **Restart backend**: available only on Windows, in live mode, on `127.0.0.1:18927`; the page waits up to 45 seconds and reloads automatically.
- **Quit**: stops the backend. Closing the panel window does not.

### More screenshots

| Dark console | Local usage history |
|:---:|:---:|
| ![Dark console](docs/screenshots/dashboard-dark.png) | ![Local usage history](docs/screenshots/history-usage.png) |

| Per-conversation usage | Model usage by cost |
|:---:|:---:|
| ![Conversations](docs/screenshots/conversations.png) | ![Model usage by cost](docs/screenshots/models-cost.png) |

| Usage records | Service and plugin card |
|:---:|:---:|
| ![Usage records](docs/screenshots/records.png) | ![Service and plugin card](docs/screenshots/service-panel.png) |

> All screenshots use synthetic data: the console and history images come from `--demo` and synthetic transcripts; the readout bar is the real Command Code composer with account fields replaced by demo values. The service card is from a fresh demo instance without the readout mod, so it shows its "attention" state.

---

## 🧩 Readout bar details: pools and controls

MOD delivery and the screenshot are at the top; this section covers the two pools, installation details, the native rows, and the browser preview.

### Two pools

| Pool | Metrics | Meaning |
|---|---|---|
| **Conversation** | Conversation tokens, conversation cost, requests, hit rate, throughput, context usage | Only the conversation on screen; changes when switching chats and is kept for good |
| **Account** | 5-hour / weekly / monthly quota, credit burn rate (`c/m`) | The whole account for the current period; unchanged when switching chats, and the tooltip says so |

- Conversation tokens take the larger of the host's `sessionStats.tokens` and the transcript-side total. Neither source moves backwards; a dash is shown when neither has a value.
- Throughput is a window average: the native mod records `model_request_start` → `model_request_end` wall time (including queueing and waiting), and the service normalises by `Σ duration_ms`. It is not a peak generation speed.
- Transcripts have no per-request duration, so old conversations cannot be backfilled with a speed; the local writer records timings for later requests.

### Installation and updates

```powershell
python entry.py --install-mod      # write into ~/.commandcode/mods/ccq-gauge/
python entry.py --mod-status       # check installation and version drift
python entry.py --uninstall-mod    # remove only our directory
```

The files live in `~/.commandcode/mods/ccq-gauge/`, not in the host's install directory, so app updates cannot wipe them. **Reload** only rewrites files on disk; it does **not** hot-swap a conversation that already has the old mod loaded. The host reads the mod once per conversation, so quit and restart Command Code. Conversations started after the reload load the new file; ones already open keep the old code until the restart. The host loads a mod when a conversation's engine session starts, not when a restored thread is merely displayed, so an old conversation shows the rows after its next turn. The always-on-top companion HUD is what makes the same numbers visible before that message.

### Native rows and the details pane

The widget is three rows. The first row carries the 5-hour, weekly, and monthly meters with their reset countdowns; the second has `tok/s`, cache hit rate, and context usage; the third has the current conversation's cost, token count, request count, and the service state. The pane opened by `/ccq` repeats the numbers with labels and adds the quota table, burn rate, and freshness.

The mod draws through the host's own element tree, so there is no page DOM to inspect and no gear or drag-to-reorder editor on the native surface. The legacy layout editor below belongs to the **browser preview** only.

### Preview layout editor

In the preview, the gear at the end of the row enters edit mode. In edit mode the bar never clips; each chip gets a dashed outline and a `×`, and the row end shows three buttons:

- **Add**: restore a hidden metric from the dropdown;
- **Cancel**: discard the draft;
- **Save**: write `command-code-quota-layout-v2` to `localStorage` and exit.

Drag chips left/right to reorder; the status dot can also be dragged but cannot be hidden. Older layouts without a `status` entry append it at the end, so an upgrade does not disturb a saved order. Width only affects presentation, never which metrics are shown: one line → wrapped → drop countdowns and bars → drop the high-budget layout; the whole bar is hidden only when it would overlap the input or cannot fit one chip.

### Preview page

```powershell
python entry.py --serve --port 18927 --demo
# then open http://127.0.0.1:18927/widget-preview.html
# ?late=1 reproduces the real mount order; ?pace=1 advances the simulated output counter
```

The preview reproduces Command Code's composer DOM and theme variables and runs `app/web/widget.js`. It is a visual harness for the legacy row; the host draws `mod/index.ts` through `cmd.ui`, and the preview is never installed for the host.

---

## 🔐 Security and privacy

- Only reads **your own** local Command Code credentials and transcripts; the repository contains, embeds, and transmits no keys.
- API key and browser session are encrypted with Windows DPAPI; the frontend only receives masked content, and the key is never returned to the browser.
- The panel has no Python bridge (`js_api`) and no debug port; a second instance cannot take the same port.
- The local service binds only `127.0.0.1:18927`; upstream requests go only to Command Code's official endpoints.
- Local history stores numbers, model names, and session UUIDs only — never message content, and never the absolute paths from transcripts.
- Browser capture uses a dedicated Chrome profile; port 9333 belongs to Chrome.
- Nothing registers at login; the readout follows Command Code's lifecycle.

### Credential lookup order

1. `COMMAND_CODE_API_KEY`
2. `COMMANDCODE_API_KEY`
3. The encrypted key saved by Command Code Quota
4. Known values in `%USERPROFILE%\.commandcode\auth.json` or `config.json`
5. [CC Switch](https://github.com/farion1231/cc-switch) `cc-switch.db` (only providers that point at Command Code)

The settings drawer's `自动检测` re-scans. The browser session is optional and only needed for account-level per-request detail.

### Staying signed in

- A Command Code API key from CC Switch is reused and does not expire like a browser session.
- The browser session is stored in `browser-session.bin`, encrypted with DPAPI, and restored at startup without Chrome.
- Every `commandcode.ai` cookie is captured, so a renamed sign-in cookie does not break detection.
- `Continue where you left off` in the dedicated Chrome profile keeps session cookies across restarts.
- A `401` / `403` clears the rejected session and reopens the sign-in page.

---

## 🔧 Configuration and data

### Data directory

Defaults to `%LOCALAPPDATA%\CommandCodeQuota`; set `COMMANDCODE_QUOTA_DATA` for a portable directory.

```text
%LOCALAPPDATA%\CommandCodeQuota\
├── quota.db                 snapshots, usage records, cache buckets, ledger, conversations
├── credential.bin           encrypted API key (optional)
├── browser-session.bin      encrypted browser session (optional)
├── mod.lock / mod.log       native plugin heartbeat and log
├── watchdog.log             startup, refresh, and restart log
├── service.out.log          backend stdout
├── service.err.log          backend stderr
├── panel.log                panel window log
├── restart.log              restart helper log
├── webview-profile\         panel WebView2 profile (column choices, page state)
└── chrome-profile\          browser-capture profile (optional)
```

### Environment variables

<details>
<summary><b>Data, credentials, and readout</b></summary>

| Variable | Purpose |
|---|---|
| `COMMANDCODE_QUOTA_DATA` | Override the data directory |
| `COMMAND_CODE_API_KEY` / `COMMANDCODE_API_KEY` | Provide an API key directly |
| `COMMANDCODE_QUOTA_TRANSCRIPTS` | Point at another transcript tree (testing / diagnosis) |
| `COMMANDCODE_QUOTA_CHROME_CDP_PORT` | Override Chrome DevTools port (default 9333) |
| `COMMANDCODE_QUOTA_CHROME_PROFILE` / `COMMANDCODE_QUOTA_CHROME_EXE` | Set the browser-capture profile / Chrome executable |
| `COMMANDCODE_QUOTA_PANEL_PROFILE` | Override the panel WebView2 profile |
| `COMMANDCODE_QUOTA_PANEL_DEBUG` | Set to `1` for the read-only panel DOM probe |
| `COMMANDCODE_QUOTA_PANEL_QUIET` | Reduce panel startup notices |
| `*_proxy` | Standard proxy variables; loopback traffic always bypasses them |

</details>

### Currency

The settings drawer switches between `USD` (default) and `CNY`. Costs are always fetched and stored in USD; switching only changes display. CNY uses an editable rate (default `1 USD = 7.2 CNY`) and works offline. Quota and credits are not dollars and are never converted.

### Proxy

Upstream requests follow `*_proxy` and the Windows system proxy. The opener is rebuilt per request, so Clash / mihomo can start, stop, or change ports without a restart; an unreachable proxy is retried once directly, and loopback traffic always bypasses it.

### Upstream limits

The usage endpoint exposes only the newest bounded window (currently 1 day / 100 entries) and ignores range parameters. Command Code Quota stores every record it sees in local SQLite, and the 7-day / 30-day / all views are assembled from that history; wider ranges fill in as the app runs.

The same endpoint returns no session identifier, so upstream per-session cost is unavailable; the local transcript table provides per-conversation totals for this machine.

### Cache metrics

Cache tokens come from `/internal/usage/charts` (roughly a one-day window) and report `cacheReadInputTokens` / `cacheCreationInputTokens` per model and bucket. The dashboard computes:

- hit rate = cache-read tokens / input tokens
- miss = input tokens - cache-read tokens

Aggregate KPIs prefer upstream buckets; the record table is a sample of the newest ~100 entries. When the bucket table is empty, the transcript side `cache_read / (input + cache_read)` is used, first for today and then for the last 7 days, with the source and window named in the tooltip.

---

## 🗂️ Project structure

```text
Command-Code-quota/
├── entry.py                       # source entry: serve / panel / chrome / mod commands
├── exe_entry.py                   # PyInstaller entry; modes live in app/exelaunch.py
├── app/
│   ├── server.py                  # local HTTP service and polling
│   ├── store.py                   # SQLite store
│   ├── commandcode_api.py         # upstream endpoints
│   ├── credentials.py             # credential lookup and DPAPI
│   ├── chrome_mode.py             # browser-session capture
│   ├── panel.py                   # WebView2 panel shell
│   ├── hud.py                     # always-on-top companion readout
│   ├── launcher.py / exelaunch.py # packaged launch and restart helper
│   ├── mod_install.py             # readout mod installation
│   ├── transcripts.py             # transcript recomputation
│   ├── service_health.py          # six service-card checks
│   ├── watchdog.py                # diagnostics, PID and plugin state
│   ├── opencode.py                # read-only OpenCode discovery, ledger and SSE reducer
│   ├── system_theme.py            # Windows app theme resolution
│   └── web/                       # dashboard and readout frontend
├── mod/                           # native mod: index.ts + package.json
├── tools/                         # build, shortcuts, probes, diagnostics
├── tests/                         # unittest suite
├── docs/                          # design notes, investigations, screenshots
├── assets/                        # application icon
├── install.ps1 / uninstall.ps1    # source install and uninstall
├── open-panel.ps1                 # source-side launcher
└── packaging/                     # PyInstaller spec
```

---

## 🧪 Development and tests

Run the full unit suite:

```powershell
python -m unittest discover -s tests -v
```

Check the native mod surface against the stub host (three 80-column rows, one poller per process, lock takeover, headless no-fetch):

```powershell
node tools\check_mod_native.mjs
```

Build and verify the exe:

```powershell
python tools\build_exe.py
```

More documentation:

- [Design and decisions](docs/DESIGN.md)
- [Native mod delivery](docs/MODS-INJECTION.md)
- [MCP sidecar evaluation](docs/MCP-SIDECAR.md)
- [Project-switch freeze investigation](docs/CHAT-SWITCH-FREEZE.en.md)
- [Documentation index](docs/README.md)

---

## 🩺 FAQ

| Symptom | What to do |
|---|---|
| Double-click shows no window | Check that WebView2 is installed; read the exit code in `panel.log` (2 / 3 / 4 / 5) |
| Service card says `源码版` | The exe reused a source backend; click `退出` in the card, then double-click the exe |
| Quota / cost does not refresh | Check the API key, network, and proxy; read the upstream error in `watchdog.log` |
| Per-request records are empty | They need the optional browser session; quota, local history, and conversations do not |
| Usage records stop around 100 | The upstream returns only a sample; switch to 7 / 30 days for local totals |
| The readout rows are missing | Install / reload the plugin in the card, then quit and restart Command Code. The companion HUD should still show the numbers; if it is closed, run `python entry.py --hud --port 18927` |
| The readout rows disappear or version drifts after a host update | The official mod surface is still immature; reload the plugin, then quit and restart Command Code |
| The readout rows show dashes | The service is not running or this conversation has no data; a zero is never fabricated |
| `Ctx` stays a dash | A new conversation has no session stats yet; send a message and check again. On the HUD, the native mod must be installed and posting its focus heartbeat; without it the HUD shows `—` by design |
| The companion HUD does not open | Start the service first, then run `python entry.py --hud --port 18927`; read `hud.log`. `COMMANDCODE_QUOTA_HUD=0` intentionally disables the automatic start |
| The companion HUD is in the way | Drag it by the title bar; the position is remembered. Close the window to hide it for this session |
| Port 18927 is taken | A service is already running; stop the old instance in the card or reuse it |
| Requests time out behind a proxy | Check the system proxy; loopback bypasses it and direct retry is built in |
| I want to move my data | Set `COMMANDCODE_QUOTA_DATA` to the new directory |
| I want to remove the plugin completely | Use the card's uninstall action or `python entry.py --uninstall-mod`; only our directory is deleted |

---

## 🙏 Acknowledgements

- **Upstream author [langjinusi985360](https://github.com/langjinusi985360)**: this project is built on [langjinusi985360/goat-gauge](https://github.com/langjinusi985360/goat-gauge). The local-first dashboard, quota model, SQLite storage, and base interface came from upstream; without it, this project would not exist.
- The upstream `LICENSE` and the upstream code retained here remain under the MIT license, so upstream updates can still be merged.
- Thanks to **pywebview**, **Microsoft WebView2**, **PyInstaller**, and **Node.js** (build checks) for the runtime and build foundation.
- Thanks to [CC Switch](https://github.com/farion1231/cc-switch) for local credential interoperability.
- The added console, readout, history features, docs, and screenshots are maintained by [HumanMus1c](https://github.com/HumanMus1c).

If this project helps you, please star both the [upstream repository](https://github.com/langjinusi985360/goat-gauge) and [this repository](https://github.com/HumanMus1c/Command-Code-quota).

---

## 📄 License

This project follows the upstream **MIT License**.

- Upstream GOAT Gauge and the upstream code retained here: Copyright (c) 2026 [langjinusi985360](https://github.com/langjinusi985360)
- The panel, readout, history features, docs, and screenshots added here are distributed under the MIT license.

See [LICENSE](LICENSE) for the full text. You may use, modify, and distribute the project, including commercially, provided the copyright and license notices are retained.

---

## ⚠️ Disclaimer

> This is an **unofficial** tool, not affiliated with Command Code, GOAT, or their operators. The quota and usage endpoints may change upstream without notice; use at your own risk. Follow the applicable terms of service and use it for personal purposes only.
