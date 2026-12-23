# Windows PowerShell 5.1. See README.md for prerequisites and exit codes.
[CmdletBinding()]
param(
    [Parameter(Mandatory=$true)][string] $InstallRoot,
    [ValidatePattern('^[A-Za-z]$')][string] $ScratchDrive
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT') { throw 'Windows is required.' }
$root = Get-Item -LiteralPath $InstallRoot -Force
if (!$root.PSIsContainer -or $root.FullName -notmatch '^[A-Za-z]:\\.+') {
    throw 'Specify the absolute path to an installed copy of DeepSteam.'
}
$python = Join-Path $root.FullName 'runtime\python\python.exe'
foreach ($file in @($python, (Join-Path $root.FullName '.deepsteam-uninstall-manifest'))) {
    $item = Get-Item -Force -LiteralPath $file
    if ($item.PSIsContainer) { throw 'Missing installed file.' }
    while ($null -ne $item) {
        if ($item.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
            throw 'The installation must not contain links.'
        }
        if ($item.PSIsContainer) { $item = $item.Parent } else { $item = $item.Directory }
    }
}
if (!$ScratchDrive) { $ScratchDrive = $root.FullName.Substring(0,1) }
& $python -I -B -X utf8 (Join-Path $PSScriptRoot 'runner.py') $root.FullName $ScratchDrive
exit $LASTEXITCODE
