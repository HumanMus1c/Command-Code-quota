<#
Command Code Quota 安装器（一键）

做三件事，全部幂等，重复执行只补齐：
  1. 找一个可用的 Python 3.10+（参数 -> PATH -> py -3 启动器 -> 常见安装目录）
  2. 在项目内建 .venv 并装依赖（官方源失败后依次回退清华、阿里；绝不关闭 TLS 校验）
  3. 立即拉起守护并打印诊断（**不注册任何开机自启**：读数条只跟随 Command Code 启停）

用法（普通 PowerShell，无需管理员）:
  powershell -ExecutionPolicy Bypass -File .\install.ps1
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -CheckOnly      # 只体检，不写任何东西
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -IndexUrl <url> # 指定镜像源
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -NoStart        # 装完不立即启动
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithShortcut   # 给你自己的快捷方式加调试端口参数（可选）
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithMod        # 让宿主自己加载我们的 mod（可选，方案 M-1）
  powershell -ExecutionPolicy Bypass -File .\install.ps1 -AutoLaunch     # 本次启动时若宿主完全没运行，带端口拉起一次（可选）

本安装器**不再**写 HKCU Run 键、也不往「启动」文件夹放快捷方式——那是登录自启，与"跟随宿主"是两回事。
旧版本注册过的两项由 uninstall.ps1 负责清除（它会先核对指向的是不是本仓库，指向别处的原样保留）。

边界：本脚本**永不**碰 Command Code 的安装目录，也不碰机器级的 ProgramData 快捷方式（docs/DESIGN.md N-2/§10）。
两个默认关闭的开关会写到仓库之外，各自可单独撤销：
-WithShortcut 只改**你自己账户下** %APPDATA% 里那个 .lnk 的 Arguments 字段，写前把原值与 .lnk 字节副本存进
%LOCALAPPDATA%\CommandCodeQuota\，uninstall.ps1 逐字还原。
-WithMod 只在 ~/.commandcode/mods/ccq-gauge/ 里写我们自己的三个文件；那个名字的目录若不是我们建的（读不到我们的
manifest）就直接拒绝、一个字节都不动。uninstall.ps1 同样只删这一个目录，绝不碰同目录里你自己的 mod。
#>
[CmdletBinding()]
param(
    [string]$PythonPath,
    [string]$IndexUrl,
    [switch]$CheckOnly,
    [switch]$NoStart,
    [switch]$WithShortcut,
    [switch]$WithMod,
    [switch]$AutoLaunch
)

$ErrorActionPreference = 'Stop'

$Repo     = $PSScriptRoot
$Venv     = Join-Path $Repo '.venv'
$VenvPy   = Join-Path $Venv 'Scripts\python.exe'
$EntryPy  = Join-Path $Repo 'entry.py'
# 只为体检保留：本安装器不再写这两处，读出来是为了告诉用户旧版本还留着什么（清除走 uninstall.ps1）。
$RunKey   = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
$RunValue = 'GOATGaugeWatchdog'

# 官方源在前，国内镜像在后；trusted-host / --no-index 这类降级一律不做。
$Mirrors = @(
    'https://pypi.org/simple',
    'https://pypi.tuna.tsinghua.edu.cn/simple',
    'https://mirrors.aliyun.com/pypi/simple/'
)

function Write-Step([string]$Message) { Write-Host "==> $Message" -ForegroundColor Cyan }
function Write-Done([string]$Message) { Write-Host "    $Message" -ForegroundColor DarkGray }
function Write-Ok([string]$Message)   { Write-Host "    [OK] $Message" -ForegroundColor Green }
function Write-Bad([string]$Message)  { Write-Host "    [×] $Message" -ForegroundColor Yellow }

function Resolve-BasePython {
    $ErrorActionPreference = 'Continue'
    $candidates = @()
    if ($PythonPath) { $candidates += $PythonPath }

    $onPath = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
    if ($onPath) { $candidates += $onPath }

    $launcher = (Get-Command py.exe -ErrorAction SilentlyContinue).Source
    if ($launcher) {
        try {
            $fromLauncher = (& $launcher -3 -c 'import sys; print(sys.executable)' 2>$null)
            if ($fromLauncher) { $candidates += ("$fromLauncher").Trim() }
        } catch { }
    }

    $candidates += @(
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'),
        (Join-Path $env:LOCALAPPDATA 'Programs\Python\Python311\python.exe'),
        'C:\Python\Python313\python.exe',
        'C:\Python\Python312\python.exe',
        'C:\Python313\python.exe',
        'C:\Python312\python.exe'
    )

    foreach ($candidate in $candidates) {
        if (-not $candidate) { continue }
        $candidate = ("$candidate").Trim().Trim('"')
        # 存在不等于可用：3.8 的 python.exe 也在 PATH 上，会一路走到 venv 才炸。
        if ((Test-Path -LiteralPath $candidate) -and (Test-PythonUsable $candidate)) { return $candidate }
    }
    return $null
}

function Get-PythonVersionCode([string]$Executable) {
    $ErrorActionPreference = 'Continue'
    # PowerShell 5.1 mangles embedded double quotes when it builds a native
    # command line, so the probe is written with no quote characters at all:
    # 3.13 -> 313, 3.10 -> 310.
    try {
        $reported = (& $Executable -c 'import sys;print(sys.version_info[0]*100+sys.version_info[1])' 2>$null)
    } catch {
        return 0
    }
    $text = ("$reported").Trim()
    $code = 0
    if ([int]::TryParse($text, [ref]$code)) { return $code }
    return 0
}

function Test-PythonUsable([string]$Executable) {
    $code = Get-PythonVersionCode $Executable
    return ($code -ge 310 -and $code -lt 400)
}

function Install-Dependencies {
    $ErrorActionPreference = 'Continue'
    $sources = @()
    if ($IndexUrl) { $sources += $IndexUrl }
    $sources += $Mirrors

    foreach ($source in $sources) {
        Write-Step "安装依赖（源: $source）"
        & $VenvPy -m pip install --disable-pip-version-check --no-input `
            --index-url $source -r (Join-Path $Repo 'requirements.txt') 2>&1 |
            ForEach-Object { Write-Done "$_" }
        if ($LASTEXITCODE -eq 0) {
            & $VenvPy -c 'import websocket' 2>$null | Out-Null
            if ($LASTEXITCODE -eq 0) { return $true }
        }
        Write-Bad "该源安装失败，尝试下一个。"
    }
    return $false
}

function Test-Dependencies {
    $ErrorActionPreference = 'Continue'
    & $VenvPy -c 'import websocket' 2>$null | Out-Null
    return ($LASTEXITCODE -eq 0)
}

function Set-LaunchShortcut {
    $ErrorActionPreference = 'Continue'
    $report = & $VenvPy $EntryPy --install-shortcut 2>&1 | Out-String
    Write-Done ($report.Trim())
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "所有启动快捷方式都已带上调试端口参数（原值已备份，uninstall 可还原）。"
        return
    }
    if ($report -notmatch 'denied-or-error') { Write-Bad "快捷方式未改动。"; return }
    # 机器级（ProgramData）那个 .lnk 普通用户写不动；开始菜单搜索常常解析到它，
    # 只改用户级等于没改。请求一次提权（本机 UAC 已关弹窗，静默通过）。
    Write-Bad "机器级快捷方式需要管理员权限，正在请求一次提权。"
    Start-Process -FilePath $VenvPy -ArgumentList @("`"$EntryPy`"", '--install-shortcut') -Verb RunAs -WindowStyle Hidden -Wait
    Write-Done ((& $VenvPy $EntryPy --install-shortcut 2>&1 | Out-String).Trim())
}

function Start-Watchdog {
    $ErrorActionPreference = 'Continue'
    # 「确保服务在跑」这段判定只有一个实现：start-readout.ps1。
    # 一键入口（quota-launch.cmd）走同一条，两处措辞与两条实现漂移是上一轮 --watch/--follow
    # 那个静默死亡事故的形状，所以这里刻意不复制逻辑。
    $script = Join-Path $Repo 'start-readout.ps1'
    if (-not (Test-Path -LiteralPath $script)) {
        Write-Bad "缺少 start-readout.ps1，服务未启动。请检查仓库是否完整。"
        return
    }
    if ($AutoLaunch) {
        & powershell -NoProfile -ExecutionPolicy Bypass -File $script -AutoLaunch
    } else {
        & powershell -NoProfile -ExecutionPolicy Bypass -File $script
    }
}

Write-Step "定位 Python 3.10+"
$base = Resolve-BasePython
if (-not $base) {
    Write-Host "找不到可用的 Python 3.10+。请先到 python.org 或 Microsoft Store 安装，再重跑本脚本；已安装但不在 PATH 上的可用 --PythonPath 直接指定。" -ForegroundColor Red
    exit 1
}
$detected = Get-PythonVersionCode $base
Write-Ok "使用 $base（Python $([math]::Floor($detected/100)).$($detected%100)）"

if ($CheckOnly) {
    Write-Step "体检模式：不创建、不安装、不写注册表"
    Write-Done (".venv 是否存在: " + (Test-Path -LiteralPath $VenvPy))
    if (Test-Path -LiteralPath $VenvPy) { Write-Done ("依赖是否就绪: " + (Test-Dependencies)) }
    Write-Done ("旧版开机自启残留 (Run 键): " + (Get-ItemProperty -Path $RunKey -Name $RunValue -ErrorAction SilentlyContinue).$RunValue)
    & $base (Join-Path $Repo 'entry.py') --status 2>$null | Out-String | Write-Done
    exit 0
}

if (-not (Test-Path -LiteralPath $VenvPy)) {
    Write-Step "创建虚拟环境 .venv"
    & $base -m venv $Venv
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPy)) {
        Write-Host "创建 .venv 失败。请检查杀毒软件是否拦截了 python -m venv。" -ForegroundColor Red
        exit 1
    }
    Write-Ok "已创建 $Venv"
} else {
    Write-Ok ".venv 已存在，跳过创建。"
}

if (Test-Dependencies) {
    Write-Ok "依赖已就绪（websocket-client）。"
} elseif (-not (Install-Dependencies)) {
    Write-Host "依赖安装失败。可手动重试: & `"$VenvPy`" -m pip install -r requirements.txt --index-url <可用镜像>" -ForegroundColor Red
    exit 1
} else {
    Write-Ok "依赖已安装。"
}

# 不注册任何东西。只在发现旧版本残留时说出来，清除交给 uninstall.ps1。
$legacy = (Get-ItemProperty -Path $RunKey -Name $RunValue -ErrorAction SilentlyContinue).$RunValue
if ($legacy) {
    Write-Step "发现旧版本的开机自启残留"
    Write-Bad "HKCU Run 里还有 GOATGaugeWatchdog: $legacy"
    Write-Done "本安装器不再写它；要清掉请跑 uninstall.ps1（指向别处的同名值会被原样保留）。"
}

if ($WithShortcut) {
    Write-Step "给你的启动快捷方式加上调试端口（可选）"
    Set-LaunchShortcut
}

if ($WithMod) {
    Write-Step "安装宿主自己加载的 mod 载体（可选，方案 M-1）"
    $modReport = (& $VenvPy $EntryPy --install-mod 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -eq 0) {
        Write-Ok "已写入 ~/.commandcode/mods/ccq-gauge/（这一步不需要调试端口，也不碰宿主安装目录）。"
    } else {
        Write-Bad "安装被拒绝，没有改动任何已有文件。"
    }
    Write-Done $modReport
    Write-Done "M-1 只证明宿主能加载我们的 mod（输入框下方出现 CCQ 状态行 + 心跳日志）；读数条本身仍走调试端口，M-2 才切换投递。"
}

if (-not $NoStart) { Start-Watchdog } else { Write-Done "按 -NoStart 跳过立即启动。" }

Write-Step "诊断"
$ErrorActionPreference = 'Continue'
& $VenvPy $EntryPy --status 2>&1 | Out-String | Write-Host

Write-Host ""
Write-Host "读数条只在宿主带环回调试端口运行时才能挂载。启动宿主请用:" -ForegroundColor Yellow
Write-Host "    .\quota-launch.cmd"
Write-Host "想让双击原来的图标就自带端口（上游文档给用户的同款做法，只改你自己 %APPDATA% 下的 .lnk）:"
Write-Host "    powershell -ExecutionPolicy Bypass -File .\install.ps1 -WithShortcut" -ForegroundColor Gray
Write-Host "已在运行的 Command Code 不会被本脚本重启（守护进程也不会替你关闭正在使用的会话）。"
Write-Host "带端口启动后，回读宿主接口结构: .\quota-launch.cmd 之后运行"
Write-Host "    & `"$VenvPy`" `"$EntryPy`" --probe" -ForegroundColor Gray
