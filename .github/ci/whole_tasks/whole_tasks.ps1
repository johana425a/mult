# Whole tasks with a scripted model in the installed program, on a computer like a learner's:
# long paths are off and there is no second drive, so the setup's own folder is the long one.
param([Parameter(Mandatory = $true)][string]$Setup, [string]$Before = 'quiz report', [string]$After = '', [string]$Folder = '', [switch]$Scan)
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' LongPathsEnabled 0 -Type DWord
Write-Host "LongPathsEnabled: $((Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem').LongPathsEnabled)"
# Windows Defender looks at every file, as on a computer at home.
if ($Scan) {
    $excluded = @((Get-MpPreference).ExclusionPath | Where-Object { $_ })
    if ($excluded.Count) { Remove-MpPreference -ExclusionPath $excluded }
    Start-Sleep -Seconds 5
    Set-MpPreference -DisableRealtimeMonitoring $false
    Start-Sleep -Seconds 10
}
Write-Host "Defender looks at every file: $((Get-MpComputerStatus).RealTimeProtectionEnabled)"
$source = (Resolve-Path "$PSScriptRoot\..\..\..").Path
$root = if ($Folder) { $Folder } else { Join-Path $env:LOCALAPPDATA 'Programs\DeepSteam' }
New-Item -ItemType Directory -Force (Split-Path $root) | Out-Null
$clock = Get-Date
$process = Start-Process -FilePath $Setup -ArgumentList @('--install-to', "`"$root`"", '--no-launch') -PassThru
$null = $process.Handle
$process.WaitForExit()
Write-Host ("installed into {0} ({1} characters): exit {2}, {3:n0} s" -f $root, $root.Length, $process.ExitCode, ((Get-Date) - $clock).TotalSeconds)
$python = Join-Path $root 'runtime\python\python.exe'
$run = Join-Path $PSScriptRoot 'run.py'
New-Item -ItemType Directory -Force C:\tmp\e2e | Out-Null
Set-Location C:\tmp\e2e

function Service([string]$Name) {
    $clock = Get-Date
    $arguments = @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$root\installer\$Name`"", '-InstallRoot', "`"$root`"")
    if ($Name -like 'Start*') { $arguments += '-NoBrowser' }
    $process = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -PassThru -NoNewWindow -RedirectStandardOutput C:\tmp\e2e\service.out.txt -RedirectStandardError C:\tmp\e2e\service.err.txt
    $null = $process.Handle
    $process.WaitForExit()
    Write-Host ("{0}: exit {1}, {2:n0} s" -f $Name, $process.ExitCode, ((Get-Date) - $clock).TotalSeconds)
    if ($process.ExitCode -ne 0) {
        Get-Content -LiteralPath C:\tmp\e2e\service.out.txt, C:\tmp\e2e\service.err.txt -Encoding UTF8 | Select-Object -Last 80 | ForEach-Object { Write-Host "  | $_" }
        Get-ChildItem (Join-Path $root 'logs'), (Join-Path $root 'data\logs') -Filter *.log -ErrorAction SilentlyContinue | ForEach-Object {
            Write-Host "==== $($_.FullName)"; Get-Content -LiteralPath $_.FullName -Encoding UTF8 -Tail 25 | ForEach-Object { Write-Host "  | $_" }
        }
    }
    $script:Service = $process.ExitCode
}
function Tasks([string[]]$Arguments) { & $python -X utf8 -B $run $root @Arguments }

function Fixes {
    foreach ($name in @('scripts\sitecustomize.py', 'scripts\harness_runtime.py')) { Copy-Item (Join-Path $source $name) (Join-Path $root $name) -Force }
    foreach ($name in @('services\search\__init__.py', 'capabilities\audio_overview\pipeline.py', 'capabilities\audio_overview\capability.py')) {
        Copy-Item (Join-Path $source "upstream\DeepTutor\deeptutor\$name") (Join-Path $root "runtime\deeptutor-packages\deeptutor\$name") -Force
    }
}
# In a folder of one's own the installation of this package ends before its last step.
if ($Folder) { Fixes; $Before = '' }
Service 'Start-DeepSteam.ps1'
if ($script:Service -ne 0) { exit 1 }
Tasks connect
$since = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
if ($Before) {
    Write-Host '################ the program as the installer brought it'
    Tasks (@('tasks') + $Before.Split(' '))
    Tasks lengths
    Tasks log, $since
}
Service 'Stop-DeepSteam.ps1'
Fixes
Service 'Start-DeepSteam.ps1'
if ($script:Service -ne 0) { exit 1 }
$since = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
Write-Host '################ with the fix for long paths'
Tasks (@('tasks') + @($After.Split(' ') | Where-Object { $_ }))
$worst = $LASTEXITCODE
Tasks lengths
Tasks log, $since
Service 'Stop-DeepSteam.ps1'
exit $worst
