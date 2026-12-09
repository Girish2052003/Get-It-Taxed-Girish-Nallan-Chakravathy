param([Parameter(Mandatory=$true)][string]$LiteralPath)

# Called only by the native acceptance helper for the exact GetSystemDirectoryW
# conhost path. This preserves Windows catalog-signature handling and does not
# install a certificate, alter trust policy or permit any other OS executable.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$clock = [System.Diagnostics.Stopwatch]::StartNew()
function Write-VerifierPhase([string]$Name) {
    # Fixed phase names only: no paths, certificate bytes or user data.
    [Console]::Error.WriteLine('{"phase":"' + $Name + '","elapsed_ms":' + $clock.ElapsedMilliseconds + '}')
}
Write-VerifierPhase 'script_started'
$guard = [System.IO.File]::Open($LiteralPath, [System.IO.FileMode]::Open,
    [System.IO.FileAccess]::Read, [System.IO.FileShare]::Read)
Write-VerifierPhase 'image_locked'
$hasher = [System.Security.Cryptography.SHA256]::Create()
try {
    $firstHash = ([System.BitConverter]::ToString($hasher.ComputeHash($guard))).Replace('-', '').ToLowerInvariant()
    Write-VerifierPhase 'first_hash_complete'
    Write-VerifierPhase 'authenticode_started'
    $signature = Microsoft.PowerShell.Security\Get-AuthenticodeSignature -LiteralPath $LiteralPath
    Write-VerifierPhase 'authenticode_complete'
    $guard.Position = 0
    $lastHash = ([System.BitConverter]::ToString($hasher.ComputeHash($guard))).Replace('-', '').ToLowerInvariant()
    if ($firstHash -cne $lastHash) { throw 'The observed OS image changed during signature validation.' }
    Write-VerifierPhase 'stable_hash_complete'
    $certificate = $null
    if ($signature.SignerCertificate) {
        $certificate = [Convert]::ToBase64String($signature.SignerCertificate.RawData)
    }
    $message = [string]$signature.StatusMessage
    if ($message.Length -gt 512) { $message = $message.Substring(0, 512) }
    $result = [PSCustomObject]@{
        path = [System.IO.Path]::GetFullPath($LiteralPath)
        status = [string]$signature.Status
        status_message = $message
        signature_type = [string]$signature.SignatureType
        is_os_binary = [bool]$signature.IsOSBinary
        file_sha256 = $firstHash
        file_version = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($LiteralPath).FileVersion
        signer_certificate_der = $certificate
    } | ConvertTo-Json -Compress -Depth 3
    Write-VerifierPhase 'response_ready'
    $result
} finally {
    $hasher.Dispose()
    $guard.Dispose()
}
