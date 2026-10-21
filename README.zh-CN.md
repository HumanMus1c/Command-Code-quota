# Command Code Quota

[English](README.md) | **简体中文**

Command Code Quota 是一个面向 **Command Code GOAT** 的本地优先用量看板。它读取与 Command Code
CLI 相同的账户与计费接口，并结合宿主机自己写下的会话转录，把数据全部留在本机：一个只监听回环地址的
本地服务、一个 SQLite 数据库，以及一条可选注入 Command Code 桌面端的读数条。

它可以显示 5 小时、本周、本月的额度与重置倒计时、credits 余额、计费周期统计、按模型用量、每日趋势、
分页请求明细、按天/按模型的本机历史，以及按对话的汇总。服务绑定 `127.0.0.1`，历史保存在本地，保存的
凭据使用 Windows DPAPI 加密。

> 非官方社区项目，与 Command Code 及其运营方没有隶属关系。

## 截图

| 控制台面板（浅色） | 控制台面板（深色） |
|:---:|:---:|
| ![控制台面板浅色](docs/screenshots/dashboard-light.png) | ![控制台面板深色](docs/screenshots/dashboard-dark.png) |

| 本机历史用量 | 按对话用量 |
|:---:|:---:|
| ![本机历史用量](docs/screenshots/history-usage.png) | ![按对话用量](docs/screenshots/conversations.png) |

| 按成本查看模型用量 | 使用记录 |
|:---:|:---:|
| ![按成本查看模型用量](docs/screenshots/models-cost.png) | ![使用记录](docs/screenshots/records.png) |

| 服务与插件卡片 | Command Code 输入框上方的读数条 |
|:---:|:---:|
| ![服务与插件卡片](docs/screenshots/service-panel.png) | ![读数条](docs/screenshots/readout-bar.png) |

所有截图均使用合成数据：控制台与历史截图来自 `--demo` 演示模式和合成转录；读数条截图来自真实的
Command Code 输入框，但账户字段已替换为演示值，不包含真实账户、Key 或用量历史。服务卡片截图来自一个
尚未安装读数条插件的新演示实例，所以显示为「注意」状态。控制台界面目前为简体中文；注入宿主后的读数条
跟随宿主语言（`zh-*` 显示中文，其余语言显示英文，本图为英文宿主）。

## 它读取哪些数据

看板使用与 Command Code CLI 相同的接口：

- `GET /alpha/whoami`
- `GET /alpha/billing/credits`
- `GET /alpha/billing/subscriptions`
- `GET /alpha/usage/summary`

账户级逐请求明细与缓存桶来自 `/internal/*` 接口，只有登录后的浏览器会话才能读取；其余数据仅凭 API
Key 即可获得。按对话用量和本机历史完全由本机转录重算，不需要任何凭据。

## 运行

### 打包版 exe（推荐）

构建一次，之后双击即可：

```powershell
python tools\build_exe.py
.\CommandCodeQuota.exe
```

`CommandCodeQuota.exe` 是 GUI 子系统（无控制台）的 PyInstaller onefile 构建。双击时它先询问
`127.0.0.1:18927` 是否已有后端；没有就用自身的 `--service` 模式启动一个无窗口后端，等待
`/api/state` 应答，然后在同一进程里通过 `pywebview` 承载系统 **WebView2 运行库**打开看板。

onefile 的代价是首次启动需要先把包解压到 `%TEMP%`；后端在窗口关闭后继续运行，所以后续启动只需解压
面板这一份。在开发机上，暖启动约 1.4 秒出现窗口、2.2 秒页面可用；冷启动会多几秒。源码侧启动器实测
约 1.7 / 2.4 秒。

面板窗口只是一个壳：没有 Python 桥（`js_api`），也没有 DevTools 入口，页面除了本机回环服务外触达不了
任何东西。关闭面板**不会**停止后端；要停止请用「服务与插件 → 退出」，要替换实例请用「重启后端」。

如果面板打不开，原因是明确给出的，而不是靠猜：

| 退出码 | 含义 |
|---|---|
| 2 | 缺少 `pywebview`（运行 `pip install -r requirements.txt`），或面板收到了无效端口 |
| 3 | 本机没有 WebView2 运行库 |
| 4 | 指定端口上没有服务应答 |
| 5 | exe 没能拉起后端，或窗口创建失败 |

细节会写入 `%LOCALAPPDATA%\CommandCodeQuota\panel.log`、`watchdog.log` 或
`service.err.log`。

如果 18927 上已经有一个**源码版后端**在运行，exe 会直接复用它，而不是再起一个；此时服务卡片的
后端一行会写「源码版」。想让 exe 托管后端，用卡片里的「退出」停掉旧实例后再双击一次即可。

### 源码运行

```powershell
python -m pip install -r requirements.txt
python entry.py --serve --port 18927
```

然后打开 <http://127.0.0.1:18927>。后端不会与第二个实例共享端口。

常用源码侧命令：

```powershell
python entry.py --panel --port 18927           # 只开面板窗口，连接已在运行的服务
.\open-panel.ps1 -BackendOnly                  # 启动一个无窗口的源码后端
.\open-panel.ps1 -Restart                      # 替换一个残留的源码实例
.\install.ps1                                  # 建 .venv、装依赖并启动一次
```

### 演示模式

不需要账户或 API Key 就能预览界面：

```powershell
python entry.py --serve --demo
```

演示模式使用合成额度数据和数据目录下独立的 `demo.db`，不会访问上游接口。除非把
`COMMANDCODE_QUOTA_TRANSCRIPTS` 指向别处，否则仍会读取本机转录。

### 构建 exe

```powershell
python -m pip install -r requirements-build.txt
python tools\build_exe.py
```

输出是仓库根目录的 `CommandCodeQuota.exe`：PyInstaller onefile 构建，`console=False`（GUI
子系统）。脚本会先跑单元测试与 JavaScript 语法检查，再校验 PE 子系统、运行冻结后的 `--selftest`，
并在隔离端口和临时数据目录上启动打包后端，证明冻结服务能应答并干净退出。它不会碰 18927 上的服务。
构建产物不进入 Git（`build/` 与根目录 exe 已忽略）。

包里同时包含面板与 `--service` 后端；唯一的外部依赖是系统 **WebView2 运行库**。

### 可选的浏览器会话

Command Code 只向登录后的浏览器暴露逐请求用量和缓存桶。捕获路径使用独立的 Chrome 配置目录和 Chrome
自己的 DevTools 端口（9333）；这是项目里仅存的调试端口，它属于 Chrome，不属于 Command Code：

```powershell
python entry.py --chrome
```

第一次运行会在该配置里打开 Command Code 登录页。登录一次后，Command Code Quota 会通过 Chrome
DevTools 捕获登录态、加密保存在本机，并开始刷新账户级明细。不想用浏览器登录时，引导页也接受
Command Code API Key；可选的浏览器入口位于「设置 → 浏览器会话（可选）」。

## 桌面快捷方式

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\make-shortcut.ps1
```

这会在桌面创建 **Command Code Quota** 快捷方式，并注册 `assets/command-code-quota.ico`。快捷方式
直接指向 `CommandCodeQuota.exe`，没有隐藏的 `powershell.exe` 或 `cmd.exe` 外壳，因此启动不会闪
控制台，固定到任务栏后也保留自己的图标和身份。右键快捷方式选择「固定到任务栏」即可（Windows 11
需要先点「显示更多选项」）。

面板属于它自己的进程，并用 `SetCurrentProcessExplicitAppUserModelID`
（`CommandCodeQuota.Panel`）命名任务栏身份。WebView2 配置目录位于
`%LOCALAPPDATA%\CommandCodeQuota\webview-profile`，所以选过的主题在重启后仍然保留。项目不注册任何
登录自启：读数条跟随 Command Code，启动本地服务始终是一个明确动作。

## 凭据

Command Code Quota **优先读取本机 API Key**，只有在需要账户级明细时才回退到可选的浏览器会话。查找
顺序如下：

1. `COMMAND_CODE_API_KEY`
2. `COMMANDCODE_API_KEY`
3. Command Code Quota 自己加密保存的 Key
4. `%USERPROFILE%\.commandcode\auth.json` 或 `%USERPROFILE%\.commandcode\config.json` 中的已知值
5. [CC Switch](https://github.com/farion1231/cc-switch) 保存在
   `%USERPROFILE%\.cc-switch\cc-switch.db` 里的 Command Code provider

第 5 步只读取确实指向 Command Code 的 provider，绝不会误用同一数据库里属于其他厂商的 Key。可在设置
抽屉里点「自动检测」重新扫描。

### API Key 与可选浏览器会话

两种凭据的权重不同：

- **API Key** 驱动额度、credits、套餐和汇总数字。它不会像浏览器会话那样过期，所以看板始终有实时数据。
- **浏览器会话是可选的**。只有账户级逐请求明细、耗时、状态和上游缓存费用需要它。按对话用量和本机历史
  由本机转录重算，不需要任何凭据。

### 保持登录

- 存在 CC Switch 里的 Command Code API Key 会被复用，不会像浏览器会话那样过期；
- 捕获的浏览器会话保存在 `browser-session.bin`，用 Windows DPAPI 加密，启动时无需 Chrome 即可恢复；
- 捕获所有 `commandcode.ai` Cookie，而不是固定的几个名字，所以登录 Cookie 改名不会破坏检测；
- 在独立 Chrome 配置里启用「继续浏览上次打开的网页」，让会话 Cookie 跨 Chrome 重启保留；
- 浏览器路径下遇到 `401`/`403` 会清除被拒绝的会话，并重新打开 Command Code 登录页。

## 数据与存储

运行数据默认位于 `%LOCALAPPDATA%\CommandCodeQuota`。设置 `COMMANDCODE_QUOTA_DATA` 可以使用便携数据
目录。

SQLite 数据库、加密后的 API Key、浏览器会话和日志都在这里。看板保存额度快照、使用记录、缓存桶、本机
用量账本和按对话汇总；API Key 与浏览器会话使用 Windows DPAPI 加密。

### 币种

设置抽屉可以在 `USD`（默认）和 `CNY` 之间切换显示币种。费用始终以 USD 获取和存储，切换币种只改变
显示。CNY 模式下可编辑换算汇率（默认 `1 USD = 7.2 CNY`），因此离线也能工作，不依赖实时汇率接口。

换算只作用于真实费用字段（`cost_total`、`cost_input`、`cost_output`、`cost_cache` 和均价）。
`monthly_remaining`、窗口用量等额度/credits 数字不是美元，永远不会被换算。

### 代理

上游请求遵循 `*_proxy` 环境变量与 Windows 系统代理。每次请求都会重新构建 opener，所以 Clash、mihomo
之类的代理客户端可以在 Command Code Quota 运行期间启停或更换端口，看板无需重启即可跟上。代理配置了
但不可达时会直接连接重试一次；到 DevTools 端口的回环流量始终绕过代理。

这在本机 DNS 把上游域名解析到仅代理可用的假 IP 段（例如 `198.18.0.0/15`）时尤其重要：直连会超时，
而在启动时把「无代理」决定缓存下来的看板会一直卡到重启。

### 上游限制

Command Code 的 usage 接口只暴露最新的有界窗口（目前 1 天 / 100 条），并忽略范围查询参数。因此
Command Code Quota 会把见过的每条记录存进本地 SQLite，7 天 / 30 天 / 全部视图都由本地历史拼出；
更宽的区间会随着应用运行逐渐补齐。

同一接口不返回会话标识，所以上游不提供按会话费用；本机的转录表可以给出这台机器上的按对话汇总。

逐请求明细与缓存桶来自 `/internal/*`，只有登录后的浏览器会话才能读取。缺少该会话时，概览会回退到
API Key 仍能读取的计费周期汇总（`/alpha/usage/summary`），并把对应卡片标为「本计费周期上游汇总」，
避免把周期总数误认为所选区间的数字。

### 缓存指标

缓存 token 来自 `/internal/usage/charts`，它接受显式的 `from`/`to` 窗口（约一天），按模型和时间桶
报告 `cacheReadInputTokens` / `cacheCreationInputTokens`。Command Code Quota 在本地保存这些桶并计算：

- 命中率 = 缓存读取 token / 输入 token
- 未命中 token = 输入 token - 缓存读取 token

聚合 KPI 优先使用上游桶，因为它们覆盖完整的上游窗口；记录表只是较窄的样本（最新约 100 条），看板会
标出差异。桶表为空时，命中率胶囊会退到转录侧
（`cache_read / (input + cache_read)`），先取今天、再退近 7 天，并在悬停提示中写明来源与窗口。

浏览器会话捕获默认使用 Chrome DevTools 端口 `9333`，可以与使用 `9222` 的工具并存。需要时用
`COMMANDCODE_QUOTA_CHROME_CDP_PORT` 覆盖。

## 注入到 Command Code 的读数条

除了独立面板，Command Code Quota 还能把一行紧凑读数挂在 Command Code 输入框上方（见上方截图；
其中数值为演示值）。它不是浮层，而是 composer flex 列里的真实布局节点，永远不会盖住宿主按钮。
它没有图表，配色取自宿主自己的 CSS 变量，只跟随两套主题（浅色/深色），数字等宽对齐，并跟随宿主语言。

胶囊按两个池分组；同名指标出现在不同池是故意的：

- **本对话池**（只算屏幕上这一个会话，切对话会跟着变，且永久留存）：本对话 token 合计、对话费用
  （美元）、请求数、命中率、吞吐（`tok/s`）与上下文占用。本对话 token 取宿主 `sessionStats.tokens`
  与转录侧重算总量的较大者；两者是同一口径的两种记法，都不会往回走。两边都给不出数时显示破折号，
  不会用 0 伪造一个看似成立的总数。
- **账期池**（整个账户本期，切对话不会变）：5 小时 / 本周 / 本月余量与重置或账期倒计时、credits
  燃烧率（`c/m`），以及本场没有数据时使用的账户级回落。

吞吐是窗口均值。载体记录的是 `model_request_start` → `model_request_end` 的请求墙钟（含排队与等待），
服务按 `Σ duration_ms` 归一。一次被拖长的调用会把整个窗口的 `tok/s` 压低，所以它不是峰值生成速度。
面板侧的本地写入方会把这些请求耗时通过 `POST /api/usage/local` 落库；转录里没有任何逐请求时长字段，
因此老对话的速度永远补不回来。

### 安装与更新

Command Code 是 Electron 应用，页面 CSP 会拒绝注入的 `<script>`。读数条因此以**宿主自己加载的 mod**
形式送达。可以在「服务与插件」卡片里安装，也可以用命令行：

```powershell
python entry.py --install-mod      # 写入 ~/.commandcode/mods/ccq-gauge/
python entry.py --mod-status       # 查看安装状态与版本漂移
python entry.py --uninstall-mod    # 只删除我们的目录
```

文件写入 `~/.commandcode/mods/ccq-gauge/`（不在宿主安装目录里，所以应用更新不会抹掉）。如果同名目录
不是本项目创建的（读不到匹配的 `manifest.json`），会拒绝覆盖并原样保留；其它 mod 一律不碰。

「重载」只重写磁盘文件，**不会**热替换当前对话里已经挂载的读数条。宿主每个会话只读一次 mod 文件，
所以安装或重载会在下一个新对话（或宿主重启后）生效。版本不一致时，服务卡片会分别写出「服务在推 vX /
磁盘源码 vY / 已安装 vZ」，对应的修法分别是重启后端、重载插件、新建对话。

### 布局编辑

行尾的齿轮进入编辑模式。编辑态下读数条永不裁剪；每颗胶囊出现虚线框和 `×`，行尾出现三个按钮：

- **添加**：从下拉里放回任意被隐藏的指标；
- **取消**：丢弃本次草稿（进入编辑时快照的 `order`/`hidden`）；
- **保存**：写入 `localStorage` 的 `command-code-quota-layout-v2` 后退出。

按住胶囊左右拖动可以排序。末端的状态点也是板面成员：可以拖动、可以当落点，但它不是指标，所以没有
`×`、不出现在「添加」下拉里，也隐藏不掉。老存档没有 `status` 条目时按「缺的排末尾」接回来，正好是
它本来被画着的位置，升级不会打乱已排好的顺序。保存的布局早于当前指标表时，新指标同样排在末尾，不会
凭空消失。

宽度只影响**呈现**，永远不改变**显示哪些指标**：单行 → 换行（最多三行）→ 依次舍弃额度表里的倒计时与
进度条、只留数字 → 连高预算布局（`tall`）也放弃。只有与输入框重叠或窄到放不下一颗胶囊时，整条才会
`visibility:hidden` 并置 `inert`。

### 预览页

想在不重启宿主的情况下确认位置、配色与降级行为，可以打开内置预览页。它复刻 Command Code 输入框的
DOM 与主题变量，运行的就是同一份 `app/web/widget.js`：

```powershell
python entry.py --serve --port 18927 --demo
# 然后打开 http://127.0.0.1:18927/widget-preview.html
# 加 ?late=1 复现真实挂载顺序（脚本先于 composer 执行）
# 加 ?pace=1 让模拟的输出计数器逐轮前进，观察 tok/s 的形态
```

预览页使用模拟的宿主桥和真实的 `/api/live` 派生指标，只用于看效果，不是挂载通道。

## 按对话的用量

面板底部的「对话用量」表每个对话一行：项目、主要模型、请求数、输入/输出 token、费用、耗时与最近活动
时间。它不来自计费接口，而是由服务直接重算宿主自己写的追加式转录
`~/.commandcode/projects/<项目>/<会话ID>.jsonl`。

- **不需要登录。** 转录就在本机磁盘上；这张表也因此放在账户门控的 `#dashboard` 之外。
- **不会自动清空。** 结果存在独立的 `conversation_usage` 表里，`prune()` 只清理额度快照。
- **重算是幂等的。** 整份文件重算后整体替换，反复扫描不会翻倍。
- **耗时是下界。** 转录里只有记录写完的时刻，相邻记录之间的间隔包含工具执行时间（中位数约 20 秒），
  所以这一列叫「耗时」，不参与 `tok/s` 计算。
- **增量扫描。** 只有大小或修改时间变过的文件会被重读；116 个对话全量重扫约 1 秒，稳态约 10 毫秒。
  每轮最多重读 400 个文件，从未扫过的优先。
- 用 `COMMANDCODE_QUOTA_TRANSCRIPTS` 可以指向别的转录目录。
- 「重新计算」按钮调用 `POST /api/conversations/scan`；服务自己也每 45 秒增量扫描一次。

## 本机历史用量

同一份转录还会**逐条**落进 `usage_ledger`，回答「哪一天、哪个模型花了多少」。「历史用量」区块位于
对话表上方，同样不需要登录。

- **来源：** `~/.commandcode/projects/**/*.jsonl` 的 assistant 记录；接口返回
  `source: "local-transcripts"`。只存数值、模型名与会话 UUID，不存消息正文。
- **与计费分开：** 上方 KPI 和趋势来自计费接口与聚合桶，这个区块只读本地账本；两者不合并，
  数字不一致时先看来源。
- 区间 7 / 30 / 90 天与全部；图是按日、按模型堆叠的 TOKEN，图例可点选隐藏模型。
- **缺席不画成 0。** 没有时间戳的记录只进 `unknown` 总量，不进按天图；空态区分「还没有可读转录」
  「区间内没有记录」「正在补齐历史」。
- **升级后自动补账本。** `transcript_scan.ledger_at` 是独立检查点，旧数据库里的转录会在后续轮次重读
  一次补账本，每轮最多 400 个文件，进度显示在区块右上角。
- 页面每 45 秒静默重取一次，与服务端增量扫描同节拍；「重新计算」会同时刷新对话表和历史区块。

## 日常使用与服务卡片

双击 `CommandCodeQuota.exe`。它会复用正在运行的后端，或启动一个后端，然后打开面板。这条路上没有 cmd
窗口、没有 PowerShell 窗口，也没有第二个 Python 进程。后端在窗口关闭后继续运行，所以下次启动只需
重建面板。

面板顶部常驻「服务与插件」卡片，未连接账户时也显示。它每 15 秒（页面隐藏时 60 秒）读取一次
`/api/backend`，把六件事分开报告，而不是只给一个「离线」：

| 检查 | 看什么 | 失败时怎么办 |
| --- | --- | --- |
| 后端服务 | PID、端口、模式、源码版/打包版、运行时长 | 再双击一次 `CommandCodeQuota.exe` |
| 账户连接 | 是否配置了 API Key / 浏览器会话 | 在设置里点「连接账户」 |
| 额度同步 | 上游快照年龄、刷新间隔与上次错误 | 看具体错误或 `watchdog.log` |
| 版本 | 服务内存里的版本 vs 磁盘源码 | 服务旧了 →「重启后端」 |
| 读数条插件 | `~/.commandcode/mods/ccq-gauge/` 是否安装、载荷是否与源码一致 | 「安装 / 重载插件」 |
| 宿主载体 | `mod.lock` 的 PID、心跳、push/injected 与版本 | 新建对话 / 重启宿主 / 重启后端 |

卡片还有四个动作：

- **安装 / 重载插件**：把 `app/web/widget.js` 与 `mod/index.ts` 重新写进
  `~/.commandcode/mods/ccq-gauge/`。同名目录若不是本插件创建的，拒绝覆盖并原样保留。重载只重写磁盘
  文件，当前对话里已挂载的读数条要等下一个新对话或宿主重启才会更新。
- **卸载插件**：只删除我们的目录。已经挂在宿主里的读数条要等宿主重启或新建对话才消失；
  `uninstall.ps1` 保留同一条清除路径。
- **重启后端**：只在 Windows、真实数据、监听 `127.0.0.1:18927` 的实例上可用。它调用重启助手，等旧
  PID 退出后启动新的无窗口实例；页面最多等 45 秒并自动重新加载。演示实例或非标准端口会显示原因。
- **退出**：停止后端。关闭面板窗口不会。

后端不占终端窗口；stdout/stderr 落在数据目录的 `service.*.log`，诊断写入 `watchdog.log`。面板不带
调试端口，也没有 Python 桥。宿主更新后要回读接口结构，可以自己带 `--remote-debugging-port` 启动一次
宿主，再运行 `tools\probe_host_bridge.py`；读数条自己的挂载路径不需要这个端口。

`python entry.py --status` 只回答还剩的问题：有几个宿主进程、谁在服务端口、载体多久没有心跳。

## 测试

```powershell
python -m unittest discover -s tests -v
```

测试覆盖 API 归一化、存储、凭据、代理、面板、启动器、服务健康、转录/历史、读数条组件和 mod 载体。
exe 构建脚本会在打包前运行整套测试。

## 项目结构

| 路径 | 用途 |
| --- | --- |
| `entry.py` | 源码入口：serve、panel、Chrome 捕获、状态、mod 安装/卸载 |
| `exe_entry.py` | PyInstaller 入口；打包模式位于 `app/exelaunch.py` |
| `app/` | 后端、SQLite 存储、面板壳、启动器、mod 安装器、转录、健康检查、watchdog |
| `app/web/` | 看板（`index.html`、`app.js`、`styles.css`）与读数条（`widget.js`） |
| `mod/index.ts` | 挂载读数条的宿主侧 mod 载荷 |
| `tools/` | 构建、快捷方式、宿主探针、诊断与组件测试 |
| `tests/` | `unittest` 测试套件 |
| `docs/` | 设计记录、排查记录与截图 |
| `assets/` | 应用图标 |

## 文档

从 [docs/README.md](docs/README.md) 开始。主要设计记录是 [docs/DESIGN.md](docs/DESIGN.md)；
注入通路的来龙去脉在 [docs/MODS-INJECTION.md](docs/MODS-INJECTION.md)。

## 致谢

Command Code Quota 派生自 **langjinusi985360** 的
**[GOAT Gauge](https://github.com/langjinusi985360/goat-gauge)**。上游项目奠定了本地优先看板、
额度模型与本地存储的基础，本仓库在此基础上继续扩展。感谢上游作者与所有贡献者。

项目还与 [CC Switch](https://github.com/farion1231/cc-switch) 互操作，用于发现本机凭据。

## 许可证

MIT，见 [LICENSE](LICENSE)。上游版权声明予以保留。

Command Code 与 GOAT 是其各自所有者的名称或商标。本项目是独立、非官方的工具，与 Command Code
没有隶属或背书关系。
