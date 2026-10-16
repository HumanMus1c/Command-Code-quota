# Command Code 新建会话冻结：机制、实测数字与本轮撤回

对象：宿主 Command Code 0.1.55（`D:\Program Files\Command Code\resources\app\out\main\index.js`，
1,110,038 字节 / 33,006 行，落盘时间 2026-10-15 10:01）。英文版为 `FILE-WATCH-FREEZE.en.md`。
本文取代 `docs/MODS-INJECTION.md` §12–§13 里的三处表述，那三处已就地标注（见 §5）。其中一条是
**把我本轮刚写下的撤回再撤回**——这条也写在 §5，免得后来人以为它已经定案。

一句话判定：**"新建对话卡 6–8 秒"确实存在、确实由两个 `CMD_` 旗标消除；本轮用宿主自带的同一个原生模块、
同一套参数、同一批真实项目根，排除了"订阅与递归快照的成本"这一种解释。** 剩下的归属需要一次带调试端口的
宿主启动，协议在 §6。

---

## 1. 代码路径（行号已核实）

| 位置 | 事实 |
| --- | --- |
| `:22097` `registerFileWatchIpc` | 渲染层 IPC `FILE_WATCH_START` 的处理器里写的是 `const result = await startProjectWatch(...)` ⇒ **新建会话在等它** |
| `:20652` `startProjectWatch` | 每个 `webContents.id` 一条 watch；`:20656` `if (desktopFlagOn("DISABLE_FILE_WATCHER")) return` |
| `:20700` 起 | **两次原生订阅**：`subscribe(项目根, …, {ignore: IGNORED})`，再 `subscribeGitDir()` → `subscribe(项目根\.git, …)` |
| `:2637` `WATCH_IGNORED_DIRS` | `.git node_modules dist out build .next .turbo .cache coverage .DS_Store` —— **没有 `.commandcode`** |
| `:20847` `INDEX_SKIP` | 同一批名字，**额外含 `.commandcode`**（注释写明"宿主自己的会话数据，不是项目文件"） |
| `@parcel/watcher/wrapper.js` `normalizeOptions` | 非 glob 的字符串一律 `path.resolve(dir, value)` ⇒ 只变成"一个绝对路径" |
| `:20894` `indexDisabled()` | `DISABLE_FILE_INDEX` 挡的是消费 watcher 事件的那一层（`:21449` 起） |
| `:6207` `enableFastGitStatus` | 宿主会给每个项目根写 `core.fsmonitor=true` + `core.untrackedcache=true`；它只受 `DISABLE_GIT_FSMONITOR`（`:6205`）控制，**不受上面两个旗标控制** |
| `DESKTOP_ENV_PREFIX = "CMD_"`（`:42`） | 环境里必须写 `CMD_DISABLE_FILE_WATCHER`，裸名无效 |

## 2. 本轮实测数字

工装：`tools/measure_file_watch_cost.mjs` —— 用 `createRequire` 从宿主安装目录加载**它自己那份**
`@parcel/watcher` 2.6.0（`watcher.node`），传**宿主原样**的两个 ignore 数组，对四个真实项目根测量。
同一进程内跑一根 50ms 心跳，用来判断"这一步是否占住了 JS 线程"（心跳最大间隔 201ms）。

| 步骤 | antigrative-dashboard | Make-GitHub-Great-Again | MoePlayer | WinWin |
| --- | --- | --- | --- | --- |
| 递归全树条目数 | 723 | 7,862 | 5,726 | **15,797** |
| `realpath` | 1ms | 1ms | 1ms | 0ms |
| `subscribe(根)` | 69ms | 1ms | 1ms | 1ms |
| `subscribe(.git)` | 1ms | 1ms | 2ms | 1ms |
| 冷全树枚举 | 41ms | 372ms | 188ms | **569ms** |
| 热全树枚举 | 10ms | 61ms | 42ms | 90ms |
| `git status` | 134ms | 134ms | 168ms | 163ms |

另外单独测到：
- 8 次连续订阅（小目录）= 每次 **64–73ms**，恒定 ⇒ 这 65ms 是原生订阅的固定开销，不是一次性探测。
- **忽略名单的作用范围（行为学证明，不是读代码猜）**：用宿主的原样名单订阅一个含三种路径的临时夹具，
  然后各写一个文件，看哪些事件真的回到回调：
  `src` 1 条、**顶层 `node_modules` 0 条**、**嵌套 `packages/inner/node_modules` 2 条**、
  **`.commandcode/projects/…` 1 条**。⇒ 嵌套依赖目录与宿主自己的会话数据目录**都在被监视**；
  而 `.commandcode` 正是 agent 每跑一步都会写的地方。
- `writeSnapshot`（查询模式）**完全不应用 ignore**：三种传法返回的条目数一模一样。
  所以上表的"全树条目数"就是完整规模，不是过滤后的规模。
- `watcher.node` 里确实有字符串 `watchman --output-encoding=bser get-sockname`；`git.exe` 里 **0** 次出现。

## 3. 一次覆盖全子的现场追踪（420 秒，宿主 pid 27712）

`tools/trace_console_spawns.ps1`（升级后版本会抓宿主的**所有**子进程，不只是控制台宿主）。
窗口 01:50:40–01:57:38。

- 宿主的子进程：3 个自己的 Electron 辅助进程 + 5 个 `git.exe`；`cmd.exe` 里含 watchman 的 **0 个**。
- 全窗口进程名分布：conhost 143、bash 43、powershell 36、cmd 17、git 18、node 4、tasklist 3；
  那 17 个 `cmd.exe` 的父亲是 `python.exe` 与 `Qoder CN.exe`，**不是宿主**。
- **这段时间没有新建会话**：同窗口 `mod.log` 的 `CHAT-EVENT` 是 **0** 条（只有 17:57:08Z 一条
  `TICK_SLOW ms=705`）。⇒ 该窗口既不能证明也不能否证"每次新建会话一条 watchman 探测"，
  它只说明"这几个小时里宿主没起控制台子进程"。**用它去推翻 §12.1 的实录是错的**，本文原先就是这么写的。
- 回到 §12.1 那段实录（2026-10-15 21:57，宿主 pid 22088，父进程明确为 `Command Code.exe`，命令行
  `C:\WINDOWS\system32\cmd.exe /c watchman --output-encoding=bser get-sockname`）：探测落在
  `CHAT-EVENT` **前 4.9–6.1 秒**，而 4.9–6.1 秒正是用户报的无响应时长。这仍是本机现存最强的关联。

## 4. 新工具

| 工具 | 用途 |
| --- | --- |
| `tools/measure_file_watch_cost.mjs` | 上面全部数字的来源；含忽略名单行为学夹具。跑法见文件头 |
| `tools/probe_watchman_owner.ps1` | 判定 `cmd /c watchman …` 到底谁起的：分别单独跑原生订阅与 `git status`，用 CIM 采样 cmd.exe 子进程并标出父进程名 |
| `tools/trace_freeze_cdp.py` | 冻结归因的收尾工具：借宿主已开的调试端口给渲染层录一段 CPU profile，按函数自耗时排名并报告"最大单次采样间隔"（一次几秒的间隔＝线程被这一个调用占住） |

## 5. 本轮修正的三条（原文已在 `MODS-INJECTION.md` 就地标注）

1. **本轮一度撤回"宿主每会话起一条 `cmd /c watchman … get-sockname`，这就是闪窗的因"—— 该撤回作废，
   原结论保留。** 我拿 01:50–01:57 那次"0 个宿主 cmd 子进程"去否证它，但那段窗口里根本没有新建会话
   （`CHAT-EVENT` 0 条），所以它什么也没否证。§12.1 的实录（父进程＝宿主主进程、命令行与
   `watcher.node` 里的字符串逐字相符）仍是有效证据。
   本轮**新增**的、且尚未解释的是：单独用同一个 `watcher.node` 连做 8 次订阅（`tools/probe_watchman_owner.ps1`）
   没有复现出这条探测。两种可能都要留着：探测被进程内缓存（只有首次订阅才探），或宿主的调用还带了
   我们没复制的条件。无论哪种，**它的量级是 106–138 毫秒，本来就不可能是那 6.5–8.6 秒**。
2. **"冻结＝`startProjectWatch` 的订阅/递归快照成本"** —— 撤回。订阅 1–69ms，15,797 条的冷全树枚举
   569ms，凑不出 6.5–8.6 秒。
3. **"`LOOP_STALL` 就是用户看到的冻结"** —— 降级为"间接量"。它量的是**主进程 JS 线程**被占住，
   而用户的无响应发生在渲染层；本机**还没有**任何一段窗口同时具备"新建会话 + 现场追踪 + `mod.log`"
   来把两者对上。最强的仍是 §12.1 那条时间线（探测落在 `CHAT-EVENT` 前 4.9–6.1 秒）。
   要把两件事真正连起来，只有 §6 的 CPU profile 一条路。

同时修掉一个会让历史数据说谎的缺陷：宿主合盖睡眠曾被记成 `LOOP_STALL ms=29565002`。
现在超过 60 秒的迟到叫 `LOOP_IDLE`（挂起≠阻塞），`tests/test_mod_carrier.py` 有红绿对照的钉。

## 6. 还差什么，以及怎么关掉它

未证：**6.5–8.6 秒究竟在哪个函数里**；以及**两个旗标里是哪一个起的作用**（当时是一起设的）。
两步都能由用户自己启动一次宿主完成（我们不碰、不重启用户正在用的宿主）：

1. 给快捷方式加调试端口，然后自己启动宿主：
   `powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithShortcut`
2. **不加任何 `CMD_` 旗标**，先录一次：`.venv\Scripts\python.exe tools\trace_freeze_cdp.py --seconds 14`
   倒数期间新建一个对话；再只带 `CMD_DISABLE_FILE_WATCHER=1` 录一次。
   两份 profile 的自耗时差集就是归属，`--seconds` 期间的"最大采样间隔"就是那几秒的去向。
   顺带这条也完成二分（只带一个旗标＝另一个不是必要条件）。

## 7. 持久性与撤销

- 旗标只在宿主**启动时的环境**里有效；mod 是宿主起来之后才被读进来的，改不了；`.lnk` 的
  `Arguments` 带不动环境变量。唯一持久做法是用户级环境变量：
  `setx CMD_DISABLE_FILE_WATCHER 1`（撤销：`reg delete "HKCU\Environment" /v CMD_DISABLE_FILE_WATCHER /f`）。
  **我们没有执行它。**
- 宿主写进用户仓库的配置（4 个根都已存在）：
  `git -C <仓库> config --local --unset core.fsmonitor` / `--unset core.untrackedcache`；
  想让它别再写：`setx CMD_DISABLE_GIT_FSMONITOR 1`。

## 8. 给上游的要点（已按本轮证据改写）

1. `FILE_WATCH_START` 处理器在**主进程**里 `await` 两次递归原生订阅，并把结果回给渲染层，
   渲染层新建会话时正等这个返回——任何下游拥塞都会直接变成"点不动"。
2. 传给 `@parcel/watcher` 的忽略名单是非 glob 裸名，`normalizeOptions` 只解析成
   `<根>/node_modules` 一个路径 ⇒ 嵌套 `node_modules` 与宿主自己的 `.commandcode/` 全被监视
   （实测：嵌套目录事件回到回调 2 条，`.commandcode` 1 条，顶层 0 条）。改成 `**/node_modules/**`
   形态即可。
3. `enableFastGitStatus` 会往**用户的仓库**写 `core.fsmonitor` / `core.untrackedcache`，
   且不受文件监视旗标控制；这是持久副作用，值得在文档里说明或默认关闭。
4. 自带的 `--desktop-perf` 事件循环滞后环（20ms）没有对外读取通道（`performance-snapshot` 只对渲染层开放），
   建议在日志里周期性落盘，用户就能自己交出证据。
5. watchman 后端探测走 `popen` ⇒ Windows 上是**未隐藏控制台的** `cmd.exe /c watchman …`
   （实测父进程＝宿主主进程，每次新建会话一条，失败也要 106–138ms）。在没装 watchman 的机器上，
   这就是"新建对话闪一下一个小窗口"的来源；改成隐藏窗口或缓存探测结果即可。
   注：本机的闪窗还有**我们自己的**服务/探针控制台，那部分已由 `hidden_flags()` 与端口独占修掉。
