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
if ($LASTEXITCODE -ne 0) { throw 'Packaging requires a matching native Windows and Python process.' }

$crtChecker = Join-Path $PSScriptRoot 'check-crt.ps1'
$crtPreflight = & $crtChecker -Architecture $Architecture -VCRuntimeDirectory $VCRuntimeDirectory -EvidencePath (Join-Path $root 'artifacts/crt-preflight.json')
$crtDirectory = $crtPreflight.directory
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
    $compiler = Join-Path $env:WINDIR "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if (-not (Test-Path $compiler)) { throw 'The Windows startup compiler is unavailable on the build machine.' }
@"
[assembly:System.Reflection.AssemblyTitle("Get It Taxed Launcher")]
[assembly:System.Reflection.AssemblyProduct("Get It Taxed")]
[assembly:System.Reflection.AssemblyVersion("$Version.0")]
[assembly:System.Reflection.AssemblyFileVersion("$Version.0")]
[assembly:System.Reflection.AssemblyInformationalVersion("$Version")]
"@ | Set-Content -Encoding UTF8 $launcherIdentity
$launcherIcon = Join-Path $root 'branding/GetItTaxed.ico'
& $compiler /nologo /target:winexe "/platform:$Architecture" "/win32icon:$launcherIcon" /optimize+ /reference:System.Web.Extensions.dll /reference:System.Windows.Forms.dll "/out:$launcher" (Join-Path $PSScriptRoot 'Launcher.cs') $launcherIdentity
if ($LASTEXITCODE -ne 0) { throw 'Stable Windows launcher compilation failed' }
} else {
    $launcherBuild = Join-Path $out 'launcher-arm64'
    dotnet publish (Join-Path $PSScriptRoot 'Launcher.Arm64.csproj') -c Release -o $launcherBuild -p:Version=$Version
    if ($LASTEXITCODE -ne 0) { throw 'Native ARM64 startup component compilation failed.' }
    Copy-Item -Force (Join-Path $launcherBuild 'GetItTaxed.Launcher.exe') $launcher
}

dotnet publish (Join-Path $root 'desktop/GetItTaxed.Desktop/GetItTaxed.Desktop.csproj') -c Release -r $targetPlatform --self-contained true -o $app -p:Version=$Version
if ($LASTEXITCODE -ne 0) { throw 'Desktop publish failed' }
# NuGet emits the target loader for both native and managed lookup. The full
# native verification below also checks the PE machine of each copy.
$sdkLoader = "runtimes/$targetPlatform/native/WebView2Loader.dll"
foreach ($component in @('Microsoft.Web.WebView2.Wpf.dll', 'Microsoft.Web.WebView2.Core.dll',
        'WebView2Loader.dll', $sdkLoader, 'licenses/WebView2-LICENSE.txt', 'licenses/WebView2-NOTICE.txt')) {
    if (-not (Test-Path -LiteralPath (Join-Path $app $component) -PathType Leaf)) {
        throw "The signed package would omit WebView2 component $component."
    }
}
if (@(Get-ChildItem -LiteralPath $app -File -Recurse -Filter 'WebView2Loader.dll').Count -ne 2 -or
    (Get-FileHash (Join-Path $app 'WebView2Loader.dll') -Algorithm SHA256).Hash -ne
    (Get-FileHash (Join-Path $app $sdkLoader) -Algorithm SHA256).Hash) {
    throw 'WebView2 loaders differ or include another platform.'
}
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
$selectedRequirements = Join-Path $out 'windows-requirements.txt'
python $architectureVerifier requirements --architecture $Architecture --requirements (Join-Path $root 'engine/requirements.txt') --output $selectedRequirements --evidence (Join-Path $out 'dependency-selection.json')
if ($LASTEXITCODE -ne 0) { throw 'Native dependency selection failed.' }
python -m pip install --disable-pip-version-check --only-binary=:all: --no-compile --platform $runtime.wheel_platform --implementation cp --python-version $pythonMajorMinor --abi $runtimeMetadata.python_abi --target (Join-Path $engine 'Lib/site-packages') --report (Join-Path $out 'python-dependency-install.json') -r $selectedRequirements
if ($LASTEXITCODE -ne 0) { throw 'Bundled dependency build failed' }
Copy-Item -Recurse -Force (Join-Path $root 'engine/getittaxed') $engine
[IO.File]::WriteAllText((Join-Path $engine 'getittaxed/release-platform.txt'), $targetPlatform + "`n", [Text.Encoding]::ASCII)
python (Join-Path $root 'scripts/build_archive_decoder.py') --platform $targetPlatform --engine-dir $engine --cache (Join-Path $out 'archive-decoder-cache') --evidence (Join-Path $out 'archive-decoder-build.json')
if ($LASTEXITCODE -ne 0) { throw 'The bundled native RAR decoder did not pass its pinned-source and decompression checks.' }
Get-ChildItem $engine -Directory -Filter '__pycache__' -Recurse | Remove-Item -Recurse -Force
@($runtimeMetadata.python_archive, '.', 'Lib/site-packages', 'import site') | Set-Content -Encoding ASCII (Join-Path $engine $runtimeMetadata.python_path_file)

# Native dependencies must not rely on a redistributable already present on
# a developer/CI machine. Ship Microsoft's matching redistributable DLLs locally.
$crtCopy = & $crtChecker -Architecture $Architecture -VCRuntimeDirectory $crtDirectory -DestinationDirectory $engine -PayloadRoot (Join-Path $out 'package') -EvidencePath (Join-Path $out 'crt-bundle-validation.json')
$crtRecords = @($crtCopy.files | Where-Object { $_.selected_for_bundle } | ForEach-Object {
    @{ file = $_.file; sha256 = $_.sha256; version = $_.version; publisher = $_.signature.signer.simple_name; signature = $_.signature }
})
python $architectureVerifier prepare-runtime --architecture $Architecture --root $engine --evidence (Join-Path $out 'runtime-preparation.json') | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Native runtime preparation rejected an unsafe or referenced foreign component.' }
$runtimeReceipt = @{ schema = 1; platform = $targetPlatform; python_version = $runtimeMetadata.python_version; python_archive = $runtime; microsoft_crt = $crtRecords; microsoft_crt_exclusions = $crtCopy.exclusions }
$runtimeReceipt | ConvertTo-Json -Depth 12 | Set-Content -Encoding utf8 (Join-Path $app 'BUNDLED-WINDOWS-RUNTIME.json')
Copy-Item (Join-Path $root 'README.md') $app
Copy-Item -Recurse -Force (Join-Path $root 'docs') $app
Copy-Item $selectedRequirements (Join-Path $app 'BUNDLED-DEPENDENCIES.txt')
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
& (Join-Path $engine 'python.exe') -B (Join-Path $root 'engine/tests/test_extracted_copies.py')
if ($LASTEXITCODE -ne 0) { throw 'Nested RAR extraction and saved Excel amount/count validation failed.' }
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
# Launcher smoke tests create update.lock beside the executable. Runtime locks
# and other build diagnostics are not release payloads: package only the three
# declared roots, then apply the consumer's exact population/hash contract here.
$portableRoots = @($app, $launcher, (Join-Path $out 'package/manifest.json'))
Compress-Archive -Path $portableRoots -DestinationPath $portable -Force
python (Join-Path $root 'scripts/verify_installer_architecture.py') inspect-portable $portable --version $Version --expected-platform $targetPlatform --evidence (Join-Path $out 'portable-integrity.json') | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Portable archive differs from its exact declared application population.' }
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
    & (Join-Path $installDir 'app/engine/python.exe') -B (Join-Path $root 'scripts/verify_assistant_package.py')
    if ($LASTEXITCODE -ne 0) { throw 'Installed local assistant failed the Excel round-trip check.' }
    $installedLauncher = Join-Path $installDir 'GetItTaxed.Launcher.exe'
    $installedGui = Start-Process -FilePath $installedLauncher -ArgumentList '--smoke-test' -PassThru
    if (-not $installedGui.WaitForExit(60000)) { $installedGui.Kill(); throw 'Installed desktop timed out' }
    if ($installedGui.ExitCode -ne 0) { throw 'Installed desktop failed' }
    $desktopData = Join-Path $out 'installed-demo'
    $desktopDemo = Start-Process -FilePath $installedLauncher -ArgumentList @('--integration-test',"`"$desktopData`"") -PassThru
    if (-not $desktopDemo.WaitForExit(240000)) { $desktopDemo.Kill(); throw 'Installed desktop audit timed out' }
    if ($desktopDemo.ExitCode -ne 0) {
        $demoFailure = Join-Path $desktopData 'desktop-health-failed.txt'
        if (Test-Path -LiteralPath $demoFailure -PathType Leaf) {
            $detail = ([IO.File]::ReadAllText($demoFailure) -replace '[\r\n]', ' ')
            Write-Host ('Isolated desktop check - ' + $detail.Substring(0, [Math]::Min(360, $detail.Length)))
        }
        throw 'Installed desktop-to-engine audit failed'
    }
    python (Join-Path $root 'scripts/verify_demo.py') $desktopData
    if ($LASTEXITCODE -ne 0) { throw 'Installed desktop output verification failed' }
    python (Join-Path $root 'scripts/verify_alia_installation.py') --installed $installDir --workspace (Join-Path $out 'alia-installed-workspace') --evidence (Join-Path $out 'alia-installed.json') --platform $targetPlatform --version $Version
    if ($LASTEXITCODE -ne 0) { throw 'Installed ALIA registration and process recovery verification failed.' }
    python (Join-Path $root 'scripts/verify_windows_update.py') $installDir (Join-Path $out 'update-validation.json')
    if ($LASTEXITCODE -ne 0) { throw 'Native update recovery verification failed' }
}
Get-ChildItem $out -File | Where-Object { $_.Extension -in '.zip','.exe' } | Get-FileHash -Algorithm SHA256 | Format-Table -AutoSize
