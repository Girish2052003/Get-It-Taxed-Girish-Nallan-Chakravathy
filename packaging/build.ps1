param([string]$Version = '0.1.0', [switch]$SkipInstaller)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$root = Split-Path -Parent $PSScriptRoot
$out = Join-Path $root 'artifacts'
$app = Join-Path $out 'package/app'
$engine = Join-Path $app 'engine'
New-Item -ItemType Directory -Force $out,$app,$engine | Out-Null

dotnet publish (Join-Path $root 'desktop/GetItTaxed.Desktop/GetItTaxed.Desktop.csproj') -c Release -r win-x64 --self-contained true -o $app -p:Version=$Version
if ($LASTEXITCODE -ne 0) { throw 'Desktop publish failed' }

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
& (Join-Path $engine 'python.exe') -m getittaxed self-test
if ($LASTEXITCODE -ne 0) { throw 'Bundled engine self-test failed' }
$smoke = Start-Process -FilePath (Join-Path $app 'GetItTaxed.Desktop.exe') -ArgumentList '--smoke-test' -PassThru
if (-not $smoke.WaitForExit(60000)) { $smoke.Kill(); throw 'Desktop smoke test timed out' }
if ($smoke.ExitCode -ne 0) { throw 'Desktop smoke test failed' }

$testData = Join-Path $out 'windows-demo'
& (Join-Path $engine 'python.exe') -m getittaxed demo --data-dir $testData | Tee-Object -FilePath (Join-Path $out 'bundled-demo-log.jsonl')
if ($LASTEXITCODE -ne 0) { throw 'Bundled end-to-end audit failed' }
python (Join-Path $root 'scripts/verify_demo.py') $testData
if ($LASTEXITCODE -ne 0) { throw 'Independent output verification failed' }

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
    $installDir = Join-Path $out 'install-smoke'
    $installed = Start-Process -FilePath $setup -ArgumentList @('/VERYSILENT','/SUPPRESSMSGBOXES','/NORESTART',"/DIR=`"$installDir`"") -PassThru -Wait
    if ($installed.ExitCode -ne 0) { throw 'Clean-user installer failed' }
    & (Join-Path $installDir 'app/engine/python.exe') -m getittaxed self-test
    if ($LASTEXITCODE -ne 0) { throw 'Installed engine smoke check failed' }
    $installedGui = Start-Process -FilePath (Join-Path $installDir 'app/GetItTaxed.Desktop.exe') -ArgumentList '--smoke-test' -PassThru
    if (-not $installedGui.WaitForExit(60000)) { $installedGui.Kill(); throw 'Installed desktop timed out' }
    if ($installedGui.ExitCode -ne 0) { throw 'Installed desktop failed' }
}
Get-ChildItem $out -File | Where-Object { $_.Extension -in '.zip','.exe' } | Get-FileHash -Algorithm SHA256 | Format-Table -AutoSize
