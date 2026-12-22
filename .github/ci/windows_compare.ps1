# Time two DeepSteam installers against each other on one runner (workflow input compare_run).
# Windows PowerShell 5.1 compatible; ASCII only. Speeds of hosted runners differ by a factor of
# two, so times of separate runs cannot show what a change to the payload did.
param(
    [Parameter(Mandatory = $true)][string]$Before,
    [Parameter(Mandatory = $true)][string]$After,
    [string]$InstallRoot = 'D:\i\DeepSteam',
    [int]$Rounds = 3
)
$ErrorActionPreference = 'Stop'
$rows = @()

function Measure-Process([string]$File, [string[]]$Arguments) {
    $watch = [System.Diagnostics.Stopwatch]::StartNew()
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -PassThru -NoNewWindow -RedirectStandardOutput 'D:\ci\compare.out.txt' -RedirectStandardError 'D:\ci\compare.err.txt'
    $null = $process.Handle   # keeps the handle open so ExitCode is available after exit
    $process.WaitForExit()
    if ($process.ExitCode -ne 0) {
        Get-Content -LiteralPath 'D:\ci\compare.out.txt', 'D:\ci\compare.err.txt' -Encoding UTF8 | Select-Object -Last 60 | Write-Host
        throw "$File exit $($process.ExitCode)"
    }
    return [math]::Round($watch.Elapsed.TotalSeconds, 1)
}

function Measure-Service([string]$Name, [string[]]$Extra = @()) {
    return Measure-Process 'powershell.exe' (@('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', (Join-Path $InstallRoot "installer\$Name"), '-InstallRoot', $InstallRoot) + $Extra)
}

# Both installers are read once first, so neither gains from being in the file cache.
foreach ($setup in $Before, $After) { Write-Host ("{0} {1}" -f (Get-FileHash -LiteralPath $setup).Hash, (Get-Item -LiteralPath $setup).Length) }
# Hosted runners switch Windows Defender's scanning off; home computers have it on.
try {
    $excluded = @((Get-MpPreference).ExclusionPath | Where-Object { $_ })
    if ($excluded.Count) { Remove-MpPreference -ExclusionPath $excluded }
    Set-MpPreference -DisableRealtimeMonitoring $false
    Start-Sleep -Seconds 10
} catch { Write-Host "Defender settings unchanged: $($_.Exception.Message)" }
Get-MpComputerStatus -ErrorAction SilentlyContinue | Select-Object RealTimeProtectionEnabled, AntivirusEnabled | Format-List | Out-String | Write-Host

foreach ($round in 1..$Rounds) {
    $order = if ($round % 2) { 'before', 'after' } else { 'after', 'before' }
    foreach ($name in $order) {
        $setup = if ($name -eq 'before') { $Before } else { $After }
        $row = [ordered]@{ Round = $round; Installer = $name }
        $row.Install = Measure-Process $setup @('--install-to', $InstallRoot, '--no-launch')
        $files = Get-ChildItem -LiteralPath $InstallRoot -Recurse -File -Force | Measure-Object -Property Length -Sum
        $row.Files = $files.Count
        $row.MB = [math]::Round($files.Sum / 1MB)
        $row.FirstStart = Measure-Service 'Start-DeepSteam.ps1' @('-NoBrowser')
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
foreach ($name in 'before', 'after') {
    $medians = foreach ($column in 'Install', 'FirstStart', 'Stop', 'SecondStart', 'Delete') {
        $values = @($rows | Where-Object { $_.Installer -eq $name } | ForEach-Object { $_.$column } | Sort-Object)
        "$column=$($values[[math]::Floor($values.Count / 2)])"
    }
    Write-Host "  ${name}: $($medians -join ' ')"
}
