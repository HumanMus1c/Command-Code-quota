<#
  Diagnostics only: watch for short-lived console children being created, and say who
  spawned them. Read-only - it registers no system consumer (that needs elevation), just
  polls process creation at ~50 ms, so a child alive longer than that is caught together
  with the conhost.exe window that appears with it (conhost IS the flashing window).

  Run it right before opening a chat, then read the output file:

    powershell -NoProfile -ExecutionPolicy Bypass -File tools\trace_console_spawns.ps1
    powershell -NoProfile -ExecutionPolicy Bypass -File tools\trace_console_spawns.ps1 -Seconds 60

  Stop it early from another shell:  New-Item -ItemType File $env:TEMP\ccq-console-spawns.stop

  Markers:  HOST-CHILD  = spawned by a running Command Code process
            OUR-SERVICE = spawned by our own --serve/--inject process
  ASCII on purpose: Windows PowerShell 5.1 reads .ps1 by code page, so non-ASCII text
  without a BOM arrives garbled.
#>
[CmdletBinding()]
param(
    [int]$Seconds = 90,
    [string]$OutFile = "",
    [string]$StopFile = ""
)

$ErrorActionPreference = 'Continue'
if (-not $OutFile) { $OutFile = Join-Path $env:TEMP 'ccq-console-spawns.txt' }
if (-not $StopFile) { $StopFile = Join-Path $env:TEMP 'ccq-console-spawns.stop' }
Remove-Item $OutFile, $StopFile -ErrorAction SilentlyContinue

$watch = 'tasklist', 'netstat', 'git', 'cmd', 'sh', 'bash', 'python', 'pythonw', 'conhost', 'powershell', 'node'
$deadline = (Get-Date).AddSeconds($Seconds)
$seen = @{}
$hostPids = @{}
$ourPids = @{}

foreach ($p in Get-CimInstance Win32_Process -ErrorAction SilentlyContinue) {
    if ($p.Name -like 'Command Code*') { $hostPids[[int]$p.ProcessId] = $true }
    if ($p.CommandLine -like '*entry.py*') { $ourPids[[int]$p.ProcessId] = $true }
}
("start {0}  seconds={1}  host-pids=[{2}]  our-service-pids=[{3}]" -f (Get-Date -Format 'HH:mm:ss'), $Seconds, (($hostPids.Keys | Sort-Object) -join ' '), (($ourPids.Keys | Sort-Object) -join ' ')) | Add-Content $OutFile

while ((Get-Date) -lt $deadline) {
    if (Test-Path $StopFile) { break }
    foreach ($p in Get-Process -Name $watch -ErrorAction SilentlyContinue) {
        $id = [int]$p.Id
        if ($seen.ContainsKey($id)) { continue }
        $seen[$id] = $true
        $parentPid = 0
        $parentName = '?'
        $line = ''
        try {
            $ci = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -ErrorAction SilentlyContinue
            if ($ci) {
                $parentPid = [int]$ci.ParentProcessId
                $line = ($ci.CommandLine -replace '\s+', ' ')
                $pp = Get-CimInstance Win32_Process -Filter "ProcessId=$parentPid" -ErrorAction SilentlyContinue
                if ($pp) { $parentName = $pp.Name }
            }
        } catch { }
        $mark = ''
        if ($hostPids.ContainsKey($parentPid)) { $mark = '  <== HOST-CHILD' }
        elseif ($ourPids.ContainsKey($parentPid)) { $mark = '  <== OUR-SERVICE' }
        if ($line.Length -gt 110) { $line = $line.Substring(0, 110) }
        ("{0}  {1,-11} pid={2,-7} parent={3,-7} ({4}) {5}{6}" -f (Get-Date -Format 'HH:mm:ss.fff'), $p.ProcessName, $id, $parentPid, $parentName, $line, $mark) | Add-Content $OutFile
    }
    Start-Sleep -Milliseconds 50
}

$byName = $seen.Count
("done  distinct=$byName") | Add-Content $OutFile
Write-Output "wrote $OutFile (distinct=$byName)"
