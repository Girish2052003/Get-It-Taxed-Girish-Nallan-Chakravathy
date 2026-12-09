using System.Runtime.InteropServices;
using System.IO;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

internal static class DesktopArchitecture
{
    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool IsWow64Process2(IntPtr process, out ushort processMachine, out ushort nativeMachine);
    [DllImport("kernel32.dll")]
    private static extern IntPtr GetCurrentProcess();
    private static string Machine(ushort value) => value switch { 0x8664 => "x64", 0xaa64 => "arm64", 0x014c => "x86", _ => "unknown" };

    internal static JsonObject Snapshot()
    {
        string native, process, source;
        bool emulated;
        if (OperatingSystem.IsWindows())
        {
            if (!IsWow64Process2(GetCurrentProcess(), out ushort processMachine, out ushort nativeMachine))
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            native = Machine(nativeMachine); process = processMachine == 0 ? native : Machine(processMachine);
            emulated = processMachine != 0; source = "IsWow64Process2";
        }
        else
        {
            native = RuntimeInformation.OSArchitecture.ToString().ToLowerInvariant();
            process = RuntimeInformation.ProcessArchitecture.ToString().ToLowerInvariant();
            emulated = native != process; source = "RuntimeInformation";
        }
        string marker = Path.Combine(AppContext.BaseDirectory, "engine", "getittaxed", "release-platform.txt");
        return new JsonObject { ["native_arch"] = native, ["process_arch"] = process, ["emulated"] = emulated,
            ["source"] = source, ["payload_platform"] = File.Exists(marker) ? File.ReadAllText(marker).Trim() : null };
    }
}
