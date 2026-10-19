<#
创建 Command Code Quota 的桌面快捷方式 (可固定到任务栏)。

用法 (普通 PowerShell, 无需管理员):
    powershell -ExecutionPolicy Bypass -File .\tools\make-shortcut.ps1

可选参数:
    -Name         快捷方式显示名, 默认 "Command Code Quota"
    -SkipIcons    不再生成图标, 直接复用已有 assets\command-code-quota.ico

说明:
  快捷方式的目标是隐藏窗口的 powershell.exe 而不是 cmd.exe,
  所以固定到任务栏后图标正确, 点击时也不会闪出黑色控制台。
  它指向的就是唯一那份手动入口 open-panel.ps1 —— 先确保服务在跑, 再开独立面板窗口。
#>
[CmdletBinding()]
param(
    [string]$Name = 'Command Code Quota',
    [switch]$SkipIcons
)

$ErrorActionPreference = 'Stop'

$ProjectDir = Split-Path -Parent $PSScriptRoot
$PanelPs1   = Join-Path $ProjectDir 'open-panel.ps1'
$IconPath   = Join-Path $ProjectDir 'assets\command-code-quota.ico'
$MakeIcons  = Join-Path $PSScriptRoot 'make-icons.ps1'

if (-not (Test-Path -LiteralPath $PanelPs1)) {
    throw "找不到面板入口: $PanelPs1"
}

if (-not $SkipIcons -or -not (Test-Path -LiteralPath $IconPath)) {
    & $MakeIcons
}

$Desktop    = [Environment]::GetFolderPath('Desktop')
$LinkPath   = Join-Path $Desktop ($Name + '.lnk')
$PowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'

$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($LinkPath)
$link.TargetPath       = $PowerShell
$link.Arguments        = '-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File "' + $LaunchPs1 + '"'
$link.WorkingDirectory = $ProjectDir
$link.IconLocation     = "$IconPath,0"
$link.Description      = 'Command Code Quota — Command Code GOAT 用量面板'
$link.WindowStyle      = 7
$link.Save()

Write-Host "桌面快捷方式已创建: $LinkPath"
Write-Host ''
Write-Host '固定到任务栏: 右键该快捷方式 -> 固定到任务栏'
Write-Host '(Windows 11 需先点"显示更多选项")'
Write-Host ''
Write-Host '提示: 面板窗口自带应用身份（AppUserModelID = CommandCodeQuota.Panel）和自己的图标,'
Write-Host '      运行中右键它的任务栏按钮 -> 固定, 钉出来的就是 Command Code Quota 本身。'
Write-Host '      过去为绕开"钉出来是 Google Chrome"而做的 PWA 安装已随浏览器窗口一起删除。'

# 这里不再有 -Startup：往「启动」文件夹或 HKCU Run 键注册登录自启，与"读数条只跟随
# Command Code 启停"是两种设计。旧版本放下的条目由 uninstall.ps1 清除。
