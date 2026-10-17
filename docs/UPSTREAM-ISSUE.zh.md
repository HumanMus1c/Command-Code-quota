# 上游 issue（中文）—— 切换项目时主进程被 `startProjectWatch` 内的原生 subscribe 卡住约 6 秒

> 可直接粘贴。全部读数来自用户自己机器上的**进程内 CPU（中央处理器）采样**与宿主自带的
> `--desktop-perf` 事件循环滞后环；下面每个数字都是量出来的，不是估算。

**环境**

- 应用：Command Code **0.1.55**（打包版，`logs/main.log` 里 `Command Code starting — v0.1.55`）
- 运行时：Electron 43.3.0 / Chromium 150.0.7871.212 —— 这是在**上一版 0.1.54** 上量到的，0.1.55 未重读
- 系统：Windows 11.0（build 26300）x64，16 GB
- 工作区：4 个注册项目根，分别 524 / 4,773 / 6,932 / 13,209 个文件；已存 66 条会话

**现象**

在**不同项目**的对话之间切换时，整个窗口失去响应 6.0–7.9 秒。肉眼可见的终点是输入框那一块：
输入框下方的 mod 状态小字要等阻塞结束才出现。在**同一项目内**切换对话从不卡。

**复现**

1. 侧栏注册至少两个项目，各开一个对话。
2. 从项目 A 的对话切到项目 B 的对话。
3. 窗口约 6 秒不响应；每次换项目都复现，同项目内一次都不复现。
4. **不需要任何扩展**：把 `~/.commandcode/mods` 里唯一一个第三方 mod 卸载后，用另一个进程每 50ms 发一次
   `SendMessageTimeout(WM_NULL, SMTO_ABORTIFHUNG)` 从外部探测，记录到连续 25 次无应答（约 **5.5 秒**窗口不答话），
   发生在两次换根之间。

**读数（同一进程，前后相隔几分钟）**

| 手势 | 我方 tick（墙钟） | 宿主环 `max_lag_ms` | 主进程 CPU 时间 | 机器忙 |
| --- | --- | --- | --- | --- |
| 换项目 | 6471 ms | **5937.9** | 140 ms | 10% |
| 换项目 | 6722 ms | **6029.9** | 375 ms | 29% |
| 换项目 | 7063 ms | **6038.1** | 188 ms | 39% |
| 换项目 | 7918 ms | 6120.0 | 516 ms | 42% |
| 换项目 | 7337 ms | 6075.2 | 422 ms | 46% |
| 换项目 | 6423 ms | 6001.7 | 360 ms | 33% |

- 每次冻结在 20ms 环里**只有 1 个样本 >200ms** ⇒ 一次整块停顿，不是一串小卡顿。
- 机器忙从 10% 走到 46%，阻塞时长只从 5938 走到 6038 ms ⇒ **与系统争抢无关**。
- 阻塞窗口内主进程只烧了 140–516 ms CPU（对 6.4–7.9 秒墙钟）⇒ **不是在算，是在等**。

**卡在哪里**

进程内 V8（Chrome/Node 的 JavaScript 引擎）采样把三次等待都归到同一条链：

```
(anon) 5884 ms <= [ subscribe@wrapper.js:68 < startProjectWatch@index.js:20651 ]
(anon) 5852 ms <= [ subscribe@wrapper.js:68 < startProjectWatch@index.js:20651 ]
(anon) 5748 ms <= [ subscribe@wrapper.js:68 < startProjectWatch@index.js:20651 ]
```

`wrapper.js:68`（0 基行号）是 `@parcel/watcher` 2.6.0 的 `await binding.subscribe(dir, fn, opts)`。
这一帧没有 url，因为时间花在原生（C++）代码里 —— 这也正是 CPU 不涨的原因。

`out/main/index.js` 里：

- `:20652 async function startProjectWatch(webContents, projectPath, displayPath)`
- `:20656 if (desktopFlagOn("DISABLE_FILE_WATCHER")) return { success: true, active: false };`
- `:20662 if (existing && existing.projectPath === projectPath) return { success: true, active: true };`
  —— **这条快路恰好解释了"同项目不卡、换项目才卡"**
- `:20706 await watcher.subscribe(projectPath, …, { ignore: IGNORED })`
- `:20766` 紧接着第二次 `await watcher.subscribe(path.join(projectPath, ".git"), …)`
  ⇒ 一次换项目要付**两次原生订阅**
- `WATCH_IGNORED_DIRS = [".git","node_modules","dist","out","build",".next",".turbo",".cache","coverage",".DS_Store"]`

**我们排除了什么**（都在宿主外面、用宿主自带那份 `@parcel/watcher` 2.6.0 与**同一份 ignore 名单**测）

| 候选 | 测法 | 读数 |
| --- | --- | --- |
| 订阅堆积（`watches` 以 `webContents.id` 为键 ⇒ 每个会话各存一份） | 同一根连订 8 次 | 第 1 次 80 ms，**第 2–8 次 0–1 ms** |
| 事件积压让后来的 subscribe 排队 | 在**嵌套** `node_modules` 里造 4000 个文件（8 个监听者共收到 32,024 条事件），其间订阅另一个根 | **38 ms，随后 0 ms** |
| 目录规模 | 订阅 `%USERPROFILE%`（约 34 万文件）、应用自己的安装目录、`%APPDATA%\Roaming` | **83 / 66 / 63 ms** |
| 同样调用在宿主里面 | 四次 profile，四个不同的根 | **5682–5850 ms** |

而且**被订阅的目录**现在由宿主自己在冻结现场报出来了（载体通过 `getAppState()` 读回）：

| 换项目 | 被订阅的根（`getAppState().state.projectPath`） | 该根文件数 | `(anon)` 原生帧 |
| --- | --- | --- | --- |
| 1 | `...\GitHub\antigrative-dashboard` | **524** | 5850 ms |
| 2 | `...\GitHub\MoePlayer` | 4,773 | 5772 ms |
| 3 | `...\GitHub\Make-GitHub-Great-Again` | 6,932 | 5687 ms |
| 4 | `...\GitHub\antigrative-dashboard` | **524** | 5682 ms |

**文件数差 13 倍，耗时都是 5.7 秒。** 这是"每次换项目都要付的一次固定开销"，付在当时的项目根上
——所以"仓库太大"这条在宿主里面也被排除了；被订阅的路径就是普通项目根（不是回落到主目录或安装目录）。

⇒ 既不是订阅数、也不是事件量、也不是目录大小。**剩下的差别只在宿主主进程内部**，所以这个问题要请你们看：
Electron 主进程的什么条件（napi 装载方式、libuv 循环、还是前一个根的 `unsubscribe` 仍在飞行中）
会让一个 65 ms 的调用变成 5.8 秒。

**在用的缓解，以及它的真实代价**

`CMD_DISABLE_FILE_WATCHER=1`（用户级环境变量）命中 `:20656`，冻结消失 —— 已确认：36 秒内 6 次会话挂载、
零条卡顿日志，而同样动作在此之前连卡三次。这个旗标的代价比看上去小：活跃渲染层
（`workspace-screen-*.js`）里那两个消费者 —— 文件树/改动列表、git 分支与状态 —— 除 `FILE_CHANGES_TICK` 外
还挂在 `onAgentState(state === "idle")` 和窗口 `focus` 上，所以丢的是
"**外部程序改文件时的即时性**"，不是刷新本身。一并消失的还有 `.git` 那次订阅，
以及 `emitWatcherEvents` 里的 `clearRealpathCache()` 的事件驱动。

**请求**

1. **不要在主进程线程上 `await` 这两次 `subscribe()`**：挪到 worker，或先回渲染层、订阅好再挂上。
   渲染层此刻正等这个返回值，于是它下游任何拥塞都会直接变成"窗口点不动"。
2. 订阅按 `projectPath` 归并且跨 `webContents` 共享，或者在订阅新根之前先释放旧根的订阅，
   不要让 N 个会话各持有自己的一份。
3. 忽略名单改成 glob 形态（`**/node_modules/**`）而不是裸名：`normalizeOptions` 把 `"node_modules"`
   只解析成 `<根>/node_modules`，于是嵌套 `node_modules` 和宿主自己的 `.commandcode/` 全在被监视之列
   （实测：嵌套目录的事件确实回到了回调里）。
4. 把 `--desktop-perf` 的 20ms 滞后环**默认打开并周期性写进 `logs/main.log`**。今天它只能在启动时带旗标、
   且只能由渲染层通过 `electronAPI.performanceSnapshot()` 现取 —— 有了落盘，用户自己就能交出证据。
5. 同一条线程上的次要问题：`runGit@index.js:6014` 在应用**空闲时**每 60 秒起约 57 个 `git.exe`，
   profile 显示这些 `spawn` 每次占主线程 90–180 ms。建议挪走或让频率可配。
6. `enableFastGitStatus` 会往**用户的仓库**写 `core.fsmonitor` / `core.untrackedcache`，
   且不受文件监视旗标控制。这是持久副作用，应当默认关闭或明确征求同意。

**怎么取到同样的证据**

设 `COMMANDCODE_DESKTOP_PERF=1`（或用 `--desktop-perf` 启动），换一次项目，然后在渲染层调
`window.electronAPI.performanceSnapshot()`：`eventLoopLag.samples` 是 20ms 的 `{atEpochMs, lagMs}` 环，
卡顿表现为一个约 6000 ms 的样本；`events` 里是那些 `[startup]` 标记。至于"哪个函数"，
我们用 `node:inspector` **在应用内部**取了一次主进程 CPU profile（不需要调试端口）。
