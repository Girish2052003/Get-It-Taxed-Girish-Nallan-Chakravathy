using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Threading;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // This preference belongs to the Windows account, like the window placement.
    // It never changes Windows input settings, audit timers or model deadlines.
    private enum InteractionPace { Slow, Medium, Fast }
    private InteractionPace interactionPace = InteractionPace.Medium;
    private readonly ComboBox pacePicker = new();
    private readonly TextBlock paceNote = new() { TextWrapping = TextWrapping.Wrap };
    private readonly DispatcherTimer settingsSearchTimer = new();
    private string? paceFile;

    private void InitializeInteractionPace(Panel row)
    {
        if (!installationProbe)
        {
            paceFile = Path.Combine(EngineClient.DataDirectory, "interaction-pace-v1.txt");
            interactionPace = ReadInteractionPace(paceFile);
        }
        pacePicker.ItemsSource = Enum.GetNames<InteractionPace>();
        pacePicker.SelectedItem = interactionPace.ToString();
        WsField(row, "Interaction pace", pacePicker, 155);
        pacePicker.SelectionChanged += (_, _) =>
        {
            if (pacePicker.SelectedIndex < 0) return;
            interactionPace = (InteractionPace)pacePicker.SelectedIndex;
            foreach (var slider in wsLookSliders.Values) SetSliderPace(slider);
            UpdatePaceNote();
            if (paceFile is null) return;
            try { SaveInteractionPace(paceFile, interactionPace); }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
            {
                paceNote.Text += " Windows could not save this choice. It applies until you close the app.";
            }
            if (!installationProbe && ready && !closing && !connecting)
                _ = ExecuteUiAsync(RegisterAssistantDesktopAsync);
        };
        UpdatePaceNote();
        ContentScroller.PreviewMouseWheel += PaceWheel;
        VisualMenu.PreviewMouseWheel += PaceWheel;
        settingsSearchTimer.Tick += (_, _) => { settingsSearchTimer.Stop(); FilterWorkspaceSettings(); };
        wsSearch.TextChanged += (_, _) =>
        {
            settingsSearchTimer.Stop();
            if (wsLoading || string.IsNullOrWhiteSpace(wsSearch.Text)) FilterWorkspaceSettings();
            else settingsSearchTimer.Start();
        };
        Closed += (_, _) => settingsSearchTimer.Stop();
    }

    private void UpdatePaceNote()
    {
        int delay = interactionPace switch { InteractionPace.Slow => 400, InteractionPace.Fast => 100, _ => 240 };
        settingsSearchTimer.Interval = TimeSpan.FromMilliseconds(delay);
        paceNote.Text = $"Pace controls page scrolling, slider repeats and the pause before filtering settings ({delay} ms). Applies across profiles on this PC.";
    }

    private void SetSliderPace(Slider slider)
    {
        (slider.Delay, slider.Interval) = interactionPace switch
        {
            InteractionPace.Slow => (650, 200),
            InteractionPace.Fast => (350, 60),
            _ => (500, 120)
        };
    }

    private static double WheelDistance(InteractionPace pace, int delta, int lines)
    {
        // WPF's standard physical scroll is 16 device-independent units per line.
        // Keep fractional wheel input proportional, including precision touchpads.
        double perLine = pace switch { InteractionPace.Slow => 6, InteractionPace.Fast => 16, _ => 10 };
        return -delta / 120d * lines * perLine;
    }

    private void PaceWheel(object sender, MouseWheelEventArgs args)
    {
        if (sender is not ScrollViewer page || args.Handled || args.Delta == 0 ||
            Keyboard.Modifiers != ModifierKeys.None || args.OriginalSource is not DependencyObject source) return;
        // Leave nested grids, lists, open dropdowns and multiline text scrolling
        // alone. A closed selector must never change a value while paging past it.
        for (DependencyObject? node = source; node != null && node != page; node =
            node is Visual ? VisualTreeHelper.GetParent(node) : LogicalTreeHelper.GetParent(node))
        {
            if (node is ComboBox { IsDropDownOpen: true } or ScrollViewer { ScrollableHeight: > 0 }) return;
        }
        int lines = SystemParameters.WheelScrollLines;
        args.Handled = true;
        if (lines == 0 || page.ScrollableHeight <= 0) return;
        if (lines < 0)
        {
            if (args.Delta > 0) page.PageUp(); else page.PageDown();
            return;
        }
        page.ScrollToVerticalOffset(page.VerticalOffset + WheelDistance(interactionPace, args.Delta, lines));
    }

    private static InteractionPace ReadInteractionPace(string path)
    {
        try
        {
            if (new FileInfo(path) is { Exists: true, Length: <= 16, LinkTarget: null })
                return File.ReadAllText(path) switch
                {
                    "Slow" => InteractionPace.Slow, "Fast" => InteractionPace.Fast, _ => InteractionPace.Medium
                };
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException) { }
        return InteractionPace.Medium;
    }

    private static void SaveInteractionPace(string path, InteractionPace choice)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        string temporary = path + "." + Guid.NewGuid().ToString("N");
        try
        {
            File.WriteAllText(temporary, choice.ToString());
            File.Move(temporary, path, true);
        }
        finally { File.Delete(temporary); }
    }
}
