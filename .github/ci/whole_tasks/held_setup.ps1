# The setup itself, while another program has every new file open for a moment.
param([Parameter(Mandatory = $true)][string]$Setup, [int]$Hold = 300)
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Set-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem' LongPathsEnabled 0 -Type DWord
New-Item -ItemType Directory -Force C:\tmp\e2e | Out-Null
$holder = Start-Process -FilePath 'powershell.exe' -ArgumentList @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSScriptRoot\hold.ps1`"", '-Folders', "`"D:\;$env:TEMP`"", '-Milliseconds', "$Hold") -PassThru -NoNewWindow
$null = $holder.Handle
Start-Sleep -Seconds 12
Get-Content C:\tmp\e2e\hold.log -Tail 3 | ForEach-Object { Write-Host "  holder: $_" }
$worst = 0
foreach ($root in 'D:\DeepSteam', 'D:\DeepSteam-again') {
    $clock = Get-Date
    $process = Start-Process -FilePath $Setup -ArgumentList @('--install-to', $root, '--no-launch') -PassThru -NoNewWindow -RedirectStandardOutput C:\tmp\e2e\setup.out.txt -RedirectStandardError C:\tmp\e2e\setup.err.txt
    $null = $process.Handle
    $process.WaitForExit()
    Write-Host ("{0}: exit {1}, {2:n0} s, {3} files" -f $root, $process.ExitCode, ((Get-Date) - $clock).TotalSeconds, @(Get-ChildItem $root -Recurse -File -Force -ErrorAction SilentlyContinue).Count)
    Get-Content -LiteralPath C:\tmp\e2e\setup.out.txt, C:\tmp\e2e\setup.err.txt -Encoding UTF8 | Select-Object -Last 25 | ForEach-Object { Write-Host "  | $_" }
    Get-Content C:\tmp\e2e\hold.log -Tail 1 | ForEach-Object { Write-Host "  holder: $_" }
    if ($process.ExitCode) { $worst = $process.ExitCode }
}
Stop-Process -Id $holder.Id -Force
exit $worst
