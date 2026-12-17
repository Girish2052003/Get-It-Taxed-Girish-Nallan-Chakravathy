using System.IO;
using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;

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

    private static bool IsAssistantPackage(string file) =>
        Path.IsPathFullyQualified(file) && Path.GetExtension(file).Equals(".zip", StringComparison.OrdinalIgnoreCase)
            && string.Equals(Path.GetDirectoryName(file), Path.Combine(EngineClient.DataDirectory, "assistant", "Plugins"),
                StringComparison.OrdinalIgnoreCase);

    private async void OpenLocalAssistant_Click(object sender, RoutedEventArgs args)
    {
        if (assistantOpen) return;
        assistantOpen = true;
        try
        {
            await ExecuteUiAsync(async () =>
            {
                var status = await RequestAsync("assistant.status");
                if (!closing && ready) ShowAssistantDialog(status);
            }, LocalAssistantButton);
        }
        finally { assistantOpen = false; RefreshAuditAvailability(); }
    }

    private void ShowAssistantDialog(JsonObject status)
    {
        // A missing or unsuitable new selection must never block revocation of a previous grant.
        JsonObject? selection = null;
        string missing = "";
        try
        {
            selection = AssistantSelection(TemplatePath.Text, SourcePath.Text, OutputPath.Text,
                PlanPath.Text, WsText(extraSourceFolders));
        }
        catch (Exception ex) when (IsUiException(ex)) { missing = UserMessage(ex); }
        var shell = new DockPanel { Margin = new Thickness(18) };
        var dialog = new Window
        {
            Title = "Connect a local assistant", Owner = this, ShowInTaskbar = false,
            WindowStartupLocation = WindowStartupLocation.CenterOwner,
            Width = Math.Min(660, SystemParameters.WorkArea.Width), Height = Math.Min(720, SystemParameters.WorkArea.Height),
            Background = BrushFor(Palette.Background), Foreground = BrushFor(Palette.Text),
            FontFamily = FontFamily, FontSize = FontSize, FlowDirection = FlowDirection, Content = shell
        };
        var footer = new DockPanel { Margin = new Thickness(0, 8, 0, 0) };
        DockPanel.SetDock(footer, Dock.Bottom);
        shell.Children.Add(footer);
        var close = new Button { Content = "Close", IsCancel = true, IsDefault = true, Margin = new Thickness(8, 0, 0, 0) };
        DockPanel.SetDock(close, Dock.Right);
        footer.Children.Add(close);
        var feedback = WsLabel(footer, "");
        AutomationProperties.SetLiveSetting(feedback, AutomationLiveSetting.Polite);
        var body = new StackPanel();
        var scroll = new ScrollViewer { Content = body, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        shell.Children.Add(scroll);
        bool busy = false;
        dialog.Closing += (_, e) => { if (busy) e.Cancel = true; };

        static void ShowPaths(Panel card, JsonObject paths)
        {
            foreach (var (key, title) in new[] { ("template_path", "Template"), ("source_path", "Source"), ("output_dir", "Output") })
            {
                string path = paths.Text(key);
                if (path.Length > 0) WsLabel(card, $"{title}   ·   {path}").FlowDirection = FlowDirection.LeftToRight;
            }
        }
        CheckBox Option(Panel host, string label, bool initial = false)
        {
            var box = new CheckBox { Content = label, IsChecked = initial, ContentTemplate = (DataTemplate)FindResource("WrappedOption") };
            host.Children.Add(box);
            return box;
        }
        Button ActionButton(Panel panel, string title, bool primary = false)
        {
            var button = new Button { Content = title, Margin = new Thickness(0, 5, 8, 0) };
            if (primary) button.Style = (Style)FindResource("PrimaryButton");
            panel.Children.Add(button);
            return button;
        }
        async Task ChangeAsync(JsonObject? grant)
        {
            if (busy) return;
            bool revoke = grant is null;
            bool replace = status.Flag("connected");
            string question = revoke ? "Disconnect this plugin? Saved results and data already shared will remain."
                : grant.Flag("full_control") ? "Allow ChatGPT to control Get It Taxed on this PC? This includes local file operations, changing settings, learning and use of online services allowed by the app. A provider may charge for requests."
                : "Allow the assistant to run local audits with these files until you revoke access?";
            if (!revoke && replace) question += "\n\nThe old plugin will stop working. Install the replacement ZIP.";
            if (grant.Flag("share_results")) question += grant.Flag("full_control")
                ? "\n\nThis allows private financial data, workspace and audit history to be shared with ChatGPT."
                : "\n\nThis also allows complete result workbooks to be shared with the assistant.";
            if (MessageBox.Show(dialog, question, dialog.Title, MessageBoxButton.YesNo, MessageBoxImage.Question,
                    MessageBoxResult.No) != MessageBoxResult.Yes) return;
            busy = true;
            shell.IsEnabled = false;
            feedback.Text = revoke ? "Revoking access…" : "Checking the selection and preparing your ZIP…";
            try
            {
                var current = await RequestAsync("assistant.status");
                if (!JsonNode.DeepEquals(status, current))
                {
                    status = current;
                    feedback.Text = "Access changed in another window. Review it before continuing.";
                }
                else
                {
                    await RequestAsync(revoke ? "assistant.disconnect" : "assistant.connect",
                        grant ?? new JsonObject { ["confirmed"] = true });
                    status = await RequestAsync("assistant.status");
                    feedback.Text = revoke ? "Access revoked. You can remove the plugin from ChatGPT." : "ZIP ready. Follow the install steps above.";
                }
                Render();
                scroll.ScrollToHome();
            }
            catch (Exception ex) when (IsUiException(ex)) { feedback.Text = UserMessage(ex); }
            finally { busy = false; shell.IsEnabled = true; }
        }
        void Render()
        {
            body.Children.Clear();
            bool linked = status.Flag("connected");
            WsLabel(body, "Get It Taxed for ChatGPT", 23);
            WsLabel(body, "Choose one audit or connect the app. The plugin runs on this PC. Messages and tool replies can reach ChatGPT.");
            if (linked)
            {
                var active = WsCard(body);
                WsLabel(active, "Approved on this PC", 17);
                WsLabel(active, status.Flag("full_control") ? "App control" : "One selected local audit");
                ShowPaths(active, status);
                if (status.Text("template_path").Length > 0)
                    WsLabel(active, status.Flag("first_row_headings") ? "Row 1 is headings" : "Automatic heading detection");
                WsLabel(active, status.Flag("share_results") ? "Private data sharing on" : "Private data sharing off");
                string zip = status.Text("package");
                bool offered = IsAssistantPackage(zip);
                if (offered)
                {
                    WsLabel(active, "1. On ChatGPT web, open Plugins and choose Add ZIP file. Select the file below.");
                    WsLabel(active, Path.GetFileName(zip)).FontWeight = FontWeights.SemiBold;
                    WsLabel(active, "2. Open a local chat in ChatGPT Desktop on this PC. Enable Get It Taxed and ask “What can I do with Get It Taxed?”");
                }
                else WsLabel(active, "The plugin ZIP is unavailable. Replace access below to create another.");
                var row = WsRow(active);
                if (offered) ActionButton(row, "Open ZIP folder", true).Click += async (_, _) =>
                {
                    try
                    {
                        var current = await RequestAsync("assistant.status");
                        if (!dialog.IsVisible || busy) return;
                        if (!JsonNode.DeepEquals(status, current) || current.Text("package") != zip || !File.Exists(zip))
                            throw new UserInputException("The ZIP changed or is missing. Reopen this dialog to check access.");
                        OpenLocalItem(Path.GetDirectoryName(zip)!, directory: true);
                    }
                    catch (Exception ex) when (IsUiException(ex)) { feedback.Text = UserMessage(ex); }
                };
                ActionButton(row, "Revoke access").Click += async (_, _) => await ChangeAsync(null);
            }
            var setup = WsCard(body);
            WsLabel(setup, linked ? "Choose replacement access" : "Choose what the plugin can do", 17);
            var full = Option(setup, "Allow ChatGPT to control Get It Taxed on this PC");
            WsLabel(setup, "App control can change preferences, learning and models, use local files and contact providers under your network settings. Review destructive changes and file operations outside the selected paths on this PC. You can revoke access here.");
            var limited = WsLabel(setup, "Leave app control off for local checks on one selected audit. The assistant can start or stop its own runs, check progress and list results.");
            if (selection is null) limited.Text += " " + missing;
            var files = new StackPanel();
            setup.Children.Add(files);
            if (selection is not null) ShowPaths(files, selection);
            var headings = Option(files, "Row 1 has column names in every plain source sheet", FirstRowHeadings.IsChecked == true);
            var share = Option(setup, "Allow the assistant to read generated Excel workbooks");
            var disclosure = WsLabel(setup, "");
            var approve = ActionButton(WsRow(setup), linked ? "Replace access and create ZIP" : "Approve and create plugin ZIP", !linked);
            void ShowScope()
            {
                bool control = full.IsChecked == true;
                WsVisible(limited, !control);
                WsVisible(files, selection is not null && (!control || share.IsChecked == true));
                approve.IsEnabled = control || selection is not null;
                share.Content = control ? "Allow private data, workspace, financial reports and audit history in ChatGPT"
                    : "Allow the assistant to read generated Excel workbooks";
                disclosure.Text = control
                    ? "App control can start without choosing files. Sharing is required for financial work. If enabled, access extends beyond the selected audit."
                    : "Leave sharing off to keep workbook contents on this PC. Results can contain confidential financial data.";
            }
            full.Click += (_, _) => { share.IsChecked = false; ShowScope(); };
            share.Click += (_, _) => ShowScope();
            ShowScope();
            approve.Click += async (_, _) =>
            {
                bool control = full.IsChecked == true;
                bool sharing = share.IsChecked == true;
                await ChangeAsync(AssistantGrant(control && !sharing ? null : selection, headings.IsChecked == true, sharing, control));
            };
            WsLabel(body, "The ZIP contains local launch instructions. Keep it private. Installation and local chats depend on your ChatGPT plan and workspace. GitHub changes need a separate GitHub connection.");
            ApplyVisualTree(shell);
        }
        Render();
        dialog.ShowDialog();
    }
}
