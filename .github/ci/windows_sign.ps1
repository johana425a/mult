# Authenticode-sign one file in place with the certificate prepared by windows_signing_setup.ps1.
# Windows PowerShell 5.1 compatible; ASCII only.
#   DEEPSTEAM_SIGN_THUMBPRINT  certificate in Cert:\CurrentUser\My (its key may live in a cloud HSM)
#   DEEPSTEAM_SIGN_TIMESTAMP   RFC 3161 time-stamp server (default http://ts.ssl.com)
# The signature is checked after signing: same certificate, time-stamped, status Valid.
param(
    [Parameter(Mandatory = $true)][string]$Path,
    [switch]$OnlyIfUnsigned
)
$ErrorActionPreference = 'Stop'

$thumbprint = $env:DEEPSTEAM_SIGN_THUMBPRINT
if (-not $thumbprint) { throw 'DEEPSTEAM_SIGN_THUMBPRINT is not set; run windows_signing_setup.ps1 first.' }
$timestamp = $env:DEEPSTEAM_SIGN_TIMESTAMP
if (-not $timestamp) { $timestamp = 'http://ts.ssl.com' }
$file = (Resolve-Path -LiteralPath $Path).ProviderPath

$before = Get-AuthenticodeSignature -LiteralPath $file
if ($OnlyIfUnsigned -and $before.Status -ne 'NotSigned') {
    Write-Host "Already signed, left as is: $file ($($before.Status), $($before.SignerCertificate.Subject))"
    exit 0
}

$kits = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits\10\bin'
$signtool = Get-ChildItem -LiteralPath $kits -Directory -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '^10\.' } | Sort-Object { [version]$_.Name } -Descending |
    ForEach-Object { Join-Path $_.FullName 'x64\signtool.exe' } | Where-Object { Test-Path -LiteralPath $_ } |
    Select-Object -First 1
if (-not $signtool) { throw "signtool.exe not found under $kits" }

$size = (Get-Item -LiteralPath $file).Length
Write-Host "Signing $file ($size bytes) with $thumbprint, time stamp $timestamp"
$signed = $false
for ($attempt = 1; $attempt -le 4 -and -not $signed; $attempt++) {
    & $signtool sign /fd sha256 /td sha256 /tr $timestamp /sha1 $thumbprint /d 'DeepSteam' /du 'https://github.com/johana425a/mult' $file
    if ($LASTEXITCODE -eq 0) { $signed = $true; break }
    # Time-stamp servers fail now and then; the file is left unsigned by a failed attempt.
    Write-Host "signtool exit $LASTEXITCODE (attempt $attempt)"
    Start-Sleep -Seconds (10 * $attempt)
}
if (-not $signed) { throw "Signing failed: $file" }

$after = Get-AuthenticodeSignature -LiteralPath $file
if ($after.Status -ne 'Valid') { throw "Signature check failed for ${file}: $($after.Status) $($after.StatusMessage)" }
if ($after.SignerCertificate.Thumbprint -ne $thumbprint) { throw "Signed with an unexpected certificate: $($after.SignerCertificate.Thumbprint)" }
if (-not $after.TimeStamperCertificate) { throw "Signature has no time stamp: $file" }
Write-Host "Signed: $file ($((Get-Item -LiteralPath $file).Length) bytes) by $($after.SignerCertificate.Subject)"
