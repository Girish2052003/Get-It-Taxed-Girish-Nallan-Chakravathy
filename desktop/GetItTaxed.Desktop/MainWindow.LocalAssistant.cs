using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;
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
        const string fallback = "Open Codex on this PC and check the local Get It Taxed plugin. You can also export the ZIP.";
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

    // The browser receives a temporary credential in the fragment. Validate the
    // entire string before passing it to Windows. Never save or display it.
    private static bool IsChatSessionLink(string value)
    {
        const string prefix = "https://get-it-taxed-chat.opalescentsaffron256.chatgpt.site/#bridge=";
        if (!value.StartsWith(prefix, StringComparison.Ordinal) || value.Length > prefix.Length + 49) return false;
        var match = Regex.Match(value[prefix.Length..], @"\A([1-9][0-9]{3,4})\.[A-Za-z0-9_-]{43}\z");
        return match.Success && int.TryParse(match.Groups[1].Value, NumberStyles.None,
            CultureInfo.InvariantCulture, out int port) && port is >= 1024 and <= 65535;
    }

    private static void OpenChatTab(string link) =>
        Process.Start(new ProcessStartInfo(link) { UseShellExecute = true })?.Dispose();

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
        "assistant.chat.start" => RequestAsync("assistant.chat.start", parameters),
        "assistant.chat.status" => RequestAsync("assistant.chat.status"),
        "assistant.chat.stop" => RequestAsync("assistant.chat.stop"),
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
        private readonly Action<string> openTab;
        private readonly Func<string, string> revealPackage;
        private readonly JsonObject? selection;
        private readonly bool headings;
        private readonly DispatcherTimer poll = new() { Interval = TimeSpan.FromSeconds(4) };
        private readonly TextBlock title, detail, note, access, config, feedback, selectionWarning, cacheNotice, chatState, localState;
        private readonly StackPanel chat;
        private readonly StackPanel consent;
        private readonly Expander advanced;
        private readonly Button reveal, copy;
        internal readonly Button Connect, Setup, Refresh, Repair, Export, Revoke, Stop, ChatStart, ChatStop;
        internal readonly CheckBox WithoutFiles;
        private readonly Button changeFiles;
        private bool replacingFiles;
        internal Task Pending { get; private set; } = Task.CompletedTask;
        internal string StatusText => title.Text;
        internal string ChatText => chatState.Text;
        internal string LocalText => localState.Text;
        internal string FeedbackText => feedback.Text;
        internal string SelectionWarning => selectionWarning.Text;
        private JsonObject status = new();
        private bool? chatActive;
        private bool chatConnected;
        private int revision;
        private bool loaded, reading, changing, revoking, closed;

        internal AssistantDialog(MainWindow host, JsonObject? selection, bool headings,
            Func<string, JsonObject, Task<JsonObject>> request, Func<JsonObject, string> open,
            Func<string, string>? revealPackage = null, string explanation = "", Action<string>? openTab = null)
        {
            this.host = host;
            this.request = request;
            this.open = open;
            this.openTab = openTab ?? OpenChatTab;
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
            var controls = WsRow(body);
            Refresh = Action(controls, "Refresh status", "assistant.status");
            changeFiles = new Button { Content = "Change audit access", Margin = new Thickness(0, 4, 8, 4) };
            changeFiles.Click += (_, _) => { replacingFiles = !replacingFiles; Render(); };
            controls.Children.Add(changeFiles);
            consent = WsCard(body);
            WsLabel(consent, "Allow access on this PC", 18);
            WsLabel(consent, "First approve access here. Then choose a regular ChatGPT session in your browser or the local Codex plugin.");
            WsLabel(consent, "This prepares the local plugin and lets the assistant operate the app without asking again for routine work, including future registered features, settings, learning and local file operations. It can share private financial data, results, workspace and history with ChatGPT.");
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
            Connect = Action(WsRow(consent), "Allow app access", "assistant.pair", primary: true);
            chat = WsCard(body);
            WsLabel(chat, "Regular ChatGPT", 19);
            chatState = WsLabel(chat, "");
            chatState.FontWeight = FontWeights.SemiBold;
            AutomationProperties.SetLiveSetting(chatState, AutomationLiveSetting.Polite);
            WsLabel(chat, "Starting a session gives the ChatGPT account signed in to your default browser access to this app. Private audit data and results can pass through Get It Taxed Chat. Check the account first and keep the link private.");
            var chatActions = WsRow(chat);
            ChatStart = Action(chatActions, "Start ChatGPT session", "assistant.chat.start", primary: true);
            ChatStop = Action(chatActions, "Stop chat session", "assistant.chat.stop");
            ChatStop.ToolTip = "End browser access only. The local plugin and running tasks keep their permissions.";
            WsLabel(chat, "Keep this PC awake, Get It Taxed running and the browser tab open. If sign-in interrupts setup, choose Reopen chat tab. Sessions expire after 15 minutes without a tool call or 4 hours in total.");
            WsLabel(chat, "In the same account, choose Get It Taxed Chat in a supported web, desktop or mobile chat. Ask “List my audit modes using audit.modes.” Availability depends on your account and client.");
            WsLabel(body, "Codex on this PC", 19);
            localState = WsLabel(body, "");
            AutomationProperties.SetLiveSetting(localState, AutomationLiveSetting.Polite);
            cacheNotice = WsLabel(body, "");
            note = WsLabel(body, "");
            var localActions = WsRow(body);
            Setup = Action(localActions, "Open Codex setup", "open");
            Repair = Action(localActions, "Repair connection", "assistant.repair");
            Export = Action(localActions, "Export plugin ZIP", "assistant.export");
            var tools = new StackPanel();
            advanced = new Expander { Header = "Advanced local MCP connection", Content = tools, Margin = new Thickness(0, 8, 0, 10) };
            body.Children.Add(advanced);
            WsLabel(tools, "Only use this configuration with trusted local clients. Anyone using this connection gets the same access. Keep it private, including your clipboard history.");
            config = WsLabel(tools, "");
            config.FlowDirection = FlowDirection.LeftToRight;
            var actions = WsRow(tools);
            reveal = Action(actions, "Open config folder", "reveal");
            copy = Action(actions, "Copy MCP configuration", "copy");
            WsLabel(body, "Disconnect revokes both connections. Emergency stop also requests cancellation of active work. GitHub changes need a separate connection.");
            host.ApplyVisualTree(shell);
            Render();
            Loaded += (_, _) => { Pending = ReadAsync(); poll.Start(); };
            poll.Tick += async (_, _) => await ReadAsync();
            Closed += (_, _) => { closed = true; revision++; poll.Stop(); };
        }

        private Button Action(Panel panel, string label, string method, bool primary = false)
        {
            var button = new Button { Content = label, Margin = new Thickness(0, 4, 8, 4),
                ContentTemplate = (DataTemplate)host.FindResource("WrappedOption") };
            if (primary) button.Style = (Style)host.FindResource("PrimaryButton");
            button.Click += (_, _) => Pending = method == "assistant.status" ? ReadAsync() : RunAsync(method);
            panel.Children.Add(button);
            return button;
        }

        private static string Paths(JsonObject value) =>
            $"Template   {value.Text("template_path")}\nSource   {value.Text("source_path")}\nOutput   {value.Text("output_dir")}";

        private bool ChatAllowed => status.Flag("connected") && status.Flag("autonomous") &&
            status.Flag("full_control") && status.Flag("share_results");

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
            title.Text = !loaded ? "Checking access on this PC…" : !linked ? "No access granted" : "App access granted on this PC";
            localState.Text = !loaded ? "Local plugin status unavailable" : !linked ? "Local plugin access is off"
                : repair ? "Local plugin needs repair"
                : !market ? "Earlier plugin authorized"
                : state == "active" && seen && age is >= 0 and <= 120 ? "Recent local plugin call verified"
                : seen ? "Previously used on this PC" : "Local files prepared. No verified plugin call yet.";
            if (linked && seen) localState.Text += $"   ·   Last successful call   {time.ToLocalTime():g}";
            string version = status.Text("version");
            detail.Text = linked && version.Length > 0 ? $"Version {version}" : "";
            WsVisible(detail, detail.Text.Length > 0);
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
            note.Text = !linked ? "Approve app access above to prepare the local plugin."
                : repair ? status.Text("message") + " Repair the local files or export the ZIP without changing your permissions."
                : "Use Get It Taxed in a local Codex chat. Installing the local plugin does not connect regular chats.";
            WsVisible((Border)consent.Parent, loaded && ((!market && !repair) || replacingFiles));
            WsVisible((Border)chat.Parent, ChatAllowed);
            chatState.Text = !loaded || chatActive is null ? "Chat session status unavailable. Refresh to check."
                : !chatActive.Value ? "Chat session off"
                : chatConnected ? "Browser tab reached this PC recently. Try a tool call in chat."
                : "Waiting for the browser tab to reach this PC…";
            ChatStart.Content = chatActive == true ? "Reopen chat tab" : "Start ChatGPT session";
            AutomationProperties.SetName(ChatStart, (string)ChatStart.Content);
            ChatStart.IsEnabled = available && ChatAllowed && chatActive.HasValue && !replacingFiles;
            WsVisible(ChatStop, chatActive != false);
            ChatStop.IsEnabled = !changing && ChatAllowed;
            WsVisible(changeFiles, market || repair);
            changeFiles.Content = replacingFiles ? "Keep current access" : "Change audit access";
            AutomationProperties.SetName(changeFiles, (string)changeFiles.Content);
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

        private async Task ReadChatAsync(int current)
        {
            if (!ChatAllowed) { chatActive = false; chatConnected = false; return; }
            try
            {
                var response = await request("assistant.chat.status", new());
                if (closed || current != revision) return;
                chatActive = response.Flag("active");
                chatConnected = response.Flag("connected");
            }
            catch (Exception ex) when (IsUiException(ex))
            {
                // A failed browser check must not block local setup or revocation.
                if (!closed && current == revision) chatActive = null;
            }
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
                await ReadChatAsync(current);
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

        private async Task StartChatAsync(int current)
        {
            var response = await request("assistant.chat.start", new() { ["confirmed"] = true });
            if (closed || current != revision) return;
            chatActive = response.Flag("active");
            chatConnected = false;
            string link = response.Text("url");
            response.Remove("url");
            try
            {
                if (!chatActive.Value || !IsChatSessionLink(link))
                    throw new UserInputException("Invalid browser handoff.");
                openTab(link);
                feedback.Text = "Check your default browser. If asked, allow this site to connect to the app on this PC.";
            }
            catch (Exception ex) when (IsUiException(ex) || ex is System.Security.SecurityException or NotSupportedException)
            {
                // Shell exceptions can include the full launch URL.
                await request("assistant.chat.stop", new());
                if (closed || current != revision) return;
                chatActive = false;
                feedback.Text = "Could not open a verified chat tab. Check your default browser and start a new session.";
            }
        }

        private async Task RunAsync(string method)
        {
            bool rescue = method is "assistant.disconnect" or "assistant.stop";
            bool chatAction = method is "assistant.chat.start" or "assistant.chat.stop";
            if (closed || revoking || (changing && !rescue)) return;
            int current = ++revision;
            changing = true;
            revoking = rescue;
            Render();
            feedback.Text = rescue ? "Revoking access…" : chatAction ? "Updating chat session…" : "Checking local setup…";
            try
            {
                if (method == "assistant.chat.start")
                {
                    await StartChatAsync(current);
                    return;
                }
                if (method == "assistant.chat.stop")
                {
                    var stopped = await request(method, new());
                    if (closed || current != revision) return;
                    chatActive = stopped.Flag("active");
                    chatConnected = stopped.Flag("connected");
                    feedback.Text = chatActive.Value ? "Check chat status and try stopping again."
                        : "Chat session stopped. Local access is unchanged.";
                    return;
                }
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
                if (method == "assistant.pair" || rescue)
                {
                    replacingFiles = false;
                    await ReadChatAsync(current);
                    if (closed || current != revision) return;
                }
                feedback.Text = method switch
                {
                    "assistant.pair" => "Access approved. Choose Regular ChatGPT or Codex on this PC.",
                    "open" when status.Flag("marketplace") && status.Text("state") != "repair" => open(status),
                    "open" => "Plugin setup needs attention. Review the recovery options.",
                    "assistant.repair" => "Repair requested. Check the setup and ask Codex to make a new call.",
                    "assistant.disconnect" => status.Text("message", "Access revoked. You can remove the plugin from ChatGPT."),
                    "assistant.stop" => status.Text("message",
                        $"Access revoked. Cancellation requested for {status.NumberText("cancel_requested", "0")} active operations."),
                    "assistant.export" => revealPackage(status.Text("package")),
                    _ => UseAssistantConfig(status, method == "copy")
                };
            }
            catch (Exception ex) when (IsUiException(ex) || ex is System.Runtime.InteropServices.ExternalException)
            {
                if (!closed && revision == current)
                {
                    if (chatAction) chatActive = null;
                    feedback.Text = chatAction ? "Chat session could not be updated. Refresh status or disconnect to revoke access."
                        : host.UserMessage(ex);
                }
            }
            finally
            {
                if (revision == current)
                {
                    changing = revoking = false;
                    if (!closed) Render();
                    if (!closed && method == "assistant.pair" && ChatStart.IsEnabled) ChatStart.Focus();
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
