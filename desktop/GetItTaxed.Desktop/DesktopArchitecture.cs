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
    [StructLayout(LayoutKind.Sequential)]
    private struct ProcessMachineInformation
    {
        public ushort ProcessMachine, Reserved;
        public uint MachineAttributes;
    }
    [DllImport("kernel32.dll", SetLastError = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool GetProcessInformation(IntPtr process, int informationClass,
        out ProcessMachineInformation information, uint informationSize);
    private static string Machine(ushort value) => value switch { 0x8664 => "x64", 0xaa64 => "arm64", 0x014c => "x86", _ => "unknown" };

    internal static JsonObject Snapshot()
    {
        string native, process, source;
        bool? emulated;
        ushort? wow64Machine = null, nativeMachineCode = null, explicitMachine = null;
        uint? machineAttributes = null;
        // IsWow64Process2 is only guaranteed from Windows 10 version 1709.
        // Older x64 systems use the runtime's host and process observations below.
        if (OperatingSystem.IsWindowsVersionAtLeast(10, 0, 16299))
        {
            if (!IsWow64Process2(GetCurrentProcess(), out ushort processMachine, out ushort nativeMachine))
                throw new System.ComponentModel.Win32Exception(Marshal.GetLastWin32Error());
            wow64Machine = processMachine; nativeMachineCode = nativeMachine;
            native = Machine(nativeMachine);
            process = processMachine == 0 ? native : Machine(processMachine);
            source = "IsWow64Process2";
            bool explicitObservation = false;
            try
            {
                // x64 on ARM64 has no WOW64 namespace. UNKNOWN from the older
                // API cannot distinguish x64 emulation from native ARM64.
                if (GetProcessInformation(GetCurrentProcess(), 9, out ProcessMachineInformation information,
                    (uint)Marshal.SizeOf<ProcessMachineInformation>()))
                {
                    explicitObservation = true;
                    explicitMachine = information.ProcessMachine; machineAttributes = information.MachineAttributes;
                    process = Machine(information.ProcessMachine);
                    if (processMachine != 0 && processMachine != information.ProcessMachine) process = "unknown";
                    source = "IsWow64Process2+GetProcessInformation(ProcessMachineTypeInfo)";
                }
            }
            catch (EntryPointNotFoundException) { }
            if (!explicitObservation && native == "arm64" && processMachine == 0)
            {
                process = "unknown";
                source = "IsWow64Process2; explicit ARM64 process-machine query unavailable";
                // Windows 10 lacks ProcessMachineTypeInfo. A native CLR is
                // separate evidence of the architecture of this running process.
                if (!OperatingSystem.IsWindowsVersionAtLeast(10, 0, 22000) &&
                    RuntimeInformation.ProcessArchitecture == Architecture.Arm64)
                {
                    process = "arm64";
                    source = "IsWow64Process2+RuntimeInformation.ProcessArchitecture";
                }
            }
            emulated = native == "unknown" || process == "unknown" ? null : native != process;
        }
        else
        {
            native = RuntimeInformation.OSArchitecture == Architecture.Arm ? "arm32" : RuntimeInformation.OSArchitecture.ToString().ToLowerInvariant();
            process = RuntimeInformation.ProcessArchitecture == Architecture.Arm ? "arm32" : RuntimeInformation.ProcessArchitecture.ToString().ToLowerInvariant();
            emulated = OperatingSystem.IsLinux() ? null : native != process;
            source = "RuntimeInformation";
        }
        string marker = Path.Combine(AppContext.BaseDirectory, "engine", "getittaxed", "release-platform.txt");
        return new JsonObject { ["native_arch"] = native, ["process_arch"] = process, ["emulated"] = emulated,
            ["source"] = source, ["wow64_process_machine"] = wow64Machine, ["native_machine"] = nativeMachineCode,
            ["explicit_process_machine"] = explicitMachine, ["machine_attributes"] = machineAttributes,
            ["payload_platform"] = File.Exists(marker) ? File.ReadAllText(marker).Trim() : null };
    }
}
