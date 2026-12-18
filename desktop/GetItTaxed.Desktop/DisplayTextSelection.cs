using System.Runtime.CompilerServices;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;

namespace GetItTaxed.Desktop;

/// <summary>
/// Keep the original display controls, inline formatting and bindings. Resolve
/// the range with WPF's own layout and draw a highlight above the text. Never
/// write to Inlines or the bound Text property to apply a selection.
/// </summary>
internal sealed partial class DisplayTextSelection : Adorner
{
    private static readonly ConditionalWeakTable<Window, DisplayTextSelection> Selections = new();
    private readonly Window window;
    private readonly TextBlock block;
    private readonly Point origin;
    private readonly string snapshot;
    private readonly AdornerLayer layer;
    private TextPointer anchor, caret;
    private bool tracking = true;
    private bool highlighted;

    internal static void Install()
    {
        // Class handlers include owned dialogs and dynamically created results.
        EventManager.RegisterClassHandler(typeof(Window), Mouse.PreviewMouseDownEvent, new MouseButtonEventHandler(Down));
        EventManager.RegisterClassHandler(typeof(Window), Mouse.PreviewMouseMoveEvent, new MouseEventHandler(Move));
        EventManager.RegisterClassHandler(typeof(Window), Mouse.PreviewMouseUpEvent, new MouseButtonEventHandler(Up));
        EventManager.RegisterClassHandler(typeof(Window), Keyboard.PreviewKeyDownEvent, new KeyEventHandler(KeyPressed));
        EventManager.RegisterClassHandler(typeof(Window), Keyboard.GotKeyboardFocusEvent, new KeyboardFocusChangedEventHandler(Focused), true);
        EventManager.RegisterClassHandler(typeof(Window), ContextMenuService.ContextMenuOpeningEvent, new ContextMenuEventHandler(Menu));
        EventManager.RegisterClassHandler(typeof(TextBlock), Mouse.QueryCursorEvent, new QueryCursorEventHandler(CursorOverText));
    }

    private DisplayTextSelection(Window window, TextBlock block, Point origin, TextPointer start, AdornerLayer layer)
        : base(block)
    {
        this.window = window;
        this.block = block;
        this.origin = origin;
        this.layer = layer;
        snapshot = block.Text;
        anchor = caret = start;
        IsHitTestVisible = false;
        IsClipEnabled = true;
        Focusable = true;
        block.Unloaded += UnloadedBlock;
        block.IsVisibleChanged += AvailabilityChanged;
        block.IsEnabledChanged += AvailabilityChanged;
        window.Deactivated += Deactivated;
        Selections.Add(window, this);
    }

    private static TextBlock? Target(object source)
    {
        TextBlock? text = null;
        for (var node = source as DependencyObject; node != null; node = node switch
        {
            FrameworkContentElement content => content.Parent ?? ContentOperations.GetParent(content),
            Visual visual => VisualTreeHelper.GetParent(visual),
            _ => null
        })
        {
            // Let editors, password fields, links and action controls handle their own input.
            // PrivateKeyView draws a secure display directly and has no TextBlock.
            if (node is TextBoxBase or PasswordBox or ButtonBase or Hyperlink or ComboBox or
                MenuItem or Thumb or System.Windows.Controls.ToolTip or System.Windows.Controls.ContextMenu) return null;
            if (node is TextBlock candidate) text = candidate;
        }
        return text is { IsVisible: true, IsEnabled: true, IsHitTestVisible: true }
            && !string.IsNullOrWhiteSpace(text.Text) ? text : null;
    }

    private static void CursorOverText(object sender, QueryCursorEventArgs e)
    {
        if (Target(e.OriginalSource) != sender) return;
        e.Cursor = Cursors.IBeam;
        e.Handled = true;
    }

    private static void Down(object sender, MouseButtonEventArgs e)
    {
        if (e.ChangedButton != MouseButton.Left) return;
        var owner = (Window)sender;
        if (Selections.TryGetValue(owner, out var previous)) previous.Clear();
        if (Target(e.OriginalSource) is not { } target) return;
        var selection = Begin(owner, target, e.GetPosition(target));
        // A single click still selects the native grid row or list item.
        if (selection != null && e.ClickCount == 2)
        {
            selection.SelectAll();
            e.Handled = true;
        }
    }

    private static DisplayTextSelection? Begin(Window owner, TextBlock target, Point origin)
    {
        var layer = AdornerLayer.GetAdornerLayer(target);
        if (layer == null || Hit(target, origin) is not { } start || !target.IsVisible) return null;
        return new DisplayTextSelection(owner, target, origin, start, layer);
    }

    private static TextPointer? Hit(TextBlock target, Point position)
    {
        if (!target.IsArrangeValid || !target.IsMeasureValid) return null;
        try { return target.GetPositionFromPoint(position, snapToText: true); }
        catch (InvalidOperationException) { return null; } // A result refreshed between input and layout.
    }

    private bool IsDrag(Point point) =>
        Math.Abs(point.X - origin.X) >= SystemParameters.MinimumHorizontalDragDistance ||
        Math.Abs(point.Y - origin.Y) >= SystemParameters.MinimumVerticalDragDistance;

    private static void Move(object sender, MouseEventArgs e)
    {
        if (!Selections.TryGetValue((Window)sender, out var selection) || !selection.tracking) return;
        if (e.LeftButton != MouseButtonState.Pressed) { selection.Finish(); return; }
        var point = e.GetPosition(selection.block);
        if (!selection.highlighted)
        {
            if (!selection.IsDrag(point)) return;
            if (!selection.block.CaptureMouse()) { selection.Clear(); return; }
        }
        selection.Extend(point);
        e.Handled = true;
    }

    private static void Up(object sender, MouseButtonEventArgs e)
    {
        if (e.ChangedButton != MouseButton.Left || !Selections.TryGetValue((Window)sender, out var selection)
            || !selection.tracking) return;
        var point = e.GetPosition(selection.block);
        if (selection.highlighted || selection.IsDrag(point))
        {
            // Very short drags can arrive as down/up with no intervening move.
            selection.Extend(point);
            e.Handled = true;
        }
        selection.Finish();
    }

    private void Extend(Point point)
    {
        if (!Unchanged) { Clear(); return; }
        if (Hit(block, point) is not { } position) return;
        caret = position;
        Highlight();
        var end = caret.GetCharacterRect(caret.LogicalDirection);
        if (!end.IsEmpty) block.BringIntoView(end);
    }

    private void Highlight()
    {
        if (!highlighted)
        {
            highlighted = true;
            layer.Add(this);
            block.LayoutUpdated += LayoutChecked;
            Focus();
        }
        InvalidateVisual();
    }

    private void SelectAll()
    {
        anchor = block.ContentStart;
        caret = block.ContentEnd;
        Highlight();
        Finish();
    }

    private void Finish()
    {
        tracking = false;
        if (block.IsMouseCaptured) block.ReleaseMouseCapture();
        if (!highlighted || anchor.CompareTo(caret) == 0) Clear();
    }

    private bool Unchanged => block.IsVisible && block.IsEnabled && snapshot == block.Text;
    private string Selected => Unchanged ? new TextRange(anchor, caret).Text : "";

    private static void KeyPressed(object sender, KeyEventArgs e)
    {
        if (!Selections.TryGetValue((Window)sender, out var selection) || !selection.highlighted) return;
        if (!selection.Unchanged) { selection.Clear(); return; }
        if (e.Key == Key.Escape) selection.Clear();
        else if (Keyboard.Modifiers == ModifierKeys.Control && e.Key is Key.C or Key.Insert)
            selection.Copy();
        else if (Keyboard.Modifiers == ModifierKeys.Control && e.Key == Key.A)
            selection.SelectAll();
        else if (Keyboard.Modifiers == ModifierKeys.Shift && e.Key is Key.Left or Key.Right)
        {
            var direction = e.Key == Key.Left ? LogicalDirection.Backward : LogicalDirection.Forward;
            selection.caret = selection.caret.GetNextInsertionPosition(direction) ?? selection.caret;
            selection.InvalidateVisual();
        }
        else return;
        e.Handled = true;
    }

    private static void Menu(object sender, ContextMenuEventArgs e)
    {
        var owner = (Window)sender;
        if (Target(e.OriginalSource) is not { } target || target.ContextMenu != null) return;
        var menu = new ContextMenu { PlacementTarget = target, Placement = PlacementMode.MousePoint };
        if (Selections.TryGetValue(owner, out var selection) && selection.block == target && selection.Selected.Length > 0)
        {
            var copy = new MenuItem { Header = "_Copy selection", InputGestureText = "Ctrl+C" };
            copy.Click += (_, _) => selection.Copy();
            menu.Items.Add(copy);
        }
        var all = new MenuItem { Header = "Copy _all text" };
        all.Click += (_, _) => { if (Target(target) != null) Write(owner, target.Text); };
        menu.Items.Add(all);
        menu.IsOpen = true;
        e.Handled = true;
    }

    private void Copy() => Write(window, Selected);
    private static void Write(Window owner, string value)
    {
        if (value.Length == 0) return;
        try { Clipboard.SetText(value); }
        catch (ExternalException)
        {
            MessageBox.Show(owner, "The clipboard is busy. Please try copying again.", "Get It Taxed",
                MessageBoxButton.OK, MessageBoxImage.Information);
        }
    }

    private static void Focused(object sender, KeyboardFocusChangedEventArgs e)
    {
        if (Selections.TryGetValue((Window)sender, out var selection) && selection.highlighted &&
            e.NewFocus != selection && e.NewFocus is not (MenuItem or System.Windows.Controls.ContextMenu)) selection.Clear();
    }

    private void LayoutChecked(object? sender, EventArgs e)
    {
        if (!Unchanged) Clear();
    }

    private void UnloadedBlock(object sender, RoutedEventArgs e) => Clear();
    private void AvailabilityChanged(object sender, DependencyPropertyChangedEventArgs e) => Clear();
    private void Deactivated(object? sender, EventArgs e) => Clear();

    private void Clear()
    {
        if (!Selections.TryGetValue(window, out var current) || current != this) return;
        Selections.Remove(window);
        block.Unloaded -= UnloadedBlock;
        block.IsVisibleChanged -= AvailabilityChanged;
        block.IsEnabledChanged -= AvailabilityChanged;
        block.LayoutUpdated -= LayoutChecked;
        window.Deactivated -= Deactivated;
        tracking = false;
        if (block.IsMouseCaptured) block.ReleaseMouseCapture();
        if (highlighted) layer.Remove(this);
    }

    protected override void OnRender(DrawingContext dc)
    {
        if (!Unchanged || !anchor.HasValidLayout || !caret.HasValidLayout || anchor.CompareTo(caret) == 0) return;
        var range = new TextRange(anchor, caret);
        var position = range.Start;
        // Use the layout's actual wrapped lines and device-independent coordinates.
        dc.PushClip(new RectangleGeometry(new Rect(block.RenderSize)));
        dc.PushOpacity(0.38);
        while (position.CompareTo(range.End) < 0)
        {
            var next = position.GetLineStartPosition(1);
            var end = next == null || next.CompareTo(range.End) >= 0 ? range.End : next;
            if (end.CompareTo(position) <= 0) break;
            var a = position.GetCharacterRect(LogicalDirection.Forward);
            var b = end.GetCharacterRect(LogicalDirection.Backward);
            if (!a.IsEmpty && !b.IsEmpty)
                dc.DrawRectangle(SystemColors.HighlightBrush, null, new Rect(a.TopLeft, b.BottomRight));
            position = end;
        }
        dc.Pop();
        dc.Pop();
    }
}
