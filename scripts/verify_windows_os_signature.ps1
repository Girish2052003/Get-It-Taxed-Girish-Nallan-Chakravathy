param([Parameter(Mandatory=$true)][string]$LiteralPath)

# Called only by the native acceptance helper for the exact GetSystemDirectoryW
# conhost path. This preserves Windows catalog-signature handling and does not
# install a certificate, alter trust policy or permit any other OS executable.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$guard = [System.IO.File]::Open($LiteralPath, [System.IO.FileMode]::Open,
    [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
$hasher = [System.Security.Cryptography.SHA256]::Create()
try {
    $firstHash = ([System.BitConverter]::ToString($hasher.ComputeHash($guard))).Replace('-', '').ToLowerInvariant()
    $signature = Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $LiteralPath
    $guard.Position = 0
    $lastHash = ([System.BitConverter]::ToString($hasher.ComputeHash($guard))).Replace('-', '').ToLowerInvariant()
    if ($firstHash -cne $lastHash) { throw 'The observed OS image changed during signature validation.' }
    $certificate = $null
    if ($signature.SignerCertificate) {
        $certificate = [Convert]::ToBase64String($signature.SignerCertificate.RawData)
    }
    $message = [string]$signature.StatusMessage
    if ($message.Length -gt 512) { $message = $message.Substring(0, 512) }
    [PSCustomObject]@{
        path = [System.IO.Path]::GetFullPath($LiteralPath)
        status = [string]$signature.Status
        status_message = $message
        signature_type = [string]$signature.SignatureType
        is_os_binary = [bool]$signature.IsOSBinary
        file_sha256 = $firstHash
        file_version = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($LiteralPath).FileVersion
        signer_certificate_der = $certificate
    } | ConvertTo-Json -Compress -Depth 3
} finally {
    $hasher.Dispose()
    $guard.Dispose()
}
