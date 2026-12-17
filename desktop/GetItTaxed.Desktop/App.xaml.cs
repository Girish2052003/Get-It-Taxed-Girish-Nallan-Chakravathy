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

    protected override void OnStartup(StartupEventArgs args)
    {
        base.OnStartup(args);
        int integrationArgument = Array.IndexOf(args.Args, "--integration-test");
        bool smokeTest = args.Args.Contains("--smoke-test", StringComparer.Ordinal) || integrationArgument >= 0;
        if (RuntimeInformation.ProcessArchitecture is not (Architecture.X64 or Architecture.Arm64) ||
            !OperatingSystem.IsWindowsVersionAtLeast(10, 0, 22621))
        {
            // Health probes must return immediately so the launcher can restore the working build.
            if (!smokeTest)
                MessageBox.Show("Get It Taxed requires Windows 11 version 22H2 or later on x64 or ARM64.",
                    "Get It Taxed", MessageBoxButton.OK, MessageBoxImage.Error);
            Shutdown(1);
            return;
        }
        if (!smokeTest)
        {
            string userScope = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(EngineClient.DataDirectory)));
            instance = new Mutex(initiallyOwned: true, $@"Local\GetItTaxed.Desktop.{userScope}", out bool created);
            if (!created)
            {
                instance.Dispose();
                instance = null;
                MessageBox.Show("Get It Taxed is already open for this user.", "Get It Taxed",
                    MessageBoxButton.OK, MessageBoxImage.Information);
                Shutdown(0);
                return;
            }
        }
        var window = new MainWindow(smokeTest);
        MainWindow = window;
        window.Show();

        if (smokeTest)
        {
            window.Dispatcher.BeginInvoke(DispatcherPriority.ApplicationIdle,
                new Action(async () => await VerifyInstallationAsync(args.Args, integrationArgument)));
        }
    }

    private async Task VerifyInstallationAsync(string[] arguments, int integrationArgument)
    {
        string? temporary = null;
        string? outputDirectory = null;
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
            await using (var client = EngineClient.Start(outputDirectory, requireBundled: true))
            {
                JsonObject hello = await client.RequestAsync("hello", timeout: TimeSpan.FromSeconds(25));
                string desktopVersion = typeof(App).Assembly.GetName().Version!.ToString(3);
                if (hello.Number("protocol") != 1 || hello.Text("version") != desktopVersion)
                {
                    throw new InvalidOperationException("The desktop and private engine versions do not match.");
                }
                string releaseFile = Path.Combine(AppContext.BaseDirectory, "installed-release.json");
                if (File.Exists(releaseFile) && JsonNode.Parse(await File.ReadAllTextAsync(releaseFile))?.Text("version") != desktopVersion)
                {
                    throw new InvalidOperationException("The installed release does not match the application version.");
                }
                JsonObject settings = await client.RequestAsync("settings.get", timeout: TimeSpan.FromSeconds(20));
                if (settings["settings"] is not JsonObject)
                {
                    throw new InvalidOperationException("The installed audit engine could not initialize its settings.");
                }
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
                    if (arguments.Contains("--alia-only", StringComparer.Ordinal))
                        evidence["alia_bindings"] = await ((MainWindow)MainWindow!).ExerciseAliaBindingsAsync(client, run, outputDirectory);
                    else evidence["windows_form_bindings"] = await ((MainWindow)MainWindow!).ExerciseControlBindingsAsync(client, run, outputDirectory);
                }
                await File.WriteAllTextAsync(Path.Combine(outputDirectory, "desktop-integration.json"), evidence.ToJsonString(new() { WriteIndented = true }));
            }
            exitCode = 0;
        }
        catch (Exception exception)
        {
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
            Shutdown(exitCode);
        }
    }

    protected override void OnExit(ExitEventArgs args)
    {
        instance?.ReleaseMutex();
        instance?.Dispose();
        base.OnExit(args);
    }
}
