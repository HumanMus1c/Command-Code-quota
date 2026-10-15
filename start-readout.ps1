<#
读数条服务启动器（一键；不动宿主、不注册任何东西）

只做一件事：确认「本地服务 + 注入」这一份进程在跑，没在跑就用 pythonw 静默起一份
（entry.py --serve --inject）。宿主带调试端口是 quota-launch.cmd 里 `--launch` 的职责，
本脚本绝不关闭、不重启 Command Code——你正在用的会话不该被工具打断。

为什么需要它：登录自启已按「只跟随 Command Code 启停」撤除，所以重启之后没有任何东西
起这个服务，看板就会"莫名其妙不见了"。这就是那一步的补位入口。

用法:
  powershell -ExecutionPolicy Bypass -File .\start-readout.ps1
  powershell -ExecutionPolicy Bypass -File .\start-readout.ps1 -AutoLaunch   # 顺带：宿主完全没运行时带端口拉起一次
  powershell -ExecutionPolicy Bypass -File .\start-readout.ps1 -Restart      # 换掉在跑的实例（用它自己的 /api/quit，不 Kill）
退出码: 0 = 已在运行 或 已起来并被 --status 回读到; 1 = 起不来（缺 .venv / 缺 entry.py / 起了但没活）
#>
[CmdletBinding()]
param(
    # 只影响"我们起的那一条命令带不带 --auto-launch"，判定与措辞与 install.ps1 共用本文件。
    [switch]$AutoLaunch,
    # 先让在跑的那一份自己退出，再用无窗口方式起重启它。用于换掉"当年用 .venv 壳起的、
    # 带控制台窗口"的老实例（.venv\Scripts\pythonw.exe 会重新执行基座 python.exe，
    # 于是给用户弹一个终端窗口）；代价是看板上的服务侧数字中断几秒。
    [switch]$Restart
)

$ErrorActionPreference = 'Stop'

$Repo    = $PSScriptRoot
$VenvPy  = Join-Path $Repo '.venv\Scripts\python.exe'
$VenvPyw = Join-Path $Repo '.venv\Scripts\pythonw.exe'
$EntryPy = Join-Path $Repo 'entry.py'
$Port    = 18927

if (-not (Test-Path -LiteralPath $VenvPy) -or -not (Test-Path -LiteralPath $EntryPy)) {
    Write-Host "[×] 找不到 .venv 或 entry.py，请先跑 install.ps1。" -ForegroundColor Red
    exit 1
}

function Get-WindowlessPython {
    # .venv\Scripts\pythonw.exe 是 PEP 733 重定向壳：它按 pyvenv.cfg 里记录的 executable
    # 重新执行基座 **python.exe**（CONSOLE 子系统）——"隐藏窗口"就这么被一个控制台窗口打穿了。
    # 所以直接起基座的 pythonw.exe，把 venv 的 site-packages 挂到 PYTHONPATH 上。
    $cfg = Join-Path $Repo '.venv\pyvenv.cfg'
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
    foreach ($name in @('COMMANDCODE_QUOTA_DATA', 'GOATGAUGE_DATA')) {
        $value = (Get-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue).Value
        if ($value) { return $value }
    }
    return (Join-Path $env:LOCALAPPDATA 'CommandCodeQuota')
}

function Get-ServiceStatus {
    # Ask the service itself who is serving this port. inject_pid is the wrong question:
    # while the host's own mod carries the board the DevTools lock is deliberately empty,
    # so "inject_pid 0" used to read as "nothing is running" and let a second instance
    # start alongside the first - on the same port, answering requests at random.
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
    # owner keeps this from reading "reachable but unknown" as "nothing is running",
    # which is exactly how a second instance got started alongside the first.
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
    # 走服务自己的 /api/quit，不 Kill 进程：它要自己释放 inject.lock 与端口，
    # 硬杀会把锁留给下一份进程去判"前任还活着"。
    #
    # 等的是"那个 PID 不在了"，不是"端口空了"：HTTPServer 允许 SO_REUSEADDR，
    # 两份实例可以同时监听 18927，而 Get-NetTCPConnection 一旦返回空就会把
    # "还在监听"谎报成"已释放"——真机上进而起了第二份注入器，两条腿同时抢一块板。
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

$owner = Get-ServingPid
if ($owner -gt 0 -and -not $Restart) {
    Write-Host "[OK] 本地服务已在运行（PID $owner），未做改动。" -ForegroundColor Green
    exit 0
}
if ($owner -gt 0) {
    Write-Host "[..] 正在请 PID $owner 自己退出（等它从进程表消失，最多 15 秒）…" -ForegroundColor Yellow
    if (-not (Stop-RunningService $owner)) {
        Write-Host "[×] PID $owner 没有退出，已保持原样、没有起第二份。" -ForegroundColor Red
        exit 1
    }
}

# 一个进程干完整三件事：本地服务、注入、（可选）宿主完全没运行时带端口拉起一次。
# 只跑 --watch 会让服务缺席，月份分母静默退成估算值（docs/DESIGN.md L-7）。
$arguments = @("`"$EntryPy`"", '--serve', '--inject')
if ($AutoLaunch) { $arguments += '--auto-launch' }

$pythonw = Get-WindowlessPython
$logDir = Get-ServiceLogDir
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$sitePackages = Join-Path $Repo '.venv\Lib\site-packages'
$previousPath = $env:PYTHONPATH
try {
    if (Test-Path -LiteralPath $sitePackages) { $env:PYTHONPATH = $sitePackages }
    # 没有控制台可写，所以 stdout/stderr 落盘；面板上的"后端运行"读的是 watchdog.log。
    Start-Process -FilePath $pythonw -ArgumentList $arguments `
        -WorkingDirectory $Repo -WindowStyle Hidden `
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
    Write-Host "[OK] 读数条服务已在运行（PID $owner，解释器 $interpreter）。" -ForegroundColor $colour
    if ($windowed) {
        Write-Host "[!] 解释器是 python.exe（控制台子系统）⇒ 会带一个终端窗口。用的不是基座 pythonw：$pythonw" -ForegroundColor Yellow
    }
    $after = Get-ServiceStatus
    if ($after -and $after.widget_drift -and $after.widget_drift.drift) {
        # The board drops every payload whose version is not its own, so a service left
        # running across a version bump feeds nothing and looks like a rendering bug.
        Write-Host ("[!] 版本漂移：服务在推 v{0}，磁盘上是 v{1} ⇒ 看板会丢掉每一个推送。跑 -Restart 让它重新加载。" -f $after.widget_drift.served, $after.widget_drift.source) -ForegroundColor Red
    }
    Write-Host "    看板由宿主自己加载的 mod 挂载，不需要调试端口；这一腿断了才退回调试端口注入。" -ForegroundColor DarkGray
    exit 0
}

Write-Host "[×] 启动后 18927 上仍无人应答。看 $logDir\service.err.log 与 watchdog.log，并确认 .venv 依赖完整。" -ForegroundColor Yellow
exit 1
