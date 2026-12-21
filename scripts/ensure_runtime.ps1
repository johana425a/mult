param(
    [string]$AppRoot = $env:DEEPSTEAM_HOME
)

$ErrorActionPreference = 'Stop'
if ([string]::IsNullOrWhiteSpace($AppRoot)) { $AppRoot = Join-Path $PSScriptRoot '..' }
$AppRoot = (Resolve-Path -LiteralPath $AppRoot).ProviderPath
$python = Join-Path $AppRoot 'runtime\python\python.exe'
$portalRuntime = Join-Path $AppRoot 'scripts\portal_runtime.py'
$harnessRuntime = Join-Path $AppRoot 'scripts\harness_runtime.py'

function Test-Port([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

if (-not (Test-Port 3791)) {
    Write-Host 'starting portal (3791)'
    & $python -I -B $portalRuntime start-portal | Out-Host
}
if (-not (Test-Port 3796)) {
    Write-Host 'starting harness (3796)'
    & $python -I -B $harnessRuntime start | Out-Host
}

for ($i = 0; $i -lt 15; $i++) {
    if ((Test-Port 3791) -and (Test-Port 3796)) {
        Write-Host 'runtime up (3791/3796)'
        exit 0
    }
    Start-Sleep -Seconds 2
}

throw 'portal runtime did not open 3791/3796'
