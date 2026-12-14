# Run in a disposable Windows CI session. Capture only the verified setup
# window. Never activate a button, send a keystroke or start installation.
#Requires -Version 7.0
param(
    [Parameter(Mandatory=$true)][string]$InputDirectory,
    [Parameter(Mandatory=$true)][string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if (-not $IsWindows) { throw 'Setup preview requires a Windows runner.' }

$receipt = Get-Content -Raw -LiteralPath (Join-Path $InputDirectory 'universal-build.json') | ConvertFrom-Json
if ($receipt.assembly_status -ne 'compiled' -or $receipt.product -ne 'Get It Taxed' -or
    $receipt.version -notmatch '^\d+\.\d+\.\d+$') { throw 'Expected a Get It Taxed universal build receipt.' }
$setup = Get-Item -LiteralPath (Join-Path $InputDirectory "GetItTaxed-$($receipt.version)-Setup.exe")
$hash = (Get-FileHash -LiteralPath $setup.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
if ($hash -ne $receipt.setup_sha256) { throw 'Setup does not match the build receipt.' }
$folder = (New-Item -ItemType Directory -Force -Path $OutputDirectory).FullName
$file = Join-Path $folder 'welcome.png'

Add-Type -AssemblyName System.Drawing
Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;
public static class SetupPreview {
    [StructLayout(LayoutKind.Sequential)]
    public struct Rect { public int Left, Top, Right, Bottom; }
    delegate bool Callback(IntPtr window, IntPtr context);
    [DllImport("user32.dll")] static extern bool EnumWindows(Callback callback, IntPtr context);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr window);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out int process);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr window, StringBuilder value, int length);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr window, out Rect rect);
    [DllImport("user32.dll")] public static extern bool PrintWindow(IntPtr window, IntPtr dc, uint options);

    public static IntPtr FindWizard(int[] processes) {
        IntPtr result = IntPtr.Zero;
        EnumWindows((window, context) => {
            int id;
            GetWindowThreadProcessId(window, out id);
            if (Array.IndexOf(processes, id) < 0 || !IsWindowVisible(window)) return true;
            var name = new StringBuilder(128);
            GetClassName(window, name, name.Capacity);
            if (name.ToString() != "TWizardForm") return true;
            result = window;
            return false;
        }, IntPtr.Zero);
        return result;
    }
}
'@

# Inno starts a setup child process. Restrict the search to this exact
# invocation and its direct children, even if another wizard is already open.
$process = Start-Process -FilePath $setup.FullName -ArgumentList @('/SP-', '/NORESTART') -PassThru
try {
    $deadline = [DateTime]::UtcNow.AddSeconds(70)
    while ([DateTime]::UtcNow -lt $deadline) {
        Start-Sleep -Milliseconds 700
        if ($process.HasExited) { throw "Setup exited before opening the wizard ($($process.ExitCode))." }
        $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$($process.Id)" |
            Select-Object -ExpandProperty ProcessId
        $window = [SetupPreview]::FindWizard([int[]](@($process.Id) + @($children)))
        if ($window -eq [IntPtr]::Zero) { continue }
        $bounds = [SetupPreview+Rect]::new()
        if (-not [SetupPreview]::GetWindowRect($window, [ref]$bounds)) { continue }
        $width = $bounds.Right - $bounds.Left
        $height = $bounds.Bottom - $bounds.Top
        if ($width -lt 420 -or $height -lt 300) { continue }
        foreach ($mode in @(2, 0)) {
            $bitmap = [System.Drawing.Bitmap]::new($width, $height, [System.Drawing.Imaging.PixelFormat]::Format24bppRgb)
            try {
                $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
                try {
                    $dc = $graphics.GetHdc()
                    try { $painted = [SetupPreview]::PrintWindow($window, $dc, $mode) }
                    finally { $graphics.ReleaseHdc($dc) }
                } finally { $graphics.Dispose() }
                if (-not $painted) { continue }
                # A successful PrintWindow alone can still return a blank
                # image. Check both the blue artwork and text contrast.
                $blue = 0
                $ink = 0
                $paper = 0
                for ($y = [int]($height * 0.1); $y -lt $height * 0.82; $y += 4) {
                    for ($x = 16; $x -lt $width * 0.93; $x += 4) {
                        $sample = $bitmap.GetPixel($x, $y)
                        if ($x -lt $width * 0.28 -and $sample.B -gt $sample.R + 32 -and $sample.B -gt $sample.G + 14) { $blue++ }
                        if ($x -gt $width * 0.38) {
                            if ($sample.GetBrightness() -lt 0.4) { $ink++ }
                            if ($sample.GetBrightness() -gt 0.65) { $paper++ }
                        }
                    }
                }
                if ($blue -lt 80 -or $ink -lt 12 -or $paper -lt 12) { continue }
                $bitmap.Save($file, [System.Drawing.Imaging.ImageFormat]::Png)
                [ordered]@{
                    version = $receipt.version
                    setup_sha256 = $hash
                    image_sha256 = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
                    width = $width
                    height = $height
                    page = 'Welcome'
                    installation_started = $false
                } | ConvertTo-Json | Set-Content -Encoding utf8 -LiteralPath (Join-Path $folder 'capture.json')
                Write-Output "Captured Get It Taxed $($receipt.version) welcome page at $width x $height."
                return
            } finally { $bitmap.Dispose() }
        }
    }
    throw 'No readable branded welcome page was captured within the time limit.'
} finally {
    if (-not $process.HasExited) { $process.Kill($true); $process.WaitForExit(10000) | Out-Null }
    $process.Dispose()
}
