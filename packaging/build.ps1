param(
    [string]$Version = '',
    [ValidateSet('x64','arm64')][string]$Architecture = 'x64',
    [string]$VCRuntimeDirectory = '',
    [switch]$SkipInstaller
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
$runtimeMetadata = Get-Content -Raw (Join-Path $PSScriptRoot 'windows-runtimes.json') | ConvertFrom-Json
if ($runtimeMetadata.schema -ne 1) { throw 'Unknown pinned Windows runtime metadata schema.' }
$runtime = $runtimeMetadata.architectures.PSObject.Properties[$Architecture].Value
$targetPlatform = $runtime.platform
$architectureVerifier = Join-Path $root 'scripts/windows_runtime.py'
python $architectureVerifier host --architecture $Architecture
if ($LASTEXITCODE -ne 0) { throw 'Release packaging and acceptance require the matching native Windows/Python build host.' }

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
$crtDirectory = Find-VCRuntimeDirectory
$engineVersionLine = Get-Content -Raw (Join-Path $root 'engine/getittaxed/__init__.py')
$engineVersion = [regex]::Match($engineVersionLine, '__version__\s*=\s*["''](?<value>\d+\.\d+\.\d+)["'']').Groups['value'].Value
if (-not $engineVersion) { throw 'The audit engine must declare a three-part release version.' }
if (-not $Version) { $Version = $engineVersion }
if ($Version -ne $engineVersion) { throw 'Desktop and engine release versions must be identical.' }
$out = Join-Path $root 'artifacts'
$app = Join-Path $out 'package/app'
$engine = Join-Path $app 'engine'
if (Test-Path $app) { Remove-Item -Recurse -Force $app }
New-Item -ItemType Directory -Force $out,$app,$engine | Out-Null
$launcher = Join-Path $out 'package/GetItTaxed.Launcher.exe'
$launcherIdentity = Join-Path $out 'Launcher.Version.cs'
if ($Architecture -eq 'x64') {
    $compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
    if (-not (Test-Path $compiler)) { throw 'The Windows startup compiler is unavailable on the build machine.' }
@"
[assembly:System.Reflection.AssemblyTitle("Get It Taxed Launcher")]
[assembly:System.Reflection.AssemblyProduct("Get It Taxed")]
[assembly:System.Reflection.AssemblyVersion("$Version.0")]
[assembly:System.Reflection.AssemblyFileVersion("$Version.0")]
[assembly:System.Reflection.AssemblyInformationalVersion("$Version")]
"@ | Set-Content -Encoding UTF8 $launcherIdentity
& $compiler /nologo /target:winexe /platform:x64 /optimize+ /reference:System.Web.Extensions.dll /reference:System.Windows.Forms.dll "/out:$launcher" (Join-Path $PSScriptRoot 'Launcher.cs') $launcherIdentity
if ($LASTEXITCODE -ne 0) { throw 'Stable Windows launcher compilation failed' }
} else {
    $launcherBuild = Join-Path $out 'launcher-arm64'
    dotnet build (Join-Path $PSScriptRoot 'Launcher.Arm64.csproj') -c Release -o $launcherBuild -p:Version=$Version
    if ($LASTEXITCODE -ne 0) { throw 'Native ARM64 startup component compilation failed.' }
    Copy-Item -Force (Join-Path $launcherBuild 'GetItTaxed.Launcher.exe') $launcher
}

dotnet publish (Join-Path $root 'desktop/GetItTaxed.Desktop/GetItTaxed.Desktop.csproj') -c Release -r $targetPlatform --self-contained true -o $app -p:Version=$Version
if ($LASTEXITCODE -ne 0) { throw 'Desktop publish failed' }
foreach ($binary in @($launcher, (Join-Path $app 'GetItTaxed.Desktop.exe'))) {
    $identity = (Get-Item $binary).VersionInfo
    if ($identity.FileVersion -ne "$Version.0" -or $identity.ProductName -ne 'Get It Taxed') {
        throw "Published executable identity differs from release $Version."
    }
}
& (Join-Path $PSScriptRoot 'sign-authenticode.ps1') -Files @($launcher, (Join-Path $app 'GetItTaxed.Desktop.exe'))

$pythonZip = Join-Path $out $runtime.filename
if (-not (Test-Path $pythonZip)) {
    Invoke-WebRequest -Uri $runtime.url -OutFile $pythonZip
}
$expected = $runtime.sha256
if ((Get-FileHash $pythonZip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) { throw 'Embedded runtime integrity check failed' }
Expand-Archive -Path $pythonZip -DestinationPath $engine -Force
New-Item -ItemType Directory -Force (Join-Path $engine 'Lib/site-packages') | Out-Null
$pythonMajorMinor = ($runtimeMetadata.python_version.Split('.')[0..1] -join '.')
python -m pip install --disable-pip-version-check --only-binary=:all: --no-compile --platform $runtime.wheel_platform --implementation cp --python-version $pythonMajorMinor --abi $runtimeMetadata.python_abi --target (Join-Path $engine 'Lib/site-packages') --report (Join-Path $out 'python-dependency-install.json') -r (Join-Path $root 'engine/requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Bundled dependency build failed' }
Copy-Item -Recurse -Force (Join-Path $root 'engine/getittaxed') $engine
[IO.File]::WriteAllText((Join-Path $engine 'getittaxed/release-platform.txt'), $targetPlatform + "`n", [Text.Encoding]::ASCII)
Get-ChildItem $engine -Directory -Filter '__pycache__' -Recurse | Remove-Item -Recurse -Force
@($runtimeMetadata.python_archive, '.', 'Lib/site-packages', 'import site') | Set-Content -Encoding ASCII (Join-Path $engine $runtimeMetadata.python_path_file)

# DuckDB's C++ dependency must not rely on a redistributable already present on
# a developer/CI machine. Ship Microsoft's matching redistributable DLLs locally.
$crtRecords = @()
foreach ($dll in (Get-ChildItem $crtDirectory -Filter '*.dll' -File)) {
    $signature = Get-AuthenticodeSignature $dll.FullName
    if ($signature.Status -ne 'Valid' -or -not $signature.SignerCertificate -or $signature.SignerCertificate.GetNameInfo([Security.Cryptography.X509Certificates.X509NameType]::SimpleName, $false) -ne 'Microsoft Corporation') {
        throw "The VC runtime is not an authenticated Microsoft redistributable: $($dll.Name)"
    }
    python $architectureVerifier pe --architecture $Architecture --file $dll.FullName | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "The VC runtime has a different architecture: $($dll.Name)" }
    $name = $dll.Name.ToLowerInvariant()
    Copy-Item -Force $dll.FullName (Join-Path $engine $name)
    $crtRecords += @{ file = $name; sha256 = (Get-FileHash $dll.FullName -Algorithm SHA256).Hash.ToLowerInvariant(); version = $dll.VersionInfo.FileVersion; publisher = 'Microsoft Corporation' }
}
python $architectureVerifier prepare-runtime --architecture $Architecture --root $engine --evidence (Join-Path $out 'runtime-preparation.json') | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Native runtime preparation rejected an unsafe or referenced foreign component.' }
$runtimeReceipt = @{ schema = 1; platform = $targetPlatform; python_version = $runtimeMetadata.python_version; python_archive = $runtime; microsoft_crt = $crtRecords }
$runtimeReceipt | ConvertTo-Json -Depth 12 | Set-Content -Encoding utf8 (Join-Path $app 'BUNDLED-WINDOWS-RUNTIME.json')
Copy-Item (Join-Path $root 'README.md') $app
Copy-Item -Recurse -Force (Join-Path $root 'docs') $app
Copy-Item (Join-Path $root 'engine/requirements.txt') (Join-Path $app 'BUNDLED-DEPENDENCIES.txt')
$licenses = Join-Path $app 'licenses'
New-Item -ItemType Directory -Force $licenses | Out-Null
if ($env:DOTNET_ROOT) {
    foreach ($notice in @('LICENSE.txt', 'ThirdPartyNotices.txt')) {
        $noticePath = Join-Path $env:DOTNET_ROOT $notice
        if (Test-Path $noticePath) { Copy-Item $noticePath (Join-Path $licenses "dotnet-$notice") }
    }
}
python $architectureVerifier verify --architecture $Architecture --root (Join-Path $out 'package') --evidence (Join-Path $out 'native-architecture.json') | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'The packaged launcher, desktop, engine or dependencies did not pass native architecture verification.' }
& (Join-Path $engine 'python.exe') -B -m getittaxed self-test
if ($LASTEXITCODE -ne 0) { throw 'Bundled engine self-test failed' }
$smoke = Start-Process -FilePath $launcher -ArgumentList '--smoke-test' -PassThru
if (-not $smoke.WaitForExit(60000)) { $smoke.Kill(); throw 'Desktop smoke test timed out' }
if ($smoke.ExitCode -ne 0) { throw 'Desktop smoke test failed' }

$testData = Join-Path $out 'windows-demo'
& (Join-Path $engine 'python.exe') -B -m getittaxed demo --data-dir $testData | Tee-Object -FilePath (Join-Path $out 'bundled-demo-log.jsonl')
if ($LASTEXITCODE -ne 0) { throw 'Bundled end-to-end audit failed' }
python (Join-Path $root 'scripts/verify_demo.py') $testData
if ($LASTEXITCODE -ne 0) { throw 'Independent output verification failed' }

# Never sign mutable interpreter caches. The desktop and its spawned workers use -B.
Get-ChildItem $app -Directory -Filter '__pycache__' -Recurse | Remove-Item -Recurse -Force
python (Join-Path $root 'scripts/package_manifest.py') (Join-Path $out 'package') --version $Version --platform $targetPlatform
if ($LASTEXITCODE -ne 0) { throw 'Package manifest failed' }
$portable = Join-Path $out "GetItTaxed-$Version-Windows-$Architecture.zip"
Compress-Archive -Path (Join-Path $out 'package/*') -DestinationPath $portable -Force
if (-not $SkipInstaller) {
    $iscc = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe'
    if (-not (Test-Path $iscc)) { throw 'Build machine requires Inno Setup 6 (end users do not).' }
    & $iscc "/DAppVersion=$Version" "/DAppArchitecture=$Architecture" "/DSourceDir=$app" "/DOutputDir=$out" (Join-Path $PSScriptRoot 'installer.iss')
    if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed' }
    $setup = Join-Path $out "GetItTaxed-$Version-Windows-$Architecture-Setup.exe"
    & (Join-Path $PSScriptRoot 'sign-authenticode.ps1') -Files @($setup)
    $installDir = Join-Path $out 'install-smoke'
    $installed = Start-Process -FilePath $setup -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/DIR=`"$installDir`"") -PassThru -Wait
    if ($installed.ExitCode -ne 0) { throw 'Clean-user installer failed' }
    python $architectureVerifier verify --architecture $Architecture --root $installDir --evidence (Join-Path $out 'installed-native-architecture.json') | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'The installed payload did not retain its verified native architecture.' }
    & (Join-Path $installDir 'app/engine/python.exe') -B -m getittaxed self-test
    if ($LASTEXITCODE -ne 0) { throw 'Installed engine smoke check failed' }
    $installedLauncher = Join-Path $installDir 'GetItTaxed.Launcher.exe'
    $installedGui = Start-Process -FilePath $installedLauncher -ArgumentList '--smoke-test' -PassThru
    if (-not $installedGui.WaitForExit(60000)) { $installedGui.Kill(); throw 'Installed desktop timed out' }
    if ($installedGui.ExitCode -ne 0) { throw 'Installed desktop failed' }
    $desktopData = Join-Path $out 'installed-demo'
    $desktopDemo = Start-Process -FilePath $installedLauncher -ArgumentList @('--integration-test',"`"$desktopData`"") -PassThru
    if (-not $desktopDemo.WaitForExit(240000)) { $desktopDemo.Kill(); throw 'Installed desktop audit timed out' }
    if ($desktopDemo.ExitCode -ne 0) { throw 'Installed desktop-to-engine audit failed' }
    python (Join-Path $root 'scripts/verify_demo.py') $desktopData
    if ($LASTEXITCODE -ne 0) { throw 'Installed desktop output verification failed' }
    python (Join-Path $root 'scripts/verify_windows_update.py') $installDir (Join-Path $out 'update-validation.json')
    if ($LASTEXITCODE -ne 0) { throw 'Native update recovery verification failed' }
}
Get-ChildItem $out -File | Where-Object { $_.Extension -in '.zip','.exe' } | Get-FileHash -Algorithm SHA256 | Format-Table -AutoSize
