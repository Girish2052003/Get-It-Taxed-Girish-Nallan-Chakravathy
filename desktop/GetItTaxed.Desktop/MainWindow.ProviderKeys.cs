using System.Globalization;
using System.Security;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Threading;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private void UpdateProviderKeyState(ProfileDraft draft, bool web)
    {
        bool saved = draft.Original.Flag("has_api_key");
        bool available = saved && draft.Original.Text("credential_state") == "present";
        bool clearing = ClearProfileKey.IsChecked == true;
        using var entry = ProfileKey.SecurePassword;
        WsVisible(SavedKeyActions, saved);
        WsVisible(ProfileKey, !saved || draft.ReplacingKey);
        ShowProviderKey.IsEnabled = available && !draft.ReplacingKey && !clearing && !runningModelProbe;
        ReplaceProviderKey.IsEnabled = !clearing && !runningModelProbe;
        ReplaceProviderKey.Content = draft.ReplacingKey ? "Cancel replacement" : "Replace key";
        ClearProfileKey.IsEnabled = !draft.ReplacingKey && !runningModelProbe;
        KeyStatus.Text = clearing ? "Removal pending. The key stays on this PC until the change is saved." :
            entry.Length > 0 ? (saved ? "New key entered. The original stays in use until saved." : "Key entered. Finish choosing a model to save it.") :
            draft.ReplacingKey ? "Enter the new key and leave the field to save. Leave it empty to keep the original." :
            available ? "••••••••   Saved on this PC for this Windows account" :
            saved ? "A key is registered, but Windows could not confirm access." :
            web ? "No key saved. Paste a key if this service requires one." : "No key saved. Leave blank for a server without a key.";
    }

    private void ReplaceProviderKey_Click(object sender, RoutedEventArgs args)
    {
        if (currentProfile is not { } draft || !draft.Original.Flag("has_api_key")) return;
        if (!draft.ReplacingKey && MessageBox.Show(this, "Replace the saved key for this connection? The new key will save when you leave the field and the profile is complete.",
            "Replace saved key", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) != MessageBoxResult.Yes) return;
        draft.ReplacingKey = !draft.ReplacingKey;
        ProfileKey.Clear();
        RefreshGuidance();
        if (draft.ReplacingKey) ProfileKey.Focus();
    }

    private void ClearProfileKey_Click(object sender, RoutedEventArgs args)
    {
        if (currentProfile is not { } draft || !draft.Original.Flag("has_api_key")) return;
        if (ClearProfileKey.IsChecked == true)
        {
            // Keep the draft unchanged while the confirmation pumps UI events.
            ClearProfileKey.IsChecked = false;
            if (MessageBox.Show(this, "Delete the saved key from this PC? This keeps the connection. You may need a new key to use it.",
                "Remove saved key", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes) return;
            ClearProfileKey.IsChecked = true;
        }
        DiscoveryAccountChanged();
        ConnectionEdited();
    }

    private void ShowProviderKey_Click(object sender, RoutedEventArgs args)
    {
        if (installationProbe || currentProfile is not { } draft || draft.Original.Text("credential_state") != "present") return;
        if (MessageBox.Show(this, "Show the saved key on this screen for 15 seconds? Stop screen sharing and check who can see your screen first.",
            "Show private API key", MessageBoxButton.YesNo, MessageBoxImage.Warning, MessageBoxResult.No) != MessageBoxResult.Yes
            || currentProfile != draft || closing || !ready || !ShowProviderKey.IsEnabled) return;
        try
        {
            using var saved = WindowsProviderKey.Read(EngineClient.DataDirectory, draft.Id);
            ShowTemporaryKey(saved);
        }
        catch (InvalidOperationException)
        {
            ShowNotice("Windows could not read this saved key. Check your Windows account or replace the key.", error: true);
        }
    }

    // Draw only into the short-lived dialog. No selectable field, binding,
    // copy command, undo history, automation text, notice or provider draft.
    private sealed class PrivateKeyView(SecureString key) : FrameworkElement
    {
        private FormattedText? content;
        protected override Size MeasureOverride(Size availableSize)
        {
            content = new FormattedText(Reveal(key), CultureInfo.InvariantCulture, FlowDirection.LeftToRight,
                new Typeface("Consolas"), 18, SystemColors.WindowTextBrush, VisualTreeHelper.GetDpi(this).PixelsPerDip)
                { MaxTextWidth = Math.Max(1, Math.Min(500, availableSize.Width)) };
            return new Size(content.MaxTextWidth, content.Height);
        }
        protected override void OnRender(DrawingContext drawingContext)
        {
            if (content is not null) drawingContext.DrawText(content, new Point());
        }
        internal void Clear() => content = null;
    }

    private void ShowTemporaryKey(SecureString saved)
    {
        var key = new PrivateKeyView(saved);
        var body = new StackPanel { Margin = new Thickness(18) };
        body.Children.Add(new ScrollViewer { Content = key, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, MaxHeight = 220 });
        body.Children.Add(new Button { Content = "Hide key", IsCancel = true, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 12, 0, 0) });
        var dialog = new Window
        {
            Owner = this, ShowInTaskbar = false, WindowStartupLocation = WindowStartupLocation.CenterOwner,
            Width = Math.Min(560, SystemParameters.WorkArea.Width), SizeToContent = SizeToContent.Height,
            Title = "Private API key · hides in 15 seconds", Background = SystemColors.WindowBrush,
            ResizeMode = ResizeMode.NoResize, Content = body
        };
        var timer = new DispatcherTimer(DispatcherPriority.Send) { Interval = TimeSpan.FromSeconds(15) };
        timer.Tick += (_, _) => dialog.Close();
        dialog.Deactivated += (_, _) => { if (dialog.IsVisible) dialog.Close(); };
        timer.Start();
        try { dialog.ShowDialog(); }
        finally { timer.Stop(); key.Clear(); dialog.Content = null; }
    }
}
