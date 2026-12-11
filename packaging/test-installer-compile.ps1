# Installer syntax gate plus a no-installation native coordination probe. Tiny
# synthetic payloads are never executed, installed or published. The separate
# mutex probe exercises only Windows APIs and the shared production helper;
# neither result substitutes for native application installation acceptance.
param([string]$EvidencePath = (Join-Path $PSScriptRoot "../artifacts/desktop-coordination.json"))
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$iscc = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe'
if (-not (Test-Path -LiteralPath $iscc)) { throw 'Inno Setup 6.3 or newer is required for the compile-only gate.' }
$work = Join-Path ([System.IO.Path]::GetTempPath()) ('GetItTaxed-InstallerSyntax-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
try {
    foreach ($architecture in @('x64', 'arm64', 'x86')) {
        $package = Join-Path $work $architecture
        $app = Join-Path $package 'app'
        New-Item -ItemType Directory -Force $app | Out-Null
        'SYNTHETIC COMPILE FIXTURE ONLY - NOT AN EXECUTABLE' | Set-Content -Encoding ASCII (Join-Path $package 'GetItTaxed.Launcher.exe')
        'SYNTHETIC COMPILE FIXTURE ONLY' | Set-Content -Encoding ASCII (Join-Path $app 'payload.txt')
        $keyDirectory = Join-Path $app 'engine/getittaxed'
        New-Item -ItemType Directory -Force $keyDirectory | Out-Null
        [Convert]::ToBase64String([byte[]](0..31)) | Set-Content -Encoding ASCII (Join-Path $keyDirectory 'release-public-key.txt')
        @{ version = '0.0.0'; platform = "win-$architecture"; files = @{} } | ConvertTo-Json | Set-Content -Encoding UTF8 (Join-Path $package 'manifest.json')
    }
    $cases = @(
        @{ Name = 'x64-native'; Defines = @('/DAppArchitecture=x64', "/DSourceDir=$(Join-Path $work 'x64/app')") },
        @{ Name = 'arm64-native'; Defines = @('/DAppArchitecture=arm64', "/DSourceDir=$(Join-Path $work 'arm64/app')") },
        @{ Name = 'x86-native'; Defines = @('/DAppArchitecture=x86', "/DSourceDir=$(Join-Path $work 'x86/app')") },
        @{ Name = 'universal-native'; Defines = @('/DUniversalInstaller=1', "/DX64SourceDir=$(Join-Path $work 'x64/app')", "/DArm64SourceDir=$(Join-Path $work 'arm64/app')") },
        @{ Name = 'universal-compatibility'; Defines = @('/DUniversalInstaller=1', '/DAllowX64OnArm64=1', "/DX64SourceDir=$(Join-Path $work 'x64/app')", "/DArm64SourceDir=$(Join-Path $work 'arm64/app')") },
        @{ Name = 'universal-three-architectures'; Defines = @('/DUniversalInstaller=1', '/DAllowX64OnArm64=1', '/DIncludeX86=1', "/DX64SourceDir=$(Join-Path $work 'x64/app')", "/DArm64SourceDir=$(Join-Path $work 'arm64/app')", "/DX86SourceDir=$(Join-Path $work 'x86/app')") }
    )
    foreach ($case in $cases) {
        $output = Join-Path $work $case.Name
        New-Item -ItemType Directory $output | Out-Null
        $arguments = @('/Qp', '/DAppVersion=0.0.0', "/DOutputDir=$output") + $case.Defines + @((Join-Path $PSScriptRoot 'installer.iss'))
        & $iscc @arguments
        if ($LASTEXITCODE -ne 0) { throw "Installer syntax failed for $($case.Name)." }
        Write-Output "Installer syntax compiled: $($case.Name) (synthetic files; not execution acceptance)"
    }
    # Execute only a no-installation probe of the same production mutex helper.
    # The independent .NET API holds a Unicode-named desktop object; a different
    # string encoding or path-case transformation must not accidentally pass.
    $probeOutput = Join-Path $work 'coordination'
    New-Item -ItemType Directory $probeOutput | Out-Null
    $probeEvidence = Join-Path $probeOutput 'desktop-coordination.json'
    $probeArguments = @('/Qp', "/DOutputDir=$probeOutput", "/DEvidencePath=$probeEvidence", (Join-Path $PSScriptRoot 'test-desktop-instance.iss'))
    & $iscc @probeArguments
    if ($LASTEXITCODE -ne 0) { throw 'Desktop coordination probe did not compile.' }
    $plainPath = 'C:\Synthetic Coordination\Anna\GetItTaxed'
    $unicodePath = 'C:\Synthetic Coordination\' + [char]0x00C5 + 'nna-' + [char]0x6771 + [char]0x4EAC + '\GetItTaxed'
    $digest = [System.Security.Cryptography.SHA256]::Create()
    try {
        $plainDigest = [BitConverter]::ToString($digest.ComputeHash([Text.Encoding]::UTF8.GetBytes($plainPath))).Replace('-', '')
        $unicodeDigest = [BitConverter]::ToString($digest.ComputeHash([Text.Encoding]::UTF8.GetBytes($unicodePath))).Replace('-', '')
    } finally { $digest.Dispose() }
    $created = $false
    $heldMutex = [Threading.Mutex]::new($false, ('Local\GetItTaxed.Desktop.' + $unicodeDigest), [ref]$created)
    $process = $null
    try {
        if (-not $created) { throw 'The isolated Unicode coordination probe name was already in use.' }
        $process = Start-Process -FilePath (Join-Path $probeOutput 'desktop-coordination-probe.exe') -ArgumentList @('/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-') -PassThru
        if (-not $process.WaitForExit(30000)) { throw 'The isolated coordination probe exceeded its 30-second execution budget.' }
        if ($process.ExitCode -ne 1) { throw "The no-installation coordination probe returned unexpected exit code $($process.ExitCode)." }
        $observed = Get-Content -Raw -LiteralPath $probeEvidence | ConvertFrom-Json
        if ($observed.passed -ne $true -or $observed.unicode_mutex_refused -ne $true -or $observed.owned_handle_released -ne $true -or
            $observed.ascii_digest -cne $plainDigest -or $observed.unicode_digest -cne $unicodeDigest) {
            throw 'The compiled production gate and independent .NET UTF-8 mutex identity differ.'
        }
        $evidenceDirectory = Split-Path -Parent ([IO.Path]::GetFullPath($EvidencePath))
        New-Item -ItemType Directory -Force $evidenceDirectory | Out-Null
        $observed | Add-Member -NotePropertyName production_helper_sha256 -NotePropertyValue ((Get-FileHash -Algorithm SHA256 (Join-Path $PSScriptRoot 'desktop-instance.iss')).Hash.ToLowerInvariant())
        $observed | Add-Member -NotePropertyName compiled_probe_sha256 -NotePropertyValue ((Get-FileHash -Algorithm SHA256 (Join-Path $probeOutput 'desktop-coordination-probe.exe')).Hash.ToLowerInvariant())
        $observed | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $EvidencePath -Encoding utf8
        Write-Output 'Desktop coordination probe passed: actual cross-process UTF-8 identity and temporary-handle lifecycle; no application installation.'
    } finally {
        try {
            if ($null -ne $process) {
                try {
                    if (-not $process.HasExited) { $process.Kill(); [void]$process.WaitForExit(5000) }
                } finally { $process.Dispose() }
            }
        } finally { $heldMutex.Dispose() }
    }
} finally {
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
}
