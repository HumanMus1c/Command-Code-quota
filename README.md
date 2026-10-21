# Command Code Quota

Command Code Quota is a local-first usage dashboard for Command Code GOAT.

## Screenshots

| Dashboard (light) | Dashboard (dark) |
|:---:|:---:|
| ![Dashboard light](docs/screenshots/dashboard-light.png) | ![Dashboard dark](docs/screenshots/dashboard-dark.png) |

| Model usage by cost | Usage records |
|:---:|:---:|
| ![Model usage](docs/screenshots/models-cost.png) | ![Usage records](docs/screenshots/records.png) |

---

It reads the same account and billing endpoints used by the Command Code CLI:

- `GET /alpha/whoami`
- `GET /alpha/billing/credits`
- `GET /alpha/billing/subscriptions`
- `GET /alpha/usage/summary`

The dashboard shows the rolling 5-hour, weekly, and monthly quota, reset
countdowns, credit balances, billing-period statistics, and a locally recorded
usage trend. It runs on `127.0.0.1`, stores history in SQLite, and stores a
saved API key with Windows DPAPI encryption.

It mirrors the GoGauge layout: quota rings, a time-range switch
(today / 7 days / 30 days / all), overview KPIs, a model-usage donut, a daily
trend chart, a paged usage-record table with per-request cost, plus cache hit
rate, cache read/write volume, and per-model hit rate.

## Run

Build the single-file entry once, then double-click it:

```powershell
python tools\build_exe.py
.\CommandCodeQuota.exe
```

`CommandCodeQuota.exe` is a **GUI-subsystem, onefile** build: double-clicking it opens
no console. It asks `127.0.0.1:18927` whether a backend is already running; if not, it
starts one through its own `--service` mode (windowless), waits for `/api/state`, then
opens the dashboard **in the same process** — a pywebview shell on the system
**WebView2 runtime**. Onefile means the first launch extracts the bundle to `%TEMP%`
before the window appears; the backend stays behind after the window closes, so the
next launch only extracts once for the panel.

The window is only a shell. It has no bridge into Python and no DevTools entry point,
so the page can reach nothing beyond that loopback service. If it refuses to open, the
reason is named rather than implied: exit code 2 = `pywebview` missing, 3 = no WebView2
runtime on the machine, 4 = nothing serving the port, 5 = the exe could not bring the
backend up — plus a dialog and a line in `%LOCALAPPDATA%\CommandCodeQuota\panel.log`
or `watchdog.log` / `service.err.log`.

Nothing registers at login: the readout follows Command Code, so starting the service
stays a deliberate action. After a reboot, that one double-click is the whole ritual.

The source checkout remains available for development and diagnostics. `open-panel.ps1`
still owns the source-side "is the service already running" decision and the `-Restart`
switch; the packaged exe uses `app/launcher.py` + its own `--restart-helper` instead:

```powershell
python entry.py --serve --port 18927          # source backend
python entry.py --panel --port 18927          # panel only, against a running service
powershell -ExecutionPolicy Bypass -File .\open-panel.ps1 -BackendOnly   # source helper
powershell -ExecutionPolicy Bypass -File .\open-panel.ps1 -Restart       # replace a stale source instance
```

If a **source backend is already running** on 18927, the exe reuses it rather than
starting a second one; the service card's backend row then says 源码版. To let the exe
own the backend, use the card's 「退出」 once and double-click the exe again.

On this machine a **warm** exe launch (service already running) shows the window in
about **1.4 s** and the page in about **2.2 s**; the optimised source helper measures
about 1.7 s / 2.4 s. A cold first launch additionally starts a service and unpacks a
second onefile copy, so it takes a few seconds longer. The measurements and their method
are recorded in `docs/DESIGN.md` §15.

Closing the panel window does **not** stop the backend. To stop it, use 「退出」 in the
「服务与插件」card at the top of the panel; 「重启后端」 next to it replaces the running
instance (the exe restarts itself; a source service delegates to `open-panel.ps1 -Restart`).

The backend is a plain local server. It binds `127.0.0.1:18927` and refuses to share
that port with a second instance:

```powershell
python -m pip install -r requirements.txt
python entry.py --serve --port 18927
```

Then open `http://127.0.0.1:18927`. Use `--demo` to preview the UI without an API key:

```powershell
python entry.py --serve --demo
```

### Build the exe

```powershell
python -m pip install -r requirements-build.txt
python tools\build_exe.py
```

The output is **`CommandCodeQuota.exe`** in the repository root: a PyInstaller **onefile**
build with `console=False` (GUI subsystem). The script first runs the unit tests and the
JavaScript syntax check, then verifies the PE subsystem is GUI, runs the frozen
`--selftest` (bundled web assets, `widget.js`, `mod/index.ts`, icon, pywebview), and
starts the bundled backend on an isolated port with a temporary data directory to prove
the frozen service answers and quits cleanly. It never touches the service on 18927.

The bundle contains both the panel and the `--service` backend; the system
**WebView2 runtime** is the one external requirement. A onefile exe extracts its bundle
to a temporary directory at every launch, so the first paint includes that cost; the
backend stays alive after the window closes, which keeps subsequent launches to a single
extraction. Build artifacts stay out of Git (`build/pyinstaller/` and the root exe).

### Capturing a browser session

Command Code only exposes per-request usage records to a signed-in browser, and the
capture path is a dedicated Chrome profile read over its own DevTools port (9333).
That is the only place a debugging port still exists in this project — it is Chrome's
port, not Command Code's:

```powershell
python entry.py --chrome
```

The first run opens that profile at the Command Code sign-in page. Sign in once in
that window; Command Code Quota captures the authenticated browser session through
Chrome DevTools, saves it encrypted on disk, and starts refreshing the dashboard.
If you prefer not to use browser sign-in, the onboarding screen also accepts a
Command Code API key.

## Desktop shortcut

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\make-shortcut.ps1
```

This creates a **Command Code Quota** shortcut on the desktop together with
`assets/command-code-quota.ico`. It registers nothing that runs at login — the readout
follows Command Code, so starting the local server stays a deliberate action.

The shortcut targets `CommandCodeQuota.exe` **directly**. No hidden `powershell.exe`
or `cmd.exe` shim is involved: the exe is GUI-subsystem, so there is no console flash
on launch, and it keeps its own icon and taskbar identity when pinned.

To pin it: right-click the desktop shortcut, then **Pin to taskbar**
(on Windows 11 choose *Show more options* first).

### The window's own taskbar identity

A Chrome `--app=` window inherits Chrome's taskbar identity, so pinning one produced a
**Google Chrome** entry. This project used to paper over that by shipping a web app
manifest and a service worker, which let Chrome install the dashboard as a standalone
app with its own name and icon.

Neither is left, because neither is needed. The panel is a window of its own process,
and `SetCurrentProcessExplicitAppUserModelID` names that identity
(`CommandCodeQuota.Panel`), so the taskbar button, a pinned entry and the title-bar icon
(`assets/command-code-quota.ico`) are Command Code Quota's own. The manifest, the
service worker and the 设置 → 安装为桌面应用 button were removed with the browser leg.

What was kept is the operator's own state: the WebView2 profile sits at
`%LOCALAPPDATA%\CommandCodeQuota\webview-profile`, so the chosen theme survives a restart
rather than resetting on every launch.

Because the panel reads from `http://127.0.0.1:18927`, it needs the local server
running. Nothing starts that server at login on purpose: run
`.\open-panel.ps1 -BackendOnly`, or `python entry.py --serve`, when you want the
readout without opening the dashboard — it then follows Command Code for as long as
that process lives.

## Credential lookup

Command Code Quota reads a **local API key first** and only falls back to an optional
browser session for account-level detail. It checks:

1. `COMMAND_CODE_API_KEY`
2. `COMMANDCODE_API_KEY`
3. The encrypted key saved by Command Code Quota
4. Known values in `%USERPROFILE%\.commandcode\auth.json` or
   `%USERPROFILE%\.commandcode\config.json`
5. The Command Code provider stored by
   [CC Switch](https://github.com/farion1231/cc-switch) in
   `%USERPROFILE%\.cc-switch\cc-switch.db`

Step 5 only reads providers that actually point at Command Code, so keys that
belong to other vendors in the same database are never used.

The panel tries this local key at startup before touching a browser session. If no key
or saved session exists, the connect screen asks for an API key. It is validated before
being saved and is never returned to the browser.

### Staying signed in

Auto-login used to depend on Chrome handing over a live cookie on every launch,
so an expired or renamed cookie silently logged the dashboard out. Command Code Quota
now:

- reuses a Command Code API key from CC Switch when one exists, which never
  expires the way a browser session does;
- stores the captured browser session in `browser-session.bin`, encrypted with
  Windows DPAPI, and restores it at startup without needing Chrome;
- captures every `commandcode.ai` cookie instead of a fixed list of cookie
  names, so a renamed sign-in cookie no longer breaks detection;
- keeps session cookies across Chrome restarts by enabling `Continue where you
  left off` in the dedicated profile;
- clears a rejected session and reopens the Command Code sign-in page when the
  upstream API answers `401`/`403`.

Run the settings drawer's **自动检测** button to re-scan for a key.

### API key plus optional browser session

The two credentials no longer have equal weight:

- The **API key** drives quota, credits, plan, and summary numbers. It does not
  expire the way a browser session does, so the dashboard always has live data.
  The per-conversation table and the local history are computed from this
  machine's transcripts and need no credential at all.
- The **browser session is optional**. Command Code exposes account-level
  per-request records and aggregate buckets only to a signed-in browser; the
  API key cannot read them (`usage-records-requires-browser-session`). Keep it
  only if you want that account-wide detail (the records table, durations,
  status, upstream cache costs). The local history already covers
  day/model/cache/cost for this machine.

The browser entry lives in **设置 → 浏览器会话（可选）**. It is no longer a
dashboard banner. If the session is missing, quota, conversations and local
history keep working; only the account-level records table is incomplete, and
its note says so.

## Data

Runtime data defaults to `%LOCALAPPDATA%\CommandCodeQuota`.

Set `COMMANDCODE_QUOTA_DATA` to use a portable data directory.

### Currency

The settings drawer can show costs in `USD` (default) or `CNY`. Costs are
always fetched and stored in USD, so switching currency only changes how they
are displayed. In CNY mode an editable rate field controls the conversion
(default `1 USD = 7.2 CNY`), which keeps the app working offline instead of
depending on a live exchange-rate API.

Currency conversion applies to real cost fields only (`cost_total`,
`cost_input`, `cost_output`, `cost_cache`, and average cost). Quota and credit
figures such as `monthly_remaining` or window usage are Command Code credits,
not dollars, and are never converted.

### Proxy support

Upstream requests follow the `*_proxy` environment variables and the Windows
system proxy. The opener is rebuilt on every request, so a proxy client such as
Clash or mihomo may start, stop, or change ports while Command Code Quota keeps
running; the dashboard picks the change up without a restart. When a proxy is
configured but unreachable, the request is retried once over a direct
connection, and loopback traffic to the DevTools port always bypasses the
proxy.

This matters on machines where DNS resolves upstream hosts to a proxy-only
fake IP range such as `198.18.0.0/15`: direct connections there time out, and a
dashboard that cached the "no proxy" decision at start-up would freeze until it
was restarted.

### Upstream limits

Command Code's usage endpoint only exposes the newest bounded window
(currently 1 day / 100 entries) and ignores range query parameters. Command Code Quota
therefore keeps every record it has seen in local SQLite, and the
7-day / 30-day / all views are assembled from that local history. Those wider
ranges fill in as the app runs.

The same endpoint returns no session identifier, so per-session cost is not
available and is intentionally omitted rather than guessed.

Per-request records and cache buckets come from the `/internal/*` endpoints,
which only answer for a signed-in browser session. When that session is missing
the overview falls back to the billing-period aggregate that the API key can
still read (`/alpha/usage/summary`) and labels those cards "本计费周期上游汇总"
so period totals are never mistaken for the selected range.

### Cache metrics

Cache tokens come from `/internal/usage/charts`, which accepts an explicit
`from`/`to` window (roughly one day) and reports `cacheReadInputTokens` /
`cacheCreationInputTokens` per model and time bucket. Command Code Quota stores those
buckets locally and computes:

- hit rate = cache read tokens / input tokens
- miss tokens = input tokens - cache read tokens

Aggregate KPIs prefer these upstream buckets because they cover the full
upstream window; the record table is a narrower sample (the newest ~100
entries), and the dashboard labels the difference.

Command Code Quota uses Chrome DevTools port `9333` by default, so it can run
alongside other local tools that use port `9222`. Override it with
`COMMANDCODE_QUOTA_CHROME_CDP_PORT` if needed.

### 注入到 Command Code 的读数条

除了本地面板，Command Code Quota 还能把一行紧凑读数注入 Command Code 桌面应用，贴在对话
输入框上方。13 颗胶囊按**口径分池**，同名不同池是故意的：

- **本对话池**（只算屏幕上这一个会话，切对话会跟着变，且**永久留存**、不因空闲而消失）：**本对话**
  的 token 合计（宿主 `sessionStats.tokens` 的 `input + output` 与服务从转录重算的总量，两者取大）、
  **对话费用**（这一场的 `costUsd` 求和，单位是美元不是 credits）、**请求数**（这一场转录里的调用次数）、
  **命中**率（同一行转录的 `cache_read / (cache_read + input)`，本场没有两半才退回账户口径）、**吞吐**
  （本场被载体掐过表的调用：`Σ output / Σ duration`；本场没被掐表就退回**账户全部实测留存**，
  不设回看窗，tooltip 会写明这不是本场的数）、
  上下文占用 `当前/上限`。
- **账期池**（整个账户本期，切对话不会变，悬停会写明"账户本期合计，与当前对话无关"）：
  5 小时 / 本周 / 本月的余量（`已用/上限` + 简单进度条 + 重置或账期倒计时）、
  credits 燃烧率（`c/m`）、以及上面每颗在本场没有数据时的回落（本期请求数、TOKEN、费用、均价）。

**为什么燃烧率（`c/m`）不在本对话池**：credits 只在账户窗口层面存在，宿主不按对话归因；
而每场对话唯一有的"时长"是转录里相邻记录的时间差——它含工具执行与你走开的时间。实测拿它
跟载体掐表的真值比：**0.62×、3.86×、0.71×**（方向都不固定），同一场对话换个截断规则能从
`1.1 tok/s` 变成 `269.9 tok/s`。所以那个分母不用来算任何速率（D-12/D-13）。

同一池里的数字互相能对上，跨池的对不上是设计而非 bug——`TOKEN` 是本期几亿，`本对话` 是
这一场几十万。取大有明确理由：宿主那两个计数器只覆盖**本进程看见的调用**（实测：点进转录侧
1326 次调用 / 642,332,836 token 的老对话，宿主回 `tokens: 0` 而 `messages: 261`），而转录侧
覆盖全部历史但落后一次扫描；两边是同一个池的两种记法、都不会往回走，所以**取大就是取新**，
同一进程内两边实测逐位相等。两边都给不出数才是破折号（D-2 禁止把 0 当读数）。末端的
状态点只显示颜色，数据年龄改为鼠标悬停时经 `title` 呈现，避免文本增减推动布局（编辑态里这颗点
也能被按住拖动排位，见下节）。

宽度只影响**呈现**，永远不改变**显示哪些指标**——否则读数条和布局编辑器会给出两份不一样
的信息（曾经就是如此：窄处被裁掉的指标，进编辑模式又冒出来）。阶梯是：单行 → 换行（限高三
行）→ 依次牺牲额度表内的倒计时与进度条、只留数字 → 连高预算也放弃（`tall`）。`blocked`
（整体 `visibility:hidden` 并置 `inert`）只由几何冲突触发：与输入框重叠、或窄到连一个胶囊都
放不下。测量前必须先回到不换行状态再读 `scrollWidth`，否则已经换行的行会被读成「不溢出」而
错误退回单行。

### 读数条的布局编辑

行尾的齿轮按钮进入编辑模式，此时读数条永不裁剪（`data-layout="editing"`），每个胶囊
变成虚线框并在右下角出现一个 `×` 小按钮，行尾换成三个只在编辑模式出现的按钮：

- **添加**：下拉列出所有已隐藏的指标，点一下即放回板上；
- **取消**：丢弃本次草稿（进入编辑时快照的 `order`/`hidden`），不写存储；
- **保存**：写入 `localStorage` 的 `command-code-quota-layout-v2` 并退出，按新布局重排。

**齿轮与这三个按钮始终贴本行最右**（`margin-left:auto` 吃掉行尾剩余宽度）：读数条是一整条被
父级撑满的横栏，以前它们紧跟最后一颗胶囊、看起来"悬在中间"；编辑态换行时它们落在哪一行就贴
那一行的最右。**末端的状态点（绿/黄/红小圆点）现在也是板面成员**：编辑态可以按住它左右拖动
改位置，也能当别的胶囊的落点，位置照样存进 `localStorage`；它不是指标，所以**没有 `×`、不出现在
"添加"下拉里**，也隐藏不掉。老存档里没有这个 `status` 条目，按"缺的排末尾"接回来——正好是它
本来被画着的位置，升级后你排好的顺序一个都不动。

鼠标左键按住胶囊左右拖动即可排序；落点由"指针在哪个胶囊中线左侧"决定，提交时只重写
**当前有数据、真的在板上渲染出来的**那些指标所占的槽位，暂时没数据的指标保持原位——
否则一次偶发的空窗就会把用户的布局永久打乱。存过的布局如果比当前指标表旧，缺的那些
**排在末尾**接回来（自己排好的位置一个都不动，新指标也不会凭空消失），所以升级后不必重排。所有交互都在 Shadow DOM（影子 DOM）内
做事件委托并 `stopPropagation`，不会把点击漏给宿主输入框。

配色一律从宿主根元素的 CSS 变量解析（`--primary`、`--card`、`--background`、
`--foreground`、`--ink-subtle`、`--border`、`--success`、`--warning`、`--destructive`），
解析不到才按当前明暗态退回内置默认值；宿主切换 `data-theme` 后由 1 秒心跳感知并重新解析，
不需要重新注入。只有两套主题：简洁浅色与简洁深色。

预览页的主题按以下优先级决定，页面上直接标出当前来源：`?theme=light|dark` > 手动点过
的按钮（存 `localStorage`）> **Command Code 自己的主题** > 简洁浅色。宿主主题不是
从它的 leveldb 里抠出来的（那是 snappy 分片，改版即碎）。**注意（2026-10-16）**：原先
"跟随宿主"这一档是靠注入器经 DevTools 向活动渲染进程问一次 `documentElement` 的明暗态、
再回写进 `/api/live` 的 `host.theme`；那条腿已随调试端口通路一起拆除，所以现在没有写入方，
预览页恒回落到简洁浅色——读数条本身不受影响（它在页面内直接读宿主的 CSS 变量与 `dark` 类）。
每一档都按当前状态重新解析，所以"来源消失"会把页面带回下一档，
而不是钉死在上一次的值上。手动选过之后宿主再切主题不会覆盖它，点「跟随宿主」可重新交还。

读数条文案跟随宿主语言：宿主在启动与切换语言时改写 `<html lang>`，`zh-*` 用中文，
其余任何语言（含 `en`、`fr`）一律回落英文；语言切换由 1 秒心跳感知并就地重绘，不需要
重新注入。单位符号（`c/m`、`tok/s`、`h`/`m`/`d`）不进语言表，两种语言下保持一致。
没有图表，没有多色调，数字一律等宽对齐。

Command Code 是 Electron 应用，页面 CSP 为 `script-src 'self' …`，注入的 `<script>`
会被拒绝。读数条也不走 DevTools：它由**宿主自己加载的 mod** 挂载——面板「服务与插件」卡片里的
安装按钮（或 `entry.py --install-mod`）把载荷写进 `~/.commandcode/mods/ccq-gauge/`
（不在宿主安装目录里，所以自动更新抹不掉它），宿主在主进程内把同一份 `app/web/widget.js`
求值进页面。两条安装路径调用的是同一份 `app/mod_install.py`，不存在第二套目录规则。

- 额度与用量走宿主自己的 IPC 桥 `window.electronAPI.accountOverview()`，即应用正在
  显示的那份数据，不额外产生上游请求；
- 燃烧率与命中率由本机服务算好后由载体经 `window.__ccqUpdate(payload)`
  交进去（载体每 2.5 秒向 `127.0.0.1:18927/api/payload` 取一次）；服务给的是**每小时**
  credits，读数条除以 60 显示成 `c/m`，只换单位不重算；
- 输出速率 `tok/s` 有两级来源：**主源是本地服务**——载体观测每次模型调用的起止，把这段**请求墙钟**
  （`model_request_start`→`model_request_end`，含排队与等待）随 token 数写回 `POST /api/usage/local`，
  服务按 `Σ duration_ms` 归一（不是按首末记录的墙钟跨度——后者会把空闲间隙算进分母，把速度低估一个量级）。
  观测走宿主官方给的观察者面 `cmd.on("model_request_start"/"model_request_end")`，**不碰 agent 的状态**。
  2026-10-18 真机收口：隔离实例里连跑四轮，`usage_records` 从 0 行长到 4 行，
  `rates.basis` 走 `none → single → active_span`，`entry_type=mod`，`duration_ms` 9399/6865/6758/136416，
  载体日志四次 `USAGE_POSTED posts=1 rows=1 drops=0`。
  ⚠ 同一批数据也显出这条口径的性质：`model_request_start`→`end` 的墙钟**含排队与等待**，
  一次被拖长的调用会把整个窗口的 tok/s 整体压低（那一轮 43 个输出 token 摊在 136 秒上，
  服务给的就是 2.1 tok/s）——它是窗口均值，不是峰值速度。
- 服务给不出时（本地服务没在跑）由读数条自己对本线程 `sessionStats.tokens.output` 差分，
  **只把计数器前进的轮询算进分母**，忙时不足 5 秒、或窗口内不足 100 个 token 都不发布数字
  （真机出现过 `0.3 tok/s`：48 个 token 摊在 20 秒里，那是轮询粒度不是生成速度，宁可留破折号）。
  账期级 `usage.totalTokensOut` 是带缓存的聚合值、从不动，所以速率绝不从它算（D-12）；
- **本对话**的两个源：`sessionStats(threadId)`（宿主桥，实时但只覆盖**本进程看见的调用**）与服务
  随载荷推进来的**转录侧总量**（覆盖全部历史，最多落后一次扫描）。宿主确认过的字段是
  `{branches, messages, contextUsage{current,limit}, tokens{input,output,cacheRead,cacheWrite}}`
  ——里面没有任何时长或时间戳；而且它按 sessionId 键控、**重开老对话时不回填**（`out/main/index.js:13926`
  那段"按转录 replay totals"整包在空 `catch` 里，实测没填），所以老对话会回 `tokens: 0` 而
  `messages: 261`。取值规则：**两源取大**，缺一个就用另一个；两个都没有才是破折号
  （D-2：不许拿 0 补出一个看着成立的总数）。换会话时 `state.stats` 先被丢弃，`conversations` 又严格按
  这条会话 id 查，所以这颗不可能显示别的会话的数。页面发不出请求（宿主 CSP `connect-src 'self'`），
  因此转录总量必须由本地服务**推**进来；后端没跑就退回"只有宿主计数器"，老对话于是变破折号——
  这是可观察的降级，不是报错。细节记在 `docs/DESIGN.md` D-13。
- 月度计量柱的分母按可信度取序（D-9）：服务给的套餐上限 → **这块板子真的被告知过的上限**
  （按期初日存 `localStorage`，跨期作废）→ 本期实测最大余量 → 都没有才只显余量不画条。
  中间那一档是 2026-10-18 补的：后端不在时只剩"最大余量"可估，而它只有恰好在滚期后观测到才等于
  上限——实测真实上限 10、估出来 7.16，屏上却是 `2.91/7.16` 这种与真值**形态完全一样**的读数；
- 本地写入方补的是 `usage_records`（速率、请求数、时延）。**缓存命中率不在它的收益里**：它取自
  计费接口的按小时桶，只有浏览器会话那条腿会写；本地行去写同一张桶表会与上游同主键互相覆盖。
  ⇒ 桶表仍然只由上游写。但**这颗胶囊不再被桶表卡住**：2026-10-18 起，桶为空时服务改用转录侧
  `conversation_usage` 的 `cache_read / (input + cache_read)` 重算（与读数条算单场命中率的同一个式子），
  今日没有记录就退到近 7 天，并把"来源 + 窗口"写进悬停提示（本机实测 `49.2%`，`transcripts/7d`）。
- 读数条挂在 `.cc-composer` 的同一 flex 列里、位于其前一个兄弟位置，是真实布局节点
  而不是浮层；空间不足时先丢弃右侧可选指标，再不行就整体 `visibility:hidden` 并置
  `inert`，绝不覆盖宿主按钮；
- 宿主重渲染后由 MutationObserver 与 1 秒心跳重新锚定，且保证全页只有一份；同一进程里
  多个会话各建一个实例时**选主单飞**，不会留下 N 套定时器；
- 页面隐藏时轮询自动降频，回到前台立即补一帧。

想先确认读数条的位置、配色与降级行为而不重启宿主，可以打开内置预览页：它复刻
Command Code 输入框的 DOM 结构与主题变量，跑的就是同一份 `app/web/widget.js`。

```powershell
python entry.py --serve --port 18927 --demo
# 然后打开 http://127.0.0.1:18927/widget-preview.html
# 加 ?late=1 可复现真实挂载顺序：脚本先于宿主 composer 执行，读数条靠心跳重试挂载
# 加 ?pace=1 让模拟的本线程输出计数器逐轮前进，用来在不重启宿主的条件下看 tok/s 的形态
#（默认不开：夹具数据按构造恒定，"屏上有变更即为重影"的判据才成立）
```

预览页里的读数来自模拟的宿主接口与真实计算出的 `/api/live` 派生指标；它只用于看效果，
不是挂载通道。

### 按对话的用量（本机重算，含历史对话）

面板底部有一张「对话用量」表：每个对话一行，列出项目、主要模型、请求数、输入/输出 token、
费用、耗时与最近活动时间。它不来自计费接口，也不依赖读数条——服务直接重算宿主自己写的会话
转录 `~/.commandcode/projects/<项目>/<会话ID>.jsonl`（每条 assistant 记录带
`{timestamp, model, usage{inputTokens, outputTokens, cacheReadTokens, cacheWriteTokens, costUsd}}`）。

- **不需要登录态**：转录就在本机磁盘上。这张表也因此放在 `#dashboard` 之外——那块整体在
  未连接账户时是隐藏的，而"没登录也算得出历史"正是它的用处。
- **不会自动清空**：结果存在独立的 `conversation_usage` 表里，`prune()` 只清理额快照，
  有测试钉住这一点。重算是幂等的（整份文件重算后整体替换），所以反复扫描不会翻倍。
- **耗时是下界**：转录里只有"记录写完的时刻"，相邻两条之间的间隔包含工具执行时间
  （实测中位数 20.6 秒），所以这一列叫「耗时」，不参与 `tok/s` 的计算。
- **增量**：只有大小或修改时间变过的文件会被重读；116 个对话全量重扫约 1 秒，稳态约 10 毫秒。
  每轮最多重读 400 个文件，没轮到的留到下一轮（从未扫过的优先），不会再有"第 401 个永远读不到"。
- 想指向别处的转录：环境变量 `COMMANDCODE_QUOTA_TRANSCRIPTS`（测试与排查用）。
- 面板上的「重新计算」按钮走 `POST /api/conversations/scan`；服务自己每 45 秒增量扫一次。

### 本机历史用量（按天 / 按模型）

对话表回答"哪个对话花了多少"；同一份转录还会**逐条**落进 `usage_ledger`，回答"哪一天、哪个模型花了多少"。
面板在「对话用量」上方常驻「历史用量」区块，不需要登录态：

- **源与对话表相同**：`~/.commandcode/projects/**/*.jsonl` 的 assistant 记录；接口返回
  `source: "local-transcripts"`。只存数值、模型名与会话 UUID，不存消息正文。
- **与计费分开**：上方仪表盘的 KPI/趋势来自计费接口与其聚合桶；历史区块只读本地账本，
  两者**不合并**（区块说明里也这么写）。数字不一致时先看来源，不要相加。
- 区间 7 / 30 / 90 天与全部；图是**按日、按模型堆叠的 TOKEN**，图例可点选隐藏模型；
  币种切换会同时换算区块里的费用。
- **缺席不画成 0**：没有时间戳的记录只进区块上方总量，接口单列 `unknown`，不进按天图；
  空态区分"还没有可读转录 / 区间内没有记录 / 正在补齐历史"。
- **升级后自动补账本**：`transcript_scan.ledger_at` 是独立检查点，旧数据库里的转录会在下一轮
  重读一次补账本，每轮最多 400 个文件，进度写在区块右上角；不需要手动点「重新计算」。
- **不会自动清空**：`prune()` 只清理额快照，账本和对话合计一样保留；删掉也能从转录重建。
- 页面每 45 秒静默重取一次，与服务端增量扫描同节拍；「重新计算」会同时刷新对话表和历史区块。

### 日常一键（推荐）

**双击 `CommandCodeQuota.exe`**。它做两件事：先通过 `GET /api/state` 问 `127.0.0.1:18927`
有没有人在服务；没有就用同一个 exe 的 `--service` 模式起一个无窗口后端，等到端口自己应答；
然后**在同一个进程里**打开仪表盘——pywebview 承载系统 WebView2 运行库，加载
`http://127.0.0.1:18927/`。这条路上没有 cmd、没有 PowerShell、也没有第二个 Python 进程，
所以双击不会闪控制台，暖启动只付一次 WebView2 初始化的时间。onefile 的代价是最外层先解包到
`%TEMP%`，首次/每次启动都比目录版多一小段；后端在窗口关闭后继续跑，后面的启动只解包面板这一份。

面板窗口属于它自己的进程：`SetCurrentProcessExplicitAppUserModelID` 给它
`CommandCodeQuota.Panel` 这个身份，图标用 `assets/command-code-quota.ico`。第二次双击不会叠窗口——
命名互斥锁（Mutex）那条路是"把已有窗口带到前台"。**后端不占任何终端窗口**
（stdout/stderr 落到数据目录的 `service.*.log`），它的"控制台"就是面板顶部的
**「服务与插件」卡片**：PID、模式、源码版/打包版、本地端口、载荷版本、宿主载体心跳、六项健康检查、
`watchdog.log` 末尾，以及安装/重载/卸载读数条插件、重启与退出。登录自启已按
"只跟随 Command Code 启停"撤除，所以**每次开机后点这一次**就是全部的仪式。

`install.ps1` 仍负责源码 `.venv` 与构建依赖；发现根目录有 `CommandCodeQuota.exe` 时它不再起源码
后端，避免两个后端抢 18927。源码侧的 `open-panel.ps1 -BackendOnly` 仍保留给没有 exe 的开发环境。

### 服务卡片：后端监控与读数条插件

主面板顶部常驻一张「服务与插件」卡片，未连接账户时也显示。它每 15 秒（页面隐藏时 60 秒）
读取一次 `/api/backend`，把六件事分开报告，而不是只给一个"离线"：

| 检查 | 看什么 | 失败时怎么办 |
| --- | --- | --- |
| 后端服务 | PID、端口、模式、源码版/打包版、运行时长 | 重新双击 `CommandCodeQuota.exe` |
| 账户连接 | 是否配置了 API Key / 浏览器会话 | 点「连接账户」打开设置 |
| 额度同步 | 上游快照年龄、刷新间隔与上次错误 | 看具体错误或 `watchdog.log` |
| 版本 | 服务内存里的版本 vs 磁盘源码 | 服务旧了 →「重启后端」 |
| 读数条插件 | `~/.commandcode/mods/ccq-gauge/` 是否安装、载荷是否与源码一致 | 「安装 / 重载插件」 |
| 宿主载体 | `mod.lock` 的 PID、心跳、push/injected 与版本 | 新建对话 / 重启宿主 / 重启后端 |

卡片左侧是四个读数（后端、额度同步、读数条插件、宿主载体）和四个动作：

- **安装 / 重载插件**：把 `app/web/widget.js` 与 `mod/index.ts` 重新写进
  `~/.commandcode/mods/ccq-gauge/`。同名目录若不是本插件创建的（读不到我们的 `manifest.json`），
  拒绝覆盖并原样保留；不会动你的其它 mod。**「重载」只重写磁盘文件，不热替换当前对话里已挂载的
  读数条**；宿主在下一个新对话（或重启后）才会加载新版本。
- **卸载插件**：只删 `~/.commandcode/mods/ccq-gauge/`。已经挂在宿主里的读数条要等宿主重启或
  新建对话才消失；`uninstall.ps1` 仍保留同一条清除路径。
- **重启后端**：只在 Windows、真实数据、监听 `127.0.0.1:18927` 的实例上可用。它派生
  `open-panel.ps1 -BackendOnly -Restart`——先请旧进程自己退出、等 PID 消失、再起一份无窗口的新实例；
  输出落在数据目录的 `restart.log`。页面最多等 45 秒，成功后自动重新加载；演示实例或非标准端口
  会显示原因而不是按钮。
- **退出**：停掉后端；面板窗口关闭时后端不受影响。

安装与重载在**宿主的下一个新对话**里生效（宿主每个会话重新读一次 mod 文件）。版本不一致时，
卡片会把"服务在推 vX / 磁盘源码 vY / 已安装 vZ"分开写出来，对应的修法分别是重启后端、重载插件、
新建对话。命令行仍可用 `python entry.py --install-mod / --uninstall-mod / --mod-status`，
与卡片走同一份 `app/mod_install.py`。

窗口起不来时原因是说出来的，不是靠猜：退出码 2 = `.venv` 里缺 pywebview（跑一次
`pip install -r requirements.txt`），3 = 机器上没有 WebView2 运行库，4 = 端口上没人应答；
同时弹窗一句，并把细节写进 `%LOCALAPPDATA%\CommandCodeQuota\panel.log`。操作员选的主题存在
`%LOCALAPPDATA%\CommandCodeQuota\webview-profile`，重启后不会回到默认值。

这个窗口**不带**调试端口参数，也**不带** `--remote-allow-origins`，页面上也**没有**任何
Python 桥（`js_api`）——面板只是看数据，不该给本机任何页面驱动它的入口。关掉面板窗口**不会**停后端（读数条还挂在 Command Code
上），要停后端用卡片里的「退出」，重启用「重启后端」。

读数条与面板都不再需要 Command Code 带调试端口启动。原来那几个用途已经被撤掉，不要再找它们：
`quota-launch.cmd`（带端口拉起宿主）、`start-readout.ps1`（单独起服务，已并进 `open-panel.ps1`）、
`start_server.bat` / `start_chrome.bat`、`launch.ps1`（Chrome 凭据模式的窗口）、
`tools/start-widget.ps1`（关宿主再带端口重启并注入）。凭据捕获只剩
`python entry.py --chrome` 这一条显式命令。

`--status` 也只回答还剩的问题：有几个宿主进程、谁在服务、宿主里的载体多久没心跳了。它以前
会报"宿主调试端口"，那个数字来自一个可能过期的 `DevToolsActivePort` 文件，读起来像"程序还在
开端口"。

要在宿主上回读接口结构（宿主更新后先看这个，能抓到信封字段改名这类静默破坏），需要你自己带
`--remote-debugging-port` 启动一次宿主，然后：

```powershell
& .\.venv\Scripts\python.exe tools\probe_host_bridge.py
```

读数条锚定在 `.cc-composer` 这类语义化类名上——宿主带中英文两套语言包，
`aria-label` 与占位文案会随语言变化，不能作为锚点。

## Tests

```powershell
python -m unittest discover -s tests -v
```

This is an unofficial community project and is not affiliated with Command
Code or its operators.
