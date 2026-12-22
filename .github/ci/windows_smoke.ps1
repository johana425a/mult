# Install, check, start, probe, stop and uninstall a DeepSteam candidate on a clean runner.
# Windows PowerShell 5.1 compatible; ASCII only (non-ASCII UI names are built from code points).
# No model credentials exist here: chat is not exercised. feature_probe.py uses the other
# features, and payload_trace.py checks that they open no file the build leaves out (ADR 0027).
param(
    [Parameter(Mandatory = $true)][string]$Setup,
    [Parameter(Mandatory = $true)][string]$Work,
    [string]$InstallRoot = 'D:\i\DeepSteam'
)
$ErrorActionPreference = 'Stop'
$results = [ordered]@{}
New-Item -ItemType Directory -Force -Path $Work | Out-Null

function Step([string]$Name, [scriptblock]$Body, [switch]$Continue) {
    $started = Get-Date
    Write-Host "=== $Name"
    try {
        & $Body
        $results[$Name] = 'PASS'
        Write-Host ("=== {0}: PASS ({1:n1}s)" -f $Name, ((Get-Date) - $started).TotalSeconds)
    } catch {
        $results[$Name] = 'FAIL: ' + $_.Exception.Message
        Write-Host ("=== {0}: FAIL ({1:n1}s): {2}" -f $Name, ((Get-Date) - $started).TotalSeconds, $_.Exception.Message)
        $script:failed = $true
        if (-not $Continue) { throw }
    }
}

function Invoke-Logged([string]$File, [string[]]$Arguments, [string]$Label, [int]$TimeoutSeconds = 1800) {
    $out = Join-Path $Work ($Label + '.out.txt')
    $err = Join-Path $Work ($Label + '.err.txt')
    $process = Start-Process -FilePath $File -ArgumentList $Arguments -PassThru -NoNewWindow `
        -RedirectStandardOutput $out -RedirectStandardError $err
    $null = $process.Handle   # keeps the handle open so ExitCode is available after exit
    if (-not $process.WaitForExit($TimeoutSeconds * 1000)) {
        try { $process.Kill() } catch { }
        throw "$Label timed out after $TimeoutSeconds s"
    }
    $process.WaitForExit()
    if (Test-Path $out) { Get-Content -LiteralPath $out -Encoding UTF8 | Select-Object -Last 80 | ForEach-Object { Write-Host "  | $_" } }
    if (Test-Path $err) { Get-Content -LiteralPath $err -Encoding UTF8 | Select-Object -Last 40 | ForEach-Object { Write-Host "  ! $_" } }
    return $process.ExitCode
}

function Get-Http([string]$Url) {
    $request = [System.Net.HttpWebRequest]::Create($Url)
    $request.Proxy = $null
    $request.Timeout = 20000
    $request.AllowAutoRedirect = $false
    try { $response = $request.GetResponse() } catch [System.Net.WebException] {
        if ($_.Exception.Response) { $response = $_.Exception.Response } else { throw }
    }
    $reader = New-Object System.IO.StreamReader($response.GetResponseStream())
    $body = $reader.ReadToEnd(); $reader.Close()
    $code = [int]$response.StatusCode; $response.Close()
    return @{ Code = $code; Body = $body }
}

$python = Join-Path $InstallRoot 'runtime\python\python.exe'
$ports = 3791, 3792, 3793, 3794, 3796, 8011
$failed = $false

function Invoke-Service([string]$Name, [string]$Label, [string[]]$Extra = @()) {
    $script = Join-Path $InstallRoot "installer\$Name"
    $code = Invoke-Logged 'powershell.exe' (@('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $script, '-InstallRoot', $InstallRoot) + $Extra) $Label 600
    if ($code -ne 0) { throw "$Name exit $code" }
}

try {
    Step 'self-test' {
        $report = Join-Path $Work 'self-test.txt'
        $code = Invoke-Logged $Setup @('--self-test', $report) 'self-test' 900
        $text = Get-Content -LiteralPath $report -Raw -Encoding UTF8
        Write-Host "  $text"
        if ($code -ne 0 -or -not $text.StartsWith('PASS')) { throw "self-test exit $code" }
    }
    Step 'install' {
        if (Test-Path -LiteralPath $InstallRoot) { throw "Install root already exists: $InstallRoot" }
        New-Item -ItemType Directory -Force -Path (Split-Path $InstallRoot) | Out-Null
        $code = Invoke-Logged $Setup @('--install-to', $InstallRoot, '--no-launch') 'install' 3600
        if ($code -ne 0) { throw "installer exit $code" }
        foreach ($name in '.deepsteam-installed', 'DeepSteam.exe', 'Uninstall-DeepSteam.exe', 'reports\installed-runtime-check.json') {
            if (-not (Test-Path -LiteralPath (Join-Path $InstallRoot $name))) { throw "missing after install: $name" }
        }
        Get-Content -LiteralPath (Join-Path $InstallRoot 'reports\installed-runtime-check.json') -Raw | Write-Host
    }
    Step 'signatures' {
        # A signed installer must leave the launcher, the uninstaller and the desktop shell signed.
        # The throwaway test certificate is trusted only on the build runner, so here the
        # signer is compared by thumbprint and only a public certificate must read Valid.
        $setupSignature = Get-AuthenticodeSignature -LiteralPath $Setup
        Write-Host "  installer: $($setupSignature.Status) $($setupSignature.SignerCertificate.Subject)"
        if ($setupSignature.Status -eq 'HashMismatch') { throw 'installer signature does not match its contents' }
        if ($setupSignature.Status -ne 'NotSigned') {
            $expected = $setupSignature.SignerCertificate.Thumbprint
            foreach ($name in 'DeepSteam.exe', 'Uninstall-DeepSteam.exe', 'runtime\desktop\DeepSteam Desktop.exe') {
                $signature = Get-AuthenticodeSignature -LiteralPath (Join-Path $InstallRoot $name)
                Write-Host "  ${name}: $($signature.Status) $($signature.SignerCertificate.Subject)"
                if ($signature.Status -eq 'NotSigned' -or $signature.Status -eq 'HashMismatch') { throw "$name is not validly signed" }
                if ($name -ne 'runtime\desktop\DeepSteam Desktop.exe' -and $signature.SignerCertificate.Thumbprint -ne $expected) {
                    throw "$name is signed by another certificate"
                }
                if ($setupSignature.Status -eq 'Valid' -and $signature.Status -ne 'Valid') { throw "${name}: $($signature.Status)" }
            }
        }
    }
    Step 'installed-self-check' {
        $report = Join-Path $Work 'competition-self-check.json'
        $code = Invoke-Logged $python @('-I', '-B', (Join-Path $InstallRoot 'installer\competition_self_check.py'), '--app', $InstallRoot, '--report', $report) 'installed-self-check' 1200
        if (Test-Path $report) { Get-Content -LiteralPath $report -Raw | Write-Host }
        if ($code -ne 0) { throw "competition_self_check exit $code" }
    } -Continue
    Step 'trace-mark' {
        $code = Invoke-Logged 'fsutil.exe' @('behavior', 'set', 'disablelastaccess', '0') 'last-access' 60
        if ($code -ne 0) { throw "fsutil exit $code" }
        $code = Invoke-Logged $python @('-I', '-B', (Join-Path $PSScriptRoot 'payload_trace.py'), 'mark', '--app', $InstallRoot) 'trace-mark' 600
        if ($code -ne 0) { throw "payload_trace.py mark exit $code" }
    } -Continue
    Step 'start' { Invoke-Service 'Start-DeepSteam.ps1' 'start' @('-NoBrowser') } -Continue
    Step 'health' {
        $checks = [ordered]@{
            'portal status'   = 'http://127.0.0.1:3791/api/status'
            'DeepTutor API'   = 'http://127.0.0.1:8011/api/auth/status'
            'DeepTutor UI'    = 'http://127.0.0.1:3792/chat'
            'OpenMAIC'        = 'http://127.0.0.1:3793/api/health'
            'renderer'        = 'http://127.0.0.1:3794/health'
            'Harness'         = 'http://127.0.0.1:3796/health'
        }
        $bad = @()
        foreach ($name in $checks.Keys) {
            try {
                $answer = Get-Http $checks[$name]
                $snippet = $answer.Body
                if ($snippet.Length -gt 300) { $snippet = $snippet.Substring(0, 300) + '...' }
                Write-Host ("  {0,-14} {1} {2}" -f $name, $answer.Code, ($snippet -replace '\s+', ' '))
                if ($answer.Code -ne 200) { $bad += $name }
            } catch {
                Write-Host ("  {0,-14} ERROR {1}" -f $name, $_.Exception.Message)
                $bad += $name
            }
        }
        $code = Invoke-Logged $python @('-I', '-B', (Join-Path $InstallRoot 'scripts\portal_runtime.py'), 'status') 'portal-status' 120
        $listeners = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $ports -contains $_.LocalPort }
        $listeners | ForEach-Object { Write-Host ("  listen {0}:{1} pid {2}" -f $_.LocalAddress, $_.LocalPort, $_.OwningProcess) }
        if (@($listeners | Where-Object { $_.LocalAddress -notin @('127.0.0.1', '::1') }).Count) { throw 'A service listens beyond loopback' }
        if ($bad.Count) { throw ('unhealthy: ' + ($bad -join ', ')) }
    } -Continue
    # A user stops and starts DeepSteam every day; the second start has warm file caches.
    Step 'stop-again' { Invoke-Service 'Stop-DeepSteam.ps1' 'stop-again' } -Continue
    Step 'start-again' { Invoke-Service 'Start-DeepSteam.ps1' 'start-again' @('-NoBrowser') } -Continue
    Step 'features' {
        $code = Invoke-Logged $python @('-I', '-B', (Join-Path $PSScriptRoot 'feature_probe.py'), '--app', $InstallRoot, '--work', (Join-Path $Work 'features')) 'features' 1500
        if ($code -ne 0) { throw "feature_probe.py exit $code" }
    } -Continue
    Step 'trace-report' {
        $code = Invoke-Logged $python @('-I', '-B', (Join-Path $PSScriptRoot 'payload_trace.py'), 'report', '--app', $InstallRoot, '--out', (Join-Path $Work 'opened-files.txt')) 'trace-report' 600
        if ($code -ne 0) { throw "payload_trace.py report exit $code" }
    } -Continue
} catch {
    $failed = $true
} finally {
    if (Test-Path -LiteralPath $python) {
        Write-Host '=== stop (always attempted after a start)'
        try {
            $script = Join-Path $InstallRoot 'installer\Stop-DeepSteam.ps1'
            $code = Invoke-Logged 'powershell.exe' @('-NoLogo', '-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-File', $script, '-InstallRoot', $InstallRoot) 'stop' 300
            Start-Sleep -Seconds 3
            $left = @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $ports -contains $_.LocalPort })
            $left | ForEach-Object { Write-Host ("  still listening {0}:{1} pid {2}" -f $_.LocalAddress, $_.LocalPort, $_.OwningProcess) }
            if ($code -ne 0 -or $left.Count) { $results['stop'] = "FAIL: exit $code, listeners $($left.Count)"; $failed = $true }
            else { $results['stop'] = 'PASS' }
        } catch { $results['stop'] = 'FAIL: ' + $_.Exception.Message; $failed = $true }
        $logs = Join-Path $Work 'installed-logs'
        New-Item -ItemType Directory -Force -Path $logs | Out-Null
        foreach ($folder in 'logs', 'reports', 'runtime\render-service\.local') {
            $path = Join-Path $InstallRoot $folder
            if (Test-Path -LiteralPath $path) {
                Get-ChildItem -LiteralPath $path -Recurse -File -Include *.log, *.json, *.jsonl, *.txt -ErrorAction SilentlyContinue |
                    Where-Object { $_.Length -lt 20MB } |
                    ForEach-Object { Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $logs (($folder -replace '[\\.]', '_') + '_' + $_.Name)) -Force }
            }
        }
    }
}

if (Test-Path -LiteralPath (Join-Path $InstallRoot 'Uninstall-DeepSteam.exe')) {
    try {
        Step 'uninstall' {
            # The window's owner-drawn footer is not exposed to UI Automation, so the
            # real button is located by its window class and text and clicked with
            # BM_CLICK, exactly as a mouse click would raise its Click event.
            Add-Type -TypeDefinition @"
using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class SmokeWin32 {
    public delegate bool EnumProc(IntPtr hwnd, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindowW(string cls, string title);
    [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, EnumProc proc, IntPtr lParam);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowTextW(IntPtr hwnd, StringBuilder text, int max);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassNameW(IntPtr hwnd, StringBuilder text, int max);
    [DllImport("user32.dll")] public static extern IntPtr SendMessageW(IntPtr hwnd, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] public static extern bool IsWindowEnabled(IntPtr hwnd);
    public static IntPtr Find(string title) { return FindWindowW(null, title); }   // PowerShell turns $null into ""
    public static string Text(IntPtr h) { var b = new StringBuilder(512); GetWindowTextW(h, b, b.Capacity); return b.ToString(); }
    public static string Class(IntPtr h) { var b = new StringBuilder(256); GetClassNameW(h, b, b.Capacity); return b.ToString(); }
    public static List<IntPtr> Buttons(IntPtr top) {
        var list = new List<IntPtr>();
        EnumChildWindows(top, (h, l) => { if (Class(h).IndexOf("BUTTON", StringComparison.OrdinalIgnoreCase) >= 0) list.Add(h); return true; }, IntPtr.Zero);
        return list;
    }
}
"@
            # The uninstaller follows the Windows display language; pin English so
            # the texts below match on any runner (installer/locales/en.json).
            $uninstallTitle = 'Uninstall DeepSteam'   # window title and button text
            $closeText = 'Close'                      # button text after removal
            $retryText = 'Retry uninstall'
            $env:DEEPSTEAM_LANGUAGE = 'en'
            Start-Process -FilePath (Join-Path $InstallRoot 'Uninstall-DeepSteam.exe') | Out-Null
            Remove-Item Env:\DEEPSTEAM_LANGUAGE
            $window = [IntPtr]::Zero
            $deadline = (Get-Date).AddSeconds(90)
            while ($window -eq [IntPtr]::Zero -and (Get-Date) -lt $deadline) {
                Start-Sleep -Milliseconds 500
                $window = [SmokeWin32]::Find($uninstallTitle)
            }
            if ($window -eq [IntPtr]::Zero) { throw 'Uninstall window did not appear' }
            $button = [IntPtr]::Zero
            $deadline = (Get-Date).AddSeconds(30)
            while ($button -eq [IntPtr]::Zero -and (Get-Date) -lt $deadline) {
                Start-Sleep -Milliseconds 500
                foreach ($candidate in [SmokeWin32]::Buttons($window)) {
                    if ([SmokeWin32]::Text($candidate) -eq $uninstallTitle -and [SmokeWin32]::IsWindowEnabled($candidate)) { $button = $candidate }
                }
            }
            if ($button -eq [IntPtr]::Zero) {
                foreach ($candidate in [SmokeWin32]::Buttons($window)) {
                    Write-Host ('  button ' + [SmokeWin32]::Class($candidate) + ' text code points: ' + (([int[]][char[]][SmokeWin32]::Text($candidate) | ForEach-Object { '{0:X}' -f $_ }) -join ' '))
                }
                throw 'Uninstall button not found'
            }
            $null = [SmokeWin32]::SendMessageW($button, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)   # BM_CLICK
            $deadline = (Get-Date).AddMinutes(15)
            $state = ''
            while ((Get-Date) -lt $deadline) {
                Start-Sleep -Seconds 2
                $text = [SmokeWin32]::Text($button)
                if ($text -eq $closeText) { $state = 'done'; break }
                if ($text -eq $retryText) { $state = 'failed'; break }
            }
            if ($state -ne 'done') { throw "Uninstall did not finish ($state)" }
            Write-Host '  uninstall window reports completion'
            $null = [SmokeWin32]::SendMessageW($button, 0x00F5, [IntPtr]::Zero, [IntPtr]::Zero)   # close the window
            # Learning data, settings and caches are kept unless the user ticks their removal;
            # every program component must be gone.
            $left = Get-ChildItem -LiteralPath $InstallRoot -Force -Recurse -ErrorAction SilentlyContinue
            Write-Host ("  remaining in install folder: {0} files" -f @($left | Where-Object { -not $_.PSIsContainer }).Count)
            Get-ChildItem -LiteralPath $InstallRoot -Force -ErrorAction SilentlyContinue | ForEach-Object {
                $children = Get-ChildItem -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue | ForEach-Object { $_.Name }
                Write-Host ('    ' + $_.Name + ': ' + (($children | Select-Object -First 12) -join ', '))
            }
            $left | Where-Object { -not $_.PSIsContainer } | ForEach-Object { $_.FullName.Substring($InstallRoot.Length + 1) } |
                Set-Content -LiteralPath (Join-Path $Work 'after-uninstall-files.txt') -Encoding UTF8
            Get-Content -LiteralPath (Join-Path $Work 'after-uninstall-files.txt') | ForEach-Object { Write-Host "      $_" }
            # The uninstall inventory owns installer\junctions.json too; nothing of the installer may remain.
            $installerLeft = @(Get-ChildItem -LiteralPath (Join-Path $InstallRoot 'installer') -Force -ErrorAction SilentlyContinue)
            if ($installerLeft.Count) { throw ('installer files still present: ' + (($installerLeft | ForEach-Object { $_.Name }) -join ', ')) }
            foreach ($name in 'DeepSteam.exe', '.deepsteam-installed', 'scripts', 'integration', 'portal', 'installer\payload-manifest.json',
                              'runtime\openmaic-standalone\server.js', 'runtime\openmaic-standalone\node_modules', 'runtime\render-service\src',
                              'runtime\python', 'runtime\node', 'runtime\desktop', 'runtime\harness', 'runtime\chromium',
                              'runtime\native-frontends', 'runtime\render-service\node_modules') {
                if (Test-Path -LiteralPath (Join-Path $InstallRoot $name)) { throw "program component still present after uninstall: $name" }
            }
            $keys = Get-ChildItem 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall' -ErrorAction SilentlyContinue |
                Where-Object { (Get-ItemProperty $_.PSPath -ErrorAction SilentlyContinue).InstallLocation -eq $InstallRoot }
            if (@($keys).Count) { throw 'Uninstall registration still present' }
        }
    } catch { $failed = $true }
}

Write-Host ''
Write-Host 'Smoke summary'
foreach ($key in $results.Keys) { Write-Host ("  {0,-22} {1}" -f $key, $results[$key]) }
$results | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $Work 'smoke-summary.json') -Encoding UTF8
if ($failed) { exit 1 }
exit 0
