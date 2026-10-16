# Command Code 新建会话冻结：机制、实测数字与本轮撤回

对象：宿主 Command Code 0.1.55（`D:\Program Files\Command Code\resources\app\out\main\index.js`，
1,110,038 字节 / 33,006 行，落盘时间 2026-10-15 10:01）。英文版为 `FILE-WATCH-FREEZE.en.md`。
本文取代 `docs/MODS-INJECTION.md` §12–§13 里的四处表述，那四处已就地标注（见 §5）。其中一条是
**把我本轮刚写下的撤回再撤回**——这条也写在 §5，免得后来人以为它已经定案。

一句话判定（2026-10-16 深夜，**未定位——上一条"已定位"本轮作废，作废过程见 §6d**）：能站住的只有
**现象学**：11/11 次 6.4–8.6 秒的 `LOOP_STALL` 的尾巴都正好落在一个新 `webContents` 诞生（`inst#2…#11`），
发生在用户那台长跑实例上、且 `FLAGS … on=none`（一个旗标都没带）。渲染层是清白的（50s 里 45.9s idle），
文件监视订阅/递归快照、索引、转录大小、内存换页、旗标、以及我们自己的载体，全部被逐项实测排除。
**两条曾经写进结论的证据已经塌了**：(a) "本机造一个进程要 35–550ms" 是**我自己的工装污染读数**——
干净复测 p50=20ms、最坏 31ms，连并发跑 6 次新建会话的 spawn 风暴期间也只有 18–26ms，本机进程创建是**健康**的；
(b) "主线程 31% 时间花在 `child_process.spawn`" 那段 profile 里**一次 stall 都没有**，所以它只是宿主的
空载行为特征，不是冻结标记。由 (a) 推出的"30–45 次 × 130–220ms ≈ 6.4–8.4 秒"算术闭合随之作废。
**唯一还没测过的变量**：一次真实 agent 回合正在流式输出时的宿主主进程（需要你花额度），
以及在你那台长跑实例**卡住的当场**抓 profile（需要一次 `--inspect` 重启）。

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
| `tools/trace_freeze_cdp.py` | 借宿主已开的调试端口给渲染层录一段 CPU profile，按函数自耗时排名并报告"最大单次采样间隔"（一次几秒的间隔＝线程被这一个调用占住） |
| `tools/isolate_host_freeze.py` | §6 那六格的工装：用 `--user-data-dir` 起独立实例（调试端口自带、可 `--flag` 只带某一个旗标、可 `--pre-click` 走首启向导、可 `--then-set-cwd` 换根），边点 New thread 边用 CDP 心跳量"界面答不上话多久"，跑完按进程树杀掉并删除临时 profile |
| `tools/run_host_flag_ab.py` | §6b/§6c/§6d 的工装：可 `--isolated --private-runtime` 起一台**自己当载体**的副本（否则副本只是旁观者，负结果不成立），`--open-heaviest` 按磁盘转录大小挑真实大会话，`--main-profile` 带 `--inspect` 录**主进程** CPU profile，测完要么留着你那个窗口、要么把自己的副本按进程树收掉 |
| `tools/watch_stall_correlation.py` | 只读观测器：stall 出现的瞬间普查宿主子进程（含启动时刻）与空闲内存，并每 10 秒做一次基线；**同时数"这段时间里到底有没有新视图"**——没有触发就把零 stall 判为空窗，不许当结论 |
| `tools/measure_process_launch_cost.py` | 本机"造一个进程"的成本探针（健康值 <30ms）；退出 Command Code 与退出注入器各跑一次，就把"修上游"与"修本机"分开了 |

## 5. 本轮修正的条目（原文已在 `MODS-INJECTION.md` 就地标注）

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
   而用户的无响应发生在渲染层。本轮已在渲染层直接量过（§6 的 ping 环），两侧都不到秒级。
4. **新增，也是最重要的一条：`"旗标消除冻结"` 本身不算证据。** 那次 A/B 同时改了两个变量——
   旗标，以及机器负载（夜里我的工装停了、宿主也刚重启）。隔离实例复测时**一个旗标都没带**（§6 表第 2–6 格，
   `CMD_` 前缀的 `DISABLE_FILE_WATCHER` / `DISABLE_FILE_INDEX` / `DISABLE_REALPATH_CACHE` / `DISABLE_AUTO_UPDATE` /
   `DISABLE_GIT_FSMONITOR` 全部未设置，即这些功能照常运行）也测不到秒级冻结，最大只有 772ms，
   所以"旗标起了作用"无法与"机器安静了"分开。
5. **本轮自毁的一条（2026-10-16 深夜）：我写下"根因已定位 = 主线程 spawn × 本机进程创建要 35–550ms"，
   该结论作废，两份文档的判定已改回"未定位"。** 错在两处，都是我的纪律问题而不是数据问题：
   (a) 那批 35–550ms 的启动成本读数，取样时段**正是我自己的工装在扫 40 万个文件、起隔离实例**——
   我用被自己负载污染的读数去解释一个延迟现象，恰好是 §5.4 刚批评过的双变量错误，只不过这次污染者是我。
   干净复测（工装静默）p50=20ms / max 31ms，并发 spawn 风暴期间也只有 18–26ms ⇒ 本机进程创建是健康的。
   (b) 那段"31% 自耗时在 `child_process.spawn`"的 profile **里一次 `LOOP_STALL` 都没有**，
   所以它证明不了 spawn 与冻结的因果，只能证明宿主空闲时确实在高频起 git（57 个/分钟，这条仍可报上游）。
   教训：**把自己的工装负载计入观测，必须在报告里声明"测的时候我的工装在不在跑"**；这次我在同一轮里忘了两次。

同时修掉一个会让历史数据说谎的缺陷：宿主合盖睡眠曾被记成 `LOOP_STALL ms=29565002`。
现在超过 60 秒的迟到叫 `LOOP_IDLE`（挂起≠阻塞），`tests/test_mod_carrier.py` 有红绿对照的钉。

## 6. 六次隔离实例实录（我自己起、自己驱动、自己按进程树收尾）

`tools/isolate_host_freeze.py`：`--user-data-dir` 指向临时副本（宿主没有 `setPath` 调用，
`requestSingleInstanceLock` 按 user data 目录加锁 ⇒ 独立 profile 就是独立实例），调试端口由命令行自带。
种子取自用户真实 profile（跳过缓存/锁/端口文件），登录态与项目列表因此与真机一致；
用户自己那个窗口全程没有被读写、也没有被重启。

量两样：**渲染层答不上话多久**（每 20ms 一次 CDP `Runtime.evaluate` 心跳；CDP 就在渲染层主线程上执行，
回包间隔＝界面不能应答的时长），以及**函数自耗时排名**（CPU profile）。

| # | 那一次的条件 | 应用最终挂的根 | 渲染层最大答不上话 | 主进程 `LOOP_STALL` |
| --- | --- | --- | --- | --- |
| 1 | 空 profile，停在首启向导 | 无项目 | — | — |
| 2 | 旗标全关，直接点 New thread | MoePlayer（5,726 条） | 211ms | 0 |
| 3 | 旗标全关，点之前 `setCwd(WinWin)` | 被改回 MoePlayer | **39ms** | 0 |
| 4 | 旗标全关，不碰根 | MoePlayer | 231 / 218ms | 0 |
| 5 | 旗标全关 + 同时跑全量单测与 node 载体夹具 | MoePlayer | 171ms | 0 |
| 6 | 旗标全关，点完 New thread 再 `setCwd(主目录)` | 又被改回 MoePlayer | **772 / 744 / 675ms** | 0 |

三点读法，缺一条这张表就会被读歪：

- 那个控件叫 **New thread**；第 1 格没有项目根，`startProjectWatch` 会在 `:20656` 提前返回，本来就不会起监视。
- **`setCwd` 不粘**：第 3、6 两格都被应用换回它自己记住的 MoePlayer ⇒ 六格实际测的是同一个根，
  我始终没能用程序方式把巨型根挂上去（要挂得走原生"打开文件夹"对话框，那一步我没有代替用户点）。
- 第 2 格的 ping 没节流（约 0.4ms 一次，n=50299），第 3–6 格改成 20ms ⇒ **不要**把 211ms 与 39ms 读成
  "变快了"；这张表能支持的只有一句话：**六格全在百毫秒量级，没有一格接近用户报的 6–8 秒**。

同一批窗口里还按秒采样了那个实例的子进程：只看到它自己的 `Command Code.exe`（225 次采样命中）与
**1 次 `git.exe`**，没有 `cmd /c watchman` 子进程。

对照"如果真去索引主目录要多久"：同一台机器上一次上限 40 万条的递归枚举耗 **26.6 秒**
（59,989 目录 / 340,012 文件 / 13 个不可读目录，还剩 2,348 个目录没走完）——按宿主索引上限
100,000 文件折算约 **7.8 秒**，量级正好对上用户报的 6–8 秒。**但应用始终没把主目录当成根**，
所以这条只是"为什么值得继续查"，不是结论。

宿主自己的 `main.log`（从种子副本取得）另给一条线索：多条 stall 落在**自动更新检查窗口内**
（01:42:19 的 stall 与 `updater checking → up-to-date` 同一秒；01:00:32 落在 01:00:21→01:00:33 区间里），
而且**所有 stall 都在宿主刚重启后的 15–70 秒内**。

## 6b. 旗标去掉、在**用户自己实例**上跑的两格（决定性）

`tools/run_host_flag_ab.py`：先确认宿主树里没有正在跑的 agent 回合（子进程无 `node/git/bash/rg`），
再用 `taskkill`（不带 `/F`＝WM_CLOSE＝应用自己的退出路径）关掉旧实例，
从命令行以**去掉所有 `CMD_/CC_` 变量 + 自带调试端口**重新启动，快捷方式不动，测完**留着不杀**。

生效证明是载体自己写的，不靠任何人的记忆：

```
[2026-10-16T08:07:52.402Z] FLAGS inst=1156#1 pid=1156 on=none
```

`on=none` ⇒ 文件监视、文件索引、自动更新、realpath 缓存、fsmonitor **全部启用**。

| 格 | 项目根 | 根规模 | 每次新建会话的界面最大静默 | 主进程 stall |
| --- | --- | --- | --- | --- |
| A | antigrative-dashboard（起点是主目录，点了 New thread 就落到这里） | 723 条 | 214 / 42 / 42 / 41ms | 0 |
| B | **WinWin**（点侧栏项目名切根，`getCwd()` 已确认） | **15,797 条** | 36 / 37ms | 0 |

CPU profile 侧：最长单次采样间隔 84ms（A）与 37ms（B），没有任何一个函数自耗时过 50ms。

⇒ **六格隔离 + 两格真实例，旗标全关也复现不出秒级冻结。** 但注意这两格量的都是**新建**会话；
"切换/打开既有会话"这条你报的路径，当时我一次都没量过——见 §6c 的补测。

## 6c. 补测切换路径：13 MB 的转录也不到 300 毫秒；但你的实例确实在 `on=none` 下卡了 7.2 秒

先用空转录试过一轮，那轮无效（12 条会话全是当天我自己新建的空会话，`messages: []`）——
**夹具不同形等于零证据**。改成按磁盘上转录大小选目标之后（`--open-heaviest`）：

| 打开的会话 | 该条转录 | 该项目转录总量 | 界面最大静默 |
| --- | --- | --- | --- |
| Miuix Migration（WinWin） | **13.1 MB** | 82.2 MB | **261ms** |
| AutoCrop Setting Control（MoePlayer） | 4.4 MB | 21.1 MB | 222ms |
| Analyze Userscript Project（MGGA） | 0.1 MB | 0.1 MB | 242ms |
| Project Analysis（antigrative-dashboard） | 0.0 MB | 0.0 MB | 175ms |

同一实例的 CPU profile 最长单次采样间隔 54ms，单函数自耗时最高 97ms。⇒ **切换路径在隔离实例里也不卡。**

而你自己的实例在 16:24:01 记下了 `LOOP_STALL ms=7194`，`FLAGS … on=none`（16:23:49 启动后 12 秒，
与第二个视图 `inst=3204#2` 同一瞬间）。**两者不矛盾，差在状态而不在代码**：我这台是从你的 profile
**复制**出来的干净实例——没有你已开着的窗口、没有你正在跑的会话、没有你手动点出来的布局。

因此这轮加了一个能把两条线程分开的仪表：**`PAGE_SLOW`**。载体每次 tick 本来就要往页面写一次数据，
而那次写只有渲染层主线程能应答；把它计时并落盘，就等于**从外面量"界面答不上话多久"**，
不需要页面里塞代码、不需要升版本、不需要你配合，也不会有"窗口开着但数字不动"的副作用。

- 只有 `LOOP_STALL` 大 ⇒ 卡在宿主**主进程**（菜单/IPC/其它窗口一起僵）。
- `PAGE_SLOW` 也大 ⇒ 卡在**你看着的那个页面**，也就是你描述的症状。
- 两个都小而你觉得卡 ⇒ 方向转向合成器/GPU（本机显卡有 WHEA/TDR 故障史），那是 JS 仪表量不到的。

## 6d. "根因链"曾经怎么写，以及它怎么塌的（本节为作废记录）

带 `--inspect=127.0.0.1:9339` 重启宿主、让工具自己点 4 次 New thread，同时录**主进程** profile。
下面四行里有两行当时被我写成了结论，现在逐行标注还能不能用：

| 事实 | 数字 | 怎么测的 | 现在的判定 |
| --- | --- | --- | --- |
| 主线程在 `child_process.spawn` 里的自耗时 | 15,488ms / 50,000ms = 31% | Node inspector CPU profile（`ccq-main-*.cpuprofile`） | **只作背景，不能当冻结标记**：那段 50 秒里 `LOOP_STALL` 为 0，也就是说这 31% 完全可以是"没卡的时候也这样" |
| 同一时间渲染层 | 45.9s idle，最长采样间隔 13ms | 页面 profile + CDP 心跳（静默 ≤246ms） | 成立（渲染层清白） |
| 空闲时宿主起的 git 子进程 | 57 个 / 60 秒（另有它自己的 3 个渲染进程） | 500ms 轮询 CIM 统计"新出现的子 pid" | 成立，是宿主的空载行为，值得报上游 |
| 本机造一个进程的成本 | ~~`whoami` 35–131ms、`where` 174–265ms、`cmd /c ver` 85–261ms、`git --version` 50–211ms、`powershell -c exit` 543ms~~ | `tools/measure_process_launch_cost.py` | **作废——我自己的工装污染**：那批读数取自我正在扫 40 万个文件 / 起隔离实例的时段 |
| profile 里紧随 spawn 的宿主帧 | `gitEnv @ index.js:5995` 312ms、`env @ index.js:6340` 20ms、`realpath` 271ms | 同一 profile | 成立（数量级为百毫秒的自身开销），但不能由此反推整段冻结 |

干净复测（2026-10-16 深夜，同一支脚本、同一台机器，两格）：

| 条件 | 读数 | 结论 |
| --- | --- | --- |
| 宿主在跑、我的工装**什么都没做**，`--watch 70 --interval 3` | min 18ms / **p50 20ms** / max 31ms | 本机进程创建**健康**（阈值 <30ms） |
| 同时并发跑 6 次新建会话（`--isolated --private-runtime --threads 6 --seconds-per 5`） | 采样全程 18–26ms，p50 21ms | spawn 风暴期间也不变贵——**"spawn × 昂贵进程创建"这条链不成立** |

那次并发跑自己记录的每次点击后的静默是 `242/206/241/202/227/265ms`，也印证了 §6 的隔离格：**隔离实例里根本没有 6 秒级冻结**。
所以由"30–45 次 spawn × 130–220ms ≈ 6.4–8.4 秒"拼出来的算术闭合是假的，那条等式两边都来自被污染的读数。

原先放在这里的三行岔口表（"退出 Command Code 后启动成本是否回到 <30ms"等）已经失去前提，撤掉。
**现在真正缺的只剩两类观测**，都写清楚了代价，等你决定：

1. **卡住的当场**抓 profile：在你那台长跑实例上加一次 `--inspect=127.0.0.1:9339` 重启（会关掉你当前的窗口），
   工具 `.venv\Scripts\python.exe tools\run_host_flag_ab.py --main-profile --click` 就能把一次真实 6 秒落到函数上。
2. **引入最后一个没测过的变量**：一次真实 agent 回合正在流式输出（要花你的额度）。我到目前为止从未发过一条消息，
   所以"空闲/纯点击"的九格全部不能证明覆盖了你实际使用时的路径。

## 7. 还差什么，以及怎么关掉它

未证：**用户那 6.5–8.6 秒究竟在哪个函数里**。上面六格已经把"订阅/快照/realpath/git/探针"全部排除，
并把"旗标是原因"降级为未证。剩下三个可查方向，都能由用户自己启动一次宿主完成（我们不碰、不重启用户正在用的宿主）：

1. **先读回旗标本身**：载体现在每个宿主进程启动时往 `mod.log` 写一行
   `FLAGS inst=… pid=… on=DISABLE_FILE_WATCHER,DISABLE_FILE_INDEX`（[mod/index.ts:83](../mod/index.ts) 起，红绿已钉）。
   上一轮 A/B 作废就是因为没人能证明旗标真的带上了；以后不用靠记忆。
   下次卡住时记下几点几分（`LOOP_STALL` 会自动留数），同时说一声"当时有没有别的程序在跑"。
   相关性确实存在（我查到的 stall 时段都重叠在我跑测试/夹具/CIM 采样、或宿主重启后 15–70 秒内），
   **但这句绝不能反过来读成"冻结是我造成的"**：你在没有我工装的时候也报过 6 秒级冻结，
   而且 §5.5 已经证明我连自己的读数都会污染。相关性只说明"我跑的时候更容易看到"，不指定方向。
2. **看那时窗口挂的是哪个根**：`.venv\Scripts\python.exe tools\isolate_host_freeze.py --label peek`
   会打印 `getCwd()`；若根是主目录或某个巨型仓库，索引/监视的量级才可能达到秒级（见 §6 折算）。
3. **二分剩下两个旗标**：只带 `CMD_DISABLE_AUTO_UPDATE=1` 起一次（自动更新窗口与多条 stall 同秒），
   再只带 `CMD_DISABLE_FILE_INDEX=1` 起一次；每格用
   `.venv\Scripts\python.exe tools\trace_freeze_cdp.py --seconds 14` 录渲染层 profile。

## 8. 持久性与撤销

- 旗标只在宿主**启动时的环境**里有效；mod 是宿主起来之后才被读进来的，改不了；`.lnk` 的
  `Arguments` 带不动环境变量。唯一持久做法是用户级环境变量：
  `setx CMD_DISABLE_FILE_WATCHER 1`（撤销：`reg delete "HKCU\Environment" /v CMD_DISABLE_FILE_WATCHER /f`）。
  **我们没有执行它，现在也不建议执行**：它关掉的是宿主"感知外部文件改动"的真实功能，
  而本轮实测没能证明它能换回任何东西。
- 宿主写进用户仓库的配置（4 个根都已存在）：
  `git -C <仓库> config --local --unset core.fsmonitor` / `--unset core.untrackedcache`；
  想让它别再写：`setx CMD_DISABLE_GIT_FSMONITOR 1`。

## 9. 给上游的要点（已按本轮证据改写）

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
6. **仍然成立、与本轮作废无关的一条**：宿主空闲时也在**主进程**里每 60 秒起 57 个 `git.exe`
   （CPU profile 显示这段时间占主线程 31% 的自耗时）。它没有被证明是那 6–8 秒的因（§6d），
   但"每秒一次的 git 轮询放在主线程 + 走 `child_process.spawn`"本身就值得上游评估：
   改成子进程/线程池、或把轮询频率做成可配，都能降低任何机器上的主线程占用。
