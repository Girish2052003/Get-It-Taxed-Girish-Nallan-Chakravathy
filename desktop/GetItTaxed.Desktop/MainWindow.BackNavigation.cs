using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Keep only page IDs and viewport positions in this window. The existing
    // page controls retain their drafts. No input, files or commands are replayed.
    private sealed record PageVisit(string Page, double Left, double Top);
    private readonly List<PageVisit> backPages = [];
    private PageVisit? returningTo;

    private void InitializeBackNavigation()
    {
        GuidePanel.IsVisibleChanged += (_, _) => UpdateBackButton();
        PreviewKeyDown += (_, args) =>
        {
            var key = args.Key == Key.System ? args.SystemKey : args.Key;
            if (!IsBackShortcut(key, Keyboard.Modifiers)) return;
            if (args.IsRepeat || GoBack()) args.Handled = true;
        };
        PreviewMouseDown += (_, args) =>
        {
            if (args.ChangedButton == MouseButton.XButton1 && GoBack()) args.Handled = true;
        };
    }

    private static bool IsBackShortcut(Key key, ModifierKeys modifiers) =>
        (key == Key.Left && modifiers == ModifierKeys.Alt) ||
        (key == Key.BrowserBack && modifiers == ModifierKeys.None);

    private PageVisit? TrackPageChange(string destination)
    {
        if (returningTo is { } visit && visit.Page == destination)
        {
            backPages.RemoveAt(backPages.Count - 1);
            returningTo = null;
            return visit;
        }
        if (backPages.Count == 128) backPages.RemoveAt(0);
        backPages.Add(new(currentPage, ContentScroller.HorizontalOffset, ContentScroller.VerticalOffset));
        return null;
    }

    private void UpdateBackButton()
    {
        string label = VisualCulture.TwoLetterISOLanguageName switch
        {
            "fi" => "Takaisin", "fr" => "Retour", "de" => "Zurück", "es" => "Atrás",
            "ar" => "رجوع", "hi" => "पीछे", "ja" => "戻る", _ => "Back"
        };
        var destination = guideOpen ? PageCaption(currentPage) :
            backPages.Count > 0 ? PageCaption(backPages[^1].Page) : "";
        var hint = destination.Length == 0 ? label : $"{label} · {destination}";
        PageBack.Content = $"←  {label}";
        PageBack.IsEnabled = guideOpen || backPages.Count > 0;
        PageBack.ToolTip = $"{hint} (Alt+Left)";
        AdaptiveName(PageBack, hint);
    }

    private void PageBack_Click(object sender, RoutedEventArgs args) => GoBack();

    private bool GoBack()
    {
        if (closing || applyingMandatoryUpdate || !VisualShell.IsEnabled ||
            UpdateCurtain.Visibility == Visibility.Visible || OwnedWindows.Cast<Window>().Any(w => w.IsVisible))
            return false;
        // Return from the visible overlay first, preserving the underlying trail.
        if (compactSidebar && !sidebarHidden) return LeaveMenu();
        if (guideOpen)
        {
            GuideToggle.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            GuideToggle.Focus();
            return true;
        }
        if (backPages.Count == 0 || returningTo is not null) return false;
        var previous = backPages[^1];
        if (!menuItems.TryGetValue(previous.Page, out var item) || !item.IsEnabled) return false;
        // Let the same Checked handler as the menu consume the entry only if
        // navigation succeeds. It also updates the guide, history and assistant.
        returningTo = previous;
        try { item.IsChecked = true; }
        finally { returningTo = null; }
        if (currentPage != previous.Page) return false;
        if (!PageBack.IsEnabled) VisualToggle.Focus();
        return true;
    }
}
