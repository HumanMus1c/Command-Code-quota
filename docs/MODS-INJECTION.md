# Mod 化交付落地方案（M 系列）

状态：**0.2.0 原生界面迁移已实施（2026-12-06），发消息后三行已在真机确认（2026-12-09）；伴生 HUD 与焦点上报见 §16。** §0–§14 是 2026-10 的 Electron/CDP → mod 过程记录：其中"宿主主进程 + `executeJavaScript` + `payload.js`"的投递方式已被 §15 取代；M-1 的安装目录规则、M-3 的选主纪律与 M-4 的用量上报仍然有效。**要理解今天的实现，直接读 §15 与 §16。**

依据的历史事实基线在 `docs/DESIGN.md` §1（0.1.54 的 Mods 探针，提交 `f6eda8b`）；0.2.0 的变化与
证据在 §15.1 与 `docs/DESIGN.md` §22。

---

## 0. 为什么现在能做，之前判定做不了

> **历史前提**：本节与 §2–§14 描述的是 0.1.54 的 Electron 主进程 mod。0.2.0 已把 mod 宿主移到
> engine utility process，`executeJavaScript` 不再可用；现行实现见 §15。

`docs/DESIGN.md` 与项目记忆里"直接双击启动就有看板 = 不可能"这条结论，前提是
**"能进渲染层的只有两条路：① CDP 注入（要求启动时带端口）② 改宿主文件（当天被更新重写）"**。
0.1.54 出现了第三条路，且它不属于上面任何一条：**mod 由宿主自己加载进主进程**，
我们在主进程里调 `webContents.executeJavaScript` ⇒ 既不需要端口，也不需要碰安装目录。

| 老结论 | 现在 |
| --- | --- |
| 能进渲染层只有 CDP / 改宿主文件两条路 | **推翻**：mod 在主进程内可直接 `executeJavaScript`（实测插拔 24px 块，宿主几何零位移、`remaining:0`） |
| `usage_records` 没有任何东西写入 | **修正**：有写入方（`server.py:727 sync_usage_records`），但真凭据分支在缺浏览器 Cookie 时直接返回 `usage-records-requires-browser-session`（`server.py:742-743`）⇒ api-key 模式下确实零写入，`rates.basis` 恒为 `"none"`（`server.py:307`） |
| 官方扩展面只有 MCP，拿不到 DOM | **推翻**：MCP 子进程确实拿不到，但 mod 不是子进程 |
| 读数条只调 `window.electronAPI.*`（D2 纯宿主自给） | **保留且更强**：mod 在页面里执行我们自己的表达式，等于 D2 的自给能力 + 服务侧推送能力同时具备 |

## 1. 目标与硬不变量

- **I-1 一份 payload，两条投递**。`app/web/widget.js` 与 `__ccqUpdate/__ccqProbe/__ccqLayout/__ccqDispose`
  协议**不分叉**。mod 与 CDP 是同一个包的两条腿，任何一条断了另一条照常工作。这是本方案最重要的一条约束。
- **I-2 不写宿主安装目录**（N-2：`resources/app/**` 三天内 0.1.51→0.1.52→0.1.54 整体重写）。
  mod 只落在 `~/.commandcode/mods/`。
- **I-3 不擅自重启/操控用户正在用的宿主**；真机验收一律"我准备 + 用户操作 + 用户截图"。
- **I-4 工装资源零增长**（谁起谁收、句柄离开函数、临时产物有界）。mod 跑在**用户的宿主进程里**，
  泄漏直接算在宿主头上，纪律比 Python 侧更硬。
- **I-5 无假数据**（D-2/D-11/D-12）：拿不到就 `—`，不许折算成 0，不许凭空造分母。
- **I-6 卸载必须清干净**：`uninstall.ps1` 新增"只删我们那一个目录"的守卫，且**绝不碰**
  `~/.commandcode/mods/` 下任何其它文件（那是用户的 mod 目录）。

## 2. 架构改动

```
拆腿前：pythonw entry.py --serve --inject ──CDP──► 宿主 renderer ──► widget.js
                                              ▲
                     宿主必须带 --remote-debugging-port 启动（快捷方式补丁 / 端口归属判定）

现在（2026-10-16，M-6 已执行）：pythonw entry.py --serve（127.0.0.1:18927，不 attach 宿主）
      ▲                                   │
      │ 面板窗口 CommandCodeQuota.exe     │ mod/index.ts（宿主主进程自己加载）
      └── open-panel.ps1 确保后端          ├─ 读同目录 payload.js（= widget.js 的构建产物）→ executeJavaScript 挂载
                                          ├─ 轮询 /api/payload（2.5 s）→ window.__ccqUpdate 推入服务侧数字
                                          ├─ 心跳戳 %LOCALAPPDATA%\CommandCodeQuota\mod.lock（PID + 毫秒 + carrier/push）
                                          └─ 取不到 electron / 服务不在 → 退化为 setStatus 单行兜底 + 纯宿主自给
      ~~外部 CDP 注入器：保留，作为 mod 不可用时的备用投递腿~~ —— 该腿已拆，**没有备用投递通道**；
      mod 断供时唯一动作是 `entry.py --install-mod` 重装。DevTools 客户端搬进 `tools/host_cdp.py` 供工装使用。
      M-4 已落地（2026-10-18）：cmd.on("model_request_start"/"model_request_end") →
      POST /api/usage/local ⇒ 每请求流式时长第一次有本机写入方，不再只能等浏览器会话
      （Chrome 9333 那条凭据腿）。真机是否 firing 仍待一次对话结清，见 §M-4 实施记录。
```

**日常入口（2026-10-20 起）**：面板顶部的「服务与插件」卡片可以直接安装/重载/卸载本 mod，
并重启后端。它调用同一份 `app/mod_install.py`（同名外来目录原样拒绝，只删自己那一个目录），
所以卡片、`entry.py --install-mod/--uninstall-mod/--mod-status` 与 `install.ps1 -WithMod` 之间
没有第二套目录规则。**「重载」只重写磁盘文件，不热替换当前对话里的读数条**；宿主在下一个新对话
（或重启后）加载。卡片同时把"服务版本 / 源码版本 / 已安装版本 / 载体版本"分开报告，
版本漂移不再只表现为屏上读数消失。

**mod 不需要等 composer 挂载**：实测 mod 工厂先于 `.cc-composer` 存在（一次 `composer:0`），
但 `widget.js` 自带 `setInterval(tick,1000)` + `MutationObserver` 的永久重试（`widget.js:1850-1870`）
⇒ 早注入正是它设计支持的场景，**这条坑由现成管线自己吃掉**。

## 3. 分阶段步骤

排序原则：改动小、先复用现成管线、每阶段可独立验收与独立回滚。

### M-0 夹具页验证 payload 在"非 CDP 投递"下行为一致（零宿主风险）

- 改：`tests/fixtures/` 夹具页加一条"用 `<script>` 直载 payload.js"的入口；`tools/check_widget.py` 不变。
- 验收：夹具判据全绿 —— `version` / `ownsNode=true` / 成员序列 `=== order-hidden` / `.chip.dot===1` /
  写前比较（属性变更 0 次）/ 块流几何 `overlaps=false`。
- 回滚：纯新增，删文件即可。

### M-1 构建产物 + 安装器

- 新：`tools/build-mod.mjs`（或 `.py`）把 `app/web/widget.js` 原样拷成 `build/mod/payload.js`，
  旁挂 `manifest.json`（`{widget_version, built_at, source_sha256}`）。
- 新：`app/mod_install.py` + `entry.py --install-mod / --uninstall-mod / --mod-status`。
  安装 = 建 `~/.commandcode/mods/ccq-gauge/`（**无 `package.json`**，走 loader 的 `mods/` 约定目录 →
  `index.ts`，见 `harness/dist/index.js:74039-74050`）并写 `mods/index.ts` + `payload.js`。
  首次安装前把已有的同名目录**改名备份**（`ccq-gauge.bak-<时间戳>`），不覆盖不删除。
- 改：`install.ps1` 加 `-WithMod`（默认关，与 `-WithShortcut` 对称）；`uninstall.ps1` 加 I-6 守卫。
- 验收：`--mod-status` 报 `installed=true / path / widget_version / sha256 匹配`；
  用户开一个新聊天 → 屏上出现 `CCQ …` 状态行（官方兜底面，实测约 1.5 s 上屏）。
- 回滚：`--uninstall-mod` 删目录 + 还原备份；`uninstall.ps1` 同路径。

### M-2 mod 注入腿打通（本方案的主交付）

- 新：`mods/index.ts` 源件（本仓库内维护，安装时拷过去）。要点：
  1. `createRequire(import.meta.url)("electron")`，**四条取法依次尝试**（探针已验证第 2 条通）；
  2. `BrowserWindow.getAllWindows()` 里挑 `type==="window"` 且未销毁的，**只挑一个**；
  3. `readFileSync(payload.js)` → `executeJavaScript(guardedSource, true)`；`guardedSource` 复用
     `inject.py:201` 的守卫语义（所有权判据 N-4/L-5：先 `__ccqDispose()` 再建，只画自己 `build()` 的节点）；
  4. `webContents.on("did-navigate"/"did-finish-load")` 重注入 —— 这是 CDP
     `Page.addScriptToEvaluateOnNewDocument` 的等价物，**宿主刷新后看板自己回来**；
  5. 全程 `try/catch` + 落盘日志（`%LOCALAPPDATA%\CommandCodeQuota\mod.log`）。mod 在用户宿主内运行，
     没有控制台，**不落盘的失败等于不可见**。
- 端口发现：`server.py` 绑定成功后写 `%LOCALAPPDATA%\CommandCodeQuota\server.port`（含 pid），
  退出时删除；mod 只在 `port_owner` 校验通过时用它（沿用现网"端口归属"纪律，不信任文件存在本身）。
- 推送：mod 侧 loopback `fetch` `/api/live?since=` → `executeJavaScript("window.__ccqUpdate(…)")`。
  **必须在 mod 侧发**：渲染层 CSP 是 `connect-src 'self'`（`out/renderer/index.html`），页面自己 fetch
  本地服务会被拦 —— 这也正是今天服务侧要靠 CDP 反向推进页面的原因。
- 验收（真机，用户操作）：普通双击启动、**不加任何参数** → 看板出现；
  `__ccqProbe()` 回读 `mounted=true / version=与安装戳一致 / ownsNode=true / src=push:live`；
  宿主内刷新（`Ctrl+R`）后看板自动回来；`--status` 报 `inject_mode=mod`。
- 回滚：`--uninstall-mod` ⇒ 立刻退回今天的 CDP 通路，一行产品代码都不用回退。

### M-3 选主与资源纪律（**已实施，见 §9**）

- 实测**同一 pid 内 8 个实例**（每会话一个 host）⇒ 选主分两层：
  ① 进程内用 `globalThis` 认领（第一个实例当选，其余只做 `setStatus` 或不作为）；
  ② 跨进程用 `%LOCALAPPDATA%\CommandCodeQuota\mod.lock`（`O_EXCL` + pid + 心跳 mtime + 超时接管）。
  宿主有 `requestSingleInstanceLock` ⇒ ② 只在"服务与宿主不同 pid"这类边界场景起作用，但必须有。
  ⚠️ 实施时对 ② 做了两处改判，理由在 §9.1/§9.2：**身份用 token 不用 pid**；仲裁用
  **原子 rename + 读回确认**，`O_EXCL` 无法安全表达"接管一把已被人占着的锁"。
- 判据（I-4）：开 5 个新聊天后 —— 注入的定时器数量不随会话数增长、`mod.log` 行数有界、
  `__ccqProbe()` 仍 `ownsNode=true` 且屏上无重复胶囊。
- 回滚：关掉选主开关 ⇒ 退回"每会话一实例各自注入"，表现为重复胶囊与 N 套定时器（**不可交付态**，
  所以 M-3 是 M-2 的上线前置，不是可选项）。
  ⚠️ 实施后新增一条**不可回滚项**：让位进程必须保留一个认领重试定时器，见 §9.3。

### M-4 补上 `usage_records` 的写入方 —— **已实施并真机收口（2026-10-18）**

- 原计划：mod 挂 `cmd.hooks.onTurnEnd({usage})` 与 `cmd.on("model_request_end")`，把本轮
  `{model, tokens_in, tokens_out, cost_total, created_ms, trace_id, mode}` 批量 POST 到
  **新端点** `POST /api/usage/local`（`server.py` 侧新增，走 `Store.insert_usage_records`，
  `entry_type` 标 `mod`、`mode` 沿用 live/demo 判据）。
- **实施时对计划改了四处**（依据是宿主自带的权威文档
  `…/harness/dist/bundled/mod-builder/reference/hooks-and-events.md`，不是猜）：
  1. **只观测，不挂 hook**：`cmd.hooks` 是**会改 AgentState** 的生命周期面（`onTurnEnd` 必须
     返回新 state），遥测按文档明确属于观察者 ⇒ 用 `cmd.on("model_request_start"/"model_request_end")`。
     挂 hook 等于让读数条参与 agent 循环，失败模式完全不同。
  2. **粒度是每请求而非每轮**：事件把推理调用括起来（`model_request_start {model}` →
     `model_request_end {model, usage, stopReason}`），start→end 的墙钟**就是**流式时长，
     这正是 D-7 要的分母，且不需要宿主给任何时长字段。宿主自己的 span 记录器用的是同一个
     单槽配对法（`index.js:64805`）。
  3. **`trace_id` 不发**：本线程会话 ID 是唯一可得的标识符，把它写进磁盘换一行记录不值得（D-5）；
     记录身份改用 `${inst}-${seq}`（载体自赋，`id` 稳定 ⇒ 重试不会重复计数）。
  4. **本地词汇由服务定**：`status` 恒 `completed`、`entry_type` 恒 `mod`、`mode` 由**本服务**
     的 demo/live 判据落戳（D-11：调用方不得把演示实例说成真实），载体只发数字。
- **字段名从宿主二进制里读出**：`usage = {inputTokens, outputTokens, cacheReadTokens,
  cacheWriteTokens, costUsd?}`（`EMPTY_USAGE_TOTALS` 与 `addUsage4`，`index.js:73283`）。
  载体每次进程**第一次**收到 `model_request_end` 时把**键名与类型**写一行 `USAGE_SHAPE`
  （不含任何值）——这是"我们读的字段名对不对"的唯一可回读证据。
- **注册位置在两道选主门之前**：一个会话一个 mod host，leader-only 的监听者只会报第一个会话，
  之后每开一个聊天都静默不上报（与小字行那次"只让 leader 写"同形的坑）。
  工装里 `every chat observes the request bracket, leader or not` 就是钉这一条的，
  把注册移进 leader 之后 ⇒ 该断言与另外 8 条立刻变红。
- **有界性**：队列 120 条封顶（丢最旧）、POST 2 秒超时、失败按 1/20/40… 计数落行、
  服务按策略拒绝（`upstream-sync-active`）时**只说一次并重试为零**；200 次连续失败只花 1 行日志。
- **双写风险已判**：浏览器 Cookie 在时上游 `sync_usage_records` 才是权威（带真实成本与缓存桶），
  此时端点直接拒收本地记录（`upstream-sync-active`），否则同一次调用会被记两遍、速率翻倍。
- **真机已证的部分（2026-10-18 当晚就出数了）**：`mod.log` 里
  `USAGE_SHAPE inst=33140#2 keys=inputTokens:number,outputTokens:number,cacheReadTokens:number,cacheWriteTokens:number`
  ⇒ ① 宿主确实把 `model_request_start/end` 发给 mod，且**每个会话的 host 都注册到了**（那行来自
  `#2`，即同进程第二个会话，正是"注册必须在选主门之前"要保的那一格）；② `usage` 只有 4 个 token 键、
  **没有 `costUsd`** ⇒ 本地行成本恒 0 是确定代价，不是条件性代价（见 `docs/DESIGN.md` D-9/M-4 记录）。
- **仍欠的一格**：`POST` 真正落库。当晚那次真实调用撞在服务已退出上
  （`USAGE_POST_FAILED failures=1 queued=1` ⇒ 行留在队列，没假装写成功）。
  **2026-10-18 晚已收口**（`tools/verify_usage_landing.py`，隔离实例连跑四轮）：`usage_records`
  0→4 行，`rates.basis` `none→single→active_span`，`entry_type=mod`，`duration_ms`
  9399/6865/6758/136416，载体日志四次 `USAGE_POSTED posts=1 rows=1 drops=0`。
  ⚠ 同一批数据暴露出口径性质：载体量的是 `model_request_start`→`end` 的**墙钟**，含排队与等待，
  所以一次被拖长的调用会把整个窗口的 tok/s 一起压低（那 136 秒的一轮把服务给的 tok/s 打到 2.1）。
  服务的 tok/s 是**窗口均值**，不是峰值速度；读数条自己的自采样不受这个影响。
- **2026-10-19 A：每行知道自己属于哪场对话**。载体多订阅一个官方事件
  `cmd.on("run_start", {sessionId})` 绑定本场（一个 mod host == 一场对话），
  `POST /api/usage/local` 的每行因此多一个 `session` 字段 => `usage_records.session_id`
  （新库建表即有；旧库 `ALTER TABLE ADD COLUMN` 迁移，**不重建表** - 那等于删掉这个功能唯一
  要积累的实测历史）。绑定成功时写一行 `USAGE_BOUND inst=... session=set`（每进程一次，
  多次 run_start 不重复）。真机读回：
  `{"id":"43216#2-1","session_id":"abddc0d4-2cfd-...","tokens_out":45,"duration_ms":8316}`。
  打标之前的行 `session_id=''` => 聚合侧按"归属未知"跳过，**不当成 0**。
  载体夹具由 59 条增至 **63 条**（绑定上屏 / 重复绑定只记一次 / 未绑定时 session 为空 /
  坏标签丢标签不丢行）。
  载体改动**新建会话即装载**（harness 对每个 mod 文件 `createJiti({moduleCache:false})`，每场会话重读+重转译，实测 1.1-2.1 ms）=> 不必重启宿主，但**已开着的那场不会换代码**；服务侧新路由要**重启服务**才有（实测旧进程回
  `{"ok":false,"error":"not found"}`）。结清方式：`open-panel.ps1 -Restart`（**别给它套管道**，
  见 `docs/DESIGN.md` §9 那条运维事实）→ 跑两轮对话 → `entry.py --status` 看 `mod.rows > 0` →
  `curl 127.0.0.1:18927/api/live` 看 `rates.basis` 是否离开 `none`。
- **验收（原计划）**：连续两轮对话后 `/api/live` 的 `rates.basis` 由 `none` 变 `active_span`，
  且 `requests>=2`；`usage_records` 行数增长与轮次一致。
- 回滚：`mod/index.ts` 的 `const USAGE_REPORTING = true` 改 `false`（不注册任何观察者）；
  服务侧端点无人调用即无影响。

### M-5 判据达成后，把 mod 设为默认、CDP 转备用 —— **已达成（2026-10-16 直接跳到 M-6）**

- 原计划：`watchdog.follow()` 先看 mod 是否已上报心跳（`mod.lock` 持有者 + `mod.log` 新鲜度），
  在则**不再 attach CDP**；不在才走现路。`--install-shortcut` 从推荐降级为可选。
- 实际：M-3 之后 `claim_inject_lock()` 已经在"载体在推就让位"，而 2026-10-16 用户直接批准 M-6，
  所以这一阶段的"降级为备用"被跳过——**没有备用腿了**。`--status` 的 `inject_mode` 随之删除，
  `carrier` 只剩 `mod|none` 两态（三条路径的回归用例简化为两条，见 `tests/test_watchdog.py::CarrierReportTests`）。

### M-6 拆除 CDP 通路 —— **已执行（2026-10-16，用户点头）**

- 计划里写"本轮明确不做，需另行批准"，并列出保留清单：`app/inject.py`、`app/launch_shortcut.py`、
  `DEBUG_ARGS`/`LAUNCH_ARGS` 及 `tests/test_inject.py`、`tests/test_watchdog.py:344`、
  `tests/test_launch_shortcut.py` 的端口断言。用户以"清理端口启动流程和实现，以及本地脚本，
  只保留独立控制面板窗口入口"批准。执行范围、**故意保留的四项**与验证记录见
  `docs/DESIGN.md` §11 与本文 §14。
- 计划里那条退路的代价要说清：删掉 CDP 腿之后，mod 断供（宿主换 jiti 配置 / 加沙箱 / 更新覆盖装载）
  时**没有第二条投递通道**，只能靠 `entry.py --install-mod` 重装；风险表第一行的缓解措施
  "I-1 双通道 ⇒ 自动退回 CDP"自 2026-10-16 起不再成立。

## 4. 风险与失败模式

| 风险 | 触发 | 后果 | 缓解 |
| --- | --- | --- | --- |
| `createRequire("electron")` 断供 | 宿主更新换 jiti 配置或加沙箱（`ModApi` 自称 Experimental，三天三版） | mod 注入腿失效 | I-1 双通道 ⇒ 自动退回 CDP；官方 `setStatus` 单行仍可用（`capabilities.status=true` 实测） |
| mod 抛错拖慢宿主 | 工厂里未捕获异常 | 宿主 `reportModProblem` 往聊天里塞一条 info 行（`out/main/index.js:14140`） | 全量 `try/catch` + 落盘日志；工厂内不做同步重活 |
| 每会话一实例 ⇒ N 套定时器 | M-3 未做就上 M-2 | 宿主进程内定时器泄漏，正是本项目纪律禁止的那类事故 | **M-3 是 M-2 的上线前置**（§9 已做：5 会话 1 个定时器，夹具 26 条钉住） |
| 状态行只有一段、后写覆盖 | 多实例各自 `setStatus` | 兜底读数被自己盖掉 | 兜底文本由 leader 单点写；非 leader 不写（§8.6 已改判为**每个实例都写**，文本取自 `globalThis` 共享状态） |
| 让位进程把自己永久锁死 | 前任崩溃且没交还 `mod.lock` | 本进程整个生命周期不注入，看板不再出现 | 让位进程保留一个 10 s 重试定时器（§9.3）；`will-quit` 正常退出即刻交还 |
| 认领记录被误当"有人在承载" | NO_ELECTRON / `stop()` 留下的戳仍新鲜 | 另一条腿或另一个进程为它让位 | 戳里 `carrier` 位与 `push` 分家，非承载一律 `carrier:false`（§9.2 第 5 条） |
| `payload.js` 与仓库源漂移 | 改了 `widget.js` 忘了重装 mod | 屏上跑旧版，且 `WIDGET_VERSION` 与 `inject.WIDGET_VERSION` 的既有坑同形（`inject.py:26` ↔ `widget.js:12`） | 安装戳 `sha256` + `--mod-status` 报漂移；`--status` 增 `mod_version` 字段 |
| 端口文件被复用/残留 | 服务异常退出没删 `server.port` | mod 连到别人的端口 | 沿用现网"端口归属校验"，不信任文件存在本身 |
| 卸载残留 | `uninstall.ps1` 忘加守卫 | 用户宿主里永久留一个我们写的 mod | I-6 守卫 + 回归用例（断言只删 `ccq-gauge/`，且不动同目录其它文件） |
| 官方面被误当读数条 | 一名一段 + ANSI 被剥 + 1.5 s 延迟 | 多指标塞不进去 | 明确定位：`setStatus` 只做"mod 活着"一行 |

## 5. 验证矩阵

| 阶段 | 无人值守可验 | 必须用户真机 |
| --- | --- | --- |
| M-0 | 夹具页 `check_widget.py` 全绿 | — |
| M-1 | `--mod-status`、`test_mod_install.py`（新，含"不覆盖已有目录""卸载只删自己"） | 开一个新聊天看到状态行 |
| M-2 | `--status` 的 `inject_mode=mod`、`mod.log` 心跳 | **普通双击启动即有看板** + `__ccqProbe()` 回读 + `Ctrl+R` 后自恢复（截图） |
| M-3 | 连开 5 会话后定时器计数零增长、无重复胶囊（**出厂前已由 `tools/check_mod_carrier.mjs` 无人值守证明**，见 §9.4） | 屏上无重影（用户对瞬态瑕疵敏感，必须截图确认） |
| M-4 | `/api/live` 的 `rates.basis` 由 `none`→`active_span`；`usage_records` 增量；`--status` 的 `mod.rows`；载体夹具 59 条 | 两轮真实对话后读数条上 `rate` 出 tok/s；`mod.log` 的 `USAGE_SHAPE keys=` 是否与我们读的字段名一致 |
| M-5 | `--status` 三态 + 全量回归（Python 161 项 + 夹具 + 垫片） | 日常使用一周无退化 |

## 6. 未决问题（评审时要拍）

1. **mod 的可见性**：`cmd mods list` 会把 `ccq-gauge` 列成一条用户 mod。要不要顺带提供 `/quota`
   （`cmd.addCommand`，桌面端 `runModCommand` 已实测可用，但要求先开一个聊天）？
2. **凭证边界**：mod 只 loopback 取服务，**不读** `~/.commandcode/auth.json`。若将来要 mod 直连
   `api.commandcode.ai`，那是新的权限决定，须单独批准。
3. **面板（Web dashboard）**：记忆里"面板对齐"这个未开工大项与本方案的关系 —— 面板走不走同一条 mod
   投递（多窗口）？默认**不扩**，M-2 只认 `type==="window"` 的第一个窗口。
4. **M-6 的时间点**：多久无退化才算"可以把 CDP 降级为纯应急"。

---

## 7. M-0 / M-1 实施记录（2026-10-15）

### 7.1 实施中修正的两处方案假设

1. **payload 不需要外层守卫**。`app/web/widget.js:35-51` 自带守卫：同版本且节点在 ⇒ 直接 return；
   否则**先 `__ccqDispose()` 接管再建**。所以 `build/mod/payload.js` 就是 `widget.js` 的
   **逐字节副本**（`app/mod_install.build_mod` 里做了字节断言），I-1 因此从"同一份逻辑"升级成"同一串字节"。
   原方案 M-1 写的"`guarded_source` 复用"作废——那层包装只在 CDP 腿上有意义（它带 origin 判定，
   因为 `inject.py` 要遍历页面；mod 直接挑窗口，不需要）。
2. **版本号不再手抄**。`mod_install.widget_version()` 从 `widget.js` 里正则读 `const VERSION`，
   而不是像 `inject.py:26` 那样再写死一份常量 —— 那个常量与磁盘源码不一致时，
   表现为"看板反复重挂 + 派生指标消失"（2026-10-13 实发过），mod 侧不再复制这个坑。

### 7.2 做了什么

- `app/mod_install.py`：`build_mod / install / uninstall / status`。所有权判据 = 目录里有没有**我们的**
  `manifest.json`；不是我们建的目录一律**拒绝、不改名、不删**（比 `launch_shortcut` 的"备份后改写"更严，
  因为那是用户自己的 mod 目录）。卸载只删 `ccq-gauge/` 一个目录，**绝不碰** `~/.commandcode/mods/` 本身。
- `mod/index.ts`：M-1 载体 = 只做心跳与选主（进程内 `globalThis` + 跨进程 `mod.lock`，10 分钟陈旧可接管），
  **零定时器、零 DOM 写入**，日志 `mod.log` 超 256 KB 自我截断（写在用户宿主进程里，泄漏算在他们头上）。
  只有 leader 写 `setStatus`，因为实测"一名一段、后写覆盖"。
- `entry.py`：`--install-mod / --uninstall-mod / --mod-status` 三个互斥开关。
- `install.ps1 -WithMod`（默认关）、`uninstall.ps1` 新增 mod 移除步骤；两个脚本 `PSParser` 解析 0 错。
- `tests/test_mod_install.py` 14 条：字节一致、版本戳、foreign-dir 拒绝且原样保留、重装报 previous_version、
  卸载保留兄弟 mod、漂移可报（`reason:"drift"`）、以及**用 Node 对 `mod/index.ts` 做语法检查**
  （语法错误的唯一现场表现是用户宿主里冒一条 info 行，太贵，必须在出厂前挡住）。

### 7.3 效果验证

- 单元：**215 项，1 红**。该红为**既有缺陷、非本轮引入**：`tests/test_credentials.py:149`
  读到了本机真实的 `~/.commandcode/auth.json` ⇒ `credential_mode` 报 `api_key` 而非 `browser`。
  判据：把 `HOME`/`USERPROFILE` 指到空目录后 **8/8 全绿**，且该文件不引用本轮任何改动模块。
  **未修**（越界）：修法是在 `setUp` 里把 home 也隔离进临时目录。
- 夹具真浏览器：**21/21 全绿**，含 M-0 新增三条 ——
  `guard: re-injecting the build that is already up mounts nothing new`（同版本重投必须完全空转，
  节点对象 identity 不变）、`guard: a newer build takes the row over…`（异版本接管后 `copies=1 /
  ownsNode=true / version=999.1`）、`guard: after the takeover exactly one painter is left on the row`
  （唤醒窗口逼旧闭包重绘，成员序列仍精确、`dots=1`）。
- CLI：`--mod-status` 在真机返回 `installed=false / others=["ccq-probe.ts"]`，
  且**没有**把探针认作自己的目录，也没有往真实 `~/.commandcode/mods/` 写任何东西。

- **M-1 真机验收通过（2026-10-15）**：`--install-mod` 装完后，用户**重启宿主两次**，
  `mod.log` 各落一条 `LOAD mod=ccq-gauge v=19 inst=<pid>#1 inproc_leader=true file_leader=true
  payload=78791B sha256:f95762ef4de3 cwd=…`，屏上出现 `CCQ v19 · mod 已加载`（用户："小字加载很稳定，也很快"）。
  **宿主进程内自报的 payload sha256 前缀与仓库 `app/web/widget.js` 逐字节一致** ⇒ I-1 的"同一串字节"
  在用户机器上闭环。探针 `ccq-probe.ts` 同时自我了结，`~/.commandcode/mods/` 现在只剩 `ccq-gauge/`。
- **⚠️ 真机暴露的缺陷（属 M-3 范围，未修）**：两次启动的 pid 不同（3732 → 7392），第二条 LOAD 仍报
  `file_leader=true` —— 因为 `mod/index.ts` 的接管判据只看"锁里的 pid 不是我 + 时间戳没过期"，
  **不检查前任持有者是否还活着** ⇒ 跨进程互斥实际不成立（两个宿主真同时存在时会都自认 leader）。
  进程内 `globalThis` 选主是真有效的（探针实测同 pid 内 8 实例），而宿主本身有
  `requestSingleInstanceLock` ⇒ 今天没有实害，但 M-3 必须改成**心跳新鲜度**判据。
  注意**不要用 `os.kill(pid, 0)` 做存活探测**：Windows 下 Python 的 `os.kill` 走 `TerminateProcess`，
  信号 0 也会**杀掉**目标进程（见 [[windows-powershell-native-call-pitfalls]]）。

### 7.4 待做（本轮明确没做）

- **红绿对照已取两条，缺一条**：变异体 2（删同版本早退）精确把 `guard: re-injecting…` 弄红
  （`{"same": false}`，其余 20 条全绿）；变异体 3（只掐异版本接管）精确把 `guard: a newer build…` 弄红
  （`{"rebuilt": false, "version":"19"}`）。**第三条断言（接管后唤醒仍只有一个绘制者）未被单独证红**：
  能让它红的变异体（`dispose` 调了但不摘 resize 监听）会同时把既有 `painter:` 一起弄红，两者同源。
  另：变异体 1（删整个 dispose 块）在*既有*的 `REINJECT` 步就把页面写死（两闭包互相重绘，
  连读 `MEMBERSHIP` 都 CDP 超时）——它证的是 dispose 块承重与既有断言有牙齿，**不能归因到新断言**。
- M-2 注入腿、M-3 选主修正（见上）、M-4 `usage_records` 写入方，均未开始。
  （后续轮次进度：M-2 见 §8，M-3 见 §9；M-4 仍无写入方 —— `rates.basis` 实测仍为 `none`、
  `usage_records` 0 行，截至 2026-10-15。）
  **2026-10-18 更新：M-4 已写入产品代码**（`cmd.on` 观测每请求 → `POST /api/usage/local`，见 §3 M-4）。
  上面那句"实测仍为 none"到当天为止仍成立，因为**新载体要宿主重启才装载**，尚未做那一格真机验证。
  缓存命中率**不在** M-4 的收益里：`hit_rate_pct` 取自 `usage_buckets`，而桶只有浏览器 Cookie 那条
  图表同步会写；本地记录若也去写桶，会与上游同 `(model, time_bucket)` 主键互相覆盖 ⇒ 故意不做。
  **同日补记**：不做的仍是"写桶"。读数条的这颗胶囊不再等桶——桶为空时服务改从
  `conversation_usage` 重算 `cache_read / (input + cache_read)`（本机实测 49.2%），今日无记录退到
  近 7 天，来源与窗口由 `rates.cache_basis` / `cache_window` 说清并写进悬停提示。
- `mod/index.ts` 的 `dirOfHere()` 已随真机加载验证可用（`payload=78791B` 读到了），
  但**多窗口宿主**（若将来存在）与 `cwd` 为安装目录时的路径解析仍未单独覆盖。

## 8. M-2 实施记录（2026-10-15）

### 8.1 三条腿的分工

- **服务侧新增 `GET /api/payload`**（`server.py`）：直接返回 `inject.build_payload(service)`。
  载体 mod 轮询它而不是 `/api/live` ⇒ **widget 载荷形状只有一个作者**，
  不会像手抄版本常量那样在两处漂移。
  **2026-10-18 载荷多一个 `conversations` 映射**（`{会话 id: {tokens, requests}}`，只放数值，
  限最近 `CONVERSATION_PUSH_LIMIT=200` 场，实测本机 62 场时 1084 B → 5603 B）：
  宿主的 `sessionStats.tokens` 只覆盖本进程看见的调用（点开老对话会回 0），而转录侧重算的总量才是
  整场对话的账，页面又发不出请求（宿主 CSP `connect-src 'self'`）⇒ 只能由这条腿推进去。
  仍然只有一个作者：加字段改 `build_payload()`，载体一行不用动（它推的是整份 JSON）。
  **2026-10-19 每行再补 `out` / `active_ms` / `cost`**（载体掐表的每请求时长与转录的每场费用）：
  `吞吐` 与 `请求数` 与 `对话费用` 三颗胶囊因此读得到"这一场自己的数"，且这些行**无回看窗**，
  服务重启、对话闲置多久都不掉；一场没被掐表时 `吞吐` 才退回整本留存（`rates.window_ms=0`）。
- **mod 侧两条腿**（`mod/index.ts`）：leader 独占，`pickWindow()` 只认 `type==="window"` 且未销毁的窗口；
  注入 `payload.js`（自守卫，重复注入即空转）；`did-finish-load` 后把 `mounted` 置假 ⇒ 下个 tick 重注入
  （监听器按 webContents 用 `WeakSet` 去重，宿主内 `Ctrl+R` 后看板自己回来）；
  每 2.5 s（与 DevTools 腿同频）fetch `/api/payload` 后 `executeJavaScript(window.__ccqUpdate(…))`。
- **CDP 腿让位规则**（`watchdog.py`）：`claim_inject_lock()` 先看 `mod_carries_readout()`
  ——`mod.lock` 里 `push && alive && fresh(≤30s)` 三条同时成立才让位。
  **这是刻意的保守**：只挂载不推送的载体是降级态，为它停掉另一条腿就是把看板弄差而不是切换。
  `--status` 新增 `carrier: mod|cdp|none` 与 `mod{}` 块（`inject_mode` 原义不变，仍指 DevTools 锁）。

### 8.2 失败语义（分开计数，绝不混）

- `pageFailures`（`executeJavaScript` 抛错，页面真没了）>4 次 ⇒ `stop()`：清定时器、
  把 `push/injected` 写成 false ⇒ CDP 腿重新可用。**只有这一种算故障。**
- `pushFailures`（服务没开）⇒ **只记录，永不停载体**：用户不启服务是常态，此时看板仍显示宿主自取数据。
  首轮与每 120 轮才写一行，避免刷屏。
- `setStatus` **只在文本变化时调用**：每次调用都会推一帧 IPC 让宿主重绘那行小字，
  所以文本里不放时钟（M-1 版曾带时间，已去掉）。

### 8.3 验证

- 单元 **222 项全绿**（隔离 `HOME` 跑；那条凭据红见 §7.3）。新增 7 项：
  载体让位/不让位/过期让位、`carrier` 三态、`build_payload` 的 8 个键与版本戳、
  **包装后 payload 仍过 `node --check`**（`try{…}catch{}` 是 mod 加的，语法坏了只会在你宿主里现形）、
  **端口双写漂移检测**（TS 的 `SERVICE_PORT` 必须等于 `entry.py --port` 默认值）。
- 夹具 21/21 未重跑（`widget.js` 一个字节没动，`payload_sha256` 与 §7.3 同值 `f95762ef…`）。
- **真机验收待做**（本轮尚未执行，判据见 §8.5）。

### 8.4 已知顺序缺陷（M-5 必须处理）

让位判定发生在 `claim_inject_lock()` **那一刻**。若服务先启动、mod 还没推上数据，
CDP 腿会照常拿到 `inject.lock`；之后 mod 变成 push-capable，但那一腿不会回头复查。
今天无实害（无调试端口时它本来就 attach 不上），但 M-5 把 mod 设为默认时，
必须让持有者周期性复查 `mod_carries_readout()` 并主动交锁。

### 8.5 真机验收步骤（M-2）

1. **完全退出 Command Code 再普通双击启动**（不带任何参数）。必须重启：
   M-1 的实例已在该进程里当选 leader，`globalThis` 名额不会换手，新代码不会成为 leader。
2. 开一个新聊天 ⇒ 输入框上方应出现**完整读数条**，下方官方小字应为 `CCQ v19 · 仅宿主数据`。
3. 启动本地服务（当时是 `start-readout.ps1`；**2026-10-16 起这条脚本已删**，改用
   `open-panel.ps1 -BackendOnly`，或双击 `CommandCodeQuota.exe`；源码侧也可 `pythonw entry.py --serve`）
   ⇒ 官方小字翻成 `CCQ v19 · 服务在推`，
   服务侧胶囊（burn/cache/rate/requests/tokens/cost/avg 与月份分母）出值。
4. 宿主里 `Ctrl+R` 刷新 ⇒ 读数条应在一个 tick（2.5 s）内自己回来。
5. 回读判据：`mod.log` 应有 `LOAD … leader=true` 与 `INJECT ok`；`mod.lock` 的 `push` 随服务在否翻转；
   `entry.py --status` 的 `carrier` 应为 `mod`。
6. 撤销：`entry.py --uninstall-mod`（只删 `~/.commandcode/mods/ccq-gauge/`），重启宿主即回到今天形态。

### 8.6 真机首验结果（2026-10-15，用户截图 + 日志）

**通过的部分**：`mod.log` 依次出现 `LOAD … leader=true` → `INJECT ok` → 用户按 `Ctrl+R` 后
`NAVIGATION … -> 下个 tick 重新注入` → 再次 `INJECT ok`；屏上读数条完整
（`5h 0/3 · Week 5.75/6 · Month 5.75/10 · Burn 0.00 cr/h · Cost $5.75`，月份分母 10 来自服务套餐 ⇒ 推送链是通的）。
`--status` 判 `carrier: mod`。**零调试端口下挂载成功**（注：本机快捷方式仍带着 S1 加的端口参数，
所以"完全无端口"要等 `--uninstall-shortcut` 之后再复验一次）。

**当场暴露并修掉的三个**：

1. **状态行刷新后消失**（用户报的第一条）。**上一轮给的病因是错的**：我判成"边沿触发，新渲染层收不到历史"，
   并据此加了"清空再重发"。真读宿主实现后推翻：`subscribeModStatus(listener)` 在订阅时**立刻重放**
   `activeModHost?.statusSegments()`（`harness/dist/index.js:16643-16653`），是**电平触发**；
   而 `statusSegments` 是**每个 mod host 各一份**（`:16558`），`setActiveModHost()` 每次都会
   `publishModStatus(host?.statusSegments())`（`:16628-16631`）——**每开一个新聊天就有一个新 host 变成 active**。
   我却规定"只有 leader 写状态"，而 leader 是**第一个**实例 ⇒ 新 host 的段是空的 ⇒ 行消失；
   我那次"清空重发"写在**非 active 的 host** 上，所以完全无效（日志里 `NAVIGATION` 与 `INJECT ok` 都在，
   行却还是空的——这正是"日志全绿而屏上零效果"的教科书样本）。
   **正解**：**每个实例都写状态行**（文本取自 `globalThis` 上的共享状态，leader 负责更新它），
   leader 仍独占定时器/注入/推送。附带把 `setStatus` 的静默 `catch` 改成落盘日志——
   它曾让一次失败的写入看起来像一次成功的。
2. **单位 bug：`at` 是 epoch 毫秒，Python 按 epoch 秒比** ⇒ `age ≈ -1.79e12` ⇒ `fresh` **恒真**，
   过期保护实际失效（今天靠 `alive` 兜住了才没出错）。更难看的是**我的测试也用秒写戳，于是全绿全错**。
   修法：`MOD_STALE_MS`，两侧都用毫秒，并加 `0 <= age_ms` 排除未来戳；
   新增 `test_freshness_is_measured_in_the_units_the_carrier_stamps`（按旧实现必红）。
3. **§8.4 预言的顺序缺陷当场出现并被 §8.2 的新检查解决**：我重启服务时旧服务刚死，mod 短暂写
   `push:false`，新服务合法拿到 `inject.lock`；几秒后 mod 恢复推送，`serve()` 的周期性
   `carrier_is_carrying()`（每 4 轮一次，省掉每 2.5 s 一次进程枚举）把它交还 ⇒ 终态
   `carrier: mod` 且 `inject_pid: 0`。**两条腿同时驱动一块板子的情形没有出现。**

### 8.7 让位开关的测试卫生

`WidgetInjector.__init__(yield_to_carrier=False)` 默认关，只有 `start_injection()`（生产接线）打开。
**Why**：若默认开，`tests/test_inject.py:503` 那类直接调 `serve()` 的用例，其行为会取决于
**开发者机器上此刻有没有 mod 在推** —— 与 §7.3 那条凭据红同一类病，别再犯。

### 7.5 commit

- `1c8a196` `[feat] Build the mod carrier the host loads itself, without a debug port`（M-0 + M-1 全部产物）。
- 回滚点：`8dae513`（本轮开工前的干净树）。`git reset --hard 8dae513` 即回到方案已定、代码未动的状态。
- 前置事实结清在 `f6eda8b`（探针 + `docs/DESIGN.md` §1 改判）。

---

## 9. M-3 实施记录（2026-10-15）

### 9.1 根因：§7.3 那条缺陷选错了身份字段，而 M-2 把它整个丢了

1. M-1 版判据写的是"锁里的 pid 不是我 + 时间戳没过期"。**pid 不是身份**，它只说明"哪个进程写过这条记录"：
   同进程内上一任遗留的记录会被误认成别人的，而真正别人的记录在被盖写后会被误认成自己的。
   这条不是读代码读出来的，是夹具（`tools/check_mod_carrier.mjs`）模拟两个进程时**自己现形**的：
   前任的迟到心跳把 `pid` 字段盖成了当时观察到的值，于是"接手"断言红。
2. 更要紧的一条：**M-2 重写载体时把跨进程判据整体丢掉了**（只剩进程内 `globalThis` 选主）。
   §7.3 记的是"M-1 有 file_leader 但不看存活"，实施时若只"修存活"就会漏掉"今天根本没有存活判据"。
   直读 `mod/index.ts` 才确认：认领写锁、让位、接管三件事一件都不在。

### 9.2 落地的语义（六条，`mod/index.ts`）

1. **认领（claim）**＝原子 rename 写 `{pid, token, at, version, carrier:true, push, injected}`，随后
   **读回确认** `token` 是自己的。两个进程同一瞬间起时，输的那个让位。`O_EXCL` 弃用：它表达不了
   "接管一把被人占着但已陈旧的锁"（要接管就得删+建，删建有竞态）。
2. **让位判据**＝`carrier && token 不是我的 && 0 ≤ now - at ≤ CARRIER_STALE_MS(30s)`。
   未来戳一律视为不可信（与 Python 侧 `0 <= age_ms` 同一条）。
   **绝不做 pid 存活探测**：Windows 上 `process.kill(pid, 0)` / Python `os.kill(pid, 0)` 都会**杀掉**目标。
   `CARRIER_STALE_MS` 与 `watchdog.MOD_STALE_MS` 双写，由测试钉相等（同 `SERVICE_PORT` 那一类缺陷）。
3. **让位进程只留一个 10 s 重试定时器**：零注入、零轮询、零页面写入，且不碰别人的戳。
4. **退出交还**：`electron.app.once("will-quit", releaseClaim)` 删掉**自己的**戳（token 匹配才删）。
5. **`carrier` 与 `push` 分家**：`NO_ELECTRON` 与 `stop()`（页面连续失败 / 窗口没了）写 `carrier:false`。
   语义＝"mod 在，但没在承载" ⇒ 别的进程和 CDP 腿都不该为它让位；`--status` 的 `mod{}` 块新增该字段。
6. **`startCarrier()` 全量 catch（`CARRIER_FAILED`）并交还认领**：让位重试是从定时器里进载体的，
   一次未捕获异常直接落在**用户宿主的主进程**上（M-1 那条风险行的同形事故，只是换了腿）。

### 9.3 差点埋进去的回退：让位=零定时器

最初实现是"让位就直接 `return`，零资源"，资源上最干净。但它有一个致命窗口：
**用户重启宿主**。上一任的戳在退出瞬间仍然是新鲜的（≤30 s），新进程看见就永久让位 ⇒
看板不再出现，而且没有任何一条腿会补（M-5 之后 CDP 已让位，连兜底都没有）。
本机今天两次重启的间隔就是几秒，属于**必然命中**而不是边角。
⇒ 让位必须带重试；正常退出走 `will-quit` 交还，使重启不等 30 s；崩溃走"30 s 陈旧 + 重试"自愈。
夹具里 `a restart right after a clean quit is not blocked` 与
`a carrier that died without handing back is replaced` 两条就是钉这一对场景的。

### 9.4 效果验证

- **无人值守夹具 26 条全绿**（`node tools/check_mod_carrier.mjs`，约 9 s，全部产物在临时目录、
  `LOCALAPPDATA` 被重定向，绝不写用户真实的 `%LOCALAPPDATA%\CommandCodeQuota\`）：
  - 一个进程 5 个会话 ⇒ **1 个定时器**；每 tick 恰 1 次 fetch + 1 次页面写入（不随会话数翻倍）；
    5 个会话各自都写状态行；`nav hook` 每窗口只挂 1 次。
  - 第二个进程 ⇒ 只多 **1 个重试定时器**，零 fetch、零页面写入，前任的戳一字未动，屏上文案是
    `另一宿主实例在承载`，日志落 `STAND-DOWN … 原因=pid <前任> 的认领仍新鲜`。
  - 陈旧戳 / 未来戳 / 垃圾文件 / `carrier:false` 的新鲜戳 ⇒ 四种都判"没人在承载"并接手。
  - 崩溃不交还 ⇒ 重试后 `PROMOTE` 接手；干净退出 ⇒ `RELEASE`，随后重启立刻认领（不等 30 s）。
  - `payload.js` 读不到 ⇒ `CARRIER_FAILED` + 戳写成 `carrier:false`，异常不落宿主。
  - `mod.lock` 被占成目录（写不进）⇒ 不认领、不注入，且**只留 1 个 `.tmp`**（不然后每 tick 堆一个）。
  - 日志行数 ≤ 会话数×3；夹具自己启动的定时器**全部回收**。
- **变异体红绿对照 5 个**，各自精确咬住对应断言：pid 当身份（1 红）、忽略 `carrier` 位（1 红）、
  去掉重试（3 红）、去掉 `will-quit` 交还（3 红）、去掉 `startCarrier` 的 catch（夹具进程直接崩，
  等价于"异常落在用户宿主"）。
- Python 单元 **235 项全绿**（隔离 `HOME`/`USERPROFILE` 跑，§7.3 那条凭据红因此消失），新增 9 项，
  含双写常量钉与"不许用 pid 探活"的源码形状钉；无 `node` 时夹具用例自动 skip。
- **真机验收待做**，步骤见 9.5。

### 9.5 真机验收步骤（M-3，用户操作）

1. `entry.py --install-mod`（**本轮已执行**，装机条目 sha256 与仓库 `mod/index.ts` 一致）。
2. 完全退出 Command Code，再普通双击启动（不带任何参数）。必须重启：旧代码的实例还在那个进程里当选 leader。
3. **连开 5 个新聊天** ⇒ 读数条只应有一条，无重影、无重复胶囊（截图，判据 P-10/§8.6 同源）。
4. 输入框下方官方小字应为 `CCQ v19 · 服务在推`（服务起着）或 `… · 仅宿主数据`（服务没起）。
5. 回读判据：`%LOCALAPPDATA%\CommandCodeQuota\mod.log` 里 **1 条** `LOAD … leader=true carrier=claimed`
   + **4 条** `SLAVE`；`mod.lock` 的 `token` 形如 `<宿主 pid>#1`、`carrier:true`；
   `entry.py --status` 的 `carrier` 为 `mod`、`mod.age_seconds` 在几秒内。
6. 撤销：`entry.py --uninstall-mod`（只删 `~/.commandcode/mods/ccq-gauge/`）。

### 9.6 commit

- `9cf94ae` `[feat] One carrier per machine, not one per chat`（M-3 全部代码 + 夹具 + 9 条单元）。
- 回滚点：`937b0a7`（M-3 开工前的干净树）。

---

## 10. 真机反馈：新会话冻结 / 闪窗 / 小字变慢（2026-10-15，M-3 装机后）

### 10.1 症状与已取证据（全部只读，未重启宿主、未操控 UI）

用户报告：屏上**无重影、无重复胶囊**（M-3 的屏上判据通过）；但①创建新对话后程序冻结几秒、
②创建新对话弹出一个闪一下的小窗口、③小字上屏明显慢于 2.5 s。

| 取证项 | 实测 | 怎么取的 |
| --- | --- | --- |
| 我们的 mod 每会话成本 | 载入 1.1–2.1 ms + 工厂 2–4.6 ms（M-2 版 1.2–2.1 / 2.4–3.9；**空 mod 基线 0.7–2.0 ms**） | 用宿主自带 jiti 2.7.0 以 `moduleCache:false` 复现 `harness:78694` 的每会话装载路径 |
| M-3 是否把它拖慢 | **否**（16 KB vs 9.7 KB，载入耗时同档） | 同一夹具对比 `937b0a7:mod/index.ts` |
| MCP 侧车遗留 | 无。`~/.commandcode/mcp.json`、`~/.commandcode/.mcp.json`、项目 `.mcp.json` 均不存在，`mods/` 里只有 `ccq-gauge` | 直读 |
| 宿主日志在建会话的三个时刻 | **0 行**（`%APPDATA%\Command Code\logs\main.log` 最后一条是 18:02:24 updater，而会话是 18:12/18:21/18:32 建的） | 直读 |
| 宿主会不会弹小窗 | 会。`unhandledRejection` → `showCrashDialog` → `dialog.showMessageBox`（`out/main/index.js:32487/32494/542`）；`uncaughtException` → `app.exit(1)`（`:32501/32529/32531`）。**程序没退出 ⇒ 若有弹窗，来源只能是不被 await 的 Promise 拒绝** | 直读宿主 |
| 宿主会不会为新会话开窗口 | 不会。全仓仅一处 `new BrowserWindow`（`:32579`，`show:false`），调用点是 app.ready / second-instance / activate / File▸New Window / `open-chat-window` IPC，**没有一条是"新建会话"** | 直读宿主 |
| 服务进程形态 | venv 的 `pythonw.exe` 壳**起的仍是控制台解释器**：pid 29180 `python.exe … entry.py --serve --inject` | CIM 直读（与 [[windows-powershell-native-call-pitfalls]] 里那条同形） |
| 我们的探针 spawn 是否隐藏窗口 | 否。`windowsHide` 在本解释器**只对 `shell=True` 生效**（`C:\Python\Python313\Lib\subprocess.py:1519-1521`），而 `_capture` 走 `shell=False` ⇒ 父进程没有控制台时，`tasklist`/`netstat`/`powershell` 各被赋予一个新控制台 = 闪一下的窗口 | 直读 stdlib + 本仓代码 |

### 10.2 判定

- **闪窗：是我们的**（服务侧探针 spawn）。它每 ~10 s 跑一次（`carrier_is_carrying()` →
  `pid_alive()` → `tasklist`），与"创建新对话"只是时间上的巧合。
- **`unhandledRejection` → 宿主弹窗：我们确实有一条真实逃逸路径**（`void tick()` 浮动 Promise，
  且 `pickWindow()` / `attachNavigationHook()` 在任何 try 之外）。已封堵。
- **冻结几秒：目前不能归因于插件**。我们每会话实测是毫秒级，转译路径连空 mod 都要付 ~1 ms，
  而宿主 `main.log` 在那三个时刻什么都没写。**缺的是你机器上的数**，不是更多的推理 ⇒ 见 10.4 指纹。
- **小字变慢**：与冻结同一件事的上游症状（同一条主线程），暂不单独立案。

### 10.3 当场修掉（每条都有夹具红绿）

1. `hidden_flags()`（`STARTF_USESHOWWINDOW + SW_HIDE` 与 `CREATE_NO_WINDOW`）接到 `_capture`
   与 `launch_shortcut._run` 上，单一实现；新增 `ConsoleHygieneTests` 钉住参数。
2. 载体 `tick()` 全程 guarded：`TICK_FAILED` 落盘、**连续 >4 次交权**（写 `carrier:false` ⇒ CDP 腿可接管），
   不再有可逃逸的浮动 Promise。夹具新增 `process.on("unhandledRejection")` 并断言**零逃逸**。
3. `attachNavigationHook` 改成**先挂监听、后记进 WeakSet**。原顺序下一次抛错会让该窗口被永久跳过：
   刷新后看板不再回来，而且失败计数永远不增长。**这条是夹具自己咬出来的**（修前红、修后绿）。
4. `loadElectron` 改 `createRequire` 优先：你机器上每次启动都有一条
   `IMPORT_ELECTRON_FAILED ENOENT …\Make-GitHub-Great-Again\electron`，ESM 那条路先从**无关仓库目录**
   往上爬才失败——白费一次目录遍历，还留一条吓人的日志。

### 10.4 现场计时指纹（不新增日志行数）

- `LOAD … factory_ms=` 与 `SLAVE … factory_ms=`：每会话本来就有这一行，只是多带一个数。
- `TICK_SLOW ms=`（>400 ms 才写）、`STAMP_SLOW ms=`（心跳落盘 >150 ms 才写）：
  同步文件写落在宿主主线程上，本身就是冻结候选，所以慢例必须可见。

### 10.5 待做：区分"插件 vs 程序"的决定性实验（你操作，我读数据）

1. 完全退出宿主再普通启动（新载体已装机）⇒ 连开 5 个会话，**注意闪窗是否还在**。
   还在 ⇒ 不是我们的探针；没了 ⇒ 已解决。
2. 我读 `mod.log` 的 `factory_ms=` 分布：若都在几十毫秒内，插件侧清白，冻结归宿主。
3. 要量化宿主自己的卡顿，用它内置的探针（不需要我们改任何东西）：
   `powershell -NoProfile -Command "$env:COMMANDCODE_DESKTOP_PERF='1'; Start-Process 'D:\Program Files\Command Code\Command Code.exe'"`
   启动后连开几个会话，我读 `logs/main.log` 里的 `lagMs` 事件循环延迟环
   （宿主 `:17885` 读该开关，`:17892-17905` 是环本体）。

### 10.6 验证与 commit

- 夹具 **28 条全绿**；变异体三个各自咬死：监听前记账（1 红）、守卫重新抛出（**夹具进程直接崩**，
  即"拒绝逃逸"在宿主里的形态）、交权分支删掉（1 红）。
- Python 单元 **239 项全绿**（隔离 `HOME`/`USERPROFILE`）。
- commit：`f241b9a` `[fix] Stop the carrier from flashing consoles and leaking rejections into the host`。
  回滚点：`28279a4`（本轮取证与修复开工前）。

### 10.7 追加现场证据（同一晚，用户重启宿主之后）

- **`factory_ms` 在你机器上的实测分布：`0 / 1 / 1 / 1 / 1`，leader 那一跳 6 ms，`TICK_SLOW`/`STAMP_SLOW` 零条**
  ⇒ 载体在每个新会话里做的事是**毫秒级**，"每次开对话都在等插件"被现场数据否掉。
  同时验证到两处新行为真的生效：退出落 `RELEASE`、8 秒后重启**立即**认领（那个"快速重启被自己旧戳挡住"的窗口已闭合）；
  `IMPORT_ELECTRON_FAILED`（跨仓库目录爬升）不再出现。
- **冻结仍未归因**，因为 `factory_ms` 只覆盖我们自己的工厂，**不含宿主 jiti 读+转译我们文件的那一段**
  （`harness:78694` 每会话 `moduleCache:false` 重新转译）。实验室里那段是 1.1–2.1ms，
  但你机器上冷缓存 + 杀软实时扫描下的耗时没有测到 ⇒ 唯一能一刀切开的方法：**把 mod 临时改名，再开对话**。
- **闪窗：新加了一个免提权的取证工具** `tools/trace_console_spawns.ps1`（50ms 轮询进程创建，
  短命控制台程序与它的 `conhost.exe` 一起抓，并标出父进程：`HOST-CHILD` = Command Code 的子进程，
  `OUR-SERVICE` = 我们 `--serve --inject` 的子进程）。WMI 的 `Win32_ProcessStartTrace` 订阅在本机
  **Access denied**（需提权），所以走轮询。
- **180 秒被动基线（这段时间里没有开新会话）抓到的 202 条生成的-console 子进程**，父进程分布：
  `bash.exe`×82（Qoder CN 自己）、`WorkBuddy.exe`×12、`python.exe`×10、`powershell.exe`×10、
  `sandbox-cli.exe`×6、`node.exe`×6、`cmd.exe`×3、`impellerc.exe`×2、`cmake.exe`×2、S302 的 caddy×1，
  其中 **`conhost` 48 次**（`conhost.exe 0x4` 就是"闪一下的那个窗口"本体）。
  ⇒ **这台机器上每分钟都有别的程序在闪控制台窗口**；Command Code 的 4 个进程在该窗口期内**一个子进程都没生成**。
  但该窗口期内没有开新会话，所以这条**还不能**当作"开对话时宿主不 spawn"的证据 —— 必须让追踪器覆盖住开对话的瞬间。
- ⚠️ 观察期间的干扰项：**我自己的每次命令执行也会生成 `bash`+`conhost`**（上面 82 次 bash 大部分如此）。
  所以判断"闪窗是否还发生"时，要在我不跑命令的时间段里看。

### 10.8 待用户操作的判定实验（两条，二选一即可先做）

1. 先跑追踪器再开对话：
   `powershell -NoProfile -ExecutionPolicy Bypass -File tools\trace_console_spawns.ps1 -Seconds 90`
   启动后立刻开 2–3 个新对话（卡住/闪窗时记下秒数），结束后把 `%TEMP%\ccq-console-spawns.txt` 给我。
   判据：出现 `HOST-CHILD` ⇒ 是宿主在开对话时 spawn 外部程序（同时解释卡顿与闪窗）；
   出现 `OUR-SERVICE` ⇒ 是我们的服务探针（修复已在代码里，但**服务进程必须重启才生效**）；
   两种都没有 ⇒ 宿主没 spawn，闪窗来自别的程序，冻结要用宿主的 `COMMANDCODE_DESKTOP_PERF=1` 拿 `lagMs`。
2. 一刀切 A/B：把 `~/.commandcode/mods/ccq-gauge` 改名成 `ccq-gauge.off`，重启宿主开 3 个对话。
   不卡 ⇒ 开销确实在"宿主每会话装载 mod"这条路上（含它读+转译我们文件那段，我们可据此缩小载体）；
   仍卡 ⇒ 与插件无关，归宿主。之后改回名字即可。


---

## 11. 用户截图定案：那个"独立终端窗口"与"还在开端口"（2026-10-15 晚）

### 11.1 截图就是证据：窗口是我们的服务

窗口里打的是我们自己的横幅（`读数条注入已启动…` / `Command Code Quota: http://127.0.0.1:18927/` /
`Press Ctrl+C to stop.`）。根因是**这一份服务当年直接用 `.venv\Scripts\pythonw.exe` 起的**：
那是 PEP 733 重定向壳，会按 `pyvenv.cfg` 的 `executable` 重新执行**基座 `python.exe`（CONSOLE 子系统）**，
于是"隐藏窗口"被一个真控制台打穿（[[windows-powershell-native-call-pitfalls]] 第 14 条的现场复刻）。
`start-readout.ps1` 里 `Get-WindowlessPython`（读 `home=` 起基座 `pythonw.exe` + `PYTHONPATH`）早就是为此存在的，
**但当时没人走这个入口**。⇒ 这一条不需要改产品代码，需要的是**用受支持的入口把这一份服务重启一次**。

### 11.2 "目标程序还在开端口"是 `--status` 的措辞误导，不是事实

- 宿主命令行**没有** `--remote-debugging-port`（快捷方式也早已还原成 `missing-args`）；
- `%APPDATA%\Command Code\DevToolsActivePort` 里的 `10052` mtime 停在 **13:04**，宿主之后重启过 5 次都没再写它，
  且 `netstat` 里 **10052 无人监听**；
- 唯一在监听的是 **18927 = 我们自己的 loopback 服务**（设计如此，看板的服务侧数字走它）。

原 `status()` 把文件里的数字直接报成 `debug_port: 10052`，只靠旁边的 `port_owner_is_host: false` 说明
"这不是宿主的端口"——读起来就成了"还在开端口"。已改成：**只有"有人监听且监听者就是宿主"才报端口**，
残留值挪进 `debug_port_stale` 并如实标注。

### 11.3 我给现场添的乱，以及修好的判据

第一次执行 `-Restart` 时起成了**两份服务**：`/api/quit` 之后我用"端口是否空了"判"老实例是否退出"，
而 `HTTPServer` 允许 `SO_REUSEADDR`（两份可同时监听 18927），`Get-NetTCPConnection` 一旦返回空就把
"还在监听"谎报成"已释放"。后果正是本项目最忌讳的状态：**两条腿同时抢一块板子**。
处置：终止老实例（连同那个控制台窗口），新实例独占 18927；判据改成
**"那个 PID 从进程表消失"**（`Test-PidAlive` 用 `Get-Process`，不碰 CIM 与进程管理，
沿用 `test_service_starter_checks_the_lock_owner_before_starting` 那条守卫）。
复跑验证：`/api/quit` 确实能让服务自己退出（PID 34724 自行消失），新实例解释器为 `pythonw`（无窗口）。

⚠️ 同时踩过的另一条：**启动器不能接在管道后面**（`… | tail`）——它派生长驻子进程，
管道要等句柄释放，调用方就一直挂着（本次真的挂到超时被踢进后台）。要重定向到文件。

### 11.4 当前现场（写完这段时）

服务：仅 `pythonw` PID 29016 监听 18927；`--status` 报 `debug_port: 0 / debug_port_stale: 10052 /
port_owner_is_host: false`；**Command Code 未在运行**（宿主进程数 0）⇒ `mod.present: false`、`carrier: cdp`
都是正常态，宿主回来并由 mod 推上数据后 CDP 腿会自动交还。
**冻结与闪窗的判定实验（§10.8 两条）仍未执行**，等宿主下次开起来时做。

---

## 12. 闪窗定性完成、冻结改为可测量（2026-10-15 夜）

### 12.1 追踪器抓到的真凶（一次自相关运行，420 s，202 条生成事件）

```
21:57:33.583  cmd  parent=22088 (Command Code.exe)  C:\WINDOWS\system32\cmd.exe /c watchman --output-encoding=bser get-sockname   <== HOST-CHILD
21:57:38.460  CHAT-EVENT  SLAVE inst=22088#2 ... factory_ms=1
21:57:41.750  cmd  parent=22088 (Command Code.exe)  C:\WINDOWS\system32\cmd.exe /c watchman --output-encoding=bser get-sockname   <== HOST-CHILD
21:57:47.813  CHAT-EVENT  SLAVE inst=22088#3 ... factory_ms=1
```

- **闪窗 = 宿主**：每开一个会话，宿主起一次项目文件监视，`@parcel/watcher` 去探测 watchman 后端
  （`cmd.exe /c watchman … get-sockname`）。`cmd.exe` 是控制台程序 ⇒ 开窗；本机 **watchman 未安装**
  （`where.exe` 无、无进程）⇒ 探测必然失败但仍花 **106–138 ms**（实测三次）。
- 宿主侧入口：`out/main/index.js:20652` `startProjectWatch(webContents, projectPath, displayPath)`
  （0.1.55 上 `grep -n` 核实的行号；此处原来写的 `:711126` 是旧版本按字节偏移记下的，已作废），
  **受自带开关 `DISABLE_FILE_WATCHER=1` 控制**（`:20587` 定义、`:20656` 提前返回；`desktopFlagOn` 在 `:50`）。
- **插件侧清白**：同一批 `CHAT-EVENT` 里 `factory_ms=1`，整场追踪 `OUR-SERVICE` 只命中我自己的诊断 shell
  （已把匹配收紧成 `entry.py*--serve*`）。

### 12.2 我撤回一条夸大结论

上一条消息我说"`.venv` 不在宿主忽略清单里 ⇒ 每会话递归订阅这棵树 ⇒ 主线程被拖住几秒"。
量化后**站不住**：`.venv` 实测 **941 文件 / 113 目录**，全项目（除 `.git`、`.venv`）仅 106 文件；
这个量级的订阅撑不起"几秒"。忽略清单确实不含 `.venv`（`WATCH_IGNORED_DIRS` =
`.git,node_modules,dist,out,.next,.turbo,.cache,coverage,.DS_Store`）是事实，
但它**不是已证的冻结原因**。⇒ 冻结至今**没有数字**，只有用户体感。

### 12.3 于是把"数字"做进载体：`LOOP_STALL`

载体的 2.5 s 定时器就跑在宿主主进程里 —— **它晚到多久，就是主线程被堵住多久**。
`tick()` 开头比较与上一次 tick 的间隔，超过 `LOOP_STALL_MS = PUSH_INTERVAL_MS*2 + 500` 就落一行
`LOOP_STALL ms=… expected=2500 inst=…`，与 `SLAVE/LOAD` 落在同一个 `mod.log` 里 ⇒
"卡了几秒"与"是不是正好在开对话"从此可以直接读出来，不需要谁去回忆秒表。

夹具新增一条断言（用 `index.tiny.mts`：interval 60 ms ⇒ 阈值 620 ms，人为阻塞事件循环 900 ms 必须产生该行），
**29 条全绿**；Python **240 项全绿**；构建已装机（`ab73d78`，需重启宿主生效）。

### 12.4 下一步（等一次宿主重启）

1. 重启宿主 → 开 3–5 个对话 → 我读 `mod.log` 的 `LOOP_STALL` 与 `SLAVE` 时刻关系。
   有 `LOOP_STALL ms≈几千` 且紧跟 `SLAVE` ⇒ 冻结在宿主主线程，且能定位到"开对话那一刻"。
2. 交叉验证可用宿主自带开关：`COMMANDCODE_DESKTOP_PERF=1` 启动，读 `logs/main.log` 的 `lagMs` 环。
3. 闪窗的规避手段（择一，都不需要我们改代码）：
   `DISABLE_FILE_WATCHER=1` 启动宿主（连探测一起省掉，代价是宿主不再自动感知外部文件改动）；
   或安装 watchman（探测不再失败，但仍会开一次 `cmd` 窗）。

---

## 13. 冻结与闪窗结案：宿主的每会话文件监视（2026-10-16）

> **2026-10-16 三次修订（必读）**：本节把冻结归因到"`startProjectWatch` 的订阅/递归快照成本"，
> 该归因**已被实测排除**；紧接着我又把"冻结与闪窗同源、两个 `CMD_` 旗标消除了它"当成结案，
> 这一条**同样站不住**：那次 A/B 同时改了两个变量（旗标 + 我工装的负载），而隔离实例里
> 旗标一个都没带（`CMD_` 前缀的五个 `DISABLE_*` 全部未设置）、真实项目根挂在窗口上，
> 六格实测里渲染层最大只有 772ms、主进程 `LOOP_STALL` 全程 0。
> 完整数字、六格隔离实测、以及一条我自己撤回又撤回错的结论，都在
> [`CHAT-SWITCH-FREEZE.zh.md`](CHAT-SWITCH-FREEZE.zh.md) / [`CHAT-SWITCH-FREEZE.en.md`](CHAT-SWITCH-FREEZE.en.md)。
> 仍然成立的部分：载体侧清白（`factory_ms=0–1`）、忽略名单只挡顶层而嵌套 `node_modules` 与
> `.commandcode/` 都会被监视（行为学实测）、宿主会把 `core.fsmonitor` 写进用户的仓库、
> `get-sockname` 字符串只在 `watcher.node` 里。
> **2026-10-16 四次补充**：在用户**自己的实例**上去掉全部旗标（载体自报 `FLAGS … on=none`）复测新建路径，
> 普通根 214/42/42/41ms、最大根 WinWin（15,797 条）36/37ms；隔离实例补测**切换**路径
> （按磁盘转录大小选目标，13.1 MB 那条）也只有 261/222/242/175ms。
> **但同一台用户实例在 `on=none` 下确实记下了 `LOOP_STALL ms=7194`** ⇒ 冻结没有被否证，
> 被否证的只是"这些动作自身的成本等于冻结"；差异在实例状态而不在代码。
> 为此载体新增 `PAGE_SLOW`：把每次往页面写数据的往返时间落盘，等于从外面量渲染层答不上话多久，
> 不需要页面内仪表、不需要升版本、不需要用户配合。详见 `CHAT-SWITCH-FREEZE.zh.md` §6b/§6c。
> **2026-10-16 五次补充（~~根因已定位~~，本块已被下面的六次修订整体作废）**：带 `--inspect` 录宿主**主进程** CPU profile 得到
> `child_process.spawn` 自耗时 **15.5s / 50s（31%）**，同时普查到空闲状态下宿主 **57 次 git 子进程/分钟**，
> 而本机"造一个进程"要 **35–550ms**（健康 <30ms）。一次新建会话发出的 30–45 次 spawn 正好是 6.4–8.6 秒，
> 与 11/11 次"stall 尾部恰是新视图诞生"闭合。⇒ 与文件监视、索引、转录、内存换页、旗标、载体都无关；
> 唯一未定的是"本机造进程为什么这么贵"，两条 30 秒对照实验见 `CHAT-SWITCH-FREEZE.zh.md` §6d。
> **2026-10-16 六次修订：上面这条"五次补充"整体作废，根因未定位。** 它的两条支柱都被我自己的复测推翻了：
> (a) **35–550ms 是我的工装污染读数**——取样时段正是我在扫 40 万个文件、起隔离实例的时候；工装静默后复测
> p50=20ms / max 31ms，并发跑 6 次新建会话的 spawn 风暴期间也只有 18–26ms ⇒ 本机进程创建是**健康的**，
> "30–45 次 × 130–220ms ≈ 6.4–8.4 秒"的算术闭合两边都来自污染值，一并作废。
> (b) 那段 31% 的 profile **里一次 `LOOP_STALL` 都没有**，因此它只能证明"宿主空闲时确实每 60 秒起 57 个 git"
> （这条仍可报上游），不能证明 spawn 与冻结有因果。
> 现在能站住的只剩现象学：11/11 次 6.4–8.6 秒 stall 的尾巴都在新 `webContents` 诞生那一刻，
> 且发生在用户长跑实例、`FLAGS … on=none`。详见 `CHAT-SWITCH-FREEZE.zh.md` §5.5 / §6d。
> **2026-10-16 七次修订（用户实测"已完全不冻结"之后）**：把 28 条 `LOOP_STALL` 按所属宿主进程重排，
> 得到第一个**有触发的负结果**——用户在自己长跑实例（pid 31820，同一个 65 会话 profile）上
> **42 秒内连开 10 个视图、0 次 stall**（`factory_ms=0–1`），而当时我的工装已停 2 分钟；
> 对照 pid 3204 的 10 次 stall 全部落在我并发跑隔离实例 + 40 万条目录走树 + 250ms CIM 全表扫描的窗口。
> 六个各开 3–11 个视图的实例一次都没卡 ⇒ "新建视图"只是必要条件，不是开关。
> 同时作废另一句我写过的"**所有 stall 都在宿主重启后 15–70 秒内**"：同一实例里最晚一次距启动 **87.8 分钟**。
> **新的头号假设（未证）：系统级 I/O/CPU 争抢把宿主"每视图串行 await 主进程"的路径放大**；
> 分开它的 A/B（同实例、同 profile、只改负载）见 `CHAT-SWITCH-FREEZE.zh.md` §6e。
> **2026-10-16 八次修订（B/C 格跑完，用户选 B4 收手）**：负载由用户第一次手势点亮
> （`SLAVE inst=31820#12 → hammering now`），22:09:22→22:10:42 用户连开 **15 个视图**，
> `LOOP_STALL` **0**、`PAGE_SLOW` **0**；同期负载压到 CPU 27–68%、`Pages Input` 3,500–13,000/s、
> 宿主页错误率峰值 24,112/s（39 轮冷读、5,021 MB、147,696 次文件读 + 每 200ms WMI 全进程扫描）。
> ⇒ 这格**有效但判不死假设**：我造的负载比这台机器空闲时自己的峰值（磁盘忙 24%、页输入 118,978/s、
> 磁盘读 700 MB/s）还小，自变量没推进预测失效的区间。
> **最终状态：未定位、当前不复现、未修**；仪表（`FLAGS` / `LOOP_STALL` / `LOOP_IDLE` / `PAGE_SLOW`）
> 留在载体里，下次自然发生时自己留证据。详见 `CHAT-SWITCH-FREEZE.zh.md` §6f/§6g。

### 13.1 结论

~~**"开对话卡 7–8 秒"与"闪一下的窗口"同源，都在宿主自己的每会话文件监视路径上。**~~
**这条已在三次修订中作废**：隔离实例六格实测（一个旗标都没带、真实根）渲染层最大只有 772ms、主进程
`LOOP_STALL` 全程 0；历史 stall 时刻全部落在我工装在跑的时段（"以及宿主重启后 15–70 秒内"那半句
已由七次修订作废：最晚一次距该进程启动 87.8 分钟）。
仍然成立的下半句：**载体侧全程 0–6ms，与此无关**（`factory_ms=0–1`，`STAMP_SLOW`/`TICK_SLOW` 亦为 0）。
该路径的开关是 `CMD_DISABLE_FILE_WATCHER=1`（宿主读的是带 `CMD_` 前缀的环境变量，
`out/main/index.js` 的 `DESKTOP_ENV_PREFIX = "CMD_"`；裸名 `DISABLE_FILE_WATCHER` **无效**）。
"同源"到"具体哪一行代码"这一步**没有结案**：见上面修订块。

### 13.2 判据链（每一行都是实测，不是推断）

| 候选 | 实测 | 判定 |
| --- | --- | --- |
| 我们的载体 | `factory_ms=0–1`（leader 6ms），停窗内无 `TICK_SLOW` | 排除 |
| mod 的读+转译 | 1.1–2.1ms（宿主自带 jiti 2.7.0、`moduleCache:false` 复现） | 排除 |
| 目录枚举 / 转录解析 / git | 0.01–0.14s；103MB 全解析 1.37s；git 本地 0.04s、网络 1.2–1.5s | 全部排除（凑不出 7 秒整块） |
| 网络等待 | `LOOP_STALL` 的语义是**事件循环被同步占住**，promise 等待不会让它晚到 | 机制上排除 |
| 宿主的 `cmd /c watchman … get-sockname` | 每次开对话一条，106–138ms（实录见 §12.1）；本轮 8 次独立订阅未复现该探测，原因未定 | **闪窗**（量级 0.1 秒，与 7 秒无关） |
| 宿主的每会话文件监视（`startProjectWatch` → `@parcel/watcher`） | 关旗标后：3 个新会话 `LOOP_STALL` **0 次** ⇒ 冻结在这条路径上。**但订阅本身 1–69ms、15,797 条冷全树枚举 569ms**（宿主自己那份 `watcher.node`、原样参数、真实项目根实测） | 路径成立，**"订阅/快照成本"这一解释被排除**；归属见新文档 §6 |

### 13.3 一次作废的实验（记下来免得重演）

第一轮 A/B 我给的是 `DISABLE_FILE_WATCHER=1`，**前缀漏了** ⇒ 旗标从未生效 ⇒ 那轮"仍然卡 7 秒"
被错当成"文件监视已排除"。教训：**做开关类 A/B 必须带一条独立证据证明开关生效**，不能只看命令跑没跑。
第二条教训同轮付出：当时用的独立证据是"watchman 探测是否消失"，而隔离实例**旗标全开**时也测不到该探测
（见 `CHAT-SWITCH-FREEZE.zh.md` §5/§6），所以它作为见证同样不可靠。
现在改由载体自己作证：每个宿主进程启动时写一行 `FLAGS … on=<生效的开关>`（`mod/index.ts:83`），
读日志就知道那次启动到底带没带上，不依赖任何人的记忆或措辞。

### 13.4 副作用与后续

- 关掉文件监视后，宿主不再自动感知外部改动编辑器里/别处改的文件（需重开或手动刷新）。
  这是宿主的取舍，不是我们的功能缺失。
- **这个解法只活在环境变量里。** 旗标必须宿主**进程启动时**就在环境里，而宿主是用户自己双击起来的：
  下一次从快捷方式启动（或重启后登录自启）环境里没有它，冻结就回来了。
  我们的载体改不了这件事——mod 是宿主起来之后才被 jiti 读进来的，读不到也来不及设。
  mod 的 `Arguments` 字段也带不动环境变量（`.lnk` 没有"设置环境变量"这一项）。
  能持久的只有用户级环境变量：`setx CMD_DISABLE_FILE_WATCHER 1`（撤销 `reg delete "HKCU\Environment" /v CMD_DISABLE_FILE_WATCHER /f`）。
  它作用于该账户下**所有**程序，且**尚未执行**。**三次修订后不建议执行**：它关掉的是宿主感知外部改动的真实功能，
  而隔离实例实测表明"开着旗标也不卡"，所以买不到东西。
- 两个旗标（`FILE_WATCHER` / `FILE_INDEX`）是同时设的，**未二分**；但闪窗（=watchman 探测）随之一并消失，
  说明监视器旗标至少是闪窗的因，冻结同源的可能性最大。要精确到单个旗标，再做一次只带
  `CMD_DISABLE_FILE_WATCHER=1` 的重启即可。
- 载体里的 `LOOP_STALL` 计时保留：它就是这次的定案工具（用我们自己的定时器量宿主主线程被同步占住多久）。
- 值得给宿主提的 bug（措辞已按二次修订收紧）：渲染层新建会话时 `await` 的 `FILE_WATCH_START` 处理器在
  **主进程**里做两次递归订阅并把结果回给渲染层，实测每次建会话界面阻塞 6.5–8.6 秒——**阻塞时长实测，
  "出自在哪一行"未证**；另外 watchman 后端探测用未隐藏控制台的 `cmd.exe`，在没装 watchman 的机器上
  每次开对话闪一个窗口（106–138ms）。完整要点与复现数据见 `CHAT-SWITCH-FREEZE.zh.md` §8。

### 13.5 本轮附带修掉的（都已提交）

- `eb5e2c7` 血条两个"把缺失当测得值"的缺陷（`Number(null)=0` 假零 / `width:NaN%` 画成满格）；
  每 tick 的 `mod.lock` 写入改异步（实测曾占住宿主主线程 1.8 秒）。
- `7a75220` `c62e720` 端口不再允许两实例共享（`SO_REUSEADDR` 关掉）、服务自报 pid 与所推版本、
  `--status` 新增 `widget_drift`、starter 改问"谁在服务"而不是看 `inject_pid`。
- `fd4fef3` 追踪器升级为"抓宿主的全部子进程 + 把停窗行引到同一时间线"。

---

## 14. M-6 执行：宿主调试端口腿拆除（2026-10-16）

完整五要素记录在 `docs/DESIGN.md` §11（根因分析 / 修复计划 / 效果验证 / 本轮总结 / commit）。
这里只留 mod 视角必须知道的三件事：

1. **承载方只剩 mod**。`claim_inject_lock()`、`WidgetInjector`、`follow()`、`launch_host()`、
   `probe_host()` 与 `inject.lock`/`watchdog.lock` 一起删除；`--status` 不再有 `inject_mode`/
   `inject_pid`/`debug_port` 这些字段，`carrier` 只剩 `mod|none`。面板的后端段（2026-10-20 起
   整体搬到主面板「服务与插件」卡片，见 `docs/DESIGN.md` §14）原来那两行"宿主调试端口/已挂载页面"
   换成"读数条载体/载体心跳"；插件安装/重载/卸载与后端重启也在那张卡片里。
2. **§4 风险表第一行的缓解措施作废**。"createRequire("electron") 断供 ⇒ I-1 双通道自动退回 CDP"
   不再成立；断供时的动作是 `entry.py --install-mod` 重装，且 `--mod-status` 会报载荷与源码的
   sha256 漂移。这一条是本决策**主动接受的代价**，不是遗漏。
3. **让位语义变了**。以前"载体在推 ⇒ CDP 腿让位"；现在没有第二条腿可让，`mod.lock` 只剩
   "宿主内多实例选主"这一个用途（`docs/DESIGN.md` L-3/L-4）。让位进程带 10 s 重试那条（§9.3）不变。

入口收敛：`CommandCodeQuota.exe`（打包版；源码侧仍是 `open-panel.ps1`，内含唯一一份"确保后端"判定，`-BackendOnly` 给
`install.ps1` 复用，`-Restart` 换掉陈旧实例）。`quota-launch.cmd`、`start-readout.ps1`、`launch.ps1`、
`start_chrome.bat`、`start_server.bat`、`tools/start-widget.ps1` 全部删除。

## 15. 0.2.0 原生界面迁移实施记录（2026-12-06）

### 15.1 为什么整条腿换掉

Command Code 0.2.0 把 mod 宿主从 Electron 主进程移到了 **engine utility process**。静态取证
（随包 `@commandcode/harness` 的 `ModApi`、`createModUiBridge`、engine 启动链）显示：

- 该进程没有 `BrowserWindow`，`createRequire(import.meta.url)("electron")` 拿不到可求值的页面；
- 界面由 `cmd.ui.widget` / `cmd.ui.pane` / `cmd.ui.setStatus` 提供，元素是宿主自己的组件树；
- `cmd.ui.capabilities.surface/status` 是 getter，headless 下为 false，且 factory 可能早于 surface 订阅；
- `cmd.state`、`cmd.events`、surface 都是 per-host；`globalThis` 是同一进程内跨会话唯一的共享点；
- `cmd.on` 是 session-scoped，host rebind 会 dispose 监听并清空状态分段。

因此旧实现里的 `readFileSync(payload.js)` → `executeJavaScript` → 挂 DOM 全部失去执行环境。
继续在旧腿上打补丁没有落点，0.2.0 的交付改为原生界面。

### 15.2 新旧对照

| 0.1.x（历史） | 0.2.0（现行） |
| --- | --- |
| mod 跑在 Electron 主进程 | mod 跑在 engine utility process |
| `createRequire(...)("electron")` + `BrowserWindow` | 不引用 Electron；只用 `cmd.*` |
| 安装 `index.ts` + `payload.js` + `manifest.json` | 安装 `index.ts` + `package.json` + `manifest.json` |
| `payload.js` 是 `widget.js` 的副本，注入页面 | 不安装 `widget.js`；`widget.js` 只做浏览器预览 |
| 页面里插节点、MutationObserver 重挂 | 宿主绘制 widget/pane，`cmd.state.set` 触发重绘 |
| `injected` = 页面已写入 | `injected` = widget surface 已注册 |
| 按 `payload.version` 丢弃整份数据 | 不丢弃；字段形状检查 + 逐项降级 |
| 版本以 `widget.js` 的 `VERSION` 为准 | 安装版本以 `package.json.version`（`mod_version`）为准 |

### 15.3 安装物

`app/mod_install.py` 现在写三件套：

```text
~/.commandcode/mods/ccq-gauge/
├── index.ts        # 原生 mod 入口
├── package.json    # name/version/type/commandcode.mods: ["./index.ts"]
└── manifest.json   # name/version/native/widget_version/built_at/entry_sha256/package_sha256
```

- 入口与 package 先做 LF 规范化，再逐字节比较，保证"已安装 = git 里那份"。
- 升级时删除旧 `payload.js`；旧 manifest 只用 `payload_sha256` 也能认出来并接管，防止把历史安装
  当成外来目录拒绝。
- 同名但非本插件创建的目录仍然原样保留；其它 mod 一律不碰。
- `package.json` 的版本当前是 `0.2.0`，`manifest.widget_version` 只记录预览版本（如 22），两者不再混用。

### 15.4 界面

- **widget**：`placement:"above-editor"`、`isFullWidth:true`、三行，桌面目标 80 列。
  - 第一行：`5h` / `wk` / `mo` 进度条 + 百分比 + 重置倒计时；宽度不足时减少格数与列。
  - 第二行：`tok/s`、`cache`、`ctx`；宽时加 `5h burn`。
  - 第三行：本对话 `chat $cost / tokens / requests` + `svc ok|wait|down`。
  - 标签是 ASCII；`render({width})` 给的宽度可能小于 80，`fit()` 自行裁剪，不依赖宿主截断。
- **pane**：`id:"quota"`，标题 `CCQ · 额度与用量`，`box` 分节：额度、本对话、速率与缓存、服务。
  只读，不使用桌面不可聚焦的 `input/select`。
- **command**：`cmd.addCommand({name:"ccq", handler: () => cmd.ui.openPane("quota")})`。
- **status**：`CCQ 5h 67 wk 83 mo 55 · 38.7 t/s · live`；缺失值是 `—`，颜色只由数据状态决定。

界面注册在每个 host 的 factory 与每次 `onSessionStart` 都执行，active host 的那一份被绘制；
host rebind 会清掉状态分段，所以 `onSessionStart` 必须重发。factory 注册不等于“打开对话就加载”：
宿主在对话的 engine 会话启动（`turn.start`）时才创建会话并加载 mod，仅把一条历史对话显示出来
不会加载（2026-12-09 真机确认）。发出一条消息后工厂注册、三行出现，不需要第二条消息。若 factory
早于 surface 订阅，`watchSurface()` 用 500 ms 时钟重试最多 30 秒，`uiTick()` 每秒也会重试注册。
已经打开、仍跑安装前旧代码的对话不受新实例影响：完全退出并重启 Command Code 才会换成原生版本。
`/mods reload [name]` 只在 harness/TUI 生效；桌面版 `out/main` 未注册 `agent-reload-mods`
处理器，preload 的 `reloadMods` 是空挂的，不能作为桌面里的恢复路径。打开即见的场景由 §16 的
伴生 HUD 承担。

### 15.5 数据与生命周期

```text
/api/payload (2.5 s, 每进程一个 poller, 3 s timeout)
        ↓
globalThis.__ccqGaugeNative { rev, body, error, polledAt, hosts }
        ↓  每个 host 1 s tick：rev/error/本会话数字变化 → cmd.state.set("ccq.frame", sig)
widget render / pane render / setStatus
```

- **poller 按进程单飞**：engine 进程之间不共享 `globalThis`，所以不能做机器级单飞；同进程的多个会话
  共享一份快照，`rev` 自增。`cmd.events` 不能跨会话广播（per-host 总线），重绘靠 `cmd.state.set`。
- **`mod.lock` 只做健康心跳**：认领者写 `pid/token/at/version/native/surface/carrier/injected/push/rows`；
  失主每 10 秒重试，30 秒无心跳视为尸体可接管，进程退出前交还自己那把。
- **headless**：`cmd.ui.capabilities.surface/status` 为 false 时不注册界面、不 fetch、不写状态；
  M-4 的 `/api/usage/local` 仍照常上报。factory 首次探测可能早于 capability 变 true，所以
  `watchSurface()` 每 500 ms 只读一次 getter 重试，最多 30 秒；变 true 后启动 poller/ticker 并
  补发状态，超时后记 `HEADLESS` 并停表。`uiTick()` 每秒也会重试注册，防止 capability 在两次
  tick 之间翻转时漏掉。状态文本只有在 `cmd.ui.setStatus` 真正写入后才记入 `lastStatus`，否则
  capability 翻 true 时会被缓存挡住。
- **rebind**：`onSessionStart` 重绑 usage 监听（`cmd.on` 已被 dispose）、重注册 surface、重发状态；
  `onSessionEnd` 的 `replaced` 是切对话，不停 poller，只有 `reload`/`shutdown` 才停。
- **定时器**：用 `cmd.clock.every`（自动 unref，随 reload/dispose 清理），不用裸 `setInterval`。

### 15.6 健康与版本

- `mod.lock` 的 `injected` 现在表示"widget surface 已注册"；`surface` 写 `"native"`。
- `watchdog.mod_report()` 透传 `native`/`surface`；`service_health` 对 native 安装使用
  `mod_version`（`0.2.0`）比较，不再把 `payload.version`（`22`）与包版本相比。
- 面板「服务与插件」卡片在 native 安装时显示"原生插件"与包版本；安装/重载提示也读 `mod_version`。
- `--status` 的 `mod` 记录带 `native`/`surface`；`widget_drift` 仍只检查浏览器预览版本，
  不再影响原生数据。

### 15.7 验证

- `node tools/check_mod_native.mjs`：**43/43**。夹具加载真实 `mod/index.ts`，桩掉
  `cmd`/`fetch`/`clock`，断言三行 80 列、打开对话但未 run 时即注册、两个会话共享一个 poller、
  第二个进程接管锁、surface 晚到后启动、headless 不 fetch、usage 监听跨 rebind 仍然存在，
  以及焦点心跳带着宿主的 context 上报。
- `python -m unittest`：**392 OK**。`tests.test_mod_carrier` 25 条覆盖原生 claim/usage/headless；
  `tests.test_mod_install` 覆盖三件套、漂移与旧 `payload.js` 清理；`tests.test_service_health`
  覆盖 native 分支；`tests.test_focus` 覆盖 `/api/focus` 的合法 / 非法 / clear / 过期与 payload；
  `tests.test_hud` 覆盖窗口选项、定位、单实例、主题与启动参数。
- 旧夹具 `tools/check_mod_carrier.mjs` 已删除：它断言的是 `executeJavaScript` 注入路径。

### 15.8 与本文前 14 节的取代关系

- **§1 I-1 "一份 payload，两条投递"**：不再有 CDP 备用腿。现在是一份 payload 给原生界面，
  `widget.js` 只做浏览器预览，二者不共享运行时。
- **§2 架构图**：旧图的 `createRequire("electron")`、`payload.js`、`executeJavaScript` 全部作废；
  现行图见 §15.5。
- **M-2 实施记录**：只作为历史；端口发现、页面重注入、CSP 的那段不再适用于产品代码。
- **§14 的 `payload.js` sha256 校验**：升级时会删掉 `payload.js`，改用 `entry_sha256`/
  `package_sha256`。
- **M-4 用量上报**：原样保留，仍然是 `cmd.on("model_request_start"/"model_request_end")` →
  `POST /api/usage/local`；唯一变化是监听要在每次 rebind 后重绑。

### 15.9 真机验收

与 `docs/DESIGN.md` §22.7 同一张清单：`cmd mods list/inspect` 能看到 `ccq-gauge` 与版本
`0.2.0`；新对话出现三行与状态行；`/ccq` 打开 pane；停服务后 `svc down`、恢复后回 `ok`；
两个对话共享一个 poller；headless 不 fetch；80 列不超宽；重装后旧 `payload.js` 消失。
**2026-12-09 已确认**：发一条消息后三行出现，`mod.log` 有 `LOAD ... surface=native`、
`SESSION source=startup`、`POLL-RECOVERED`、`USAGE_POSTED`。**同日确认宿主限制**：mod 在
`turn.start` 才创建会话并加载，仅打开一条历史对话不会加载——原清单里“旧对话打开即显示且不用
先发消息”这一条不成立，改由 §16 的伴生 HUD 覆盖。其余条目仍需逐条复核；在逐条确认前，不得把
本轮写成完整“真机通过”。

---

## 16. 伴生 HUD 与焦点上报（2026-12-09）

### 16.1 为什么另起一个窗口

宿主的 mod 加载是会话级的：engine 在 `turn.start` 创建会话后才读取 mod。打开一条已经存在的
历史对话时，宿主只恢复转录并显示，不启动会话，因此读数条不会出现，直到用户再发一条消息。
这是宿主行为，不是 mod 的注册时序能绕过的（`watchSurface()` 重试只对已启动的 host 有效）。
“打开即见”只能由宿主之外的常驻窗口承担；HUD 仍然不碰 Command Code，也不复制额度计算。

### 16.2 形态、启动与位置

- **进程与页面**：`app/hud.py` 是独立 `pywebview` 进程，窗口加载服务同源的 `/hud.html`；
  页面每 2.5 秒轮询 `/api/payload` 与 `/api/theme`，不注册 JS bridge，也不直接访问磁盘。
- **窗口**：外层固定 `470×138`、不可缩放、`on_top=True`、保留标题栏作为拖动柄；通过
  `WS_EX_TOOLWINDOW` 不占任务栏，DWM 圆角；暗色主题时用
  `DWMWA_USE_IMMERSIVE_DARK_MODE` 把原生标题栏一起切暗。
- **位置**：默认放在 Command Code 主窗口右上角；host 不在时用工作区右上角。拖动后写入
  `%LOCALAPPDATA%\CommandCodeQuota\hud-position.json`；坐标是逻辑像素，跨 DPI 时按 scale 换算。
- **启动**：`entry.py --hud --port 18927`；冻结 exe 有同名早分支。`panel.main()` 在
  `open_window=True` 且服务可达时调用 `hud.ensure_running()`，所以双击 exe / `--panel` 都会
  带出 HUD。命名互斥量 `Local\CommandCodeQuotaHud` 保证单实例；再次启动只聚焦已有窗口。
  `COMMANDCODE_QUOTA_HUD=0` 关闭自动启动，`--hud` 仍可手动打开。
- **降级**：服务不可达时窗口最多等 15 秒并在 `hud.log` 留下原因；字段缺失显示 `—`，不写 `0`。

### 16.3 焦点契约：HUD 怎么知道“本对话”

只有 mod 进程能看到宿主当前聚焦的会话 id 和 `getContextUsage()`。契约分三处：

```text
mod  ──POST /api/focus {session_id, context:{tokens,window,percent}}──►  service（仅内存）
service ──GET /api/payload {..., focus:{session_id, context_*, at}}──►  HUD
HUD  ──payload.conversations[focus.session_id]──►  本对话费用
```

- mod 用进程级 `native.focusToken` 做本地仲裁：只有当前 claim 的实例每 20 秒发一次心跳；
  `run_start`、`onSessionStart`、`uiTick` 都会补发，避免切对话后空窗。会话结束且不是 `replaced`
  时发送 `{clear:true}`，HUD 立即回到 `—`。
- 服务端 `FOCUS_MAX_TOKENS` 截断异常 token 数；`percent` 缺失时用 `tokens/window` 补算；
  `FOCUS_STALE_MS=5*60_000` 后 `focus()` 返回 `None`，payload 里是 `null`。HUD 不复制过期时钟。
- 没有 focus 时 `ctx` 与 `本对话` 都是 `—`：这表示“宿主没报告”，不是 0，也不是新对话的默认值。

### 16.4 验证

- `tests/test_focus.py` 6 条：心跳进 payload、只用计数补算百分比、无 context 仍命名会话、
  非法 session 拒绝、clear、过期；`tests/test_hud.py` 18 条：页面同源、窗口选项、工具窗口、
  定位/缩放、单实例、关闭开关、base URL 探测、主题。
- `node tools/check_mod_native.mjs` 43/43：新增焦点 POST 断言，确认带 `session_id` 与
  `context.tokens/window/percent`。
- `python -m unittest` 392 OK。
- 真机：HUD 以 `1430,44 470×138` 打开，暗色标题栏生效；`POST /api/focus` 后
  `payload.focus` 可读，HUD 显示 `ctx 34%` 与 `本对话 $0.020`。**mod 侧焦点上报尚未在真机
  会话里看到 `FOCUS` 日志**（本轮只完成重装，需重启 Command Code 并发一条消息复核）；在确认前，
  真机 HUD 的 `ctx` 与本对话仍显示 `—` 属预期。
