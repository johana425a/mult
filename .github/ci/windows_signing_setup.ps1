# Prepare code signing on a GitHub Windows runner and tell later steps how to sign.
# Windows PowerShell 5.1 compatible; ASCII only.
#
#   -Mode esigner  SSL.com eSigner cloud key (CKA). Needs ES_USERNAME, ES_PASSWORD, ES_TOTP_SECRET.
#                  The private key stays in SSL.com's HSM; signtool sends only the file digest.
#   -Mode test     A throwaway self-signed certificate, trusted on this runner only, to test the
#                  whole signed build. Such an installer is never released (the workflow refuses).
#
# Writes DEEPSTEAM_SIGNER, DEEPSTEAM_SIGN_THUMBPRINT and DEEPSTEAM_SIGN_TIMESTAMP to GITHUB_ENV.
param(
    [Parameter(Mandatory = $true)][ValidateSet('esigner', 'test')][string]$Mode,
    [string]$Work = 'D:\ci\signing'
)
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $Work | Out-Null

if ($Mode -eq 'esigner') {
    foreach ($name in 'ES_USERNAME', 'ES_PASSWORD', 'ES_TOTP_SECRET') {
        if (-not [Environment]::GetEnvironmentVariable($name)) { throw "$name is not set" }
    }
    # Version and address as given in SSL.com's CI guide; the installer must carry SSL.com's signature.
    $url = 'https://github.com/SSLcom/eSignerCKA/releases/download/v1.0.6/SSL.COM-eSigner-CKA_1.0.6.zip'
    $zip = Join-Path $Work 'eSignerCKA.zip'
    $unpacked = Join-Path $Work 'cka-setup'
    $installDir = Join-Path $Work 'cka'
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest -Uri $url -OutFile $zip -UseBasicParsing
    Expand-Archive -LiteralPath $zip -DestinationPath $unpacked -Force
    $setup = Get-ChildItem -LiteralPath $unpacked -Recurse -Filter *.exe | Select-Object -First 1
    if (-not $setup) { throw 'eSigner CKA installer not found in the download' }
    $vendor = Get-AuthenticodeSignature -LiteralPath $setup.FullName
    if ($vendor.Status -ne 'Valid' -or $vendor.SignerCertificate.Subject -notmatch 'SSL Corp') {
        throw "eSigner CKA installer signature not accepted: $($vendor.Status) $($vendor.SignerCertificate.Subject)"
    }
    $process = Start-Process -FilePath $setup.FullName -Wait -PassThru `
        -ArgumentList @('/CURRENTUSER', '/VERYSILENT', '/SUPPRESSMSGBOXES', "/DIR=`"$installDir`"")
    if ($process.ExitCode -ne 0) { throw "eSigner CKA setup exit $($process.ExitCode)" }
    $tool = Join-Path $installDir 'eSignerCKATool.exe'
    if (-not (Test-Path -LiteralPath $tool)) { throw "eSignerCKATool.exe missing in $installDir" }
    $masterKey = Join-Path $installDir 'master.key'
    & $tool config -mode product -user $env:ES_USERNAME -pass $env:ES_PASSWORD -totp $env:ES_TOTP_SECRET -key $masterKey -r
    if ($LASTEXITCODE -ne 0) { throw "eSignerCKATool config exit $LASTEXITCODE" }
    & $tool unload | Out-Null
    & $tool load
    if ($LASTEXITCODE -ne 0) { throw "eSignerCKATool load exit $LASTEXITCODE" }
    $certificates = @(Get-ChildItem Cert:\CurrentUser\My -CodeSigningCert)
    if ($env:ES_CERT_THUMBPRINT) { $certificates = @($certificates | Where-Object { $_.Thumbprint -eq $env:ES_CERT_THUMBPRINT }) }
    if ($certificates.Count -ne 1) { throw "Expected one eSigner code signing certificate, found $($certificates.Count)" }
    $certificate = $certificates[0]
    $timestamp = 'http://ts.ssl.com'
} else {
    $certificate = New-SelfSignedCertificate -Type CodeSigningCert -CertStoreLocation Cert:\CurrentUser\My `
        -Subject 'CN=DeepSteam CI test signature (not trusted)' -KeyAlgorithm RSA -KeyLength 3072 `
        -HashAlgorithm SHA256 -NotAfter (Get-Date).AddDays(2)
    $public = Join-Path $Work 'test-signature.cer'
    Export-Certificate -Cert $certificate -FilePath $public | Out-Null
    # Machine-wide trust on this throwaway runner only, so the signature checks run as they would
    # for a public certificate. Other runners (the smoke test) do not trust it.
    Import-Certificate -FilePath $public -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
    $timestamp = 'http://ts.ssl.com'
}

$signer = Join-Path $PSScriptRoot 'windows_sign.ps1'
Add-Content -LiteralPath $env:GITHUB_ENV -Value "DEEPSTEAM_SIGNER=$signer"
Add-Content -LiteralPath $env:GITHUB_ENV -Value "DEEPSTEAM_SIGN_THUMBPRINT=$($certificate.Thumbprint)"
Add-Content -LiteralPath $env:GITHUB_ENV -Value "DEEPSTEAM_SIGN_TIMESTAMP=$timestamp"
Write-Host "Signing ready ($Mode): $($certificate.Subject), $($certificate.Thumbprint), valid until $($certificate.NotAfter)"
