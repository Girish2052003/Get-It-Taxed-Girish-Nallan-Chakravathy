using Microsoft.Win32;
using System.IO;
using System.Security;

namespace GetItTaxed.Desktop;

// These two Windows preferences are independent of assistant access. In
// particular, upgrading a 0.9.1 pairing never opts a user into background work.
internal readonly record struct BackgroundOptions(bool KeepRunning, bool StartWithWindows)
{
    internal const string LoginArgument = "--background";
    private const string Run = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string Entry = "GetItTaxed.Desktop";
    private const string Preferences = @"Software\GetItTaxed\Desktop";
    private const string Options = "BackgroundOptions";
    private static readonly string Launcher = Path.GetFullPath(
        Path.Combine(AppContext.BaseDirectory, "..", "GetItTaxed.Launcher.exe"));

    internal static BackgroundOptions Read()
    {
        try { return Read(Registry.CurrentUser, Launcher); }
        catch (Exception ex) when (ex is IOException or SecurityException or UnauthorizedAccessException)
        {
            // Fail closed on locked-down or unavailable profiles.
            return default;
        }
    }

    internal static bool HasChoice()
    {
        try { return HasChoice(Registry.CurrentUser); }
        catch (Exception ex) when (ex is IOException or SecurityException or UnauthorizedAccessException)
        {
            // A restricted profile might contain an explicit opt-out.
            return true;
        }
    }

    private static bool HasChoice(RegistryKey root)
    {
        using var settings = root.OpenSubKey(Preferences);
        return settings?.GetValue(Options) is not null;
    }

    private static string Command(string launcher) => $"\"{launcher}\" {LoginArgument}";

    private static BackgroundOptions Read(RegistryKey root, string launcher)
    {
        using var settings = root.OpenSubKey(Preferences);
        if (settings?.GetValue(Options) is not int flags || flags is < 0 or > 3) return default;
        using var run = root.OpenSubKey(Run);
        bool registered = (flags & 2) != 0 && File.Exists(launcher) &&
            string.Equals(run?.GetValue(Entry, null, RegistryValueOptions.DoNotExpandEnvironmentNames) as string,
                Command(launcher), StringComparison.OrdinalIgnoreCase);
        return new((flags & 1) != 0, registered);
    }

    internal void Save() => Save(Registry.CurrentUser, Launcher);

    private void Save(RegistryKey root, string launcher)
    {
        // Keep the updater and rollback launcher in the startup path. The
        // engine, plugin package and account are never command-line arguments.
        string command = Command(launcher);
        if (StartWithWindows && (!File.Exists(launcher) || command.Length > 260))
            throw new IOException("Windows cannot register the installed launcher.");
        using var settings = root.CreateSubKey(Preferences);
        using var current = root.OpenSubKey(Run);
        var existing = current?.GetValue(Entry, null, RegistryValueOptions.DoNotExpandEnvironmentNames);
        bool owned = string.Equals(existing as string, command, StringComparison.OrdinalIgnoreCase);
        if (StartWithWindows && existing is not null && !owned)
            throw new IOException("A different program is registered under this startup name.");

        // Update the Run entry only when it actually changes. An administrator
        // blocking Run writes should still permit the close-to-tray preference.
        using var update = StartWithWindows != owned ? root.CreateSubKey(Run) : null;
        if (update is not null)
        {
            if (StartWithWindows) update.SetValue(Entry, command, RegistryValueKind.String);
            else update.DeleteValue(Entry, throwOnMissingValue: false);
        }
        try
        {
            settings.SetValue(Options, (KeepRunning ? 1 : 0) | (StartWithWindows ? 2 : 0), RegistryValueKind.DWord);
        }
        catch
        {
            if (update is not null)
            {
                if (owned) update.SetValue(Entry, command, RegistryValueKind.String);
                else update.DeleteValue(Entry, throwOnMissingValue: false);
            }
            throw;
        }
    }

    // Exercise the real read/write logic under a disposable HKCU subtree.
    // No action here can register an application for Windows sign-in.
    internal static void VerifyIsolated()
    {
        string path = @"Software\GetItTaxed.Integration." + Guid.NewGuid().ToString("N");
        string executable = Environment.ProcessPath ?? throw new InvalidOperationException();
        using var root = Registry.CurrentUser.CreateSubKey(path);
        try
        {
            if (Read(root, executable) != default || HasChoice(root))
                throw new InvalidOperationException("Startup was enabled by default.");
            foreach (var state in new[] { new BackgroundOptions(true, false), new(true, true), new(false, true), new(false, false) })
            {
                state.Save(root, executable);
                using var run = root.OpenSubKey(Run);
                if (!HasChoice(root) || Read(root, executable) != state ||
                    !Equals(run?.GetValue(Entry), state.StartWithWindows ? $"\"{executable}\" --background" : null))
                    throw new InvalidOperationException("The selected background behavior did not round-trip.");
            }
            new BackgroundOptions(false, true).Save(root, executable);
            using var altered = root.OpenSubKey(Run, writable: true)!;
            altered.SetValue(Entry, "foreign entry");
            if (Read(root, executable).StartWithWindows)
                throw new InvalidOperationException("A different command was trusted.");
            new BackgroundOptions(false, false).Save(root, executable);
            if (!Equals(altered.GetValue(Entry), "foreign entry"))
                throw new InvalidOperationException("A foreign entry was removed.");
        }
        finally { Registry.CurrentUser.DeleteSubKeyTree(path, throwOnMissingSubKey: false); }
    }
}
