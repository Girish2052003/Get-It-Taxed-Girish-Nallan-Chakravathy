using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed partial class ConnectionsView
    {
        private static readonly string[] DurationUnits = ["minutes", "hours", "days", "years"];

        // Durations stay in the user's units as decimal digits. No conversion to
        // Int32, TimeSpan or a calendar date, even for millions of years.
        internal sealed class DurationChoice
        {
            internal readonly CheckBox Enabled;
            internal readonly TextBox Value = new() { MinWidth = 100, MaxWidth = 210, Text = "1",
                FlowDirection = FlowDirection.LeftToRight, HorizontalScrollBarVisibility = ScrollBarVisibility.Auto };
            internal readonly ComboBox Unit = new() { ItemsSource = DurationUnits, MinWidth = 120 };
            private readonly bool unlimited;
            private readonly string defaultUnit;

            internal DurationChoice(Panel parent, string label, string name, bool unlimited, string defaultUnit)
            {
                this.unlimited = unlimited;
                this.defaultUnit = defaultUnit;
                Enabled = new CheckBox { Content = label, IsChecked = unlimited };
                parent.Children.Add(Enabled);
                var fields = WsRow(parent);
                WsLabel(fields, name).VerticalAlignment = VerticalAlignment.Center;
                AutomationProperties.SetName(Value, name + " amount");
                AutomationProperties.SetName(Unit, name + " unit");
                Value.Margin = new Thickness(0, 0, 8, 0);
                Unit.SelectedItem = defaultUnit;
                fields.Children.Add(Value);
                fields.Children.Add(Unit);
                Enabled.Checked += (_, _) => WsVisible(fields, !unlimited);
                Enabled.Unchecked += (_, _) => WsVisible(fields, unlimited);
                WsVisible(fields, false);
            }

            internal JsonObject Read()
            {
                bool limited = (Enabled.IsChecked == true) != unlimited;
                string digits = limited ? Value.Text.Trim().TrimStart('0') : "0";
                if (digits.Length == 0 || digits.Any(c => !char.IsAsciiDigit(c)))
                {
                    ShowStep(Value);
                    throw new UserInputException("Enter a positive whole number or turn the time limit off.");
                }
                return new JsonObject { ["value"] = digits, ["unit"] = Unit.SelectedItem as string ?? defaultUnit };
            }

            internal void Load(JsonNode? duration)
            {
                string digits = duration.Text("value", "0");
                Enabled.IsChecked = (digits == "0") == unlimited;
                if (digits != "0") Value.Text = digits;
                Unit.SelectedItem = duration.Text("unit", defaultUnit);
            }
        }

        internal DurationChoice Lifetime = null!, Idle = null!;
        internal CheckBox AutoReconnect = null!, KeepRunning = null!, Startup = null!;
        internal Button SaveLimits = null!;
        internal Expander Preferences = null!;
        private TextBlock preferenceFeedback = null!, connectionLength = null!, backgroundFeedback = null!;
        private StackPanel chatOptions = null!;
        private bool preferenceDraft, loadingPreferences;

        private void BuildPreferences(Panel parent)
        {
            var settings = OptionalSection(parent, "Connection preferences", out Preferences);
            Preferences.HorizontalContentAlignment = HorizontalAlignment.Stretch;
            chatOptions = WsCard(settings);
            WsLabel(chatOptions, "ChatGPT access on this PC", 16);
            connectionLength = WsLabel(chatOptions, "");
            Lifetime = new DurationChoice(chatOptions, "Never expire", "Limit access to", true, "years");
            Idle = new DurationChoice(chatOptions, "Set an idle timeout", "Stop after no tool calls for", false, "minutes");
            AutoReconnect = new CheckBox { Content = "Reconnect automatically", IsChecked = true };
            chatOptions.Children.Add(AutoReconnect);
            WsLabel(chatOptions, "Changes apply to this connection. A year is 365 days. You can pause or disconnect at any time.");
            var buttons = WsRow(chatOptions);
            SaveLimits = Action(buttons, "Save preferences", "assistant.chat.configure", primary: true);
            var undo = new Button { Content = "Discard edits", Margin = new Thickness(0, 4, 8, 4) };
            buttons.Children.Add(undo);
            preferenceFeedback = WsLabel(chatOptions, "");
            AutomationProperties.SetLiveSetting(preferenceFeedback, AutomationLiveSetting.Polite);
            undo.Click += (_, _) =>
            {
                preferenceDraft = false;
                preferenceFeedback.Text = "";
                Render();
            };
            void Dirty()
            {
                if (loadingPreferences) return;
                preferenceDraft = true;
                SaveLimits.IsEnabled = !changing;
                preferenceFeedback.Text = "Unsaved changes";
            }
            foreach (var toggle in new[] { AutoReconnect, Lifetime.Enabled, Idle.Enabled })
            {
                toggle.Checked += (_, _) => Dirty();
                toggle.Unchecked += (_, _) => Dirty();
            }
            foreach (var field in new[] { Lifetime, Idle })
            {
                field.Value.TextChanged += (_, _) => Dirty();
                field.Unit.SelectionChanged += (_, _) => Dirty();
            }

            var windows = WsCard(settings);
            WsLabel(windows, "Windows", 16);
            KeepRunning = new CheckBox { Content = "Keep running in the system tray", IsChecked = host.KeepRunningInTray };
            Startup = new CheckBox { Content = "Start with Windows", IsChecked = host.StartWithWindows };
            windows.Children.Add(KeepRunning);
            windows.Children.Add(Startup);
            WsLabel(windows, "Closing keeps the app running when tray mode is on. If Windows blocks the tray icon, look on the taskbar. This PC must stay awake and online for ChatGPT.");
            var exit = new Button { Content = "Exit app", Margin = new Thickness(0, 4, 8, 4) };
            exit.Click += (_, _) => host.ExitBackgroundApp();
            WsRow(windows).Children.Add(exit);
            backgroundFeedback = WsLabel(windows, "");
            AutomationProperties.SetLiveSetting(backgroundFeedback, AutomationLiveSetting.Polite);
            KeepRunning.Click += (_, _) => SaveBackground();
            Startup.Click += (_, _) => SaveBackground();
        }

        private void SaveBackground()
        {
            try
            {
                host.SetBackgroundOptions(KeepRunning.IsChecked == true, Startup.IsChecked == true);
                backgroundFeedback.Text = "Windows preferences saved.";
            }
            catch (Exception ex) when (IsUiException(ex)) { backgroundFeedback.Text = host.UserMessage(ex); }
            finally
            {
                KeepRunning.IsChecked = host.KeepRunningInTray;
                Startup.IsChecked = host.StartWithWindows;
                UseTray.IsChecked = host.KeepRunningInTray;
            }
        }

        private void RenderPreferences(bool available)
        {
            WsVisible((Border)chatOptions.Parent, ChatAllowed);
            chatOptions.IsEnabled = available && chatStatus is not null;
            SaveLimits.IsEnabled = preferenceDraft && chatOptions.IsEnabled;
            if (chatStatus is null) return;
            static string Limit(JsonNode? duration, string fallback) =>
                duration.Text("value", "0") == "0" ? fallback : duration.Text("value") + " " + duration.Text("unit");
            connectionLength.Text = "Saved duration · " + Limit(chatStatus["lifetime"], "Never expire") +
                "    Idle timeout · " + Limit(chatStatus["idle"], "Off");
            if (preferenceDraft) return;
            loadingPreferences = true;
            try
            {
                Lifetime.Load(chatStatus["lifetime"]);
                Idle.Load(chatStatus["idle"]);
                AutoReconnect.IsChecked = chatStatus.Flag("auto_reconnect");
            }
            finally { loadingPreferences = false; }
        }

        private async Task SavePreferencesAsync(int current)
        {
            JsonObject parameters;
            try
            {
                parameters = new JsonObject { ["confirmed"] = true, ["auto_reconnect"] = AutoReconnect.IsChecked == true,
                    ["lifetime"] = Lifetime.Read(), ["idle"] = Idle.Read() };
            }
            catch (UserInputException ex)
            {
                feedback.Text = preferenceFeedback.Text = ex.Message;
                return;
            }
            var result = await request("assistant.chat.configure", parameters);
            if (closed || current != revision) return;
            preferenceDraft = false;
            AcceptChatStatus(result);
            feedback.Text = preferenceFeedback.Text = result.Flag("expired")
                ? "Saved. The selected limit has elapsed. Connect again when you’re ready."
                : "ChatGPT preferences saved.";
        }
    }
}
