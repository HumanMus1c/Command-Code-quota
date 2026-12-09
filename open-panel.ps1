<#
独立面板窗口入口（唯一手动入口）

只做两件事：
  1. 确保后端在跑 —— 本文件里 Ensure-Backend 那一段是唯一实现。已经在跑就什么都不做。
  2. 用我们自己的窗口打开仪表盘 —— pywebview 承载**系统 WebView2 运行库**，加载
     http://127.0.0.1:18927/。Chrome/Edge 的 --app= 窗口与 PWA 的 --app-id 分支都已拆除：
     面板只是一份读数的外壳，没有理由借浏览器的身份、图标和任务栏归属。

窗口失败由面板进程自己说明（弹窗 + panel.log），本脚本按退出码复述：
  2 = venv 里没有 pywebview，3 = 系统没有 WebView2 运行库，4 = 端口上没人应答。

-readout 只在宿主自己加载的 mod 里挂载，不需要任何调试端口；本文件既不带
调试端口参数，也不带 --remote-allow-origins —— 后者等于让本机任何页面都能驱动这个窗口。
面板只是看数据。

关掉这个窗口不会停后端。要停后端用面板顶部「服务与插件」卡片里的「退出」。

日常入口是仓库根目录的 CommandCodeQuota.exe（单文件、无控制台）；本脚本保留给
源码开发、-BackendOnly（安装器）与 -Restart（诊断/换掉旧实例）。

用法:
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

$ProjectDir = $PSScriptRoot
$Port       = 18927
$Url        = "http://127.0.0.1:$Port"
$VenvPy     = Join-Path $ProjectDir '.venv\Scripts\python.exe'
$EntryPy    = Join-Path $ProjectDir 'entry.py'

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
    # 不退回 .venv\Scripts\pythonw.exe：它会把基座 python.exe 重新执行成控制台进程，
    # 正好制造本函数要避免的终端窗口。宁可报错，也不静默换成会弹窗的解释器。
    return $null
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

function Get-ServiceState {
    # Ask the service itself who is serving this port, over HTTP. This replaced a
    # `entry.py --status` subprocess: that cost ~0.8 s of Python startup and tasklist
    # calls on every double-click, while /api/state answers in milliseconds.
    $ErrorActionPreference = 'Continue'
    try {
        return Invoke-RestMethod -Method Get -Uri "$Url/api/state" -TimeoutSec 1
    } catch {
        return $null
    }
}

function Get-ServingPid {
    $state = Get-ServiceState
    if (-not $state) { return 0 }
    # $PID is a read-only automatic variable in PowerShell, so it cannot be the name here.
    if ($state.meta -and $state.meta.pid) { return [int]$state.meta.pid }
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

function Start-WindowlessEntry {
    # One copy of "start entry.py detached, windowless, with our logs on disk".
    # The service and the panel window need the same three workarounds, and two copies of
    # a subtle workaround is how the venv redirector came back to bite twice.
    param(
        [Parameter(Mandatory = $true)][string[]]$Mode,
        [Parameter(Mandatory = $true)][string]$Tag,
        # Only the service may be hidden. -WindowStyle Hidden reaches the child as
        # STARTF_USESHOWWINDOW/SW_HIDE, and a WinForms window started that way comes up
        # *not visible* - the panel would load its page into a window nobody can see.
        [ValidateSet('Hidden', 'Normal')][string]$Style = 'Hidden'
    )
    $pythonw = Get-WindowlessPython
    if (-not $pythonw) {
        Write-Host "[×] .venv 的 pyvenv.cfg 里找不到基座 pythonw.exe；为免弹出终端，未启动 $Tag。" -ForegroundColor Red
        return $null
    }
    $logDir = Get-ServiceLogDir
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $sitePackages = Join-Path $ProjectDir '.venv\Lib\site-packages'
    $previousPath = $env:PYTHONPATH
    try {
        if (Test-Path -LiteralPath $sitePackages) { $env:PYTHONPATH = $sitePackages }
        # 没有控制台可写，所以 stdout/stderr 落盘；面板上的"后端运行"读的是 watchdog.log。
        # 不要给这条调用套管道（`| Out-Null` 之类）：Start-Process 起的进程会继承写端句柄，
        # 管道就永远等不到 EOF —— 这条链会表现为"双击了没反应"。调用方只做赋值。
        # -PassThru 拿回进程对象，是为了看出窗的那一份是否立刻就退出了，不等它结束。
        Start-Process -FilePath $pythonw `
            -ArgumentList ((@("`"$EntryPy`"")) + $Mode) `
            -WorkingDirectory $ProjectDir -WindowStyle $Style -PassThru `
            -RedirectStandardOutput (Join-Path $logDir "$Tag.out.log") `
            -RedirectStandardError (Join-Path $logDir "$Tag.err.log")
    } finally {
        $env:PYTHONPATH = $previousPath
    }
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

    $pythonw = Get-WindowlessPython
    if (-not $pythonw) {
        Write-Host "[×] 找不到无窗口的基座 pythonw.exe；为免弹出终端，未启动服务。请重跑 install.ps1 修复 .venv。" -ForegroundColor Red
        return $false
    }
    $started = Start-WindowlessEntry -Mode @('--serve') -Tag 'service'
    if (-not $started) {
        Write-Host "[×] 起进程失败（$pythonw $EntryPy --serve）。" -ForegroundColor Red
        return $false
    }

    # Poll /api/state instead of sleeping a fixed 1.5 s: a warm service answers in
    # milliseconds, a cold one usually in a few hundred, and the panel should not wait
    # for a guess. The old fixed sleep was most of the double-click's dead time.
    $deadline = [DateTime]::UtcNow.AddSeconds(15)
    $owner = 0
    while ([DateTime]::UtcNow -lt $deadline) {
        $owner = Get-ServingPid
        if ($owner -gt 0) { break }
        Start-Sleep -Milliseconds 100
    }
    if ($owner -gt 0) {
        # "无窗口"不能靠断言，得看进程表里到底是 pythonw.exe 还是 python.exe：
        # venv 那个壳会重新执行基座控制台解释器，标志传得再对也没用。
        $interpreter = Get-InterpreterName $owner
        $windowed = ($interpreter -eq 'python')
        $colour = if ($windowed) { 'Yellow' } else { 'Green' }
        Write-Host "[OK] 本地服务已在运行（PID $owner，解释器 $interpreter）。" -ForegroundColor $colour
        if ($windowed) {
            Write-Host "[!] 解释器是 python.exe（控制台子系统）⇒ 会带一个终端窗口。运行 .\open-panel.ps1 -Restart 可换成无窗口实例。" -ForegroundColor Yellow
        }
        # 版本漂移与原生插件状态由面板顶部的「服务与插件」卡片报告；这里不再为一次
        # 启动额外起一个 entry.py 子进程去读诊断。
        return $true
    }

    Write-Host "[×] 启动后 $Port 上仍无人应答。看 $(Get-ServiceLogDir)\service.err.log 与 watchdog.log，并确认 .venv 依赖完整。" -ForegroundColor Yellow
    return $false
}

if (-not (Ensure-Backend)) {
    if ($BackendOnly) { exit 1 }
    # 后端起不来，面板打开也只会是一片空白加一个转圈；把原因留在上面那几行。
    exit 1
}
if ($BackendOnly) { exit 0 }

# --- 面板窗口：pywebview 承载系统 WebView2 运行库 ---
# 窗口只是外壳，加载的仍是本机服务那份仪表盘（app/web），所以这里不渲染任何数字。
# 失败原因由面板进程自己弹窗并落进 panel.log；这里只按退出码复述一句，不猜。
# 第二次双击不叠窗口：命名互斥锁（Mutex）那条路返回"已把已有窗口带到前台"，退出码 0。
$panelLogDir = Get-ServiceLogDir
$panel = Start-WindowlessEntry -Mode @('--panel', '--port', "$Port") -Tag 'panel' -Style 'Normal'
if (-not $panel) {
    Write-Host "[×] 面板进程没起来（Start-Process 失败）。$EntryPy --panel" -ForegroundColor Red
    exit 1
}

if ($panel.WaitForExit(8000)) {
    $code = $panel.ExitCode
    if ($code -eq 0) {
        Write-Host "[OK] 面板窗口本来就在，已带到前台。" -ForegroundColor Green
        exit 0
    }
    $reason = switch ($code) {
        2 { 'venv 里缺 pywebview：& ".venv\Scripts\python.exe" -m pip install -r requirements.txt' }
        3 { '系统缺 WebView2 运行库：装 Edge，或单独安装 WebView2 Runtime' }
        4 { "$Url 上没人应答：后端刚掉线，重跑本脚本" }
        default { "未知退出码 $code" }
    }
    Write-Host "[×] 面板窗口没起来：$reason" -ForegroundColor Red
    Write-Host "    细节看 $panelLogDir\panel.log 与 $panelLogDir\panel.err.log" -ForegroundColor Yellow
    exit 1
}

Write-Host "[OK] 面板窗口已打开（PID $($panel.Id)，pywebview + 系统 WebView2）。" -ForegroundColor Green
exit 0
