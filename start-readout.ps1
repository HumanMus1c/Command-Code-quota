<#
读数条服务启动器（一键；不动宿主、不注册任何东西）

只做一件事：确认「本地服务 + 注入」这一份进程在跑，没在跑就用 pythonw 静默起一份
（entry.py --serve --inject）。宿主带调试端口是 gauge-launch.cmd 里 `--launch` 的职责，
本脚本绝不关闭、不重启 Command Code——你正在用的会话不该被工具打断。

为什么需要它：登录自启已按「只跟随 Command Code 启停」撤除，所以重启之后没有任何东西
起这个服务，看板就会"莫名其妙不见了"。这就是那一步的补位入口。

用法:
  powershell -ExecutionPolicy Bypass -File .\start-readout.ps1
  powershell -ExecutionPolicy Bypass -File .\start-readout.ps1 -AutoLaunch   # 顺带：宿主完全没运行时带端口拉起一次
退出码: 0 = 已在运行 或 已起来并被 --status 回读到; 1 = 起不来（缺 .venv / 缺 entry.py / 起了但没活）
#>
[CmdletBinding()]
param(
    # 只影响"我们起的那一条命令带不带 --auto-launch"，判定与措辞与 install.ps1 共用本文件。
    [switch]$AutoLaunch
)

$ErrorActionPreference = 'Stop'

$Repo    = $PSScriptRoot
$VenvPy  = Join-Path $Repo '.venv\Scripts\python.exe'
$VenvPyw = Join-Path $Repo '.venv\Scripts\pythonw.exe'
$EntryPy = Join-Path $Repo 'entry.py'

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

function Get-InjectPid {
    # 判据是 inject.lock 里那个活着的 PID，不是 HTTP 端口：端口只说明"谁在服务"，
    # 不说明"谁在注入"——历史上正是这一点让多个注入器互相覆盖读数条。
    $ErrorActionPreference = 'Continue'
    $report = & $VenvPy $EntryPy --status 2>$null | Out-String
    if ($report -match '"inject_pid":\s*([1-9]\d*)') { return [int]$Matches[1] }
    return 0
}

$owner = Get-InjectPid
if ($owner -gt 0) {
    Write-Host "[OK] 本地服务与注入已在运行（PID $owner），未做改动。" -ForegroundColor Green
    exit 0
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
$owner = Get-InjectPid
if ($owner -gt 0) {
    Write-Host "[OK] 读数条服务已静默启动（PID $owner，无窗口）。看板挂载要求宿主带调试端口运行。" -ForegroundColor Green
    exit 0
}

Write-Host "[×] 启动后 --status 里 inject_pid 仍为 0。看 $logDir\service.err.log 与 watchdog.log，并确认 .venv 依赖完整。" -ForegroundColor Yellow
exit 1
