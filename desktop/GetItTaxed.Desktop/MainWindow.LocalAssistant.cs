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

    private static JsonObject AssistantGrant(JsonObject selection, bool headings, bool share)
    {
        var request = selection.DeepClone().AsObject();
        request["first_row_headings"] = headings;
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
            string question = revoke ? "Revoke local access and stop any audit running through this plugin?"
                : replace ? "Replace the saved access? The old plugin will stop working and you’ll need to install the new ZIP."
                : "Allow the assistant to run local audits with these files until you revoke access?";
            if (grant.Flag("share_results")) question += "\n\nThis also allows complete result workbooks to be shared with the assistant.";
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
            WsLabel(body, "The plugin uses MCP to run local checks on this PC. No hosted server is needed. It can start or stop its audits and report progress, file counts and issue summaries.");
            if (linked)
            {
                var active = WsCard(body);
                WsLabel(active, "Approved on this PC", 17);
                ShowPaths(active, status);
                WsLabel(active, (status.Flag("first_row_headings") ? "Row 1 is headings" : "Automatic heading detection") +
                    (status.Flag("share_results") ? "  ·  Workbook sharing on" : "  ·  Workbook sharing off"));
                string zip = status.Text("package");
                bool offered = IsAssistantPackage(zip);
                if (offered)
                {
                    WsLabel(active, "1. On ChatGPT web, open Plugins and choose Add ZIP file. Select the file below.");
                    WsLabel(active, Path.GetFileName(zip)).FontWeight = FontWeights.SemiBold;
                    WsLabel(active, "2. Open a local chat in ChatGPT Desktop on this PC. Enable Get It Taxed and ask “Run my audit and show me any gaps.”");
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
            WsLabel(setup, linked ? "Replace with the current selection" : "Review the files for this plugin", 17);
            if (selection is null) WsLabel(setup, missing);
            else
            {
                ShowPaths(setup, selection);
                var headings = Option(setup, "Row 1 has column names in every plain source sheet", FirstRowHeadings.IsChecked == true);
                var share = Option(setup, "Allow the assistant to read generated Excel workbooks");
                WsLabel(setup, "Leave sharing off to keep workbook contents on this PC. Results can contain confidential financial data.");
                ActionButton(WsRow(setup), linked ? "Replace access and create ZIP" : "Approve and create plugin ZIP", !linked)
                    .Click += async (_, _) => await ChangeAsync(AssistantGrant(selection, headings.IsChecked == true, share.IsChecked == true));
            }
            WsLabel(body, "The ZIP contains local launch instructions. Keep it private. Installation and local chats depend on your ChatGPT plan and workspace. GitHub changes need a separate GitHub connection.");
            ApplyVisualTree(shell);
        }
        Render();
        dialog.ShowDialog();
    }
}
