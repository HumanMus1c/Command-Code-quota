<#
  Diagnostics only. This script STARTS NOTHING - it watches for short-lived console
  children being created (tasklist/git/cmd/… and the conhost.exe window that appears with
  them, which IS the flashing window) and records who spawned each one.

  It is self-correlating, so you do not have to time anything by hand:
    - it waits for Command Code to appear and logs  HOST-SEEN
    - it tails %LOCALAPPDATA%\CommandCodeQuota\mod.log and logs  CHAT-EVENT  for every
      line the carrier writes there (a new chat shows up as SLAVE / LOAD)
    - it re-scans process ids while running, so a host that starts later is still matched
  Read the file afterwards: whatever console spawn sits between two CHAT-EVENT lines is
  what happened while a chat was being created.

    powershell -NoProfile -ExecutionPolicy Bypass -File tools\trace_console_spawns.ps1
    … -Seconds 300            total budget (default)
    … -NoWait                 do not wait for Command Code to appear
    New-Item -ItemType File $env:TEMP\ccq-console-spawns.stop     # stop early

  Markers:  HOST-CHILD  = child of a running Command Code process
            OUR-SERVICE = child of our own --serve/--inject process
  ASCII on purpose: Windows PowerShell 5.1 reads .ps1 by code page, so non-ASCII text
  without a BOM arrives garbled.
#>
[CmdletBinding()]
param(
    [int]$Seconds = 300,
    [int]$WaitForHostSeconds = 120,
    [switch]$NoWait,
    [string]$OutFile = "",
    [string]$StopFile = "",
    [string]$ModLog = ""
)

$ErrorActionPreference = 'Continue'
if (-not $OutFile) { $OutFile = Join-Path $env:TEMP 'ccq-console-spawns.txt' }
if (-not $StopFile) { $StopFile = Join-Path $env:TEMP 'ccq-console-spawns.stop' }
if (-not $ModLog) { $ModLog = Join-Path $env:LOCALAPPDATA 'CommandCodeQuota\mod.log' }
Remove-Item $OutFile, $StopFile -ErrorAction SilentlyContinue

$watch = 'tasklist', 'netstat', 'git', 'cmd', 'sh', 'bash', 'python', 'pythonw', 'conhost', 'powershell', 'node', 'rg'
$seen = @{}
$hostPids = @{}
$ourPids = @{}
$deadline = (Get-Date).AddSeconds($Seconds)
$nextRescan = Get-Date
$nextSweep = Get-Date
$logOffset = 0

function Write-Line([string]$text) { $text | Add-Content $OutFile }

function Update-TrackedPids {
    # Re-scanned while running: the host is usually not up when this starts, and a
    # one-shot snapshot would then never mark its children.
    $ErrorActionPreference = 'Continue'
    foreach ($p in Get-CimInstance Win32_Process -ErrorAction SilentlyContinue) {
        if ($p.Name -like 'Command Code*') { $hostPids[[int]$p.ProcessId] = $true }
        # Match the running service, not any shell that merely mentions entry.py:
        # a diagnostic shell whose command line contains the path is not our service.
        if ($p.CommandLine -like '*entry.py*--serve*') { $ourPids[[int]$p.ProcessId] = $true }
    }
}

function Get-NewChatEvents([ref]$offset) {
    # The carrier's own log is the chat clock: one SLAVE line per new conversation.
    $ErrorActionPreference = 'Continue'
    if (-not (Test-Path -LiteralPath $ModLog)) { return }
    $size = (Get-Item -LiteralPath $ModLog).Length
    if ($size -le $offset.Value) { if ($size -lt $offset.Value) { $offset.Value = 0 } ; return }
    $stream = [System.IO.File]::Open($ModLog, 'Open', 'Read', 'ReadWrite')
    try {
        $stream.Seek($offset.Value, 'Begin') | Out-Null
        $reader = New-Object System.IO.StreamReader($stream)
        while (-not $reader.EndOfStream) {
            $line = $reader.ReadLine()
            if ($line -match 'SLAVE |LOAD |STOP |STAND-DOWN |PROMOTE |NAVIGATION |LOOP_STALL |TICK_SLOW |STAMP_SLOW ') {
                $body = $line -replace '^.*\] ', ''
            $tag = if ($body -match 'LOOP_STALL|TICK_SLOW|STAMP_SLOW') { 'CARRIER-SLOW' } else { 'CHAT-EVENT' }
            Write-Line ("{0}  {1}  {2}" -f (Get-Date -Format 'HH:mm:ss.fff'), $tag, $body)
            }
        }
        $offset.Value = $stream.Position
    } catch { } finally { $stream.Dispose() }
}

Update-TrackedPids
$logOffset = if (Test-Path -LiteralPath $ModLog) { (Get-Item -LiteralPath $ModLog).Length } else { 0 }
("start {0}  seconds={1}  host-pids=[{2}]  our-service-pids=[{3}]  modlog={4}" -f (Get-Date -Format 'HH:mm:ss'), $Seconds, (($hostPids.Keys | Sort-Object) -join ' '), (($ourPids.Keys | Sort-Object) -join ' '), $ModLog) | Add-Content $OutFile
Write-Host "Tracing console spawns for up to $Seconds s -> $OutFile"
Write-Host "This script starts nothing. Open Command Code and create a few chats; chat moments are marked CHAT-EVENT."

$waitUntil = (Get-Date).AddSeconds($WaitForHostSeconds)
while (-not $NoWait -and $hostPids.Count -eq 0 -and (Get-Date) -lt $waitUntil) {
    if (Test-Path $StopFile) { Write-Host "stop requested"; break }
    Start-Sleep -Milliseconds 500
    Update-TrackedPids
}
if ($hostPids.Count -gt 0) {
    Write-Line ("{0}  HOST-SEEN  pids=[{1}]" -f (Get-Date -Format 'HH:mm:ss.fff'), (($hostPids.Keys | Sort-Object) -join ' '))
    Write-Host ("Command Code is up (pids {0}) - now create the chats." -f (($hostPids.Keys | Sort-Object) -join ' '))
} else {
    Write-Line ("{0}  HOST-ABSENT  no Command Code process seen; nothing to attribute" -f (Get-Date -Format 'HH:mm:ss.fff'))
    Write-Host "Command Code never appeared - the log will only show background noise."
}

while ((Get-Date) -lt $deadline) {
    if (Test-Path $StopFile) { break }
    # Every ~200 ms, sweep ALL processes and report any whose parent is the host -
    # whatever it is called. A spawnSync that holds the main thread for seconds keeps
    # its child alive long enough to be caught here even though a fast one would not.
    if ((Get-Date) -ge $nextSweep) {
        $nextSweep = (Get-Date).AddMilliseconds(200)
        foreach ($p in Get-CimInstance Win32_Process -ErrorAction SilentlyContinue) {
            $id = [int]$p.ProcessId
            if ($seen.ContainsKey($id)) { continue }
            if (-not $hostPids.ContainsKey([int]$p.ParentProcessId)) { continue }
            $seen[$id] = $true
            $cmd = ($p.CommandLine -replace '\s+', ' ')
            if ($cmd.Length -gt 150) { $cmd = $cmd.Substring(0, 150) }
            Write-Line ("{0}  {1,-13} pid={2,-7} parent={3,-7} {4}  <== HOST-CHILD (any)" -f (Get-Date -Format 'HH:mm:ss.fff'), $p.Name, $id, $p.ParentProcessId, $cmd)
        }
    }
    foreach ($p in Get-Process -Name $watch -ErrorAction SilentlyContinue) {
        $id = [int]$p.Id
        if ($seen.ContainsKey($id)) { continue }
        $seen[$id] = $true
        $parentPid = 0
        $parentName = '?'
        $cmd = ''
        try {
            $ci = Get-CimInstance Win32_Process -Filter "ProcessId=$id" -ErrorAction SilentlyContinue
            if ($ci) {
                $parentPid = [int]$ci.ParentProcessId
                $cmd = ($ci.CommandLine -replace '\s+', ' ')
                $pp = Get-CimInstance Win32_Process -Filter "ProcessId=$parentPid" -ErrorAction SilentlyContinue
                if ($pp) { $parentName = $pp.Name }
            }
        } catch { }
        $mark = ''
        if ($hostPids.ContainsKey($parentPid)) { $mark = '  <== HOST-CHILD' }
        elseif ($ourPids.ContainsKey($parentPid)) { $mark = '  <== OUR-SERVICE' }
        if ($cmd.Length -gt 110) { $cmd = $cmd.Substring(0, 110) }
        Write-Line ("{0}  {1,-11} pid={2,-7} parent={3,-7} ({4}) {5}{6}" -f (Get-Date -Format 'HH:mm:ss.fff'), $p.ProcessName, $id, $parentPid, $parentName, $cmd, $mark)
    }
    Get-NewChatEvents ([ref]$logOffset)
    if ((Get-Date) -ge $nextRescan) { Update-TrackedPids; $nextRescan = (Get-Date).AddSeconds(2) }
    Start-Sleep -Milliseconds 50
}

Write-Line ("done  distinct={0}  host-pids=[{1}]" -f $seen.Count, (($hostPids.Keys | Sort-Object) -join ' '))
Write-Output "wrote $OutFile (distinct=$($seen.Count), chat-events=$((Select-String -Path $OutFile -Pattern 'CHAT-EVENT' -AllMatches | Measure-Object).Count))"
