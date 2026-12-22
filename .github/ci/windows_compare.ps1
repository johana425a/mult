# Time two DeepSteam installers against each other on one runner (workflow input compare_run).
# Windows PowerShell 5.1 compatible; ASCII only. Speeds of hosted runners differ by a factor of
# two, so times of separate runs cannot show what a change to the payload did. They also switch
# Windows Defender's scanning off, which home computers have on, so both are measured.
param(
    [Parameter(Mandatory = $true)][string]$Before,
    [Parameter(Mandatory = $true)][string]$After,
    [string]$InstallRoot = 'D:\i\DeepSteam',
    [int]$Rounds = 3,
    [int]$ScannedRounds = 1,
    [int]$InstallMinutes = 25,
    [int]$RecordSeconds = 600
)
$ErrorActionPreference = 'Stop'
$rows = @()
$stalled = $false

# Prints what the installer reports as it happens and, every minute, who is using the processor,
# how many files are in place and which are still being closed: a run that stalls must show where.
function Measure-Process([string]$File, [string[]]$Arguments, [int]$TimeoutMinutes = 40) {
    $out = 'D:\ci\compare.out.txt'; $err = 'D:\ci\compare.err.txt'; $shown = 0; $minute = 0
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -PassThru -NoNewWindow -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $process.Handle   # keeps the handle open so ExitCode is available after exit
    while (-not $process.WaitForExit(1000)) {
        if ($watch.Elapsed.TotalMinutes -lt $minute + 1) { continue }
        $minute = [math]::Floor($watch.Elapsed.TotalMinutes)
        $lines = @(Get-Content -LiteralPath $out -Encoding UTF8 -ErrorAction SilentlyContinue)
        $lines | Select-Object -Skip $shown | ForEach-Object { Write-Host "    | $_" }
        $shown = $lines.Count
        $busy = Get-CimInstance Win32_Process | Select-Object Name, @{ n = 'Seconds'; e = { ($_.KernelModeTime + $_.UserModeTime) / 1e7 } } |
            Sort-Object Seconds -Descending | Select-Object -First 6 | ForEach-Object { '{0} {1:n0}s' -f $_.Name, $_.Seconds }
        $present = @(cmd.exe /d /c "dir /s /b /a-d $InstallRoot 2>nul")
        $pending = @($present | Where-Object { $_ -match '\.deepsteam-[0-9a-f]{32}\.tmp$' } | ForEach-Object { $_.Substring($InstallRoot.Length + 1) -replace '\.deepsteam-[0-9a-f]{32}\.tmp$' })
        Write-Host ("    {0} min: {1} files; {2}" -f $minute, $present.Count, ($busy -join ', '))
        $pending | Select-Object -First 8 | ForEach-Object { Write-Host "      closing $_" }
        if ($minute -ge $TimeoutMinutes) { $process.Kill(); $process.WaitForExit(); return $null }
    }
    $seconds = [math]::Round($watch.Elapsed.TotalSeconds, 1)
    if ($process.ExitCode -ne 0) {
        Get-Content -LiteralPath $out, $err -Encoding UTF8 | Select-Object -Last 60 | Write-Host
        throw "$File exit $($process.ExitCode)"
    }
    return $seconds
}

# Defender's own account of the files it spent its time on, from the first minutes of a scanned
# installation and from the first start after it. It lists finished scans only; one that never ends shows as a file being closed.
function Start-ScanRecording([string]$Path, [int]$Seconds) {
    if (-not (Get-Command New-MpPerformanceRecording).Parameters.ContainsKey('Seconds')) { Write-Host '  This Defender cannot record its scans'; return $null }
    Remove-Item -LiteralPath $Path -Force -ErrorAction SilentlyContinue
    return Start-Process powershell.exe -PassThru -WindowStyle Hidden -ArgumentList '-NoLogo', '-NoProfile', '-NonInteractive', '-Command', "New-MpPerformanceRecording -RecordTo '$Path' -Seconds $Seconds"
}

function Show-ScanRecording($Recorder, [string]$Path) {
    if (-not $Recorder) { return }
    $Recorder.WaitForExit()
    if (-not (Test-Path -LiteralPath $Path)) { Write-Host '  Defender recorded nothing'; return }
    Get-MpPerformanceReport -Path $Path -Overview -TopFiles 20 -TopExtensions 12 -TopProcesses 5 -TopPaths 12 -TopPathsDepth 5 | Out-String -Width 220 | Write-Host
}

function Measure-Service([string]$Name, [string[]]$Extra = @()) {
    return Measure-Process 'powershell.exe' (@('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $InstallRoot "installer\$Name"), '-InstallRoot', $InstallRoot) + $Extra)
}

# Both installers are read once first, so neither gains from being in the file cache.
foreach ($setup in $Before, $After) { Write-Host ("{0} {1}" -f (Get-FileHash -LiteralPath $setup).Hash, (Get-Item -LiteralPath $setup).Length) }

function Set-Scanning([bool]$On) {
    if ($On) {
        $excluded = @((Get-MpPreference).ExclusionPath | Where-Object { $_ })
        if ($excluded.Count) { Remove-MpPreference -ExclusionPath $excluded }
        Start-Sleep -Seconds 5
    }
    Set-MpPreference -DisableRealtimeMonitoring (-not $On)
    Start-Sleep -Seconds 10
    $state = (Get-MpComputerStatus).RealTimeProtectionEnabled
    if ($state -ne $On) { throw "Windows Defender scanning is $state" }
}

$defender = Get-MpComputerStatus
Write-Host "Defender $($defender.AMProductVersion), engine $($defender.AMEngineVersion), signatures $($defender.AntivirusSignatureVersion)"

$plan = @(1..$ScannedRounds | ForEach-Object { @{ Round = $_; Scan = $true } }) + @(1..$Rounds | ForEach-Object { @{ Round = $_; Scan = $false } })
foreach ($step in $plan) {
    $round = $step.Round
    Set-Scanning $step.Scan
    # The first scanned installer teaches Defender about files both contain, so the new one goes first.
    $order = if (($round % 2) -eq [int]$step.Scan) { 'after', 'before' } else { 'before', 'after' }
    foreach ($name in $order) {
        $setup = if ($name -eq 'before') { $Before } else { $After }
        $row = [ordered]@{ Scan = $step.Scan; Round = $round; Installer = $name }
        Write-Host "  $name, scanning $($step.Scan), round $round"
        $recorder = if ($step.Scan) { Start-ScanRecording 'D:\ci\scans.etl' $RecordSeconds }
        $row.Install = Measure-Process $setup @('--install-to', $InstallRoot, '--no-launch') $InstallMinutes
        Show-ScanRecording $recorder 'D:\ci\scans.etl'
        if ($null -eq $row.Install) {
            Write-Host "  $name did not end within $InstallMinutes minutes"
            $stalled = $true
            Set-Scanning $false
            cmd.exe /d /c rmdir /s /q $InstallRoot
            Set-Scanning $step.Scan
            continue
        }
        $files = Get-ChildItem -LiteralPath $InstallRoot -Recurse -File -Force | Measure-Object -Property Length -Sum
        $row.Files = $files.Count
        $row.MB = [math]::Round($files.Sum / 1MB)
        $recorder = if ($step.Scan) { Start-ScanRecording 'D:\ci\scans.etl' 90 }
        $row.FirstStart = Measure-Service 'Start-DeepSteam.ps1' @('-NoBrowser')
        if ($step.Scan) { Get-Content -LiteralPath 'D:\ci\compare.out.txt' -Encoding UTF8 | Select-Object -Last 40 | ForEach-Object { Write-Host "    | $_" } }
        Show-ScanRecording $recorder 'D:\ci\scans.etl'
        $row.Stop = Measure-Service 'Stop-DeepSteam.ps1'
        $row.SecondStart = Measure-Service 'Start-DeepSteam.ps1' @('-NoBrowser')
        $null = Measure-Service 'Stop-DeepSteam.ps1'
        # Removed by hand, not uninstalled: the next installation must find no earlier one to migrate.
        Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall' -ErrorAction SilentlyContinue |
            Where-Object { (Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue).InstallLocation -eq $InstallRoot } | Remove-Item -Recurse -Force
        $watch = [System.Diagnostics.Stopwatch]::StartNew()
        cmd.exe /d /c rmdir /s /q $InstallRoot
        if (Test-Path -LiteralPath $InstallRoot) { throw "$InstallRoot could not be removed" }
        $row.Delete = [math]::Round($watch.Elapsed.TotalSeconds, 1)
        Write-Host (($row.Keys | ForEach-Object { "$_=$($row[$_])" }) -join ' ')
        $rows += [pscustomobject]$row
    }
}

Write-Host 'Median seconds'
foreach ($scan in $true, $false) {
    foreach ($name in 'before', 'after') {
        $medians = foreach ($column in 'Install', 'FirstStart', 'Stop', 'SecondStart', 'Delete') {
            $values = @($rows | Where-Object { $_.Scan -eq $scan -and $_.Installer -eq $name } | ForEach-Object { $_.$column } | Sort-Object)
            if ($values.Count) { "$column=$($values[[math]::Floor($values.Count / 2)])" }
        }
        Write-Host "  scanning ${scan}, ${name}: $($medians -join ' ')"
    }
}
if ($stalled) { throw 'An installation did not end in time' }
