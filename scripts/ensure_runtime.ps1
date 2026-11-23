param(
    [string]$AppRoot = "E:\TEST\DeepSteam"
)

$ErrorActionPreference = 'Stop'
$python = Join-Path $AppRoot 'runtime\python\python.exe'
$portalStart = Join-Path $AppRoot 'scripts\portal_runtime.py'

function Test-Port([int]$Port) {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

if (Test-Port 3791 -and Test-Port 3796) {
    Write-Host 'runtime already up (3791/3796)'
    exit 0
}

Write-Host 'starting DeepSteam portal runtime'
& $python -I -B $portalStart start | Out-Host
Start-Sleep -Seconds 12

for ($i = 0; $i -lt 10; $i++) {
    if ((Test-Port 3791) -and (Test-Port 3796)) {
        Write-Host 'runtime up (3791/3796)'
        exit 0
    }
    Start-Sleep -Seconds 3
}

throw 'portal runtime did not open 3791/3796'
