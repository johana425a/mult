# Installing, starting and whole tasks, while another program has every new file open for a moment.
param([Parameter(Mandatory = $true)][string]$Setup, [int]$Hold = 300, [string]$Names = '')
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' LongPathsEnabled 0 -Type DWord
New-Item -ItemType Directory -Force C:\tmp\e2e | Out-Null
$root = 'D:\DeepSteam'
$holder = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSScriptRoot\hold.ps1`"", '-Folders', "`"D:\;$env:TEMP`"", '-Milliseconds', "$Hold") -PassThru -NoNewWindow
$null = $holder.Handle
Start-Sleep -Seconds 12
function Held { Get-Content C:\tmp\e2e\hold.log -Tail 1 | ForEach-Object { Write-Host "  holder: $_" } }
Held
$clock = Get-Date
$process = Start-Process -FilePath $Setup -ArgumentList @('--install-to', $root, '--no-launch') -PassThru -NoNewWindow -RedirectStandardOutput C:\tmp\e2e\setup.out.txt -RedirectStandardError C:\tmp\e2e\setup.err.txt
$null = $process.Handle
$process.WaitForExit()
$files = @(Get-ChildItem $root -Recurse -File -Force -ErrorAction SilentlyContinue)
Write-Host ("installed: exit {0}, {1:n0} s, {2} files, {3} unfinished" -f $process.ExitCode, ((Get-Date) - $clock).TotalSeconds, $files.Count, @($files | Where-Object { $_.Name -like '*.tmp' }).Count)
$files | Where-Object { $_.Name -like '*.tmp' } | Select-Object -First 5 | ForEach-Object { Write-Host "  unfinished: $($_.FullName)" }
Get-Content -LiteralPath C:\tmp\e2e\setup.out.txt, C:\tmp\e2e\setup.err.txt -Encoding UTF8 | Select-Object -Last 25 | ForEach-Object { Write-Host "  | $_" }
Held
if ($process.ExitCode) { Stop-Process -Id $holder.Id -Force; exit $process.ExitCode }
$python = Join-Path $root 'runtime\python\python.exe'
$run = Join-Path $PSScriptRoot 'run.py'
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
        Get-Content -LiteralPath C:\tmp\e2e\service.out.txt, C:\tmp\e2e\service.err.txt -Encoding UTF8 | Select-Object -First 90 | ForEach-Object { Write-Host "  | $_" }
        Get-ChildItem (Join-Path $root 'logs') -Filter *.log -ErrorAction SilentlyContinue | ForEach-Object {
            Write-Host "==== $($_.FullName)"; Get-Content -LiteralPath $_.FullName -Encoding UTF8 -Tail 40 | ForEach-Object { Write-Host "  | $_" }
        }
    }
    $script:Service = $process.ExitCode
}
function Tasks([string[]]$Arguments) { & $python -X utf8 -B $run $root @Arguments }
function Ask([string]$Address) {
    $times = foreach ($n in 1..5) {
        $clock = Get-Date
        try { $null = Invoke-WebRequest -UseBasicParsing -TimeoutSec 30 $Address; $said = 'ok' } catch { $said = $_.Exception.Message }
        '{0:n2} {1}' -f ((Get-Date) - $clock).TotalSeconds, $said
    }
    Write-Host "  $Address : $($times -join ' | ')"
}
$since = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss')
Service 'Start-DeepSteam.ps1'
foreach ($address in 'http://127.0.0.1:3791/api/status', 'http://127.0.0.1:8011/api/auth/status', 'http://127.0.0.1:8011/api/knowledge-bases/list', 'http://127.0.0.1:8011/api/sessions', 'http://127.0.0.1:3793/api/health', 'http://127.0.0.1:3796/health') { Ask $address }
Held
$worst = 1
if ($script:Service -eq 0) {
    Tasks connect
    Tasks (@('tasks') + @($Names.Split(' ') | Where-Object { $_ }))
    $worst = $LASTEXITCODE
}
Held
Tasks log, $since
Service 'Stop-DeepSteam.ps1'
Stop-Process -Id $holder.Id -Force
exit $worst
