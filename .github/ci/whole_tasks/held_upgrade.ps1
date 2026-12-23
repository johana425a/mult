# Upgrade test: install an older DeepSteam, give it learner data, install the new candidate
# beside it, open the new version once and check that the data came over and the older
# installation is unchanged. With -Interrupt the move is disturbed part-way (see
# upgrade_interrupt.py), the new version is used, closed and opened again, and nothing written
# in it may be missing afterwards. Windows PowerShell 5.1 compatible; ASCII only.
# No model credentials exist here; the saved connection key is a fixed fake.
param(
    [Parameter(Mandatory = $true)][string]$OldSetup,
    [Parameter(Mandatory = $true)][string]$NewSetup,
    [Parameter(Mandatory = $true)][string]$Work,
    [string]$OldRoot = 'D:\i\DeepSteam',
    [string]$NewRoot = 'D:\i\DeepSteam-new',
    [ValidateSet('', 'changed', 'killed', 'killed-twice')][string]$Interrupt = '',
    [int]$Hold = 300, [string]$Keep = '', [int]$Share = 3
)
$ErrorActionPreference = 'Stop'
$results = [ordered]@{}
$failed = $false
New-Item -ItemType Directory -Force -Path $Work | Out-Null
$ports = 3791, 3792, 3793, 3794, 3795, 3796, 8011
$here = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
New-Item -ItemType Directory -Force C:\tmp\e2e | Out-Null
$holdLog = 'C:\tmp\e2e\hold.log'
function Held { Get-Content $holdLog -Tail 1 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  holder: $_" } }
function Start-Holder([string]$Folders) {
    $arguments = @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSScriptRoot\hold.ps1`"", '-Folders', "`"$Folders`"", '-Milliseconds', "$Hold", '-Share', "$Share")
    if ($Keep) { $arguments += @('-Keep', "`"$Keep`"") }
    $script:holder = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -PassThru -NoNewWindow
    $null = $script:holder.Handle
    Start-Sleep -Seconds 12
    Held
}
function Stop-Holder { if ($script:holder) { Held; try { $script:holder.Kill() } catch { }; $script:holder = $null } }
function Show-App {
    Held
    $events = Join-Path $NewRoot 'logs\desktop\startup-events.jsonl'
    if (Test-Path -LiteralPath $events) { Get-Content -LiteralPath $events | Select-Object -Last 40 | ForEach-Object { Write-Host "  | $_" } }
    $journal = Join-Path $NewRoot 'data\.previous-install\journal.json'
    if (Test-Path -LiteralPath $journal) { Get-Content -LiteralPath $journal -Raw | Write-Host }
}
function Show-Warnings { Push-Location C:\tmp\e2e; try { & $newPython -X utf8 -B (Join-Path $PSScriptRoot 'run.py') $NewRoot log $script:since | Select-Object -Last 60 | ForEach-Object { Write-Host "  $_" } } catch { Write-Host $_ } finally { Pop-Location } }

function Step([string]$Name, [scriptblock]$Body, [switch]$Continue) {
    $started = Get-Date
    Write-Host "=== $Name"
    try {
        & $Body
        $results[$Name] = 'PASS'
        Write-Host ("=== {0}: PASS ({1:n1}s)" -f $Name, ((Get-Date) - $started).TotalSeconds)
    } catch {
        $results[$Name] = 'FAIL: ' + $_.Exception.Message
        Write-Host ("=== {0}: FAIL ({1:n1}s): {2}" -f $Name, ((Get-Date) - $started).TotalSeconds, $_.Exception.Message)
        $script:failed = $true
        if (-not $Continue) { throw }
    }
}

function Invoke-Logged([string]$File, [string[]]$Arguments, [string]$Label, [int]$TimeoutSeconds = 1800) {
    $out = Join-Path $Work ($Label + '.out.txt')
    $err = Join-Path $Work ($Label + '.err.txt')
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -PassThru -NoNewWindow `
        -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $process.Handle
    if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
        try { $process.Kill() } catch { }
        throw "$Label timed out after $TimeoutSeconds s"
    }
    $process.WaitForExit()
    if (Test-Path $out) { Get-Content -LiteralPath $out -Encoding UTF8 | Select-Object -Last 60 | ForEach-Object { Write-Host "  | $_" } }
    if (Test-Path $err) { Get-Content -LiteralPath $err -Encoding UTF8 | Select-Object -Last 30 | ForEach-Object { Write-Host "  ! $_" } }
    return $process.ExitCode
}

function Test-Up([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try { $client.Connect('127.0.0.1', $Port); return $true } catch { return $false } finally { $client.Close() }
}

function Stop-Install([string]$Root, [string]$Label) {
    $script = Join-Path $Root 'installer\Stop-DeepSteam.ps1'
    if (Test-Path -LiteralPath $script) {
        $null = Invoke-Logged 'powershell.exe' @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $script, '-InstallRoot', $Root) $Label 300
    }
    Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($Root + '\', [System.StringComparison]::OrdinalIgnoreCase) } |
        ForEach-Object { Write-Host "  stopping $($_.ProcessName) $($_.Id)"; try { $_.Kill() } catch { } }
    $deadline = (Get-Date).AddSeconds(60)
    while ((Get-Date) -lt $deadline -and @($ports | Where-Object { Test-Up $_ }).Count) { Start-Sleep -Seconds 2 }
    $left = @($ports | Where-Object { Test-Up $_ })
    if ($left.Count) { throw ('still listening: ' + ($left -join ', ')) }
}

function Get-MoveState {
    try { return (Get-Content -LiteralPath (Join-Path $NewRoot 'data\.previous-install\journal.json') -Raw | ConvertFrom-Json).state } catch { return '' }
}

function Open-NewDesktop {
    Start-Process -FilePath (Join-Path $NewRoot 'DeepSteam.exe') -WorkingDirectory $NewRoot | Out-Null
}

# Waits until the move has ended and the new version answers; returns the move's state.
function Wait-NewVersion {
    $journal = Join-Path $NewRoot 'data\.previous-install\journal.json'
    $deadline = (Get-Date).AddMinutes(20)
    $state = ''
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 5
        $state = Get-MoveState
        if (@('done', 'partial', 'skipped', 'none') -contains $state -and (Test-Up 3791) -and (Test-Up 8011)) { break }
    }
    Write-Host "  journal state: $state"
    if (Test-Path -LiteralPath $journal) { Get-Content -LiteralPath $journal -Raw | Write-Host }
    if (-not ((Test-Up 3791) -and (Test-Up 8011))) { throw "the new version did not finish starting (move state '$state')" }
    Start-Sleep -Seconds 20   # backend first-start work (workspace rebind) settles
    return $state
}

$oldPython = Join-Path $OldRoot 'runtime\python\python.exe'
$newPython = Join-Path $NewRoot 'runtime\python\python.exe'
try {
    Step 'install older version' {
        $code = Invoke-Logged $OldSetup @('--install-to', $OldRoot, '--no-launch') 'install-old' 3600
        if ($code -ne 0) { throw "older installer exit $code" }
        Get-Content -LiteralPath (Join-Path $OldRoot '.deepsteam-installed') | Write-Host
    }
    Step 'first start of the older version' {
        $script = Join-Path $OldRoot 'installer\Start-DeepSteam.ps1'
        $code = Invoke-Logged 'powershell.exe' @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $script, '-InstallRoot', $OldRoot, '-NoBrowser') 'start-old' 900
        if ($code -ne 0) { throw "older Start-DeepSteam.ps1 exit $code" }
        Stop-Install $OldRoot 'stop-old'
    }
    Step 'learner data in the older version' {
        $code = Invoke-Logged $oldPython @('-I', '-B', (Join-Path $here 'upgrade_seed.py'), $OldRoot, (Join-Path $Work 'expected.json')) 'seed' 300
        if ($code -ne 0) { throw "seed exit $code" }
        $code = Invoke-Logged $oldPython @('-I', '-B', (Join-Path $PSScriptRoot 'more_records.py'), 'seed', $OldRoot, (Join-Path $Work 'more.json')) 'seed-more' 300
        if ($code -ne 0) { throw "seed exit $code" }
        if ($Interrupt) {
            $code = Invoke-Logged $oldPython @('-I', '-B', (Join-Path $here 'upgrade_interrupt.py'), 'prepare', (Join-Path $Work 'expected.json')) 'prepare' 300
            if ($code -ne 0) { throw "prepare exit $code" }
        }
        $state = (Get-Content -LiteralPath (Join-Path $Work 'expected.json') -Raw | ConvertFrom-Json).state_root
        $code = Invoke-Logged $oldPython @('-I', '-B', (Join-Path $here 'upgrade_verify.py'), 'hash', $state, (Join-Path $Work 'before.json')) 'hash-old' 300
        if ($code -ne 0) { throw "hash exit $code" }
    }
    $script:since = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
    if (-not $Keep) { Start-Holder "D:\;$env:TEMP" }
    Step 'install new version beside it' {
        $code = Invoke-Logged $NewSetup @('--install-to', $NewRoot, '--no-launch') 'install-new' 3600
        if ($code -ne 0) { throw "new installer exit $code" }
        Get-Content -LiteralPath (Join-Path $NewRoot '.deepsteam-installed') | Write-Host
        if (Test-Path -LiteralPath (Join-Path $NewRoot 'data\.previous-install\journal.json')) { throw 'the installer must leave the move to the first launch' }
    }
    if ($Interrupt) {
        $helper = Join-Path $here 'upgrade_interrupt.py'
        $expectedFile = Join-Path $Work 'expected.json'
        Step "first launch, the move is interrupted ($Interrupt)" {
            $answer = Join-Path $Work 'interrupt.json'
            $disturb = Start-Process -FilePath $newPython -PassThru -NoNewWindow -ArgumentList @('-I', '-B', $helper, 'interrupt', $Interrupt, $NewRoot, $expectedFile, $answer) `
                -RedirectStandardOutput (Join-Path $Work 'interrupt.out.txt') -RedirectStandardError (Join-Path $Work 'interrupt.err.txt')
            $null = $disturb.Handle
            Start-Sleep -Seconds 3   # the helper watches before the move begins
            Open-NewDesktop
            if (-not $disturb.WaitForExit(1200 * 1000)) { try { $disturb.Kill() } catch { }; throw 'the helper did not end' }
            foreach ($log in 'interrupt.out.txt', 'interrupt.err.txt') { Get-Content -LiteralPath (Join-Path $Work $log) | ForEach-Object { Write-Host "  | $_" } }
            $seen = Get-Content -LiteralPath $answer -Raw | ConvertFrom-Json
            if ($seen.interrupted -lt $seen.wanted) { throw 'the move was not interrupted, so this run proves nothing' }
        }
        Step 'the new version is used and closed' {
            # Either the new version opens, or it stops with a message until the move can go on.
            $events = Join-Path $NewRoot 'logs\desktop\startup-events.jsonl'
            $deadline = (Get-Date).AddMinutes(10)
            $stopped = $false
            while ((Get-Date) -lt $deadline -and -not ((Test-Up 3791) -and (Test-Up 8011)) -and -not $stopped) {
                Start-Sleep -Seconds 2
                $stopped = (Test-Path -LiteralPath $events) -and (Select-String -LiteralPath $events -Pattern '"phase":"service_start"' -Quiet)
            }
            if (Test-Path -LiteralPath $events) { Get-Content -LiteralPath $events | ForEach-Object { Write-Host "  | $_" } }
            Write-Host ("  move state: {0}" -f (Get-MoveState))
            if ((Test-Up 3791) -and (Test-Up 8011)) {
                Start-Sleep -Seconds 20
                $code = Invoke-Logged $newPython @('-I', '-B', $helper, 'use', $NewRoot, $expectedFile) 'use' 300
                if ($code -ne 0) { throw "use exit $code" }
            } elseif ($stopped) {
                Write-Host '  the new version did not open: it waits until the move can go on'
            } else { throw 'the new version neither opened nor said why' }
            Stop-Install $NewRoot 'stop-first'
        }
        Step 'second launch' {
            Open-NewDesktop
            $state = Wait-NewVersion
            if (@('done', 'partial', 'skipped') -notcontains $state) { throw "the move did not end (state '$state')" }
        }
        Step 'data checks' {
            $code = Invoke-Logged $newPython @('-I', '-B', $helper, 'check', $NewRoot,
                $expectedFile, (Join-Path $Work 'before.json'), (Join-Path $Work 'upgrade-report.json')) 'verify' 300
            $more = Invoke-Logged $newPython @('-I', '-B', (Join-Path $PSScriptRoot 'more_records.py'), 'check', $OldRoot, $NewRoot, (Join-Path $Work 'more.json')) 'check-more' 300
            if ($code -ne 0 -or $more -ne 0) { throw "verify exit $code, more records $more" }
        } -Continue
    } elseif ($Keep) {
        $events = Join-Path $NewRoot 'logs\desktop\startup-events.jsonl'
        New-Item -ItemType Directory -Force (Join-Path $NewRoot 'data') | Out-Null
        Start-Holder "$NewRoot;$env:TEMP"
        foreach ($launch in 1..3) {
            Step "launch $launch, one file stays open: $Keep" {
                $clock = Get-Date
                $before = 0
                if (Test-Path -LiteralPath $events) { $before = @(Get-Content -LiteralPath $events).Count }
                Open-NewDesktop
                $deadline = (Get-Date).AddMinutes(12)
                $stopped = $false
                while ((Get-Date) -lt $deadline -and -not ((Test-Up 3791) -and (Test-Up 8011)) -and -not $stopped) {
                    Start-Sleep -Seconds 2
                    if (Test-Path -LiteralPath $events) {
                        $stopped = [bool](@(Get-Content -LiteralPath $events | Select-Object -Skip $before) | Where-Object { $_ -match '"phase":"service_start"' })
                    }
                }
                Write-Host ("  after {0:n0} s: opened {1}, stopped with a message {2}, move state '{3}'" -f ((Get-Date) - $clock).TotalSeconds, ((Test-Up 3791) -and (Test-Up 8011)), $stopped, (Get-MoveState))
                Start-Sleep -Seconds 10
                Show-App
                if ($launch -eq 2) { Stop-Holder }
                Stop-Install $NewRoot "stop-kept-$launch"
            } -Continue
        }
        Step 'data checks' {
            Open-NewDesktop
            $null = Wait-NewVersion
            $code = Invoke-Logged $newPython @('-I', '-B', (Join-Path $here 'upgrade_verify.py'), 'check', $NewRoot,
                (Join-Path $Work 'expected.json'), (Join-Path $Work 'before.json'), (Join-Path $Work 'upgrade-report.json')) 'verify' 300
            $more = Invoke-Logged $newPython @('-I', '-B', (Join-Path $PSScriptRoot 'more_records.py'), 'check', $OldRoot, $NewRoot, (Join-Path $Work 'more.json')) 'check-more' 300
            if ($code -ne 0 -or $more -ne 0) { throw "verify exit $code, more records $more" }
        } -Continue
    } else {
        Held
        Step 'first launch of the new desktop' {
            Open-NewDesktop
            $state = Wait-NewVersion
            Show-App
            if ($state -ne 'done') { throw "the move did not finish (state '$state')" }
        }
        Step 'data checks' {
            $code = Invoke-Logged $newPython @('-I', '-B', (Join-Path $here 'upgrade_verify.py'), 'check', $NewRoot,
                (Join-Path $Work 'expected.json'), (Join-Path $Work 'before.json'), (Join-Path $Work 'upgrade-report.json')) 'verify' 300
            $more = Invoke-Logged $newPython @('-I', '-B', (Join-Path $PSScriptRoot 'more_records.py'), 'check', $OldRoot, $NewRoot, (Join-Path $Work 'more.json')) 'check-more' 300
            if ($code -ne 0 -or $more -ne 0) { throw "verify exit $code, more records $more" }
        } -Continue
        # ADR 0025: the open window starts a service again when its process ends.
        Step 'a service that ends comes back' {
            $events = Join-Path $NewRoot 'logs\desktop\startup-events.jsonl'
            $deadline = (Get-Date).AddMinutes(3)
            while ((Get-Date) -lt $deadline -and -not ((Test-Path -LiteralPath $events) -and (Select-String -LiteralPath $events -Pattern '"page_loaded"' -Quiet))) { Start-Sleep -Seconds 2 }
            if (-not (Test-Path -LiteralPath $events)) { throw 'the desktop wrote no event log' }
            foreach ($port in 8011, 3791) {
                $before = (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction Stop | Select-Object -First 1).OwningProcess
                Stop-Process -Id $before -Force
                $ended = Get-Date
                $after = $null
                $url = if ($port -eq 8011) { 'http://127.0.0.1:8011/api/auth/status' } else { 'http://127.0.0.1:3791/api/status' }
                while (((Get-Date) - $ended).TotalSeconds -lt 180) {
                    Start-Sleep -Milliseconds 500
                    $after = (Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess
                    if ($after -and $after -ne $before) {
                        try { if ((Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200) { break } } catch { }
                    }
                    $after = $null
                }
                Get-Content -LiteralPath $events | Select-Object -Last 4 | ForEach-Object { Write-Host "  | $_" }
                if (-not $after) { throw "port $port did not come back" }
                Write-Host ("  port {0}: pid {1} ended, pid {2} answers after {3:n1}s" -f $port, $before, $after, ((Get-Date) - $ended).TotalSeconds)
                Start-Sleep -Seconds 10
            }
        } -Continue
    }
    Show-Warnings
} catch {
    $failed = $true
    Show-App
    try { Show-Warnings } catch { }
} finally {
    Stop-Holder
    foreach ($root in $NewRoot, $OldRoot) {
        try { Stop-Install $root ('stop-' + (Split-Path $root -Leaf)) } catch { Write-Host "  stop: $($_.Exception.Message)" }
    }
    $logs = Join-Path $Work 'installed-logs'
    New-Item -ItemType Directory -Force -Path $logs | Out-Null
    foreach ($root in $NewRoot, $OldRoot) {
        foreach ($folder in 'logs', 'reports', 'data\.previous-install') {
            $path = Join-Path $root $folder
            if (Test-Path -LiteralPath $path) {
                Get-ChildItem -LiteralPath $path -Recurse -File -Include *.log, *.json, *.jsonl, *.txt -ErrorAction SilentlyContinue |
                    Where-Object { $_.Length -lt 20MB } |
                    ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $logs ((Split-Path $root -Leaf) + '_' + ($folder -replace '[\\.]', '_') + '_' + $_.Name)) -Force }
            }
        }
    }
}

Write-Host ''
Write-Host '=== Upgrade test summary'
foreach ($name in $results.Keys) { Write-Host ("  {0,-40} {1}" -f $name, $results[$name]) }
$results | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Work 'upgrade-summary.json') -Encoding UTF8
if ($failed) { exit 1 }
exit 0
