// Stable Windows launcher. The x64 build uses the Windows Framework compiler.
// ARM64 carries its own runtime. Neither launcher depends on the replaceable app directory.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using Forms = System.Windows.Forms;
#if NET10_0_OR_GREATER
using System.Text.Json;
#else
using System.Web.Script.Serialization;
#endif

internal static class Launcher
{
    private static readonly string Root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
    private static readonly string App = Path.Combine(Root, "app");
    private static readonly string Journal = Path.Combine(Root, "update-transaction.json");
    private const string PlatformMarker = "engine/getittaxed/release-platform.txt";
    private static readonly string[] NativeFiles = { "GetItTaxed.Desktop.exe", "engine/python.exe", "engine/python312.dll" };
    private static int WindowsBuild;

    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int MessageBoxW(IntPtr owner, string text, string caption, uint flags);

#if NET10_0_OR_GREATER
    // Keep the existing protocol's dictionary, array and integer types. Plain
    // deserialization into object would leave JsonElement values in the journal.
    private static object ReadValue(JsonElement value)
    {
        switch (value.ValueKind)
        {
            case JsonValueKind.Object:
                return value.EnumerateObject().ToDictionary(item => item.Name, item => ReadValue(item.Value), StringComparer.Ordinal);
            case JsonValueKind.Array: return value.EnumerateArray().Select(ReadValue).ToArray();
            case JsonValueKind.String: return value.GetString();
            case JsonValueKind.Number: return value.GetInt64();
            case JsonValueKind.True: return true;
            case JsonValueKind.False: return false;
            case JsonValueKind.Null: return null;
            default: throw new InvalidDataException("Invalid update metadata.");
        }
    }

    private static Dictionary<string, object> ParseObject(string text)
    {
        using (var document = JsonDocument.Parse(text))
            return (Dictionary<string, object>)ReadValue(document.RootElement);
    }

    private static string ToJson(Dictionary<string, object> value) { return JsonSerializer.Serialize(value); }
#else
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 32 * 1024 * 1024 };
    private static Dictionary<string, object> ParseObject(string text) { return Json.Deserialize<Dictionary<string, object>>(text); }
    private static string ToJson(Dictionary<string, object> value) { return Json.Serialize(value); }
#endif

    // Framework version APIs can report compatibility-mode OS versions.
    // Ask Windows directly, including when started from an extracted ZIP.
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct NativeWindowsVersion
    {
        public int Size, Major, Minor, Build, Platform;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string ServicePack;
    }

    [DllImport("ntdll.dll", ExactSpelling = true)]
    private static extern int RtlGetVersion(ref NativeWindowsVersion version);

    // The replaceable WPF app has already closed. Keep this window and its UI
    // thread entirely in the stable launcher while it verifies and swaps files.
    private sealed class ActivationProgress : IDisposable
    {
        private readonly Thread ui;
        private volatile int percent = 90;
        private volatile string stage = "Waiting for Get It Taxed to close";
        private volatile bool finished;

        internal ActivationProgress()
        {
            ui = new Thread(Show) { IsBackground = true };
            ui.SetApartmentState(ApartmentState.STA);
            ui.Start();
        }

        internal void Report(int value, string text)
        {
            stage = text;
            percent = value;
        }

        private void Show()
        {
            try
            {
                Forms.Application.EnableVisualStyles();
                using (var window = new Forms.Form { Text = "Updating Get It Taxed", Width = 470, Height = 162,
                    ControlBox = false, FormBorderStyle = Forms.FormBorderStyle.FixedDialog,
                    StartPosition = Forms.FormStartPosition.CenterScreen })
                using (var timer = new Forms.Timer { Interval = 100 })
                {
                    var message = new Forms.Label { Left = 22, Top = 18, Width = 416, Height = 40 };
                    var bar = new Forms.ProgressBar { Left = 22, Top = 62, Width = 416, Height = 20 };
                    window.Controls.Add(message);
                    window.Controls.Add(bar);
                    Action render = delegate {
                        bar.Value = percent;
                        message.Text = bar.Value + "%   " + stage;
                    };
                    render();
                    timer.Tick += delegate {
                        render();
                        if (finished) window.Close();
                    };
                    timer.Start();
                    Forms.Application.Run(window);
                }
            }
            catch (Exception ex) { Log("Update progress window unavailable: " + ex.GetType().Name); }
        }

        public void Dispose()
        {
            finished = true;
            ui.Join(2000);
        }
    }

    private static void Report(ActivationProgress view, int value, string text)
    {
        if (view != null) view.Report(value, text);
    }

    // A live desktop still owns its files. Leave the journal for recovery on
    // the next launch instead of renaming files under a running user session.
    private sealed class DesktopStillOpen : Exception { }

    [STAThread]
    private static int Main(string[] args)
    {
        bool quiet = args.Contains("--no-launch") || args.Contains("--recover-only");
        bool silentErrors = quiet || args.Contains("--smoke-test") || args.Contains("--integration-test") || args.Contains("--architecture");
        bool activation = args.Contains("--activate");
        try
        {
            var os = new NativeWindowsVersion { Size = Marshal.SizeOf(typeof(NativeWindowsVersion)) };
            if (!Environment.Is64BitProcess || RtlGetVersion(ref os) != 0 ||
                os.Major < 10 || (os.Major == 10 && os.Build < 10240))
            {
                if (!silentErrors) MessageBoxW(IntPtr.Zero, "Get It Taxed requires 64-bit Windows 10 or Windows 11 on x64 or ARM64.",
                    "Get It Taxed", 0x10);
                return 2;
            }
            WindowsBuild = os.Major == 10 ? os.Build : int.MaxValue;
            int architectureArgument = Array.IndexOf(args, "--architecture");
            if (architectureArgument >= 0)
            {
                if (args.Length != 2 || architectureArgument != 0 || string.IsNullOrWhiteSpace(args[1]))
                    throw new InvalidDataException("Use --architecture followed by a JSON output path.");
                var architecture = ArchitectureSnapshot();
                string diagnosticPath = Path.GetFullPath(args[1]);
                try
                {
                    architecture["payload_platform"] = ValidatePayload(App, null);
                    architecture["launcher_execution_mode"] = ValidateLauncherArchitecture(architecture, Convert.ToString(architecture["payload_platform"]));
                    architecture["payload_validated"] = true;
                }
                catch (Exception exception)
                {
                    architecture["payload_validated"] = false;
                    architecture["validation_error"] = exception.GetType().Name + ": " + exception.Message;
                    File.WriteAllText(diagnosticPath, ToJson(architecture), new UTF8Encoding(false));
                    throw;
                }
                File.WriteAllText(diagnosticPath, ToJson(architecture), new UTF8Encoding(false));
                return 0;
            }
            bool failed = false;
            string target = null;
            using (var view = activation && !silentErrors ? new ActivationProgress() : null)
            using (FileStream updateLock = Lock())
            {
                if (activation)
                {
                    try { Activate(view, ref target); }
                    catch (DesktopStillOpen) { throw; }
                    catch (Exception exception)
                    {
                        Log("Update failed: " + exception.GetType().Name + ": " + exception.Message);
                        Report(view, 99, "Restoring your previous installation");
                        Recover();
                        failed = true;
                    }
                }
                else if (File.Exists(Journal))
                {
                    failed = Convert.ToString(ReadJournal()["state"]) != "committed";
                    Recover();
                }
            }
            if (failed && (activation || !silentErrors))
            {
                if (!silentErrors)
                {
                    MessageBoxW(IntPtr.Zero, "The update did not finish. Get It Taxed will open the previous version. " +
                        "Close any other copies and try again. If this keeps happening, run the latest installer. " +
                        "Your audit files are separate. Details are in update-recovery.log.", "Get It Taxed update", 0x30);
                    StartDesktop(new string[0], false, target, "failed");
                }
                return activation ? 1 : 0;
            }
            if (activation && !silentErrors) return 0; // The actual desktop acknowledged startup.
            if (quiet) return 0;
            return StartDesktop(args.Where(a => a != "--activate").ToArray(),
                args.Contains("--smoke-test") || args.Contains("--integration-test"));
        }
        catch (DesktopStillOpen)
        {
            Log("Restart could not be confirmed. Waiting for the desktop to close before recovery.");
            if (!silentErrors) MessageBoxW(IntPtr.Zero, "Get It Taxed could not confirm the restart. Close the app and open it again " +
                "to complete recovery. Your files have not been moved while the app is running.", "Get It Taxed update", 0x30);
            return 2;
        }
        catch (Exception exception)
        {
            Log("Launch failed: " + exception.GetType().Name + ": " + exception.Message);
            if (!silentErrors) MessageBoxW(IntPtr.Zero, "Get It Taxed could not start or restore its previous installation. Run the installer again to repair the application. Your audit files remain in their separate data folder.",
                "Get It Taxed", 0x10);
            return 2;
        }
    }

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

    [StructLayout(LayoutKind.Sequential)]
    private struct SystemInfo
    {
        public ushort Architecture, Reserved;
        public uint PageSize;
        public IntPtr MinimumAddress, MaximumAddress, ActiveProcessorMask;
        public uint Processors, ProcessorType, AllocationGranularity;
        public ushort ProcessorLevel, ProcessorRevision;
    }

    [DllImport("kernel32.dll")]
    private static extern void GetNativeSystemInfo(out SystemInfo info);

    private static string MachineArchitecture(ushort machine)
    {
        if (machine == 0x8664) return "x64";
        if (machine == 0xaa64) return "arm64";
        if (machine == 0x014c) return "x86";
        return "unknown";
    }

    private static Dictionary<string, object> ArchitectureSnapshot()
    {
#if NET10_0_OR_GREATER
        // A bundled assembly has no individual file location. Inspect the running apphost.
        string deployedLauncher = Environment.ProcessPath;
#else
        string deployedLauncher = typeof(Launcher).Assembly.Location;
#endif
        string launcherArch = PeArchitecture(deployedLauncher);
        string native = "unknown", process = "unknown", source = "unavailable";
        ushort processMachine, nativeMachine;
        object wow64Machine = null, nativeMachineCode = null, explicitMachine = null, machineAttributes = null;
        bool measured = false;
        try
        {
            if (IsWow64Process2(GetCurrentProcess(), out processMachine, out nativeMachine))
            {
                native = MachineArchitecture(nativeMachine);
                process = processMachine == 0 ? native : MachineArchitecture(processMachine);
                source = "IsWow64Process2";
                wow64Machine = processMachine;
                nativeMachineCode = nativeMachine;
                bool explicitObservation = false;
                try
                {
                    ProcessMachineInformation information;
                    if (GetProcessInformation(GetCurrentProcess(), 9, out information,
                        (uint)Marshal.SizeOf(typeof(ProcessMachineInformation))))
                    {
                        explicitObservation = true;
                        explicitMachine = information.ProcessMachine;
                        machineAttributes = information.MachineAttributes;
                        process = MachineArchitecture(information.ProcessMachine);
                        if (processMachine != 0 && processMachine != information.ProcessMachine) process = "unknown";
                        source = "IsWow64Process2+GetProcessInformation(ProcessMachineTypeInfo)";
                    }
                }
                catch (EntryPointNotFoundException) { }
                if (!explicitObservation && native == "arm64" && processMachine == 0)
                {
                    process = "unknown";
                    source = "IsWow64Process2; explicit ARM64 process-machine query unavailable";
#if NET10_0_OR_GREATER
                    // Windows 10 has no ProcessMachineTypeInfo. Require the native
                    // ARM64 apphost and running CLR to agree with the reported host.
                    if (WindowsBuild < 22000 && launcherArch == "arm64" &&
                        RuntimeInformation.ProcessArchitecture == Architecture.Arm64)
                    {
                        process = "arm64";
                        source = "IsWow64Process2+process_PE+RuntimeInformation.ProcessArchitecture";
                    }
#endif
                }
                measured = true;
            }
        }
        catch (EntryPointNotFoundException) { }
        if (!measured)
        {
            SystemInfo info;
            GetNativeSystemInfo(out info);
            // Before Windows 10 1709, IsWow64Process2 was not guaranteed and
            // Windows did not ship x64 emulation on ARM64. Later hosts must
            // not use a possibly emulated Intel result as native evidence.
            native = info.Architecture == 12 ? "arm64" : "unknown";
            using (Process current = Process.GetCurrentProcess()) process = PeArchitecture(current.MainModule.FileName);
            if (WindowsBuild < 16299 && info.Architecture == 9 && process == "x64" && launcherArch == "x64")
                native = "x64";
            source = "GetNativeSystemInfo+process_PE";
        }
        return new Dictionary<string, object> {
            { "system", "Windows" }, { "native_arch", native }, { "process_arch", process },
            { "emulated", native == "unknown" || process == "unknown" ? (object)null : native != process }, { "source", source },
            { "wow64_process_machine", wow64Machine }, { "native_machine", nativeMachineCode },
            { "explicit_process_machine", explicitMachine }, { "machine_attributes", machineAttributes },
            { "launcher_pe_arch", launcherArch }, { "launcher_managed_il", IsManagedIl(deployedLauncher) },
            { "runtime_major", Environment.Version.Major }, { "runtime_version", Environment.Version.ToString() }
        };
    }

    private static bool IsManagedIl(string path)
    {
        using (var stream = File.OpenRead(path))
        using (var reader = new BinaryReader(stream))
        {
            stream.Position = 60;
            uint pe = reader.ReadUInt32();
            stream.Position = pe + 6;
            ushort sections = reader.ReadUInt16();
            stream.Position = pe + 20;
            ushort optionalSize = reader.ReadUInt16();
            long optional = pe + 24;
            stream.Position = optional;
            ushort magic = reader.ReadUInt16();
            long directories = optional + (magic == 0x20b ? 112 : 96);
            if (sections == 0 || sections > 96 || directories + 15 * 8 > optional + optionalSize || optional + optionalSize > stream.Length) return false;
            stream.Position = directories - 4;
            if (reader.ReadUInt32() <= 14) return false;
            stream.Position = directories + 14 * 8;
            uint rva = reader.ReadUInt32(), size = reader.ReadUInt32();
            if (rva == 0 || size < 72) return false;
            for (int index = 0; index < sections; index++)
            {
                long section = optional + optionalSize + index * 40;
                if (section + 40 > stream.Length) return false;
                stream.Position = section + 8;
                uint virtualSize = reader.ReadUInt32(), virtualAddress = reader.ReadUInt32(), rawSize = reader.ReadUInt32(), raw = reader.ReadUInt32();
                if (rva < virtualAddress || (ulong)rva - virtualAddress >= Math.Max(virtualSize, rawSize)) continue;
                ulong displacement = (ulong)rva - virtualAddress;
                if (displacement + 72 > rawSize || (ulong)raw + displacement + 72 > (ulong)stream.Length) return false;
                stream.Position = (long)((ulong)raw + displacement + 16);
                uint flags = reader.ReadUInt32();
                stream.Position = (long)((ulong)raw + displacement + 64);
                uint nativeHeader = reader.ReadUInt32(), nativeSize = reader.ReadUInt32();
                return (flags & 1) != 0 && (flags & (2 | 0x10 | 0x20000)) == 0 && nativeHeader == 0 && nativeSize == 0;
            }
            return false;
        }
    }

    private static string ValidateLauncherArchitecture(Dictionary<string, object> host, string platform)
    {
        string target = SupportedPlatform(platform).Substring(4);
        if (Convert.ToString(host["launcher_pe_arch"]) != target)
            throw new InvalidDataException("The stable launcher PE and application payload have different architectures. Run the matching installer.");
        string native = Convert.ToString(host["native_arch"]), process = Convert.ToString(host["process_arch"]);
        if (native != "x64" && native != "arm64") throw new InvalidDataException("The native operating system architecture is not supported.");
        bool? emulated = host["emulated"] as bool?;
        if (native == target && process == target && emulated == false) return "native";
        if (target == "x64" && native == "arm64" && process == "x64" && emulated == true) return "emulated_compatibility";
        // A native ARM64 managed bootstrap is accepted only when the explicit
        // process-machine API measures ARM64. A zero WOW64 machine alone does
        // not establish this case. The apphost/Python are checked separately.
        if (target == "x64" && native == "arm64" && process == "arm64" && emulated == false
            && Convert.ToString(host["source"]) == "IsWow64Process2+GetProcessInformation(ProcessMachineTypeInfo)" && Convert.ToInt32(host["runtime_major"]) == 4
            && host["launcher_managed_il"] is bool && (bool)host["launcher_managed_il"])
            return "native_arm64_managed_bootstrap";
        throw new InvalidDataException("The measured stable-launcher execution is incompatible with its deployed application payload.");
    }

    private static string PeArchitecture(string path)
    {
        using (var stream = File.OpenRead(path))
        using (var reader = new BinaryReader(stream))
        {
            if (stream.Length < 64 || reader.ReadUInt16() != 0x5a4d) throw new InvalidDataException("Invalid native DOS/PE header.");
            stream.Position = 60;
            uint offset = reader.ReadUInt32();
            if (offset < 64 || offset > 1024 * 1024 || stream.Length < offset + 26) throw new InvalidDataException("Invalid PE header offset.");
            stream.Position = offset;
            if (reader.ReadUInt32() != 0x00004550) throw new InvalidDataException("Invalid native PE signature.");
            string architecture = MachineArchitecture(reader.ReadUInt16());
            stream.Position = offset + 20;
            ushort optionalSize = reader.ReadUInt16();
            stream.Position = offset + 24;
            ushort magic = reader.ReadUInt16();
            if (architecture == "unknown" || optionalSize < 2 || magic != (architecture == "x86" ? 0x10b : 0x20b))
                throw new InvalidDataException("Unsupported native PE architecture.");
            return architecture;
        }
    }

    private static string SupportedPlatform(object value)
    {
        string platform = Convert.ToString(value);
        if (platform != "win-x64" && platform != "win-arm64") throw new InvalidDataException("Unsupported application platform.");
        return platform;
    }

    private static string ValidatePayload(string directory, string expected)
    {
        string actual = SupportedPlatform("win-" + PeArchitecture(Path.Combine(directory, NativeFiles[0])));
        if (expected != null && SupportedPlatform(expected) != actual)
            throw new InvalidDataException("The release platform differs from its native application binaries.");
        string marker = Path.Combine(directory, PlatformMarker.Replace('/', Path.DirectorySeparatorChar));
        if (File.Exists(marker))
        {
            if (new FileInfo(marker).Length > 64 || File.ReadAllText(marker, Encoding.ASCII).Trim() != actual)
                throw new InvalidDataException("The release platform marker differs from its native application binaries.");
        }
        foreach (string relative in NativeFiles)
            if ("win-" + PeArchitecture(Path.Combine(directory, relative.Replace('/', Path.DirectorySeparatorChar))) != actual)
                throw new InvalidDataException("The release mixes incompatible native application components.");
        // Bind the installation to the deployed executable identity. The CLR's
        // measured execution architecture is recorded and checked separately.
        var host = ArchitectureSnapshot();
        ValidateLauncherArchitecture(host, actual);
        return actual;
    }

    private static FileStream Lock()
    {
        DateTime deadline = DateTime.UtcNow.AddSeconds(150);
        while (true)
        {
            try { return new FileStream(Path.Combine(Root, "update.lock"), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
            catch (IOException) { if (DateTime.UtcNow >= deadline) throw; Thread.Sleep(150); }
        }
    }

    private static Dictionary<string, object> ReadJournal()
    {
        if (new FileInfo(Journal).Length > 1024 * 1024) throw new InvalidDataException("Oversized update journal.");
        Dictionary<string, object> value = ParseObject(File.ReadAllText(Journal, Encoding.UTF8));
        if (Convert.ToInt32(value["protocol"]) != 1) throw new InvalidDataException("Unsupported launcher protocol.");
        string operation = Convert.ToString(value["operation"]);
        if (operation != "install" && operation != "rollback") throw new InvalidDataException("Unknown update operation.");
        string expectedIncoming = operation == "install" ? ".update-staging/app" : "rollback";
        string expectedBackup = operation == "install" ? "rollback" : "rollback-failed";
        if (Convert.ToString(value["incoming"]) != expectedIncoming || Convert.ToString(value["backup"]) != expectedBackup)
            throw new InvalidDataException("Update paths are not recognized.");
        string state = Convert.ToString(value["state"]);
        if (!new[] { "prepared", "move_old", "move_new", "testing", "committed" }.Contains(state))
            throw new InvalidDataException("Update state is not recognized.");
        if (value.ContainsKey("platform")) SupportedPlatform(value["platform"]);
        return value;
    }

    private static void SaveJournal(Dictionary<string, object> value, string state)
    {
        value["state"] = state;
        string temporary = Journal + ".tmp";
        byte[] bytes = Encoding.UTF8.GetBytes(ToJson(value));
        using (FileStream file = new FileStream(temporary, FileMode.Create, FileAccess.Write, FileShare.None))
        { file.Write(bytes, 0, bytes.Length); file.Flush(true); }
        if (File.Exists(Journal)) File.Replace(temporary, Journal, null);
        else File.Move(temporary, Journal);
    }

    private static void WaitForOwners(Dictionary<string, object> journal)
    {
        var ids = ((System.Collections.IEnumerable)journal["wait_pids"]).Cast<object>().Select(Convert.ToInt32).Distinct().ToArray();
        DateTime deadline = DateTime.UtcNow.AddSeconds(90);
        while (ids.Any(IsAlive))
        {
            if (DateTime.UtcNow >= deadline) throw new IOException("The audit app did not close; update cancelled.");
            Thread.Sleep(150);
        }
    }

    private static bool IsAlive(int id)
    {
        try { using (Process process = Process.GetProcessById(id)) return !process.HasExited; }
        catch (ArgumentException) { return false; }
    }

    private static string Hash(string path)
    {
        using (SHA256 hash = SHA256.Create())
        using (FileStream file = File.OpenRead(path))
            return BitConverter.ToString(hash.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
    }

    private static string VerifyFiles(string directory, string manifestHash)
    {
        string manifestFile = Path.Combine(directory, "installed-release.json");
        if (!File.Exists(manifestFile) || Hash(manifestFile) != manifestHash) throw new InvalidDataException("The staged release manifest changed.");
        if (new FileInfo(manifestFile).Length > 16 * 1024 * 1024) throw new InvalidDataException("Oversized release manifest.");
        var manifest = ParseObject(File.ReadAllText(manifestFile, Encoding.UTF8));
        var files = (Dictionary<string, object>)manifest["files"];
        string[] required = { "app/GetItTaxed.Desktop.exe", "app/GetItTaxed.Desktop.dll", "app/GetItTaxed.Desktop.runtimeconfig.json",
            "app/engine/python.exe", "app/engine/python312.dll", "app/engine/python312.zip", "app/engine/python312._pth",
            "app/engine/getittaxed/__init__.py", "app/engine/getittaxed/__main__.py", "app/engine/getittaxed/service.py" };
        if (required.Any(path => !files.ContainsKey(path))) throw new InvalidDataException("The release is missing required application components.");
        string prefix = Path.GetFullPath(directory).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        if ((File.GetAttributes(directory) & FileAttributes.ReparsePoint) != 0)
            throw new InvalidDataException("A release directory cannot be a filesystem link.");
        var expected = new HashSet<string>(files.Keys, StringComparer.OrdinalIgnoreCase);
        if (expected.Contains("app/installed-release.json")) throw new InvalidDataException("The local release receipt cannot be a signed application file.");
        var directories = new Stack<string>();
        directories.Push(directory);
        while (directories.Count > 0)
        {
            foreach (string entry in Directory.EnumerateFileSystemEntries(directories.Pop()))
            {
                FileAttributes attributes = File.GetAttributes(entry);
                if ((attributes & FileAttributes.ReparsePoint) != 0) throw new InvalidDataException("A release contains a filesystem link.");
                if ((attributes & FileAttributes.Directory) != 0) { directories.Push(entry); continue; }
                string relative = Path.GetFullPath(entry).Substring(prefix.Length).Replace(Path.DirectorySeparatorChar, '/');
                if (relative != "installed-release.json" && !expected.Contains("app/" + relative))
                    throw new InvalidDataException("The release contains an unlisted application file.");
            }
        }
        foreach (var item in files)
        {
            if (!item.Key.StartsWith("app/", StringComparison.Ordinal) || item.Key.Contains("\\") || item.Key.Contains(":"))
                throw new InvalidDataException("Unsafe release path.");
            string path = Path.GetFullPath(Path.Combine(directory, item.Key.Substring(4).Replace('/', Path.DirectorySeparatorChar)));
            if (!path.StartsWith(prefix, StringComparison.OrdinalIgnoreCase) || !File.Exists(path) || Hash(path) != Convert.ToString(item.Value))
                throw new InvalidDataException("The staged release content changed.");
        }
        return ValidatePayload(directory, SupportedPlatform(manifest["platform"]));
    }

    private static string VerifiedVersion(string directory)
    {
        var manifest = ParseObject(File.ReadAllText(Path.Combine(directory, "installed-release.json"), Encoding.UTF8));
        string version = Convert.ToString(manifest["version"]);
        var binary = FileVersionInfo.GetVersionInfo(Path.Combine(directory, "GetItTaxed.Desktop.exe"));
        string actual = new Version(binary.FileMajorPart, binary.FileMinorPart, binary.FileBuildPart).ToString(3);
        if (version != actual) throw new InvalidDataException("The selected release version differs from the desktop executable.");
        return actual;
    }

    private static void Activate(ActivationProgress view, ref string target)
    {
        if (!File.Exists(Journal)) throw new InvalidDataException("No prepared update was found.");
        var journal = ReadJournal();
        if (Convert.ToString(journal["state"]) != "prepared") { Recover(); throw new InvalidDataException("An interrupted update was restored; prepare the update again."); }
        bool rollback = Convert.ToString(journal["operation"]) == "rollback";
        WaitForOwners(journal);
        string incoming = Path.Combine(Root, Convert.ToString(journal["incoming"]).Replace('/', Path.DirectorySeparatorChar));
        string backup = Path.Combine(Root, Convert.ToString(journal["backup"]));
        string manifestHash = Convert.ToString(journal["manifest_sha256"]);
        Report(view, 91, "Checking the selected version and its files");
        string incomingPlatform = VerifyFiles(incoming, manifestHash);
        target = VerifiedVersion(incoming);
        if (!Directory.Exists(App)) throw new DirectoryNotFoundException("The current application is missing.");
        Report(view, 93, "Checking the backup for your current installation");
        string currentPlatform = VerifyFiles(App, Convert.ToString(journal["previous_manifest_sha256"]));
        if (incomingPlatform != currentPlatform || (journal.ContainsKey("platform") && Convert.ToString(journal["platform"]) != currentPlatform))
            throw new InvalidDataException("An update cannot change the installed application architecture.");
        // A crash before move_old leaves app intact. Afterwards recovery always chooses backup.
        Report(view, 94, "Saving the current version for recovery");
        if (Directory.Exists(backup)) Directory.Delete(backup, true);
        SaveJournal(journal, "move_old");
        Directory.Move(App, backup);
        Report(view, 95, (rollback ? "Restoring " : "Installing ") + "Get It Taxed " + target);
        SaveJournal(journal, "move_new");
        Directory.Move(incoming, App);
        SaveJournal(journal, "testing");
        Report(view, 96, "Verifying the installed files");
        VerifyFiles(App, manifestHash);
        if (VerifiedVersion(App) != target) throw new InvalidDataException("The installed version changed during activation.");
        Report(view, 97, "Testing the desktop and audit engine");
        if (StartDesktop(new[] { "--smoke-test" }, true) != 0) throw new InvalidDataException("The new desktop could not initialize its private audit engine.");
        if (view == null)
        {
            Commit(journal, target);
            return;
        }

        Report(view, 98, "Opening Get It Taxed " + target);
        // A rollback may target a release predating the readiness event. That
        // path still needs its own successful smoke probe and a visible window.
        string name = rollback ? null : @"Local\GetItTaxed.UpdateReady." + Guid.NewGuid().ToString("N");
        using (var ready = name == null ? null : new EventWaitHandle(false, EventResetMode.ManualReset, name))
        using (var desktop = StartProcess(new string[0], target, rollback ? "rolled_back" : "installed", name))
        {
            try
            {
                Report(view, 99, "Confirming that version " + target + " has started");
                var elapsed = Stopwatch.StartNew();
                while (true)
                {
                    if (desktop.WaitForExit(100)) throw new InvalidDataException("The desktop closed during restart.");
                    if (ready != null ? ready.WaitOne(0) : HasMainWindow(desktop)) break;
                    if (elapsed.Elapsed >= TimeSpan.FromSeconds(90)) throw new TimeoutException("The desktop did not confirm startup.");
                }
                if (ready != null) Log("Restarted desktop confirmed settings and engine for version " + target);
                Commit(journal, target);
            }
            catch (Exception)
            {
                if (!desktop.HasExited) throw new DesktopStillOpen();
                throw;
            }
        }
        Report(view, 100, "Get It Taxed " + target + " is ready");
        Thread.Sleep(650);
    }

    private static bool HasMainWindow(Process process)
    {
        process.Refresh();
        return process.MainWindowHandle != IntPtr.Zero;
    }

    private static void Commit(Dictionary<string, object> journal, string target)
    {
        SaveJournal(journal, "committed");
        File.Delete(Journal);
        Log("Update committed after desktop/private-engine health verification. Version " + target);
    }

    private static void Recover()
    {
        if (!File.Exists(Journal)) return;
        var journal = ReadJournal();
        string state = Convert.ToString(journal["state"]);
        string backup = Path.Combine(Root, Convert.ToString(journal["backup"]));
        if (state == "committed")
        {
            if (!Directory.Exists(App)) throw new DirectoryNotFoundException("The committed application is missing.");
            VerifyFiles(App, Convert.ToString(journal["manifest_sha256"]));
            File.Delete(Journal);
            return;
        }
        // Prepared means no rename happened; an older rollback directory may still exist.
        if (state != "prepared" && Directory.Exists(backup))
        {
            string previousPlatform = VerifyFiles(backup, Convert.ToString(journal["previous_manifest_sha256"]));
            if (journal.ContainsKey("platform") && previousPlatform != Convert.ToString(journal["platform"]))
                throw new InvalidDataException("The recovery baseline has an incompatible platform.");
            string failed = Path.Combine(Root, ".failed-update");
            if (Directory.Exists(failed)) Directory.Delete(failed, true);
            if (Directory.Exists(App)) Directory.Move(App, failed);
            Directory.Move(backup, App);
            Log("An interrupted or unsuccessful update was rolled back.");
        }
        if (!Directory.Exists(App)) throw new DirectoryNotFoundException("There is no complete application to recover.");
        File.Delete(Journal);
    }

    private static string Quote(string value)
    {
        // Windows CommandLineToArgvW quoting, including trailing slashes before the quote.
        var text = new StringBuilder("\"");
        int slashes = 0;
        foreach (char character in value)
        {
            if (character == '\\') { slashes++; continue; }
            if (character == '"') { text.Append('\\', slashes * 2 + 1); text.Append('"'); }
            else { text.Append('\\', slashes); text.Append(character); }
            slashes = 0;
        }
        text.Append('\\', slashes * 2); text.Append('"');
        return text.ToString();
    }

    private static Process StartProcess(string[] arguments, string target, string result, string ready)
    {
        ValidatePayload(App, null);
        var start = new ProcessStartInfo(Path.Combine(App, "GetItTaxed.Desktop.exe"), string.Join(" ", arguments.Select(Quote)))
        { UseShellExecute = false, WorkingDirectory = App };
        foreach (string key in new[] { "GETITTAXED_UPDATE_TARGET", "GETITTAXED_UPDATE_RESULT", "GETITTAXED_UPDATE_READY" })
            start.EnvironmentVariables.Remove(key);
        if (target != null) start.EnvironmentVariables["GETITTAXED_UPDATE_TARGET"] = target;
        if (result != null) start.EnvironmentVariables["GETITTAXED_UPDATE_RESULT"] = result;
        if (ready != null) start.EnvironmentVariables["GETITTAXED_UPDATE_READY"] = ready;
        var process = Process.Start(start);
        if (process == null) throw new InvalidOperationException("The Windows desktop process did not start.");
        return process;
    }

    private static int StartDesktop(string[] arguments, bool wait, string target = null, string result = null)
    {
        using (Process process = StartProcess(arguments, target, result, null))
        {
            if (!wait) return 0;
            if (!process.WaitForExit(arguments.Contains("--integration-test") ? 240000 : 60000))
            {
                // /T also ends the private engine and its workers, so rollback can move their files.
                string taskkill = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.System), "taskkill.exe");
                using (Process killer = Process.Start(new ProcessStartInfo(taskkill, "/PID " + process.Id + " /T /F") { UseShellExecute = false, CreateNoWindow = true }))
                    killer.WaitForExit(10000);
                throw new TimeoutException("The application health probe did not finish.");
            }
            return process.ExitCode;
        }
    }

    private static void Log(string value)
    {
        try { File.AppendAllText(Path.Combine(Root, "update-recovery.log"), DateTime.UtcNow.ToString("o") + " " + value + Environment.NewLine); }
        catch (IOException) { }
    }
}
