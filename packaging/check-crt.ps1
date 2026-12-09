param(
    [ValidateSet('x64','arm64','x86')][string]$Architecture = 'x64',
    [string]$VCRuntimeDirectory = '',
    [string]$EvidencePath = '',
    [string]$DestinationDirectory = '',
    [string]$PayloadRoot = ''
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
. (Join-Path $PSScriptRoot 'crt-policy.ps1')
$architectureVerifier = Join-Path $root 'scripts/windows_runtime.py'
if (-not $EvidencePath) { $EvidencePath = Join-Path $root 'artifacts/crt-preflight.json' }

function Find-VCRuntimeDirectory {
    if ($VCRuntimeDirectory) {
        if (-not (Test-Path (Join-Path $VCRuntimeDirectory 'msvcp140.dll'))) { throw 'The selected VC redistributable directory has no C++ runtime.' }
        return (Resolve-Path $VCRuntimeDirectory).Path
    }
    $vswhere = Join-Path ${env:ProgramFiles(x86)} 'Microsoft Visual Studio/Installer/vswhere.exe'
    if (-not (Test-Path $vswhere)) { throw 'The build machine needs the Microsoft Visual C++ redistributable build files and VSWhere.' }
    $instances = @(& $vswhere -all -prerelease -products '*' -property installationPath)
    if ($LASTEXITCODE -ne 0) { throw 'Could not discover the installed Visual Studio redistributable files.' }
    $candidates = @()
    foreach ($instance in $instances) {
        $redistRoot = Join-Path $instance 'VC/Redist/MSVC'
        if (-not (Test-Path $redistRoot)) { continue }
        foreach ($versionDirectory in (Get-ChildItem $redistRoot -Directory)) {
            if ($versionDirectory.Name -notmatch '^\d+\.\d+\.\d+(\.\d+)?$') { continue }
            $architectureDirectory = Join-Path $versionDirectory.FullName $Architecture
            if (-not (Test-Path $architectureDirectory)) { continue }
            foreach ($crt in (Get-ChildItem $architectureDirectory -Directory -Filter 'Microsoft.VC*.CRT')) {
                if (Test-Path (Join-Path $crt.FullName 'msvcp140.dll')) {
                    $candidates += [PSCustomObject]@{ Version = [Version]$versionDirectory.Name; Path = $crt.FullName }
                }
            }
        }
    }
    $selected = $candidates | Sort-Object Version -Descending | Select-Object -First 1
    if (-not $selected) { throw "Install the Visual Studio $Architecture C++ redistributable build files; no matching app-local CRT was found." }
    return $selected.Path
}

function Certificate-Diagnostic($certificate) {
    if (-not $certificate) { return $null }
    return [ordered]@{
        subject = $certificate.Subject
        issuer = $certificate.Issuer
        simple_name = $certificate.GetNameInfo([Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false)
        identity = (Get-CrtSubjectIdentity $certificate.SubjectName)
        thumbprint = $certificate.Thumbprint
        not_before = $certificate.NotBefore.ToUniversalTime().ToString('o')
        not_after = $certificate.NotAfter.ToUniversalTime().ToString('o')
    }
}

$receipt = [ordered]@{ schema = 1; architecture = $Architecture; passed = $false;
    checked_at = [DateTime]::UtcNow.ToString('o'); directory = $null; files = @(); exclusions = @(); import_proof = $null; errors = @() }
try {
    if ($DestinationDirectory -and -not $PayloadRoot) { throw 'Copying a CRT requires import proof from the complete packaged payload.' }
    $receipt.directory = Find-VCRuntimeDirectory
    $dlls = @(Get-ChildItem $receipt.directory -Filter '*.dll' -File | Sort-Object Name)
    if (-not $dlls.Count) { throw 'No redistributable DLLs were found.' }
    foreach ($dll in $dlls) {
        $record = [ordered]@{ file = $dll.Name.ToLowerInvariant(); sha256 = $null; version = $dll.VersionInfo.FileVersion; company = $dll.VersionInfo.CompanyName;
            signature = $null; publisher_matches = $false; pe = $null; native_architecture_matches = $false;
            selected_for_bundle = $false; excluded_reviewed_extra = $false; errors = @() }
        $lockedSource = $null
        try {
            # Keep the inspected source bytes stable through authentication,
            # architecture inspection and copying. Other readers remain allowed.
            $lockedSource = [IO.File]::Open($dll.FullName, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
            $record.sha256 = (Get-FileHash $dll.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
            $signature = Get-AuthenticodeSignature $dll.FullName
            $signer = Certificate-Diagnostic $signature.SignerCertificate
            $record.signature = [ordered]@{ status = [string]$signature.Status; status_message = $signature.StatusMessage;
                type = [string]$signature.SignatureType; signer = $signer; timestamp_signer = (Certificate-Diagnostic $signature.TimeStamperCertificate) }
            $record.publisher_matches = Test-CrtMicrosoftPublisher ([string]$signature.Status) $(if ($signer) { $signer.identity } else { $null })
            if ($signature.Status -ne 'Valid' -or -not $record.publisher_matches) {
                $record.errors += 'Windows signature trust and exact Microsoft publisher identity are required.'
            }
            if ($record.company -cne 'Microsoft Corporation' -or $record.version -notmatch '^14\.\d+\.\d+\.\d+$') {
                $record.errors += 'Microsoft VC14 runtime company and version metadata are required.'
            }
            $peOutput = @(& python $architectureVerifier inspect-pe --architecture $Architecture --file $dll.FullName)
            if ($LASTEXITCODE -ne 0) {
                $record.errors += 'The complete PE metadata could not be inspected.'
            } else {
                $record.pe = ($peOutput -join "`n") | ConvertFrom-Json
                $record.native_architecture_matches = [bool]$record.pe.target_machine_matches
            }
        } catch {
            $record.errors += $_.Exception.Message
        } finally {
            if ($lockedSource) { $lockedSource.Dispose() }
        }
        $receipt.files += [PSCustomObject]$record
        # These are public publisher certificates and file metadata, never keys.
        Write-Host ('CRT inspection: ' + ($record | ConvertTo-Json -Depth 8 -Compress))
    }
    $proofArguments = @($architectureVerifier, 'crt-exclusions', '--architecture', $Architecture, '--root', $receipt.directory)
    if ($PayloadRoot) { $proofArguments += @('--payload-root', $PayloadRoot) }
    $proofOutput = @(& python @proofArguments)
    if ($LASTEXITCODE -ne 0) { throw 'A foreign CRT extra failed exact-byte or complete import validation.' }
    $receipt.import_proof = ($proofOutput -join "`n") | ConvertFrom-Json
    $receipt.exclusions = @($receipt.import_proof.exclusions)
    foreach ($record in $receipt.files) {
        $matchingProof = @($receipt.import_proof.crt_files | Where-Object { $_.file -ceq $record.file })
        if ($matchingProof.Count -ne 1 -or $matchingProof[0].sha256 -cne $record.sha256) {
            $record.errors += 'The import proof does not describe the authenticated source bytes.'
        }
        $record.excluded_reviewed_extra = @($receipt.exclusions | Where-Object { $_.file -ceq $record.file }).Count -eq 1
        if (-not $record.native_architecture_matches -and -not $record.excluded_reviewed_extra) {
            $record.errors += 'The DLL does not carry the target native architecture.'
        }
        $record.selected_for_bundle = $record.native_architecture_matches -and -not $record.errors.Count
    }
    $failed = @($receipt.files | Where-Object { $_.errors.Count -gt 0 })
    if ($failed.Count) { $receipt.errors += ('CRT validation rejected: ' + (($failed | ForEach-Object { $_.file }) -join ', ')) }
    if (-not $receipt.errors.Count -and $DestinationDirectory) {
        New-Item -ItemType Directory -Force $DestinationDirectory | Out-Null
        foreach ($record in ($receipt.files | Where-Object { $_.selected_for_bundle })) {
            $source = Join-Path $receipt.directory $record.file
            $lockedSource = [IO.File]::Open($source, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::Read)
            try {
                if ((Get-FileHash $source -Algorithm SHA256).Hash.ToLowerInvariant() -cne $record.sha256) {
                    throw 'The source runtime changed after authentication and import validation.'
                }
                $destination = Join-Path $DestinationDirectory $record.file
                Copy-Item -Force $source $destination
                if ((Get-FileHash $destination -Algorithm SHA256).Hash.ToLowerInvariant() -cne $record.sha256) {
                    throw 'The copied runtime bytes differ from the authenticated source.'
                }
            } finally { $lockedSource.Dispose() }
        }
    }
    $receipt.passed = $receipt.errors.Count -eq 0
} catch {
    $receipt.errors += $_.Exception.Message
} finally {
    $fullEvidence = [IO.Path]::GetFullPath($EvidencePath)
    New-Item -ItemType Directory -Force (Split-Path -Parent $fullEvidence) | Out-Null
    $receipt | ConvertTo-Json -Depth 12 | Set-Content -Encoding utf8 $fullEvidence
}
if (-not $receipt.passed) {
    throw ('Microsoft CRT validation failed. See public certificate and PE diagnostics in ' + $EvidencePath + ': ' + ($receipt.errors -join '; '))
}
Write-Host ('CRT selection: ' + (([ordered]@{ selected = @($receipt.files | Where-Object { $_.selected_for_bundle } | ForEach-Object { $_.file }); exclusions = $receipt.exclusions }) | ConvertTo-Json -Depth 8 -Compress))
[PSCustomObject]$receipt
