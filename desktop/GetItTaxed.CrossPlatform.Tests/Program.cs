using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Headless;
using Avalonia.Media.Imaging;
using Avalonia.Styling;
using Avalonia.Themes.Fluent;
using Avalonia.Threading;
using GetItTaxed.Desktop;
using System.Diagnostics;
using System.Text.Json.Nodes;

namespace GetItTaxed.CrossPlatform.Tests;

internal static class Program
{
    [STAThread]
    public static int Main(string[] args) => args.Contains("--resource-policy-only", StringComparer.Ordinal)
        ? ResourcePolicyChecks.Run()
        : AppBuilder.Configure<ContractApp>().UseSkia().WithInterFont()
            .With(new Avalonia.Media.FontManagerOptions { DefaultFamilyName = "avares://Avalonia.Fonts.Inter/Assets#Inter" })
            .UseHeadless(new AvaloniaHeadlessPlatformOptions { UseHeadlessDrawing = false }).StartWithClassicDesktopLifetime(args);
}

public sealed class ContractApp : Application
{
    public override void Initialize() { RequestedThemeVariant = ThemeVariant.Light; Styles.Add(new FluentTheme()); }
    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            var window = new MainWindow(true); desktop.MainWindow = window;
            window.Opened += (_, _) => Dispatcher.UIThread.Post(async () => await RunAsync(desktop, window), DispatcherPriority.ApplicationIdle);
        }
        base.OnFrameworkInitializationCompleted();
    }
    private static async Task RunAsync(IClassicDesktopStyleApplicationLifetime desktop, MainWindow window)
    {
        string output = Path.GetFullPath(desktop.Args?.FirstOrDefault() ?? throw new InvalidOperationException("Pass a new isolated test output directory."));
        string data = Path.Combine(output, "state");
        bool visualsOnly = desktop.Args?.Contains("--visual-only", StringComparer.Ordinal) is true;
        bool learningOnly = desktop.Args?.Contains("--learning-only", StringComparer.Ordinal) is true;
        bool adaptiveOnly = desktop.Args?.Contains("--adaptive-only", StringComparer.Ordinal) is true;
        bool aliaOnly = desktop.Args?.Contains("--alia-only", StringComparer.Ordinal) is true;
        bool provisioningOnly = desktop.Args?.Contains("--provisioning-only", StringComparer.Ordinal) is true;
        int code = 1;
        var evidence = new JsonObject { ["headless_controls"] = true, ["native_window_acceptance"] = false, ["real_engine"] = true,
            ["model_inference_tested"] = false, ["credentials_persistence_tested"] = false };
        try
        {
            if (Directory.Exists(data)) throw new InvalidOperationException("Use a fresh test directory so previous entries cannot affect the assertions.");
            Directory.CreateDirectory(output);
            await using (var engine = EngineClient.Start(data))
            {
                evidence["hello"] = (await engine.RequestAsync("hello")).DeepClone();
                var started = await engine.RequestAsync("demo.start"); string id = started.Text("run_id");
                if (visualsOnly || desktop.Args?.Contains("--workspace-only", StringComparer.Ordinal) is true)
                    evidence["visual_live_audit"] = await window.ExerciseVisualDuringAuditAsync(engine, id);
                var elapsed = Stopwatch.StartNew(); JsonObject run;
                do
                {
                    if (elapsed.Elapsed > TimeSpan.FromMinutes(3)) throw new TimeoutException("Synthetic audit did not finish within its desktop probe deadline.");
                    await Task.Delay(150); run = await engine.RequestAsync("audit.status", new JsonObject { ["run_id"] = id });
                } while (MainWindow.RunIsBusy(run));
                if (run.Text("status") != "verified" || run["summary"].Number("branches") != 2 || run["summary"].Number("repairs") != 0)
                    throw new InvalidOperationException("The real engine did not produce the expected verified demonstration.");
                var observations = new JsonObject();
                if (visualsOnly)
                    evidence["adaptive_visuals"] = await window.ExerciseAdaptiveVisualsAsync();
                else if (desktop.Args?.Contains("--workspace-only", StringComparer.Ordinal) is true)
                    evidence["workspace"] = await window.ExerciseWorkspaceAsync(engine, run, data);
                else if (desktop.Args?.Contains("--intelligence-round2-only", StringComparer.Ordinal) is true)
                    evidence["intelligence_round2"] = await window.ExerciseRound2WorkspaceAsync(engine, run, data);
                else if (aliaOnly || provisioningOnly)
                    evidence["alia_bindings"] = await window.ExerciseAliaBindingsAsync(engine, run, data, provisioningOnly);
                else if (adaptiveOnly)
                    evidence["adaptive_workspace_bindings"] = await window.ExerciseAdaptiveWorkspaceBindingsAsync(engine, run);
                else if (learningOnly)
                    evidence["learning_bindings"] = await window.ExerciseIntelligenceBindingsAsync(engine, run);
                else evidence["bindings"] = await window.ExerciseControlBindingsAsync(engine, run, data, async phase =>
                {
                    string python = Environment.GetEnvironmentVariable("GETITTAXED_PYTHON") ?? throw new InvalidOperationException("The test interpreter must be explicit.");
                    var start = new ProcessStartInfo(python) { UseShellExecute = false, RedirectStandardOutput = true, RedirectStandardError = true,
                        WorkingDirectory = Environment.GetEnvironmentVariable("GETITTAXED_ENGINE_DIR") ?? throw new InvalidOperationException("The test engine directory must be explicit.") };
                    foreach (string argument in new[] { "-B", Path.Combine(AppContext.BaseDirectory, "verify_memory_binding.py"), data, id, phase }) start.ArgumentList.Add(argument);
                    start.Environment["PYTHONPATH"] = start.WorkingDirectory;
                    using var process = Process.Start(start) ?? throw new InvalidOperationException("The independent memory observer could not start.");
                    Task<string> stdout = process.StandardOutput.ReadToEndAsync(), stderr = process.StandardError.ReadToEndAsync();
                    using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(30));
                    try { await process.WaitForExitAsync(deadline.Token); }
                    catch { process.Kill(entireProcessTree: true); throw; }
                    string text = await stdout, errors = await stderr;
                    if (process.ExitCode != 0) throw new InvalidOperationException("Independent memory retrieval assertion failed: " + errors);
                    observations[phase] = JsonNode.Parse(text);
                });
                evidence["memory_retrieval"] = observations;
                evidence["audit_status"] = run.Text("status"); evidence["audit_branches"] = run["summary"].Number("branches");
                evidence["audit_repairs"] = run["summary"].Number("repairs");
                await Dispatcher.UIThread.InvokeAsync(window.UpdateLayout, DispatcherPriority.ApplicationIdle);
                using var rendered = new RenderTargetBitmap(new PixelSize(1180, 850), new Vector(96, 96));
                rendered.Render(window); rendered.Save(Path.Combine(output, "headless-layout.png"), PngBitmapEncoderOptions.Default);
            }
            code = 0;
        }
        catch (Exception exception) { evidence["failure"] = exception.ToString(); }
        finally
        {
            evidence["passed"] = code == 0; Directory.CreateDirectory(output);
            await File.WriteAllTextAsync(Path.Combine(output, "headless-bindings.json"), evidence.ToJsonString(JsonFields.Indented));
            Console.WriteLine(evidence.ToJsonString(JsonFields.Indented)); window.AllowClose(); desktop.Shutdown(code);
        }
    }
}
