using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Themes.Fluent;
using Avalonia.Styling;
using Avalonia.Threading;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public sealed class App : Application
{
    private Mutex? instance;
    public override void Initialize() { RequestedThemeVariant = ThemeVariant.Light; Styles.Add(new FluentTheme()); }

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            string[] arguments = desktop.Args ?? [];
            int integration = Array.IndexOf(arguments, "--integration-test");
            bool probe = integration >= 0 || arguments.Contains("--smoke-test", StringComparer.Ordinal);
            if (!probe)
            {
                string scope = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(EngineClient.DataDirectory)));
                instance = new Mutex(true, "GetItTaxed.Desktop." + scope, out bool created);
                if (!created) { instance.Dispose(); instance = null; desktop.Shutdown(0); return; }
            }
            var window = new MainWindow(probe);
            desktop.MainWindow = window;
            if (probe) window.Opened += (_, _) => Dispatcher.UIThread.Post(
                async () => await VerifyInstallationAsync(desktop, window, arguments, integration), DispatcherPriority.ApplicationIdle);
            desktop.Exit += (_, _) => { instance?.ReleaseMutex(); instance?.Dispose(); };
        }
        base.OnFrameworkInitializationCompleted();
    }

    private static async Task VerifyInstallationAsync(IClassicDesktopStyleApplicationLifetime desktop, MainWindow window,
        string[] arguments, int integrationArgument)
    {
        string? temporary = null, output = null;
        int exitCode = 1;
        try
        {
            bool integration = integrationArgument >= 0;
            if (integration && integrationArgument + 1 >= arguments.Length)
                throw new InvalidOperationException("An integration output directory is required.");
            output = integration ? Path.GetFullPath(arguments[integrationArgument + 1])
                : temporary = Path.Combine(Path.GetTempPath(), "GetItTaxed-Health-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(output);
            if (!window.IsVisible) throw new InvalidOperationException("The native desktop window did not open.");
            await using (var client = EngineClient.Start(output, requireBundled: true))
            {
                JsonObject hello = await client.RequestAsync("hello", timeout: TimeSpan.FromSeconds(25));
                string version = typeof(App).Assembly.GetName().Version!.ToString(3);
                if (hello.Number("protocol") != 1 || hello.Text("version") != version)
                    throw new InvalidOperationException("The desktop and private engine versions do not match.");
                string release = Path.Combine(AppContext.BaseDirectory, "installed-release.json");
                if (File.Exists(release) && JsonNode.Parse(await File.ReadAllTextAsync(release))?.Text("version") != version)
                    throw new InvalidOperationException("The installed release does not match the application version.");
                if ((await client.RequestAsync("settings.get"))["settings"] is not JsonObject)
                    throw new InvalidOperationException("The installed engine could not initialize its settings.");
                var evidence = new JsonObject { ["desktop_version"] = version, ["engine_hello"] = hello.DeepClone(),
                    ["private_engine_handshake"] = true, ["desktop_framework"] = "Avalonia", ["native_window_opened"] = window.IsVisible };
                evidence["desktop_architecture"] = DesktopArchitecture.Snapshot();
                if (integration)
                {
                    string runId = (await client.RequestAsync("demo.start")).Text("run_id");
                    if (runId.Length == 0) throw new InvalidOperationException("The engine did not start its demonstration.");
                    var elapsed = Stopwatch.StartNew();
                    JsonObject run;
                    do
                    {
                        if (elapsed.Elapsed > TimeSpan.FromMinutes(3)) throw new TimeoutException("The installed audit demonstration timed out.");
                        await Task.Delay(150);
                        run = await client.RequestAsync("audit.status", new JsonObject { ["run_id"] = runId });
                    } while (MainWindow.RunIsBusy(run));
                    if (run.Text("status") != "verified" || run["summary"].Number("repairs") != 0 || run["summary"].Number("branches") != 2)
                        throw new InvalidOperationException("The installed desktop audit did not produce two verified branches without repairs.");
                    evidence["audit"] = run.DeepClone();
                    if (arguments.Contains("--alia-only", StringComparer.Ordinal))
                        evidence["alia_bindings"] = await window.ExerciseAliaBindingsAsync(client, run, output);
                    else evidence["ui_bindings"] = await window.ExerciseControlBindingsAsync(client, run, output);
                }
                await File.WriteAllTextAsync(Path.Combine(output, "desktop-integration.json"), evidence.ToJsonString(JsonFields.Indented));
            }
            exitCode = 0;
        }
        catch (Exception exception)
        {
            if (output is not null)
                try { await File.WriteAllTextAsync(Path.Combine(output, "desktop-health-failed.txt"), exception.GetType().Name + ": " + exception.Message); }
                catch (Exception) { }
        }
        finally
        {
            if (temporary is not null) try { Directory.Delete(temporary, true); } catch (Exception) { }
            window.AllowClose();
            desktop.Shutdown(exitCode);
        }
    }
}
