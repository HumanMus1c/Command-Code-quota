<div align="center">

# Command Code Quota

**Command Code GOAT 的本地优先用量看板**

额度、credits、费用与历史都留在本机，输入框上方的读数条以 Command Code MOD 方式交付。

[English](README.md) | **简体中文**

[![License: MIT](https://img.shields.io/badge/License-MIT-8B5CF6?style=flat&logo=opensourceinitiative&logoColor=white)](LICENSE)
[![GUI: Windows](https://img.shields.io/badge/GUI-Windows-0078D4?style=flat&logo=windows&logoColor=white)](#-快速开始)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![Local-only](https://img.shields.io/badge/Local--only-127.0.0.1-10B981?style=flat)](#-安全与隐私)
[![Based on upstream](https://img.shields.io/badge/upstream-langjinusi985360%2Fgoat--gauge-F59E0B?style=flat&logo=github&logoColor=white)](https://github.com/langjinusi985360/goat-gauge)

</div>

## 🧩 Command Code 输入框读数条（MOD）

<p align="center">
  <a href="docs/screenshots/readout-bar.png"><img src="docs/screenshots/readout-bar.png" alt="Command Code 输入框上方的读数条" width="100%"></a>
</p>

<p align="center">
  <sub>真实 Command Code 输入框（深色主题），账户字段为演示值；<code>Ctx</code> 的破折号表示新对话还没有本会话统计。</sub>
</p>

Command Code 提供了一套**官方但尚不成熟的 mod（插件）扩展面**。本项目直接使用它：`ccq-gauge` 安装在 `~/.commandcode/mods/ccq-gauge/`，由宿主的 engine 加载，并通过 `cmd.ui.widget`、`cmd.ui.pane` 与 `cmd.ui.setStatus` 画成**原生界面**。没有任何内容被注入页面。

- **不改宿主、不加调试端口。** 不碰 Command Code 安装目录，也不需要 `--remote-debugging-port`。
- **在面板里安装 / 重载。** 「服务与插件」卡片负责写入 `index.ts`、`package.json` 与 `manifest.json`，也可以运行 `python entry.py --install-mod`；宿主每个会话只读一次 mod，已经打开的对话不会热替换。请完全退出并重启 Command Code。安装后新开的对话也会读到新文件；安装前就打开的对话要等这次重启才换代码。宿主要在对话的 engine 会话启动（一次 turn）时才加载 mod；仅打开一条历史对话不会加载，所以那种场景要等下一条消息才出现读数条——下面的常驻 HUD 正是补这一段空白。
- **围绕实验性接口设计。** 宿主的 mod 扩展面还不稳定，接口变化时版本会漂移；服务卡片会写出「服务在推 vX / 磁盘源码 vY / 已安装 vZ」并给出修法。即使不装 mod，面板与本机历史也能正常工作。

<p align="center">
  <a href="docs/screenshots/dashboard-light.png"><img src="docs/screenshots/dashboard-hero.png" alt="Command Code Quota 控制台（浅色）" width="100%"></a>
</p>

<p align="center">
  <sub>控制台（浅色）：额度环、KPI、模型用量、每日趋势与使用记录。点击图片查看原图；截图使用 <code>--demo</code> 合成数据。</sub>
</p>

> 本项目是 [langjinusi985360/goat-gauge](https://github.com/langjinusi985360/goat-gauge) 的衍生项目。
>
> 上游提供了本地优先看板、额度模型、SQLite 存储和基础界面；本仓库在其之上新增了 **WebView2 桌面面板**、**单文件 GUI exe**、**Command Code 输入框读数条 mod**、**常驻置顶读数条 HUD**、**本机转录历史与按对话用量**，以及**服务与插件卡片**。
>
> 本项目是非官方社区工具，与 Command Code 及其运营方没有隶属或背书关系。

---

## 🎯 项目定位

| 能力 | 上游 GOAT Gauge | Command Code Quota |
|---|---|---|
| 本地优先额度 / 费用看板 | ✅ | ✅ 沿用并扩展 |
| 5 小时 / 周 / 月额度与重置倒计时 | ✅ | ✅ |
| SQLite 历史与计费接口读取 | ✅ | ✅ |
| 独立 WebView2 桌面面板 | — | ✅ |
| 单文件 GUI exe | — | ✅ |
| Command Code 输入框读数条（mod） | — | ✅ 不需要宿主调试端口 |
| 常驻置顶读数条（伴生 HUD） | — | ✅ 第一条消息前也能看 |
| 本机转录历史 / 按对话用量 | — | ✅ 不需要登录 |
| 服务、插件与原生界面状态卡片 | — | ✅ |
| CC Switch 凭据发现 | — | ✅ |

控制台不新增对服务端的私有接口：

- **只读** Command Code CLI 使用的账户与计费接口；逐请求明细来自可选的浏览器会话。
- **本机历史**直接重算宿主自己写的会话转录，不修改接口协议，也不向服务端上传数据。

读取的接口：

- `GET /alpha/whoami`
- `GET /alpha/billing/credits`
- `GET /alpha/billing/subscriptions`
- `GET /alpha/usage/summary`
- `/internal/*` 仅在可选浏览器会话存在时用于逐请求明细与缓存桶

---

## ✨ 功能

### 🖥️ 单文件桌面控制台

- 产物为仓库根目录的 `CommandCodeQuota.exe`，PyInstaller **onefile + GUI 子系统**，双击不弹控制台窗口。
- 基于 **pywebview + 系统 WebView2**；没有前端构建步骤，也没有 Node 运行时依赖。
- 后端以 `--service` 模式无窗口运行，窗口关闭后继续存活，下次双击只解压面板这一份。
- 同一时间只保留一个面板：命名互斥锁会把已有窗口带到前台；任务栏和标题栏使用自己的图标与 `CommandCodeQuota.Panel` 身份。
- 暖启动实测约 1.4 秒出窗口、2.2 秒页面可用；冷启动多一次 onefile 解包。
- 面板没有 Python 桥（`js_api`）和 DevTools 入口，页面只能访问 `127.0.0.1:18927`。
- 控制台默认跟随 Windows 应用主题。保存的 `跟随系统 / 浅色 / 深色` 会在 **`create_window` 之前**解析完成，WebView2 的预绘制底色与页面首帧从第一帧起就是同一套主题。

### 📊 额度、费用与缓存一目了然

- 顶部三张额度卡：5 小时 / 本周 / 本月，显示剩余百分比、已用 / 上限、重置或账期倒计时。
- 六项 KPI：总费用、总请求、总 TOKEN、缓存命中率、缓存读写、月余额。
- 模型用量环图支持 **TOKEN / 成本 / 请求** 三种口径；每日趋势支持费用 / 请求 / TOKEN。
- 使用记录表分页展示时间、模型、输入 / 输出、缓存费用、费用与耗时；数据来自最近的上游样本。
- 缓存口径：命中率 = 缓存读取 token / 输入 token；未命中 = 输入 - 缓存读取；桶表为空时退到本机转录重算，并在悬停提示里写明来源与窗口。

### 🧩 输入框上方的读数条

- 输入框上方三行，由宿主自己绘制：5 小时 / 本周 / 本月进度条与重置时间、吞吐、缓存命中率、上下文占用，以及本对话的费用、token 与请求数。
- 最后一行以插件自己的服务状态收尾（`svc ok / wait / down`），后端停了会和数字出现在同一处。
- **原生界面，不是浮层。** 行由宿主排在输入框上方；mod 只提供文本，不移动也不遮挡输入框按钮。
- **`/ccq` 打开详情面板**：完整额度表、本对话数字、速率与服务新鲜度。
- 行内使用 ASCII 标签，按可用宽度裁剪；桌面端稳定按 80 列排版。缺失值显示 `—`，绝不写 `0`。
- 每个 engine 进程只有一个轮询器，为该进程里的所有对话供数；多开对话不会成倍增加环回请求。

### 📌 常驻置顶读数条（伴生 HUD）

- 宿主在对话的 engine 会话启动（一次 turn）时才加载 mod；仅打开一条历史对话不会加载。伴生窗口让读数在第一条消息之前就可见。
- 固定 470×138 的置顶工具窗口：5 小时 / 周 / 月进度条与重置时间、`tok/s`、缓存命中率、上下文占用、本对话费用与服务状态。不占任务栏；拖动后位置记在 `hud-position.json`。
- 每 2.5 秒只读服务的 `/api/payload` 与 `/api/theme`，不复制额度计算，也不碰 Command Code。缺失值显示 `—`，绝不写 `0`。
- `ctx` 与 `本对话` 来自原生 mod 的焦点心跳（`POST /api/focus`）：只有 mod 能看到宿主聚焦的对话。请保持 mod 安装；五分钟没有心跳后服务停止返回焦点，HUD 回到 `—`。
- 面板或 exe 启动且服务可达时自动拉起；`python entry.py --hud --port 18927` 单独打开；`COMMANDCODE_QUOTA_HUD=0` 关闭自动启动。

### 🗂️ 本机历史与按对话用量

- 直接读取 `~/.commandcode/projects/**/*.jsonl`，重算每个对话的请求数、输入 / 输出 token、费用与耗时。
- **不需要登录**：转录就在本机磁盘上，断网或没有浏览器会话也能看历史。
- 独立 `conversation_usage` 表与 `usage_ledger` 账本；`prune()` 只清理额度快照，历史不会自动清空。
- 历史用量支持 7 / 30 / 90 天与全部；按日、按模型堆叠 TOKEN，可点图例隐藏模型。
- 增量扫描：只重读大小或修改时间变化的文件；每 45 秒一轮，每轮最多 400 个文件。
- 耗时是下界：转录记录之间的间隔包含工具执行时间，因此不参与 `tok/s` 计算。

### ⚙️ 自带服务诊断

- 面板顶部常驻「服务与插件」，未连接账户时也显示。
- 六项检查分开报告：后端服务、账户连接、额度同步、版本、原生插件、以及它注册的界面。
- 四个动作：**安装 / 重载插件**、**卸载插件**、**重启后端**、**退出**。
- 版本不一致时会分别写出「服务在推 vX / 磁盘源码 vY / 已安装 vZ」，对应修法分别是重启后端、重载插件、重启 Command Code。

### 🔭 OpenCode 监控

- 第二张本机卡片直接读 OpenCode 自己的 CLI：进程/端口发现、`~/.config/opencode/service.json` 的 Basic 鉴权、`/api/info` 与整本账本。
- 累计指标：会话、轮次、步数、费用、活跃日/连续天数、输入/输出/思考 token、缓存读/写、缓存命中率、工具成功/失败，以及最近 14 天的步数活动。
- 实时监控订阅 OpenCode 的 `/api/event`：当前（或最近）一轮的 `tok/s`、首字时间、步数、本轮生成 token、请求耗时、本轮费用，并列出最近会话。
- 只读：不写配置、不改宿主、不上传凭据或转录。`opencode-cli` 没启动时卡片会明确写出，并保持轻量轮询。
- 指标口径与 opencode-readout 读数条一致：`tok/s` 的分母是每步请求跨度，不是墙钟；缓存命中率的分母是五类 token 之和。

### 🔐 凭据与隐私

- 优先使用本机 API Key；只有需要账户级逐请求明细时才回退到可选的浏览器会话。
- 依次检查环境变量、本机加密凭据、`~/.commandcode` 配置、CC Switch 数据库。
- API Key 与浏览器会话都使用 Windows DPAPI 加密；前端接口只返回脱敏内容。
- 不注册登录自启；读数条跟随 Command Code 的启停。

### 🛡️ 稳定性与数据规则

- **缺席不画成 0**：没有数据时显示破折号，不用 0 伪造一个看似成立的读数。
- 本机服务只监听 `127.0.0.1`，第二个实例不能抢同一个端口。
- 代理每次请求重建；代理不可达时直连重试一次，回环流量始终绕过代理。
- 上游只给最近 100 条样本，30 天 / 全部视图由本地历史拼出；上游聚合与本地样本分开标注，不相加。
- 上游不返回会话标识，因此不猜按会话费用；按对话数字只来自本机转录。

---

## 📦 上游已有能力（本项目继续提供）

| | 能力 |
|:---:|---|
| ✅ | **本地优先看板** —— 额度、credits、费用与历史保存在本机，不依赖云端服务 |
| ✅ | **额度窗口** —— 5 小时 / 周 / 月额度、重置倒计时与月余额 |
| ✅ | **计费接口读取** —— 使用 Command Code CLI 的账户与用量接口 |
| ✅ | **本地历史** —— SQLite 保存快照、使用记录与缓存桶 |
| ✅ | **基础界面** —— 额度环、KPI、模型环图、每日趋势与使用记录 |
| ✅ | **MIT 许可** —— 可自由 fork、修改与分发 |

本仓库保留上游的数据模型与许可，新增部分见上节。上游代码仍可继续合并。

---

## 🚀 快速开始

### 前置条件

- **Command Code 桌面端**：要使用读数条或本机转录时需要；只看演示数据可以不需要。
- **Windows 10 / 11**：桌面面板与打包服务面向 Windows。
- **WebView2 Runtime**：Windows 11 通常自带；Windows 10 若缺失，请安装 Microsoft Edge WebView2 Evergreen Runtime。
- **Python 3.10+**：仅源码运行或构建 exe 时需要；只双击打包版时不需要。
- 可选：**Chrome**，仅用于捕获浏览器会话；可选：**CC Switch**，用于发现本机 Command Code 凭据。

### 方式 A：运行打包版（推荐）

构建一次，然后双击：

```powershell
python tools\build_exe.py
.\CommandCodeQuota.exe
```

双击后：

1. 先通过 `GET /api/state` 询问 `127.0.0.1:18927` 是否已有后端。
2. 没有就用同一个 exe 的 `--service` 模式启动无窗口后端，等待端口应答。
3. 在同一个进程里用 pywebview 打开面板，加载 `http://127.0.0.1:18927/`。

如果 18927 上已有源码版后端，exe 会直接复用，服务卡片的后端一行会写「源码版」。关闭面板窗口**不会**停止后端；停止请用卡片里的「退出」。

窗口起不来时，原因是说出来的：

| 退出码 | 含义 |
|---|---|
| 2 | 缺少 `pywebview`，或面板收到了无效端口 |
| 3 | 本机没有 WebView2 运行库 |
| 4 | 指定端口上没有服务应答 |
| 5 | exe 没能拉起后端，或窗口创建失败 |

细节写入 `%LOCALAPPDATA%\CommandCodeQuota\panel.log`、`watchdog.log` 或 `service.err.log`。

### 方式 B：从源码运行

```powershell
git clone https://github.com/HumanMus1c/Command-Code-quota.git
cd Command-Code-quota
python -m pip install -r requirements.txt
python entry.py --serve --port 18927
```

然后打开 <http://127.0.0.1:18927>。常用源码侧命令：

```powershell
python entry.py --panel --port 18927           # 只开面板窗口，连接已运行的服务
python entry.py --hud --port 18927             # 只开常驻置顶读数条
.\open-panel.ps1 -BackendOnly                  # 启动无窗口源码后端
.\open-panel.ps1 -Restart                      # 替换残留的源码实例
.\install.ps1                                  # 建 .venv、装依赖并启动一次
```

### 构建 exe

```powershell
python -m pip install -r requirements-build.txt
python tools\build_exe.py
```

构建脚本会先跑单元测试与 JavaScript 语法检查，再校验 PE 子系统、运行冻结后的 `--selftest`，并在隔离端口和临时数据目录上启动打包后端。构建产物不进入 Git。

### 首次使用

1. 双击 `CommandCodeQuota.exe`（或按方式 B 启动）。
2. 等「服务与插件」卡片显示后端与额度同步状态。
3. 点「连接账户」，让本机自动检测凭据，或手动填写 Command Code API Key。
4. 如果需要账户级逐请求明细，在「设置 → 浏览器会话（可选）」里开启，或运行 `python entry.py --chrome`。
5. 在卡片里点「安装 / 重载插件」，然后完全退出并重启 Command Code。新对话在打开或发出第一条消息时显示三行读数条；历史对话要等下一条消息。此前的空白由常驻 HUD 覆盖。
6. 关闭面板不会影响后端；要停止服务，用卡片里的「退出」。

### 可选：桌面快捷方式

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\make-shortcut.ps1
```

这会在桌面创建 **Command Code Quota** 快捷方式并注册 `assets/command-code-quota.ico`。快捷方式直接指向 `CommandCodeQuota.exe`，没有隐藏的 PowerShell / cmd 外壳；固定到任务栏后保留自己的图标与 `CommandCodeQuota.Panel` 身份。选过的主题（`跟随系统 / 浅色 / 深色`）保存在 `quota.db` 的设置里，并在创建面板窗口前解析完成，因此窗口首帧不会先闪错底色。项目不会注册登录自启。

### 演示模式

不需要账户或 API Key 就能预览界面：

```powershell
python entry.py --serve --demo
```

演示模式使用合成额度数据和数据目录下独立的 `demo.db`，不会访问上游接口。

### 可选：浏览器会话

Command Code 只向登录后的浏览器暴露逐请求明细和缓存桶。捕获路径使用独立的 Chrome 配置目录和 Chrome 自己的 DevTools 端口（默认 9333）：

```powershell
python entry.py --chrome
```

第一次运行会打开 Command Code 登录页；登录一次后会加密保存会话。这个会话是**可选**的：额度、本机历史和对话用量都不依赖它。

---

## 🖥️ 控制台页面说明

| 区域 | 内容 |
|---|---|
| **服务与插件** | PID、端口、模式、源码版 / 打包版、运行时长、六项健康检查、插件安装 / 重载 / 卸载、重启与退出 |
| **OpenCode 监控** | CLI 版本/端口/PID、事件流状态、账本年龄、累计 KPI、当前轮次速度、近 14 天活动与最近会话 |
| **配额总览** | 5 小时 / 本周 / 本月：剩余百分比、已用 / 上限、重置或账期倒计时 |
| **用量概览** | 总费用、总请求、总 TOKEN、缓存命中率、缓存读写、月余额 |
| **模型用量** | TOKEN / 成本 / 请求三种口径的环图与按模型明细 |
| **每日趋势** | 费用 / 请求 / TOKEN 曲线 |
| **使用记录** | 上游最近样本：时间、模型、输入 / 输出、缓存费用、费用、耗时；支持模型筛选和分页 |
| **历史用量** | 本机账本：按天、按模型堆叠 TOKEN；7 / 30 / 90 天与全部 |
| **对话用量** | 项目、主要模型、请求数、输入 / 输出、费用、耗时、最近活动 |

### 服务与插件卡片

卡片每 15 秒（页面隐藏时 60 秒）读取一次 `/api/backend`，把六件事分开报告：

| 检查 | 看什么 | 失败时怎么办 |
|---|---|---|
| 后端服务 | PID、端口、模式、源码版 / 打包版、运行时长 | 再双击一次 `CommandCodeQuota.exe` |
| 账户连接 | 是否配置了 API Key / 浏览器会话 | 点「连接账户」 |
| 额度同步 | 上游快照年龄、刷新间隔与上次错误 | 看具体错误或 `watchdog.log` |
| 版本 | 服务内存里的版本 vs 磁盘源码 | 服务旧了 →「重启后端」 |
| 原生插件 | `~/.commandcode/mods/ccq-gauge/` 是否安装、入口与 package.json 是否与源码一致 | 「安装 / 重载插件」 |
| 原生界面 | `mod.lock` 的 PID、心跳、界面注册与版本 | 重启 Command Code / 重启后端 |

卡片动作：

- **安装 / 重载插件**：把 `index.ts`、`package.json` 与 `manifest.json` 写进 `~/.commandcode/mods/ccq-gauge/`，并删掉注入腿留下的旧 `payload.js`。同名目录若不是本插件创建的，会拒绝覆盖并原样保留；其它 mod 一律不碰。
- **卸载插件**：只删除我们的目录；已挂在宿主里的读数条要等宿主重启或新建对话才消失。
- **重启后端**：只在 Windows、真实数据、监听 `127.0.0.1:18927` 的实例上可用；页面最多等 45 秒并自动重载。
- **退出**：停止后端；关闭面板窗口不会。

### 更多截图

| 深色控制台 | 本机历史用量 |
|:---:|:---:|
| ![深色控制台](docs/screenshots/dashboard-dark.png) | ![本机历史用量](docs/screenshots/history-usage.png) |

| 按对话用量 | 按成本查看模型用量 |
|:---:|:---:|
| ![按对话用量](docs/screenshots/conversations.png) | ![按成本查看模型用量](docs/screenshots/models-cost.png) |

| 使用记录 | 服务与插件卡片 |
|:---:|:---:|
| ![使用记录](docs/screenshots/records.png) | ![服务与插件卡片](docs/screenshots/service-panel.png) |

> 截图全部使用合成数据：控制台与历史来自 `--demo` 和合成转录；读数条来自真实 Command Code 输入框，但账户字段已替换为演示值。服务卡片来自未安装读数条插件的新演示实例，所以显示「注意」状态。

---

## 🧩 读数条细节：指标池与操作

MOD 交付方式与截图见页面顶部；本节展开两个指标池、安装细节、原生行与预览页。

### 两个池

| 池 | 指标 | 说明 |
|---|---|---|
| **本对话** | 本对话 token、对话费用、请求数、命中率、吞吐、上下文占用 | 只算屏幕上的会话；切对话会跟着变，永久留存 |
| **账期** | 5 小时 / 本周 / 本月、credits 燃烧率（`c/m`） | 整个账户本期；切对话不会变，悬停会写明「账户本期合计」 |

- 本对话 token 取宿主 `sessionStats.tokens` 与转录侧重算总量的较大者；两者都不会往回走，两边都没有时显示破折号。
- 吞吐是窗口均值：原生插件记录 `model_request_start` → `model_request_end` 的请求墙钟（含排队与等待），服务按 `Σ duration_ms` 归一。它不是峰值速度。
- 转录里没有逐请求时长字段，因此老对话的速度无法补回；本地写入方会为之后的请求记时。

### 安装与更新

```powershell
python entry.py --install-mod      # 写入 ~/.commandcode/mods/ccq-gauge/
python entry.py --mod-status       # 查看安装状态与版本漂移
python entry.py --uninstall-mod    # 只删除我们的目录
```

文件写入 `~/.commandcode/mods/ccq-gauge/`，不在宿主安装目录里，应用更新不会抹掉。「重载」只重写磁盘文件，**不会**热替换已经加载旧版 mod 的对话；请完全退出并重启 Command Code。重载后新开的对话会读到新文件，已经打开的对话要等这次重启才换代码。宿主要在对话的 engine 会话启动时才加载 mod，而不是在恢复的历史对话刚显示时加载，所以旧对话要等下一条消息才出现三行；常驻 HUD 负责在这条消息之前显示同样的数字。

### 原生行与详情面板

组件固定三行：第一行是 5 小时 / 本周 / 本月进度条与重置倒计时；第二行是 `tok/s`、缓存命中率与上下文占用；第三行是本对话费用、token、请求数与服务状态。`/ccq` 打开的详情面板会用带标签的形式重复这些数字，并补上额度表、燃烧率与数据新鲜度。

mod 通过宿主自己的元素树绘制，因此没有可检查的页面 DOM，也没有原生界面上的齿轮或拖拽排序。下面这套布局编辑器只属于**浏览器预览**。

### 预览页布局编辑

在预览页里，行尾的齿轮进入编辑模式。编辑态下读数条永不裁剪；每颗胶囊出现虚线框和 `×`，行尾出现三个按钮：

- **添加**：从下拉里放回被隐藏的指标；
- **取消**：丢弃本次草稿；
- **保存**：写入 `localStorage` 的 `command-code-quota-layout-v2` 后退出。

按住胶囊左右拖动可以排序；末端状态点也可以拖动，但不能隐藏。老存档没有 `status` 条目时按「缺的排末尾」接回来，升级不会打乱已排好的顺序。宽度只影响呈现，不改变显示哪些指标：单行 → 换行 → 舍弃倒计时与进度条 → 放弃高预算布局；只有与输入框重叠或窄到放不下一颗胶囊时才整体隐藏。

### 预览页

```powershell
python entry.py --serve --port 18927 --demo
# 然后打开 http://127.0.0.1:18927/widget-preview.html
# ?late=1 复现真实挂载顺序；?pace=1 让模拟输出计数器前进，观察 tok/s
```

预览页复刻 Command Code 输入框的 DOM 与主题变量，运行 `app/web/widget.js`；它只用于旧版行的效果预览，宿主实际绘制的是 `mod/index.ts`，预览页从不会被安装给宿主。

---

## 🔐 安全与隐私

- 只读取**你自己本机**的 Command Code 登录态与转录；仓库不含、不内嵌、不传输任何密钥。
- API Key 与浏览器会话都使用 Windows DPAPI 加密；前端接口只返回脱敏内容，Key 不回传浏览器。
- 面板没有 Python 桥（`js_api`），也没有调试端口；第二个实例不能抢同一个端口。
- 本机服务只绑定 `127.0.0.1:18927`；上游请求只发往 Command Code 的官方接口。
- 本机历史只存数值、模型名与会话 UUID，不存消息正文；转录里的绝对路径不会进入结果。
- 浏览器会话捕获使用独立 Chrome 配置目录，端口 9333 只属于 Chrome。
- 不注册登录自启；读数条跟随 Command Code 的启停。

### 凭据查找顺序

1. `COMMAND_CODE_API_KEY`
2. `COMMANDCODE_API_KEY`
3. Command Code Quota 自己加密保存的 Key
4. `%USERPROFILE%\.commandcode\auth.json` 或 `config.json`
5. [CC Switch](https://github.com/farion1231/cc-switch) 的 `cc-switch.db`（只读取指向 Command Code 的 provider）

设置抽屉里的「自动检测」可以重新扫描。浏览器会话是可选的，只有账户级逐请求明细需要它。

### 保持登录

- CC Switch 里的 Command Code API Key 会被复用，不会像浏览器会话那样过期。
- 浏览器会话保存在 `browser-session.bin`，用 DPAPI 加密，启动时无需 Chrome 即可恢复。
- 捕获所有 `commandcode.ai` Cookie，登录 Cookie 改名不会破坏检测。
- 在独立 Chrome 配置里启用「继续浏览上次打开的网页」，会话 Cookie 可跨 Chrome 重启保留。
- 遇到 `401` / `403` 会清除被拒绝的会话，并重新打开登录页。

---

## 🔧 配置与数据

### 数据目录

默认 `%LOCALAPPDATA%\CommandCodeQuota`；设置 `COMMANDCODE_QUOTA_DATA` 可以使用便携目录。

```text
%LOCALAPPDATA%\CommandCodeQuota\
├── quota.db                 额度快照、使用记录、缓存桶、历史账本与对话用量
├── credential.bin           加密保存的 API Key（可选）
├── browser-session.bin      加密保存的浏览器会话（可选）
├── mod.lock / mod.log       原生插件心跳与日志
├── watchdog.log             服务启动、刷新与重启记录
├── service.out.log          后端 stdout
├── service.err.log          后端 stderr
├── panel.log                面板窗口日志
├── restart.log              重启助手日志
├── webview-profile\         面板的 WebView2 配置（列选择、页面状态）
└── chrome-profile\          浏览器会话捕获配置（可选）
```

### 环境变量

<details>
<summary><b>数据、凭据与读数条</b></summary>

| 变量 | 作用 |
|---|---|
| `COMMANDCODE_QUOTA_DATA` | 覆盖数据目录 |
| `COMMAND_CODE_API_KEY` / `COMMANDCODE_API_KEY` | 直接提供 API Key |
| `COMMANDCODE_QUOTA_TRANSCRIPTS` | 指向别的会话转录目录（测试 / 排查用） |
| `COMMANDCODE_QUOTA_CHROME_CDP_PORT` | 覆盖 Chrome DevTools 端口（默认 9333） |
| `COMMANDCODE_QUOTA_CHROME_PROFILE` / `COMMANDCODE_QUOTA_CHROME_EXE` | 指定浏览器捕获使用的配置 / Chrome 可执行文件 |
| `COMMANDCODE_QUOTA_PANEL_PROFILE` | 覆盖面板 WebView2 配置目录 |
| `COMMANDCODE_QUOTA_PANEL_DEBUG` | 设为 `1` 时启用面板 DOM 探针（只读） |
| `COMMANDCODE_QUOTA_PANEL_QUIET` | 面板启动时减少提示 |
| `*_proxy` | 标准代理环境变量；回环流量始终绕过代理 |

</details>

### 币种

设置抽屉可在 `USD`（默认）和 `CNY` 之间切换。费用始终以 USD 获取和存储，切换只改变显示；CNY 模式使用可编辑汇率（默认 `1 USD = 7.2 CNY`），离线可用。额度与 credits 不是美元，永不换算。

### 代理

上游请求遵循 `*_proxy` 与 Windows 系统代理。每次请求都会重建 opener，Clash / mihomo 启停或换端口不需要重启看板；代理不可达时直连重试一次，回环流量始终绕过代理。

### 上游限制

Command Code 的 usage 接口只暴露最新有界窗口（目前 1 天 / 100 条），并忽略范围参数。Command Code Quota 把见过的记录存进本地 SQLite，7 天 / 30 天 / 全部视图由本地历史拼出；更宽区间会随应用运行补齐。

上游不返回会话标识，所以不提供上游按会话费用；本机转录表可以给出这台机器上的按对话汇总。

### 缓存指标

缓存 token 来自 `/internal/usage/charts`（约一天窗口），按模型和时间桶报告 `cacheReadInputTokens` / `cacheCreationInputTokens`。看板计算：

- 命中率 = 缓存读取 token / 输入 token
- 未命中 = 输入 token - 缓存读取 token

聚合 KPI 优先使用上游桶；记录表只是最近约 100 条的样本。桶表为空时退到转录侧 `cache_read / (input + cache_read)`，先今天、再近 7 天，并在悬停提示里写明来源与窗口。

---

## 🗂️ 项目结构

```text
Command-Code-quota/
├── entry.py                       # 源码入口：serve / panel / chrome / mod 命令
├── exe_entry.py                   # PyInstaller 入口，模式在 app/exelaunch.py
├── app/
│   ├── server.py                  # 本地 HTTP 服务与轮询
│   ├── store.py                   # SQLite 存储
│   ├── commandcode_api.py         # 上游接口
│   ├── credentials.py             # 凭据查找与 DPAPI
│   ├── chrome_mode.py             # 浏览器会话捕获
│   ├── panel.py                   # WebView2 面板壳
│   ├── hud.py                     # 常驻置顶读数条窗口
│   ├── launcher.py / exelaunch.py # 打包版启动与重启助手
│   ├── mod_install.py             # 原生 mod 安装
│   ├── transcripts.py             # 转录重算
│   ├── service_health.py          # 服务卡片六项检查
│   ├── watchdog.py                # 诊断、PID 与插件状态
│   ├── opencode.py                # 只读的 OpenCode 发现、账本与 SSE 归约
│   ├── system_theme.py            # Windows 应用主题解析
│   └── web/                       # 看板与浏览器预览前端
├── mod/                           # 原生 mod：index.ts + package.json
├── tools/                         # 构建、快捷方式、探针与诊断
├── tests/                         # unittest 测试套件
├── docs/                          # 设计记录、排查记录与截图
├── assets/                        # 应用图标
├── install.ps1 / uninstall.ps1    # 源码安装与卸载
├── open-panel.ps1                 # 源码侧启动器
└── packaging/                     # PyInstaller spec
```

---

## 🧪 开发与测试

运行全部单元测试：

```powershell
python -m unittest discover -s tests -v
```

用桩宿主校验原生 mod 界面（三行 80 列、每进程一个轮询器、锁接管、headless 不 fetch）：

```powershell
node tools\check_mod_native.mjs
```

构建并校验 exe：

```powershell
python tools\build_exe.py
```

更多文档：

- [设计与决策记录](docs/DESIGN.md)
- [原生 mod 交付](docs/MODS-INJECTION.md)
- [MCP sidecar 评估](docs/MCP-SIDECAR.md)
- [切换项目卡顿排查](docs/CHAT-SWITCH-FREEZE.zh.md)
- [文档索引](docs/README.md)

---

## 🩺 常见问题

| 现象 | 处理 |
|---|---|
| 双击 exe 没有窗口 | 确认 WebView2 Runtime 已安装；看 `panel.log` 的退出码（2 / 3 / 4 / 5） |
| 服务卡片后端写「源码版」 | exe 复用了源码后端；先用卡片「退出」，再双击 exe |
| 额度 / 费用不刷新 | 检查 API Key、网络与代理；看 `watchdog.log` 的上游错误 |
| 逐请求明细为空 | 逐请求明细依赖可选的浏览器会话；额度、本机历史与对话用量不需要 |
| 使用记录只有约 100 条 | 上游只给最近样本；切换到 7 天 / 30 天看本地汇总 |
| 读数条没有出现 | 在卡片里安装 / 重载插件，然后完全退出并重启 Command Code。常驻 HUD 仍应显示数字；如果它也关了，运行 `python entry.py --hud --port 18927` |
| Command Code 更新后读数条消失或版本漂移 | 官方 mod 扩展面尚未稳定；重载插件后完全退出并重启 Command Code |
| 读数条显示破折号 | 服务未运行或本场没有数据；不会用 0 伪造读数 |
| `Ctx` 一直显示破折号 | 新对话还没有本会话统计；发一次消息后再看。HUD 上还需要原生 mod 已安装并持续上报焦点心跳；没有心跳时按设计显示 `—` |
| 常驻 HUD 没有打开 | 先启动服务，再运行 `python entry.py --hud --port 18927`；查看 `hud.log`。`COMMANDCODE_QUOTA_HUD=0` 会按设置关闭自动启动 |
| 常驻 HUD 挡住内容 | 按住标题栏拖动，位置会自动记住；关闭窗口即可本次隐藏 |
| 端口 18927 被占用 | 已有服务在运行；用卡片退出旧实例，或复用现有服务 |
| 代理环境下请求超时 | 确认系统代理可用；回环流量不走代理，直连重试已内置 |
| 想迁移数据 | 设置 `COMMANDCODE_QUOTA_DATA` 到新的目录 |
| 想彻底卸载插件 | 卡片「卸载插件」或 `python entry.py --uninstall-mod`；卸载器也只删我们的目录 |

---

## 🙏 致谢

- **上游作者 [langjinusi985360](https://github.com/langjinusi985360)**：本项目的基础来自 [langjinusi985360/goat-gauge](https://github.com/langjinusi985360/goat-gauge)。本地优先看板、额度模型、SQLite 存储与基础界面由上游完成；没有上游，就没有这个项目。
- 上游 `LICENSE` 与本项目保留的上游代码继续沿用 MIT 许可，便于合并上游更新。
- 感谢 **pywebview**、**Microsoft WebView2**、**PyInstaller** 与 **Node.js**（构建检查）提供运行 / 构建基础。
- 感谢 [CC Switch](https://github.com/farion1231/cc-switch) 提供本机凭据互操作。
- 本项目新增的控制台、读数条、历史功能、文档与截图由 [HumanMus1c](https://github.com/HumanMus1c) 维护。

如果这个项目对你有帮助，欢迎给[上游仓库](https://github.com/langjinusi985360/goat-gauge)和[本项目](https://github.com/HumanMus1c/Command-Code-quota)各点一个 ⭐。

---

## 📄 开源协议

本项目沿用上游的 **MIT License**。

- 上游 GOAT Gauge 及本项目保留的上游代码：Copyright (c) 2026 [langjinusi985360](https://github.com/langjinusi985360)
- 本项目新增的面板、读数条、历史功能、文档与截图：在 MIT 许可下分发

完整许可文本见 [LICENSE](LICENSE)。你可以自由使用、修改、分发，包括商业用途，但需保留版权声明和许可声明。

---

## ⚠️ 免责声明

> 本项目为**非官方**工具，与 Command Code、GOAT 及其运营方均无任何隶属关系。额度与用量接口可能随上游更新而变化，且不另行通知；使用风险自负。请遵守相关服务条款，仅用于个人用途。
