param(
    [Parameter(Mandatory=$true)][string]$Version,
    [Parameter(Mandatory=$true)][string]$X64Portable,
    [Parameter(Mandatory=$true)][string]$Arm64Portable,
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [switch]$EnableX64OnArm64
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
if ($Version -notmatch '^\d+\.\d+\.\d+$') { throw 'A three-part release version is required.' }
$engineVersionLine = Get-Content -Raw (Join-Path $root 'engine/getittaxed/__init__.py')
$engineVersion = [regex]::Match($engineVersionLine, '__version__\s*=\s*["''](?<value>\d+\.\d+\.\d+)["'']').Groups['value'].Value
if ($Version -ne $engineVersion) { throw 'Universal installer and checked-out engine release versions must match.' }
$x64Archive = (Resolve-Path -LiteralPath $X64Portable).Path
$arm64Archive = (Resolve-Path -LiteralPath $Arm64Portable).Path
$out = [System.IO.Path]::GetFullPath($OutputDirectory)
New-Item -ItemType Directory -Force $out | Out-Null
$work = Join-Path ([System.IO.Path]::GetTempPath()) ('GetItTaxed-Universal-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory $work | Out-Null
$verifier = Join-Path $root 'scripts/verify_installer_architecture.py'
$x64 = Join-Path $work 'x64'
$arm64 = Join-Path $work 'arm64'
$x64Evidence = Join-Path $work 'x64-payload.json'
$arm64Evidence = Join-Path $work 'arm64-payload.json'
try {
    # These are the exact portables from the native build jobs. Validate every
    # application hash, version, marker and native PE before including them;
    # this step cannot substitute for either native job's execution evidence.
    python $verifier prepare-portable $x64Archive $x64 --expected-platform win-x64 --version $Version --evidence $x64Evidence
    if ($LASTEXITCODE -ne 0) { throw 'The tested x64 portable failed universal assembly integrity checks.' }
    python $verifier prepare-portable $arm64Archive $arm64 --expected-platform win-arm64 --version $Version --evidence $arm64Evidence
    if ($LASTEXITCODE -ne 0) { throw 'The tested ARM64 portable failed universal assembly integrity checks.' }
    $iscc = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe'
    if (-not (Test-Path -LiteralPath $iscc)) { throw 'The build machine requires Inno Setup 6.3 or newer.' }
    $arguments = @(
        "/DAppVersion=$Version", '/DUniversalInstaller=1',
        "/DX64SourceDir=$(Join-Path $x64 'app')", "/DArm64SourceDir=$(Join-Path $arm64 'app')",
        "/DOutputDir=$out"
    )
    if ($EnableX64OnArm64) { $arguments += '/DAllowX64OnArm64=1' }
    $arguments += (Join-Path $PSScriptRoot 'installer.iss')
    & $iscc @arguments
    if ($LASTEXITCODE -ne 0) { throw 'Universal installer compilation failed.' }
    $setup = Join-Path $out "GetItTaxed-$Version-Setup.exe"
    if (-not (Test-Path -LiteralPath $setup -PathType Leaf)) { throw 'Universal installer output is missing.' }
    & (Join-Path $PSScriptRoot 'sign-authenticode.ps1') -Files @($setup)
    $receipt = [ordered]@{
        schema = 1
        version = $Version
        product = 'Get It Taxed'
        assembly_status = 'compiled'
        setup_sha256 = (Get-FileHash -LiteralPath $setup -Algorithm SHA256).Hash.ToLowerInvariant()
        architecture_selection = 'automatic_native_with_compatible_manual_choices'
        x64_on_arm64_included = [bool]$EnableX64OnArm64
        x86_included = $false
        unsupported_architectures = @('x86', 'arm32', 'riscv64', 'unrecognized')
        payloads = @((Get-Content -Raw $x64Evidence | ConvertFrom-Json), (Get-Content -Raw $arm64Evidence | ConvertFrom-Json))
        acceptance = 'Requires installed WPF, engine, update and independent workbook gates for every included payload. Native and compatible 64-bit execution results remain separate.'
    }
    $receipt | ConvertTo-Json -Depth 10 | Set-Content -Encoding UTF8 (Join-Path $out 'universal-build.json')
    Write-Output "Built universal installer: $setup"
} finally {
    # Only the unique extraction directory created by this invocation is ours.
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
}
