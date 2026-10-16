# Who spawns the "cmd /c watchman ... get-sockname" children the host shows at chat start?
# Two suspects on the same path: @parcel/watcher's native backend probe, and git (whose
# fsmonitor the host enables for every project root). Each suspect is run alone while every
# cmd.exe child is sampled with its parent's name, so the answer is a parent, not a guess.
#
#   powershell -ExecutionPolicy Bypass -File tools/probe_watchman_owner.ps1 [-Seconds 8]
#
# Read-only apart from a temp fixture directory, which is deleted at the end.

param(
    [int]$Seconds = 8,
    [string]$AppDir = 'D:\Program Files\Command Code\resources\app'
)

$ErrorActionPreference = 'Stop'
$base = Join-Path $env:TEMP 'ccq-watchman-owner'
$node = (Get-Command node.exe -ErrorAction Stop).Source
New-Item -ItemType Directory -Path $base -Force | Out-Null

# Every cmd.exe whose command line mentions watchman, tagged with the name of its parent.
# Results go to a file: returning an empty array from a PowerShell function unrolls to
# $null, and @($null).Count is 1 - which would read as "one hit" where there were none.
function Sample-WatchmanKids($Span, $OutFile) {
    $seen = @{}
    $deadline = (Get-Date).AddSeconds($Span)
    Remove-Item -Path $OutFile -Force -ErrorAction SilentlyContinue
    while ((Get-Date) -lt $deadline) {
        $kids = @(Get-CimInstance -Query "SELECT ProcessId, ParentProcessId, CommandLine FROM Win32_Process WHERE Name='cmd.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -and $_.CommandLine -match 'watchman' })
        foreach ($kid in $kids) {
            $key = "$($kid.ProcessId)"
            if ($seen.ContainsKey($key)) { continue }
            $seen[$key] = $true
            $parent = Get-CimInstance -Query "SELECT Name FROM Win32_Process WHERE ProcessId=$($kid.ParentProcessId)" -ErrorAction SilentlyContinue
            $name = if ($parent) { $parent.Name } else { '?' }
            Add-Content -Path $OutFile -Value ("{0}`t{1}" -f $name, $kid.CommandLine) -ErrorAction SilentlyContinue
        }
        Start-Sleep -Milliseconds 50
    }
    return (Test-Path -Path $OutFile)
}

function Report($Label, $OutFile) {
    $rows = @(Get-Content -Path $OutFile -ErrorAction SilentlyContinue)
    '{0,-20} watchman_children={1}' -f $Label, $rows.Count
    foreach ($group in ($rows | ForEach-Object { ($_ -split "`t")[0] } | Group-Object | Sort-Object -Property Count -Descending)) {
        "    parent={0} count={1}" -f $group.Name, $group.Count
    }
    if ($rows.Count -gt 0) { "    sample: {0}" -f $rows[0] }
}

# ---- suspect 1: the native watcher, eight subscriptions with the host's own ignore list ----
$subscriber = @'
const { createRequire } = require('node:module');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const watcher = createRequire(process.argv[2])('@parcel/watcher');
const IGNORED = ['.git', 'node_modules', 'dist', 'out', 'build', '.next', '.turbo', '.cache', 'coverage', '.DS_Store'];
const root = path.join(os.tmpdir(), 'ccq-watchman-owner', 'fixture');
fs.mkdirSync(path.join(root, 'src'), { recursive: true });
(async () => {
  // Delay so the sampler is definitely watching before the first subscription happens.
  await new Promise((r) => setTimeout(r, 3000));
  for (let i = 0; i < 8; i++) {
    const t = Date.now();
    const sub = await watcher.subscribe(root, () => {}, { ignore: IGNORED });
    console.log('subscribe ' + i + ' ms=' + (Date.now() - t));
    await sub.unsubscribe();
    await new Promise((r) => setTimeout(r, 400));
  }
})();
'@
$subscriberPath = Join-Path $base 'subscribe.cjs'
Set-Content -Path $subscriberPath -Value $subscriber -Encoding UTF8
$entry = Join-Path $AppDir 'out\main\index.js'
$watcherHits = Join-Path $base 'hits-watcher.txt'
$watcherLog = Join-Path $base 'subscribe.log'
$nodeProc = Start-Process -FilePath $node -ArgumentList @("`"$subscriberPath`"", "`"$entry`"") -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput $watcherLog -RedirectStandardError (Join-Path $base 'subscribe.err')
[void](Sample-WatchmanKids ($Seconds + 4) $watcherHits)
Report 'parcel/watcher' $watcherHits
$fromWatcher = (@(Get-Content -Path $watcherHits -ErrorAction SilentlyContinue)).Count
if (-not $nodeProc.HasExited) { Stop-Process -Id $nodeProc.Id -Force -ErrorAction SilentlyContinue }

# ---- suspect 2: git, in a repo where the host already set core.fsmonitor=true ----
$repoRoot = (Get-ChildItem -Path 'D:\Documents\GitHub' -Directory |
    Where-Object { Test-Path (Join-Path $_.FullName '.git\config') } |
    Select-Object -First 1).FullName
'git target: ' + $repoRoot + '  core.fsmonitor=' + (git -C $repoRoot config --local --get core.fsmonitor)
# Writing the loop to a file and using -File avoids scriptblock-to-string quoting entirely.
$gitScript = Join-Path $base 'git-loop.ps1'
Set-Content -Path $gitScript -Encoding UTF8 -Value @"
`$ErrorActionPreference = 'SilentlyContinue'
`$deadline = (Get-Date).AddSeconds($Seconds)
while ((Get-Date) -lt `$deadline) {
    git -C '$repoRoot' --no-optional-locks status --porcelain -uno | Out-Null
    git -C '$repoRoot' --version | Out-Null
    Start-Sleep -Milliseconds 200
}
"@
$gitProc = Start-Process -FilePath (Get-Command powershell.exe).Source `
    -ArgumentList @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$gitScript`"") -PassThru -WindowStyle Hidden
$gitHits = Join-Path $base 'hits-git.txt'
[void](Sample-WatchmanKids $Seconds $gitHits)
Report 'git status' $gitHits
$fromGit = (@(Get-Content -Path $gitHits -ErrorAction SilentlyContinue)).Count
if (-not $gitProc.HasExited) { Stop-Process -Id $gitProc.Id -Force -ErrorAction SilentlyContinue }

''
'subscribe timings from the watcher process:'
Get-Content -Path $watcherLog -ErrorAction SilentlyContinue | ForEach-Object { "    $_" }
# An empty log above means the replica never ran; without printing stderr the phases would
# silently measure nothing and the zeros would look like a result.
$watcherErr = Join-Path $base 'subscribe.err'
if (@(Get-Content -Path $watcherLog -ErrorAction SilentlyContinue).Count -eq 0) {
    '    (no stdout - stderr was:)'
    Get-Content -Path $watcherErr -ErrorAction SilentlyContinue | ForEach-Object { "      $_" }
}

Remove-Item -Path $base -Recurse -Force -ErrorAction SilentlyContinue

''
'verdict:'
$w = $fromWatcher
$g = $fromGit
if ($w -gt 0 -and $g -eq 0) { '  the probe is @parcel/watcher (native backend selection).' }
elseif ($g -gt 0 -and $w -eq 0) { '  the probe is git (fsmonitor / untracked-cache integration).' }
elseif ($g -gt 0 -and $w -gt 0) { '  both produce it.' }
else { '  neither produced a watchman child in these windows - the host probes elsewhere.' }
