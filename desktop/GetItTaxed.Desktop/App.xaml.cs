using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Threading;

namespace GetItTaxed.Desktop;

public partial class App : Application
{
    private Mutex? instance;
    private TaskbarShortcut? shortcut;

    protected override void OnStartup(StartupEventArgs args)
    {
        base.OnStartup(args);
        DisplayTextSelection.Install();
        int integrationArgument = Array.IndexOf(args.Args, "--integration-test");
        bool smokeTest = args.Args.Contains("--smoke-test", StringComparer.Ordinal) || integrationArgument >= 0;
        bool logon = args.Args is [BackgroundOptions.LoginArgument] &&
            Environment.GetEnvironmentVariable("GETITTAXED_UPDATE_TARGET") is null;
        if (RuntimeInformation.ProcessArchitecture is not (Architecture.X64 or Architecture.Arm64) ||
            !OperatingSystem.IsWindowsVersionAtLeast(10, 0, 10240))
        {
            // Health probes must return immediately so the launcher can restore the working build.
            if (!smokeTest)
                MessageBox.Show("Get It Taxed requires 64-bit Windows 10 or Windows 11 on x64 or ARM64.",
                    "Get It Taxed", MessageBoxButton.OK, MessageBoxImage.Error);
            Shutdown(1);
            return;
        }
        // The launcher owns the shortcut, while WPF owns the visible window.
        // Register their common shell identity before creating the first HWND.
        TaskbarShortcut.SetIdentity();
        if (!smokeTest)
        {
            // A delayed Windows logon command must not reopen an app after
            // the user has disabled startup or toggle an existing window.
            if (logon && !BackgroundOptions.Read().StartWithWindows)
            {
                Shutdown(0);
                return;
            }
            string userScope = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(EngineClient.DataDirectory)));
            instance = new Mutex(initiallyOwned: true, $@"Local\GetItTaxed.Desktop.{userScope}", out bool created);
            if (!created)
            {
                instance.Dispose();
                instance = null;
                // Older pins may still relaunch the bootstrap executable.
                // Never treat an update acknowledgement as a user click.
                if (!logon && Environment.GetEnvironmentVariable("GETITTAXED_UPDATE_TARGET") is null &&
                    !TaskbarShortcut.TrySignal(userScope))
                    MessageBox.Show("Get It Taxed is already open for this user.", "Get It Taxed",
                        MessageBoxButton.OK, MessageBoxImage.Information);
                Shutdown(0);
                return;
            }
            shortcut = TaskbarShortcut.Listen(userScope, this);
        }
        var window = new MainWindow(smokeTest);
        MainWindow = window;
        if (smokeTest || !window.InitializeBackground(logon)) window.Show();

        if (smokeTest)
        {
            window.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle,
                new Action(async () => await VerifyInstallationAsync(args.Args, integrationArgument)));
        }
    }

    private static void RecordProbeFailure(string phase, Exception error, bool retry)
    {
        // A temporary health directory is deleted after each check. Leave a
        // short diagnostic with the launcher, never engine output or paths.
        try
        {
            string root = Path.GetFullPath(Path.Combine(AppContext.BaseDirectory, ".."));
            if (!File.Exists(Path.Combine(root, "update-transaction.json"))) return;
            string reason = error is EngineException e && e.Code is
                "engine_start" or "engine_closed" or "request_timeout" or "engine_input" or "engine_missing"
                ? e.Code : error.GetType().Name;
            string decision = retry ? "Retrying the private engine once." : "Startup could not be verified.";
            File.AppendAllText(Path.Combine(root, "update-recovery.log"),
                $"{DateTime.UtcNow:O} Desktop check failed at {phase} ({reason}). {decision}{Environment.NewLine}");
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
    }

    private async Task VerifyInstallationAsync(string[] arguments, int integrationArgument, bool canRetry = true)
    {
        string? temporary = null;
        string? outputDirectory = null;
        var elapsed = Stopwatch.StartNew();
        bool retry = false;
        string phase = "health directory";
        int exitCode = 1;
        try
        {
            bool integration = integrationArgument >= 0;
            if (integration && integrationArgument + 1 >= arguments.Length)
            {
                throw new InvalidOperationException("An integration output directory is required.");
            }
            outputDirectory = integration ? Path.GetFullPath(arguments[integrationArgument + 1])
                : temporary = Path.Combine(Path.GetTempPath(), "GetItTaxed-Health-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(outputDirectory);
            phase = "private engine startup";
            await using (var client = EngineClient.Start(outputDirectory, requireBundled: true))
            {
                phase = "private engine handshake";
                JsonObject hello = await client.RequestAsync("hello", timeout: TimeSpan.FromSeconds(canRetry ? 25 : 12));
                phase = "desktop and engine version";
                string desktopVersion = typeof(App).Assembly.GetName().Version!.ToString(3);
                if (hello.Number("protocol") != 1 || hello.Text("version") != desktopVersion)
                {
                    throw new InvalidOperationException("The desktop and private engine versions do not match.");
                }
                string releaseFile = Path.Combine(AppContext.BaseDirectory, "installed-release.json");
                phase = "installed version receipt";
                if (File.Exists(releaseFile) && JsonNode.Parse(await File.ReadAllTextAsync(releaseFile))?.Text("version") != desktopVersion)
                {
                    throw new InvalidOperationException("The installed release does not match the application version.");
                }
                phase = "settings initialization";
                JsonObject settings = await client.RequestAsync("settings.get", timeout: TimeSpan.FromSeconds(canRetry ? 20 : 8));
                if (settings["settings"] is not JsonObject)
                {
                    throw new InvalidOperationException("The installed audit engine could not initialize its settings.");
                }
                phase = "processor detection";
                var evidence = new JsonObject { ["desktop_version"] = desktopVersion, ["engine_hello"] = hello.DeepClone(), ["private_engine_handshake"] = true };
                evidence["desktop_architecture"] = DesktopArchitecture.Snapshot();
                if (integration)
                {
                    JsonObject started = await client.RequestAsync("demo.start");
                    string runId = started.Text("run_id");
                    if (runId.Length == 0) throw new InvalidOperationException("The private engine did not start its demonstration.");
                    var deadline = Stopwatch.StartNew();
                    JsonObject run;
                    do
                    {
                        if (deadline.Elapsed > TimeSpan.FromMinutes(3)) throw new TimeoutException("The installed audit demonstration timed out.");
                        await Task.Delay(150);
                        run = await client.RequestAsync("audit.status", new JsonObject { ["run_id"] = runId });
                    } while (GetItTaxed.Desktop.MainWindow.RunIsBusy(run));
                    if (run.Text("status") != "verified" || run["summary"].Number("repairs") != 0 || run["summary"].Number("branches") != 2)
                    {
                        throw new InvalidOperationException("The installed desktop audit did not produce two verified branches without repairs.");
                    }
                    evidence["audit"] = run.DeepClone();
                    evidence["text_selection"] = DisplayTextSelection.Exercise(MainWindow!);
                    if (arguments.Contains("--alia-only", StringComparer.Ordinal))
                        evidence["alia_bindings"] = await ((MainWindow)MainWindow!).ExerciseAliaBindingsAsync(client, run, outputDirectory);
                    else evidence["windows_form_bindings"] = await ((MainWindow)MainWindow!).ExerciseControlBindingsAsync(client, run, outputDirectory);
                }
                phase = "health receipt";
                await File.WriteAllTextAsync(Path.Combine(outputDirectory, "desktop-integration.json"), evidence.ToJsonString(new() { WriteIndented = true }));
                phase = "private engine shutdown";
            }
            exitCode = 0;
        }
        catch (Exception exception)
        {
            // Both the 0.8.3 and current launchers allow 60 seconds. Only an
            // early transport failure in an isolated smoke test may retry.
            // Never repeat an audit, a bad version, or a failed integrity check.
            retry = canRetry && integrationArgument < 0 && elapsed.Elapsed < TimeSpan.FromSeconds(15)
                && exception is EngineException { Code: "engine_start" or "engine_closed" or "engine_input" };
            if (integrationArgument < 0) RecordProbeFailure(phase, exception, retry);
            // Health probes contain only synthetic data. Do not copy engine stderr or customer settings.
            if (outputDirectory is not null)
            {
                try { await File.WriteAllTextAsync(Path.Combine(outputDirectory, "desktop-health-failed.txt"), exception.GetType().Name + ": " + exception.Message); }
                catch (Exception) { }
            }
        }
        finally
        {
            if (temporary is not null)
            {
                try { Directory.Delete(temporary, recursive: true); }
                catch (Exception) { }
            }
            if (!retry) Shutdown(exitCode);
        }
        if (retry)
        {
            await Task.Delay(750);
            await VerifyInstallationAsync(arguments, integrationArgument, canRetry: false);
        }
    }

    protected override void OnExit(ExitEventArgs args)
    {
        shortcut?.Dispose();
        instance?.ReleaseMutex();
        instance?.Dispose();
        base.OnExit(args);
    }
}
