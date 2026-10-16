<#
独立面板窗口入口（唯一手动入口）

只做两件事：
  1. 确保后端在跑 —— 本文件里 Ensure-Backend 那一段是唯一实现。已经在跑就什么都不做。
  2. 用应用窗口（不是浏览器标签页）打开仪表盘。装过 PWA 就走 app-id（独立图标与窗口归属），
     否则用 Chrome/Edge 的 --app= 开一个无地址栏窗口。

-readout 只在宿主自己加载的 mod 里挂载，不需要任何调试端口；本文件既不带
--remote-debugging-port，也不带 --remote-allow-origins —— 后者等于让本机任何页面
都能驱动这个窗口。面板只是看数据。

关掉这个窗口不会停后端。要停后端用面板里的 设置 → 后端运行 → 退出。

用法:
  双击 panel-window.cmd（推荐）
  powershell -ExecutionPolicy Bypass -File .\open-panel.ps1
  powershell -ExecutionPolicy Bypass -File .\open-panel.ps1 -BackendOnly   # 只确保后端，不开窗口
  powershell -ExecutionPolicy Bypass -File .\open-panel.ps1 -Restart      # 换掉在跑的实例
#>
[CmdletBinding()]
param(
    # 安装器用这条：只把后端带起来，不弹面板窗口。
    [switch]$BackendOnly,
    # 先让在跑的那一份自己退出，再用无窗口方式起一份新的。用于换掉"当年用 .venv 壳起的、
    # 带控制台窗口"的老实例（.venv\Scripts\pythonw.exe 会重新执行基座 python.exe，
    # 于是给用户弹一个终端窗口）；代价是看板上的服务侧数字中断几秒。
    [switch]$Restart
)

$ErrorActionPreference = 'SilentlyContinue'

Add-Type -AssemblyName System.Windows.Forms -ErrorAction SilentlyContinue

$ProjectDir = $PSScriptRoot
$Port       = 18927
$Url        = "http://127.0.0.1:$Port/"
$VenvPy     = Join-Path $ProjectDir '.venv\Scripts\python.exe'
$VenvPyw    = Join-Path $ProjectDir '.venv\Scripts\pythonw.exe'
$EntryPy    = Join-Path $ProjectDir 'entry.py'
$ProfileDir = Join-Path (Join-Path $env:LOCALAPPDATA 'CommandCodeQuota') 'chrome-profile'
$PwaAppId   = 'bbdcaiplkiaanemdcpjjbnndfalddhag'

function Get-WindowlessPython {
    # .venv\Scripts\pythonw.exe 是 PEP 733 重定向壳：它按 pyvenv.cfg 里记录的 executable
    # 重新执行基座 **python.exe**（CONSOLE 子系统）——"隐藏窗口"就这么被一个控制台窗口打穿了。
    # 所以直接起基座的 pythonw.exe，把 venv 的 site-packages 挂到 PYTHONPATH 上。
    $cfg = Join-Path $ProjectDir '.venv\pyvenv.cfg'
    if (Test-Path -LiteralPath $cfg) {
        $home_line = (Get-Content -LiteralPath $cfg | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1)
        if ($home_line) {
            $base = (Join-Path ($home_line -replace '^\s*home\s*=\s*', '').Trim() 'pythonw.exe')
            if (Test-Path -LiteralPath $base) { return $base }
        }
    }
    return $VenvPyw   # 退路：可能仍会弹控制台，但服务起得来
}

function Get-ServiceLogDir {
    # The retired env alias still moves the service's own data directory (app/store.py
    # honours it), so the log has to follow it here or stdout lands beside a different
    # install.
    foreach ($name in @('COMMANDCODE_QUOTA_DATA', 'GOATGAUGE_DATA')) {
        $value = (Get-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue).Value
        if ($value) { return $value }
    }
    return (Join-Path $env:LOCALAPPDATA 'CommandCodeQuota')
}

function Get-ServiceStatus {
    # Ask the service itself who is serving this port. A lock file is the wrong question:
    # the carrier is the host's own mod now, so "injector pid 0" used to read as "nothing
    # is running" and let a second instance start alongside the first - on the same port,
    # answering requests at random.
    $ErrorActionPreference = 'Continue'
    $raw = & $VenvPy $EntryPy --status 2>$null | Out-String
    try { return ($raw | ConvertFrom-Json) } catch { return $null }
}

function Get-ServingPid {
    $status = Get-ServiceStatus
    if (-not $status) { return 0 }
    if (-not $status.backend) { return 0 }
    if (-not $status.backend.reachable) { return 0 }
    # $PID is a read-only automatic variable in PowerShell, so it cannot be the name here.
    $servingPid = [int]$status.backend.pid
    if ($servingPid -gt 0) { return $servingPid }
    # A service older than the pid field cannot name itself. Falling back to the port
    # owner keeps this from reading "reachable but unknown" as "nothing is running".
    $ErrorActionPreference = 'Continue'
    $owner = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty OwningProcess
    if ($owner) { return [int]$owner }
    return 0
}

function Test-PidAlive([int]$PidToCheck) {
    $ErrorActionPreference = 'Continue'
    if ($PidToCheck -le 0) { return $false }
    return [bool](Get-Process -Id $PidToCheck -ErrorAction SilentlyContinue)
}

function Stop-RunningService([int]$TargetPid) {
    # 走服务自己的 /api/quit，不 Kill 进程：硬杀会把端口留给下一份进程去判"前任还活着"。
    #
    # 等的是"那个 PID 不在了"，不是"端口空了"：HTTPServer 允许 SO_REUSEADDR，
    # 两份实例可以同时监听 18927，而 Get-NetTCPConnection 一旦返回空就会把
    # "还在监听"谎报成"已释放"——真机上进而起了第二份，两条服务同时抢一个端口。
    $ErrorActionPreference = 'Continue'
    try {
        Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$Port/api/quit" -TimeoutSec 5 | Out-Null
    } catch { }
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 250
        if (-not (Test-PidAlive $TargetPid)) { return $true }
    }
    return $false
}

function Get-InterpreterName([int]$PidToCheck) {
    # Get-Process, not CIM: this starter must not reach for process management at all.
    $ErrorActionPreference = 'Continue'
    if ($PidToCheck -le 0) { return '' }
    $name = (Get-Process -Id $PidToCheck -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Name)
    if ($name) { return [string]$name }
    return ''
}

function Ensure-Backend {
    # 返回 $true = 后端在跑（本来就在，或刚起来并被 --status 回读到）。
    if (-not (Test-Path -LiteralPath $VenvPy) -or -not (Test-Path -LiteralPath $EntryPy)) {
        Write-Host "[×] 找不到 .venv 或 entry.py，请先跑 install.ps1。" -ForegroundColor Red
        return $false
    }

    $owner = Get-ServingPid
    if ($owner -gt 0 -and -not $Restart) {
        Write-Host "[OK] 本地服务已在运行（PID $owner），未做改动。" -ForegroundColor Green
        return $true
    }
    if ($owner -gt 0) {
        Write-Host "[..] 正在请 PID $owner 自己退出（等它从进程表消失，最多 15 秒）…" -ForegroundColor Yellow
        if (-not (Stop-RunningService $owner)) {
            Write-Host "[×] PID $owner 没有退出，已保持原样、没有起第二份。" -ForegroundColor Red
            return $false
        }
    }

    $arguments = @("`"$EntryPy`"", '--serve')

    $pythonw = Get-WindowlessPython
    $logDir = Get-ServiceLogDir
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $sitePackages = Join-Path $ProjectDir '.venv\Lib\site-packages'
    $previousPath = $env:PYTHONPATH
    try {
        if (Test-Path -LiteralPath $sitePackages) { $env:PYTHONPATH = $sitePackages }
        # 没有控制台可写，所以 stdout/stderr 落盘；面板上的"后端运行"读的是 watchdog.log。
        # 不要给这条调用套管道（`| Out-Null` 之类）：Start-Process 起的后端会继承写端句柄，
        # 管道就永远等不到 EOF —— 这条链会表现为"双击了没反应"。
        Start-Process -FilePath $pythonw -ArgumentList $arguments `
            -WorkingDirectory $ProjectDir -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $logDir 'service.out.log') `
            -RedirectStandardError (Join-Path $logDir 'service.err.log')
    } finally {
        $env:PYTHONPATH = $previousPath
    }

    Start-Sleep -Milliseconds 1500
    $owner = Get-ServingPid
    if ($owner -gt 0) {
        # "无窗口"不能靠断言，得看进程表里到底是 pythonw.exe 还是 python.exe：
        # venv 那个壳会重新执行基座控制台解释器，标志传得再对也没用。
        $interpreter = Get-InterpreterName $owner
        $windowed = ($interpreter -eq 'python')
        $colour = if ($windowed) { 'Yellow' } else { 'Green' }
        Write-Host "[OK] 本地服务已在运行（PID $owner，解释器 $interpreter）。" -ForegroundColor $colour
        if ($windowed) {
            Write-Host "[!] 解释器是 python.exe（控制台子系统）⇒ 会带一个终端窗口。用的不是基座 pythonw：$pythonw" -ForegroundColor Yellow
        }
        $after = Get-ServiceStatus
        if ($after -and $after.widget_drift -and $after.widget_drift.drift) {
            # The board drops every payload whose version is not its own, so a service left
            # running across a version bump feeds nothing and looks like a rendering bug.
            Write-Host ("[!] 版本漂移：服务在推 v{0}，磁盘上是 v{1} ⇒ 看板会丢掉每一个载荷。加 -Restart 让它重新加载。" -f $after.widget_drift.served, $after.widget_drift.source) -ForegroundColor Red
        }
        if ($after -and $after.carrier -eq 'none') {
            Write-Host "[i] 宿主里还没有载体在推数据（Command Code 没开，或 mod 未安装）。读数条要等宿主自己加载 mod。" -ForegroundColor DarkGray
        }
        return $true
    }

    Write-Host "[×] 启动后 $Port 上仍无人应答。看 $logDir\service.err.log 与 watchdog.log，并确认 .venv 依赖完整。" -ForegroundColor Yellow
    return $false
}

if (-not (Ensure-Backend)) {
    if ($BackendOnly) { exit 1 }
    # 后端起不来，面板打开也只会是一片空白加一个转圈；把原因留在上面那几行。
    exit 1
}
if ($BackendOnly) { exit 0 }

$browsers = @(
    (Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'),
    (Join-Path ${env:ProgramFiles(x86)} 'Google\Chrome\Application\chrome.exe'),
    (Join-Path $env:LOCALAPPDATA 'Google\Chrome\Application\chrome.exe'),
    (Join-Path $env:ProgramFiles 'Microsoft\Edge\Application\msedge.exe'),
    (Join-Path ${env:ProgramFiles(x86)} 'Microsoft\Edge\Application\msedge.exe')
)
$Browser = $browsers | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
if (-not $Browser) {
    [System.Windows.Forms.MessageBox]::Show(
        "找不到 Chrome 或 Edge，无法打开面板窗口。`n也可以直接浏览 $Url",
        'Command Code Quota') | Out-Null
    exit 1
}

# PWA 装没装过看目录本身，不看图标文件名（名字跟着安装时的显示名走）。
$PwaDir = Join-Path $ProfileDir "Default\Web Applications\_crx_$PwaAppId"
$ChromeProxy = Join-Path (Split-Path -Parent $Browser) 'chrome_proxy.exe'
if ($PwaAppId -and (Test-Path -LiteralPath $ChromeProxy) -and (Test-Path -LiteralPath $PwaDir)) {
    Start-Process -FilePath $ChromeProxy -ArgumentList @(
        '--profile-directory=Default',
        "--app-id=$PwaAppId"
    )
    exit 0
}

New-Item -ItemType Directory -Force -Path $ProfileDir | Out-Null
Start-Process -FilePath $Browser -ArgumentList @(
    "--user-data-dir=$ProfileDir",
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-features=Translate',
    "--app=$Url",
    '--window-size=1280,860'
)
exit 0
