# Compile-only syntax gate. Tiny synthetic files are never executed, installed,
# or published, and this result is not native runtime acceptance evidence.
param()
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
} finally {
    if (Test-Path -LiteralPath $work) { Remove-Item -LiteralPath $work -Recurse -Force }
}
