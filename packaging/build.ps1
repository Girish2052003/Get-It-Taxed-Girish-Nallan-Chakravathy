param([string]$Version = '', [switch]$SkipInstaller)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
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
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
if (-not (Test-Path $compiler)) { throw 'The Windows startup compiler is unavailable on the build machine.' }
$launcherIdentity = Join-Path $out 'Launcher.Version.cs'
@"
[assembly:System.Reflection.AssemblyTitle("Get It Taxed Launcher")]
[assembly:System.Reflection.AssemblyProduct("Get It Taxed")]
[assembly:System.Reflection.AssemblyVersion("$Version.0")]
[assembly:System.Reflection.AssemblyFileVersion("$Version.0")]
[assembly:System.Reflection.AssemblyInformationalVersion("$Version")]
"@ | Set-Content -Encoding UTF8 $launcherIdentity
& $compiler /nologo /target:winexe /platform:x64 /optimize+ /reference:System.Web.Extensions.dll /reference:System.Windows.Forms.dll "/out:$launcher" (Join-Path $PSScriptRoot 'Launcher.cs') $launcherIdentity
if ($LASTEXITCODE -ne 0) { throw 'Stable Windows launcher compilation failed' }

dotnet publish (Join-Path $root 'desktop/GetItTaxed.Desktop/GetItTaxed.Desktop.csproj') -c Release -r win-x64 --self-contained true -o $app -p:Version=$Version
if ($LASTEXITCODE -ne 0) { throw 'Desktop publish failed' }
foreach ($binary in @($launcher, (Join-Path $app 'GetItTaxed.Desktop.exe'))) {
    $identity = (Get-Item $binary).VersionInfo
    if ($identity.FileVersion -ne "$Version.0" -or $identity.ProductName -ne 'Get It Taxed') {
        throw "Published executable identity differs from release $Version."
    }
}
& (Join-Path $PSScriptRoot 'sign-authenticode.ps1') -Files @($launcher, (Join-Path $app 'GetItTaxed.Desktop.exe'))

$pythonZip = Join-Path $out 'python-3.12.10-embed-amd64.zip'
if (-not (Test-Path $pythonZip)) {
    Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip' -OutFile $pythonZip
}
$expected = '4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3'
if ((Get-FileHash $pythonZip -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) { throw 'Embedded runtime integrity check failed' }
Expand-Archive -Path $pythonZip -DestinationPath $engine -Force
New-Item -ItemType Directory -Force (Join-Path $engine 'Lib/site-packages') | Out-Null
python -m pip install --disable-pip-version-check --only-binary=:all: --target (Join-Path $engine 'Lib/site-packages') -r (Join-Path $root 'engine/requirements.txt')
if ($LASTEXITCODE -ne 0) { throw 'Bundled dependency build failed' }
Copy-Item -Recurse -Force (Join-Path $root 'engine/getittaxed') $engine
Get-ChildItem $engine -Directory -Filter '__pycache__' -Recurse | Remove-Item -Recurse -Force
@('python312.zip', '.', 'Lib/site-packages', 'import site') | Set-Content -Encoding ASCII (Join-Path $engine 'python312._pth')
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
python (Join-Path $root 'scripts/package_manifest.py') (Join-Path $out 'package') --version $Version
if ($LASTEXITCODE -ne 0) { throw 'Package manifest failed' }
$portable = Join-Path $out "GetItTaxed-$Version-Windows-x64.zip"
Compress-Archive -Path (Join-Path $out 'package/*') -DestinationPath $portable -Force
if (-not $SkipInstaller) {
    $iscc = Join-Path ${env:ProgramFiles(x86)} 'Inno Setup 6/ISCC.exe'
    if (-not (Test-Path $iscc)) { throw 'Build machine requires Inno Setup 6 (end users do not).' }
    & $iscc "/DAppVersion=$Version" "/DSourceDir=$app" "/DOutputDir=$out" (Join-Path $PSScriptRoot 'installer.iss')
    if ($LASTEXITCODE -ne 0) { throw 'Installer compilation failed' }
    $setup = Join-Path $out "GetItTaxed-$Version-Setup.exe"
    & (Join-Path $PSScriptRoot 'sign-authenticode.ps1') -Files @($setup)
    $installDir = Join-Path $out 'install-smoke'
    $installed = Start-Process -FilePath $setup -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/DIR=`"$installDir`"") -PassThru -Wait
    if ($installed.ExitCode -ne 0) { throw 'Clean-user installer failed' }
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
