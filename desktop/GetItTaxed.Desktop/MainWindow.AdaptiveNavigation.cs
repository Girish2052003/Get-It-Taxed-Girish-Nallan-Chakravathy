#if WINDOWS
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using MenuItemControl = System.Windows.Controls.RadioButton;
#else
using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.VisualTree;
using MenuItemControl = Avalonia.Controls.Button;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Use the existing page controls. Search never sees files, questions or credentials.
    private readonly Dictionary<string, MenuItemControl> menuItems = new();
    private readonly TextBox findPage = new() { MaxLength = 100, Margin = new Thickness(0, 3, 0, 6) };
    private readonly TextBlock menuHint = new() { TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 4, 0, 8) };
    private Viewbox? pageSearchIcon;
    private readonly Button closeMenu = new() { Content = "Close menu", Margin = new Thickness(0, 0, 0, 6) };

    private void InitializePageFinder()
    {
#if WINDOWS
        foreach (var item in LogicalDescendants(VisualSidebar).OfType<RadioButton>())
            if (item.Tag is string key && pages.ContainsKey(key))
            {
                menuItems.Add(key, item);
                // Clicking the current radio button does not raise Checked again.
                item.Click += (_, _) => { if (key == currentPage) FinishPageChoice(); };
            }
        var host = (StackPanel)menuItems["Workspace"].Parent;
        int position = 0;
        Panel.SetZIndex(VisualSidebar, 1);
#else
        foreach (var pair in navigation) menuItems.Add(pair.Key, pair.Value);
        var host = (StackPanel)VisualSidebar.Content!;
        int position = 1;
        VisualSidebar.ZIndex = 1;
#endif
        var search = new StackPanel();
        host.Children.Insert(position, search);
        search.Children.Add(closeMenu);
        closeMenu.Click += (_, _) => ToggleNavigation();
        var searchTitle = WsLabel(search, "Find a page  ·  Ctrl+K");
        searchTitle.Margin = new Thickness(6, 0, 2, 3);
        AdaptiveName(findPage, "Find a page by name or task. Press Enter to open the first match.");
        var field = new Grid();
        field.Children.Add(findPage);
        var searchIcon = pageSearchIcon = NavigationIcon("Search", 16);
        searchIcon.HorizontalAlignment = HorizontalAlignment.Right;
        searchIcon.Margin = new Thickness(0, 0, 12, 3);
        field.Children.Add(searchIcon);
        search.Children.Add(field);
        search.Children.Add(menuHint);
        findPage.TextChanged += (_, _) => FilterPages();
        findPage.KeyDown += async (_, args) =>
        {
            if (args.Key != Key.Enter) return;
            args.Handled = true;
            if (WsText(findPage).Length > 0 && MatchingPages().FirstOrDefault() is { } page)
                await GuardWorkspaceAsync(() => ChoosePageAsync(page));
        };
        WsVisible(searchIcon, string.IsNullOrEmpty(findPage.Text));
        findPage.TextChanged += (_, _) => WsVisible(searchIcon, string.IsNullOrEmpty(findPage.Text));
        FilterPages();
    }

    private IEnumerable<string> MatchingPages()
    {
        var words = WsText(findPage).Split(' ', StringSplitOptions.RemoveEmptyEntries);
        foreach (string key in menuItems.Keys)
        {
            string tasks = key switch
            {
                "Workspace" => "ask questions file data chart forecast analyze totals spreadsheet",
                "Audit" => "start template source output folder example demo run",
                "History" => "reports results export previous corrections evidence review resume",
                "Connections" => "connect ChatGPT Codex plugin assistant MCP access disconnect repair pause tray",
                "Providers" => "api key connection service endpoint test cloud",
                "Local models" => "offline ollama download import gguf",
                "Runtime" => "settings window screen display text size font theme color layout network internet limits computer",
                "Audit memory" => "past methods company import",
                "Learning" => "privacy activity preferences training suggestions forget",
                "Updates" => "version install download rollback restore",
                "Diagnostics" => "support troubleshooting error log",
                _ => ""
            };
            string description = $"{PageCaption(key)} {key} {tasks}";
            if (words.All(word => description.Contains(word, StringComparison.OrdinalIgnoreCase))) yield return key;
        }
    }

    private void FilterPages()
    {
        var matches = MatchingPages().ToHashSet();
        foreach (var (key, control) in menuItems) WsVisible(control, matches.Contains(key));
        menuHint.Text = matches.Count == 0 ? "No page found. Try a word like “reports” or “text”." : "";
        WsVisible(menuHint, matches.Count == 0);
    }

    private void FocusPageFinder()
    {
        if (sidebarHidden)
        {
            manualSidebar = false;
            UpdateResponsiveLayout();
            if (sidebarHidden) return;
        }
#if WINDOWS
        VisualMenu.ScrollToHome();
#else
        VisualMenu.Offset = default;
#endif
        findPage.Focus();
        findPage.SelectAll();
        findPage.BringIntoView();
    }

    private bool LeaveMenu()
    {
        if (!compactSidebar && !findPage.IsKeyboardFocusWithin) return false;
        if (sidebarHidden) return false;
        if (compactSidebar) ToggleNavigation();
        else { findPage.Text = ""; VisualToggle.Focus(); }
        return true;
    }

    private async Task ChoosePageAsync(string page)
    {
        if (GuidePage == page) { FinishPageChoice(); return; }
        await NavigateBehaviorPageAsync(page);
    }

    private void FinishPageChoice()
    {
        if (!string.IsNullOrEmpty(findPage.Text)) findPage.Text = "";
        if (!compactSidebar || sidebarHidden) return;
        manualSidebar = null;
        UpdateResponsiveLayout();
        VisualToggle.Focus();
    }

    private void ArrangePageMenu(bool menuOnly)
    {
        // On a small display show one surface at a time. The page stays mounted,
        // so opening the menu cannot reset a draft or an in-progress calculation.
        Grid.SetColumnSpan(VisualSidebar, menuOnly ? 3 : 1);
        WsVisible(closeMenu, menuOnly);
        WsVisible(VisualHeader, !menuOnly);
        WsVisible(ContentScroller, !menuOnly);
#if WINDOWS
        WsVisible(VisualAlerts, !menuOnly);
#else
        VisualAlerts.IsVisible = !menuOnly && !string.IsNullOrEmpty(notice.Text);
#endif
        if (sidebarHidden && !string.IsNullOrEmpty(findPage.Text)) findPage.Text = "";
    }
}
