<#
独立面板窗口入口（手动启动）

只做两件事：
  1. 确保后端在跑 —— 调用 start-readout.ps1，"要不要起"的判断只有一份实现。
  2. 用应用窗口（不是浏览器标签页）打开仪表盘。装过 PWA 就走 app-id（独立图标与窗口归属），
     否则用 Chrome/Edge 的 --app= 直接开一个无地址栏的窗口。

和 launch.ps1 的区别：那个脚本服务的是 Chrome 凭据模式（窗口同时是 Cookie Watcher
的读取来源，所以带 9333 调试端口）。面板只是看数据，这里**不带**
--remote-debugging-port，也不带 --remote-allow-origins —— 后者等于让本机任何页面
都能驱动这个窗口（app/inject.py 里对这一点有明确警告）。

关掉这个窗口不会停后端：读数条还挂在 Command Code 上。要停后端用面板里的 设置 → 退出。

用法:
  powershell -ExecutionPolicy Bypass -File .\open-panel.ps1
  或直接双击 panel-window.cmd
#>
[CmdletBinding()]
param()

$ErrorActionPreference = 'SilentlyContinue'

Add-Type -AssemblyName System.Windows.Forms -ErrorAction SilentlyContinue

$ProjectDir = $PSScriptRoot
$Port       = 18927
$Url        = "http://127.0.0.1:$Port/"
$Starter    = Join-Path $ProjectDir 'start-readout.ps1'
$ProfileDir = Join-Path (Join-Path $env:LOCALAPPDATA 'CommandCodeQuota') 'chrome-profile'
$PwaAppId   = 'bbdcaiplkiaanemdcpjjbnndfalddhag'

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

# 后端交给唯一那份实现；它已经在跑就什么都不做。
# 不要给这条调用套管道（`| Out-Null` 之类）：Start-Process 起的后端会继承写端句柄，
# 管道就永远等不到 EOF —— 这条链会表现为"双击了没反应"。
if (Test-Path -LiteralPath $Starter) {
    & powershell -NoProfile -ExecutionPolicy Bypass -File $Starter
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
