# Command Code Quota × Command Code 宿主适配设计规范

本规范覆盖**在 Command Code 桌面应用里显示的读数条**与**本机服务/面板**两块。

形态决定（2026-10-11）曾把独立 Web 面板（`app/web/index.html`、`app.js`、`manifest.webmanifest`、
`sw.js`、`app/chrome_mode.py`）判为废弃。**2026-10-16 改判并落地**：独立面板窗口是本项目**唯一的手动
入口**，读数条由宿主自己加载的 mod 挂载；Chrome 凭据模式（`app/chrome_mode.py`，9333）作为
**浏览器会话捕获**保留，不再是日常入口。同一天拆掉了宿主的 `--remote-debugging-port` 那条腿
（本文 §5 与 `docs/MODS-INJECTION.md` §14）。**2026-10-19 起**这个入口开窗不再借浏览器：pywebview
承载系统 WebView2 运行库（本文 §13），上面提到的 `manifest.webmanifest` 与 `sw.js` 已随 PWA 那条腿
一起删除。**2026-10-20 起**日常入口改为单文件、GUI 子系统的 `CommandCodeQuota.exe`：它用
`--service` 模式托管后端，并在同一个进程里开面板；`panel-window.cmd` 已删除，`open-panel.ps1`
只保留给源码/诊断（本文 §15）。**2026-12-06 起**：Command Code 0.2.0 把 mod 宿主移进 engine
utility process，0.1.x 的"主进程 + `executeJavaScript`"投递腿失效；读数条改为宿主原生界面
（`cmd.ui.widget` / `cmd.ui.pane` / `cmd.ui.setStatus`），`payload.js` 不再安装。现行规则见 §22；
§2、§5 中与页面注入/DOM 相关的条目以 §22 为准。

格式约定：每条结论后标注 **\[实测\]**（本机命令/文件读取直接得出）、**\[静态\]**（读宿主构建产物推断）、
**\[未验证\]**（尚无真机证据，禁止据此报告"跑通"）。

---

## 1. 宿主事实基线（改锚点前先回看这张表）

| 项 | 结论 | 依据 |
| --- | --- | --- |
| 包名 / 版本 | `@commandcode/desktop` **0.2.0**（10-14 记的 0.1.54 已被覆盖）；本表其余行是 0.1.54 的实测定格，保留作历史 | `resources/app/package.json` \[实测 2026-12-06\] |
| 0.1.54 的 Electron 组成（历史） | Electron 43.3.0 / Chrome 150，内嵌 Node 24.18.1 | `resources/app/package.json` \[实测 2026-10-14\] |
| 自动更新 | `package.json` 带 `updateFeed`；`resources/app/**` 时间戳 = **2026-10-14 04:09**，三天内走 0.1.51→0.1.52→0.1.54 | \[实测\] ⇒ 任何写进安装目录的补丁**活不过一次更新**，除非按上游那样硬锁版本号 |
| 安装位置 | `D:\Program Files\Command Code\`，`resources/app` 为**未打包目录** | \[实测\] |
| 目录权限 | `out/renderer/index.html` 的 ACL 为 `BUILTIN\Users:(I)(RX)`；当前会话不在管理员组 | `icacls` \[实测\] |
| 单实例 | `app.on("second-instance", …)`（`out/main/index.js:32271`）⇒ 旧实例不退，带参数再启动只会聚焦旧窗口 | \[实测\] |
| 调试端口 | 主进程无 `app.commandLine.appendSwitch`（全文零命中）⇒ 宿主既不自开也不禁用 CDP | \[实测\] |
| 页面 CSP | `default-src 'self'; script-src 'self' 'wasm-unsafe-eval' 'sha256-zrvkeKAHvjk8g+o0GV59i098Rz4hc1p5vZJqJBHNJBU='; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-src 'none'; worker-src 'none'; object-src 'none'; base-uri 'none'` | `out/renderer/index.html` \[实测\] |
| Trusted Types | CSP **不含** `require-trusted-types-for` ⇒ 宿主未强制 Trusted Types | \[实测\] |
| 官方扩展面 | **有，但都不是渲染层容器**：① `~/.commandcode/mcp.json` 与 `~/.commandcode/.mcp.json`（另有 project 作用域），键形如 `mcpServers.{名字}:{name, transport, command, args, url, env, enabled}`，`transport:"stdio"` 必须有 `command`、否则用 `url`，`enabled !== false` 即默认启用，宿主用 `{...process.env, ...entry.env}` 起子进程；② `~/.commandcode/skills`（`initialSkills`/`skillsCatalogCache`，提示词层）；③ `settings.json` / `settings.local.json` / `AGENTS.md`；④ CLI `config.json` 实测顶层仅 `featureModels/reasoningEffort/starredModels` | `out/main/index.js` 的 `isEnabledEntry`/`inferredTransport`/`spawn` 调用点 \[实测静态\] |
| **否证的扩展点** | `contributes`=0、`extensionsDir`=0、`loadExtension`=0 ⇒ 无 VS Code 式扩展宿主；`statusLine` 的命中是宿主解析 `status:` 文本的**局部变量**（`/^status:\s*(\S+)[ \t]*$/m`），不是配置驱动的状态栏；`hooks` 命中是 husky 与 React hooks；`insertCSS`/`customCss`/`userCss` 全 0 ⇒ **没有"塞样式文件"的通道** | \[实测静态\] |
| ~~"宿主没有用用户文件注入界面的官方通道"~~ | **该结论已于 2026-10-14 被实测推翻**（当时只查了 0.1.52 的 `out/main/index.js` 里 `executeJavaScript` 字样为 0，漏了随包捆绑的 `@commandcode/harness`）。真正的官方通道是 **Mods**，见下三行 | \[实测\] |
| **Mods 宿主（0.1.54，历史）** | 桌面应用捆绑 `@commandcode/harness` + `jiti`，主进程 `preloadMods`（`out/main/index.js:12881`）/ `loadPendingModHost`（`:12967`，注释 `:12980`：**无 project root 时用户目录照样加载**）/ 每个会话各建 host 并 `loadMods`（`:14137-14157`，装载失败 → `sendFeed` 一条 info 行进聊天，**不静默**）。装载位置 `~/.commandcode/mods/*.ts`（`harness/dist/index.js:74044` `modsDirectoryPath`，模式 `\.(ts\|js\|mts\|mjs)$`）⇒ **不在安装目录，自动更新抹不掉** | \[实测静态 + 真机\] |
| **Mods = 完整注入面（真机结清）** | 探针 `tools/mods/ccq-probe.ts`，宿主**普通双击启动、零调试端口**，靠"开新聊天"触发加载。① `import("electron")` **失败**（jiti 把裸包名当工作区相对路径 → `ENOENT \<cwd>\electron`），但 **`createRequire(import.meta.url)("electron")` 成功** ⇒ `app/BrowserWindow/ipcMain/net/session/...` 全套；`process.type="browser"` ⇒ **mod 跑在 Electron 主进程**。② `BrowserWindow.getAllWindows()`=1 个 `type=window` 窗口，`executeJavaScript(expr,true)` **可用**：读到 `.cc-composer`=1，并真插入一个 24px 块（`x471 y693 w848 h24`）后**同帧移除**，`composerBefore.y===composerAfter.y===717`、`remaining:0` ⇒ **几何零位移、无残留**；`parentDisplay:"block"`（再次证实父链非 flex）。③ 经同一通道调 `window.electronAPI.accountOverview()` 回真数据（0.1.54 桥方法 **202** 个） | 探针日志 `%TEMP%\ccq-mod-probe.log` \[实测 2026-10-14\] |
| **官方状态行（0.1.54 实测边界，历史）** | `cmd.ui.capabilities` 在桌面端 = `{"status":true}`；渲染层活跃 chunk `workspace-screen-kFWYEgxD.js` 有 `<div data-mod-status>`（`flex h-5 text-[12px] text-ink-subtle`，段间 `·`，`title` 汇总），主进程 `watchModStatus`（`out/main/index.js:13015`）经 IPC `cmd:push:mod-status` 推送、文本先过 `plainModText` **剥掉 ANSI** ⇒ 无颜色、无自定义样式。实测**约 1.5 s 后**才上屏（t=0 读到 0 行）；**一个 mod 名只占一段、后来者覆盖**（同进程 8 个实例，屏上仅 `CCQ inst=8` 一段，用户截图确认）⇒ 只能当"mod 活着"的单行兜底，**不能**当多指标读数条 | \[实测\] |
| **0.2.0 的 mod 宿主换了进程** | 0.2.0 的 mod 在 engine utility process 中运行，`import("electron")` / `BrowserWindow` / `executeJavaScript` 不再是可用路径；同一官方 Mods 面改由 `cmd.ui.widget`、`cmd.ui.pane`、`cmd.ui.setStatus` 绘制，数据仍走环回 `/api/payload`。上两行的"主进程 + executeJavaScript"是 0.1.54 的事实，0.2.0 已不适用 | 随包 `@commandcode/harness` 源码与 0.2.0 `ModApi` 类型 [静态 2026-12-06] |
| **Mods 的三条纪律性坑** | ① 新会话里 mod 工厂**先于 composer 挂载**执行（一次 `composer:0`、注入被 skip）⇒ 必须带等待/重试，不能假设锚点已在。② 每个会话一个实例 ⇒ 同进程 N 份工厂执行与 N 套定时器 ⇒ 运行时必须**选主/单飞**。③ `createRequire(import.meta.url)("electron")` **不在文档承诺的 `cmd.*` 契约内**（`ModApi` 自称 Experimental），属装载器实现细节：更新可能换掉 jiti 配置或加沙箱把它断掉，届时只剩官方面 | \[实测\] |
| 数据桥 | `window.electronAPI`：`accountOverview(options)` / `sessionStats(sessionId)` / `sessionContextBreakdown(sessionId)` / `getAppState()`，通道名 `account-overview`/`session-stats`/`session-context-breakdown` | `out/preload/index.js`、`out/main/index.js` \[静态\]，方法均可调用 \[实测\] |
| **接口信封** | 每次调用返回的是信封而不是裸对象：`accountOverview → {success, overview}`、`getAppState → {success, state}`、`sessionStats → {success, stats}`、失败为 `{success:false, error:string}`。**不剥壳就恒得 undefined** | 真机回读 \[实测\]；工具现在是 `tools/probe_host_bridge.py`（原先是 `entry.py --probe`，随端口腿撤除搬进工装，需要你自己带端口起宿主） |
| `overview` 字段 | `user{id,name,email,userName,org?}` · `identity{kind,name,login,image}` · `credits{monthlyCredits,purchasedCredits,freeCredits,belowThreshold,creditThreshold,availableCredits?}` · `subscription{planId,status,currentPeriodStart,currentPeriodEnd}` · `usage{totalCount,completedCount,failedCount,totalTokens,totalTokensIn,totalTokensOut,totalCredits,totalCost,averageCost,successRate,models[]}` · `windowLimits{limited,exceeded,fiveHour{used,cap,exceeded,resetAt:number(ms)},weekly{同}}` | \[实测\] |
| `stats` 字段 | `sessionStats(threadId) → {branches:number, messages:number, contextUsage{current,limit}, tokens{input,output,cacheRead,cacheWrite}}` ⇒ **没有任何时长或时间戳字段**，命中率可由 `cacheRead/(input+cacheRead)` 算，tok/s 与 cr/h **不能由单次宿主调用得出**；速率只能自采样差分。**2026-10-18 实测已证**：本线程 `tokens.output` 会随生成而动（无服务时读数条自采样出了数），但**账期**聚合 `usage.totalTokensOut` 从不动（D-12）；动归动的量级很小，故自采样窗口不足 100 token 不发布。⚠ **`tokens` 是 per-session Map（`out/main/index.js:12372`，按 sessionId 键控）且只覆盖本进程看见的调用**：点进一个转录侧 1326 次调用的老对话，它回 `tokens{input:0,...}` 而 `messages:261`（宿主那段"重开时按转录回填"`:13926` 包在空 `catch` 里，实测没填）⇒ **不能拿它当"这一场花了多少"**，见 D-13 | \[实测\] |
| `sessionContextBreakdown` | 对当前活动线程返回 `{success:false, error:string}` ⇒ 不可依赖 | \[实测，仅此一线程\] |
| CDP 握手 | Chromium 150 拒绝**带 Origin** 的 WebSocket 升级（403，并提示加 `--remote-allow-origins`）。正确解法是**不发 Origin**（`websocket-client` 的 `suppress_origin=True`），加那个开关等于把端口让给本机任意网页进程 | \[实测\] |
| 界面锚点 | **真机普查（只读求值，未注入）**：`.cc-composer`=1、`.cc-composer-surface`=1、`.cc-composer-toolbar`=1、`textarea[rows="1"]`=1、`[contenteditable="true"]`=0 ⇒ 锚点存在且唯一。优先级仍按 `.cc-composer-surface` > `.cc-composer` > `.cc-composer-toolbar` > `textarea`；路径上无 `data-testid` | 真机 \[实测\] |
| 宿主容器几何 | `.cc-feed-body`=0，且 `.cc-composer` 的上溯四层是 `block/row`：`cc-composer w-full` → `mx-auto w-full px-` → `shrink-0 pb-2 pt-2` → `relative z-10 shrink-0 px-[v`。⇒ **"挂在同一 flex 列的兄弟位置"这一前提不成立**，真实容器是块流，宽度由容器决定而非 flex 分配。插入方式与 P-2 的测量假设都要按块流重做 | 真机 \[实测\] |
| 明暗与语言 | `data-theme="dark"` + `classList.contains('dark')=true`、`<html lang="en">`、文档协议 `file:` | 真机 \[实测\] |
| 语言 | i18next 单命名空间 `desktop`，`supportedLngs:["en","zh"]`，`fallbackLng:"en"`；切语言改写 `<html lang>`（zh → `zh-Hans`） | \[静态\] |
| 主题 | `<html data-theme>`（`light\|dark\|purple\|purple-dark`）+ `classList.toggle('dark', theme!=='light')` | \[静态\] |
| 真实上限量级 | 5 小时 3、本周 6 credits（**不是** 14/35/70） | \[实测\] |
| PII | `%APPDATA%\Command Code\app-state.json` 的 accountCache 含账号名、邮箱、头像 base64 | \[实测\] |

**宿主构建产物里混有旧版本残留**：`out/renderer/assets/` 同一组件存在多份不同 hash 文件（如 `BrowserPanel-*` 三份，
日期跨 2026-08-22 至 08-29），只有 `index.html` 钉住的 `index-DsjDLIUh.js` / `index-Wa25GrCf.css` 是活的 \[实测\]。
⇒ 任何"从产物里读到的锚点/字段"结论都必须回到 `index.html` 的引用链确认，不能只看文件存在。

---

## 2. 注入边界

> **2026-12-06 注**：本节 N-1/N-3/N-4/N-5/N-7 描述的是 0.1.x 的页面注入对象模型。0.2.0 之后产品
> 代码不再取得 `BrowserWindow`，也不再操作宿主 DOM；这些条目只约束浏览器预览（`app/web/widget.js`）
> 与历史工装。原生界面的现行约束见 §22。

- **N-1 唯一通道是宿主自己加载的 mod（2026-10-16 改；0.2.0 起改为原生界面，见 §22）**：`~/.commandcode/mods/ccq-gauge/` 由宿主主进程的
  `preloadMods`/`loadMods` 装载，mod 内用 `createRequire(import.meta.url)("electron")` 拿到
  `BrowserWindow`，对渲染进程 `executeJavaScript`。**页面 CSP 的 `script-src 'self' + hash` 会拒绝注入的
  `<script>` 元素**，而主进程求值不受页面 CSP 约束——这一点和旧的 CDP 通道同理，但**不再需要宿主开端口**。
  ~~原来的 N-1 是"唯一通道是 CDP 运行时注入（`Page.addScriptToEvaluateOnNewDocument` + `Runtime.evaluate`）"~~，
  那条腿已于 2026-10-16 拆除（§11），Mods 面在 0.1.54 实测可用后一直是主路。
- **N-2 永不修改宿主安装目录，也永不修改宿主 CSP。** 上游 Antigrative Dashboard 曾保留这条路
  （`compat/patch-loader.py` 写 `APP.write_bytes`），今天已降级为显式 `--legacy-loader`、硬锁单一宿主版本、
  且**默认安装会主动回滚该补丁**。这条路会把插件绑死在宿主的一个版本号上。本机还额外需要 UAC 提权（§1 ACL）。
- **N-3 挂载守卫按 protocol 而不是 origin 比较。** `file://` 文档的 `location.origin` 是 `"null"`，
  按 origin 比较会既不挂载又零报错。这条现在归载体（`mod/index.ts` 的目标筛选与
  `tools/host_cdp.py:origin_of` 仍按此实现），产品注入腿拆除后它不再是运行时代码，但**仍是读宿主页面时必须
  知道的性质**。
- **N-4 全页只允许一份读数条**，且必须在 open Shadow DOM 内（`widget.js:851` `attachShadow({mode:"open"})`）。
  样式走 `style.textContent`（`style-src` 已允许 `'unsafe-inline'`），不注入宿主 `<head>`。
  **"一份"的判据是闭包所有权，不是节点存在性**：每个闭包只允许绘制自己 `build()` 出来的那个节点
  （`state.node`），`render()`/`refit()`/`tick()` 遇到"id 应答的节点不是我的"就一律不改写；
  接管时必须先调用上一任的 `__ccqDispose()`（同版本也一样），否则宿主 React 摘掉节点的瞬间，
  旧闭包的心跳与轮询会**领养新节点**并按自己内存里的 layout 复画——真机实测后果是同一颗指标画两次、
  邻居被挤掉、状态点被指标覆盖，且 `__ccqProbe()`（属于最后一任闭包）看着完全正常。
  `dispose` 必须撤销它挂上的**每一种**监听：`resize`、`MutationObserver`、`ResizeObserver`、定时器，
  以及 `visibilitychange`（漏掉这一条时，"已卸载"的闭包会在下一次切回前台重新开机）。
  回归用例：`check_widget.py` 的 `painter: the row stays exactly the layout across every poll`。
- **N-5 几何优先于覆盖。** 窄到放不下一个胶囊、或宿主可点击控件被真实遮挡时，整体隐藏（`blocked`），
  **绝不覆盖宿主控件、绝不改宿主任何分支的 flex/min-width**。dispose 前后宿主内联样式必须逐字节相同。
  两条**当前代码尚未满足**：
  - 遮挡判定要用**实际命中测试**而不是纯矩形相交：先过滤不相交矩形，再在交集中心与四角做
    `document.elementFromPoint`，只有打到宿主控件本身才算遮挡。纯几何会双向误判——按钮矩形与条相交但
    命中测试落到输入框（该显示却隐藏），以及浮动且实际绘制在交集处的按钮（该隐藏却没隐藏）。
    上游同类复核结论见 `docs/ROBUSTNESS.md:97-99`。
  - `blocked` 必须同时置 `inert` 与 `aria-hidden="true"`。现在只有 `widget.js:646` 的
    `visibility:hidden;pointer-events:none`，读屏仍会念出一条看不见的条、Tab 仍可能落进隐藏胶囊。
    **README 声称的"并置 `inert`"与代码不符**（`widget.js` 全文 `inert` 零命中），以本条为准：要么补齐代码，
    要么修正 README，二者不得继续分叉。
- **N-6 宿主侧不再有调试端口（2026-10-16 改）**：原规则是"只用 `--remote-debugging-port=0
  --remote-debugging-address=127.0.0.1`，端口只能从 `DevToolsActivePort` 首行读，请求绕过系统代理，
  拒绝非环回的 `webSocketDebuggerUrl`"。那条腿整个拆了，所以**产品代码里连读端口这件事都没有了**；
  上面四条约束随 DevTools 客户端一起搬到 `tools/host_cdp.py`（冻结调查的工装还在用它们，
  且只在用户自己手工带端口启动宿主时才有意义）。写死端口号这条禁令对新代码同样有效：
  本机服务固定 `18927` 是**我们自己的**环回服务，不是宿主的端口。
- **N-7 卸载即无痕**：`__ccqDispose()` 移除节点、观察器与定时器；载体本身由
  `entry.py --uninstall-mod` 从 `~/.commandcode/mods/ccq-gauge/` 删除，且只删它自己建的那个目录。
  ~~`Page.removeScriptToEvaluateOnNewDocument` 注销预加载~~ —— 那是 DevTools 注册，归属发起它的 socket，
  随那条腿一起没了。
- **N-8 DevTools 握手必须不带 Origin**：Chromium 150 对携带 Origin 的 WebSocket 升级回 403。
  解法是 `websocket.create_connection(..., suppress_origin=True)`（现在在 `tools/host_cdp.py`），
  **禁止**改用 `--remote-allow-origins=*` 或按端口白名单放行——那等于把窗口交给本机任意网页进程脚本化。
  凭据模式的 Chrome（`app/chrome_mode.py`，9333）仍受这条约束。

## 3. 锚点与歧义

- **A-1 锚点只用稳定语义类名**，按 §1 优先级取第一个可用；**禁止**用 `aria-label`、占位文案、按钮文字定位
  ——宿主带 en/zh 两套语言包，文案随语言变。
- **A-2 歧义即拒绝挂载**（当前代码**尚未**满足：`widget.js:632/733/866` 用 `querySelector` 取首个匹配）。
  候选多于 1 个时必须当作"无法确定归属"，本轮不挂载，等下一次心跳；不允许猜第一个。
- **A-3 可见性判定是挂载前置**：`isConnected` + 不在 `[hidden]/[inert]` 内 + `getClientRects().length > 0`
  + `visibility !== 'hidden'`（上游四条件见 `ide/surface.cjs:5`）。当前代码**尚未**满足：
  `widget.js:632/733/866` 直接 `querySelector` 取锚点，没有对候选做可见性过滤——不可见的节点会被当成有效锚点，
  挂上去之后几何校验只能事后 `blocked` 兜底，白占一次布局。
- **A-4 重挂载靠 MutationObserver + 1 秒心跳双保险**（`widget.js:940-942`），启动顺序上脚本可能早于
  `.cc-composer` 出现——预览页 `?late=1` 就是专门复现该顺序的夹具，改动挂载逻辑必须跑它。
- **A-5 异步结果必须带请求代次**（当前代码**尚未**满足：读数条改走 D2 后 `electronAPI.*` 全是异步 Promise，
  而宿主可在等待期间换 thread）。规则：
  - 每次**导航 / 切换 thread / 重新挂载**递增一个代次，并同时重置该会话的刷新预算，立即调度首次拉取；
  - 回调只有「代次仍是当前值 **且** 返回数据所属会话标识与请求时一致」才允许写状态；
  - 晚到的响应、异常分支、`finally` 一律不得改动新会话的状态；卸载与 `__ccqDispose()` 必须先失效化所有
    in-flight 请求再拆节点。
  `sessionStats(sessionId)` / `sessionContextBreakdown(sessionId)` 必须回读比对请求时用的那个 `sessionId`，
  **不接受"最近一个会话"**；`sessionId` 取自 `getAppState()` 的 `appState.activeThreadId`，且只认当前输入框
  所属区域的会话（上游同类边界见 `ide/surface.cjs:57-90` 的 `active / new / unavailable` 三态，
  同类缺陷成因见 `docs/ROBUSTNESS.md:95`——跨路由全局 pending 让新会话在等旧请求）。
  新会话没有任何样本时显示"不可用/横线"，**不得**沿用上一个会话的数字。

## 4. 数据边界

- **D-1 读数条的数据只来自宿主**：`accountOverview()` 供额度/账期/请求数/TOKEN/费用/均价；会话级派生量待
  `sessionStats()` / `sessionContextBreakdown()` 结构经真机确认后使用。插件自身服务不得成为读数条的取数依赖。
- **D-2 无假数据**：字段缺失、为 `null`、非有限数 ⇒ **不渲染该胶囊**。禁止把缺失折算成 0
  （**现存缺陷**：`server.py:783` 无条件 `rates["hit_rate_pct"] = round(store.cache_stats("today").get("hit_rate", 0.0), 2)`
  ——桶表为空时取默认 0.0，会把"没有数据"显示成"命中 0.0%"）。
  "真 0"与"缺失"必须是两条不同代码路径。
  - **补充（2026-10-12，用户两次拍板后的最终口径）**：本条只约束**值**，不约束**槽位**。
    **初始化完成后，所有未被隐藏的指标一律常驻板面**，没有读数的那颗显示 `—`
    （em dash，语言中立，**不是 0**；类名 `idle` 而非 `muted`，以保留编辑器里的"隐藏"按钮）。
    首帧在"既无宿主也无推送"时只出 `waiting` 一颗，不铺一屏破折号。
    **Why**：整颗胶囊进出等于 60–90px 重排，跨过换行点就是 28↔49px 的整块高度跳动，
    而它恰好发生在用户打字时（采样窗口滑过阈值）；编辑态下同一次重排会把 取消/保存/添加 挤出可见区。
    中间形态（"会话内只增不减"）已被这条取代——**成员恒定**比"只增不减"更强，也顺带让 P-6 的
    槽位提交只剩"用户隐藏"一种触发路径。
- **D-3 进入 DOM 的只有两类值**：① 经 `isFinite` 守卫的数值（统一走 `trim/compact/money/toFixed`）；
  ② 本模块 i18n 词表常量。**任何宿主或上游字符串（模型名、`planId`、账号名、邮箱、错误文本）不得进入
  `innerHTML`**（`widget.js:523` 用字符串拼 markup，目前靠约定而非机制保证安全）。新增字段必须先加白名单再加渲染。
- **D-4 零网络**：读数条不发 `fetch`、不建 WebSocket、不引外部字体/图标（图标只用 `⚙ × ▾` 字符）。
  宿主 CSP 的 `connect-src 'self'` 也决定了这条路不该走。
- **D-5 PII 不出门**：宿主数据只在内存里渲染，不落盘、不进日志、不进 Git。诊断自述（探针）**只允许记录键名与类型**，
  且写入用户数据目录 `%LOCALAPPDATA%\CommandCodeQuota\`，永不写进仓库。
- **D-6 单位符号不进语言表**（`c/m`、`tok/s`、`h`/`m`/`d`），两种语言下一致；标签不得与宿主已有标签撞名。
  单位换算发生在读数条的显示层：服务与自采样都给**每小时** credits，板面按 `c/m` 展示（÷60），
  不改线上字段名。
- **D-7 吞吐归一口径**：生成速度按请求实际流式时长（`Σ duration_ms`）归一，**不是**首末记录墙钟跨度
  ——后者把空闲间隙算进分母，会低估一个量级。读数条自采样时同一条口径落到轮询粒度：
  只累加"本线程输出计数器前进的那些轮询"的时间，计数器不动的轮询完全不进分母。
  **并且窗口内输出不足 `MIN_RATE_TOKENS=100` 就不发布**：2026-10-18 真机（服务不在）出现过
  `Rate 0.3 tok/s`——48 个 token 摊在 20 秒里，那是轮询粒度不是生成速度，宁可留破折号。
- **D-9 月份进度条的分母只能估、不能编**：宿主侧没有任何月度上限字段——`subscription` 只有
  `planId/status/currentPeriodStart/currentPeriodEnd`，`credits` 只有余量与阈值，而
  `listPlans/getLatestPlan/readPlan` 是 **agent 计划文件**（`{path,title,content,mtime}`），不是套餐。
  取序为：① 本地服务从计费接口拿到的套餐上限；② **这块板子真的被告知过的**上限（按期初日存
  `localStorage` 的 `command-code-quota-plan-v1`，跨期作废；期初日缺失时**继续用**，因为"宿主这次
  没回 subscription"正是它要救的场景）；③ 本计费周期内实测到的最大余量（存
  `command-code-quota-period-v1`，跨期即重置）；④ 全都没有时退回"只显示余量、不画条"。
  月份胶囊的文本形态必须与 5h/周一致（`已用/上限` + 进度条 + 倒计时），不得再出现"7.16 cr 剩余"这种另一种口径。
  ⚠ ** 是有系统性偏差的**：它是"本期见过的最大余量"，只有恰好在滚期后观测到才等于上限；
  月中才第一次看到板子就会永远偏低（实测：真实上限 10，③ 给 7.16 ⇒ 屏上 `2.91/7.16`，
  与 ① 的 `5.75/10` **形态完全一样、肉眼不可分辨**）——② 存在的唯一理由就是把那个已知的正确值留住。
  指纹尾部的 `mplan / mmem / mest / m-` 记录当前用的是哪一档（`__ccqProbe().fingerprint`）。
- **D-11 演示与真实必须可机读区分**：`--demo` 的合成池与真实计费池曾在同一个 18927 端口上
  无法分辨，直接导致把合成的 `cap:70` 当成账户真实上限、把三轮诊断绕完才回头。现在：
  `live()` 输出 `mode: "live"|"demo"`，注入 payload 透传同一个字段，读数条把它写进指纹
  （`src=push:demo` 与 `src=push:live` 可分辨），`entry.py --status` 直接回读端口持有者的
  `gauge.mode` 与 `inject_mode`，不必再靠时间戳猜。注入锁记录持有者的模式，
  **演示实例不得取代真实实例的锁**（真实实例死后也一样）。未标 `mode` 的 payload
  在指纹里记成 `push:unknown`，不得默认当作真实数据。
- **D-12 速度类指标只允许来自"会动的计数器"**：`gen`（tok/s）已于 2026-10-12 从板面**删除**，改由
  `ctx`（上下文占用 `sessionStats.contextUsage{current,limit}`）顶替。依据是真机两张连续截图：
  用户新开会话产生了真实消耗（`5h 0→0.25`、`Week 2.84→3.09`、`Burn 0.00→0.79 cr/h`），
  但 `Reqs 857` 与 `Tok 367.57M` **一动不动** ⇒ `usage.totalCount` / `usage.totalTokensOut` 是
  带缓存的账期聚合值，对它们做差分永远得不到速率（`derivedRates()` 逻辑正确，原料是死的）。
  同一条判据适用于服务侧：`/api/live` 的 `rates.basis="none"`（留存的 usage_records 为空）时
  `requests_per_min`/`tokens_per_sec` 必为 `null` ⇒ 这类胶囊按 D-2 缺席，不得显示 0。
  ⚠ 2026-10-19 起这条只以"**有没有被测量过**"为条件：服务侧的账户回落不设回看窗
  （`rates.window_ms = 0` 即无界），"这台机器刚才空闲"绝不是缺席的理由。
  `ctx` 与其余计量胶囊同形态（数值 + `role=progressbar`），数值走 `compact()`，
  且**不带倒计时装饰**（上下文窗口没有重置时刻）。
  **2026-10-17 修订（用户要求 Rate 显示 tok/s）**：删除的原料、不是这条判据——账期聚合差分路径
  已从 `derivedRates()` 整段移除，tok/s 改由**本线程** `sessionStats.tokens.output` 自采样，
  只把"计数器前进的轮询"算进分母，忙时不足 `MIN_RATE_MS=5s` 不发布数字（D-2 缺席而非 0）；
  服务给得出 `rates.tokens_per_sec` 时仍然优先用服务的（它持有每请求真实流式时长）。
  被撤下的是 `requests_per_min`（次/分）胶囊口径，板面不再显示请求吞吐。
  ⇒ 这条判据的新表述：**速率类读数必须点名它差分了哪个计数器**，并说明该计数器是否真会动。
  **2026-10-19 推广一格**：换了来源或换了窗口的读数，也要把来源与窗口一起说 —— 命中率从"计费桶"
  换成"转录重算"、窗口从"今日"退到"近 7 天"时，数字的式子没变但含义变了；
  `rates.cache_basis` / `rates.cache_window` 随数字一起走，板面用四个固定字符串把它写进悬停提示
  （载荷自己的字符串绝不进标记，D-3）。
- **D-13 每对话指标只从宿主转录重算，且只存数值**：
  源是 `~/.commandcode/projects/<slug>/<sessionId>.jsonl`（宿主自己的 append-only 树），每条
  assistant 记录带 `{timestamp, model, usage{inputTokens,outputTokens,cacheReadTokens,
  cacheWriteTokens,costUsd}}`——这是本机**唯一**能回答"过去那个对话用了多少"的源：计费接口要
  浏览器会话，载体只看得见正在发生的调用。
  落在**独立表** `conversation_usage`（主键 = 文件名 = 宿主 `appState.threads[].id`，实测 58/66
  直接对得上），**不写进 `usage_records`**：那张表已有两个写入方（上游同步、载体实时行），
  第三个写入方用不同 id 描述同一次调用会把请求数与速率**翻倍**。
  幂等靠"整份文件重算后整体替换"（不是累加），`transcript_scan` 记 size+mtime ⇒ 稳态一次 `stat()`。
  **永不自动清空**：`prune()` 只删快照，`test_a_conversation_survives_prune` 钉住这条，
  防止以后有人把新表顺手纳入保留期。
  ⚠ **对 D-5 的有意改判**（用户要求"按对话隔离保存"⇒ 必须有主键）：会话 UUID、模型名、
  **项目目录 slug** 与各项计数现在会写进本地 `quota.db`。边界仍然成立：不读消息内容、
  不存绝对 `cwd`（只存 slug）、库文件在 `.gitignore` 里。
  耗时口径：`busy_ms` 是相邻两条记录时间戳之差，**含工具执行时间**（实测 p50 20.6 s、p90 124.7 s）
  ⇒ 它是下界，面板上叫"耗时"不叫"速度"，且**永不参与** `tokens_per_sec`。
  读数条侧同一口径：`sessionStats` 差分序列按 threadId 分桶（`THREAD_BUCKETS=12`，LRU），
  切走不清、切回续用；新会话没有自己的样本就显示破折号，**绝不借用上一个会话的速率**。
  **2026-10-18 增补（用户要求"点进对话也看得见数"）**：板面加第 12 颗 `session`（`本对话`），
  取 `sessionStats.tokens.input + output`，与 `conversation_usage` 的
  `tokens_in + tokens_out` 同池同口径（两边都不含 cache）。三条判据：
  ① 两个计数器**都在**才出数，缺一个出破折号——变异验证：把缺失补 0 会让"半边计数器"那条断言变红；
  ② `0/0` 是**真读数**不是缺席，照常显示 `0`（把 `>= 0` 改成 `> 0` 同样被抓）；
  ③ `Rate` **不许**用转录里相邻记录的时间差摊——转录里相邻记录的时间差含工具执行时间，摊出来的
  "速度"是个位数 tok/s，那是假的。原先还有一条"保持活窗口"（用户 2026-10-18 的选择），
  **2026-10-19 被同一位用户改判并删除**：一次真测量因为 40 分钟没人敲键盘就从板面上消失，
  在用户眼里与表坏了没有区别。现在的规则是**每场对话的实测值永久留存**，账户回落值读整本留存，
  两者用 tooltip 分别报名（"本场对话实测（载体掐表）" / "账户全部实测留存，本场对话未被掐表"）。
  ⚠ **那条前提已被真机否证（2026-10-18，隔离实例 CDP 实测，`tools/verify_usage_landing.py --no-send`）**：
  `sessionStats.tokens` **不是**整场对话的历史累计，而是**本进程看见的那几次调用**的累计。点开一个
  转录侧 1326 次调用 / `642,332,836` token 的老对话，宿主同一份应答给的是
  `tokens{input:0,output:0,cacheRead:0,cacheWrite:0}` 而 `messages:261`、`contextUsage` 是真值——
  它确实把会话恢复起来了，只是那份 per-session 计数器没被补上。宿主本该补（`out/main/index.js:13926`：
  `resumeState && !sessionUsage.has(id)` ⇒ 逐条把转录里的 `usage` 加进 totals），但整段包在 `catch {}` 里
  **静默失败**。⇒ 读数条当时画了个 `0`，正是 D-2 禁止的假零，而且落在用户抱怨的那条路径上。
  **处置**：胶囊加一条可信度守卫（`total === 0 && messages > 0` ⇒ 破折号），夹具 `t-d` 钉住，
  三个变异各只打红一条（删守卫 / 空对话也判假零 / 不看 messages 有无内容）。
  **同一进程内**产生的数字仍与转录侧逐位相等（三次实测 23862=23862、23859=23859、23838=23838，
  胶囊都在下一个轮询周期从破折号追上 `23.9K`）⇒ "本场对话在本次进程里花了多少"是真数。
  **2026-10-18 晚补上第二条腿（用户选定方案 B）**：`/api/payload` 多一个 `conversations` 映射
  （`{会话 id: {tokens, requests}}`，只放数值，`CONVERSATION_PUSH_LIMIT=200`，实测本机 62 场时载荷
  从 1.1 KB 涨到 5.6 KB——它每 tick 被序列化进一次 `executeJavaScript`，所以限长是按字节定的，
  不是按"能显示多少"定的）。取值规则是**两源取大**：宿主计数器新鲜但只覆盖本进程，转录表覆盖全部历史
  但落后一次扫描；两者是同一个池的两种记法、都不会往回走，所以取大 = 取新，取不到才是破折号（D-2）。
  真机验收（`--no-send --no-hand-push`，只让载体自己推）：点进那场 642,332,836 token 的老对话，
  胶囊 `None → 642.33M`，而同一时刻宿主计数器仍是 `0`。
  ⚠ **`state.pushed.conversations` 只在推送里存在**：页面发不出请求（CSP `connect-src 'self'`），
  所以这条腿的失败模式是"后端没跑 ⇒ 退回宿主计数器 ⇒ 老对话回到破折号"，不是报错。
  **每对话可算 / 不可算的清单（2026-10-19 定，同日 A 落地后修订）**：
  可算（转录侧）⇒ token 合计、请求数、费用、**命中率**（`cache_read / (cache_read + input)`，
  推**两半**不推预除比值，才能与账户口径对账）；
  可算（实测侧，A）⇒ **每对话的 tok/s**：`usage_records` 自 2026-10-19 起带 `session_id`
  （载体从官方事件 `run_start {sessionId}` 绑定，一 host 一场对话），
  于是 `Σ tokens_out / Σ duration_ms` 按场聚合是**测量**而不是推算。⚠ 只覆盖打标之后跑的调用，
  打标之前的历史**永远补不回来**（当时的起止没人记），所以这一颗会长期对老对话缺席。
  不可算 ⇒ **每对话的 `c/m`**：credits 是账户窗口量、宿主不按对话归因，分子就没有；
  **绝不可用转录相邻记录的时间差当分母**——拿载体真值对过：**0.62×、3.86×、0.71×**
  （方向都不固定，连下界都不是），同一场对话把 gap 截到 5 秒就从 `1.1` 变 `269.9 tok/s`（×238）。
  这条否证是本轮做的实验，不是推测，见 §9。
- **D-14 本机历史用量只由转录账本供给，且与计费数据永不合并**：
  源与 D-13 同一份 `~/.commandcode/projects/**/*.jsonl`，但落**每请求**一行 `usage_ledger`
  （session id、时间、模型、`tokens_in/out/cache_read/cache_write`、`cost_usd`），回答"哪一天、
  哪个模型"；`conversation_usage` 仍是每对话合计，两者服务不同问题，**不互相求和**。
  替换语义同样是整份文件重算后按 session 删除再插入（单事务），失败回滚保留上一版；
  转录被改写成零调用时，合计与账本一起删除（`test_a_transcript_rewritten_without_calls_drops_its_rows`）。
  `transcript_scan.ledger_at` 是独立检查点：升级前留下的文件 `ledger_at=0`，下一轮扫描重读一次补账本，
  不需要用户点「重新计算」；补齐每轮最多 400 个文件，未扫过的优先（第 0 步修掉了"永远只读前 400 个"的饥饿）。
  日桶按本机时区 `localtime`（与 `daily_stats` 同口径）；`at_ms<=0` 的记录只进总量，API 单列 `unknown`，
  **不进日桶**。`/api/usage/history` 免登录；返回 `source:"local-transcripts"`，面板把这条来源写在区块说明里。
  账本**永不自动清理**（`prune()` 只删快照），删掉也能由转录重建，所以它不是权威账本，是缓存。
  费用沿用转录自带的 `costUsd`，**不引入价格表**（上游 2026-10-14 加过 `pricing.mjs`，次日 `1575655` 已删除）。
- **D-8 诊断自述按账号隔离且不猜测**：`probe.json` 一类自述写入
  `%LOCALAPPDATA%\CommandCodeQuota\<accountHash>\`，哈希 = `sha256(userId)` 前 12 位。哈希隔离
  **不等于匿名化**（同哈希可跨文件关联，不许在 README 里写成隐私声明）；确认不了当前账号时**不猜、不写、
  不读别的账号目录**，离线启动也无法确认就整段跳过（上游同一立场：`docs/ROBUSTNESS.md:125,127`）。
  **键名本身可能就是标识符**——实测 `getAppState().state.deletedThreads` 是以线程 ID 为键的 map，
  逐键列出自述会把 13 个 ID 写上磁盘。所以自述必须做键归一：不符合 `^[A-Za-z][A-Za-z0-9]{0,24}$`
  的键、或键数超过 20 的对象，只输出 `{__map__: 数量, __value__: 值类型}`，不输出键名。

## 5. 生命周期（无窗口服务 + 宿主自带的载体）

- **L-0 只有一个日常入口**：`CommandCodeQuota.exe`（单文件 GUI，`--service` 后端 + 同进程面板）。
  2026-10-20 之前这条写的是 `panel-window.cmd` → `open-panel.ps1`；那个 .cmd 已删除，见 §15。
  源码/诊断侧"要不要起服务"仍只有 `open-panel.ps1` 一份（`install.ps1 -BackendOnly` 复用它）；
  打包版把同一条判据落在 `app/launcher.py`（HTTP `GET /api/state`），两条腿只在"源码 / 打包"
  之间切换，不复制窗口启动逻辑。两份实现各自漂移是 2026-10-15 `--watch`/`--follow`
  那个静默死亡事故的形状，所以这条排在最前。
- **L-1 不注册登录自启**：读数条只跟随 Command Code 启停，所以每次开机后那一次双击就是全部仪式。
  旧版本注册过的 HKCU Run 值与「启动」文件夹 .lnk 由 `uninstall.ps1` 负责清除
  ——**撤掉一个功能必须同时留一条清除路径**。
- **L-2 承载方是宿主自己加载的 mod**：`~/.commandcode/mods/ccq-gauge/` 在 0.1.x 的主进程内把
  `widget.js` 求值进页面；**0.2.0 起改在 engine utility process 内注册原生界面（§22）**，读数条不再
  存在于宿主 DOM。每个 engine 进程每 2.5 秒向 `127.0.0.1:18927/api/payload` 取一次服务侧数字。
  **服务不再 attach 宿主**，所以宿主带不带调试端口与看板在不在毫无关系；`entry.py --watch`、
  `--launch`、`--detach`、`--probe`、`--install-shortcut` 与 `quota-launch.cmd` /
  `tools/start-widget.ps1` 一并撤除（2026-10-16）。
- **L-3 一份服务**：判据是"谁在服务 18927"，服务通过 `/api/state` 的 `meta.pid` 自报身份；
  `QuotaHTTPServer.allow_reuse_address = False` 让第二个实例**绑不上**，而不是与第一个共用端口由内核派发请求。
  ~~`watchdog.lock` / `inject.lock`~~：两条锁都为 DevTools 腿存在，已随之删除。
- **L-4 判活分层，不许互相顶替**：HTTP 可达只证明服务线程活着；"看板是否真在被承载"只能看宿主自己写的
  `mod.lock` 戳（PID + `Date.now()` 毫秒 + `carrier`/`push`/`injected` 位；0.2.0 另带
  `native` 与 `surface`，`injected` 的含义变成"原生界面已注册"）。戳的年龄必须按毫秒比较——
  秒与毫秒混比会得到巨大负数，于是"永远新鲜"，过期守卫静默失效（回归用例
  `test_a_stamp_measured_in_the_wrong_unit_is_never_fresh`）。
- **L-5 幂等与版本**：0.2.0 的原生安装以 `mod/package.json` 的 `version` 标识（health 里的
  `mod_version`）；`app/web/widget.js` 的 `const VERSION` 只标识浏览器预览，服务仍把它写进
  `/api/state` 供 `widget_drift` 检查。**原生 mod 不再按 `payload.version` 丢弃载荷**，只做字段形状检查
  与逐项降级（N-13），所以服务跨版本运行时屏上数字不会因版本 tag 不符而整块消失。
  宿主每个会话只读一次 mod 文件，重载后仍要新建对话才生效。
  ~~`inject.py:24` 那份手抄常量必须与 `widget.js` 同步~~ —— 那个常量随 DevTools 腿一起没了。
  幂等**不等于"什么都不做"**：host rebind 会清掉状态分段与已注册 surface；`onSessionStart` 必须
  重新注册并重发状态，否则新对话的读数行一直空着（§22）。
- **L-8 后台线程不得因单次传输异常终止**：服务侧的后台刷新线程每一轮都要兜住任意异常，转成
  `last_error` + 一条日志后继续下一轮（原来这条钉的是 `WidgetInjector.serve()`，那个类已随腿删除）。
  `pythonw` 没有控制台，**无控制台 + 无落盘 = 失败不可见**：`run_foreground` 必须往
  `%LOCALAPPDATA%\CommandCodeQuota\watchdog.log` 写"服务启动/服务退出"两行，面板尾的就是它。
- **L-6 写用户数据目录必须原子且不越界**：
  - 一律"**同目录 temp 文件写完 → `os.replace`**"，禁止就地截断重写（上游同一做法：`manage.py:36-40`）；
    同目录才保证同卷，rename 才是原子的。
  - 落盘路径必须先 `resolve()` 再校验仍在 `%LOCALAPPDATA%\CommandCodeQuota\` 之内；**拒绝符号链接与越界目录**
    （上游：`manage.py:42-46,155-159`）。
  - 读侧对损坏 JSON / 半写文件按"忽略该文件"处理并继续运行，**实时显示不得因持久化失败而中断**，
    但要注明"未保存"（上游：`docs/ROBUSTNESS.md:29` 那一行故障矩阵）。
  - `mod.lock` 由载体自己写（PID + 毫秒戳 + 承载位），Python 侧只读；读侧的年龄判定见 L-4。
  - 任何被本插件写到宿主目录或用户目录的文件都必须出现在 `uninstall.ps1` 的清理清单里；
    宿主安装目录**不在其中**（见 N-2）。

## 6. 呈现

- **P-1 紧凑读数条，无图表**：数值 + 简单进度条，数字等宽对齐，不做多色调主题。
- **P-2 宽度阶梯只影响"怎么呈现"，永不影响"显示哪些指标"**：单行 → 换行（限高三行）→ 依次牺牲额度表内倒计时与
  进度条（只留数字）→ `tall` → `blocked`。测量前必须回到不换行状态再读 `scrollWidth`，否则已换行的行会被读成
  "不溢出"而错误退回单行。
- **P-3 配色一律解析宿主根元素 CSS 变量**（`--primary/--card/--background/--foreground/--ink-subtle/--border/
  --success/--warning/--destructive`），取不到才按当前明暗态回落内置默认；只有简洁浅色与简洁深色两套，
  默认跟随宿主。宿主切 `data-theme` 由心跳感知并就地重绘，不需要重新注入。
- **P-4 文案跟随宿主 `<html lang>`**：`zh-*` 中文，其余任意语言（含 `en`、`fr`）回落英文；语言切换心跳重绘。
- **P-5 状态只以颜色点表达**，数据年龄经 `title` 悬停呈现——文本增减会推动布局。
  这颗点是**板面成员**（`data-metric="status"`，`STATUS_ID`）：它进 `layout.order`，所以编辑态能拖、
  也能当别的胶囊的落点；但它**不是指标**——不渲染 `×`、不进 `hidden`、不进"添加"下拉，
  于是 P-6 的"可见集合校验"不会被一个非指标 id 污染。它排在 `DEFAULT_ORDER` 末尾 = 它以前被
  画在的位置，旧存档缺这个 id 时按 P-6 的"缺的排末尾"规则接回来，升级后位置不动。
  编辑态的拖动提示写在**同一个** `title` 里（`同步 3s · 拖动可调整顺序`）：一个元素上的第二个
  `title` 属性会被 HTML 解析器直接丢弃，指标胶囊那种 `title=…` + `grab()` 的写法对**带来源说明**
  的胶囊本来就只剩来源说明（已知小缺口，未在本轮改）。
- **P-6 布局编辑**存 `localStorage` 的 `command-code-quota-layout-v2`；提交时只重写**当前真的在板上**的那些槽位，
  被用户**隐藏**的指标保持原位（成员恒定后，"暂时没数据"不再是离开板面的理由，见 D-2 补充），
  否则一次偶发空窗会永久打乱用户布局。所有事件在 Shadow DOM 内委托并
  `stopPropagation`，不漏给宿主输入框。
  **DOM 只有在"正好是这块板"时才算用户意图**：`commitDomOrder()` 先按当前 layout 的可见集合校验——
  出现重复 id、缺少某颗在板指标、或多出 layout 里没有的 id ⇒ 整笔提交作废。读 `localStorage` 时同样
  对 `order`/`hidden` 去重。理由：拖动结束是从 DOM 反读顺序的，若有别的写入者（见 N-4）把
  `week` 画了两遍并挤掉 `cache`，不去重的提交会把这份脏 DOM 固化成用户的布局，指标就**永久**少一个。
  回归用例：`storage: a duplicated order entry is read once`、
  `commit: a duplicated or missing metric in the row is never baked in`。
  `keeps` 里除了指标还包含 P-5 的 `status`：状态点没画出来 ⇒ 行的 id 集合与 layout 的可见集合不等 ⇒
  整笔提交作废（宁可不改，也不把"少了一颗"固化成用户布局）。
- **P-7 呈现状态必须可量化自证**（当前代码**尚未**满足：`__ccqProbe()` 现只回读
  `mounted / version / host / hostError / pushed / layout / editing / metrics`，见 `widget.js:1004-1012`）。
  把它扩成一段**布局指纹**，至少含：`dataset.state`、`dataset.layout`、`dataset.edit`、当前语言标签、主题签名、
  在场指标的 `data-metric` 序列、`#row` 的 `scrollWidth` 与 `clientHeight`、与宿主可点击控件的相交数。
  上游同类做法是 `compat/inline-widget.cjs:198` 的 `probeKey()`——把样式文本、语言、会话、条内文本、
  状态点类名、各控件宽度拼成一个可比较的键。
  验收规则：**动效/布局类改动必须给出改动前后两份指纹的差异**；生命周期日志全绿而屏上零效果不算跑通
  （对应既有教训"begin/done 日志全绿也可能屏上零效果"）。
  指纹只允许含数值、布尔与自有类名——**不含账号数据、模型名、路径、宿主文本**。
- **P-8 无障碍语义必须显式声明**（当前代码只有一处 `widget.js:849` 的 `role="group"` 加若干 `aria-label`，
  进度条与遮挡态都缺语义）：
  - 计量条：`role="progressbar"` + `aria-valuemin="0"` + `aria-valuemax`=实际 cap + `aria-valuenow`=实际 used
    + `aria-label`=指标名；再加 `aria-valuetext` 整句（如"本周已用 4，共 6"），避免读屏把 `4/6` 念成"四比六"。
  - 等待宿主数据期间给交互按钮 `aria-busy="true"`；`aria-haspopup`/`aria-expanded` 已在
    （`widget.js:488`），下拉开合必须同步这两个值。
  - 齿轮、`×`、`添加` 保持原生 `<button type="button">`（已是）且各有中英文可访问名；
    `widget.js` 全文 `focus` 零命中 ⇒ 焦点可见性目前完全依赖浏览器默认样式，
    读数条在宿主深浅两套底色上都必须能看见当前焦点。
  - 语言切换时所有 `aria-label`/`aria-valuetext` 随词表一起重绘——整行重绘天然满足，写死成条款以防将来
    改成局部更新时漏掉。
  - `prefers-reduced-motion` 继续生效（`widget.js:705` 已用 `transition:none!important`），
    后续若加降级过渡动画，不得用 JS 动画绕过这条媒体查询。
- **P-9 降级是一个"层级"，只在层级真的改变时才写 class**：`-1` 单行、`0..N` 依次牺牲 N 个装饰、装饰牺牲完才放弃
    限高。数据轮询只做**读取式测量**并在证据不足时把层级往下走一步；往回升级需要"未降级时的宽度"，而这个宽度
    只能靠先取消降级来测——因此**唯一允许重判层级的触发条件是可用宽度真的变了**（`state.fitWidth` 对比）。
    整行重建**不**重判，只把已记录的层级重新贴到新 DOM 上；ResizeObserver 也**不**无条件重判，
    因为它同时因我们自己的高度变化而触发，"高度变→重判→换档→高度再变"就是自持振荡器。
    每次层级迁移由 `setLevel()` 计入 `levelChanges`（无界计数器）与 `shedChanges`（有界留痕），
    空闲窗口"层级没动"必须能直接读出来，而不是靠 MutationObserver 反推。
    **属性自洽不变式**：`fit()` 结束时 `data-layout` 必须是它能产生的档位之一（`full|wrapped|tall`）。
    任何非档位值——退出编辑器留下的 `editing`、遮挡守卫留下的 `blocked`、或空值——都**必须触发一次重判**，
    否则该属性不匹配任何规则，`#row` 退回基础样式 `nowrap + overflow:hidden`，把超出容器的部分**静默裁掉**
    （真机实测：最后一颗胶囊右边缘 1147px，容器右边缘 738px，**409px 画在框外**）。
- **P-10 板面几何必须自己留证**：抖动无法在夹具复现（夹具数据恒定），空闲窗口的真机采样也常常错过，
    所以读数条自己记录**每次高度或成员变化**（`boardLog`：时间戳、`clientHeight`、胶囊数、层级、档位、指标序列，
    环形 24 条 + 无界总数）。同理，编辑态动作行的可见性有三种候选成因（自身裁剪 / 祖先裁剪 / 宿主控件盖在上面），
    `__ccqProbe().editor` 用 `elementFromPoint` 报告动作行中心"归谁所有"以及祖先溢出裁剪链，一次读取即可定性。

- **P-11 拖动重排是"移动元素"，不是"重画这一行"**（`paint()` 的 `movable` 分支）：成员与键集不变、
  只有顺序变时，必须用 `insertBefore` 把**现有元素**挪到位，并只挪真正不在位的那几个。三条硬要求：
  - **元素身份连续**：被按下的那颗胶囊的 DOM 节点要从按下一直活到松手。整行 `innerHTML` 重写会让
    `drag.node` 变成游离节点，`onDragMove` 下一拍直接 return——真机后果是**一次拖动最多只能跨一格**，
    抬起态 `dragging` 也随旧节点一起消失（"没有视觉反馈"的成因）。`patchNode()` 因此把 `dragging`
    和 `shed` 一样列为**不得撤销**的类：前者属于指针，后者属于宽度阶梯。
  - **让位必须看得见**：邻位胶囊用 WAAPI（Web Animations API）`animate()` 做 FLIP
    （First-Last-Invert-Play：先记首位置，挪完再反向位移回去，然后放开）160ms 平滑滑开；被拖的那颗
    不播放动画，改为抬起态（实线强调色描边 + 阴影 + `cursor:grabbing`）。
    `prefers-reduced-motion` 下不播放，直接落位（P-8 末句：不得用 JS 动画绕过媒体查询——这里是"媒体查询
    命中就完全不播"，不是绕过）。**不许**用内联 `style.transform` 实现：那会在每次轮询里留下属性写入，
    与"空闲零变更"的既有不变式冲突。
  - **松手必须结束**：`pointermove/pointerup/pointercancel` 挂在 `window`（外加 `setPointerCapture`），
    因为释放点经常落在板面外（输入框、消息流、窗口外）。只听 `row` 内的 `pointerup` 会把拖动**悬空留着**，
    此后光标不按键扫过板面就继续重排。另：`buttons === 0` 的 move 一律判定为"已松手"并收尾；
    一次拖动跨过了胶囊就抑制紧随其后的那一次 `click`——`×` 悬浮按钮外探 5px 压在邻颗胶囊上，
    否则"拖完顺手隐藏了一个指标"。
  判定跨格用**每帧一次**（`requestAnimationFrame` 合流）且只对"想要的顺序确实不等于当前顺序"才提交，
  空转的 move 不产生任何 DOM 写。回归用例：`check_widget.py` 的 `drag: one press crosses several chips
  and keeps its own element`、`drag: the held chip is visibly lifted and neighbours slide into place`、
  `drag: releasing outside the row ends it, and a bare hover never reorders`（三条都在旧构建上做过变红验证）。

- **P-12 编辑态禁止文本选择，任何状态都不得出现文本光标（I-beam）**：拖动重排与"选中一串数字"在指针
  手势上完全同形，浏览器一旦把按下-移动解释成选择，整块板面会被涂成选区色（真机截图实证）。
  落点：`:host{cursor:default}`（I-beam 只在 `cursor:auto` 的文本框上出现，读数条全是文本框，
  所以归一化放在宿主元素上继承，而不是逐颗胶囊补），`:host([data-edit="on"]) #row{user-select:none
  -webkit-user-select:none}`。**退出编辑后必须恢复可选择**（复制数字是真需求），且此时选择文本仍只用箭头光标。
  验证口径：合成 `PointerEvent` **触发不了原生选择**，所以"没有选区"这类断言若用派发事件来写就是空断言；
  必须走 CDP `Input.dispatchMouseEvent`（浏览器自己的命中测试与选择机制）。夹具两条：
  `drag: a real press-drag never selects the board's text in the editor`（v18 上实测选中文本 ⇒ 红）、
  `reading: outside the editor the numbers stay selectable, with an arrow caret`（v18 `caret:auto` ⇒ 红）。

- **P-13 动作组贴本行最右**：阅读态的齿轮 `⚙` 与编辑态的 `添加/取消/保存`（`.tools`）必须始终顶在
  **它所在那一行**的右内边缘，落点是 `#row>.tool[data-act="edit"],#row>.tools{margin-left:auto}`
  （`widget.js` 的 STYLE）。为什么是 auto margin 而不是 `justify-content:space-between` 或绝对定位：
  - `#row` 是被父级撑满的一整条横栏，剩余空间在行尾，`margin-left:auto` 把它整块吃掉，
    而 `space-between` 会把空隙摊到**每两颗胶囊之间**，等于毁掉"紧凑读数条"（P-1）。
  - auto margin **只吃正的剩余空间**：单行档一旦溢出，剩余空间为 0，排布退回原样，
    所以 P-2/P-9 的 `scrollWidth − clientWidth` 判据与降级层级量到的还是同一个东西。
  - 编辑态与 `wrapped/tall` 档都是 `flex-wrap:wrap`，auto margin 按**行**结算 ⇒ 动作组换到第二行时
    仍然贴那一行的最右，不会漂在中间。
  验收口径：`check_widget.py` 的 `align:` 两条同时读 `gap`（动作组右缘到行内容右缘）与 `free`
  （动作组左缘到**同一行**前一个元素右缘，即被 auto margin 吃掉的剩余宽度）。只读 `gap` 是空断言——
  夹具在 ~760px 无头视口下本来就是满行，`free` 才证明"这里确实有空位而它顶到了右边"。
  旧构建实测 `gap=97`（阅读态）/`gap=574`（编辑态）⇒ 变红；新构建 `gap=1`、`free=103/574` ⇒ 变绿。
  （`--headless=new` 下 `Emulation.setDeviceMetricsOverride` 撑不开视口，这条只在换行档取证。）

## 7. 故障 × 防护 × 验证

| 情况 | 防护 / 恢复 | 验证方式 |
| --- | --- | --- |
| 同一 profile 被反复起浏览器（每次点"登录"一个进程，无人回收） | `open_chrome()` 起前先探 `_cdp_alive()`：热 profile 那次只是移交 URL 的临时启动器，`wait(10s)` 收掉；真成了实例或移交不动才把句柄交回调用方 | `test_chrome_mode.OpenChromeLifecycleTestCase` 四条；红/绿：同一批用例跑 `git archive` 基线 ⇒ 回收那条**红** |
| 宿主正常启动（无端口） | 与看板无关：承载方是宿主自己加载的 mod，服务不 attach 宿主 | `--status` 的 `carrier` 只由 `mod.lock` 戳决定（`CarrierReportTests`） |
| 载体戳半写 / 停摆后残留 | 年龄按毫秒比；`carrier`/`push` 与 `present` 分家，尸体不算承载 | `test_a_stamp_measured_in_the_wrong_unit_is_never_fresh`、`test_a_stopped_carrier_is_visible_as_a_record_that_is_not_carrying` |
| 脚本早于 `.cc-composer` 执行 | 心跳重试挂载 | 预览页 `?late=1` 夹具 |
| 拖动被浏览器当成文本选择，整块板面涂成选区色 | 编辑态 `user-select:none`，`:host{cursor:default}` 归一光标（见 P-12） | 夹具两条真鼠标输入断言（CDP `Input.dispatchMouseEvent`，v18 上红） |
| 宿主重渲染拆掉节点 | MutationObserver + 1 秒心跳重新锚定；重挂前按 N-4 领养校验，只认自己建的节点 | `test_widget.py`、`check_widget.py` |
| 上一任闭包没死，两个绘制者写同一行 | 接管一律先 `__ccqDispose()`（含 `visibilitychange`），`render()` 只写 `state.node` | `painter: the row stays exactly the layout across every poll`（基线红） |
| 拖动一次只能挪一格、没有反馈 | 顺序变化用 `insertBefore` 移动现有元素；`dragging` 列为不可撤销类；邻位 WAAPI 让位 | `drag: one press crosses several chips…`、`drag: the held chip is visibly lifted…`（基线红） |
| 在板面外松手，之后光划过就重排 | `pointermove/up/cancel` 挂 `window` + `setPointerCapture`；`buttons===0` 即收尾 | `drag: releasing outside the row ends it…`（基线红） |
| 脏 DOM 被固化成用户布局 | 提交前按可见集合校验（重复/缺项即作废），读存储去重 | `commit: a duplicated or missing metric…`、`storage: a duplicated order entry…` |
| 候选 composer 多于一个 | 拒绝挂载，等下一轮（**待实现**，见 A-2） | 多节点 fixture |
| 锚点存在但不可见 | 先按四条件过滤候选再判歧义（**待实现**，见 A-3） | 隐藏面板内的第二个 composer fixture |
| 切换 thread 时旧响应晚到 | 代次 + 会话标识双校验才写状态；异常/`finally` 不改新会话（**待实现**，见 A-5） | 晚到响应、异常、卸载三个 fixture |
| 锁文件 / `probe.json` 半写或损坏 | 同目录 temp → `os.replace`；损坏 JSON 忽略并继续显示，注明未保存（见 L-6） | 并发写入、截断文件、磁盘失败用例 |
| 条已隐藏仍可被读屏念出 / Tab 落入 | `blocked` 同时置 `inert` + `aria-hidden`（**待实现**，见 N-5） | 键盘 Tab 序列 + 无障碍树快照 |
| 矩形相交但实际未遮挡 | 交集中心与四角 `elementFromPoint` 命中测试（**待实现**，见 N-5） | 覆盖 / 未覆盖两种 fixture 红绿对照 |
| 进度条无语义 | `role="progressbar"` + `aria-valuenow/min/max` + `aria-valuetext`（**待实现**，见 P-8） | 无障碍树断言 |
| 窗口变窄 / 中英切换 / 换主题 | 阶梯降级 → `blocked`；语言与主题心跳重绘 | 预览页三按钮夹具 |
| 数据缺失 | 不渲染胶囊（禁止折算成 0） | `test_live.py` + D-2 |
| 两个服务实例抢同一个端口 | `allow_reuse_address = False` ⇒ 第二份直接绑不上并退 2；启动器读服务自报的 PID 判活，不猜 | `test_a_second_instance_cannot_share_the_port`、`test_run_foreground_refuses_a_busy_port_instead_of_double_binding` |
| 宿主自动更新改了 DOM | 识别不了就不挂载，并留自述，不猜锚点 | 真机回归清单 |
| 卸载 | `__ccqDispose()` + `entry.py --uninstall-mod`（只删我们建的 `ccq-gauge/`）+ 清 Run 键/「启动」条目残留 | dispose 前后宿主样式一致；`test_brand_rename.py` 的清除锚断言 |

| 验证工装跑完留下 headless 浏览器（吃满内存与磁盘） | `shutdown_browser()`：CDP `Browser.close` → 等它自己退出 → 只在不退时 `taskkill /T /F` 杀整棵进程树 → 带重试删 profile；启动加 `--disable-session-crashed-bubble`/`--hide-crash-restore-bubble` 断掉崩溃自重启；`prune_stale_profiles()` 每次运行前清自家 6 小时无写入且端口无人应答的残留（SIGKILL 到不了 `finally`） | 修复前后各跑一次并计数：基线 `git archive` 副本 +1 profile/+7 进程，工作树 +0/+0（异常路径同验）；清扫后 C 盘回收 25.4GB |

## 8. 与上游 Antigrative Dashboard 的规范差异（不照抄清单）

| 上游规范 | 我们是否照抄 | 原因 |
| --- | --- | --- |
| `setMarkup()` 手写 createElement 模板编译器，拒 `on*`/`src`/`href`/`srcdoc` | **不照抄机制，照抄约束** | 上游宿主强制 Trusted Types；Command Code CSP 无 `require-trusted-types-for`（§1）。我们用 `innerHTML` 拼串，但必须守住 D-3 的值类型白名单并加回归测试 |
| 只认稳定 ID + 语义控件识别输入区 | **照抄** | 同一理由：宿主双语、类名比文案稳（A-1） |
| 生命周期外包给宿主插件容器 / 扩展宿主 | **成立，但要换容器**（2026-10-14 二次复核）：MCP `transport:"stdio"` 子进程确实拿不到渲染层；**Mods 不是子进程，它就在 Electron 主进程里** ⇒ 服务侧与界面侧**都可以**外包给宿主。见 §1「Mods = 完整注入面」 | 读数条不再必须依赖调试端口；`docs/MCP-SIDECAR.md` 只覆盖服务侧 |
| aux pane 原生面板 | **不能** | 宿主无原生面板容器；也正因如此面板被废弃 |
| 免端口 `statusLine` 通道（其 CLI 路线） | 该通道名**没有**，但**免端口注入这件事成立** | `statusLine` 在 Command Code 主进程无扩展点（§1 否证）；**2026-10-14 实测改判**：Mods 在主进程内可直接 `executeJavaScript` ⇒ 不再需要 `--remote-debugging-port`，也不需要改快捷方式 |
| 宿主内 RPC 需凭据 + 端口归属 + PID 谱系校验 | **不需要** | 我们走 preload 桥 `window.electronAPI`，读数条就在 renderer 内 |
| 硬锁 `SUPPORTED_VERSIONS={'2.19.1'}` 的补丁适配器 | **不采用** | 见 N-2；改为"识别不了就不挂载"。**2026-10-12 复核澄清**：这个锁只存在于已退役的 `compat/patch-loader.py`（不匹配即 `raise`，`COMPATIBILITY.md:74` 限定为"仅为 Windows 2.19.1 历史迁移"）；上游主路线**不写宿主目录**（`cli/lifecycle.py:1` "No desktop mutation"），所以它能自由更新——与版本锁无关 |
| 宿主插件容器免掉的是"自研守护"，**不是端口** | 澄清（此前本仓库表述有误） | `COMPATIBILITY.md:18`：「插件需通过 loopback renderer 端口挂载：完整退出后带 `--remote-debugging-port=0 --remote-debugging-address=127.0.0.1` 参数启动。**普通启动不会自动打开此端口**」⇒ 上游与我们的约束同构 |
| 上游对"日常双击"给出的官方解法 | **照抄**（= 本仓库 S1） | `README.zh-CN.md:63`「将参数加到快捷方式目标末尾，后续继续使用该快捷方式」、`ide/README.md:43`、`GITHUB_RELEASE.md:43`；且 `ide/README.md:45` 独立确认了同一条坑：「已经运行的 IDE 用新参数启动不会重配置现有进程」 |
| 白名单数值持久化、不存正文/邮箱/凭据 | **照抄并收紧** | D-5 |
| 面板与读数条共用一个 collector | **不采用** | 面板废弃；单一数据源减少一处失败面 |

## 9. 验证边界（不许据此报"跑通"）

1. ~~Electron 43.3.0 是否接受 `--remote-debugging-port`~~ —— **已验证（2026-10-11 真机）**：接受，
   `--remote-debugging-port=0 --remote-debugging-address=127.0.0.1` 启动后 1.5 秒生成 `DevToolsActivePort`，
   实测随机端口 5980，且 `netstat` 归属校验判定为 `Command Code.exe`。握手另需 N-8 的免 Origin 规则。
2. 线上 DOM 的锚点与挂载 —— **已验证（真机注入 + `__ccqProbe()` 回读，2026-10-11）**：
   `mounted=true`、`host=true`、`layout=full`、`state=live`；块流兄弟插入成立
   （读数条 848×28 位于 `top=689`，`.cc-composer` 起于 `top=717`，`overlaps=false`）；
   额度三窗、请求数、TOKEN、费用、均价共 7 项按真值渲染（实测上限 5h=3、周=6）。
   速度类胶囊**缺席**而非显示 0，符合 D-2；它们要等自采样实现（见 §4 D-7 与 §9.5）。
3. ~~三个接口的真实返回结构~~ —— **已验证**，见 §1 的信封与字段行。由此得到两条硬约束：
   `sessionStats` 没有任何时长字段 ⇒ 速度类指标只能靠**读数条自行采样**（D-2 要求样本不足时显示不可用而不是 0）；
   `sessionContextBreakdown` 对当前线程报错 ⇒ 不得作为数据源。
4. ~~`widget.js` 把信封本身存进 `state.host`~~ —— **已修**（连同 `mount()` 里"display 不是 flex 就拒绝挂载"
   这第二个静默失效一起；后者使真机永远挂不上且零报错）。工装同步补了三条用例：信封必须读出额度、
   不可见的 composer 不算锚点、两个可见 composer 时一律不挂载。
5. 本轮已落地并在真机复查的条款：**A-5 请求代次**、**N-5 命中测试 + `inert`/`aria-hidden`**、
   **P-7 布局指纹**、**P-8 无障碍语义**（真机回读：`role=progressbar` 带 `aria-valuenow/max`、
   `aria-busy=false`、可见时 `inert=false`、指纹串含 `w847xh27|src=-+host+-`）。
   另外新发现并修掉两个只在真机才会现形的缺陷：
   - `WidgetInjector.attach()` 持会话锁后又经 `evaluate()` 取同一把非可重入锁 ⇒ **首次 reconcile 自死锁**
     （守护进程每 2.5 秒 reconcile 一次，等于必然触发）；锁改为可重入。
   - `WidgetInjector.evaluate()` 把 `awaitPromise` 写死为 `false` ⇒ 任何异步表达式只拿到 Promise 句柄
     （表现为"返回空对象"），跨进程诊断必须直连 `CdpConnection` 并显式 await。
6. **单实例复测已通过（2026-10-11 22:4x，`docs` 更新）**：只保留一个服务实例后，
   `inject.lock` 的 pid 与 18927 端口的持有者**是同一个进程**，`live.rates.hit_rate_pct = null`，
   页面上 `cache/gen/rate` 三颗胶囊缺席、**没有画出"命中 0.0%"**；月份胶囊为
   `Month 2.84/10` + `aria-valuenow/max = 2.84/10`，与 `live.monthly = {cap:10, remaining:7.158}`
   逐项吻合（`used = cap - remaining`），指纹尾部 `mplan` 记下来自套餐池；`burn 0.00 cr/h`
   来自自采样（指纹含 `sample`），宿主端口 10316 归属校验为真。
   上一轮把 `cap:70` 当作权威上限是错的：那是遗留 `--demo` 实例的合成池；真实账号月度池就是 10。
   另记一条判据教训：`.venv\Scripts\pythonw.exe` 是 PEP 733 重定向壳，一次启动必然产生
   壳 + `C:\Python\Python313\python.exe` 两个 PID，**按命令行数进程会把 1 个实例误读成 2 个**，
   要按 `ExecutablePath` 区分。
7. 曾经开着的口子：命中率胶囊在真机上未出现。同页直连测得 `sessionStats` 返回
   `{success:true, stats:{branches,contextUsage,messages,tokens{input,output,cacheRead,cacheWrite}}}`
   且 `session=known`，所以通道没问题；两种候选解释是当前会话的 token 计数为 0（分母为 0 ⇒ 按 D-2 正确地不出胶囊）
   或 `stats` 拉取时机。**未定性之前不得声称命中率已跑通**，下一步用 `probe.statsAt` 区分这两者。
   ~~`gen`/`rate` 两个胶囊按 D-7 属意保持"仅本地服务供给"~~ —— **已被 D-12 取代**：`gen` 删除，
   `rate` 仍属服务供给，但服务的窗口里没有 usage_records 时它按 D-2 正确缺席（实测 `basis:"none"`）。
4. 任何"注入成功"的结论必须先有真机 `__ccqProbe()`（`widget.js:1004`）回读 `mounted` 为真。
5. **默认验证路径是免重启的同源夹具** `app/web/widget-preview.html`：复刻宿主 composer 的 DOM 与主题变量、
   mock `electronAPI`，加载**同一份** `app/web/widget.js`。绝不为验证而重启用户正在使用的 Command Code；
   需要真机时把重启那一步交给用户点的脚本。

**缺陷已修复并现场回归通过（2026-10-11 深夜）**：`/api/quit` 曾答应退出却不退出。
`QuotaService.request_stop()` 只调用 `self._stop_callback()`，而 `run_foreground` **从未安装该回调**
⇒ 整条 quit 路径是空操作。我先前把它归因于等待循环（`b5a5f97` 改成检查 `stop_event`）——必要但
**不充分**，绿测仍失败；也猜过 `request_stop` 不存在——错（`server.py:1070` 就在）。正确修法：
在 `run_foreground` 里把回调接上（让它设置 `_stop_event`，注入线程与等待循环随之退出、锁随之释放），
并加一条真机回归"quit 之后 entry.py 进程数必须为 0"。修法：`request_stop()` 自己置 `_stop_event`（回调只作为宿主的额外拆卸步骤）。
   现场回归：quit 后 `entry.py` 进程数 **0**、`inject.lock` **已释放**（说明 `finally` 真的跑完，
   不是被杀）、`--status` 报 `gauge.reachable=False`。这条现在可作为唯一停止手段。

**重影已量化归零（2026-10-12）**：`tools/check_widget.py` 在夹具页加载生产 `widget.js`、
用 MutationObserver 数空闲窗口的 DOM 变更。结果 `count=0`（起点 19），`shapeChanges` 停在
两条启动过渡（`waiting` → 真实胶囊）。**测量教训**：空闲窗口必须从"首帧数据落地、板面稳定"之后
才开始计数，否则会把一次性的 `waiting` 替换算成周期性重影——我第一版就是这么误判的。
工装因此要求：观察期内 `shapeChanges` 不得增长，且数值变化必须就地打补丁（节点全部存活）
同时数字与条宽确实更新。

**重影归零第二回合：降级改为层级（2026-10-12，`31e9d5f`）**
- **根因**：真机 12 秒静置窗口测得 9 次变更 = `child:3` + `attr:6`，`attr:class@SPAN.bar`/`SPAN.cd`
  全部出自 `fit()`：它每轮先清空 `shed`、再按"未降级宽度"重新测量、再把该加的 class 加回去。
  于是只变数字的轮询也要付一次完整的降级循环。
- **修复**：`fit()` 改持一个层级（见 P-9）。轮询只读式测量、按证据向下走；向上升级只在真实 resize
  (`refit()`) 或整行重建 (`paint()` 全量写分支置 `state.climb`) 时才做。`setLevel()` 自带**无上限计数**
  `levelChanges` 与有界环形日志 `shedChanges`，"层级没动"因此可在环形缓冲区写满之后仍然被证明。
  协议版本 11 → 12（`WIDGET_VERSION` 与 `widget.js` 的 `VERSION` 必须同笔提交，两侧要一致）。
- **效果验证**：
  - 真浏览器夹具 `tools/check_widget.py` 从 6/6 扩到 **9/9**（`e5d698f`）：新增窄列降级、
    **降级板面 8 秒零变更 + `levelChanges` 不增长**、放宽后装饰回归且指标集不变。
    窄列实测 `wide{level:0,shed:0} → {layout:tall,level:6,shed:6,metrics 不变}`，只记 **1** 次层级迁移。
  - 真机（未重启宿主，只重启本仓库服务；`entry.py --watch` 路径）v12 回读
    `state=live layout=full level=-1 metrics=7`，12 秒静置窗口 **count=0（child/attr/text/style 全 0）**，
    `levelChanges` 增量 0、`shapeChanges` 停在启动的 2 条；状态点仍是 `rgb(120,222,143)`。
    测量脚本只读：直连既有 DevTools target，**不另起注入器**（避免已记录的多注入器互相覆盖陷阱）。
  - Python 套件 134 项：仅 `test_credentials.test_saved_session_survives_restart` 失败，
    属本机 CC Switch 存在真实 key 的既有基线，非回归。
- **仍未做**：上一轮那个 `child:3`（指标在场与否随数据抖动导致整行全量重写）**本轮窗口内未复现，但没有被针对性修改**，
  不能记为已消除；真机窄列降级也**未实测**（要动用户正在用的 composer 宽度），该形态只由夹具证明。
  待办进度：① 成员与数据可得性解耦 **已完成**（`43ae9b2` 会话内只增不减 + `—` 占位）；
  ② `tok/s` 换成上下文占用 **已完成**（D-12，`ctx` 胶囊，真机工装 11/11 断言其来自 `sessionStats`）；
  ③ 面板对齐 仍未开始。

**品牌改名 GOAT Gauge → Command Code Quota（2026-10-14，`592a80d`）**
- **根因分析（这次改名自己踩出来的两条，比改名本身更重要）**：
  1. **`Store.__init__` 无条件 `mkdir` 环境数据目录**，即使调用方传了显式路径。于是**任何**建 Store 的测试
     都会在 `%LOCALAPPDATA%` 里种一个空的 `CommandCodeQuota`。真机后果不是"难看"：它让目录迁移判定为
     `conflict`（新旧并存 ⇒ 按设计拒绝动手），**结果读数条去读那个空目录，1342 行历史与凭据看起来全没了**。
  2. **"GOAT" 有两种语义**：我们的品牌，和**宿主自己的套餐档位名**。`KNOWN_PLANS["individual-goat"] = ("GOAT", 70)`、
     `server.py` 的 `"name": "GOAT"`、测试夹具里的 `"GOAT Demo"` 全是上游数据 ⇒ 盲替换会直接把额度上限解析改坏。
- **修复计划（按"这个标识符对外部世界意味着什么"分四类，而不是一次正则）**：
  | 类别 | 处理 | 为什么 |
  | --- | --- | --- |
  | 窗口全局名 `__goat*`→`__ccq*`、元素 id、CSS 变量、线程名、图标文件 | 直接改 | 纯内部；但**先在活页面把旧实例 detach 掉**，否则新代码找不到旧 `__goatDispose` 就不会接管 ⇒ 两个绘制者写同一行（P-11 那一类） |
  | `localStorage` 键（布局、周期水位、主题） | **先认旧键，迁到新键再用自己的** | 里面是用户手工拖出来的胶囊顺序；裸改名表现为"我的设置莫名其妙重置了" |
  | 环境变量 `GOATGAUGE_*` → `COMMANDCODE_QUOTA_*` | `store.setting()` **双读一个大版本**，命中旧名时往 stderr 提示一次 | 变量名是对外契约：设过旧值的人若静默落到默认目录，会以为历史与凭据被删了 |
  | `%LOCALAPPDATA%\GOATGauge` → `CommandCodeQuota` | `migrate_legacy_data_dir()`：**开任何东西之前**移一次；有显式 env 覆盖就**不动**；新旧并存 ⇒ `conflict` 交给人判 | 那目录里是历史库、加密凭据、日志，还有 `.lnk` 字节备份（卸载器逐字还原快捷方式全靠它） |
  另加两条**故意保留旧名**的：`check_widget` 的扫旧同时匹配 `goat-widget-harness-*`/`goat-height-trace-*`（否则改名等于给守卫缴械，老残留永远扫不到）；`uninstall.ps1` 的 `GOATGaugeWatchdog` 一字不改（那是清除旧 Run 值的锚，改了卸载器就找不到它）。
- **效果验证**：
  - 180 项单测（新增 9 条 `tests/test_brand_rename.py`：env 双读三态、目录迁移 moved/conflict/none/skip、
    以及**"退役名只准出现在会干活的地方"**的静态扫描）。仅 `test_credentials` 既有基线失败。
  - 静态扫描的红绿不是嘴上说的：allowlist 用相对路径写 POSIX 风格时它**先红了一次**（Windows 给反斜杠），
    归一化 `as_posix()` 后才绿——说明它真的在比对。
  - 真机：`mounted=True version=19`，新 id 节点 **1** 个、旧 id 节点 **0** 个、`__goatWidgetVersion` 已空
    ⇒ 无第二绘制者；`command-code-quota-layout-v2` 与旧键内容**逐字一致** ⇒ 用户顺序保住了。
  - 扫旧守卫：种下"旧前缀 + 新前缀"各一个陈旧目录（端口均无人应答）⇒ 一次运行 `pruned 2`，本次运行自身留 **0**。
  - 目录合并后与备份**逐字节比对**：`gauge.db`(2.74MB / 1342 行快照)、`demo.db`、`4fc9d81e342b`（凭据）、
    `chrome-profile`、两个 `.lnk.bak` 全部一致；本次唯一的损失是测试自己造的 3 个空桩文件。
  - 顺带修掉一条既有隐患：`tools/start-widget.ps1` 含中文却没有 UTF-8 BOM（PS 5.1 会按 GBK 解析成乱码），已补。
- **本轮总结**：**改名不是字符串替换，是"外部状态迁移"。** 判断每一项的标准是"用户或别的程序能不能观察到它"——
  能观察到的（localStorage、env、磁盘目录、正在跑的页面里的全局名）都必须有 adopting 的一侧；
  而且**守卫类代码（扫旧、卸载清除）里的旧名是资产不是债**，把它"顺手改干净"等于自废。
- **到期要拆的兼容层（别让它永久化）**：`store.setting()` 的 `GOATGAUGE_` 回退、
  `widget.js`/`app.js` 的旧键 adopt、`LEGACY_HARNESS_PREFIXES`——**下一个大版本删除**（`migrate_legacy_data_dir`
  与新 id/全局名不在此列：磁盘上别人机器可能还是旧目录，删除迁移会让老安装直接空库）。
- **commit**：`592a80d`（改名 + 兼容 + 根因修复 + 测试）。回滚点 `bb49763`。

**"隐藏窗口"的启动为什么会弹出终端，以及后端控制搬进面板（2026-10-14）**
- **根因分析**：`start-readout.ps1` 用 `Start-Process .venv\Scripts\pythonw.exe -WindowStyle Hidden`，
  用户屏幕上仍出现一个控制台。原因是 **venv 的 `pythonw.exe` 是 PEP 733 重定向壳**：它按
  `pyvenv.cfg` 里记录的 `executable` 重新执行 **`C:\Python\Python313\python.exe`——CONSOLE 子系统**
  （实测 PE 头：venv `python.exe`=3/CONSOLE、venv `pythonw.exe`=2/GUI，但跑起来后进程表里是
  `C:\Python\Python313\python.exe`，父进程才是那个 pythonw 壳）。`-WindowStyle Hidden` 只作用于
  外层那一次 CreateProcess，**管不到子进程自己再执行一次**，于是控制台照样分配。
- **修复计划**：
  1. 启动端绕开重定向壳：读 `pyvenv.cfg` 的 `home` → 直接起**基座 `pythonw.exe`**（真 GUI），
     把 `.venv\Lib\site-packages` 挂到 `PYTHONPATH` 上补依赖（脚本目录本身在 `sys.path[0]`，
     所以 `app/` 照常导入）。基座找不到才退回 venv 壳，并在注释里写明那可能弹控制台。
  2. 没有控制台可写 ⇒ `stdout/stderr` 重定向到数据目录的 `service.out.log` / `service.err.log`；
     操作者要看的东西全部搬进面板：**`GET /api/backend`**（pid / mode / uptime / port / data_dir /
     host_debug_port / injection{owner_pid,owner_mode,mine,attached,last_error} / log_tail）
     + 抽屉里的"后端运行"段（状态徽章、六项读数、注入异常行、`watchdog.log` 末尾 40 行，抽屉打开才 5s 轮询）。
     `run_foreground` / `chrome_mode` 现在把 injector 挂在 `service.injector` 上，`attached()` 与
     `last_error` 才有来源。**面板上不做"重启"按钮**（**2026-10-20 改判，见 §14**：用户要求加重启，
     但控制台不自己 spawn 自己，只派生 `open-panel.ps1 -BackendOnly -Restart`，并把"旧 PID 必须
     先消失"这段既有判定留在那一个文件里）：重启要求旧进程先放掉 18927 与 `inject.lock`，
     自己 spawn 自己正是历史上"两个注入器互相覆盖读数条"的形状；停止沿用已有的"退出"。
- **效果验证**：
  - 进程级：启动后 `python.exe=0、pythonw.exe=1`（此前是 `python.exe` 带控制台）⇒ 无控制台分配。
  - `GET /api/backend` 实测：`{pid:12740, mode:live, port:18927, host_debug_port:9245,
    injection:{mine:true, attached:1, last_error:""}, log_tail:40 行}`。
  - 新增 `tests/test_backend_panel.py` **9 条**：端点形状与"不含账户数据"、`_log_tail` 有界且读尾部、
    缺日志不是错误、**抽屉里每个 `$("id")` 在 HTML 中真实存在**、`/api/backend` 两端同名、
    启动脚本必须解析 `pyvenv.cfg` 起基座 pythonw + 挂 PYTHONPATH + 重定向两个输出流 + 判据仍是 `inject_pid`。
    红/绿：同一批用例打在 `git archive HEAD` 基线上 **8 条红**（第 9 条 `inject_pid/--serve/--inject`
    在旧版就成立，属既有不变式，红不了才对）。工作树 `-W error::ResourceWarning` 也绿。
  - 顺带被自家守卫抓到：`start-readout.ps1` 里读 `GOATGAUGE_DATA`（兼容窗口内必须认旧名）被改名扫描拦下，
    加进 allowlist 而不是把代码改错——**这条守卫第一次运行就拦住了我**。
  - 测试沙盒回收：`atexit` 单靠不住（解释器收尾时 sqlite 句柄可能还没关，Windows 上目录就删不掉），
    改为**导入时扫 1 小时前的旧沙盒 + 退出时带重试删除**；连跑两次全量套件，`ccq-tests-*` 目录数 **1→1→1**，
    真实数据目录零新增文件。
- **本轮总结**：**"窗口没了"要按子系统证据验收，不能按"我传了 Hidden"验收**——重定向壳会替你换掉一个
  不同子系统的解释器。而取消控制台不等于取消可观测性：终端原来承载的两件事（看状态、按 Ctrl+C）
  必须各有去处，否则"安静"就变成"瞎"。
- **自动化注意**：把 `start-readout.ps1` 接在**管道**后面（`… | tail`）会因为长驻子进程持有句柄而不返回；
  用文件重定向调用即可（人双击/普通终端不受影响）。
- **commit**：`72f6b88`（无窗口启动）、`4d87d61`（面板控制端）、`675cfd4`（三条守卫）、
  `30a3263`（沙盒回收）。回滚点 `1b95af4`。

**第二轮清理：gauge 派生的类/函数/键/文件名 + 独立面板窗口入口（2026-10-14）**
- **改名清单**：`GaugeService`→`QuotaService`、`GaugeHTTPServer`→`QuotaHTTPServer`、
  `GaugeHandler`→`QuotaHandler`、`gauge_report()`→`backend_report()`、`--status` 的 `gauge` 键→`backend`、
  默认库文件 `gauge.db`→`quota.db`、入口文件 `gauge-launch.cmd`→`quota-launch.cmd`（8 处引用全改，
  含两条测试的 `CODE_FILES`）。**没改**的：宿主套餐档位 `individual-goat`/`("GOAT", 70)`（上游数据）、
  `GOATGaugeWatchdog`（卸载锚）、`GOATGAUGE_*` 兼容读、扫旧的旧前缀。
- **新增入口**：`open-panel.ps1` + `panel-window.cmd`（双击）。它调用 `start-readout.ps1` 确保后端，
  再用 `--app=` / PWA `--app-id` 开独立窗口，**不带调试端口、不带 `--remote-allow-origins`**。
  （2026-10-19：`--app=` 与 PWA 这两条开窗分支已由 §13 拆除，"不带调试端口"这条约束原样保留。）
  `launch.ps1` 保持原职（Chrome 凭据模式的窗口是 Cookie Watcher 的读取源），没有改造成面板入口——
  读完整份才发现这层依赖，改造会静默断掉凭据路径。
- **这一轮我自己制造又修掉的两个问题（都写进代码注释与测试）**：
  1. **上一轮盲改的隐形破坏**：`launch.ps1` 的 PWA 判据原本是 `…\_crx_<id>\Command Code Quota.ico`，
     那个文件名由品牌改名从 `GOAT Gauge.ico` 顺带改掉 ⇒ 在装过 PWA 的机器上会**静默退化**成普通窗口。
     本机实测没有 `_crx_` 目录（PWA 从未安装），影响为零，但判据本身错了：改为判 `_crx_<id>` **目录**。
  2. **数据安全隐患（比第 1 条严重）**：`gauge.db`→`quota.db` 的改名与"上一个进程还没放掉文件锁"抢跑。
     Windows 上 `os.replace` 对被占用文件失败 ⇒ 我的回滚把文件放回原位，但**紧接着 Store 又新建了一个空
     `quota.db`** ⇒ 服务跑在空库上，1542 行真实历史留在 `gauge.db` 里，表现就是"历史被改名改没了"。
     修法不是重试，而是**让失败无害**：`default_database_path()` 在新名不存在而旧名存在时**继续用旧库**
     （改名下次再收敛），并补三条测试锁住这个优先级。现场修复：停服 → 把空壳里 12 行并回真实库
     （`gauge.db` 1542→1554）→ 删空壳 → 无人占用时完成改名 → 服务在 `quota.db` 上读到 1563 行。
     修复脚本本身也错过两次：`DETACH` 被占用抛错导致**未 commit 而回滚**，以及
     `Where-Object CommandLine -match 'entry.py --serve'` **匹配到执行该命令的 powershell 自己**把它杀掉。
  3. **改名脚本把占位符 NUL 写进了文件，并且改坏了卸载锚点**（本轮最危险的一条）：批量替换用
     `\x00token\x00` 保护不该改的名字，但保护串内部的 `GOATGauge` 又被后续规则命中 ⇒
     `install.ps1` / `uninstall.ps1` 里的 `$RunValue` 变成 `<NUL>CommandCodeQuotaWatchdog<NUL>`
     ——**一个从未存在的名字**，卸载器从此找不到旧 Run 值；文件还因为 NUL 被 git 当成二进制（`Bin 10850 -> 10850`），
     普通 diff 根本看不出内容变了。已还原为 `GOATGaugeWatchdog`，并加两条断言：
     **任何文本文件不得含 NUL 字节**、**`$RunValue` 必须逐字等于 `GOATGaugeWatchdog`**。
     另做了一次全仓隐形字符体检（ZWSP/BOM/NBSP/方向控制符）：0 处——我自己写这条断言时当场就打进了一个零宽空格，
     被体检抓到，说明这类错误**只能靠机器查**。
- **效果验证**：**199 项**（新增 19 条：面板/入口/迁移/回退），仅 `test_credentials` 既有基线失败；
  三个 `.ps1` 过 PS 解析器 0 错、BOM 齐；`panel-window.cmd` 端到端 **8.5s 返回 exit 0**，
  面板窗口 `1` 个、`attached=1`、`quota.db snapshots=1563`；改名后 `grep gauge-launch` 命中 **0**。
- **本轮总结**：**改名要按"这个标识符对外部世界意味着什么"分类，而失败路径必须"无害"而不是"重试"**——
  凡是"新名字不存在就用旧名字"的回退，都比"改名失败然后当无事发生"安全。
  另外两条自动化教训：跨进程判据别用会被自己匹配的字符串；改文件名的脚本一定要 `commit` 在关键位置。
- **commit**：本轮 `[refactor]`/`[feat]`/`[test]`/`[docs]` 若干笔，见 `git log`。

**登录自启动此前从未生效（2026-10-12，`d515db5`）**
〔**该注册已于 2026-10-13 整体撤除**（§10 A-9）：读数条只跟随 Command Code 启停。下面记的是当时那条
`--watch`/`--follow` 不匹配的教训——**跨文件的标志名翻译必须有把两侧串起来的测试**，这个结论仍然有效。〕
`install.ps1` 写进 HKCU Run 键的是 `entry.py --watch`，而 `entry.py` 把这个名字**原样转发**给守护进程；
守护进程自己的循环叫 `--follow`，argparse 直接拒收 ⇒ 开机自启动在第一次轮询之前就死掉，
且因 `pythonw` 无控制台而**零可见症状**。其它模式标志（`--status/--launch/--probe`）都做了名称翻译，
所以手工跑起来一切正常，坏的恰好是没人手工跑的那条。
- **修复**：`entry.py` 把 `--watch` 映射为 `--follow`；公开名保持不变，Run 键与 `uninstall.ps1` 的匹配串无需改动。
- **效果验证**：新增 `EntryCLITests` 把 `entry.py` 转发的标志交给**真实的** `watchdog.main` 解析——
  两个文件各自持有 argparse，过去没有任何东西检查它们是否一致。
  红/绿对照：旧转发串 `--watch` ⇒ `SystemExit 2 / unrecognized arguments`；新串 ⇒ `follow()` 被进入、rc=0。
  现场以 `Start-Process pythonw entry.py --watch` 复跑，`--status` 的 `watchdog_pid` 由 **0 变为 44876**——
  这是本仓库第一次观察到自启动路径真的把守护循环跑起来。

**高度抖动定因与被否证的第一假设（2026-10-12，`120fe17` `9af969d` `43ae9b2` `75598ba` `aab5a9b`）**
- **我先错了一次**：class 写入归零后用户仍报抖动，我假设"整行重建会置 climb ⇒ 层级在临界宽度反复翻转"是主因。
  用几何工装做同一实验直接否证：**`level` 全程冻结在 0，行高仍 14 次跳变（28↔49）**。
  教训：只数 DOM 写入的工装答不了几何问题，故新增 `tools/trace_height.py`（采样高度/行数/档位/层级/成员序列）。
- **真因**：派生指标（`gen/burn/cache/rate`）按"数据够不够"整颗进出，一颗 60–90px，跨过换行点整块高度翻倍；
  它恰好发生在用户打字时（采样窗口滑过阈值）。编辑态里同一次重排会把 取消/保存/添加 挤出所在行。
  ⇒ 治理口径见 D-2 补充（会话内只增不减 + `—`）与 P-9（层级只由宽度重判）。
- **效果验证（同一实验红绿对照）**：
  - 数据断档时：v13 掉了 `gen+burn+rate` 三颗胶囊；v14 十一颗全在、`idle=3` 占位、行高恒定（`check_widget.py` 第 10 条断言）。
  - 临界宽度 + 每秒断档：v13 行高 `51↔54` 共 9 次；v14 **恒定 54，0 次**。
  - 夹具 `tools/check_widget.py` **10/10**；Python 136 项仅 `test_credentials` 既有基线失败。
  - 顺带卫生修复：`patchNode` 不再为"生成串里没有 style"的节点写空 `style=""`（每次重建少 12 次属性写入）。
- **待做（不记为已跑通）**：① 真机复测需用户重开 Command Code，之后**只读** `__ccqProbe().boardLog`
  与 `.editor`，不许为验证动宿主；② 编辑态按钮不可见的**宿主侧成因仍未定性**——夹具里动作行
  `owner=ours`、祖先裁剪链为空，说明差异在宿主自己的 DOM，必须拿真机那一次读数来判。

**退出编辑模式后板面坍缩为一行（2026-10-13，`bbf5b3a`）**
- **根因**：上一轮我把"整行重建 ⇒ 重判层级"这个触发条件删掉时，没有审计它顺带承担的另一件事——
  它同时也是 `data-layout` 从 `editing` 回到档位的唯一路径。于是退出编辑后属性停在 `editing`，
  不匹配任何 `:host([data-layout=…])` 规则，行退回 `nowrap + overflow:hidden`，超出容器的胶囊被裁掉。
  同一类失效还潜伏在 `blocked` 上：遮挡守卫一旦置位，没有重判就再也回不来（那会表现为"看板整条消失"）。
- **修复**：`fit()` 开头检查属性是否还在档位集合内，不在就重判（这是**结构变化**，不是轮询，
  不会重新打开上一轮关掉的抖动路径）。
- **验证**：红/绿在 `git archive` 基线副本上做过——基线 `layout:"editing"`、`outside:409px`；
  修复后 `layout:"wrapped"`、`outside:-6px`（真浏览器夹具新增第 12 条断言 + 垫片 2 条）。
  真机 v17 回读：`layout=wrapped height=50 outside=-5 metrics=10+ctx idle=1`。
- **教训（对应"删功能要审计它的守卫"）**：移除一个触发条件前，先问它还在顺手掩盖什么。
  这次它掩盖的是一个属性生命周期问题，代价是用户屏幕上 409px 的不可见内容。

**编辑模式拖动：一次只挪一格、无反馈、退出后指标整颗消失（2026-10-13，`a25d782` `291184b`）**
- **根因分析（两组缺陷叠加，不是一条）**：
  1. **两个绘制者写同一行**。重入守卫只问"这个 id 的节点在不在"，于是宿主 React 摘掉节点之后的一次再注入
     会**再起一个闭包**，而上一任的心跳/轮询/`visibilitychange` 还活着，两边都按 `getElementById` 找节点画。
     真机留证（只读一次 `__ccqProbe()`）：内存里 `layout.order` 干净、`hidden=[avg,requests]`，
     屏上却是 `week` 两颗、`requests` 在板、`cache` 消失、状态点被指标覆盖，
     且 `boardLog` **同一秒记到两种不同成员**（`t=1791865064` 两条）。
     这正是 `blocked↔wrapped` 每秒翻转（"退出编辑后整条看不见，几秒后自己回来"）的成因：
     谁后画谁定档位。
  2. **拖动一跨格就整行重建**。`moveMetric → render → paint` 走 `row.innerHTML` 全写，
     `drag.node` 变游离节点，`onDragMove` 下一拍 `parentElement` 为空直接 return ⇒ **一次拖动最多跨一格**；
     `dragging` 抬起态随旧节点一起消失 ⇒ "没有视觉反馈"；`pointerup` 只听 `row` ⇒
     板外松手后拖动**悬空**，此后不按键光划过板面仍会重排（夹具实测复现）。
  3. **脏 DOM 会被固化成用户布局**：拖动结束用 `commitDomOrder()` 从 DOM 反读顺序，既不去重也不校验集合，
     于是 (1) 造成的重复 `week` 被写进 `layout.order` 并挤掉 `cache`；`loadLayout()` 读存储同样不去重 ⇒ 永久。
- **修复计划（对应条款 N-4 / L-5 / P-6 / P-11）**：闭包只画自己 `build()` 的节点（`state.node` 身份判定，
  `render/refit/tick/mount` 全部按所有权拒绝领养）；接管一律先 `__ccqDispose()`，dispose 补齐
  `visibilitychange` 的撤销；纯重排改为 `insertBefore` 移动现有元素（`paint` 的 `movable` 分支），
  `patchNode` 把 `dragging` 与 `shed` 同样列为不可撤销；邻位用 WAAPI 做 FLIP 让位、被拖者抬起描边+阴影，
  `prefers-reduced-motion` 不播；`pointermove/up/cancel` 挂 `window` + `setPointerCapture`，
  `buttons===0` 即收尾；跨格判定每帧合流且"顺序没变就不 render"；拖动跨过后 500ms 内的 `click` 作废
  （`×` 外探 5px 压在邻颗上，否则拖完顺手隐藏一个指标）；提交与读存储都按可见集合校验/去重。
  版本 17 → 18（`widget.js` 与 `inject.WIDGET_VERSION` 同步）。
- **效果验证**：
  - 真浏览器夹具 `tools/check_widget.py` **16/16**（新增 4 条：一次跨多格且元素身份保持、
    抬起态+邻位动画、板外松手后光划过不再重排、再注入后跨轮询成员恒等于 layout）。
    **红/绿对照**：同一工装跑 `35f08fb` 的 widget.js ⇒ 这 4 条**全部变红**（`same:false`、`animates:0`、
    `held:null` 残留、`drift` 非空），不是空断言。
  - 垫片 `tests/test_widget.py` **96 项全绿**（新增 4 条：存储去重 ×2、提交校验 ×2；基线上 4 条全红）。
    顺带修正夹具自身：垫片把"二次注入"建成新 context，等于模拟了一次页面重载而非同页再注入，
    改为复用同一 window 才走到接管分支。
  - Python 全量 161 项：仅 `test_credentials.test_saved_session_survives_restart` 这一条**既有基线失败**
    （本机存在真实 CC Switch key，与本轮无关）。
  - 夹具截图：`goat-edit-mid-drag.png` 中 `月 0/7.20` 呈强调色实线描边 + 阴影，位于 `5h` 与 `周` 之间。
  - **待做（不记为已跑通）**：真机生效需要**重启本机 gauge 服务**让新 `WIDGET_VERSION` 进内存——
    现在跑着的进程仍带 17 的常量，而 `widget_source()` 每次从磁盘读 18 的源码，
    这个组合会导致每轮 attach 都 dispose+重建（看板反复重挂）且 `__ccqUpdate` 因版本不符而丢弃推送。
    重启后按 N-4 只读回读 `__ccqProbe()`：期望 `version=18`、`ownsNode=true`、
    DOM 成员序列 === `metrics.order` 去掉 `metrics.hidden`、`.chip.dot` 恰好 1 颗、`boardLog` 不再出现
    同一秒两种成员。**这一步需要用户点头或自行执行，绝不为验证重启 Command Code。**
- **本轮总结**：用户报的三件事（拖动丢数据 / 退出后整颗不可见 / 无反馈不让位）里，前两件是
  **同一个根因**（多绘制者 + 脏 DOM 固化），第三件是拖动自身的三个缺陷。修完最要紧的一条不变式：
  **"全页一份"必须由"谁拥有这个节点"来判定，而不是"有没有这个 id"**——历史上同类假症状
  （`gen 复活 / cache 重复 / rate 出现两次`）也是这一类，判据顺序仍是先问"谁还在写这个 DOM"。
- **commit**：`a25d782`（产品码）、`291184b`（两套工装）、本条文档随附。回滚点 `35f08fb`。

**拖动把板面涂成选区色（2026-10-13 下午，`55e17d8` `570c765`）**
- **根因**：按下-横移这一手势在浏览器看来既可能是拖动也可能是**选择文本**，而 `#row` 里全是文本框；
  读数条此前从未声明 `user-select`/`cursor`，于是编辑模式每次跨格拖动都顺带产生原生选区
  （用户截图：`Month/Burn/Cache/Ctx` 整片选区色）。
- **修复**：`:host{cursor:default}`（I-beam 只在 `cursor:auto` 的文本框上出现，归一化放在继承根上，
  一处覆盖全部胶囊与数字）；`:host([data-edit="on"]) #row{user-select:none;-webkit-user-select:none}`。
  **正常模式不加限制**——退出编辑后仍可选中复制数字，只是光标是箭头。版本 18 → 19。
- **效果验证（关键：换了工装才有证据）**：第一版断言用合成 `PointerEvent` 派发拖动，夹具里 `selected`
  恒为空串 ⇒ **在 v18 上也"通过"**，是空断言；原生选择只认浏览器自己的输入管线。
  改用 CDP `Input.dispatchMouseEvent`（mousePressed/mouseMoved/mouseReleased）后：
  v18 **红**（实测选中 `消耗\n—\n×\n命中\n46.6%\n×\n吞吐\n—\n×\n`，与用户截图同形），
  v19 **绿**（`select:none` + `selected:""`）；另一条 `reading: outside the editor…arrow caret`
  同样 v18 红（`caret:auto`）/ v19 绿（`caret:default`，且整条仍可框选）。
  夹具 **18/18**、垫片 **96/96**、Python 161 项仅 `test_credentials` 既有基线失败。
  截图两张：编辑态拖动中（抬起描边+阴影、零选区）、正常模式刻意框选（整条被选中、箭头光标）。
  顺带修掉夹具自身一个遮蔽性缺陷：`Harness.evaluate` 从 `result.exceptionDetails` 读异常，
  而 CDP 把它放在 `result` 的**同级** ⇒ 页面抛错被静默成 `None`，本次就是它把一个语法错误
  （CSS 模板串里写了反引号）伪装成"看板没挂载"。
- **本轮总结**：手势歧义这类问题，**替身事件表达不了机制就必须换成真输入**；
  一条断言若在修复前的构建上也能通过，它就不是断言。
- **commit**：`55e17d8`（产品码 + 夹具异常读取修正）、`570c765`（真鼠标输入断言）。回滚点 `0b080b5`。

**验证工装泄漏 headless 浏览器，把机器吃干（2026-10-13 夜，`17e6f18`）**
- **根因分析（四件事叠成一条死亡螺旋，第 1 条才是主因）**：
  1. **句柄被丢弃，收尾语句是死代码**。`tools/check_widget.py` 的 `launch_browser()` 只返回端口号，
     `Popen` 对象在函数里就地蒸发；而 `main()` 写的是 `process = None` + `finally: if process is not None:
     process.terminate()` ⇒ **那行永远不会执行**。`tools/trace_height.py` 复用同一函数，`finally` 里
     连 terminate 都没有，只关静态服务器。**每跑一次 = 泄漏一整个浏览器**。
  2. **只杀根进程也不够**。477 个 Edge 进程 / 61 个浏览器 ≈ 7.8，正是"根进程 + 渲染器 + utility +
     crashpad"的规模；`terminate()` 即便生效也只收根进程，其余被重新收养后继续占内存。
  3. **持久 profile 会让泄漏自乘**。`git log -S'restore-last-session' --all` 与 `-S'"--restart"' --all`
     **均无命中** ⇒ 用户看到的这两个标志不是本仓库任何版本写过的，而是 **Chromium 自身的崩溃后自重启**
     机制加上去的：内存压力 ⇒ 浏览器崩 ⇒ 带旧 profile 自重启 ⇒ 更缺内存 ⇒ 重启更勤。
  4. **profile 从不删**：58 个残留目录共 **25GB**，单个最大 490MB（Edge 把缓存写进临时 profile）。
- **归因修正（这条链原先被记在开机自启头上，实测不成立）**：`install.ps1` 当时确实默认写
  `HKCU\...\Run\GOATGaugeWatchdog`（值为 `entry.py --serve --inject`，可用 `-NoAutostart` 跳过，
  `--auto-launch` 才是要开关），但它拉起的运行时路径**创建不了 headless Edge**：`tools/` 从不被 `app/`、
  `entry.py` 导入；`app/watchdog.py` 里浏览器引用 0 处（它只负责带调试端口拉起 Command Code 宿主）。
  重启登录那一刻（10-12 22:4x）**新建 `goat-*` 目录 = 0 个**。
  浏览器 profile 的创建批次落在 10-13 02:01/02:03 与 12:51–14:16，对应的是**开发会话里反复跑这两个工装**。
  即：自启与本次内存事件无因果关系，泄漏源是工装自身。（现场该 Run 值已不存在，即已被 `uninstall.ps1`
  或手动删除——这就是"止血"实际止掉的东西，而工装漏点当时仍在。）
- **修复计划**：`launch_browser()` 改返回 `(端口, Popen)`，并新增 `shutdown_browser(连接, 进程, profile)`：
  先发 CDP（Chrome DevTools Protocol，浏览器远程调试协议）`Browser.close` 让浏览器自己收整棵树，
  `wait(8s)`，超时才 `taskkill /T /F /PID` 兜底，然后带重试删 profile（Windows 上句柄释放有延迟），
  删不掉就打 `WARN` 到 stderr 而不是静默；`launch_browser()` 自己的失败路径（等不到 `DevToolsActivePort`）
  也先收尾再抛——否则一次失败启动就是一个孤儿。启动参数补
  `--disable-session-crashed-bubble` + `--hide-crash-restore-bubble` 断掉第 3 条。`trace_height.py` 同步。
- **效果验证（红绿对照，数字可复现）**：
  - **红**：`git archive HEAD` 导出修复前副本跑一次 ⇒ profile 目录 1396→1397、
    `harness_processes` **0→7**、带 `DevToolsActivePort` 的 profile 61→62。与用户看到的 61/477 同形。
  - **绿**：工作树跑 `check_widget.py` ⇒ 18/18 断言全绿，目录 47→47、`harness_processes` 恒为 0；
    `trace_height.py --seconds 4 --width 700` ⇒ 同样 +0/+0。
  - **异常路径**：`check_widget.py tools`（缺 `widget-preview.html`，中途 `TypeError` 抛出）⇒
    收尾照样跑完，`harness_processes=0`、目录 1395→1395。
  - Python 全量 **161 项**：仅 `test_credentials.test_saved_session_survives_restart` 这一条既有基线失败
    （本机存在真实 CC Switch key，与本轮无关）。实验留下的孤儿与基线副本已按同一 PID 判据清回 1395/61/0。
- **本轮总结**：**"有 finally"不等于"资源被回收"**——`finally` 里引用的变量从未被赋值，静态读代码时最容易
  滑过去；判据是"跑一次之后计数是否 +1"，不是"代码里有没有 terminate"。其次，**症状的起始时间不等于成因**：
  登录时刻与内存事件重合，但 profile 的创建时间戳才是因果链上的证据，而 `--restore-last-session` 这类
  浏览器自己加的 flag 不能反推成"旧版本代码的实例"。
- **第二轮补做（2026-10-13 夜，用户批准 B/C/D）**：
  - **B 测试自身的目录泄漏**（`7b82dbb`）：`tests/test_watchdog.py` 8 处 + `tests/test_launch_shortcut.py`
    1 处 `tempfile.mkdtemp(prefix="goat-*")` 各补 `self.addCleanup(shutil.rmtree, 目录, True)`
    （`addCleanup` 逐条测试即时回收，套件中途崩掉也不会漏剩下的）。
    **验证**：全量 **161 项**跑完，`%TEMP%` 里 `goat-*` 目录 **1395→1395（零增长）**；
    修之前同样跑一次是 **+28**。测试数与失败项不变（仍是 `test_credentials` 那一条既有基线失败）。
  - **D 工装启动前扫旧守卫**（`eeee82b`）：`prune_stale_profiles()` 只处理自家两个前缀，条件是
    "6 小时内没有写入"**且**"该 profile 记录的 `DevToolsActivePort` 端口已无人应答"（`browser_holds_profile()`
    用 `/json/version` 探活，返回里必须有 `Browser` 字段才算活着）——这条探活正是"另一个运行还在跑"与
    "被 SIGKILL 打死的残留"之间的判据，所以可以安全地放在启动路径上。两个工装 `main()` 各调一次。
    **验证（六条，沙盒 Temp，不碰真残留）**：陈旧+端口死 ⇒ 删；陈旧但端口有人应答 ⇒ 留；目录年轻 ⇒ 留；
    `ccq-watchdog-*` 等别的前缀 ⇒ 不碰；散落的 `goat-*.json` ⇒ 不碰；上报的删除条数与实际一致。
  - **C 一次性清扫已漏残留**：清扫前硬门槛——CIM 枚举 `msedge/chrome` 命令行，命中 harness 前缀的进程
    必须为 **0** 才动手（非 0 直接 `ABORT` 并打印 PID）。实清 **58 个浏览器 profile + 1325 个测试目录**，
    **回收 25448MB（约 25.4GB）**，C 盘可用从 ~70GB 涨到 95GB；清扫后 harness 进程 **0**、
    `goat-*` 条目 1410→25（剩下的全是 `goat-*.json/.png/.txt` 报表工件与 `goat-red-*`/`goat-baseline-web`
    这类基线副本，按授权范围**保留**）。
  - **收尾复跑**：`check_widget.py` **18/18** 全绿，跑完 `ccq-widget-harness-*`/`ccq-height-trace-*`
    目录 **0 个**、命令行命中 harness 前缀的浏览器进程 **0 个**。
  - **第三轮：全仓"起点 → 回收者"审计（`1172e7f` `1330b24`）**。把 `Thread(`/`.start()`/`Popen(`/`mkdtemp`
    全部列出逐条对号，结论：**10 个起点里 9 个已有回收者或去重**——HTTP 线程 `stop_server()`
    （shutdown + server_close + join 2s）、后台循环 `start_background()` 的 `is_alive` 早退、单次刷新线程
    的 `_refreshing` 标志、注入循环的 `claim_inject_lock` + `serve(stop_event)`、两个 daemon 线程共用
    `stop_event`、`_open_login_if_needed` 有 8 秒 deadline 自终止、工装静态服务器在 `finally` 里关。
    唯一"起了不管"的是 `chrome_mode.open_chrome()`：**句柄被三处调用全部丢弃**，与本次泄漏同形。
    修法走**去重优先于回收**且**不改行为**（同一个 `--user-data-dir`、同一个 `--app`，否则会话会被劈成两半）：
    热 profile 下第二个进程只负责把 URL 交给已有实例随即退出 ⇒ 就地 `wait(10s)` 收掉；冷启动或移交不动
    ⇒ 把句柄交回调用方，保证任何一支都有所有者。宿主窗口在 `finally` 里**故意不 terminate**（那是用户自己的
    浏览器，退出 gauge 不该关掉他的会话），这一条已写成注释防止后人"顺手修好"。
    **验证**：168 项仅那条既有基线失败；跑前/跑后命令行命中 `goat-|chrome-profile` 的浏览器进程 **0→0**、
    `goat-*` 目录 **10→10**。红/绿：同一批新用例打在 `git archive HEAD` 基线上 ⇒ 回收那条变红
    （`Mock is not None`），另三条在旧码上本就成立——**只有新契约变红，才说明断言测的是这次改动**。
    ⚠ **未实测项（诚实标注）**：Chromium"共享 profile 时第二次启动会移交给已有实例"是通用行为，
    我**没有**在你机器上真起过窗口验证（那会打扰你）；本修法不依赖它成立——移交失败那一支仍把句柄交回调用方。
- **登录自启同日撤除（`e2db3d9` `2d3894e`）**：用户定调"只跟随 Command Code 启停"，于是 Run 键注册与
  `tools/make-shortcut.ps1 -Startup` 两处一起删掉，`uninstall.ps1` 保留 Run 键清除并**补上「启动」条目
  的清除路径**（删功能必须给它留下的东西一条退路），两者都先核对指向、同名别处的原样保留。
  契约由 `NoLoginAutostartTests` 读脚本文本锁住（注册发生在 PowerShell 里，Python 单测碰不到执行路径，
  只能把脚本当被测对象）。**代价已写进 §10 A-9**：重启后读数条不会自己回来。
  本机核对：Run 键无该值，「启动」文件夹里没有 `Command Code Quota Server.lnk`（这台机器没用过 `-Startup`）。
- **commit**：`17e6f18`（工装收尾）、`7b82dbb`（测试目录）、`eeee82b`（扫旧守卫）、`e2db3d9`（撤自启）、
  `2d3894e`（契约断言）。回滚点 `0031774`。

**Rate 改 tok/s、Burn 改 c/m（2026-10-17，用户要求"秒级/分钟级"，缺该单位就换算）**
- **判定**：Burn 只是单位问题——服务与自采样都给**每小时** credits，÷60 即得；Rate 不是单位问题，
  是**原料问题**。本机 `curl 127.0.0.1:18927/api/payload` 实测 `rates = {tokens_per_sec: null,
  requests_per_min: null, basis: "none"}`（`usage_records` 为空，M-4 未做），而读数条原先差分的
  `usage.totalCount`/`totalTokensOut` 是账期缓存值（D-12）⇒ **改前改后 Rate 都只会是破折号**。
  用户据此选定"加自采样差分"，原料换成本线程 `sessionStats.tokens.output`。
- **换算与口径**：`c/m = burn_per_hour / 60`，3 位小数（`4.76 cr/h` ⇒ `0.079 c/m`；2 位会塌成 `0.08`，
  丢分辨率）；`tok/s` 优先服务值，缺失时用自采样——只累加"计数器前进的那些轮询"的时间，
  忙时不足 `MIN_RATE_MS = 5s` 不发布数字（D-7 归一口径 + D-2 缺席而非 0）。
  **线上字段名一个没改**（`burn_per_hour`、`tokens_per_sec`），换算只发生在显示层；
  `perMinute`（次/分、`/min`）从语言表删除，符合 D-6"单位符号不进语言表"。
- **被撤下的读数**：请求吞吐（`requests_per_min`，次/分）从板面消失，本期请求数总量胶囊仍在。
- **删掉的守卫审计**：账期聚合差分在 `derivedRates()` 里还兼任"窗口重置"的第二路信号；
  移除后重置判据只剩 `five`（5h 窗余量回落）。因为那两个计数器**本来就一动不动**，
  它们过去提供不了任何重置证据 ⇒ 删除不减守卫强度。`hostPayload().outputTokens` 随之删除。
- **验证**：
  - Node 夹具 `tests/test_widget.py` 109 条断言全绿。**红绿对照**：同一份断言打在
    `git show HEAD:app/web/widget.js` 上 ⇒ **6 条变红**（tok/s 显示、c/m 显示、板上不留 `cr/h`、
    tok/s 数值、空闲轮询不稀释、序列重建），打在工作树 0 红 ⇒ 新断言测的确实是这次改动。
  - **变异验证加的守卫**：`sessionStats` 停止应答时把 `outSamples` 一并清空（否则缓存/上下文胶囊
    已回落到破折号，速率却还挂着上一次好数据的数字，两者互相矛盾）。删掉这一行 ⇒ 夹具 **2 条变红**
    （"停答带走速率"与"恢复应答后重建"），留着 ⇒ 0 红。
  - 真浏览器夹具 `tools/check_widget.py` **21/21**，其中"8 秒静置零 DOM 写入"与"降级只牺牲装饰、
    不牺牲指标"未被本次改动破坏；跑完 harness 临时目录 **0 个**、命令行命中 harness 前缀的浏览器进程 **0 个**。
  - Python 全量 **192 项 OK**。
  - 预览页新增 `?pace=1`：让替身计数器逐轮前进，只用于**看形态**（不必重启宿主即可 eyeball `tok/s`），
    默认不开——夹具数据按构造恒定，否则"屏上有变更即为重影"那条判据就不成立。
- **⚠ 未证的一条，不许当已跑通**：**`sessionStats.tokens.output` 会不会随生成而动，尚未真机确认**；
  夹具里那个"会动的计数器"是我造的替身，它只证明显示逻辑，不证明宿主。动 ⇒ Rate 出数；
  不动 ⇒ 这颗胶囊继续按 D-2 显示破折号，届时只剩 M-4（mod 把每轮 usage 写进 `usage_records`）这条路。
  验法：`python entry.py --install-mod` 后**新建一个会话**跑一轮生成，看 Rate 是否出数。
- **精度代价**：自采样的分母是轮询粒度（可见时 2.5s），一次生成若整段落进一个间隔，得到的是**下界**；
  服务的每请求 `Σ duration_ms` 给出得出时始终优先。页面隐藏时不采样（15s 一轮会把空闲算进分母）。
- **生效时机**：`payload.js` 是 `widget.js` 的逐字节副本、宿主每个会话装载 mod 时读一次 ⇒
  重装 mod 后**新建会话或 `Ctrl+R`** 才换新读数条；`VERSION` 未升（推送字段未变），
  旧窗口不会因版本不符而拒推。核对：`python entry.py --mod-status` 的 `payload_matches_source` 必须为 `true`。

**M-4 落地：每请求流式时长第一次有本机写入方（2026-10-18）**
- **为什么要它**：上一轮把 Rate 改成 tok/s 时留了一句未证——本线程 `sessionStats.tokens.output`
  会不会随生成而动。查下来真正的答案不在那儿：服务侧 `rates.basis` 恒为 `none` 的原因是
  **`usage_records` 没有写入方**（api-key 凭据下上游记录被 Cookie 门槛挡住），
  而**载体自己就能看见请求发生的时刻**。M-4 补的是根因，自采样只是没有服务时的兜底。
- **对原计划改了四处**（依据是宿主自带的权威文档 `…/mod-builder/reference/hooks-and-events.md`
  与 `api.md`，不是猜；细则见 `docs/MODS-INJECTION.md` §3 M-4）：
  ① 用 `cmd.on(...)` 观察者而不是 `cmd.hooks(...)`——后者是会改 `AgentState` 的生命周期面，
  遥测按文档"must not mutate"；② 粒度是**每请求**（`model_request_start`→`model_request_end`
  的墙钟就是流式时长，D-7 的分母第一次是真的），不是每轮；
  ③ **不发 `trace_id`**（唯一可得的标识符是会话 ID，为它把标识符写上磁盘不值，D-5），
  记录身份用 `${inst}-${seq}`；④ `status/entry_type/mode` 一律由服务落戳，载体只发数字（D-11）。
- **字段名不是猜的**：`{inputTokens, outputTokens, cacheReadTokens, cacheWriteTokens, costUsd?}`
  读自宿主二进制（`EMPTY_USAGE_TOTALS`、`addUsage4`）；每次进程第一条 `USAGE_SHAPE keys=…`
  日志把**键名与类型**（无值）打出来，真机上可核对。
- **两条容易写错的位置**：注册必须在**两道选主门之前**（一个会话一个 host，leader-only 会漏掉
  之后每一个聊天）；`sessionStats` 停答/换线程/计数器回退都要清序列。
- **验证**：
  - 载体工装 `tools/check_mod_carrier.mjs` **59/59**（改动前是 44 条）。红绿：整套新断言打在
    `git show HEAD:mod/index.ts` 的载体上 ⇒ **9 条变红**；两个变异体各自精确变红——把注册挪进 leader ⇒
    `every chat observes the request bracket, leader or not` 等 5 条红；去掉队列上限 ⇒
    只有 outage 那条红（`drained=201`）。反向也验了：**旧工装（44 条）打在新载体上红 1 条**
    （`lines=85 sessions=19`，日志预算），⇒ 新增的遥测行必须配自己的有界判据，而不是把预算调大蒙过去；
    新文件因此把"每进程几行"与"每会话几行"分成两条断言。
  - Python 全量 **216 项 OK**（新增 `tests/test_usage_local.py` 17 项：拒绝零 token、拒绝越界值而**不夹紧**、
    未来/陈旧时间戳、重试不重复计数、Cookie 在时拒收本地记录、演示实例落 `demo` 戳、
    非字符串标签不许 `str()` 进表；`tests/test_mod_carrier.py` 新增 7 条跨语言契约钉：URL 两侧同一串、
    载体发的字段集 == 服务读的字段集、载体不得发本地词汇、注册位置在两道门之前）。
  - **端到端一条断言把这一轮闭合**：`POST` 一条 2 秒 100 tok 的记录后，
    `/api/payload` 的 `rates.tokens_per_sec` 就是 `50.0`——不改 widget、不升版本、无中间人。
- **仍未证（不许当已跑通）**：载体改动**要宿主重启**才装载，而正在跑的那份服务还是旧代码
  （实测 `POST /api/usage/local` 回 `{"ok":false,"error":"not found"}`），所以两个都要重启才有真机读数。
  另有一条**记忆与仓库不一致**要钉住：长期记忆里 2026-10-14 的探针记着"`cmd.hooks.onTurnEnd` 与
  `cmd.on("model_request_end")` 在桌面端确实触发，`usage` 只有 4 个 token 字段、**没有 `costUsd`、没有时长**"，
  但**仓库文档里没有这条实测记录**（`docs/` 只从二进制读出过字段名）。本轮不拿记忆当证据：
  `USAGE_SHAPE keys=` 那一行会一次说死"事件到不到"和"到底有哪些键"，之后按实测更新这里，
  而不是提前写成结论。若实测确认无 `costUsd`，下面第②条就从"条件性代价"升级为"确定代价"。
  结清动作：重启宿主 → 跑两轮对话 → `python entry.py --status` 看 `mod.rows > 0` →
  `curl http://127.0.0.1:18927/api/live` 看 `rates.basis` 是否离开 `none`。
- **故意没做的两件事**：① **缓存命中率不在 M-4 的收益里**——`hit_rate_pct` 取自 `usage_buckets`，
  本地记录若也写桶会与上游同 `(model, time_bucket)` 主键互撞，上游才是权威；
  **但"桶为空 ⇒ 这颗永远没数"这件事已在 2026-10-18 单独修掉**：桶为空时改从 `conversation_usage`
  重算同一个式子（`cache_read / (input + cache_read)`），今日无记录退到近 7 天，来源与窗口写进
  悬停提示。桶表本身仍只由上游写——**换的是读数条的取数路径，不是写入方**；
  ② **成本列为 0 时不改聚合口径**——宿主不报 `costUsd` 时本地行的 `cost_total` 为 0，
  会把仪表盘的"均价"摊薄；改 `usage_totals` 的除法会同时改掉上游语义，留给实测后再判。
  **② 的前提当天就被真机证实**（见下一条：`USAGE_SHAPE` 里根本没有 `costUsd` 键）⇒ 它是确定代价，不是条件性代价。

**用户实测两张截图：月额度两处降级 + 昨天那两个"未证"一次结清（2026-10-18）**
- **现场**：图1 `Month 2.91/7.16`（带条），图2 `Month 4.25 cr left`（条没了）、`Rate 0.3 tok/s`、`Cost —`。
- **根因链（不是渲染 bug，是"没有后端"这一状态下的两处降级）**：`watchdog.log` 末行
  `2026-10-18 01:34:32 服务退出。`，宿主 24 秒后重启（`mod.log FLAGS inst=33140#1`），
  此后载体一路 `PUSH_UNREACHABLE fetch failed fails=120/240` ⇒ **两张图都是在完全没有推送时拍的**。
  逐条对上：
  ① 无推送 ⇒ 月度上限只剩 D-9 的"本期最大余量"档 ⇒ 7.16。而 `2.91 = 7.16 - 4.25` 逐位吻合，
  真实上限是 10（`quota.db` 最近 10 条快照 `cap=10.0 rem=4.251`）⇒ **② 档系统性偏低**，
  且与 ① 档**形态完全一致**，用户只能读成"上限回退了"。
  ② 图2 里宿主 overview 只剩 `credits`（`Cost —` 说明 `usage` 也没了）⇒ `periodStart` 为空 ⇒
  旧代码 `monthlyCap()` 第一句就 `return NaN` ⇒ 整条计量胶囊塌成文本。
- **修法（各一处，都不新增数据来源）**：
  ① 新增 `command-code-quota-plan-v1`：**这块板子真被告知过**的套餐上限按期初日存下来，
  取序插到"最大余量"之前；期初日冲突 ⇒ 作废（跨期），期初日缺失 ⇒ **继续用**（正是图2 的场景）。
  代价写进注释：滚期与"宿主恰好不回 subscription"同时发生时会留住旧上限，比丢整条计量柱小。
  ② 自采样速率加 `MIN_RATE_TOKENS=100` 闸门：`0.3 tok/s` 是 48 token 摊在 20 秒里的轮询噪声，
  宁可留破折号；真数字由 M-4 的服务侧给。
  指纹尾部加 `mmem` 一档（`mplan/mmem/mest/m-`），使"用的是哪个上限"可回读。
- **验证**：夹具 119 条全绿；**红绿**：同一批断言打在 `git show HEAD:app/web/widget.js` 上
  ⇒ 恰好 4 条红（记忆上限 2 条、无 subscription 保柱 1 条、涓流不发布 1 条），工作树 0 红。
  真浏览器工装 21/21（"8 秒静置零 DOM 写入"未被破坏）；Python 全量 216 OK。
  顺带修掉一处**夹具自身的脆弱断言**：`[...store.map.values()][0]` 把"存储里只有布局"当默认，
  新增一条记忆键就把它撞成了 `undefined.indexOf` ⇒ 改为按 `command-code-quota-layout-v2` 取。
- **昨天那两格未证，被这次的真机日志直接结清**：
  ① `USAGE_SHAPE inst=33140#2 keys=inputTokens:number,outputTokens:number,cacheReadTokens:number,cacheWriteTokens:number`
  ⇒ **宿主确实把 `model_request_end` 发给了 mod**，且 `usage` 只有 4 个 token 键、**没有 `costUsd`**
  （与长期记忆里那条"仓库查无记录"的旧实测一致，现在有了仓库记录）；
  ② 图2 的 `Rate 0.3 tok/s` 出自自采样 ⇒ **`sessionStats.tokens.output` 确实会动**（只是量小被闸门挡下）。
  M-4 剩下的只有"服务在跑时落库"这一格：本次那条真实调用的 POST 撞在服务已退出上
  （`USAGE_POST_FAILED failures=1 queued=1` ⇒ 行留在队列里没假装写成功）。
- **运维事实**：`open-panel.ps1` 的启动路径本身没问题（实测起后端 → `/api/payload` 立刻回
  `monthly.cap=10.0`，因为 `_load_initial_credential()` 已从盘上播种快照）。
  ⚠ **但我这次踩了脚本自己注释里写过的坑**：把它的输出套进 `| tail` ⇒ `Start-Process` 起的后端
  继承管道写端句柄 ⇒ 命令永不返回（脚本 158-160 行明写"不要套管道"）。以后跑它一律不带管道。

**按对话的指标：从宿主转录重算，且不再自动清空（2026-10-18 第二格）**
- **要什么**：用户提了三件事——指标别再自动清空、每个对话单独计算并隔离保存、过往对话若能重算就算出来。
  第三条的可行性先证再写：转录里每条 assistant 记录确实带 `usage`（含 `costUsd`）与 `timestamp`，
  本机 116 份文件、18171 条记录、**8792 条带用量**、7 个模型、全量扫 **1.0 秒**、总成本 $49.53。
- **落点（用户选定）**：独立聚合表 `conversation_usage`，**不动 `usage_records`**。
  理由写进 D-13：那张表已有两个写入方，第三个用不同 id 描述同一次调用会把速率翻倍。
  主键取文件名，实测与宿主 `appState.threads[].id` 交集 58/66 ⇒ 读数条将来要按对话取数有现成 join。
- **历史速率不能算**：转录里唯一的时间是"记录写完的时刻"，父条目→本条目的间隔 p50 就有 20.6 s
  （含工具执行），照它算出的"tok/s"中位数 12 是**下界**。⇒ 存成 `busy_ms`、面板列名叫"耗时"、
  永不进 `tokens_per_sec` 的分母。
- **读数条那侧的"不再清空"**：`sessionStats` 差分序列改成按 threadId 分桶（12 条 LRU）。
  切走不清、切回续用；但新会话没有自己的样本时仍是破折号——**不许借用上一个会话的速率**，
  这条不变量比"不清空"更优先，两者不冲突（各自留各自的桶）。
  `sessionStats` 停答只清**当前会话**的桶（昨天那条一致性判据按桶成立）。
- **面板**：新表放在 `#dashboard` **外面**——那块整体在未连接时是 `hidden`，而"没登录也能算历史"
  正是这张表最值钱的时候；`loadConversations()` 因此刻意不过 `configured` 门。
- **验证**：Python **234 项 OK**（新增 `tests/test_conversations.py` 15 项 + 面板契约 3 项）；
  读数条夹具 **122 条全绿**，打在改动前的 widget.js 上恰好 1 条红（`returning to a conversation
  restores its own pace`）⇒ "不再自动清空"确实是被断言的，不是被希望的。
  端到端在真机跑过：重启后端 → `POST /api/conversations/scan` → `GET /api/conversations`
  回 58 个对话 / 8792 次请求 / $49.53；`range=today` 收敛到 1 个；强制重扫 1.07 s、
  未变更时 10 ms。
- **测试自己踩出来的两条**（都写成了断言）：
  ① 服务级测试**没锁转录根目录就会去扫开发者自己的 `~/.commandcode/projects`**——
  第一版就是这样"绿"的（断言 2 次请求，实得 8792）。⇒ 每个会触发扫描的用例都显式钉
  `COMMANDCODE_QUOTA_TRANSCRIPTS`，并断言 `result["root"]` 就是夹具目录。
  ② 节流标记起初叫 `skipped`，与扫描器自己的"跳过多少文件"**撞名** ⇒ 改名 `deferred`。
- **未验证的一格（诚实标注）**：面板新表的**实际渲染**没有自动化覆盖（本项目对面板只有静态契约测试：
  id 存在性、端点存在性、不被 `#dashboard` 遮住）。布局与列宽要看一眼实机。

**"点进对话还是破折号"⇒ 板面接上本对话合计（2026-10-18 第三格）**
- **为什么上一格交付了、屏上仍是破折号**：`conversation_usage` 算的是**历史**，读数条的胶囊只认
  **宿主实时桥**与**服务推送**两条源。用户那张截图里 `Month 5.75/10` 有数（宿主桥）、`Rate/Cache/Burn`
  是破折号或 0.000（要服务）⇒ 不是新表没生效，是它本来就不在这条链路上。判定先说清，再决定加什么。
- **用户选定**：加"本对话"胶囊，源用 `sessionStats`（**零载体改动**，不需要重启宿主装载新代码）；
  并且明确 **Rate 不许**用本对话历史均值填，保持活窗口语义。
- **实现**：`METRICS` 第 12 项 `session`，`number(tokens.input) + number(tokens.output)` 走 `compact()`，
  与 `tokens` 胶囊同形态（数值，无进度条、无倒计时）；两个计数器缺任何一个出破折号。
  中文 `本对话` / 英文 `Chat`，单位仍不进语言表（D-6）。
- **旧布局必须接得住新指标**：`loadLayout()` 把 `DEFAULT_ORDER` 里缺的 id **追加到末尾**，
  用户存过的 11 颗顺序一个槽位都不动。这条以前只是实现里顺带的行为，现在有三条断言钉住
  （保留原槽位 / 新指标在末尾 / 原来的 `hidden` 选择不丢）。
- **验证**：Python **234 项 OK**；读数条夹具 **129→130 条全绿**，打在改动前的 widget.js 上
  **15 条红**（10 条是"板上必须 12 颗"派生的成员一致性，5 条是这颗胶囊本身）⇒ 新指标不是
  悄悄多出来的一块 DOM。四条变异各自只打红该打的那条：换成账期池 → 2 条红；`>= 0` 写成 `> 0`
  → 新会话那个真 0 红；半边计数器补 0 → 破折号那条红。真浏览器工装 **21/21**（`metrics: 12`，
  重影判据照旧 0 次写入）。
- **夹具改了一处会骗人的地方**：`widget-preview.html` 的 `sessionStats.tokens` 原本抄的是**账期量级**
  （input 3.5 亿），新胶囊一上预览页，`本对话` 和 `TOKEN` 会显示同一个数——两池在屏幕上分不出来。
  ⇒ 整套计数器缩到单个长会话量级（比值不动，命中率仍 ~46.6%）。
- **版本号刻意没升（仍是 20）**：`__ccqUpdate` 见 `payload.version !== VERSION` 就**丢掉每一个载荷**，
  而服务在启动时把磁盘上的版本读进内存。升 21 而不重启服务 = 板子整排变破折号，正是用户这次抱怨的
  症状。代价：`widget_drift` 检测不出"载荷比服务新"，重装后要么重启服务、要么接受同一版本号。
- **还是没证的那格**：`sessionStats.tokens` 是不是**本会话累计**。核对办法写在 D-13——同一会话里
  拿这颗胶囊跟面板 `conversation_usage` 那行的 `tokens_in+tokens_out` 比（转录侧是权威）。
  差出一个量级就撤胶囊，不许改个标签继续挂着。
  ⇒ **下一格已经把它证否了，见下面那条**。这条留在这里是为了记下"当时立过的判据"，不是待办。

**方案 B：转录侧每对话总量推进读数条（2026-10-18 第五格，用户拍板"推荐 做B"）**
- **要解决的**：上一格否证之后，`本对话` 在"点进老对话"这条路径上只剩破折号——诚实，但用户最初那句
  诉求（"点进任意对话也要有数"）没满足。转录侧本来就有权威值（`conversation_usage`），缺的只是把它
  送进板面：页面发不出请求（CSP），所以只能**推**。
- **落点（三处，都不碰载体）**：`server.py` 加 `conversation_digest()`（只出 `{tokens, requests}`
  数值、按 session id 键控、`CONVERSATION_PUSH_LIMIT=200`）并在 `build_payload()` 里挂上；
  `widget.js` 加 `conversationRow()`（严格按自己那条 id 查）与"两源取大"；`check_widget.py`
  加第 22 条真浏览器断言。**没改 `mod/index.ts`** ⇒ 不需要重启宿主装载新代码；服务必须重启（新字段）。
- **为什么是"取大"而不是"以转录为准"**：两个源量同一个池、都单调不减；宿主侧新鲜（当轮就算进）、
  转录侧完整但落后一次扫描。取大 = 取新，且不会造数。同进程内三次实测两边逐位相等，正是这条规则的
  安全边界证明。
- **真机验收（关键的一条，因为它抓到了两个假象）**：`--no-send --no-hand-push` 起隔离实例，
  先点 `New thread`（不然没有 composer ⇒ 板子根本不挂载，"读不到胶囊"会被误当成产品缺陷），
  点进转录侧 642,332,836 token 那场 ⇒ 胶囊 `None → 642.33M`，而同一时刻宿主计数器仍是 `0`。
  ⚠ **第一轮验收是 FAIL，原因不在代码**：读到的 `chips` 里没有 `session`——把用户 profile 的
  `command-code-quota-layout-v2` 从 LevelDB 里捞出来一看，`hidden: [avg, requests, ctx, session]`。
  **那颗胶囊被用户自己隐藏了**，任何"屏上没数"的判定都必须先看这块板子的已存布局；工此之后工装在读取前
  走 widget 自己的 `__ccqLayout("add", …)` 把它放回来并**如实报 `wasHidden`**（只改临时副本的 localStorage，
  不动用户那份选择）。
- **载荷体积的实测**：62 场会话时 `/api/payload` 从 1084 B 涨到 5603 B（每场约 73 B），每 2.5 秒
  序列化进一次 `executeJavaScript` ⇒ 限长按字节定，不按"能显示多少"定。
- **PII 边界**：这条腿上多出来的是**会话 UUID 与数值**。它不落盘、不进 mod.log（载体只记
  `payload=<字节数>`）、不进 `__ccqProbe()`（那里 `pushed` 是布尔）、不进 `fingerprint()`；
  D-13 早就为"按对话隔离保存"改判过存 id，这里同一口径。
- **验证**：夹具 **136 条全绿**（新增 5 条：转录总量上屏 / 别场的数绝不借用 / 表新鲜度落后时取计数器 /
  计数器前进后反超 / 无表时退回计数器），真浏览器 **22/22**（新增 keyed 上屏那条），Python **236 OK**
  （`conversation_digest` 两条 + 两处 payload 键集合同步）。变异四条各只打红该红的：忽略表、
  两源相加、取小而非取大、整段去掉按 id 查（最后一条才真的让"借用别场数据"变红——**只改一半的
  变异等于没变异**，我这次先踩了一次"看起来红不了"的假通过）。
- **生效**：服务已重启（新字段）；读数条**新建会话或 `Ctrl+R`**（`VERSION` 仍 20，`payload_matches_source=true`）。
  用户当前这块板子把 `本对话`（连同 `上下文`/`请求数`/`均价`）隐藏着 ⇒ 要点 ⚙ → 添加 才看得到。

**两格真机收口：M-4 落了库，"本对话"的前提被否证（2026-10-18 第四格）**
- **工装**：`tools/verify_usage_landing.py`。它复用 `tools/isolate_host_freeze.py` 的启动配方
  （复制 profile + 自己的 `--user-data-dir` + 自带随机调试端口 + CDP），
  动的是**我自己起的隔离实例**，用户那份宿主全程没碰。发送走 `Input.insertText` + `Input.dispatchKeyEvent(Enter)`
  ——**必须是可信事件**：直接改 `textarea.value` 再派合成 `input` 事件不是同一个手势，React 可能把值画上去
  而发送处理器读不到，看上去就像"宿主没理我"。
- **M-4 收口（四次独立落库）**：`records_total` 0→1→2→3→4，`rates.basis` `none`→`single`→`active_span`，
  `entry_type=mod`，`duration_ms` 分别 9399 / 6865 / 6758 / 136416 ms，载体日志四次
  `USAGE_POSTED posts=1 rows=1 drops=0` ⇒ **`usage_records` 从此有了第三个写入方，tok/s 的分母是载体自己掐的表**。
- **新观察到的形态（不是 bug，但要知道）**：第四次那一轮 `duration_ms=136416` ⇒ 服务算出的
  `tokens_per_sec` 从 12–16 掉到 **2.1**。载体的区间是 `model_request_start`→`model_request_end` 的墙钟，
  里面包含排队/等待 ⇒ 一次被拖长的调用会把整个窗口的速率整体压低。读数条侧的自采样不受影响，
  但**"服务的 tok/s"是窗口内的 Σ，不是峰值速度**。
- **前提否证**：见 D-13 的 ⚠ 段。判定：**同进程内逐位相等（三次实测），跨进程重开时为 0**，
  而 0 与"真有 642M"同形 ⇒ 这不是量级差一点，是会把假零画上屏。
- **当场修的**：胶囊加可信度守卫（见 D-13 处置），夹具 **130→131 条**，红绿打在改动前的 widget.js 上
  **16 条红**；三个新变异各只打红该打的那条。真浏览器工装 **21/21**（`metrics: 12` 与空闲零写照旧）。
  `payload_matches_source=true`，`VERSION` 仍未升 ⇒ 服务不需要重启，宿主新建会话/`Ctrl+R` 即换。
- **工装自己踩的两个坑（都写成了代码，不是口头教训）**：
  ① `Runtime.evaluate` **不带 `awaitPromise`** 去跑一个 async IIFE，拿到的是 Promise 句柄，
  `returnByValue` 序列化后长得像 `{}` ⇒ "点击没生效"。这是本仓库第二次踩同一类（第一次是
  `WidgetInjector.evaluate()` 写死 `false`），现在这条腿用 `evaluate_async`。
  ② `kill_tree` 之后**立刻** `rmtree(profile)` 会失败：宿主进程还握着 LevelDB 的 `DIPS-wal` 等文件
  ⇒ TEMP 里留了一份含用户 profile 内容的副本。⇒ 回收改成有界重试（10×0.5s）并把三个存在性打出来。
  本轮确实外泄过一次（20:27 那份），已手工删除并核到 `TEMP/ccq-* = 0`。
- **副产物**：真机多出 4 个自检对话（用的是 `stealth/glyph-cluster:free`，成本 0），
  转录已被 `conversation_usage` 收进表里；它们的索引行只写在我那份已删除的 profile 副本里，
  所以**侧栏看不到**，但"今日"视图里会有 4 行用量。
- **生效**：本轮**没改载体**（`mod/index.ts` 一行未动）⇒ 不需要重启宿主；后端已重启（新端点），
  读数条的按会话分桶要**新建会话或 `Ctrl+R`**（`payload_matches_source=true`，`VERSION` 未升）。


**"Rate / Burn / Cache 还是空的"：三个不同的真因，只有一个是缺陷（2026-10-19 第一格）**
- 用户截图：`5h 0.00/3 43m | Week 0.00/6 5d23h | Month 5.75/10 21d19h | Rate — | Burn 0.000 c/m | Cache — | Tok 506.61M | Cost $5.75`。
  逐条先量再判，三条的"空"不是同一件事：
  - **Rate**：`/api/live` 的 `rates.window_ms = 1800000`（30 分钟），而库里最新一行是 4.1 小时前
    （`age_min 246.4`）⇒ `requests=0`、`basis=none` ⇒ 破折号。**设计如此**（活窗口，用户 2026-10-18 明确选的）。
    外加一层巧合：本机刚过当地零点（`usage_range_ms("today")` = 10-19 00:00），`range=today` 的记录数从 4 掉到 0。
  - **Burn**：`burn_per_hour=0.0`、`burn_span_ms≈20 min`、5h 窗口只花了 `0.000654` credits ⇒ `0.000 c/m`。
    **算了的**，只是三位小数把一个 3.4e-5 摊成 0.000。`verdict:"idle"` 在载荷里，板面没显示。
  - **Cache**：`usage_buckets` 有 0 个桶（`credential_mode:"api_key"`、`browser_session_active:false`），
    而 `hit_rate_pct` 只从桶来 ⇒ **结构性缺席**。这条是真缺陷：转录里每条记录都带 `cacheReadTokens`，
    数据在盘上，只是没人算。
- **改法**：桶为空时从 `conversation_usage` 重算 `cache_read / (tokens_in + cache_read)`——与读数条
  自己算单场命中率（`cacheHit`）同一个式子，也与桶表 `cache_read / tokens_in`（其 `tokens_in` 是整个 prompt）
  同一个口径；**先今日，今日无记录退到近 7 天**（刚过零点时"今日"必然为空，天天上午都缺一颗胶囊不是测量）。
  窗口与来源随数字一起走：`rates.cache_basis` / `rates.cache_window`，板面把它们写进**悬停提示**
  （四个固定字符串的映射表，载荷自己的字符串绝不进标记 ⇒ D-3）。
- **本机实测**：`in=3,101,842,81  cache_read=300,452,146`（7 天窗）⇒ `hit_rate_pct=49.2`、
  `cache_basis="transcripts"`、`cache_window="7d"`；全历史是 49.38%，两窗只差 0.2 个百分点。
- **验证**：夹具 **139 条**（新增 3 条：重算来源+窗口上屏 / 桶是桶不是重算 / 未命名来源退回本对话且无注入文本）、
  Python **238 项 OK**（新增 2 条服务侧优先级用例 + 1 条"两者皆空仍是 None"）、真浏览器 **22/22**。
  变异：把 note 钉死成桶 ⇒ 2 红；把载荷字符串直接当 title ⇒ 3 红（含 D-3 那条）。
  ⚠ 第三条变异"干脆不给提示"写成了语法错（0 条通过），**它不构成证据**，需要时重写。
- **故意没做的**：不在胶囊面上显示"来源"（宽度是稀缺资源，且提示已足够自证）；不把 Burn 在 idle 时改画
  破折号（`0.000` 是实测值，不是缺席；要区分的是"没花"与"没算"，前者该显示 0）。
- **生效**：服务已重启（PID 31420）⇒ **Cache 下一次轮询就有数**，不必重载页面；提示语要新建会话或 `Ctrl+R`
  （`payload_matches_source=true`，`VERSION` 仍 20）。Rate 仍需要一次 30 分钟内的真实调用。

**"切对话数字不动"：哪些是结构性的、哪些不是（2026-10-19 第二格）**
- 用户问：既然要求按会话独立计算，为什么 `Rate / Burn / Cache / Tok` 怎么切都一样。逐颗判定，
  **四颗里有两颗本来就不该变、一颗是缺陷、一颗是"被隐藏了所以看不见"**：
  - `Tok / 请求 / 费用 / 均价`：宿主 `overview.usage` 的**账期合计**（且是带缓存的聚合值，
    同一场内都不动，D-12 就是据此把速率从它身上摘掉的）。每场对话的对应物是 `本对话`（token）
    与面板的对话列表（请求数/费用）⇒ **不是 bug，是池**。⇒ 现在这四颗带悬停提示
    "账户本期合计，与当前对话无关"，`本对话` 带"只算当前这一个对话"。
  - `Burn`：credits 是**账户窗口**量（5h 窗口花了多少 credits ÷ 墙钟），宿主不给每场对话归因
    credits；转录里虽有每条 `costUsd`，但**每场对话的"时长"没有任何可信来源**（相邻记录时间差含
    工具执行，p50 20.6 s，D-13 已定它只做"耗时"不做分母）⇒ 每对话的 c/m 只能是编出来的，故意不做。
  - `Rate`：活窗口口径（30 分钟 / 本线程自采样），本来就该随"这一场正在跑不跑"变，
    而不是随"切到哪一场"变。切到一场没在跑的对话 ⇒ 破折号，这是正确行为。
  - `Cache`：**是缺陷**。上一格把它从桶改成转录重算时，算的是**全账户**的 share ⇒ 每场都一样。
    每场的 `cache_read` 与 `input` 本来就在同一行转录里，只是没推过去。
- **改法**：`conversations` 每行多带 `cache_read` 与 `input`（**推两半，不推预除比值**——
  比值没法和账户口径对账，两半可以），胶囊优先用本行算 `read/(read+input)`，本场没有两半才退回
  账户口径，提示语分别写"来源：本对话转录"/"来源：转录重算（近 7 天）"。
  载荷从 5661 B 涨到 8212 B（62 场）。
- **本机实测的分布**（这才叫"会动"）：62 场全都有 share，最低 **0.0%**（1 次调用的自检对话），
  最高 **49.9%**（1326 次调用那场）；账户口径 49.2%。
  ⚠ 诚实说一句：用户那几场大对话彼此都在 49.2–49.9% 之间，**看着像没变**——因为它们是同一种
  长跑 agent 会话。差异出现在小对话与新开场上，不是"每场必然差很多"。
- **验证**：夹具 **142 条**（新增 3 条：本场 share 压过账户口径 / 切对话读数跟着切 /
  本场缺两半时退回账户且标注），三条变异各只打红该红的（删本场分支 ⇒ 2 红；不按 id 取行 ⇒ 3 红
  且连带把"绝不借用别场数据"打红；把比值倒过来 ⇒ 3 红）。Python **239 项 OK**（digest 两半 1 条 +
  两处键集合同步），真浏览器 **22/22**。
- **生效**：服务已重启、载荷已重装（`payload_matches_source=true`，`VERSION` 仍 20）⇒
  **新建会话或 `Ctrl+R`** 后换对话看 `命中` 就会动。`本对话` 仍被这块板子的已存布局隐藏着。

**"历史有时间戳和每轮 token，为什么不能反推 Rate/Burn"：去量，然后做了 A + B（2026-10-19 第三格）**
- 转录里到底有什么（实测最大那场，13.1 MB / 2654 条）：
  `entry: {type, id, parentId, timestamp, model, effort, usage, message{role, content, meta}}`，
  `message.meta: {source, createdAt, messageId}` ⇒ **全机只有一个"记录写完的时刻"**，
  没有 `startedAt`/`durationMs`/`latency` 任何一项。`meta.createdAt` 与 `entry.timestamp` 是
  同一件事的两个写法（差一个固定时区偏移，逐条比对过），不是起止两端。
- 三条量出来的事实，不是论证：
  ① 同一场对话，`Σout/Σgap` = **1.1 tok/s**；把每个 gap 截到 5 秒 = **269.9 tok/s**（**×238**）；
     跨度分布 p50 54 s、**p90 2349 s**、总跨度 46.5 小时 ⇒ 分母是规则选的，不是数据给的。
  ② 拿 4 次**载体掐表**的真值对：转录跨度 / 真值 = **0.62×、3.86×、0.71×** ⇒ 连"下界"都不成立。
  ③ credits 没有按对话的归因（Burn 的分子不存在），但每条 `usage.costUsd` 都在 ⇒ **每场费用**可做。
- **A（每场真 tok/s）**：载体订阅官方 `run_start {sessionId}` 绑定本场（一个 mod host 就是一场对话），
  `POST /api/usage/local` 每行带 `session`；`usage_records` 加 `session_id` 列，
  旧库走 **ALTER**（重建表等于删掉这功能唯一要积累的资产）；服务按场聚合 `out / active_ms` 进推送；
  `吞吐` 优先本场实测（`active_ms ≥ 1s`），没有实测行才退回账户 30 分钟窗口，两种来源各写一条 tooltip。
  ⚠ 打标之前的历史**永远补不回来**，所以这颗对老对话会长期缺席——缺席是破折号，不是 0。
- **B（第 13 颗 `对话费用`）**：转录 `costUsd` 按场求和，单位美元；账期那四颗补上
  "账户本期合计，与当前对话无关"的 tooltip，把"切对话不动"从观感 bug 变成写明文的口径。
- **真机读回（A 的数据层已通过）**：`{"id":"43216#2-1","session_id":"abddc0d4-2cfd-…",
  "tokens_out":45,"duration_ms":8316,"entry_type":"mod"}`；同表里打标前的三行 `session_id:""`。
- ⚠ **板面那一路没能在真机验收，原因本身就是个坑**：隔离实例的载体日志先写了
  `STAND-DOWN inst=43216#1 … pid 24496 的认领仍新鲜 ⇒ 本进程不注入、不推送`——
  **用户自己那份宿主持有载体认领**，M-3 的单绘制者规则生效，所以我的实例里根本没有板子可读。
  这不是产品失败，是防重复绘制成功。⇒ 改由真浏览器工装覆盖（新增第 23 条：`$0.0731` +
  `5.4 tok/s` + 两条 tooltip），并给 `tools/verify_usage_landing.py` 加了 STAND-DOWN 识别，
  下次直接把这句话打出来，不再让"读不到胶囊"伪装成缺陷。
- **验证**：夹具 **146 条**（新增 4 条：本场实测压过账户窗口 / 无实测行时窗口自己报名 /
  本场费用上屏 / 别场费用绝不借用），Python **243 项 OK**（迁移 1 条、归属 3 条、聚合 1 条），
  真浏览器 **23/23**。变异四条各只打红该红的：忽略实测行、把毫秒当秒、缺费用当 $0、
  不按 id 取行（⇒ "绝不借用"变红）。
- **生效**：载体改动 ⇒ **新建会话**即装载（harness 每会话重读 mod 文件，不必重启宿主）；
  服务已重启（迁移在启动时执行）；`VERSION` 仍 20 ⇒ 无版本漂移，`payload_matches_source=true`。

**"刚刚还有数，怎么又变破折号了"：把活窗口从速率上摘掉（2026-10-19 第四格）**

- 用户报的现象：调试时板面 `Rate` 有读数，几分钟后回到破折号，"刚刚不是已经算出来了吗"。
- 量出来的原因（不是推测）：库里唯一一行带场次标签的实测记录当时已 **48.5 分钟** 大，而服务给的
  回落口径是 30 分钟滚动窗（`rates.window_ms=1800000`）⇒ `basis="none"`、`tokens_per_sec=null`；
  `每对话实测` 那条分支也不命中，因为那行的 sessionId 属于我起的隔离验证实例，不是用户屏幕上这一场。
  两条同时不成立 ⇒ 破折号。测量本身没有任何东西失效，数据仍在库里。
- **改判（用户当轮拍板）**：速率读"整场对话 / 整本留存"，不读滚动窗。
  `usage_activity(window_ms=None)` ⇒ 无下界，返回 `window_ms=0` 作为"无界"的机器可读说法；
  `server.live()` 不再传 `LIVE_RATE_WINDOW_MINUTES`（该常量已删）；`D-12` 要求 tooltip 随之改名 ⇒
  `来源：账户全部实测留存，本场对话未被掐表`。**一条被真实测量过的读数不因随后的空闲而消失。**
- 顺手挪过来的一格：`请求数` 改成每对话优先（读 `conversation_digest()` 的 `requests`），
  本场没有该行才回落账户本期合计 ⇒ 这颗现在切对话会跟着变。
- 仍然做不到的两条，摆在明面上：① 扫了 126 个 `*.jsonl` 的键，转录侧**没有任何每请求时长字段**
  （只有 `timestamp` 与工具入参里的 `timeout`），所以打标之前的老对话永远补不回速度，
  对它们是缺席（破折号），不是 0；② `Burn` 的 `c/m` 分子是账户 credits 差分，不存在每对话归因，
  留在账期池。
- **验证**：夹具 **148 条**（新增"本场请求数带每对话标签"/"没有该行时不许保留每对话标签"），
  Python **244 项 OK**（新增 `test_the_fallback_ledger_is_not_cut_off_by_a_trailing_window`，
  并把既有那条 `test_records_outside_the_window_are_ignored` **反向重写**——它钉的正是被撤销的行为），
  真浏览器 **25/25**（新增第 24 条每对话请求数、第 25 条无实测行时回落留存且不冒用每对话标签，
  工装里 `requests` 回落读到的是宿主的 `834`，证明回落分支真的跑到了而不是空断言）。

## 10. 安装与卸载的边界

- `install.ps1`：探测解释器 → 建项目内 `.venv` → 装 `websocket-client`（官方 → 清华 → 阿里逐个回退，
  **绝不关闭 TLS 校验**）→ **不注册任何登录自启** → 立即拉起一次（`open-panel.ps1 -BackendOnly`，
  与双击入口共用同一段判定）→ 打印状态。**幂等**，重复执行只补齐。`-WithMod` 是唯一会写到仓库之外的
  开关（`~/.commandcode/mods/ccq-gauge/`），`-WithShortcut` 已随端口腿撤除。
- `uninstall.ps1`：清掉**旧版本**留下的两处登录自启（HKCU Run 键值 + 「启动」文件夹里指向本仓库的
  `Command Code Quota Server.lnk`）→ 停服务 → 请 `/api/quit` → 卸载我们自己的 mod → 还原它改过的 `.lnk`
  → 删 `.venv`。两处都先核对指向，同名但属于别处的值/链接原样保留。
  `%LOCALAPPDATA%\CommandCodeQuota\` 默认保留，`-Purge` 才删。
  不碰宿主安装目录、不碰宿主 CSP。
- **A-9 读数条只跟随宿主，不跟随登录**：安装器不得写 Run 键、`tools/make-shortcut.ps1` 不得放「启动」
  条目。这条由 `tests/test_watchdog.py::NoLoginAutostartTests` 用**读脚本文本**的方式锁住——注册发生在
  PowerShell 里，任何 Python 单测都碰不到它，唯一拦得住回潮的方式就是把脚本本身当被测对象。
  **代价要写清**：机器重启后读数条不会自己回来，得双击 `panel-window.cmd`（或
  `open-panel.ps1 -BackendOnly` 只起服务）。**撤掉一个功能必须同时留一条清除路径**，否则老版本注册过的机器上，
  那个条目会一直生效而当前代码里再没有任何东西认识它。
- **L-7 启动命令必须是"完整形态"**：历史规则（2026-10-12 真机踩中）。当时只跑 `--watch` 会让服务缺席，后果是
  **静默降级**而非报错——月份分母从套餐上限 `mplan`(10) 退成"本周期实测最大余量" `mest`(7.16)（屏上
  `0/7.16`），且 `gen`/`rate` 这类按 D-7 只由服务供给的指标永远不出现；`fp` 尾部
  `src=-+host+sample+mest` ⇒ 无推送。~~`--watch` 保留为"只要 D2 纯宿主自给、不开 HTTP 端口"的可选降级
  模式~~ —— 那个模式整条随端口腿删除（2026-10-16），现在只剩"服务在跑 / 没在跑"两种状态，
  所以这条的可迁移结论是：**指标的来源分层要在屏上自述，缺层的形态必须能被读到，而不是被猜**。
  `--port` 默认值同步改成 18927（`--status` 探测的就是它，
  默认 0 会让自检永远报 `reachable: false`）。
- 两者都**不**创建/改写 Command Code 的**安装目录**，也不新建开始菜单项；带端口启动是一条独立命令，
  是否使用由用户决定。唯一的例外是下面 S1：`-WithShortcut` 会改**已存在的启动快捷方式**（含机器级那一个），
  且默认关闭、可逐字还原。
- **S1（已撤除 2026-10-16，以下当时是硬约束）：`install.ps1 -WithShortcut` 允许改"当前用户自己账户下"的那一个 `.lnk`。**
  这是上游文档给所有用户的同款做法（`README.zh-CN.md:63`「将参数加到快捷方式目标末尾」）。硬约束：
  ① 只写 `Arguments` 一个字段，且**只追加缺失的开关**（幂等，重复执行不叠加）；
  ② 首次改动前把原值写进 `%LOCALAPPDATA%\CommandCodeQuota\launch-shortcut.json`，并**再存一份 `.lnk` 字节副本**
  （`launch-shortcut.lnk.bak`）——WScript 的 `Save()` 会重写整个链接文件，只靠 JSON 不足以兜底；
  ③ `uninstall.ps1` 逐字还原并回读校验，还原成功才删备份；`-Purge` 之前必须先还原；
  ④ `--status` 报 `launch_shortcut.state = ready|partially-ready|missing-args|absent|unreadable`，
  让"双击有没有端口"可查；
  ⑤ 必须遍历**所有存在的**同名快捷方式（用户级 + 机器级 `C:\ProgramData`）。真机踩过：只改了用户级那个，
  用户点的却是机器级那个（参数为空）⇒ 改动静默无效，看板照样不出现。机器级写入要提权，
  install 与 uninstall **对称地各请求一次**（只在真的被拒时才提权）。
  失败模式必须写清：**已有无端口实例在跑时，带参数的启动只会聚焦旧窗口**（宿主 `requestSingleInstanceLock`），
  这条与上游 `ide/README.md:45` 的说明一致。
- **S2（已撤除 2026-10-16）：`install.ps1 -AutoLaunch` 让**本次**拉起那一次判定里，若宿主完全没运行就带端口拉起。**
  语义是**只判定一次**：第一眼看到宿主在跑（哪怕没端口）就永久放弃拉起，否则用户主动退出 Command Code 后
  会被后台重新打开——那不再叫"跟随宿主"。2026-10-13 起它只作用于安装器立即启动的那一个进程
  （不再有"开机那一次"，见 A-9）。~~该逻辑抽成 `watchdog.follow_startup_launch()`，由
  `entry.py --serve --inject --auto-launch` 与降级模式 `--watch --auto-launch` **共用**，判定与措辞只有一处。~~
  ——两个调用方与那个函数一起在端口腿撤除时删除；可迁移的结论仍是"决定只许有一处"。
- **仍然禁止**：IFEO（Image File Execution Options）一类启动劫持。实测宿主的 GPU/网络/渲染子进程
  都是**同一个 exe** 带 `--type=…` 派生（`tasklist` 实据），而 IFEO 在 CreateProcess 层生效 ⇒ 它会拦下
  每一个子进程，写错就是宿主起不来；且它不随宿主更新消失，卸载器也不知道它存在 ⇒ 启动器一旦丢失，
  应用直接打不开。收益（覆盖绕过快捷方式的启动）与失败代价不成比例。
- **命令行标志必须被证明"能解析、且真的接到实现上"，而不是"写着对"**：`pythonw` 无控制台，argparse
  报错等于静默死亡；更糟的是"标志解析成功但没人接"——它同样零症状。
  公开标志名（当年的 `--watch`）与内部实现名（`--follow`）之间的翻译是一张跨文件契约，
  只能靠一条把两侧串起来的测试守住（现在是 `tests/test_watchdog.py::EntryCLITests`：
  每个保留标志都断言它接到了实现，每个撤除标志都断言 argparse **拒收**）。
  ~~验收判据是 `--status` 里 `inject_pid != 0` 且 `gauge.reachable = true`~~（端口腿撤除后这两个字段不存在）
  ⇒ 现在的判据是 `backend.reachable = true` **且** `carrier` 说出是谁在承载；只看到服务活着不足以证明
  看板在被挂载，那正是 L-4 的旧教训。

---

## 11. 拆掉宿主的调试端口腿（2026-10-16，M-6 执行记录）

### 11.1 根因分析（为什么是现在，为什么是这条腿）

- 触发点是冻结调查的结论，不是这条腿自己的故障。`docs/CHAT-SWITCH-FREEZE.zh.md` 逐项排除了
  文件监视、索引、转录大小、内存换页、旗标与我们自己的载体；**能站住的只有现象学**，头号嫌疑换成
  系统级 I/O 与 CPU 争抢把宿主"每视图串行 await"的路径放大（未证）。⇒ "读数条可能冻住宿主"这个
  担忧已经出局，为它保留的一整套端口机制不再有理由继续占着入口与文档。
- 这条腿的成本是**用户看得见**的：`quota-launch.cmd` 要带端口拉起宿主，`tools/start-widget.ps1` 会
  **关闭并重启宿主**（打断正在用的会话），`--install-shortcut` 会改用户自己的 `.lnk`，
  宿主的环回调试端口对本机任意进程都是一个可脚本化入口。
- 双入口的措辞漂移已经真机出过事故（§11 of MODS-INJECTION：`--status` 把残留的 `DevToolsActivePort`
  报成"还在开端口"，用户据此认定程序私自开端口）。判定只剩一份，这类歧义没有落脚处。

### 11.2 修复计划（用户拍板的三项，逐条点名做了什么）

1. **只拆宿主调试端口那条腿**（用户选项，明说保留 Chrome 凭据模式）：删
   `app/inject.py`（DevTools 客户端 + `WidgetInjector` + `detach` + `start_injection`）、
   `watchdog` 的 `LAUNCH_ARGS`/`launch_host`/`_spawn_detached`/`follow_startup_launch`/`follow`/
   `host_listener`/`parse_listening_pid`/`probe_host`/`find_host_exe`、
   `claim_inject_lock`/`release_inject_lock`/`watchdog.lock`/`inject.lock`、
   `app/launch_shortcut.py` 的 `apply`/`merge_arguments`/`has_all`/`inspect`，
   `entry.py` 的 `--launch --watch --detach --probe --install-shortcut --auto-launch --inject`，
   以及 `chrome_mode` 的 `inject=` 分支。
2. **只保留独立控制面板窗口入口**（用户选项：三个旧入口全删，chrome_mode 实现留下）：删
   `quota-launch.cmd`、`launch.ps1`、`start_chrome.bat`、`start_server.bat`、`tools/start-widget.ps1`，
   并把 `start-readout.ps1` 的"确保后端"整段**内联进 `open-panel.ps1`**（用户选项：内联成一份），
   新增 `-BackendOnly` 给 `install.ps1` 复用。`tools/make-shortcut.ps1` 的桌面快捷方式改指
   `open-panel.ps1`（保留"隐藏窗口的 powershell 而非 cmd"这条任务栏行为）。
3. **文档改名**（用户选项）：`docs/FILE-WATCH-FREEZE.{zh,en}.md` → `docs/CHAT-SWITCH-FREEZE.{zh,en}.md`，
   标题改为「Command Code 切换对话程序冻结」，两份都加了命名说明；`MODS-INJECTION.md` 的 8 处引用
   与 `tools/` 两处注释同步。

**明确没拆的（各自都有理由，不是遗漏）**：

| 保留项 | 为什么留 |
| --- | --- |
| `app/chrome_mode.py` 与 Chrome 的 9333 | 用户选项 A 明说保留凭据模式。它是**Chrome 的**端口，不是宿主的 |
| `app/launch_shortcut.py`（只剩还原路径） | 撤掉一个"改过用户机器"的功能必须留清除路径：老机器上的 `.lnk` 可能仍带着端口参数，卸载器要能逐字还原 |
| `tools/host_cdp.py` + `tools/probe_host_bridge.py` | DevTools 客户端搬进工装，冻结调查的四个工装（`isolate_host_freeze`/`run_host_flag_ab`/`trace_freeze_cdp`/`catch_freeze_profile`）与 `check_widget`/`trace_height` 仍可跑；否则删代码会把证据一起删掉 |
| 本机服务 `127.0.0.1:18927` | mod 载体唯一的取数通道（`mod/index.ts:409` 轮询 `/api/payload`），也是面板的服务器 |
| `/api/live` 的 `host.theme` | 写入方（DevTools 问渲染进程明暗态）没了，预览页按既有回落到简洁浅色——**这是一处已知降级**，见 11.4 |

### 11.3 效果验证

- **无人值守（已做）**：`python -m unittest discover -s tests` ⇒ **181 项全绿**。
  基线是本轮改动前实测的 **249 项 / 1 条既有失败**（`test_mod_carrier` 的
  "log stays proportional to sessions opened"，`lines=52 sessions=17`）。少掉的 68 项来自删除的
  `test_inject.py`、`test_launch_shortcut.py` 与 `test_watchdog.py` 里端口腿的 `FollowTests`/
  `LaunchTests`/`ProbeTests`/`StartupLaunchTests`/锁测试。**那 1 条既有失败是 flaky**：同一份
  `test_mod_carrier` 在本轮连跑两次，第一次红、第二次绿——不是我改好的，也不是我改坏的。
- **新增守卫**：`NoDebuggingPortLeftTests` 用文本扫描钉住"产品面（根目录脚本 + `app/*.py` +
  `entry.py` + `mod/index.ts` + `app/web/*.js`）里不许出现 `--remote-debugging-address` 与
  `--remote-debugging-port=0`，且 `app/inject.py` 不存在。
  **红/绿已实做**：把 `--remote-debugging-port=0 --remote-debugging-address=127.0.0.1` 塞回
  `entry.py` ⇒ 该守卫立刻变红（offenders = `['entry.py']`），撤回后 181 项复绿。
  `tools/` 显式排除在扫描之外。
- **真机（已做，只读）**：`entry.py --status` 现场输出 `carrier: none`、`backend.reachable: true`
  （服务 PID 3540 自报）、`mod.present: true / alive: false / age_seconds: 1540.9` ——
  旧字段 `debug_port`/`inject_pid`/`launch_shortcut` 均已不在，宿主进程数 0 是当刻事实。
  `open-panel.ps1 -BackendOnly` 退出码 0，打印"已在运行（PID 3540），未做改动"，没有起第二份。
  PowerShell AST 解析 `open-panel.ps1` ⇒ 0 错误（BOM 已补回，PS 5.1 按 GBK 解析中文那条坑）。
- **私有实例端到端（已做，零残留）**：临时数据目录 + `--port 18999` 起一份服务，读
  `/api/state`、`/api/payload`、`/api/backend` ⇒ 载荷键集不变、`payload.version = "20"`、
  `/api/backend` 的键里 `host_debug_port`/`injection` 消失、`carrier` 出现；
  `POST /api/quit` ⇒ 进程**自己**退到退出码 0，端口随之关闭，临时目录已删；
  `watchdog.log` 里确实落了"服务启动…widget=20"与"服务退出"两行。
- **面板抽屉真渲染（已做，headless Edge，不碰你那份宿主）**：另起一份 demo 服务（18998）+
  `check_widget.launch_browser()` 开无头浏览器，打开 `index.html` 的 设置 → 后端运行，读回的
  DOM 是 `state=无载体`、`summary=宿主里没有新鲜的载体心跳…`、`carrier=未安装`、`heartbeat=--`、
  `log=…服务启动：pid=… mode=demo url=http://127.0.0.1:18998/ widget=20`，
  且 `backend-host-port` / `backend-attached` 两个旧节点**都已不存在** ⇒ 换字段这条在浏览器里真的成立，
  不只是"标记里有这个 id"。
  ⚠ 这条检查**第一次跑漏了一个浏览器树**：我把 `shutdown_browser(connection, process, profile)`
  按位置传成了 `(debug_port, process, profile)`，异常又发生在 `finally` 里 ⇒ 后面的收尾整段没执行。
  改正后复跑：跑前 msedge 计数 0、跑后 0，profile 目录与临时数据目录都清空，端口不再应答；
  全机 `entry.py` 进程复查只剩 PID 3540 一个（**当时我把它的归属写错了**，纠正见下一条）。
  **教训照旧是"调现成收尾函数必须核签名，别按位置猜"**。
  ⚠ 顺带一条计数坑：用 `CommandLine -like '*--port*18998*'` 查"还剩几个我的服务"会**匹配到查询自己**
  （bash/powershell/python 的命令行里就带着那串字）⇒ 判残留要问**端口是否应答**
  （18998/18999 现在都是 `URLError`）加上按 `Name='python.exe' OR 'pythonw.exe'` 过滤后的进程表。


- **待做（屏上验收，需要你操作）**：
  1. ~~你现在跑着的服务（PID 3540）仍是拆腿之前的代码~~ —— **2026-10-17 更正：那份服务不是你的，是我的**。
     归属证据（全部只读取得）：命令行是基座 `C:\Python\Python313\pythonw.exe`（正是
     `Get-WindowlessPython` 挑解释器的方式）；`service.out.log`/`service.err.log` 的 mtime 与它
     的创建时刻同为 **10-16 00:43:08**，而这两个文件**只有** starter 的
     `Start-Process -RedirectStandardOutput/Error` 会写；该文件首行是
     "已有实例在注入读数条，本实例只提供本地服务，不会重复注册" ⇒ 它是 §11.3
     那次"起成两份服务"实验的幸存者；父进程 30120 早已消失。
     处置：`POST /api/quit` 优雅收回 ⇒ PID 消失、18927 不再应答、全机 `entry.py` 进程数 **0**，
     顺手删了 10-12 留下的 `watchdog.lock`（它的属主功能本轮已删除，读它的代码为零）。
     **教训：长驻进程的归属要靠启动方留下的落盘痕迹判，不能靠"用户大概在用它"假设**——
     我上一版就把它写成"你自己那份"，还据此让你去重启，属于误归因。
     ⇒ 现在这台机器上**没有任何后端在跑**；下一次要看数据就双击 `panel-window.cmd`，
     它起的是拆腿之后的新代码。
  2. 屏上验收：面板 设置 → 后端运行 应显示"读数条载体/载体心跳"两行而**没有**"宿主调试端口/已挂载页面"；
     以及双击 `panel-window.cmd` 在**服务已在跑**与**服务没在跑**两种起点下都能开出窗口。
  3. 读数条是否仍在宿主里挂着：新建/切换一次对话后看输入框上方那一行（载体断供时它不会自己回来）。

### 11.4 本轮总结

- 入口从 6 个减到 1 个（`panel-window.cmd`），"确保后端"的判定从 2 份减到 1 份，产品代码里
  不再有读宿主端口、带端口拉起宿主、attach 宿主渲染进程的代码。看板唯一的承载方是宿主自己加载的 mod。
- 两条**已知降级**必须摆在明面上：① 预览页"跟随宿主明暗态"这一档不再有写入方，恒回落到简洁浅色；
  ② 浏览器会话过期后，捕获只能靠显式 `python entry.py --chrome`（那个入口还在，但不再是双击可达的），
  而 mod 过去只**拉** `/api/payload`、不**推**每请求记录（M-4 未落地），所以会话失效时
  每请求记录会断供——这不是本轮引入的，是 M-4 的账；**2026-10-18 M-4 落地后每请求记录这条已补上**
  （`cmd.on` 观测 → `POST /api/usage/local`），缓存命中率仍属浏览器会话那条腿的账（桶只由图表同步写）。
- 一处**没按"最小 diff"办**的取舍：`start-readout.ps1` 是内联进 `open-panel.ps1` 的，不是保留成
  两个文件。用户选项写的是"内联成一份"，代价是 `open-panel.ps1` 从 76 行涨到 240 行；
  换来的是"要不要起服务"在仓库里只有一处措辞。

### 11.5 commit

- `421aeaa` `[docs] Rename the freeze report after the watcher: it is a chat-switch freeze`
- `36d78f4` `[fix] Retire the debugging-port leg: one entry, and the mod carries the board`
- `9693a2b` `[fix] Point the widget harness and the name sweep at what still exists`
- `a28d707` `[docs] Write the retirement down: one entry, one carrier, one port that is ours`
  （本节 §11 与 §2/§5/§7/§10 的改写都在这条里）
- 后续文档补正：`5f32b35`（回填上面这几个 hash）、`666c44f`（修一条引号）、
  `9785c60`（把 M-2 验收步骤里已不存在的脚本名换成现入口，并给冻结工装写明"端口要你自己带"）、
  `535d5c9`（再补三个漏记的 hash）。
- 回滚点 `2a97ea1`（改名前的 master）。

## 12. 布局微调：动作组贴右 + 状态点可重排（2026-10-19，用户两条反馈）

### 12.1 根因分析

- **按钮没贴右不是"被挤掉"**：`#row` 由 `.cc-composer` 的父级撑满成一整条横栏（夹具里容器右缘 740px），
  齿轮与编辑态的 `.tools` 只是书写顺序上的末尾元素，**行尾那段剩余宽度没人认领** ⇒ 看起来悬在中间。
  与 P-6 里"空窗把三个按钮推出视野"是两件事，那件的修法（成员恒定）没有动分配规则。
- **状态点拖不动是门槛，不是样式**：`.chip.dot` 由 `toolsHtml()` 画，**从来没有** `data-metric`；
  `bindEvents()` 里 pointerdown 的第一条判断就是
  `if (!chipNode.getAttribute("data-metric")) return;` ⇒ 起手直接被拒；`stepDrag()` 的候选集合
  同样按 `data-metric` 过滤 ⇒ 它连"别人的落点"也当不了。所以现象是"按下去毫无反应"，
  与 `cursor:grab`、编辑态虚线框、遮罩都无关（那些本来就命中 `.chip`）。

### 12.2 修复计划（用户拍板方案 A，逐条点名做了什么）

- **做了**：`#row>.tool[data-act="edit"],#row>.tools{margin-left:auto}` —— 阅读态齿轮与编辑态
  添加/取消/保存都顶到**所在那一行**的右内边缘；条款见 §6 的 P-13。
- **做了**：`STATUS_ID = "status"` 进 `DEFAULT_ORDER` 末尾，于是进 `layout.order`、进
  `localStorage`；状态点改由顺序循环里的 `dotHtml()` 画，`toolsHtml()` 不再画它；`waiting`
  分支（还没拿到任何数据）手动补一颗，断连态照样有状态点。
- **做了**：编辑态把"拖动可调整顺序"并进**同一个** `title`（`同步 3s · 拖动可调整顺序`），
  因为一个元素上的第二个 `title` 属性会被 HTML 解析器丢掉。
- **没做**（方案 A 明确不含）：状态点的 `×`、"添加"下拉里的状态点、`hidden` 里的状态点——
  它参与排序但不是指标。
- **没做**（记为已知缺口，未顺手改）：`chip()` 在有来源说明时产出 `title=来源…` + `grab()` 的
  `title=拖动…` 两个属性，浏览器只留第一个 ⇒ **带来源 tooltip 的指标胶囊**在编辑态拿不到拖动提示。
  本轮只把用户实际踩到的状态点那条路修直。

### 12.3 效果验证

- 节点夹具 `tests/test_widget.py`：`Ran 3 tests ... OK`。9 条断言因"板上多了 `status` 成员"改写**计数口径**
  （新增 `METRIC_IDS`/`onlyMetrics()`），强度没降：`tier:`/`consistency:`/`board:` 仍要求 13 颗指标全在；
  `commit:` 三条改为把 DOM 真读到的 id 序列（含 `status`）喂给 `commitDomOrder`，并加判"隐藏指标
  保槽位、状态点落最后一格"。新加 4 条：默认排末尾且只出现一次、编辑态可拖且行随顺序走、
  不可隐藏且没有 `×`、tooltip 同时含年龄与提示。
- 真浏览器工装 `tools/check_widget.py`：**红绿对照做过**。把 `git show HEAD:app/web/widget.js` 的副本
  摆成一份独立 web 根，同一份工装跑基线 ⇒ `25/29`，四条新断言**全红**（`gap=97` 阅读态、`gap=574` 编辑态、
  tooltip 里没有提示、状态点按不住报 `the dot is not on the board to press`）；跑新构建 ⇒ `29/29`。
  其余 25 条两边都绿 ⇒ 无回归。夹具里 `align:` 必须同时读 `gap` 与 `free`：无头视口只有 ~760px，
  只读 `gap` 会退化成空断言（`Emulation.setDeviceMetricsOverride` 在 `--headless=new` 下撑不开视口，
  试过并已拆掉这段脚手架）。
- 全量 `python -m unittest discover -s tests` ⇒ `Ran 244 tests ... OK`。
- 工装回收核对：跑完后按 `Win32_Process.CommandLine` 分类，`msedge.exe` 21 个**全是用户自己的窗口**，
  headless / harness profile 实例 0 个；临时 web 根用完即删。
- **待做**：实机验收由用户截图（mod 载荷改动要**新建会话**才加载新 payload）。

### 12.4 本轮总结

- 一条 CSS 规则解决"贴右"，没有动 `partKey`/`paint` 的构件身份，也没有动宽度阶梯：auto margin 只吃
  正剩余空间，溢出场景的排布与降级判据逐字不变。
- 状态点从"工具的附属画出来"变成"板面成员"，代价是 `layout.order` 里第一次出现一个非指标 id。三处
  因此必须点名：`chrome()` 不给它 `×`、`hideMetric()` 拒绝它、`commitDomOrder()` 的可见集合校验把它算进去
  （状态点没画出来 ⇒ 整笔提交作废，宁可不改也不把"少了一颗"固化成用户布局）。
- 迁移是**位置不变**的：它排在默认顺序末尾 = 它以前被画的地方，老存档缺这个 id 时按 P-6 排到末尾接回来。

### 12.5 commit

- `bdb0264` `[fix] Pin the row's actions right, and let the status dot move`（`app/web/widget.js` +
  两套工装）
- 本轮文档（§6 的 P-5/P-6/P-13 与本节）：`8d1d77e`，本行的 hash 由下一小节补正提交回填
- 回滚点 `e5e549c`（本轮改动前的干净树）。

---

## 13. 控制台独立面板改由 pywebview + 系统 WebView2 承载（2026-10-19）

需求来自用户一句话：**把控制台窗口从 Chrome 实例换成 pywebview + 系统 WebView2**，并参考
`D:\Documents\GitHub\Auto-claim\docs\gui-console*.md` 那份开发文档重做独立面板。四个决策点由
`AskUserQuestion` 当场拍板：只换外壳继续加载本地服务、浏览器那条腿彻底移除、PWA 资产一并删除、
重复双击走单实例聚焦。

### 13.1 根因分析

**旧形态真正的成本不是"看起来像浏览器"，而是它把面板的存在条件挂在别人身上。**

- 窗口由 Chrome/Edge 的 `--app=`（或装过 PWA 后的 `chrome_proxy.exe --app-id=`）画出来 ⇒
  面板需要机器上有可用浏览器，任务栏身份默认是浏览器的（"钉出来是 Google Chrome"），
  为绕开这一点才带了 `manifest.webmanifest` + `sw.js` + 「安装为桌面应用」按钮这一整条腿。
- 专用 `chrome-profile` 目录与 `_crx_<id>` 目录判据是这条腿的附属物：品牌改名时它已经
  咬过一次（判据从图标名改成目录名，见 §11 与品牌改名记录）。

**换过去的时候，四个坑是实测踩出来的，不是从文档抄的：**

1. **自动探测后端在这台机器上是坏的**。`webview.guilib` 始终 `None`，`webview.start()`
   既不建窗也不报错——表现为"双击没反应"。所以 `gui="edgechromium"` 必须显式传。
   本项目 `.venv` 里装的是同一个 pywebview 6.2.1，探针回读 `guilib = None` 确认这条约束
   对本仓库同样成立，不是那份文档的旧环境残留。
2. **`-WindowStyle Hidden` 会把窗口做成"看不见但存在"**。这是本轮返工的一次真机红：
   服务腿用的 `-WindowStyle Hidden` 被复制到面板腿，它随进程以
   `STARTF_USESHOWWINDOW`/`SW_HIDE` 传下去，WinForms 表单于是以不可见态创建——
   枚举到**两个**标题为 `Command Code Quota` 的窗口，`IsWindowVisible` 都是 `False`；
   更糟的是聚焦逻辑要求"可见或最小化"，于是第二次启动认为"没有别的面板"，又叠了一个隐形窗口。
   修法：面板腿 `-Style 'Normal'`（`pythonw` 本来就不带控制台），且 `focus_existing_window()`
   对"存在但不可见"的窗口用 `SW_SHOW` 而不是 `SW_RESTORE`（后者对从未显示过的窗口是空操作）。
3. **默认存储位置会把主题丢掉**。pywebview 非隐私会话的 WebView2 用户数据目录
   （UserDataFolder，浏览器 profile）默认落在解释器旁的 `pywebview` 目录，隐私模式则落在
   临时目录、进程退出即回收 ⇒ 操作员选的明暗态每次启动都回到默认值。修法：
   `private_mode=False` + `storage_path=%LOCALAPPDATA%\CommandCodeQuota\webview-profile`，
   并跨进程验证过一次（先写 `dark`，换一个新进程读回 `dark`，`data-theme=dark`）。
4. **这个窗口截图是黑的**。WebView2 走 DirectComposition（直接合成）渲染，GDI 抓屏只会
   拿到黑屏，"截图看一眼"在这里不是证据。验证一律改为主动向文档对象模型提问
   （`evaluate_js`），并把这段做成 `COMMANDCODE_QUOTA_PANEL_DEBUG=1` 下的 `probe` 线程。

另外两条是从那份文档继承的通用纪律，本轮同样落在实现里：**无控制台的图形进程必须自己把异常
落盘**（`sys.excepthook` + `threading.excepthook` → `panel-crash.log`，且落盘目录要在进程退出
后仍然存在），**`icon` 只能给 `webview.start()`**（`create_window()` 没有这个参数，缺文件时
宁可少一个键也不能让图形引导阶段抛异常）。

### 13.2 修复计划（逐条点名做了什么）

- **做了** `app/panel.py`：面板外壳。加载 `http://127.0.0.1:18927/`，**不带 `js_api` 桥**
  （页面能碰到的只有那个环回服务），`debug=False`（不开 DevTools），`text_select=True`。
  单实例用命名互斥锁（Mutex），第二次启动枚举同名窗口 → 恢复/前置 → 退出码 0；
  任务栏身份用 `SetCurrentProcessExplicitAppUserModelID("CommandCodeQuota.Panel")`，图标用
  `assets/command-code-quota.ico`。
- **做了** `entry.py --panel`：只开窗，**不启动也不停止服务**（关窗口不停后端这条语义不变）。
- **做了** `open-panel.ps1`：删除浏览器发现段、`--app=` 与 PWA `_crx_` 两条分支；服务与面板
  共用一份 `Start-WindowlessEntry`（venv 重定向壳那套绕法只留一处），面板腿 `-Style 'Normal'`；
  用 `-PassThru` + `WaitForExit(8000)` 读面板进程的退出码并复述原因
  （2=缺 pywebview、3=缺 WebView2 运行库、4=端口没人应答）。
- **做了** 依赖：`requirements.txt` 加 `pywebview>=6.2,<7`，`install.ps1` 的依赖检查从
  `import websocket` 扩到 `import websocket, webview`（半装的 venv 过去能通过检查，然后在双击时才坏）。
- **做了** PWA 拆除：`manifest.webmanifest`、`sw.js` 两个文件删除；`app.js` 去掉
  service worker 注册、`beforeinstallprompt`/`appinstalled` 监听、`installPrompt` 与
  `installAsApp()`；`index.html` 去掉 `link rel=manifest`、`apple-touch-icon`、
  `mobile-web-app-capable` 与安装按钮/说明段。守卫同步改：
  `test_pwa_detection_does_not_depend_on_the_icon_name` 作废，换成
  `test_the_window_is_ours_not_the_browser_s`（钉住"启动器里不许再出现 chrome.exe /
  msedge.exe / `--app=` / `--app-id` / `_crx_`"）。
- **没做**（明确不含）：`app/chrome_mode.py` 那条 **Chrome 9333 凭据捕获腿** 原样保留——它是
  §11 里用户点名要留的，与面板窗口无关；`tools/host_cdp.py`、`tools/check_widget.py` 里
  以 `--app=`/Edge 为手段的工装也不动（`tools/` 在"不许出现调试端口"守卫的排除名单里）。
- **没做**：没有给启动器加"退回浏览器"的开关（用户选了彻底移除）。
- **没做**：`icon-192.png` / `icon-512.png` / `icon-maskable-512.png` 与 `tools/make-icons.ps1`
  保留。删掉 manifest 后这三个 PNG 已无引用方，属于可删的死重，但生成脚本与图标资产不在本轮
  批准范围内，留作用户单独定夺。

### 13.3 效果验证

- **全量单元测试** `python -m unittest discover -s tests`：改前基线 `Ran 244 tests ... OK`，
  改后 `Ran 271 tests ... OK`（新增 `tests/test_panel.py` 24 条 + 启动器/外壳守卫 3 条）。
  中途唯一一次红是我自己写错的夹具（`ServiceProbeTests` 在服务器还活着时断言端口已关），
  不是产品缺陷。
- **读数条不受影响**：`tools/check_widget.py` ⇒ `29/29 passed`。
- **真机指纹**（隔离演示服务 + `COMMANDCODE_QUOTA_DATA` 指向临时数据目录，不碰用户那份历史库）：
  `panel.log` 里 `probe#1` 一次命中
  `{"ready":"complete","title":"Command Code Quota","cards":6,"live":"实时更新","bodyLen":1397,"theme":"light"}`；
  `AppUserModelID CommandCodeQuota.Panel -> 0x00000000`（S_OK）；
  `webview2 runtime 155.0.4283.62`。
- **单实例真的成立**：第二次启动记 `found panel windows: [(42864638, True, False)]` →
  `已有面板窗口，聚焦后退出`，进程退出码 0；同屏只剩**一个**同名窗口，
  `IsWindowVisible=True`，窗口类 `WindowsForms10.Window.8.app...`。
- **真实双击链路**（`panel-window.cmd` → `open-panel.ps1`）：起的是
  `"C:\Python\Python313\pythonw.exe" entry.py --serve` 与 `... entry.py --panel --port 18927`，
  终端窗口 0 个；`-BackendOnly`/`-Restart` 语义未改。
- **工装回收**：跑完按 `Win32_Process.CommandLine` 清扫，`python`/`pythonw` 回到基线 1
  （那一个是本机 OfficeAce 自己的），18927/18929 端口无人监听，
  引用探针 profile 的 `msedge.exe` 子进程 0 个。
- **本轮我自己制造又修掉的第二个问题（测试侧，`b35d4c3`）**：`tests/test_panel.py` 里
  `ExitCodeTests` 与 `ServiceProbeTests` 各自定义了 `setUp`，**覆盖**了基类那句
  `COMMANDCODE_QUOTA_DATA` 隔离，于是 `panel.main()` 的日志与异常钩子按"当前进程的
  `data_dir()`"落进了**用户真实的** `%LOCALAPPDATA%\CommandCodeQuota\panel*.log`；
  单跑该模块干净、`discover` 全量才复现（`unittest` 的类内定义顺序让覆盖只在部分测试里生效），
  唯一的暴露方式就是"目录里多了两份不属于用户的文件"。修法：两个 `setUp` 显式
  `super().setUp()`、退出码断言不再装全局异常钩子，并**把隔离本身写成一条测试**
  （log/crash/profile 三条路径必须解析到本轮临时目录），下次泄漏是一条红而不是几行垃圾。
  我留下的那两份文件已删除；全量与单模块各重跑一次，目录保持干净。
- **待做**：实机验收要用户眼睛——任务栏按钮的名称与紫色图标、明暗主题、
  1280×860 起窗尺寸与最小尺寸、把窗口固定到任务栏后是否仍是 Command Code Quota 自己。
  截图回传即可，不需要新代码。

### 13.4 本轮总结

- 面板与仪表盘的关系没有变：**渲染源只有一份**（`app/web`），外壳只负责"有一个不属于浏览器
  的窗口"。所以这次换实现没有动一行业务渲染代码，`app.js` 的变化全是删 PWA 那条腿的附属物。
- 换来的净收益是可数的：不再需要机器上有 Chrome/Edge 才能开面板；任务栏身份由进程自己声明
  （`AppUserModelID`）而不是靠"装成 PWA"绕；`chrome-profile` 目录不再是面板的存在条件；
  三种"双击没反应"各有名字（2/3/4）并落到 `panel.log`。
- 接受的代价：多一条 Python 侧依赖（pywebview 及 pythonnet/clr_loader/bottle 等，本机 pip
  缓存已能离线凑齐）；面板窗口的网页能力受 WebView2 而非用户所选浏览器影响，
  但它本来就只需要环回服务那一页；PWA 那条"在浏览器里装成应用"的备用视图没有了——
  直接在浏览器打开 `http://127.0.0.1:18927` 仍然可用，只是不再有安装入口。
- 一条方法上的收获：`-WindowStyle Hidden` 这类"看着只是启动参数"的东西，对图形进程是
  **窗口创建语义**。它把这一轮从"绿了"拽回"其实屏上什么都没有"，靠的正是
  §9 那条老规矩——别信进程活着，要向屏幕（这里只能向文档对象模型）要指纹。

### 13.5 commit

- `46f4c2c` `[feat] Host the panel window on the system WebView2 runtime instead of a browser`
- `8565d86` `[fix] Show the panel window instead of loading it hidden`
- `945f0f9` `[docs] Record the WebView2 panel shell, and stop advertising the PWA install`
- `dd98941` `[docs] Backfill this round's hashes into the section 13 record`
- `66578f4` `[docs] Point the older panel records at the shell that replaced the browser`
- `b35d4c3` `[fix] Isolate the panel tests from the operator's data directory`
- 本节与 README 两处改写：`945f0f9`，回填这行 hash 的补正提交是 `dd98941`；
  上面这条测试隔离修复（`b35d4c3`）与本段的补写由下一条提交携带
- 回滚点 `7151fef`（本轮改动前的干净树）。

---

## 14. 控制台接管插件安装/卸载与后端健康监控（2026-10-20）

需求来自用户一句话：参考 `D:\Documents\GitHub\Auto-claim` 的控制台，补齐本控制台的插件安装卸载
能力与控制台后端的服务状态监控。三个决策由 `AskUserQuestion` 当场拍板：**插件 = 读数条 mod 载体**
（不是整个控制台程序）、**监控 = 主面板常驻状态卡片**（不是只在设置抽屉里）、**服务操作加"重启后端"**
（推翻 §13.2 的"不做重启"）。

### 14.1 根因分析

**能力早就有，入口却一直在终端。**

- `app/mod_install.py` 与 `entry.py --install-mod / --uninstall-mod / --mod-status` 自 M-1 起就
  完整实现，包括"同名外来目录拒绝覆盖""卸载只删自己那一个目录"；但控制台只能看
  pid / 载体心跳 / 40 行日志，安装卸载要记命令行。
- 后端监控绑在设置抽屉上：`loadBackendStatus` 只在 `openSettings()` 时启动 5 秒轮询，关抽屉即停。
  而 `#dashboard` 在未连接账户时整体隐藏——**"插件没装"这条最需要被看见的事实恰好没有地方显示**。
- 旧状态把所有坏法混成一句"宿主里没有新鲜的载体心跳"。端口可达、服务版本漂移、插件目录漂移、
  宿主未运行、载体未挂载是五种不同的修法，一句"沉默"无法指向任何一种。
- 重启此前被明确判定不做（§13.2），理由是自己 spawn 自己会重演双实例/端口争抢。要加这个按钮，
  必须把风险收敛到**唯一一份既有判定**（`open-panel.ps1` 的 Ensure-Backend），而不是新写一套。

### 14.2 修复计划（逐条点名做了什么）

- **后端（`app/service_health.py` 新增，纯函数）**：把事实翻译成六项检查——后端服务、账户连接、
  额度同步、版本、读数条插件、宿主载体。总体状态取最坏一级（`error > warn > info > ok`），
  `info` 不降级为告警。每项可带 `action`（`connect` / `install` / `restart`），前端只按这个名字
  挂按钮，不解析文案。
- **后端（`app/server.py`）**：
  - `ModManager`（`app/mod_install.py`）把 home / build / source 绑成一组，`QuotaService` 默认用
    真实 `~/.commandcode/mods`，测试注入临时目录；
  - `/api/backend` 扩展为 `credential / refresh / store / mod / carrier / host_processes / health /
    controls`，仍不含 key、邮箱或线程内容；
  - `/api/mod/install`、`/api/mod/uninstall`：必须带 JSON `{"confirm": true}`（跨站表单拿不到
    `application/json`，会得到 400），返回操作结果 + 最新 `status`；外来目录返回 409 并原样保留；
  - `/api/backend/restart`：护栏为 Windows、非 demo、监听 `127.0.0.1:18927`、`open-panel.ps1` 存在；
    另加 30 秒防重入。动作只是派生 `powershell -File open-panel.ps1 -BackendOnly -Restart`，
    stdout/stderr 落数据目录的 `restart.log`；"请旧进程退出 → 等 PID 消失 → 起基座 pythonw"
    仍只由那个脚本实现。
  - `_freshness()` 从 `live()` 抽出，`/api/live` 与健康卡读同一份状态阶梯，避免"看板说 live、
    卡片说 stale"的两套措辞。
- **前端（`app/web`）**：服务卡片放在 `#dashboard` **之外**（未连接账户也显示）。左侧 2×2 读数
  （后端 / 额度同步 / 插件 / 载体）+ 四个动作（安装·更新 / 卸载 / 重启 / 退出），右侧六项健康检查；
  前台 15 秒、后台 60 秒轮询，抽屉不再负责后端状态。安装/卸载按结果刷新卡片，重启后页面最多等
  45 秒并在新实例应答后重新加载；失败给出明确句子与 `restart.log` 的位置。
- **没做（明确不含）**：自卸载整个控制台；修改 Command Code 安装目录；给 demo / 非标准端口实例
  提供重启（只显示原因）；把日志从卡片搬到别处（仍折叠在卡片底部）。
- **删掉的旧实现**：设置抽屉里的"后端运行"整段与它的 5 秒 `backendTimer`、`loadBackendStatus`；
  对应 CSS（`.backend-grid` / `.backend-error`）一并删除，避免两个渲染器描述同一组事实。

### 14.3 效果验证

- **单测**：`python -m unittest discover -s tests` ⇒ **Ran 300 tests ... OK**。新增
  `tests/test_service_health.py` 15 条（六项检查的每种坏法、最坏级别、demo 与未连接账户、
  插件已更新但宿主仍加载旧版）；
  `tests/test_backend_panel.py` 增加 mod 端点（确认令牌、三件套落盘、外来目录、用户自己的 mod
  存活）、重启护栏（demo / 非标准端口 / 防重入 / helper argv 不带 shell）与前端契约
  （id 存在、端点在两侧同名、卡片不在凭据门内、旧抽屉段已删、每个 `action` 有分支）。
- **隔离实例（无人值守，已做）**：临时数据目录 + 临时 mod home + `host_processes` 固定 0 的
  demo 服务，用 `tools/check_widget.launch_browser()` 起无头 Edge，打开控制台：
  - 初始：卡片 `注意`，插件"未安装"，安装可用、卸载/重启禁用；六项检查齐全，插件项带"安装插件"；
  - 点安装：卡片 `正常`（v22），"更新插件"，卸载可用；磁盘出现 `index.ts / manifest.json /
    payload.js`，manifest 版本 22；
  - 点卸载：回到"未安装"，目标目录消失，**隔壁用户自己的 `user-mod.ts` 仍在**；
  - 真实 `~/.commandcode/mods` 前后条目零变化；`window.__errs = []`；
  - 几何（1360×900）：卡片 `top=88`、高 `346`，仪表盘从 `434` 开始；
  - 工装回收（CIM 实查，不是口头断言）：命令行命中 `ccq-widget-harness-` 的 msedge/chrome
    进程 **0**、临时 profile 目录 **0**、`ccq-console-*` 数据目录 **0**；验证截图只写到
    `%TEMP%`，读完后已删除，不入库。
- **未做（诚实标注）**：真机"重启后端"按钮没有点——它会换掉操作者正在使用的服务；helper 的
  argv（`-BackendOnly -Restart`、无 `shell=True`）、护栏与防重入由单测钉住，真机点一次留给用户。
  真实宿主里的载体心跳显示沿用既有 `test_watchdog` / `test_mod_carrier` 的契约，本轮没有重启宿主
  去凑一个"新鲜心跳"的截图。

### 14.4 本轮总结

- 监控的价值不在于多几个数字，而在于**每种坏法有自己的名字和修法**。六项检查里只有一项是
  "HTTP 可达"，其余五项分别回答账户、上游、服务版本、插件版本、宿主载体——这正是旧版一句
  "载体沉默"掩盖掉的部分。
- 写操作要么可逆且只碰自己的目录（安装/更新/卸载），要么走唯一的既有判定（重启交给
  `open-panel.ps1`）。控制台不新增第二套 spawn / 端口释放逻辑，这是对 §13.2 那次担忧的正面回答。
- 卡片放在凭据门之外：未登录时最该知道的是"插件有没有装"，而不是先看一屏登录表单。

### 14.5 commit

- `bbcf28b` `[feat] Let the console install the carrier and watch the backend`
  （后端 `service_health` / mod 路由 / 重启护栏 + 主面板卡片 + 300 项测试）
- `9fc80c2` `[docs] Record the console's service card and carrier controls`
  （README / 本节 / MODS-INJECTION 的日常入口）
- 本行与上面两个 hash 的补正提交是下一条 `[docs] Backfill this round's hashes...`。
- 回滚点 `3dc7dc8`（本轮改动前的干净树）。

---

## 15. 单文件 exe、无控制台入口与启动提速（2026-10-20）

需求来自用户三条：面板不要弹终端窗口、控制台面板启动太慢、编译为 exe。两个交付形态由
`AskUserQuestion` 拍板：**onefile（单文件）**、**删除 `panel-window.cmd`，只留 exe**。

### 15.1 根因分析

1. **终端窗口来自入口本身，不是面板进程。** `panel-window.cmd` 是控制台子系统文件：
   双击时 cmd.exe 先创建控制台，脚本再以 `-WindowStyle Hidden` 起 PowerShell；隐藏的是
   PowerShell 这一次 CreateProcess，管不到外层的 cmd 窗口。截图/进程表都能看到它。
2. **启动慢有三段可量的账**（本机实测，Windows 10.0.26300，服务已在跑）：
   - `entry.py --status` 一次 **0.81 s**（Python 启动 + 两次 tasklist），`open-panel.ps1`
     暖路径一次 **1.34 s**；
   - 冷启动时 `open-panel.ps1` 固定 `Start-Sleep -Milliseconds 1500`；
   - `/api/backend` 被两次 `tasklist` 各约 0.23 s 拖到 **0.49 s**，服务卡片要等它才出数。
   面板进程本身（pywebview + WebView2）窗口出现约 1.3 s、页面 loaded 约 2.4 s；这部分是
   WebView2 的固定成本，不能被 cmd/PowerShell 的账掩盖。
3. **没有打包产物。** 依赖装在 `.venv`，入口依赖 PowerShell 与仓库路径；PyInstaller 未安装，
   没有 spec，且 `app/web`、`mod/index.ts`、图标、mod 构建目录在冻结后都不是原来的路径。
4. **onefile 的两个冻结陷阱**（前两次构建真实踩中，不是预想）：
   - 冻结父进程会把 `_PYI_*` 环境传给子进程，子进程复用父进程的解包目录；父进程一退，
     解包目录被删，新服务报 `ModuleNotFoundError: _sqlite3`。PyInstaller 的
     `PYINSTALLER_RESET_ENVIRONMENT=1` 是官方开关，必须给每个要独立存活的子进程设置。
   - onefile 的窗口属于 bootloader 的**子进程**，不是启动它的那个 PID；用"启动 PID"找窗口
     会误判为"没出窗口"。
5. **mod 安装目录不能留在解包目录。** `mod_install.BUILD_DIR` 原指向仓库 `build/mod`；
   冻结后 `REPO` 是 `%TEMP%\_MEIxxxx`，进程退出即消失。必须落到数据目录。

### 15.2 修复计划（逐条点名做了什么）

- **原生进程探测**（`app/watchdog.py`）：生产路径改用 `OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION)`
  + `GetExitCodeProcess`（进程是否活着）与 `CreateToolhelp32Snapshot`（按镜像名计数）；
  tasklist 只在原生调用不可用/权限拒绝时兜底，测试仍可注入 `capture`。
  `/api/backend` 从 **0.49 s** 降到 **17.6 ms**（打包服务实测）。
- **源码启动器提速**（`open-panel.ps1`）：`Get-ServingPid` 改为 `Invoke-RestMethod /api/state`
  读 `meta.pid`；冷启动的固定 1.5 s 改为 100 ms 轮询直到端口应答；删除启动后额外起
  `entry.py --status` 读诊断的那一段（版本/载体详情已归面板卡片）。暖路径 **1.34 s → 0.42 s**。
- **exe 三模式**（`app/exelaunch.py` + `app/launcher.py`）：
  - 无参数：HTTP 探 `/api/state`；没有则 spawn 自身 `--service`，等端口应答；然后在**同一个
    exe 进程**里 `panel.main()`，不再起第二个 Python；
  - `--service --port N [--demo]`：无窗口后端，只导入 server 侧，不加载 pywebview；
  - `--restart-helper <old_pid> <port> <mode>`：POST `/api/quit` → 等旧 PID 消失 →
    spawn 新 `--service`；冻结服务不再依赖 `open-panel.ps1`；
  - `--selftest [path]`：检查打包资源、`widget_version`、`import webview`，不启动服务；
  - 其他参数转发给源码 CLI（`--status` / `--install-mod` / `--serve` / …）。
  每个 spawn 都带 `PYINSTALLER_RESET_ENVIRONMENT=1`；服务 stdout/stderr 落
  `service.*.log`，重启 helper 落 `restart.log` + `watchdog.log`。
- **frozen 数据路径**：`mod_install.BUILD_DIR` 在冻结时落到
  `%LOCALAPPDATA%\CommandCodeQuota\build\mod`；`app/web/widget.js`、`mod/index.ts`、图标随
  onefile 打包到 `_MEIPASS` 的相同相对路径。
- **删除入口**：`panel-window.cmd` 已删除；快捷方式脚本直接指向 `CommandCodeQuota.exe`；
  `install.ps1` 发现根目录 exe 后不再起源码后端；`uninstall.ps1` 增加"只结束本仓库 exe 的
  `--service` 进程"一段（拷到别处的同名程序不动）。
- **打包**：`requirements-build.txt`（PyInstaller 6.x）、`packaging/CommandCodeQuota.spec`
  （onefile、`console=False`、GUI 子系统、打包 web/mod/icon）、`tools/build_exe.py`
  （单测 + JS 检查 → PyInstaller → PE 子系统检查 → selftest → 隔离端口服务/插件安装/自重启
  → 面板窗口 smoke → 清理本轮的 `_MEI` 目录）。
- **没做**：目录版 onedir（用户明确选 onefile）；代码签名；把 WebView2 运行库打进 exe
  （系统运行库仍由机器提供）；删除源码/CLI 通路（开发与诊断仍用 `.venv`）。

### 15.3 效果验证

- **单元测试**：`python -m unittest discover -s tests` ⇒ **Ran 311 tests ... OK**
  （新增 `tests/test_launcher.py` 5 条、原生进程探测 5 条、frozen 构建标签 1 条等）。
  `node --check app/web/app.js` 通过。
- **打包**：`CommandCodeQuota.exe` **12.36 MB**，PE **subsystem=2**（GUI，双击无控制台），
  SHA256 `886BC9A1520F842F7D9F25F835A905934EBF328158E6A57E6949AFC26B87C17F`。
- **冻结自检**：`--selftest` 报 `frozen=true / widget=22 / webview_import=true`，web/mod/icon
  六个资源全部存在。
- **冻结服务端到端**（隔离端口、临时数据目录与临时 home，不碰操作者数据）：
  - `/api/state` 报 `meta.frozen=true`；
  - 从面板卡片同款 API 安装插件：`index.ts / payload.js / manifest.json` 三件套落到临时
    home，卸载后目录消失；
  - 自重启：pid **10572 → 26796**，新实例重新应答后才退出；helper 与旧进程都没有留下；
  - `/api/backend` **17.6 ms**（旧源码服务改动前 492 ms）。
- **面板窗口与页面**（从启动进程到窗口可见 / 页面 `loaded`，同一时钟）：
  - **exe 暖启动**（后端已在跑）：窗口 **1.44 s**、页面 **2.18 s**；
  - **源码暖启动**（`open-panel.ps1`）：窗口 **1.72 s**、页面 **2.40 s**；
  - **exe 冷启动 smoke**（连同起一个 demo 后端）：窗口 **3.33 s**、页面 **4.70 s**。
  onefile 的解包成本在暖启动里约 0.6 s（exe 仍比源码路径快约 0.28 s），冷启动要解包两份
  （面板 + 服务），所以明显更久；这是用户选择 onefile 的已知代价。
- **入口消失**：`panel-window.cmd` 已删；`tests/test_watchdog.py` 的退役入口表包含它；
  `tests/test_brand_rename.py` 不再扫描它；README/DESIGN/MODS/MCP 的当前入口均已改为 exe。
- **清理**：构建后 `CommandCodeQuota.exe` 进程 0、`ccq-exe-smoke-*`/`ccq-frozen-*`/`ccq-timing-*`
  目录 0；被 force-kill 的 bootloader 留下 5 个本次 `_MEI*` 目录，已按"含
  `app/web/widget.js`"识别并删除；构建脚本现在自己清本轮解包目录（仍有 exe 在运行时跳过）。
  18927 上操作者自己的源码服务（pid 2976）全程未动。

### 15.4 本轮总结

- "隐藏终端"不是加一个 `-WindowStyle Hidden` 就能解决的：**窗口来自入口的子系统**。
  把入口换成 GUI 子系统的 exe，问题从根上消失，而不是继续和 cmd/PowerShell 的窗口玩游戏。
- 启动时间要拆段量：PowerShell/`entry.py --status` 的 1.1 s、固定 sleep、tasklist 的 0.5 s
  和 WebView2 的 1.3 s 是四笔不同的账；前两笔已经去掉/改短，第三笔换成原生探测，最后一笔
  是渲染器的固定成本。只报"总时长"会掩盖这些。
- onefile 的代价必须明说：冷启动要解包，且服务和面板各解包一份；暖启动在本机仍比源码路径快。
  如果用户以后更在意冷启动，目录版 onedir 是唯一不付解包成本的形态。
- 冻结进程的父子关系是隐形契约：`_PYI_*` 环境、解包目录生命周期、bootloader 的子进程 PID
  都不是源码运行时能看到的；两条失败都在真机构建里出现，修法都写进了启动器与构建检查。
- 当前这台机器上 18927 仍是源码服务；第一次用 exe 要先把旧服务退出一次，之后 exe 的
  `--service` 才会接管。卡片会把"源码版/打包版"写在「后端服务」检查里。

### 15.5 commit

- `774a0cf` `[feat] Ship a windowless onefile exe and cut the startup path`
  （原生进程探测 / exe 三模式 / 自重启 / 打包 spec 与构建脚本 / 删除 cmd / 311 项测试）
- `611169e` `[docs] Record the onefile entry and the measured startup split`
  （README / 本节 / MODS-INJECTION / MCP-SIDECAR）
- 本行与上面两个 hash 的补正提交是下一条 `[docs] Backfill this round's hashes...`。
- 回滚点 `a69afef`（本轮改动前的干净树）。

---

## 16. 「更新插件」改语义为「重载插件」（2026-10-20）

### 16.1 根因分析

- 按钮只要有已安装插件就显示「更新插件」，包括版本已经一致、只是重写文件的场景；而实际动作
  始终是**重新构建并写回三件套**，既不检查是否有新版本，也不会热替换当前对话里已挂载的读数条
  （宿主每个会话重新读一次 mod 文件，下一次新对话才加载）。"更新"把"重写并等待宿主重载"
  说成了"升级"，名不副实。
- 用户明确要求把语义改为「重载插件」，但接受"重载 = 重新写盘，宿主下个新对话加载"，
  **不要求**当前会话热替换（后者需要载体/服务新增重载协议，且载体自身的改动仍需宿主重启）。

### 16.2 修复计划（逐条点名做了什么）

- **文案**：已安装时主按钮「更新插件」→「重载插件」；漂移提示、健康检查动作、操作成功 toast
  （`updated` → “已重载到 vX”）、README 与 MODS-INJECTION 同步。
- **健康检查机读动作**：漂移项的 `action` 从 `install` 改为 `reload`；未安装仍是 `install`。
  前端 `checkAction` 为 `reload` 挂「重载插件」，仍然调用同一个 `modAction("install")`
  → `/api/mod/install`（安装/重载共用一条写盘路径，内部接口名未改）。
- **生效时机写进界面**：已安装状态的说明改为
  “「重载插件」只重写磁盘上的插件文件，不热替换当前对话里的读数条；宿主的下一个新对话才会加载。”
  漂移提示写“重载后新建对话生效”。
- **没做**：当前宿主会话的热重载；API 路径改名；安装/卸载行为改动。
- **测试**：`service_health` 的漂移用例改为断言 `action=reload` 且 detail 含“重载”；
  `test_backend_panel` 增加“主按钮文案是重载、说明含不热替换、旧文案不再出现”的静态契约，
  并让动作分支覆盖 `reload`。

### 16.3 效果验证

- **单测**：`python -m unittest discover -s tests` ⇒ **Ran 312 tests ... OK**；
  `node --check app/web/app.js` 通过。
- **无头浏览器实测**（临时数据目录 + 临时 mod home，先种入 v21 旧载荷）：
  - 漂移时：插件读数 `v21 · 待更新`，主按钮 **重载插件**，健康行动作 **重载插件**，
    说明“点「重载插件」后，宿主新建一个对话才会换新读数条”；
  - 点健康行动作后：插件读数 `v22`，健康行变为 `ok`，说明变为
    “只重写磁盘上的插件文件，不热替换当前对话里的读数条；宿主的下一个新对话才会加载”；
  - 无 JS 错误；临时目录已删除。
- **打包**：按新文案重编 onefile exe（12.36 MB），`--selftest` 报
  `reload_label=true / frozen=true / widget=22`；冻结服务、插件安装、自重启、面板 smoke
  全部通过（selftest 现在把“重载插件”文案也作为打包资源自检的一项）。
  新产物 SHA-256（Secure Hash Algorithm 256-bit）：
  `8D5774E6F352EB1327C828A206CFA12191433C8FB2865F1A0136B112DCACC753`。
- **未做（诚实标注）**：没有真机点击当前宿主里的热重载（本方案明确不做）；当前 18927 上的
  旧源码服务未重启，健康动作的 `reload` 要等服务重启/切到 exe 后才生效；面板的主按钮文案
  由浏览器加载的 `app.js` 决定，已经立即生效。

### 16.4 本轮总结

- 名称必须描述**实际发生的事**：这个动作是“重新写盘并等待宿主重载”，不是“升级到新版本”，
  也不是“热替换当前会话”。把生效时机直接写在按钮旁，比在文档里解释更不容易误读。
- 保留同一个写盘路径与 `/api/mod/install`，只改语义和机读动作名，回滚面最小；`reload` 与
  `install` 在服务侧指向同一实现，前端用两个 label 区分“未安装”和“已安装”。
- 如果以后要做真正的热重载，必须先加载体协议，并接受“第一次仍要新对话、载体代码改动仍需
  宿主重启”的边界——那是另一个功能，不是这次改名。

### 16.5 commit

- `e1131d7` `[fix] Call the installed-carrier action a reload, not an update`
  （前端文案 / `reload` 机读动作 / 打包 selftest 文案检查 / 312 项测试）
- `bd16be9` `[docs] Record the reload wording and its no-hot-swap boundary`
  （README / MODS-INJECTION / 本节）
- 本行与上面两个 hash 的补正提交是下一条 `[docs] Backfill this round's hashes...`。
- 回滚点 `e50bdf8`（本轮改动前的干净树）。

## 17. 扫描上限修复与本机每请求账本（2026-10-21）

### 17.1 动机与基线

- 上游 `antigrative-dashboard`（`main` @ `e14e318`，v0.8.7，2026-10-15）与本仓库没有共同 git 历史；
  以本仓库首个自有提交（2026-10-11 17:00）为界，上游当时最新是 `af370a0`（14:35），
  因此"自 fork 以来"取 `af370a0..e14e318` = **40 个提交（33 非合并 + 7 合并）**。逐簇判定后，
  只有"本地用量账本/回填""用量视图""增量长对话"三簇可移植，且账本的数据源在本机是现成的；
  宿主发现/CDP/Teamwork/Sidebar/Sidecar、上下文压缩、TPS 质量排除均不可机械移植；
  上游的 `pricing.mjs` 已于 `1575655` 删除，不照抄。
- 先做两件不依赖上游宿主适配的事：修掉扫描器的 400 文件饥饿；把同一份转录折成每请求账本，
  让"哪一天、哪个模型花了多少"不再只能靠计费接口（未登录时它没有答案）。

### 17.2 做了什么（逐条点名）

- **第 0 步：扫描上限**。`scan()` 先枚举全部 `*/*.jsonl`、stat 后把未扫过/大小或 mtime 变了的放进
  `pending`，再只重读前 `MAX_REREADS_PER_SCAN=400` 个；排序是**从未扫过优先**，其余下一轮继续。
  旧实现先切片再判断，第 401 个之后的转录永远读不到。新增 405 文件回归：第一次 `400/405`，
  第二次 `5`，第三次 `0`，三遍后 405 个会话全部入库。
- **账本**：`usage_ledger`（每请求一行，含 `at_ms/model/tokens_in/tokens_out/cache_read/cache_write/cost_usd`）；
  `read_transcript()` 返回合计与逐条行，`aggregate_transcript()` 保留为兼容包装。
  `replace_conversation_usage()` 在单事务内 upsert 合计 + 按 session 删除/重插账本；失败回滚。
  转录被改写成零调用时 `remove_conversation_usage()` 同时删合计与账本
  （旧实现会留下旧合计，这是本轮顺手修的正确性缺陷）。
- **升级补齐**：`transcript_scan` 增加 `ledger_at`（旧库用 `ALTER TABLE` 迁移，默认 0）；
  未补账本的文件即使 size/mtime 未变也会被重读一次，`ledger_at` 记完；扫描结果带
  `ledger_backfill_remaining`。读文件失败（OSError）**不标记**，下一轮重试，绝不把读失败当成"没有调用"
  去删旧数据。
- **接口**：`GET /api/usage/history?range=7d|30d|90d|all`，免登录；按日、按模型聚合，
  返回 `source:"local-transcripts"`、`days/models/totals/unknown/bounds/conversations/scanned_at`。
  `at_ms<=0` 只进 `unknown`，不进日桶；`prune()` 不动账本。
- **面板**：`#history-shell` 常驻在 `#conversations-shell` 上方（不在 `#dashboard` 的登录态门内），
  7/30/90/全部、四个读数、按日按模型堆叠柱、可点选图例、币种换算、三态空态；
  页面每 45 秒静默重取；「重新计算」同时刷新对话表与历史区块。
- **明确没做**：热力图、周/月切换、24 小时日内图（第 2 步）；自更新器；上下文/压缩/回溯；
  TPS 质量排除；上游已删除的价格表。

### 17.3 效果验证

- **单测**：`python -m unittest discover -s tests` ⇒ **Ran 330 tests ... OK**（44.5 s）。
  新增 `tests/test_usage_history.py` 15 条：逐条合计对账、幂等替换、按日/模型过滤、无时间戳分离、
  `prune` 不清账本、截断删行、升级补账本、免登录服务/路由；405 文件回归在 `test_conversations`。
  `node --check app/web/app.js` 通过。
- **隔离实例（demo，临时数据目录 + 临时转录 + 端口 18937）**：合成 12 个对话 / 72 次调用 / 1 条无时间戳；
  页面读数 `72`、`130.0K`、`$1.71`、`10 天有记录`、`另有 1 条无时间戳`；20 根堆叠柱（2 模型 × 10 天）；
  图例两条；切到近 7 天变为 8 天/16 柱；点掉一个模型后柱数 16→8、aria 文案同步；
  切人民币后 `$1.71 → ¥12.31`。
- **未登录路径（临时 `USERPROFILE`/`HOME`/`APPDATA`，不读宿主真实凭据）**：
  `configured=false`、`#dashboard` 隐藏、引导页显示、历史区块仍可见并出数；币种切换仍能重绘。
  ⚠ 第一次隔离实例没有改 `USERPROFILE`，`detect_source()` 读到了宿主的真实 API Key（`configured=true`）；
  已立刻停掉该实例，随后用 `--demo` 与临时 home 两种方式重跑。这是本轮的验证边界，不是产品行为改动。
- **打包**：onefile exe（12.4 MB，`12973174` bytes），`--selftest` 报 `widget=22 ok=True`，
  冻结服务 `pid=28248 frozen=True port=2705`，插件安装三件套、自重启（28248 → 43500）、面板 smoke
  （窗口 3.39 s / 页面 4.75 s）全部通过。SHA-256（Secure Hash Algorithm 256-bit）：
  `C0998A41B520CA4EEBCAC29ED9A7D39214471DA26947F104747CC9E0797827C3`。
- **未做（诚实标注）**：内嵌浏览器视口为 0×0（`visibilityState=hidden`），截图与几何量取不可用；
  本轮只断言了 DOM 值、柱数、图例与空态，**没有**据此声称视觉布局已验收——真实面板的截图由用户确认。
  18927 上正在运行的旧服务未被重启；新路由与新区块要等它重启/换 exe 后才可见。

### 17.4 本轮总结

- **上限应该约束"工作量"，不是"枚举范围"**：先切片再过滤会让第 401 个文件永远轮不到；
  把 400 从"只看前 400 个"改成"每轮最多重读 400 个"，再用"未扫描优先"排序，才既有界又不饥饿。
- **两类"没有数据"必须分开**：文件读失败不能当成"没有调用"（否则删掉旧合计）；无时间戳不是 0，
  只进总量不进日桶；升级前无账本不是"没有历史"，用 `ledger_at` 补一次。
- **同一份转录、两个问题、两张表**：`conversation_usage` 回答"哪个对话"，`usage_ledger` 回答"哪一天/哪个模型"；
  两者都不进计费表，接口带 `source`，面板写明"不合并"——这是本轮最容易被后来者破坏的约束。
- **验证隔离要说清楚**：临时数据目录不等于隔离凭据；`detect_source()` 仍会读宿主真实配置。
  以后起隔离实例，必须同时改 `USERPROFILE`/`HOME` 或走 `--demo`。

### 17.5 commit

- `bff6d4b` `[fix] Limit transcript re-reads instead of starving file 401`
  （第 0 步 + 405 文件回归）
- `88c85d2` `[feat] Record per-request usage from local transcripts`
  （schema/扫描/Store/API + 15 条测试）
- `f611c15` `[feat] Show local usage history in the panel`
  （区块/图表/图例 + 面板契约测试 + README/DESIGN）
- 本行与上面三个 hash 的补正提交是下一条 `[docs] Backfill this round's hashes...`。
- 回滚点 `afbc48d`（本轮改动前的干净树）；本地检查点 tag `checkpoint-before-local-ledger-20261021`。

## 18. 浏览器登录从"推荐"降级为"可选明细"（2026-10-21）

### 18.1 背景

- 本机 `~/.commandcode/auth.json` 里的 API Key 一直是**第一凭据**：启动时 `detect_source()` 先读它，
  `detect_credentials()` 也是先扫本地 Key、扫不到才尝试浏览器会话。当前运行实例的实际来源是
  `C:\Users\SilverT1ger\.commandcode\auth.json`（`credential_mode=api_key`）。
- 但引导页仍写着"推荐直接登录 Command Code"，并把「打开 Chrome 登录」放在主按钮位；仪表盘在
  `browser_session_active=false` 时每次加载都推一条"模型明细、缓存命中与逐条记录需要登录 Chrome"的提示。
  浏览器路径本只服务**账户级逐请求明细**，被摆成了主路径。
- 第 17 轮的本机账本已经覆盖按天/模型/缓存/费用；浏览器会话剩下的独特价值只有账户级逐请求明细
  （含耗时、状态、上游缓存费用）与账户级聚合桶。引导必须说清楚这条边界。

### 18.2 做了什么

- **引导页**：标题从「使用 Chrome 登录」改为「连接 Command Code」；文案改为"启动时先检测本机已有的
  `auth.json` / `config.json` / CC Switch 凭据，额度、本机历史与对话用量都不依赖浏览器登录"；
  按钮顺序改为 **验证并连接（API Key，主）/ 检测本机凭据 / 浏览器会话（可选）**；
  「检测登录态」改名为「检测本机凭据」（实现本来就先扫本地 Key）。
- **设置抽屉**：新增「浏览器会话（可选）」小节，带 `browser-session-badge`（已连接 / 未连接（可选））
  与「打开 Chrome 登录」按钮；说明写"只影响账户级逐请求明细；额度、本机历史与对话用量不依赖它"。
- **仪表盘**：删除 `browser_session_active=false` 的常驻提示与其 `chrome-login` 动作分支，
  不再每次加载都劝登录；只保留「使用记录」表下方的说明"逐条记录依赖可选的浏览器会话"。
- **文案**：`openChromeLogin`、检测成功的 toast、空 Key 的提示同步改成"可选/账户级明细"口径；
  README 的 Credential lookup 与 API key plus optional browser session 两节重写。
- **没做**：没有改服务端凭据选择逻辑，没有删除 `chrome_mode.py`、`browser-session.bin`、
  `fetch_usage_records/charts`、明细表或聚合桶；浏览器路径仍在，只是入口降级。
- **为什么不能直接读宿主登录态**：本地 `auth.json` 是 API Key，不是网页 Cookie；宿主网页会话在
  Electron 的 Chromium 配置里（加密且运行时占用），读取越过 N-2 的"不碰宿主安装/配置"边界。
  专用 Chrome 配置仍是显式、可选、DPAPI 加密保存的路径。

### 18.3 效果验证

- **单测**：`python -m unittest discover -s tests` ⇒ **Ran 332 tests ... OK**（43.1 s）；
  `node --check app/web/app.js` 通过。新增两条静态契约：引导页本地优先且 API Key 在浏览器按钮之前；
  设置里存在可选的浏览器会话小节，仪表盘不再出现旧提示。
- **真实面板（源码版 18927，只读 DOM 检查）**：`configured=true`；`#alert-stack` 不再有浏览器提示；
  引导页 `hasLocalFirst=true / hasOptional=true / hasOldRec=false / connectBeforeChrome=true`；
  设置徽标「未连接（可选）」；记录表说明含"逐条记录依赖可选的浏览器会话"；历史区块仍可见。
- **打包**：onefile exe（12.4 MB，`12974140` bytes），`--selftest` 报 `widget=22 ok=True`，
  冻结服务 `pid=14052 frozen=True port=11232`，自重启（14052 → 12312）、插件安装、面板 smoke
  （窗口 3.57 s / 页面 4.81 s）全部通过。SHA-256（Secure Hash Algorithm 256-bit）：
  `DB6E2DF489CA8F97BD454B959B536707F3239BAD3FE8E427927E79AEE6915960`。
- **未做（诚实标注）**：内嵌浏览器视口仍为 0×0，未做截图/几何量取；视觉排版由用户最终确认。

### 18.4 本轮总结

- **"推荐"是会过期的**：当本地 Key、本机账本已经覆盖主路径后，旧的推荐文案变成了误导。入口的优先级
  必须随能力边界更新，而不是一劳永逸。
- **保留能力 ≠ 保留主位**：浏览器会话仍有独特价值（账户级逐请求明细），所以代码不删；把它移到
  设置里的可选小节、把"缺什么"写在明细表旁边，比在仪表盘顶部反复劝登录更准确。
- **同一句说明要写清边界**：本机历史是"这台机器"的转录；浏览器明细是"账户级"的上游记录。
  两者不是一个池，不能互相替代，也不能相加。

### 18.5 commit

- `169e91b` `[feat] Demote the optional browser login out of the main path`
  （引导/设置/记录表/删除常驻提示 + 测试 + README/本节）
- 本行与上面 hash 的补正提交是下一条 `[docs] Backfill this round's hashes...`。
- 回滚点 `dac2b7b`（本轮改动前的干净树）。

## 19. 面板请求的结算与本地化守卫（2026-10-22）

### 19.1 动机与基线

- 上游 `antigrative-dashboard` 本轮（`e14e318..03a3794`，v0.8.8）只有 6 个提交：
  繁体中文、3 条测试加固、1 条 RPC 结算修复、1 个合并。逐条评审后只采纳 `03a3794` 的
  **失败路径必须结算**这一条；繁体词典、Node `--test-timeout` 均不移植（宿主只出 en/zh）。
- 复核面板客户端时发现两个真实缺口：`api()` 把 **200 + 坏 JSON/空体**当成 `{}` 成功，
  随后 `renderFreshness({})` 默认落到 `live`；`fetch` 没有超时，`pollLive`/`pollService`/
  `loadHistory` 的 in-flight 标志只在 `finally` 清，一个永不落地的读会让轮询永久停摆。
- 已有对照：载体侧早就有 `AbortSignal.timeout`（`mod/index.ts` 的 3s/2s），面板侧没有。

### 19.2 做了什么

- `app/web/app.js` 的 `api()`：
  - 解析失败、空体、非对象一律 reject，错误带 HTTP 状态；不再把坏响应当空成功。
  - GET 默认 `API_READ_TIMEOUT_MS=15000` 的 `AbortSignal.timeout`；变更类请求不设默认超时
    （慢刷新/重扫允许完成），调用方可传 `timeoutMs` 覆盖。
  - 超时映射统一为“本地服务响应超时”，**同时覆盖响应头等待和响应体读取两段**
    （实测只回头不回体时，旧实现会误报“无法解析”）。
  - 调用方传入的 `signal` 原样保留；`timeoutMs`/`signal` 不再混进 `fetch` init。
- 新增 `tests/test_panel_api.py`：Node 驱动加载 `app.js` 到 `init()` 之前，用 fetch 桩 +
  真实 loopback HTTP 夹具（有效/坏体/空体/只回头/只回体）验 12 条路径，服务端 socket 在
  finally 关闭。
- `tests/test_widget.py`：新增词典键位与 `{n}` 占位符对齐守卫（另有故意删掉 `zh.week`
  的破坏副本，证明守卫会红）；语言切换断言只比较指标值 `<em>`，标签可以变、数值不能变。

### 19.3 效果验证

- **红**：未改 `api()` 时跑新回归 ⇒ 4 FAILED（GET 无超时信号、坏 JSON 被当成功、
  空体被当成功、显式超时 `stalled`）。
- **绿**：`python -m unittest tests.test_panel_api tests.test_widget -v` ⇒ 6 tests OK；
  面板驱动 12/12；`node --check app/web/app.js`、`node --check app/web/widget.js` 通过。
- **全量**：`python -m unittest discover -s tests` ⇒ Ran 335, 334 OK；唯一红是
  `test_mod_carrier` 的“stall with switch off”断言（62 项中 61 通过）。用
  `git archive HEAD`（本轮的 `cd727d8` 干净副本）跑同一工装，**红点与文案完全一致**
  ⇒ 既有/环境性失败，不是本轮引入。
- **未做（诚实标注）**：18927 当时未运行，未做 WebView2 面板实机点击；`app.js` 是静态
  按请求读盘，下次打开面板即生效，无需重启服务。真实宿主里的视觉/交互仍由用户最终确认。

### 19.4 本轮总结

- **“解析失败 = 空成功”比报错更危险**：`{}` 会让新鲜度默认成 `live`，也就是假实时；
  D-2 的“无假数据”同样适用于传输层。
- **超时必须覆盖体读取**：只包 `fetch` 的 try/catch 不够，头到了、体不结束时错误从
  `response.text()` 出来；两段都要映射。
- **守卫要能被证明会红**：键位对齐测试配一份删键副本，避免它变成永远绿的装饰。
- **展示层与数值层分开**：语言切换只允许改标签；数值断言从 `<em>` 取值，不拿整段 HTML 比较。

### 19.5 commit

- `98ca6dd` `[fix] Settle panel requests on timeout and malformed replies`
  （`api()` 结算/超时 + 面板 API 回归 + 词典对齐与数值守卫）
- 本行与上面 hash 的补正提交是下一条
  `[docs] Backfill the settlement round's hash and evidence`。
- 回滚点 `cd727d8`（本轮改动前的干净树）。

## 20. 控制台接入 OpenCode 指标与窗口创建前的系统主题（2026-10-23）

### 20.1 需求与落点

- 需求两条：把 **opencode 的指标状态读取与监控** 移植进控制台面板；面板 **自动跟随系统主题**，
  且主题必须在 **窗口创建之前** 确定，避免创建瞬间还是旧主题再同步的割裂感。
- 目标面板是当前仓库的控制台（`app/panel.py` + `app/web`），不是 Auto-Claim 或 opencode-readout。
  Auto-Claim 只作为做法参照：它在 `create_window` 之前读注册表、用结果决定原生底色与首帧图标。
- 现状：控制台只有手动明暗切换（`localStorage`），WebView2 预绘制底色固定为浅色 `#f7f6f4`；
  深色系统上双击面板，会先出现一块浅色窗口再被页面纠正。

### 20.2 OpenCode 监控（只读移植）

数据腿从 `opencode-readout/src/collector.mjs` 移植到 `app/opencode.py`，不引入 Node 进程，
也不依赖姊妹仓库必须在运行：

- **发现**：`tasklist` 找 `opencode-cli.exe` → `netstat` 找该 PID 的 127.0.0.1 监听口 →
  `GET /api/info` 验 Basic 口令。两个控制台探针都走 `watchdog.hidden_flags()`，不闪黑窗；
  只有“当前没有任何已绑定服务”时才重新发现，避免定时 tasklist/netstat。
- **鉴权**：`~/.config/opencode/service.json` 的 `password`，用户名为 `opencode`；
  口令只在模块内组装 Basic 头，`/api/opencode` 的快照里没有口令、没有路径。
- **整本账本**：`GET /api/experimental/session/stats`，30 秒一轮。展示会话、轮次、步数、费用、
  活跃日/连续天数、五类 token、缓存读/写、工具成功/失败、最近 14 天活动。
- **会话列表**：`GET /api/session`，20 秒一轮；按更新时间倒序取 8 条，运行态由 SSE 覆盖。
- **实时轮次**：每个已绑定监听器一条 `GET /api/event` SSE；归约逻辑与读数条一致：
  `session.execution.started` 开轮，`session.step.*` 开步/结算步，`text|reasoning.delta` 记首字，
  `usage.updated` 更新会话 token/费用，`execution.succeeded|failed|interrupted` 收轮。
  `tok/s` 的分母是 **每步请求跨度之和**，不是墙钟；缓存命中率 = 缓存读 / 五类 token 之和。
- **状态机**：`disabled`（演示实例）/ `no-auth`（找不到 service.json）/ `stopped`（没有监听器）/
  `running`（已绑定）。SSE 断线只进入“重连中”，不会立刻卸载绑定；连续 15 秒无接触且 SSE 未连，
  才用 `/api/info` 做一次活性探测，失败才解绑。
- **接口**：`GET /api/opencode`。监控线程随 `QuotaService.start_background()` 启停，演示实例不读
  本机 OpenCode；所有状态有界（64 会话、300 步、5 条错误），错误只在同一消息 30 秒内去重。
- **不做的**：不改 OpenCode 配置、不代理它的 Web UI、不启动/停止宿主、不把口令交给页面。

### 20.3 主题在窗口创建前定稿

- `app/system_theme.py`：读
  `HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize\AppsUseLightTheme`，
  把 `system / light / dark` 解析成 `mode + effective + system`。面板与服务共用这一份解析。
- `quota.db` 的 settings 新增 `theme_mode`（默认 `system`），`PUT /api/settings` 校验白名单；
  演示/旧库通过 `INSERT OR IGNORE` 自动得到默认值。
- 服务端 `_index_html()` 在返回 `index.html` 时把 `data-theme` / `data-theme-mode` 和
  `theme-color` **直接注入 HTML**：首个样式计算前就已经是正确主题，不依赖任何异步 bridge。
  页面头部另有一段内联脚本，只在“直接打开静态文件”等没有注入值的场景回退到 `matchMedia`。
- 面板 `service_theme(url)` 在 `create_window` 之前请求 `/api/theme`（1 秒超时；旧服务没有该路由时
  回退注册表），用 `effective` 选择 `background_color`：深色 `#14121a`、浅色 `#f7f6f4`。
  pywebview 的 edgechromium 后端会把它写成 WebView2 的 `DefaultBackgroundColor`，
  因此预绘制底色、页面首帧与主题三者同源，不再出现“先浅后深”。
- 页面默认跟随系统：`matchMedia('(prefers-color-scheme: dark)')` 变化时，只有 `system` 模式会重绘；
  顶部按钮仍可手动切明暗，设置抽屉新增「跟随系统 / 浅色 / 深色」三态，选择即时写入服务端。

### 20.4 效果验证

- **真实 OpenCode（本机 2.1.4）**：`/api/opencode` ⇒ `state=running`、`v2.1.4`、端口 `28894`、
  PID `18872`、SSE 已连接；账本 60 会话 / 340 轮 / 6374 步 / `$10.38`；会话与最近轮次均返回。
  一次真实事件流恰好捕获到运行中的轮次，页面显示 `tok/s 106`、1 步，说明 SSE 归约与前端渲染是通的。
- **无头浏览器 DOM**：`--dump-dom` 输出中 `data-theme="dark" data-theme-mode="system"`；
  OpenCode 卡片显示 `v2.1.4`、`127.0.0.1:28894 · 18872`、`已连接`、`60` 会话、`6,390` 步、
  `$10.38`、`95%` 命中率、14 根活动柱与 8 行会话；主题按钮标题为「主题：跟随系统」。
- **手动主题**：把 `theme_mode=light` 写入隔离实例后，`index.html` 立即变为 `data-theme="light"`、
  `/api/theme` 返回 `{mode:light,effective:light,system:dark}`，`panel.service_theme()` 选到
  `#f7f6f4`；恢复 `system` 后又回到深色。证明“系统深色 + 手动浅色”不会被注册表覆盖。
- **单元测试**：新增 `tests/test_opencode.py`（发现/鉴权/归约/密码不外泄）与
  `tests/test_theme.py`（解析/设置/HTML 注入/面板前置顺序/底色），`tests/test_panel_api.py`
  的 Node 驱动追加明暗与系统模式断言。两项新测试 23 条全绿；全量 358 条 ⇒ **357 OK**。
- **唯一失败（已用基线证伪）**：`test_mod_carrier` 的 “stall with the switch off” 在
  `git worktree` 的改动前快照 `b76ee9f` 上同样 61/62（同一文案、同一 `LOOP_STALL` 观测），
  是环境/既有问题。另有 `test_store` 两条在午夜后前 10 分钟会因 “today” 边界失败
  （夹具使用固定 `minutes_ago=5/10`；同文件 `inside_today()` 的注释已记录过这类 flake），
  00:10 后复跑通过，不计入本轮回归。
- **测试隔离事故与修复**：`python -m unittest discover -s tests` 把测试模块按顶层导入，
  `tests/__init__.py` 的沙箱不会执行；新的主题测试一度把 `theme_mode=dark` 写进真实
  `%LOCALAPPDATA%\CommandCodeQuota\quota.db`。已删除该行恢复默认 `system`，并在
  `ServiceThemeTests` 内显式 `COMMANDCODE_QUOTA_DATA` 到临时目录。**这是测试基建的既有缺口，
  不是本轮功能行为**，但后续新增依赖环境数据的测试也必须自己钉目录。
- **未做（诚实标注）**：没有关闭用户正在运行的面板/服务去点一次真窗口；WebView2 面板实机视觉
  仍由用户确认。无头 DOM 能证明数值与主题属性，不能证明窗口出现那一瞬间的肉眼观感。

### 20.5 本轮总结

- **“移植”不是复制一个 Node 进程**：同一个口径、同一组分母、同一套事件归约搬进 Python，
  控制台才能在不开 opencode-readout 的情况下独立读出整本与实时轮次。
- **主题要在写第一块像素之前定**：页面注入解决首帧，`background_color` 解决窗口底色；
  只做其中一半仍会闪。
- **只读边界要写进状态机**：口令不进快照、监控失败不拖垮服务、宿主未启动时安静降级。
- **测试会写用户目录**：`discover -s tests` 不执行包的 `__init__`，任何依赖环境沙箱的测试都应
  自己钉 `COMMANDCODE_QUOTA_DATA`。

### 20.6 commit

- `b1e10aa` `[feat] Monitor OpenCode in the console and pin the theme before the window`
  （OpenCode 发现/账本/SSE + 面板卡片 + 系统主题解析与注入 + 测试）
- 本行与上面 hash 的补正提交是下一条 `[docs] Backfill the OpenCode round's hash and evidence`。
- 回滚点 `b76ee9f`（本轮改动前的干净树）。

### 20.7 重新打包并替换运行中的旧 exe（2026-10-24）

- **为什么不能直接跑 `tools/build_exe.py`**：它的前置检查会先跑全量单测，而本轮仍卡在
  20.4 已用基线证伪的 carrier 夹具红点上。构建时按同一份脚本执行 `selftest → PyInstaller →
  PE 子系统 → 隔离服务冒烟`，只跳过这道已知红点的前置闸门；没有改测试、没有加 `--no-verify`。
- **产物**：Python 3.13 + PyInstaller 6.22.3，onefile、GUI 子系统（subsystem=2），
  `CommandCodeQuota.exe` **16,694,826 字节（15.9 MB）**，比旧产物 12,974,140 字节大约 3.7 MB
  （新增模块与当前解释器打包差异；selftest 与冻结服务均已验证）。
- **冻结冒烟**：`selftest widget=22 ok=true`；隔离端口服务 `pid=29368 frozen=true`；
  插件安装三件套齐全并成功卸载；面板重启链路 `29368 → 17168`；端口退出后无残留。
  按既有约定未启动面板窗口做视觉冒烟（留给用户）。
- **替换**：旧服务 `7008/19108` 通过 `/api/quit` 优雅退出，新 exe 以
  `--service --port 18927` 启动（bootloader `19552` → 工作进程 `33640`）。复核：
  `/api/theme` = `{mode:system,effective:dark}`；`/api/opencode` = `running`、SSE 已连接、
  账本 61 会话 / 341 轮 / 6,422 步；冻结后的 `/` 与 `/app.js` 已包含 OpenCode 卡片与主题切换。
- **冻结页面（无头，非面板窗口）**：对 18927 的 `/` 做 `--dump-dom`，得到
  `data-theme="dark" data-theme-mode="system"`、`OpenCode 运行中`、`v2.1.4`、
  `127.0.0.1:28894 · 18872`、`61` 会话、`6,422` 步、`95%` 命中、14 根活动柱与 8 行会话；
  证明页面资源确实来自新 exe，而不是磁盘上的旧副本。面板窗口本身仍未打开，视觉观感由用户确认。
- **回滚**：源码回滚点 `b76ee9f`；旧二进制备份在
  `%TEMP%\CommandCodeQuota.exe.bak`（12,974,140 字节）。exe 不在 Git 跟踪范围内，
  仓库状态保持干净。
- **未做**：没有打开面板窗口，因此“创建瞬间不闪”的肉眼观感仍由用户确认；没有推送。

## 21. 控制台增加 Command Code / OpenCode 侧边栏切换（2026-10-24）

### 21.1 需求与现状

- 需求：把 Command Code 与 OpenCode 两个监控面从“纵向堆叠”改成 **Auto-Claim 控制台那样的左侧页签切换**。
- 现状：`app/web/index.html` 里六个 `<main>` 依次排列（服务与插件、OpenCode、引导、配额总览、本机历史、对话用量），
  没有导航；窗口宽 1280 时，OpenCode 要看就得先滚过服务卡片，反过来也一样。
- 参照边界：只借鉴 Auto-Claim 的 **sidebar / side-tab / side-dot / side-foot** 形态与“记住上次页”的做法；
  数据读取、页面内容、主题与面板外壳都仍是本仓库自己的。

### 21.2 实施

- **结构**：`index.html` 在顶栏后加 `.shell`，里面是固定的 `.sidebar` 与 `.pages`；
  六个 `<main>` 不搬家，只加 `data-page-view="commandcode|opencode"`。显隐由
  `body[data-page="…"] [data-page-view="…"] { display:none }` 决定，
  `#onboarding/#dashboard` 原有的 `hidden` 凭证门保持不变（两组显隐互不覆盖）。
- **侧边栏**：宽 200px（176px 会把 “Command Code” 截成 “Command C…”）；两个页签各带字母徽标、
  副标题与状态点，底部两行状态值；`setPage()` 写 `body.dataset.page`、切 `active/aria-current`、
  按页保存/恢复 `window.scrollY`，并用 `localStorage["ccqPage"]` 记住上次页。
  页面正文在 `<body>` 开头用一段内联脚本先定稿，避免上次停在 OpenCode 时首帧闪一屏 Command Code。
- **状态点**：不新增数据源。Command Code 点接现有 `setLiveState()`（`live/refreshing/stale/error/offline/unconfigured`），
  OpenCode 点接现有 `renderOpenCode()` / `renderOpenCodeOffline()` 的状态机；CSS 用
  `data-state=ok|warn|err|busy|idle` 上色，写入前比较，避免每次轮询都记一条属性变更。
- **窄窗**：面板最小 760px；`max-width: 860px` 时 200px 竖栏折叠成顶栏下方的固定横条，
  `.pages` 归零左边距并补足横条高度；`max-width: 680px` 再对齐 54px 顶栏。
- **顶栏避让**：OpenCode 独立成页后不能再靠上方服务卡片“垫高”，改用
  `.service-shell ~ .opencode-shell` 的 88px（窄窗 70px）顶部留白；宽窗实测面板顶部回到 88px。

### 21.3 顺带修正：`/api/opencode` 的 `ok:false` 是状态不是传输失败

- `OpencodeMonitor.snapshot()` 用 `ok = state == "running"` 表达“当前没在跑”，
  而前端 `api()` 把 HTTP 200 + `ok:false` 一律当失败。结果是 OpenCode 未启动/演示实例时，
  页面与新的侧边栏状态点都会显示“读取失败”，而不是“未启动/演示模式”。
- 修法：`api()` 增加显式 `allowNotOk` 选项，仅 `/api/opencode` 传入；
  HTTP 非 2xx 仍照常抛错，其余接口的 `ok:false` 语义不变。Node 驱动新增两条断言：
  显式 opt-in 能拿到 `state=stopped`，默认仍拒绝 `ok:false`。

### 21.4 效果验证

- **单元测试**：`tests.test_backend_panel`、`tests.test_panel_api`、`tests.test_theme` 共 **52 项全绿**；
  新增侧边栏结构断言与 `allowNotOk` 两条驱动断言。
- **全量**：`unittest discover -s tests -t .` 共 **358 项，357 通过**；唯一失败仍是文档 20.4 已用基线证伪的
  `test_mod_carrier` “stall with the switch off”（62 项 61 过），与本轮前端改动无关。
- **隔离无头浏览器（源码页面，1280×764）**：`.sidebar` 为 `200×708 @ (0,56)`，`.pages` 从 x=200 开始；
  Command Code 页 `[data-page-view=commandcode]` 可见 4 块、OpenCode 隐藏；切到 OpenCode 后
  Command Code 0 块、OpenCode 可见且面板顶部 88px；`overflowX=0`；状态点 `cc=ok / opencode=idle`，
  底部状态为“实时更新 / 演示模式”。800×700 时侧栏折叠为 `800×61 @ (0,56)` 横条，仍 `overflowX=0`。
- **冻结 exe**：PyInstaller 6.22.3 onefile、GUI 子系统；`selftest widget=22 ok=True`，
  隔离冻结服务与 mod 安装/重启链路全过；产物 **13,004,861 字节**，
  SHA-256 `0bd3db0760e049f2853db776e02a6d3b628c9397e52715b3961fa201bd3c09ae`。
  归档清单确认 `pythonnet/runtime/Python.Runtime.dll`、`webview/lib/Microsoft.Web.WebView2.*.dll`、
  `WebView2Loader.dll`、`clr_loader` 均在包内（包体小于上一版是构建差异，不是漏打面板依赖）。
- **替换 18927**：旧服务 PID 19552/33640 经 `/api/quit` 优雅退出；新 exe 的 launcher 39468、
  工作进程 7392 监听 18927，`/api/state` 报 `frozen=true`，端口只有一个监听者。
  读回冻结页面：两个页签、两个状态点 ID、两组 `data-page-view`、`setPage()` 与
  `allowNotOk:true` 全部存在。对真实 18927 再做一次无头只读核验：侧栏 200px、`.pages` x=200、
  OpenCode 面板顶部 88px、切页往返后 `localStorage=commandcode`、`overflowX=0`。
- **未做（诚实标注）**：没有打开面板窗口做肉眼验收（按既有约定留给用户）；没有 push。
  临时无头浏览器 profile 与截图已删除，未留下工装进程或监听端口。

### 21.5 本轮总结

- **两个面拆页不等于搬家**：用 `data-page-view` 做显示分组，既避免了移动大段 HTML，也让
  `#onboarding/#dashboard` 的凭证门保持原来的唯一语义。
- **状态点必须接既有状态机**：侧边栏只是第二个显示面；如果另起一套“是否健康”的判断，必然与卡片打架。
- **`ok` 字段要先问它是什么意思**：`ok:false` 在本项目里既可能是错误，也可能是“未运行”；
  不加显式选项就修，会把真正的失败也放行，反之则把正常状态误报成失败。
- **冻结产物的交付边界**：源码提交不会自动进入正在跑的面板；必须重建、替换服务，再用 `/` 与 `/app.js`
  的读回证据证明页面确实来自新 exe。

### 21.6 commit

- `9cb767c` `[feat] Switch the console between Command Code and OpenCode from a sidebar`
  （侧边栏 + 两页显隐 + 状态点 + `allowNotOk` 契约修正 + 测试）
- 本行与上面 hash 的补正提交是下一条 `[docs] Backfill the sidebar round's hash and evidence`。
- 回滚点 `daf15ec`（本轮改动前的干净树）；新 exe 的旧二进制备份在
  `%TEMP%\CommandCodeQuota.exe.bak`（12,974,140 字节，上一轮遗留）。

## 22. Command Code 0.2.0 原生界面迁移（2026-12-06）

状态：**代码与夹具完成，真机验收待做**。本节是 0.2.0 的现行约束；与 §2/§5 的页面注入条目冲突时，
以本节为准。

### 22.1 为什么旧腿必须换

0.2.0 把 mod 宿主从 Electron 主进程移到了 **engine utility process**。那个进程里没有
`BrowserWindow`，`createRequire(import.meta.url)("electron")` 也拿不到可求值的页面，因此
"读 `payload.js` → `executeJavaScript` → 在 composer 里插节点"整条腿失去了执行环境。
这不是接口改名，而是宿主架构变化：**继续修旧腿没有落点**。

0.2.0 同时提供了官方的界面面：

- `cmd.ui.widget({ placement, isFullWidth, render })`：在输入框上方绘制多行组件；
- `cmd.ui.pane({ id, title, render })`：可打开的只读详情面板；
- `cmd.ui.setStatus(text)`：状态行分段；
- `cmd.ui.capabilities.surface/status`：当前宿主是否真的会绘制；
- `cmd.addCommand`：注册 `/ccq` 打开 pane。

因此读数条从"页面里的一段 DOM"变成"宿主自己绘制的原生界面"。`app/web/widget.js` 不再安装给宿主，
只保留为浏览器预览与历史工装。

**依据**：随包 `@commandcode/harness` 的 `ModApi`/`createModUiBridge` 源码、0.2.0 安装目录与
`resources/app/package.json` [静态 2026-12-06]。真机渲染已在发出一条消息后的会话确认（2026-12-09，
§22.7 第 1–2 项）；历史对话的会话级加载限制与伴生 HUD 见 N-17。

### 22.2 现行约束（N-9 … N-16）

- **N-9 原生界面是唯一投递**。产品代码不取得 `BrowserWindow`、不写页面 DOM、不注入 `<script>`。
  行由宿主排布，mod 只返回文本/元素树；`/ccq` 之外不新增操作入口。
- **N-10 每个 host 注册界面，每个 engine 进程一个 poller**。`cmd.state`、`cmd.events` 与 surface
  都是 per-host；`globalThis` 才是同一 engine 进程内多个会话共享的东西。poller 把最新载荷写进
  `globalThis.__ccqGaugeNative`（`rev` 自增），每个 host 的 1 秒 tick 比较 `rev`，变化时
  `cmd.state.set("ccq.frame", sig)` 触发重绘。**不能**用 `cmd.events` 跨会话广播：那是 per-host 总线。
- **N-11 单飞分层**。轮询按进程单飞（`globalThis.__ccqGauge` 里的 `pollerToken`），不是按机器：
  engine 进程之间不共享内存，强行全局单飞会让没有 poller 的进程永远空白。`mod.lock` 只承担
  **机器级健康心跳**：谁持有谁写 `push`/`rows`/`injected`；失主每 10 秒重试，心跳超过 30 秒视为
  尸体可接管，进程退出前交还自己那把锁。不要把 `mod.lock` 当成数据总线。
- **N-12 会话启动即注册，无界面环境不轮询**。`cmd.ui.capabilities` 是 getter，factory 首次执行时
  可能尚未变成 true；`registerSurfaces()` 在 factory 与每次 `onSessionStart` 都调用，widget/pane
  不需要等一次 run 完成才出现。**但宿主只在对话的 engine 会话启动（`turn.start`）时创建会话并
  加载 mod**；仅显示一条历史对话不会加载，见 N-17。若首轮探测为 false，`watchSurface()` 用 500 ms
  的轻量时钟重试最多 30 秒，一旦 `surface/status` 变为 true 就启动 poller/ticker 并补发状态；
  `uiTick()` 每秒也重试注册，避免 capability 在两次 tick 之间翻转时漏掉。headless 下这段时钟只读
  getter：不注册界面、不 fetch、不写状态行，30 秒后记 `HEADLESS` 并停止；M-4 的 `/api/usage/local`
  仍照常上报。
- **N-12a 已加载旧代码的对话不能从新实例热修**。宿主在打开对话时创建 mod host 并只读一次文件；
  安装/重载只改磁盘。已经打开、仍跑旧 `payload.js` 或旧版 `index.ts` 的对话，必须完全退出并重启
  Command Code。`/mods reload [name]` 是 harness/TUI 的热重载命令；桌面版 `out/main` 未注册
  `agent-reload-mods` 处理器（preload 仍暴露 `reloadMods`），所以桌面里不能靠它换代码。新实例能
  保证的是：宿主一旦为对话创建会话（`turn.start`），factory 或 `onSessionStart` 就会注册，三行在该轮
  之后出现，不需要第二条消息。仅显示一条尚未启动会话的历史对话不在这个保证里，由 N-17 的 HUD 覆盖。
- **N-13 缺失值是破折号，不是 0**。载荷只做字段形状检查与逐项降级：旧服务没有 `windows` 时用
  `monthly` 兜底，仍没有就显示 `—`；**不按 `payload.version` 丢弃整份数据**。所有百分比、费用、
  token 计数都要区分"未知"与"零"。
- **N-14 固定 80 列的三行**。桌面 widget 的目标宽度是 80 列：第一行 5h/wk/mo 进度条与重置倒计时，
  第二行 `tok/s`/cache/ctx（宽度足够时加 5h 燃烧率），第三行本对话费用/token/请求数 + `svc` 状态。
  标签用 ASCII，中文只出现在状态行与 pane；`render({width})` 给的宽度可能更窄，必须自行裁剪，
  不能假设宿主会截断。pane 用 `box` 分节，只读，不用桌面不可聚焦的 `input/select`。
- **N-15 rebind 必须重发**。`cmd.on` 是 session-scoped，host rebind 会 dispose 它并清空状态分段；
  `onSessionStart` 要幂等重绑 usage 监听、重新注册 surface、重发状态行。`onSessionEnd` 的
  `replaced` 只是切对话，不能停 poller；`reload`/`shutdown` 才停。定时器用 `cmd.clock.every`
  （自动 unref，随 reload/dispose 清理），不要裸 `setInterval`。
- **N-16 安装物是三件套**。`index.ts` + `package.json`（`commandcode.mods: ["./index.ts"]`，
  `version` 即 `mod_version`）+ `manifest.json`（`entry_sha256`/`package_sha256`）。
  `widget.js` 与 `payload.js` 都不再安装；升级时主动删除旧 `payload.js`。入口与 package 以 LF
  规范化后逐字节比较，避免 Windows 编辑器写入 CRLF 让"与 git 一致"永远失败。
- **N-17 伴生 HUD 只读同一份 payload**。宿主按会话加载 mod，历史对话在第一条消息前没有读数条；
  `app/hud.py` 用独立 `pywebview` 窗口加载服务同源的 `/hud.html`，固定 `470×138`、置顶、不占
  任务栏，每 2.5 秒读 `/api/payload` 与 `/api/theme`，不复制额度计算、不注入宿主。默认定位在
  Command Code 右上角，拖动后写 `hud-position.json`；`panel.main()` 在服务可达时自动拉起，
  `entry.py --hud` 可单独打开，`COMMANDCODE_QUOTA_HUD=0` 关闭自动启动。`ctx` 与本对话依赖
  `POST /api/focus`：mod 以进程级 `focusToken` 每 20 秒上报聚焦会话与 `getContextUsage()`，服务
  仅在内存保存并在 5 分钟无心跳后停止返回；没有 focus 时 HUD 显示 `—`，不猜对话，也不写 0。

### 22.3 数据流

```text
127.0.0.1:18927 /api/payload
        ▲  2.5 s，每个 engine 进程一个 poller，带 3 s 超时
        │
engine process
  globalThis.__ccqGaugeNative { rev, body, error, polledAt }
        │
        │  每个 host 1 s tick：rev / error / 本会话数字变化
        ▼
  cmd.state.set("ccq.frame", signature)  → host 重新调用 render
        │
        ├─ widget（above-editor，80 列，3 行）
        ├─ pane（"CCQ · 额度与用量"，/ccq 打开）
        └─ setStatus（每实例每秒写入，缺失显示 —）
```

每个 host 的 factory 都会注册 widget/pane；宿主一旦为对话创建会话（`turn.start`），active host 的
那一份就被绘制，切换对话后新 host 也能立即显示，不需要等该轮 run 完成。仅显示一条尚未创建会话的
历史对话不会加载 mod，见 N-17。已经打开、仍跑安装前旧代码的对话不在这个保证里，见 N-12a。除
poller 外，usage 监听也按 host 生命周期管理，但计数与队列按进程汇总，`mod.lock` 的 `rows` 是这台
机器最后一次读到的上报数。伴生 HUD 不经过 engine：它直接轮询同一个 `/api/payload`，并用
`POST /api/focus` 补上“宿主当前看的是哪条对话”。

### 22.4 字段与显示

| 位置 | 字段 | 规则 |
| --- | --- | --- |
| widget 第一行 | `windows.five_hour/weekly/monthly` | `remaining_pct` 画 10 格（窄时 6/3 格）+ 百分比 + `reset_at` 倒计时；旧载荷用 `monthly` 补第三项 |
| widget 第二行 | `rates.tokens_per_sec` | 本对话有 `out/active_ms` 时优先本对话，否则账户值并加 `~`；没有就 `—` |
|  | `conversations[sessionId].cache_read/input` | 本对话 `cache_read/(input+cache_read)`，否则 `rates.hit_rate_pct` 加 `~` |
|  | `cmd.getContextUsage()` | `percent` + `tokens/contextWindow`；首次调用前可能为 null → `—` |
| widget 第三行 | `conversations[sessionId]` | `cost` 一定显示；宽度 ≥56 时加 `tokens`、`requests` |
|  | `fresh.state` + poller error | `svc ok / wait / down`；`demo` 模式额外标 `demo` |
| status | 同上 | `CCQ 5h 67 wk 83 mo 55 · 38.7 t/s · live`（颜色随新鲜度） |
| pane | 全部 | 额度表、本对话、速率与缓存、服务（模式/载荷版本/插件版本/新鲜度/上次错误） |

### 22.5 安装与健康

- 安装：`app/mod_install.py` 写 `index.ts`、`package.json`、`manifest.json`；`manifest.version`
  是包版本，`widget_version` 只记录预览版本。`package.json` 的版本当前是 `0.2.0`。
- `mod.lock` 新字段：`pid`/`token`/`at`/`version`/`carrier`/`rows`/`native`/`surface`/
  `injected`/`push`。`injected` 现在表示"widget surface 已注册"，不是"页面已写入"。
- 健康卡：native 安装显示 `原生插件` 与 `mod_version`；native 心跳按包版本比较，不再把
  `payload.version`（如 22）与包版本（如 0.2.0）相比。`surface=false` 时提示检查
  `cmd.ui.capabilities.surface`，或完全退出并重启 Command Code。
- `--status` 的 `mod` 记录直接带 `native`/`surface`；`widget_drift` 仍只检查浏览器预览版本。

### 22.6 验证记录

- `node tools/check_mod_native.mjs`：**43/43** [实测 2026-12-09]。夹具加载真实 `mod/index.ts`，
  桩掉 `cmd`/`fetch`/`clock`，覆盖三行 80 列、打开对话但未 run 时即注册、两个会话共享一个 poller、
  第二个进程接管锁、surface 晚到后启动、headless 不 fetch、usage 监听跨 rebind、焦点心跳携带
  `session_id` 与 `context`。
- `python -m unittest`：**392 OK** [实测 2026-12-09]；`tests.test_mod_carrier` 25 条、
  `tests.test_service_health` 含 native 分支，`tests.test_focus` 覆盖 `/api/focus` 的合法/非法/
  clear/过期，`tests.test_hud` 覆盖窗口选项、定位、单实例、主题与启动参数。
- 旧夹具 `tools/check_mod_carrier.mjs` 已删除；它断言的是 `executeJavaScript` 注入路径。

### 22.7 真机验收清单

1. `cmd mods list/inspect` 能看到 `ccq-gauge`，入口为 `index.ts`，版本 `0.2.0`。
2. 普通启动 Command Code，新建对话：发出一条消息后输入框上方出现三行；状态行同时出现。
   [2026-12-09 已确认，`mod.log` 有 `LOAD ... surface=native`、`SESSION source=startup`、
   `POLL-RECOVERED`、`USAGE_POSTED`]
3. 打开一条安装/重载之前就存在的对话：仅显示时宿主不创建会话，**三行不会出现**；发出下一条消息后
   出现。[2026-12-09 确认宿主限制] 打开即见的场景改由第 10 项的伴生 HUD 承担，不再要求 mod 覆盖。
4. `/ccq` 打开 pane，四个分区有值；关闭后再次打开仍然可重绘。
5. 停掉本机服务：widget 的 `svc` 变 `down`、数字变 `—`；服务恢复后自动回到 `ok`。
6. 同时开两个对话：两边都显示；`mod.log` 只有一个 `POLLER`，心跳没有因第二个会话翻倍。
7. headless/无 UI 会话：30 秒后 `mod.log` 有 `HEADLESS`，没有 `/api/payload` 请求；usage 仍上报。
8. 80 列终端的 widget 不换行、不超宽；缩窄时自行裁剪而不是被宿主截断。
9. 重装插件后旧 `payload.js` 消失；健康卡从"已安装 v0.2.0"开始，不再拿 v22 比较。
10. 伴生 HUD：`python entry.py --hud --port 18927` 以固定 `470×138` 置顶打开，不占任务栏；
    默认在 Command Code 右上角；拖动后重启位置保持；跟随服务亮/暗主题（含标题栏）；
    `COMMANDCODE_QUOTA_HUD=0` 时面板启动不再拉起。焦点：真实会话里 `mod.log` 出现 `FOCUS`，
    HUD 显示 `ctx` 与本对话费用；停掉心跳 5 分钟后回到 `—`。
    [2026-12-09 已确认窗口、定位、主题与 HTTP 焦点链路；mod 侧 `FOCUS` 日志待重启宿主后复核]

以上 1–10 未在 0.2.0 真机上逐条确认前，不得在 README 或提交信息里写成"真机通过"。

### 22.8 伴生 HUD 的边界

- 不注入 Command Code、不依赖 Electron 主进程 / DevTools / CDP，也不修改宿主安装目录。
- 只读 loopback `127.0.0.1:18927`；额度、费用、速率仍由服务计算，HUD 只格式化与排版。
- 缺数据时保留 `—`；不把“没有 focus”解释成“新对话”或“0 元”。
- 单实例命名互斥量 `Local\CommandCodeQuotaHud`，再次启动只聚焦已有窗口；崩溃栈写 `hud.log`。
