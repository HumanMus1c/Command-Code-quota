<#
创建 Command Code Quota 的桌面快捷方式 (可固定到任务栏)。

用法 (普通 PowerShell, 无需管理员):
    powershell -ExecutionPolicy Bypass -File .\tools\make-shortcut.ps1

可选参数:
    -Name         快捷方式显示名, 默认 "Command Code Quota"
    -SkipIcons    不再生成图标, 直接复用已有 assets\command-code-quota.ico

说明:
  日常入口是单文件、GUI 子系统的 CommandCodeQuota.exe：双击不弹控制台，
  服务由它自己的 --service 模式托管，面板在同一个进程里打开。
  本快捷方式直接指向这个 exe，不再借 powershell.exe / cmd.exe 的外壳。
#>
[CmdletBinding()]
param(
    [string]$Name = 'Command Code Quota',
    [switch]$SkipIcons
)

$ErrorActionPreference = 'Stop'

$ProjectDir = Split-Path -Parent $PSScriptRoot
$ExePath    = Join-Path $ProjectDir 'CommandCodeQuota.exe'
$IconPath   = Join-Path $ProjectDir 'assets\command-code-quota.ico'
$MakeIcons  = Join-Path $PSScriptRoot 'make-icons.ps1'

if (-not (Test-Path -LiteralPath $ExePath)) {
    throw "找不到打包版入口: $ExePath。先运行 python tools\build_exe.py。"
}

if (-not $SkipIcons -or -not (Test-Path -LiteralPath $IconPath)) {
    & $MakeIcons
}

$Desktop    = [Environment]::GetFolderPath('Desktop')
$LinkPath   = Join-Path $Desktop ($Name + '.lnk')

$shell = New-Object -ComObject WScript.Shell
$link = $shell.CreateShortcut($LinkPath)
$link.TargetPath       = $ExePath
$link.Arguments        = ''
$link.WorkingDirectory = $ProjectDir
$link.IconLocation     = "$ExePath,0"
$link.Description      = 'Command Code Quota — Command Code GOAT 用量面板'
$link.WindowStyle      = 1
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
