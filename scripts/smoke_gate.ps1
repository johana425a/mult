# Fast pre-commit gate. Does not build or install the 1.5 GB package.
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\smoke_gate.ps1
#   powershell ... -File scripts\smoke_gate.ps1 -WithFrontend
param(
    [switch]$WithFrontend
)

$ErrorActionPreference = 'Stop'
$repo = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$app = 'E:\TEST\DeepSteam'
$python = Join-Path $app 'runtime\python\python.exe'
$node = Join-Path $app 'runtime\node\node.exe'
$web = 'E:\TEST\_ui\src\web'

if (-not (Test-Path $python)) { throw "missing python: $python" }

$changed = @(
    'upstream\DeepTutor\deeptutor\capabilities\mastery\tools.py',
    'upstream\DeepTutor\deeptutor\capabilities\mastery\loop.py',
    'upstream\DeepTutor\deeptutor\learning\models.py',
    'upstream\DeepTutor\deeptutor\learning\navigation.py',
    'upstream\DeepTutor\deeptutor\learning\question_card.py',
    'upstream\DeepTutor\deeptutor\learning\token_ab.py',
    'upstream\DeepTutor\deeptutor\services\mastery_hints.py',
    'upstream\DeepTutor\deeptutor\agents\loop\pipeline.py',
    'upstream\DeepTutor\deeptutor\api\routers\mastery_path.py'
)

Write-Host '1/5 py_compile'
$files = @()
foreach ($rel in $changed) {
    $path = Join-Path $repo $rel
    if (Test-Path $path) { $files += $path }
}
if ($files.Count -eq 0) { throw 'no backend files found' }
& $python -m py_compile @files
if ($LASTEXITCODE -ne 0) { throw 'py_compile failed' }

Write-Host '2/5 change guard'
& $python (Join-Path $repo 'scripts\change_guard.py') --staged
if ($LASTEXITCODE -ne 0) { throw 'change guard failed: add an ADR or allow-multi reason' }

Write-Host '3/5 source/mirror gate'
& $python (Join-Path $app 'scripts\verify_frontend_sync.py') --source-only
if ($LASTEXITCODE -ne 0) { throw 'frontend source gate failed' }

Write-Host '4/5 API smoke'
$api = 'http://127.0.0.1:8011'
$apiUp = $false
try {
    $null = Invoke-WebRequest -Uri "$api/api/app/version" -UseBasicParsing -TimeoutSec 5
    $apiUp = $true
} catch {
    $apiUp = $false
}
if ($apiUp) {
    & $python (Join-Path $repo 'tests\mvp\test_smoke.py')
    if ($LASTEXITCODE -ne 0) { throw 'MVP API smoke failed' }
} else {
    Write-Host '   skipped (backend not running)'
}

Write-Host '5/5 optional frontend checks'
if ($WithFrontend) {
    if (-not (Test-Path (Join-Path $web 'node_modules\vitest\vitest.mjs'))) {
        throw 'vitest not installed in _ui/src/web'
    }
    Push-Location $web
    try {
        & $node 'node_modules\vitest\vitest.mjs' run tests\mastery-review-start.spec.ts tests\mastery-explain.spec.ts
        if ($LASTEXITCODE -ne 0) { throw 'vitest failed' }
    } finally {
        Pop-Location
    }
} else {
    Write-Host '   skipped (use -WithFrontend)'
}

Write-Host 'SMOKE GATE PASS'
