# Whole tasks with a scripted model in the installed program, while another program has every new file open for a moment.
param([Parameter(Mandatory = $true)][string]$Setup, [int]$Hold = 300, [string]$Waits = '', [string]$Names = '')
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' LongPathsEnabled 0 -Type DWord
$source = (Resolve-Path "$PSScriptRoot\..\..\..").Path
$root = 'D:\DeepSteam'
$clock = Get-Date
$process = Start-Process -FilePath $Setup -ArgumentList @('--install-to', $root, '--no-launch') -PassThru
$null = $process.Handle
$process.WaitForExit()
Write-Host ("installed into {0}: exit {1}, {2:n0} s" -f $root, $process.ExitCode, ((Get-Date) - $clock).TotalSeconds)
$python = Join-Path $root 'runtime\python\python.exe'
$run = Join-Path $PSScriptRoot 'run.py'
New-Item -ItemType Directory -Force C:\tmp\e2e | Out-Null
Set-Location C:\tmp\e2e
if ($Waits) {
    foreach ($name in 'sitecustomize.py', 'patient_files.cjs', 'runtime_paths.py', 'harness_runtime.py', 'openmaic_runtime.py', 'render_runtime.py') {
        $old = Join-Path $root "scripts\$name"
        if (Test-Path $old) { git -C $source diff --no-index --stat -- $old (Join-Path $source "scripts\$name") }
        Copy-Item (Join-Path $source "scripts\$name") $old -Force
    }
    New-Item -ItemType Directory -Force (Join-Path $source 'runtime') | Out-Null
    New-Item -ItemType Junction -Path (Join-Path $source 'runtime\harness') -Target (Join-Path $root 'runtime\harness') | Out-Null
    $clock = Get-Date
    & (Join-Path $root 'runtime\node\node.exe') --test --test-reporter=spec (Join-Path $source 'tests\patient-files.test.mjs') 2>&1 | ForEach-Object { Write-Host "  node | $_" }
    Write-Host ("the check of the Node waits: exit {0}, {1:n0} s" -f $LASTEXITCODE, ((Get-Date) - $clock).TotalSeconds)
}
Write-Host "the program waits for such files: $(if ($Waits) { 'yes' } else { 'no, as in the installer' })"

function Service([string]$Name) {
    $clock = Get-Date
    $arguments = @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$root\installer\$Name`"", '-InstallRoot', "`"$root`"")
    if ($Name -like 'Start*') { $arguments += '-NoBrowser' }
    $process = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -PassThru -NoNewWindow -RedirectStandardOutput C:\tmp\e2e\service.out.txt -RedirectStandardError C:\tmp\e2e\service.err.txt
    $null = $process.Handle
    $process.WaitForExit()
    Write-Host ("{0}: exit {1}, {2:n0} s" -f $Name, $process.ExitCode, ((Get-Date) - $clock).TotalSeconds)
    if ($process.ExitCode -ne 0) {
        Get-Content -LiteralPath C:\tmp\e2e\service.out.txt, C:\tmp\e2e\service.err.txt -Encoding UTF8 | Select-Object -First 90 | ForEach-Object { Write-Host "  | $_" }
        Get-ChildItem (Join-Path $root 'logs') -Filter *.log -ErrorAction SilentlyContinue | ForEach-Object {
            Write-Host "==== $($_.FullName)"; Get-Content -LiteralPath $_.FullName -Encoding UTF8 -Tail 40 | ForEach-Object { Write-Host "  | $_" }
        }
    }
    $script:Service = $process.ExitCode
}
function Tasks([string[]]$Arguments) { & $python -X utf8 -B $run $root @Arguments }

$holder = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSScriptRoot\hold.ps1`"", '-Folders', "`"$root;$env:TEMP`"", '-Milliseconds', "$Hold") -PassThru -NoNewWindow
$null = $holder.Handle
Start-Sleep -Seconds 12
Get-Content C:\tmp\e2e\hold.log -Tail 3 | ForEach-Object { Write-Host "  holder: $_" }
$since = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
foreach ($try in 1..3) { Service 'Start-DeepSteam.ps1'; if ($script:Service -eq 0) { break } }
Get-Content C:\tmp\e2e\hold.log -Tail 1 | ForEach-Object { Write-Host "  holder: $_" }
$worst = 1
if ($script:Service -eq 0) {
    Tasks connect
    Tasks (@('tasks') + @($Names.Split(' ') | Where-Object { $_ }))
    $worst = $LASTEXITCODE
}
Get-Content C:\tmp\e2e\hold.log -Tail 1 | ForEach-Object { Write-Host "  holder: $_" }
Tasks log, $since
Service 'Stop-DeepSteam.ps1'
Stop-Process -Id $holder.Id -Force
exit $worst
