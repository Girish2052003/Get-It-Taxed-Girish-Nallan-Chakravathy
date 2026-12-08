param([Parameter(Mandatory=$true)][string[]]$Files)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$thumbprint = $env:GETITTAXED_SIGNING_CERT_SHA1
if (-not $thumbprint) {
    Write-Output 'Authenticode: no publisher certificate configured; files remain unsigned.'
    return
}
if ($thumbprint -notmatch '^[A-Fa-f0-9]{40}$') { throw 'Invalid signing certificate thumbprint.' }
$certificate = Get-Item "Cert:/CurrentUser/My/$thumbprint"
if (-not $certificate.HasPrivateKey) { throw 'Code-signing certificate has no accessible private key.' }
$sdk = Join-Path ${env:ProgramFiles(x86)} 'Windows Kits/10/bin'
$signTool = Get-ChildItem $sdk -Filter signtool.exe -Recurse | Where-Object { $_.FullName -match '\\x64\\' } | Sort-Object FullName -Descending | Select-Object -First 1
if (-not $signTool) { throw 'Windows SDK SignTool was not found.' }
$timestamp = if ($env:GETITTAXED_TIMESTAMP_URL) { $env:GETITTAXED_TIMESTAMP_URL } else { 'https://timestamp.digicert.com' }
foreach ($file in $Files) {
    & $signTool.FullName sign /sha1 $thumbprint /fd SHA256 /tr $timestamp /td SHA256 $file
    if ($LASTEXITCODE -ne 0) { throw 'Authenticode signing failed.' }
    & $signTool.FullName verify /pa /all $file
    if ($LASTEXITCODE -ne 0) { throw 'Authenticode signature or certificate trust verification failed.' }
    if ((Get-AuthenticodeSignature $file).Status -ne 'Valid') { throw 'Windows did not accept the publisher signature.' }
}
