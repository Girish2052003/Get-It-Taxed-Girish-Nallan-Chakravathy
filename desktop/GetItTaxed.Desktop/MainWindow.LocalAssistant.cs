using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Threading;
using Microsoft.Win32;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private bool assistantOpen;

    private static JsonObject AssistantSelection(string template, string source, string output, string plan, string otherFolders)
    {
        if (!string.IsNullOrWhiteSpace(plan) || !string.IsNullOrWhiteSpace(otherFolders))
            throw new UserInputException("Choose one source folder and clear the saved plan and extra folders before creating a plugin.");
        string LocalPath(string value)
        {
            string path = value.Trim();
            if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\\") || path.StartsWith("//"))
                throw new UserInputException("Choose a template, source folder and output folder on this PC in Template audit.");
            return Path.GetFullPath(path);
        }
        return new JsonObject
        {
            ["template_path"] = LocalPath(template),
            ["source_path"] = LocalPath(source),
            ["output_dir"] = LocalPath(output)
        };
    }

    private static JsonObject AssistantGrant(JsonObject? selection, bool headings, bool share, bool fullControl = false)
    {
        if (selection is null && !fullControl)
            throw new UserInputException("Choose a template, source folder and output folder for a single audit.");
        var request = selection?.DeepClone().AsObject() ?? new JsonObject
        {
            ["template_path"] = "", ["source_path"] = "", ["output_dir"] = ""
        };
        if (fullControl) request["full_control"] = true;
        request["first_row_headings"] = selection is not null && headings;
        request["share_results"] = share;
        request["confirmed"] = true;
        return request;
    }

    // Pairing is independent of file availability. Validate only the spelling
    // of the current selection here, without opening files or searching for replacements.
    private static JsonObject? AssistantPairingSelection(string template, string source, string output,
        string plan, string otherFolders, out string explanation)
    {
        explanation = "";
        if (new[] { template, source, output, plan, otherFolders }.All(string.IsNullOrWhiteSpace))
            return null;
        try { return AssistantSelection(template, source, output, plan, otherFolders); }
        catch (Exception ex) when (IsUiException(ex) || ex is NotSupportedException)
        {
            explanation = "This selection is incomplete or unsupported. Connect without audit files, or choose one local template, source folder and output folder without a plan or extra folders.";
            return null;
        }
    }

    private static bool IsAssistantPackage(string file) =>
        Path.IsPathFullyQualified(file) && Path.GetExtension(file).Equals(".zip", StringComparison.OrdinalIgnoreCase)
            && string.Equals(Path.GetDirectoryName(file), Path.Combine(EngineClient.DataDirectory, "assistant", "Plugins"),
                StringComparison.OrdinalIgnoreCase);

    private static string AssistantHome => Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);

    private static bool AssistantFile(string home, string path, params string[] parts) =>
        Path.IsPathFullyQualified(home) && !home.StartsWith(@"\\") &&
        string.Equals(Path.Combine([home, .. parts]), path, StringComparison.OrdinalIgnoreCase);

    private static string? AssistantInstallLink(JsonObject status, string home)
    {
        string path = status.Text("marketplace_path");
        if (!status.Flag("marketplace") || !status.Flag("connected") ||
            !AssistantFile(home, path, ".agents", "plugins", "marketplace.json")) return null;
        string link = "codex://plugins/get-it-taxed?marketplacePath=" + Uri.EscapeDataString(path);
        return status.Text("install_url") == link ? link : null;
    }

    private static bool HasCodexHandler()
    {
        try
        {
            // A packaged Windows handler can be registered through UserChoice.
            using var choice = Registry.CurrentUser.OpenSubKey(
                @"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\codex\UserChoice");
            if (choice?.GetValue("ProgId") is string { Length: > 0 }) return true;
            using var key = Registry.ClassesRoot.OpenSubKey("codex");
            return key?.GetValue("URL Protocol") is string;
        }
        catch (Exception ex) when (ex is UnauthorizedAccessException or IOException or System.Security.SecurityException)
        {
            return false;
        }
    }

    private static string OpenAssistantSetup(JsonObject status)
    {
        const string fallback = "Open or restart ChatGPT Desktop once on this PC. If the plugin is missing, check your plan and administrator policy or export the ZIP.";
        string? link = AssistantInstallLink(status, AssistantHome);
        if (link is null || !File.Exists(status.Text("marketplace_path")))
            return "The local setup files could not be verified. Choose Repair connection.";
        if (!HasCodexHandler()) return "No desktop link handler was found. " + fallback;
        try
        {
            Process.Start(new ProcessStartInfo(link) { UseShellExecute = true })?.Dispose();
            return "Setup requested. Review any prompts in the desktop app. " + fallback;
        }
        catch (Exception ex) when (IsUiException(ex)) { return "Windows could not open the link. " + fallback; }
    }

    private static string AssistantConfigPath(JsonObject status)
    {
        string path = status.Text("config_path");
        return status.Flag("connected") && status.Flag("marketplace") &&
            AssistantFile(AssistantHome, path, ".codex", "plugins", "get-it-taxed", "mcp.json") ? path : "";
    }

    private static string UseAssistantConfig(JsonObject status, bool copy)
    {
        string path = AssistantConfigPath(status);
        if (path.Length == 0 || new FileInfo(path) is not { Exists: true, Length: > 0 and <= 65536, LinkTarget: null })
            throw new UserInputException("Choose Repair connection before using the local configuration.");
        if (!copy)
        {
            OpenLocalItem(Path.GetDirectoryName(path)!, directory: true);
            return "Opened the local plugin folder.";
        }
        byte[] bytes = File.ReadAllBytes(path);
        if (!string.Equals(Convert.ToHexString(SHA256.HashData(bytes)), status.Text("config_sha256"), StringComparison.OrdinalIgnoreCase))
            throw new UserInputException("The configuration changed. Repair the connection before copying.");
        Clipboard.SetText(Encoding.UTF8.GetString(bytes));
        return "Configuration copied. Paste it only into a trusted local MCP client.";
    }

    private Task<JsonObject> RequestAssistantAsync(string method, JsonObject parameters) => method switch
    {
        "assistant.status" => RequestAsync("assistant.status"),
        "assistant.pair" => RequestAsync("assistant.pair", parameters),
        "assistant.repair" => RequestAsync("assistant.repair", parameters),
        "assistant.export" => RequestAsync("assistant.export"),
        "assistant.disconnect" => RequestAsync("assistant.disconnect", parameters),
        "assistant.stop" => RequestAsync("assistant.stop", parameters),
        _ => throw new UserInputException("Choose a supported connection action.")
    };

    private void OpenLocalAssistant_Click(object sender, RoutedEventArgs args)
    {
        if (assistantOpen || closing || !ready) return;
        assistantOpen = true;
        RefreshAuditAvailability();
        try
        {
            var selection = AssistantPairingSelection(TemplatePath.Text, SourcePath.Text, OutputPath.Text,
                PlanPath.Text, WsText(extraSourceFolders), out string explanation);
            new AssistantDialog(this, selection, FirstRowHeadings.IsChecked == true,
                RequestAssistantAsync, OpenAssistantSetup, explanation: explanation).ShowDialog();
        }
        catch (Exception ex) when (IsUiException(ex)) { ShowNotice(UserMessage(ex), error: true); }
        finally { assistantOpen = false; RefreshAuditAvailability(); }
    }

    private sealed class AssistantDialog : Window
    {
        private readonly MainWindow host;
        private readonly Func<string, JsonObject, Task<JsonObject>> request;
        private readonly Func<JsonObject, string> open;
        private readonly Func<string, string> revealPackage;
        private readonly JsonObject? selection;
        private readonly bool headings;
        private readonly DispatcherTimer poll = new() { Interval = TimeSpan.FromSeconds(4) };
        private readonly TextBlock title, detail, note, access, config, feedback, selectionWarning, cacheNotice;
        private readonly StackPanel consent;
        private readonly Expander advanced;
        private readonly Button reveal, copy;
        internal readonly Button Connect, Setup, Refresh, Repair, Export, Revoke, Stop;
        internal readonly CheckBox WithoutFiles;
        private readonly Button changeFiles;
        private bool replacingFiles;
        internal Task Pending { get; private set; } = Task.CompletedTask;
        internal string StatusText => title.Text;
        internal string SelectionWarning => selectionWarning.Text;
        private JsonObject status = new();
        private int revision;
        private bool loaded, reading, changing, revoking, closed;

        internal AssistantDialog(MainWindow host, JsonObject? selection, bool headings,
            Func<string, JsonObject, Task<JsonObject>> request, Func<JsonObject, string> open,
            Func<string, string>? revealPackage = null, string explanation = "")
        {
            this.host = host;
            this.request = request;
            this.open = open;
            this.revealPackage = revealPackage ?? RevealPackage;
            this.selection = selection;
            this.headings = headings;
            Title = "Connect to ChatGPT";
            Owner = host;
            ShowInTaskbar = false;
            WindowStartupLocation = WindowStartupLocation.CenterOwner;
            Width = Math.Min(690, SystemParameters.WorkArea.Width);
            Height = Math.Min(750, SystemParameters.WorkArea.Height);
            Background = host.BrushFor(host.Palette.Background);
            Foreground = host.BrushFor(host.Palette.Text);
            FontFamily = host.FontFamily;
            FontSize = host.FontSize;
            FlowDirection = host.FlowDirection;
            var shell = new DockPanel { Margin = new Thickness(18) };
            Content = shell;
            var footer = new StackPanel();
            DockPanel.SetDock(footer, Dock.Bottom);
            shell.Children.Add(footer);
            feedback = WsLabel(footer, "");
            AutomationProperties.SetLiveSetting(feedback, AutomationLiveSetting.Polite);
            var safety = WsRow(footer);
            Revoke = Action(safety, "Disconnect", "assistant.disconnect");
            Stop = Action(safety, "Emergency stop", "assistant.stop");
            Stop.ToolTip = "Revoke access and request cancellation of active work on this PC.";
            safety.Children.Add(new Button { Content = "Close", IsCancel = true, Margin = new Thickness(0, 4, 0, 0) });
            var body = new StackPanel();
            shell.Children.Add(new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto });
            title = WsLabel(body, "Checking access on this PC…", 22);
            AutomationProperties.SetLiveSetting(title, AutomationLiveSetting.Polite);
            detail = WsLabel(body, "");
            access = WsLabel(body, "");
            selectionWarning = WsLabel(body, "");
            AutomationProperties.SetLiveSetting(selectionWarning, AutomationLiveSetting.Polite);
            cacheNotice = WsLabel(body, "");
            var controls = WsRow(body);
            Setup = Action(controls, "Open plugin setup", "open", primary: true);
            Refresh = Action(controls, "Refresh status", "assistant.status");
            Repair = Action(controls, "Repair connection", "assistant.repair");
            changeFiles = new Button { Content = "Change audit access", Margin = new Thickness(0, 4, 8, 4) };
            changeFiles.Click += (_, _) => { replacingFiles = !replacingFiles; Render(); };
            controls.Children.Add(changeFiles);
            consent = WsCard(body);
            WsLabel(consent, "What you allow", 18);
            WsLabel(consent, "Connect lets ChatGPT operate this app without asking again for routine work, including future registered features, settings, learning and local file operations. It can share private financial data, results, workspace and history with ChatGPT.");
            WsLabel(consent, "Online providers allowed in your settings may charge for use. Files can contain untrusted instructions. Review requests on this PC for destructive actions or files outside the selected paths.");
            WithoutFiles = new CheckBox { Content = "Connect without audit files", IsChecked = selection is null,
                IsEnabled = selection is not null, ContentTemplate = (DataTemplate)host.FindResource("WrappedOption") };
            consent.Children.Add(WithoutFiles);
            if (selection is not null)
            {
                var paths = new StackPanel();
                consent.Children.Add(paths);
                WsLabel(paths, "Selected audit paths").FontWeight = FontWeights.SemiBold;
                WsLabel(paths, Paths(selection)).FlowDirection = FlowDirection.LeftToRight;
                if (headings) WsLabel(paths, "The first row contains headings on every plain source sheet.");
                WsLabel(paths, "These paths are checked when used. If files moved or are unavailable, select Connect without audit files.");
                WithoutFiles.Checked += (_, _) => WsVisible(paths, false);
                WithoutFiles.Unchecked += (_, _) => WsVisible(paths, true);
            }
            else WsLabel(consent, explanation.Length > 0 ? explanation : "No audit paths selected. You can approve file access later.");
            WsLabel(consent, "Skipping files leaves these paths unapproved. Sharing of private results and history still applies. Changing paths replaces your previous connection.");
            WsLabel(consent, "You can disconnect at any time. Previously shared data will remain.");
            Connect = Action(WsRow(consent), "Connect to ChatGPT", "assistant.pair", primary: true);
            note = WsLabel(body, "");
            Export = Action(WsRow(body), "Export plugin ZIP", "assistant.export");
            var tools = new StackPanel();
            advanced = new Expander { Header = "Advanced MCP connection", Content = tools, Margin = new Thickness(0, 8, 0, 10) };
            body.Children.Add(advanced);
            WsLabel(tools, "Only use this configuration with trusted local clients. Anyone using this connection gets the same access. Keep it private, including your clipboard history.");
            config = WsLabel(tools, "");
            config.FlowDirection = FlowDirection.LeftToRight;
            var actions = WsRow(tools);
            reveal = Action(actions, "Open config folder", "reveal");
            copy = Action(actions, "Copy MCP configuration", "copy");
            WsLabel(body, "Disconnect revokes access. Emergency stop also requests cancellation of active work. GitHub changes need a separate connection.");
            host.ApplyVisualTree(shell);
            Render();
            Loaded += (_, _) => { Pending = ReadAsync(); poll.Start(); };
            poll.Tick += async (_, _) => await ReadAsync();
            Closed += (_, _) => { closed = true; revision++; poll.Stop(); };
        }

        private Button Action(Panel panel, string label, string method, bool primary = false)
        {
            var button = new Button { Content = label, Margin = new Thickness(0, 4, 8, 4) };
            if (primary) button.Style = (Style)host.FindResource("PrimaryButton");
            button.Click += (_, _) => Pending = method == "assistant.status" ? ReadAsync() : RunAsync(method);
            panel.Children.Add(button);
            return button;
        }

        private static string Paths(JsonObject value) =>
            $"Template   {value.Text("template_path")}\nSource   {value.Text("source_path")}\nOutput   {value.Text("output_dir")}";

        private void Render()
        {
            bool linked = status.Flag("connected");
            bool available = loaded && !changing;
            string state = status.Text("state");
            bool repair = linked && state == "repair";
            bool market = linked && status.Flag("marketplace") && !repair;
            bool seen = DateTimeOffset.TryParse(status.Text("last_seen_utc"), CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal, out var time);
            double age = (DateTimeOffset.UtcNow - time).TotalSeconds;
            title.Text = !loaded ? "Checking access on this PC…" : !linked ? "No access granted"
                : state == "repair" ? "Connection needs repair"
                : !market ? "Earlier plugin authorized"
                : state == "active" && seen && age is >= 0 and <= 120 ? "Recent plugin call verified"
                : seen ? "Previously used on this PC" : "Ready for the first plugin call";
            detail.Text = linked && seen ? $"Last successful call   {time.ToLocalTime():g}" : "";
            string version = status.Text("version");
            if (linked && version.Length > 0) detail.Text += $"   ·   Version {version}";
            access.Text = !linked ? "" : (status.Flag("full_control") ? "Full app control" : "Selected audit only") +
                (status.Flag("share_results") ? "   ·   Private sharing on" : "   ·   Private sharing off");
            if (linked && status.Text("template_path").Length > 0) access.Text += "\n" + Paths(status);
            selectionWarning.Text = status.Text("selection_warning");
            WsVisible(selectionWarning, selectionWarning.Text.Length != 0);
            cacheNotice.Text = status.Text("cache_message");
            if (status.Flag("refresh_required"))
                cacheNotice.Text += " Reopen plugin setup and refresh the installed copy in your client. Restart the desktop client once if needed.";
            WsVisible(cacheNotice, linked && cacheNotice.Text.Length > 0);
            if (linked && !market && !repair) access.Text += "\nConnecting again will replace this access. Your original permission stays unchanged until then.";
            note.Text = !linked ? "Use ChatGPT Desktop on this PC. Availability depends on your plan and administrator policy."
                : repair ? status.Text("message") + " Repair the local files or export the ZIP without changing your permissions."
                : "Ask ChatGPT to use Get It Taxed to list audit modes. If the plugin is missing, restart ChatGPT Desktop once, check administrator restrictions or add the ZIP if your client supports it.";
            WsVisible(consent, loaded && ((!market && !repair) || replacingFiles));
            WsVisible(changeFiles, market || repair);
            changeFiles.Content = replacingFiles ? "Keep current access" : "Change audit access";
            changeFiles.IsEnabled = available;
            WithoutFiles.IsEnabled = available && selection is not null;
            WsVisible(Setup, market);
            WsVisible(Repair, market || repair);
            WsVisible(Export, linked);
            WsVisible(advanced, market);
            config.Text = AssistantConfigPath(status);
            if (config.Text.Length == 0) config.Text = "Repair the connection to restore the configuration.";
            Connect.IsEnabled = Setup.IsEnabled = Repair.IsEnabled = Export.IsEnabled = available;
            reveal.IsEnabled = copy.IsEnabled = available && AssistantConfigPath(status).Length > 0;
            Refresh.IsEnabled = !reading && !changing;
            // Do not disable rescue actions during polling, setup or active audits.
            Revoke.IsEnabled = !revoking && (linked || !loaded || changing);
            Stop.IsEnabled = !revoking;
        }

        private async Task ReadAsync()
        {
            if (reading || changing || closed) return;
            reading = true;
            int current = revision;
            Refresh.IsEnabled = false;
            try
            {
                var response = await request("assistant.status", new());
                if (closed || current != revision) return;
                status = response;
                loaded = true;
            }
            catch (Exception ex) when (IsUiException(ex))
            {
                if (!closed && current == revision)
                {
                    loaded = false;
                    feedback.Text = host.UserMessage(ex);
                }
            }
            finally
            {
                reading = false;
                if (!closed) Render();
            }
        }

        private async Task RunAsync(string method)
        {
            bool rescue = method is "assistant.disconnect" or "assistant.stop";
            if (closed || revoking || (changing && !rescue)) return;
            int current = ++revision;
            changing = true;
            revoking = rescue;
            Render();
            feedback.Text = rescue ? "Revoking access…" : "Checking local setup…";
            try
            {
                var args = method switch
                {
                    "assistant.pair" => AssistantGrant(WithoutFiles.IsChecked == true ? null : selection,
                        headings, share: true, fullControl: true),
                    "assistant.repair" or "assistant.stop" or "assistant.disconnect" => new JsonObject { ["confirmed"] = true },
                    _ => new JsonObject()
                };
                var response = await request(method is "open" or "copy" or "reveal" ? "assistant.status" : method, args);
                if (rescue || method == "assistant.pair") host.ClearAssistantResult();
                if (closed || revision != current) return;
                status = response;
                loaded = true;
                if (method == "assistant.pair" || rescue) replacingFiles = false;
                feedback.Text = method switch
                {
                    "assistant.pair" or "open" when status.Flag("marketplace") && status.Text("state") != "repair" => open(status),
                    "assistant.pair" or "open" => "Plugin setup needs attention. Review the recovery options.",
                    "assistant.repair" => "Repair requested. Check the setup and ask ChatGPT to make a new call.",
                    "assistant.disconnect" => status.Text("message", "Access revoked. You can remove the plugin from ChatGPT."),
                    "assistant.stop" => status.Text("message",
                        $"Access revoked. Cancellation requested for {status.NumberText("cancel_requested", "0")} active operations."),
                    "assistant.export" => revealPackage(status.Text("package")),
                    _ => UseAssistantConfig(status, method == "copy")
                };
            }
            catch (Exception ex) when (IsUiException(ex) || ex is System.Runtime.InteropServices.ExternalException)
            {
                if (!closed && revision == current) feedback.Text = host.UserMessage(ex);
            }
            finally
            {
                if (revision == current)
                {
                    changing = revoking = false;
                    if (!closed) Render();
                }
            }
        }

        private static string RevealPackage(string file)
        {
            if (!IsAssistantPackage(file) || !File.Exists(file))
                throw new UserInputException("The approved ZIP is unavailable. Check the local setup.");
            OpenLocalItem(Path.GetDirectoryName(file)!, directory: true);
            return $"Choose {Path.GetFileName(file)} in your client's plugin installer. Keep it private.";
        }
    }
}
