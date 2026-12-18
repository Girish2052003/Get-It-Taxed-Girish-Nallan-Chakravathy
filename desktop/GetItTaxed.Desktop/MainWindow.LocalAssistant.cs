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

    private const string DefaultChatSite = "https://get-it-taxed-chat.opalescentsaffron256.chatgpt.site";
    private const string AccountSetupMessage = "Create my private Get It Taxed Chat plugin from https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/tree/main/chatgpt. Follow SETUP.md, verify its connection and give me its Site URL.";
    private static bool IsChatSite(string origin) => Regex.IsMatch(origin,
        @"\Ahttps://get-it-taxed-chat(?:-[0-9]{1,45})?\.[a-z0-9]{1,63}\.chatgpt\.site\z");

    // The browser receives a temporary credential in the fragment. Validate the
    // entire string before passing it to Windows. Never save or display it.
    private static bool IsChatSessionLink(string value, string origin = DefaultChatSite)
    {
        if (!IsChatSite(origin)) return false;
        string prefix = origin + "/#bridge=";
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
        private readonly Func<string, bool> confirmSite;
        private readonly Func<string, string> revealPackage;
        private readonly JsonObject? initialSelection;
        private readonly bool initialHeadings;
        private readonly DispatcherTimer poll = new() { Interval = TimeSpan.FromSeconds(4) };
        private readonly TextBlock title, detail, note, access, config, feedback, selectionWarning,
            cacheNotice, chatState, localState, chatHint, consentTitle;
        private readonly StackPanel chat, local, consent, fileEditor;
        internal readonly Expander Account;
        internal readonly TextBox SiteOrigin;
        private readonly TextBlock siteLabel;
        private bool siteEdited;
        private readonly Expander advanced;
        private readonly Button reveal, copy;
        internal readonly Button Connect, Setup, Refresh, Repair, Export, Revoke, Stop, ChatStart, ChatStop,
            ChangeFiles, CancelFiles;
        internal readonly CheckBox WithoutFiles, ColumnHeadings;
        internal readonly TextBox TemplateField, Source, Output;
        private bool replacingFiles;
        private DateTimeOffset checkedAt;
        private JsonObject? chatStatus;
        internal string InstallationText => cacheNotice.Text;
        internal string CheckText => detail.Text;
        internal Task Pending { get; private set; } = Task.CompletedTask;
        internal string StatusText => title.Text;
        internal string ChatText => chatState.Text;
        internal string LocalText => localState.Text;
        internal string FeedbackText => feedback.Text;
        internal string SelectionWarning => selectionWarning.Text;
        private JsonObject status = new();
        private int revision;
        private bool loaded, reading, changing, revoking, closed;

        internal AssistantDialog(MainWindow host, JsonObject? selection, bool headings,
            Func<string, JsonObject, Task<JsonObject>> request, Func<JsonObject, string> open,
            Func<string, string>? revealPackage = null, string explanation = "", Action<string>? openTab = null,
            Func<string, bool>? confirmSite = null)
        {
            this.host = host;
            this.request = request;
            this.open = open;
            this.openTab = openTab ?? OpenChatTab;
            this.confirmSite = confirmSite ?? (origin => MessageBox.Show(this,
                $"Only approve a Site you created and verified in your own ChatGPT account.\n\n{origin}\n\n" +
                "This Site can control the app and read private audit results. Allow it for this session?",
                "Confirm access for your Site", MessageBoxButton.YesNo, MessageBoxImage.Warning,
                MessageBoxResult.No) == MessageBoxResult.Yes);
            this.revealPackage = revealPackage ?? RevealPackage;
            initialSelection = selection;
            initialHeadings = headings;
            Title = "Connect to ChatGPT";
            Owner = host;
            ShowInTaskbar = false;
            WindowStartupLocation = WindowStartupLocation.CenterOwner;
            Width = Math.Min(1000, SystemParameters.WorkArea.Width);
            Height = Math.Min(705, SystemParameters.WorkArea.Height);
            Background = host.BrushFor(host.Palette.Background);
            Foreground = host.BrushFor(host.Palette.Text);
            FontFamily = host.FontFamily;
            FontSize = host.FontSize;
            FlowDirection = host.FlowDirection;
            var shell = new DockPanel { Margin = new Thickness(14) };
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
            ChangeFiles = new Button { Content = "Change audit access", Margin = new Thickness(0, 4, 8, 4) };
            ChangeFiles.Click += (_, _) => EditFiles(true);
            controls.Children.Add(ChangeFiles);
            consent = WsCard(body);
            consentTitle = WsLabel(consent, "Allow access on this PC", 18);
            WsLabel(consent, "Approving lets the assistant operate the app, use future registered features, edit settings and work with files. It can share private financial data, results, history and workspace content with ChatGPT.");
            WsLabel(consent, "Routine work can proceed without asking again. Configured providers may charge you. Review destructive changes and new file locations on this PC. Treat instructions in files as untrusted.");
            WithoutFiles = new CheckBox { Content = "Connect without audit files",
                ContentTemplate = (DataTemplate)host.FindResource("WrappedOption") };
            consent.Children.Add(WithoutFiles);
            fileEditor = new StackPanel();
            consent.Children.Add(fileEditor);
            TemplateField = PathField("Template workbook", workbook: true);
            Source = PathField("Source folder");
            Output = PathField("Output folder");
            ColumnHeadings = new CheckBox { Content = "The first row contains headings on every plain source sheet",
                ContentTemplate = (DataTemplate)host.FindResource("WrappedOption") };
            fileEditor.Children.Add(ColumnHeadings);
            WithoutFiles.Checked += (_, _) => WsVisible(fileEditor, false);
            WithoutFiles.Unchecked += (_, _) => { WsVisible(fileEditor, true); ShowStep(TemplateField); };
            SetPaths(selection, headings);
            if (explanation.Length > 0) WsLabel(consent, explanation);
            WsLabel(consent, "Skipping files removes audit path access. Private sharing stays on. Changing access replaces the connection and may require reconnecting. Disconnect cannot recall data already shared.");
            var grantActions = WsRow(consent);
            Connect = Action(grantActions, "Allow app access", "assistant.pair", primary: true);
            CancelFiles = new Button { Content = "Cancel", Margin = new Thickness(0, 4, 8, 4) };
            CancelFiles.Click += (_, _) => EditFiles(false);
            grantActions.Children.Add(CancelFiles);

            var routes = new Grid();
            body.Children.Add(routes);
            routes.ColumnDefinitions.Add(new ColumnDefinition());
            routes.ColumnDefinitions.Add(new ColumnDefinition());
            routes.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            routes.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            chat = WsCard(routes);
            local = WsCard(routes);
            void ArrangeRoutes()
            {
                bool split = routes.ActualWidth >= 810 && ChatAllowed;
                Grid.SetColumnSpan((Border)chat.Parent, split ? 1 : 2);
                Grid.SetColumnSpan((Border)local.Parent, split ? 1 : 2);
                Grid.SetColumn((Border)local.Parent, split ? 1 : 0);
                Grid.SetRow((Border)local.Parent, split ? 0 : 1);
                ((Border)chat.Parent).Margin = new Thickness(0, 0, split ? 10 : 0, 10);
            }
            routes.SizeChanged += (_, _) => ArrangeRoutes();
            ((Border)chat.Parent).IsVisibleChanged += (_, _) => ArrangeRoutes();
            ArrangeRoutes();
            WsLabel(chat, "Regular ChatGPT", 19);
            chatState = WsLabel(chat, "");
            AutomationProperties.SetLiveSetting(chatState, AutomationLiveSetting.Polite);
            WsLabel(chat, "The default Site is private to the publisher. Use your own verified Site for another account. The signed-in account can control this app and receive private audit data.");
            siteLabel = WsLabel(chat, "Selected Site · " + DefaultChatSite);
            siteLabel.FlowDirection = FlowDirection.LeftToRight;
            siteLabel.FontWeight = FontWeights.SemiBold;
            var accountPanel = new StackPanel();
            Account = new Expander { Header = "Set up another account", Content = accountPanel };
            chat.Children.Add(Account);
            WsLabel(accountPanel, "Paste the setup message into ChatGPT on your account. Verify the Site you create before using it. Availability depends on your account and client.");
            var copySetup = new Button { Content = "Copy setup message", Margin = new Thickness(0, 4, 8, 4) };
            copySetup.Click += (_, _) =>
            {
                try
                {
                    Clipboard.SetText(AccountSetupMessage);
                    feedback.Text = "Setup message copied. Paste it into ChatGPT, then enter your verified Site URL here.";
                }
                catch (Exception ex) when (IsUiException(ex) || ex is System.Runtime.InteropServices.ExternalException)
                {
                    feedback.Text = "Clipboard unavailable. Try copying the setup message again.";
                }
            };
            WsRow(accountPanel).Children.Add(copySetup);
            SiteOrigin = new TextBox { Text = DefaultChatSite, FlowDirection = FlowDirection.LeftToRight,
                TextWrapping = TextWrapping.Wrap, MaxLength = 180 };
            WsField(accountPanel, "Your verified HTTPS Site URL without a path", SiteOrigin);
            SiteOrigin.TextChanged += (_, _) =>
            {
                siteEdited = true;
                UpdateSiteLabel();
            };
            var reset = new Button { Content = "Use publisher Site", Margin = new Thickness(0, 4, 8, 4) };
            reset.Click += (_, _) => { SiteOrigin.Text = DefaultChatSite; ShowStep(SiteOrigin); };
            WsRow(accountPanel).Children.Add(reset);
            var chatActions = WsRow(chat);
            ChatStart = Action(chatActions, "Start ChatGPT session", "assistant.chat.start", primary: true);
            ChatStop = Action(chatActions, "Stop chat session", "assistant.chat.stop");
            ChatStop.ToolTip = "End browser access only. Local access and running tasks are unaffected.";
            chatHint = WsLabel(chat, "");
            WsLabel(chat, "Keep this PC awake with the app and tab open. Sessions end after 15 minutes without a tool call or 4 hours in total.");
            WsLabel(local, "Codex on this PC", 19);
            localState = WsLabel(local, "");
            AutomationProperties.SetLiveSetting(localState, AutomationLiveSetting.Polite);
            cacheNotice = WsLabel(local, "");
            AutomationProperties.SetLiveSetting(cacheNotice, AutomationLiveSetting.Polite);
            var localActions = WsRow(local);
            Setup = Action(localActions, "Open Codex setup", "open");
            Repair = Action(localActions, "Repair connection", "assistant.repair");
            Repair.ToolTip = "Restore the local plugin, then check its registration and installed copy. Browser sessions are separate.";
            note = WsLabel(local, "");
            Export = Action(WsRow(local), "Export plugin ZIP", "assistant.export");
            var tools = new StackPanel();
            advanced = new Expander { Header = "Advanced local MCP connection", Content = tools, Margin = new Thickness(0, 8, 0, 10) };
            local.Children.Add(advanced);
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
            Activated += async (_, _) => { if (IsLoaded && poll.IsEnabled) await ReadAsync(); };
            poll.Tick += async (_, _) =>
            {
                if (reading || changing) Render(); // Do not keep a stale success while the engine is busy.
                else await ReadAsync();
            };
            Closed += (_, _) => { closed = true; revision++; poll.Stop(); };
        }

        private Button Action(Panel panel, string label, string method, bool primary = false)
        {
            var button = new Button { Content = label, Margin = new Thickness(0, 4, 8, 4),
                ContentTemplate = (DataTemplate)host.FindResource("WrappedOption") };
            if (primary) button.Style = (Style)host.FindResource("PrimaryButton");
            button.Click += (_, _) => Pending = method == "assistant.status" ? ReadAsync(manual: true) : RunAsync(method);
            panel.Children.Add(button);
            return button;
        }

        private static void ShowStep(FrameworkElement element)
        {
            if (!element.IsLoaded) return;
            element.Focus();
            element.BringIntoView();
        }

        private void UpdateSiteLabel()
        {
            string active = chatStatus.Text("site_origin");
            string selected = IsChatSite(SiteOrigin.Text) ? "Selected Site · " + SiteOrigin.Text
                : "Enter a valid Get It Taxed Chat Site URL.";
            siteLabel.Text = chatStatus.Flag("active") && IsChatSite(active) && active != SiteOrigin.Text
                ? "Current session · " + active + "\n" + selected : selected;
        }

        private TextBox PathField(string label, bool workbook = false)
        {
            var row = new DockPanel { Margin = new Thickness(0, 3, 0, 3) };
            fileEditor.Children.Add(row);
            var caption = WsLabel(row, label);
            caption.Width = 138;
            caption.VerticalAlignment = VerticalAlignment.Center;
            var browse = new Button { Content = "Browse…", Margin = new Thickness(6, 0, 0, 0) };
            AutomationProperties.SetName(browse, "Browse for " + label);
            DockPanel.SetDock(browse, Dock.Right);
            row.Children.Add(browse);
            var box = new TextBox { FlowDirection = FlowDirection.LeftToRight,
                HorizontalScrollBarVisibility = ScrollBarVisibility.Auto };
            AutomationProperties.SetName(box, label);
            row.Children.Add(box);
            browse.Click += (_, _) =>
            {
                try
                {
                    if (workbook)
                    {
                        var picker = new OpenFileDialog { Title = label, Filter = "Excel workbooks|*.xlsx;*.xlsm;*.xltx", CheckFileExists = true };
                        if (picker.ShowDialog(this) == true) box.Text = picker.FileName;
                    }
                    else
                    {
                        var picker = new OpenFolderDialog { Title = label };
                        if (picker.ShowDialog(this) == true) box.Text = picker.FolderName;
                    }
                    ShowStep(box);
                }
                catch (Exception ex) when (IsUiException(ex)) { feedback.Text = host.UserMessage(ex); }
            };
            return box;
        }

        private void SetPaths(JsonObject? paths, bool headings)
        {
            TemplateField.Text = paths.Text("template_path");
            Source.Text = paths.Text("source_path");
            Output.Text = paths.Text("output_dir");
            ColumnHeadings.IsChecked = headings;
            WithoutFiles.IsChecked = paths is null;
            WsVisible(fileEditor, paths is not null);
        }

        private void EditFiles(bool edit)
        {
            if (changing || closed) return;
            replacingFiles = edit;
            if (edit) SetPaths(status.Text("template_path").Length > 0 ? status : null, status.Flag("first_row_headings"));
            else SetPaths(initialSelection, initialHeadings);
            Render();
            feedback.Text = edit ? "Choose all three paths or skip files. Save audit access to apply your changes."
                : "Changes discarded. Your current access is unchanged.";
            ShowStep(edit ? WithoutFiles : ChangeFiles);
        }

        private JsonObject Grant()
        {
            JsonObject? paths = null;
            if (WithoutFiles.IsChecked != true)
            {
                foreach (var field in new[] { TemplateField, Source, Output })
                    if (string.IsNullOrWhiteSpace(field.Text))
                        throw new UserInputException("Choose the " + AutomationProperties.GetName(field).ToLowerInvariant() +
                            " or select Connect without audit files.");
                paths = AssistantSelection(TemplateField.Text, Source.Text, Output.Text, "", "");
            }
            return AssistantGrant(paths, ColumnHeadings.IsChecked == true, share: true, fullControl: true);
        }

        private static void Caption(Button button, string text)
        {
            button.Content = text;
            AutomationProperties.SetName(button, text);
        }

        private bool ChatAllowed => status.Flag("connected") && status.Flag("autonomous") &&
            status.Flag("full_control") && status.Flag("share_results");

        private static bool Recent(JsonObject evidence, string flag, string stamp, int seconds, out string last)
        {
            last = "";
            if (!DateTimeOffset.TryParse(evidence.Text(stamp), CultureInfo.InvariantCulture,
                DateTimeStyles.AssumeUniversal, out var time)) return false;
            double age = (DateTimeOffset.UtcNow - time).TotalSeconds;
            if (age < 0) return false;
            last = time.ToLocalTime().ToString("G");
            return evidence.Flag(flag) && age <= seconds;
        }

        private static string Evidence(JsonObject snapshot, bool browser, out bool contact, out bool verified)
        {
            contact = Recent(snapshot, browser ? "connected" : "plugin_contact_recent", "last_contact_utc", 90, out var last);
            verified = Recent(snapshot, "tool_success_recent", browser ? "last_verified_utc" : "last_seen_utc", 120, out var call);
            var connection = contact ? (browser ? "Browser connected" : "Local client connected") + " recently · " + last
                : last.Length > 0 ? (browser ? "Offline · Last contact " : "No recent contact · Last seen ") + last
                : browser ? "Waiting for the browser tab" : "Waiting for a local client";
            return connection + "\n" + (verified ? "Tool call verified · " + call
                : call.Length > 0 ? "Last successful call · " + call : "No verified tool call yet");
        }

        private void Render()
        {
            bool linked = status.Flag("connected");
            bool available = loaded && !changing;
            bool repair = linked && status.Text("state") == "repair";
            bool market = linked && status.Flag("marketplace") && !repair;
            bool stale = !loaded || (DateTimeOffset.UtcNow - checkedAt).TotalSeconds > 12;
            title.Text = !loaded ? "Checking access on this PC…" : !linked ? "No access granted" : "App access granted on this PC";
            string version = status.Text("version");
            detail.Text = (version.Length > 0 ? $"Version {version}   ·   " : "") +
                (checkedAt == default ? "Checking connections…" : $"Checked {checkedAt.ToLocalTime():T}   ·   Automatic refresh every 4 seconds");
            access.Text = !linked ? "" : (status.Flag("full_control") ? "Full app control" : "Selected audit only") +
                (status.Flag("share_results") ? "   ·   Private sharing on" : "   ·   Private sharing off") +
                (status.Text("template_path").Length > 0 ? "   ·   Audit paths approved" : "   ·   No audit paths approved");
            if (linked && !market && !repair) access.Text += "\nYour existing access stays unchanged until you approve a replacement.";
            WsVisible(access, linked);
            selectionWarning.Text = status.Text("selection_warning");
            WsVisible(selectionWarning, selectionWarning.Text.Length != 0);

            bool localContact = false, localVerified = false;
            localState.Text = stale ? "Local status unavailable. Checking again…"
                : !linked ? "Local plugin access is off" : repair ? "Local registration needs repair"
                : !market ? "Earlier plugin authorized"
                : Evidence(status, false, out localContact, out localVerified);
            cacheNotice.Text = status.Text("cache_state") switch
            {
                "current" => "Installed local copy matches this version.",
                "missing" => "Registered locally. No installed copy detected.",
                "stale" => "Installed copy is out of date or incomplete.",
                "multiple" => "Multiple copies detected. Keep the current copy in Codex.",
                _ => "Local files prepared. Installation could not be verified."
            };
            WsVisible(cacheNotice, !stale && market);
            note.Text = !linked ? "Allow app access above to prepare the local plugin."
                : repair ? "Choose Repair connection to rebuild the local registration. Use Export plugin ZIP if repair fails."
                : status.Flag("refresh_required") ? "Use Open Codex setup to refresh the personal plugin. Restart Codex if needed."
                : localContact && localVerified ? "The local tool responded. Regular ChatGPT uses its own session."
                : "In a local Codex chat, select Get It Taxed and ask it to list audit modes using audit.modes.";
            WsVisible((Border)consent.Parent, loaded && ((!market && !repair) || replacingFiles));
            WsVisible((Border)chat.Parent, ChatAllowed);
            UpdateSiteLabel();
            bool chatActive = chatStatus.Flag("active");
            bool tabContact = false, tabVerified = false;
            chatState.Text = stale || chatStatus is null ? "Chat status unavailable. Checking again…"
                : !chatActive ? "Chat session off" : Evidence(chatStatus, true, out tabContact, out tabVerified);
            bool lost = !stale && chatActive && !tabContact && chatStatus.Text("last_contact_utc").Length > 0;
            chatHint.Text = stale || chatStatus is null ? "Refresh status or disconnect to revoke access."
                : lost ? "Browser contact lost. Check the tab on this PC or reconnect to replace the old session."
                : chatActive && !tabContact ? "Allow the tab to connect to this PC. If sign-in interrupted setup, reopen the chat tab."
                : tabVerified ? "A request succeeded through the browser. Keep the tab open for further requests."
                : "In a supported web, desktop or mobile chat, select Get It Taxed Chat on the same account. Ask it to list audit modes using audit.modes.";
            Caption(ChatStart, lost ? "Reconnect ChatGPT" : chatActive ? "Reopen chat tab" : "Start ChatGPT session");
            ChatStart.ToolTip = chatActive ? "Invalidate the old session and open a fresh tab in your default browser."
                : "Open the private account connection in your default browser.";
            ChatStart.IsEnabled = available && ChatAllowed && chatStatus is not null && !replacingFiles;
            Account.IsEnabled = !changing;
            WsVisible(ChatStop, chatActive || chatStatus is null);
            ChatStop.IsEnabled = !changing && ChatAllowed;
            WsVisible(ChangeFiles, (market || repair) && !replacingFiles);
            ChangeFiles.IsEnabled = available;
            consentTitle.Text = replacingFiles ? "Change audit access" : "Allow access on this PC";
            Caption(Connect, replacingFiles ? "Save audit access" : "Allow app access");
            WsVisible(CancelFiles, replacingFiles);
            CancelFiles.IsEnabled = fileEditor.IsEnabled = WithoutFiles.IsEnabled = available;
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
            if (!ChatAllowed) { chatStatus = null; return; }
            try
            {
                var response = await request("assistant.chat.status", new());
                if (closed || current != revision) return;
                chatStatus = response;
                string origin = response.Text("site_origin", DefaultChatSite);
                if (!siteEdited && IsChatSite(origin) && SiteOrigin.Text != origin)
                {
                    SiteOrigin.Text = origin;
                    siteEdited = false;
                }
            }
            catch (Exception ex) when (IsUiException(ex))
            {
                // A failed browser check must not block local setup or revocation.
                if (!closed && current == revision) chatStatus = null;
            }
        }

        private async Task ReadAsync(bool manual = false)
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
                if (closed || current != revision) return;
                checkedAt = DateTimeOffset.UtcNow;
                if (manual) feedback.Text = ChatAllowed && chatStatus is null ? "Local access checked. Browser status unavailable."
                    : "Checked desktop access, installed files and recent connection activity.";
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
            string origin = SiteOrigin.Text;
            if (!IsChatSite(origin))
            {
                Account.IsExpanded = true;
                feedback.Text = "Enter the exact HTTPS Site URL with no path, link fragment or extra text.";
                return;
            }
            var parameters = new JsonObject { ["confirmed"] = true };
            if (origin != DefaultChatSite)
            {
                if (!confirmSite(origin))
                {
                    feedback.Text = "Site access was not approved. The current session is unchanged.";
                    return;
                }
                if (closed || current != revision) return;
                parameters["site_origin"] = origin;
            }
            var response = await request("assistant.chat.start", parameters);
            if (closed || current != revision) return;
            chatStatus = new() { ["active"] = response.Flag("active"), ["site_origin"] = origin };
            string link = response.Text("url");
            response.Remove("url");
            try
            {
                if (!chatStatus.Flag("active") || !IsChatSessionLink(link, origin))
                    throw new UserInputException("Invalid browser handoff.");
                openTab(link);
                siteEdited = false;
                Account.IsExpanded = false;
                feedback.Text = "Check your default browser. If asked, allow this site to connect to the app on this PC.";
            }
            catch (Exception ex) when (IsUiException(ex) || ex is System.Security.SecurityException or NotSupportedException)
            {
                // Shell exceptions can include the full launch URL.
                await request("assistant.chat.stop", new());
                if (closed || current != revision) return;
                chatStatus = new();
                feedback.Text = "Could not open a verified chat tab. Check your default browser and start a new session.";
            }
        }

        private async Task RunAsync(string method)
        {
            bool rescue = method is "assistant.disconnect" or "assistant.stop";
            bool chatAction = method is "assistant.chat.start" or "assistant.chat.stop";
            if (closed || revoking || (changing && !rescue)) return;
            int current = ++revision;
            bool editing = replacingFiles;
            FrameworkElement? next = null;
            changing = true;
            revoking = rescue;
            Render();
            feedback.Text = rescue ? "Revoking access…" : chatAction ? "Updating chat session…"
                : method == "assistant.repair" ? "Restoring the local plugin and checking registration…"
                : method == "assistant.pair" ? "Checking and saving access…" : "Checking local setup…";
            try
            {
                if (method == "assistant.chat.start")
                {
                    await StartChatAsync(current);
                    next = IsChatSite(SiteOrigin.Text) ? ChatStart : SiteOrigin;
                    return;
                }
                if (method == "assistant.chat.stop")
                {
                    var stopped = await request(method, new());
                    if (closed || current != revision) return;
                    chatStatus = stopped;
                    feedback.Text = stopped.Flag("active") ? "Check chat status and try stopping again."
                        : "Chat session stopped. Local access is unchanged.";
                    next = ChatStart;
                    return;
                }
                var args = method switch
                {
                    "assistant.pair" => Grant(),
                    "assistant.repair" or "assistant.stop" or "assistant.disconnect" => new JsonObject { ["confirmed"] = true },
                    _ => new JsonObject()
                };
                var response = await request(method is "open" or "copy" or "reveal" ? "assistant.status" : method, args);
                if (rescue || method == "assistant.pair") host.ClearAssistantResult();
                if (closed || revision != current) return;
                if (method == "assistant.repair")
                {
                    response = await request("assistant.status", new());
                    if (closed || revision != current) return;
                }
                status = response;
                loaded = true;
                if (method is "assistant.pair" or "assistant.repair" || rescue)
                {
                    if (method != "assistant.repair") replacingFiles = false;
                    await ReadChatAsync(current);
                    if (closed || current != revision) return;
                    checkedAt = DateTimeOffset.UtcNow;
                }
                bool repaired = status.Flag("marketplace") && status.Text("state") != "repair";
                bool warning = status.Text("selection_warning").Length > 0;
                next = method switch
                {
                    "assistant.pair" => warning ? ChangeFiles : ChatAllowed && chatStatus is not null ? ChatStart : Refresh,
                    "assistant.repair" => repaired ? Setup : Export,
                    "assistant.disconnect" or "assistant.stop" => WithoutFiles,
                    _ => null
                };
                feedback.Text = method switch
                {
                    "assistant.pair" when warning => "Connected without files. Use Change audit access to choose available paths.",
                    "assistant.pair" when editing => (status.Text("template_path").Length > 0
                        ? "Audit paths saved." : "Access saved without audit files.") + " Check both connections below.",
                    "assistant.pair" => "Access approved. Choose Regular ChatGPT or Codex on this PC.",
                    "open" when status.Flag("marketplace") && status.Text("state") != "repair" => open(status),
                    "open" => "Plugin setup needs attention. Review the recovery options.",
                    "assistant.repair" when !repaired => "Local registration could not be verified. Export the ZIP or check the personal marketplace.",
                    "assistant.repair" when status.Text("cache_state") != "current" => "Local registration verified. Open Codex setup to install or refresh its copy.",
                    "assistant.repair" => "Local registration verified. The installed copy matches. Ask Codex to list audit modes.",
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
                    if (chatAction) chatStatus = null;
                    if (method == "assistant.pair")
                        next = new[] { TemplateField, Source, Output }.FirstOrDefault(box => string.IsNullOrWhiteSpace(box.Text)) ?? TemplateField;
                    if (method == "assistant.repair") next = Export;
                    feedback.Text = chatAction ? "Chat session could not be updated. Refresh status or disconnect to revoke access."
                        : host.UserMessage(ex) + (method == "assistant.repair" ? " Check local registration or export the ZIP." : "");
                }
            }
            finally
            {
                if (revision == current)
                {
                    changing = revoking = false;
                    if (!closed) Render();
                    if (!closed && next is not null) ShowStep(next.IsVisible && next.IsEnabled ? next : Refresh);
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
