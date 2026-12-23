# Whole tasks with a scripted model in the installed program, on a computer like a learner's:
# long paths are off and there is no second drive, so the setup's own folder is the long one.
param([Parameter(Mandatory = $true)][string]$Setup, [string]$Before = 'quiz report', [string]$After = '')
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' LongPathsEnabled 0 -Type DWord
Write-Host "LongPathsEnabled: $((Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem').LongPathsEnabled)"
$source = (Resolve-Path "$PSScriptRoot\..\..\..").Path
$root = Join-Path $env:LOCALAPPDATA 'Programs\DeepSteam'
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
    $extra = if ($Name -like 'Start*') { @('-NoBrowser') } else { @() }
    & powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $root "installer\$Name") -InstallRoot $root @extra
    Write-Host ("{0}: exit {1}, {2:n0} s" -f $Name, $LASTEXITCODE, ((Get-Date) - $clock).TotalSeconds)
}
function Tasks([string[]]$Arguments) { & $python -X utf8 -B $run $root @Arguments }

Service 'Start-DeepSteam.ps1'
Tasks connect
$since = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
if ($Before) {
    Write-Host '################ the program as the installer brought it'
    Tasks (@('tasks') + $Before.Split(' '))
    Tasks lengths
    Tasks log, $since
}
Service 'Stop-DeepSteam.ps1'
foreach ($name in @('scripts\sitecustomize.py')) { Copy-Item (Join-Path $source $name) (Join-Path $root $name) -Force }
foreach ($name in @('services\search\__init__.py', 'capabilities\audio_overview\pipeline.py', 'capabilities\audio_overview\capability.py')) {
    Copy-Item (Join-Path $source "upstream\DeepTutor\deeptutor\$name") (Join-Path $root "runtime\deeptutor-packages\deeptutor\$name") -Force
}
Service 'Start-DeepSteam.ps1'
$since = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
Write-Host '################ with the fix for long paths'
Tasks (@('tasks') + @($After.Split(' ') | Where-Object { $_ }))
$worst = $LASTEXITCODE
Tasks lengths
Tasks log, $since
Service 'Stop-DeepSteam.ps1'
exit $worst
