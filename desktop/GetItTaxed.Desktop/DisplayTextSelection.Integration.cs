using System.Text.Json.Nodes;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Documents;
using System.Windows.Media;

namespace GetItTaxed.Desktop;

internal sealed partial class DisplayTextSelection
{
    // Run only under --integration-test. Use a real WPF layout and the same
    // point-to-text path as a drag. Avoid touching the user's clipboard.
    internal static JsonObject Exercise(Window owner)
    {
        const string phrase = "Audit status · Ready";
        var source = new TextBox { Text = phrase };
        var label = new TextBlock { FontSize = 17, TextWrapping = TextWrapping.Wrap };
        label.SetBinding(TextBlock.TextProperty, new Binding(nameof(TextBox.Text)) { Source = source, Mode = BindingMode.OneWay });
        var caption = new TextBlock { Text = "Action" };
        var password = new PasswordBox();
        var panel = new StackPanel { Margin = new Thickness(12) };
        panel.Children.Add(label);
        panel.Children.Add(source);
        panel.Children.Add(password);
        panel.Children.Add(new Button { Content = caption });
        var dialog = new Window
        {
            Owner = owner, Title = "Display text check", ShowInTaskbar = false, ShowActivated = false,
            Width = 400, Height = 240, WindowStartupLocation = WindowStartupLocation.CenterOwner,
            Content = panel
        };
        try
        {
            dialog.Show();
            dialog.UpdateLayout();
            if (Target(label) != label || Target(source) != null || Target(password) != null || Target(caption) != null)
                throw new InvalidOperationException("The display selection changed native controls.");

            var left = new Point(0, label.ActualHeight / 2);
            var right = new Point(label.ActualWidth - 1, left.Y);
            DisplayTextSelection Drag(Point from, Point to)
            {
                var selection = Begin(dialog, label, from) ?? throw new InvalidOperationException("No display selection layer.");
                selection.Extend(to);
                selection.Finish();
                dialog.UpdateLayout();
                if (selection.Selected != phrase || !selection.highlighted || VisualTreeHelper.GetParent(selection) == null)
                    throw new InvalidOperationException("The WPF drag did not select the displayed message.");
                return selection;
            }
            Drag(left, right).Clear();
            var reverse = Drag(right, left);
            source.Text = "New audit status";
            label.GetBindingExpression(TextBlock.TextProperty)?.UpdateTarget();
            dialog.UpdateLayout();
            if (!BindingOperations.IsDataBound(label, TextBlock.TextProperty) || label.Text != source.Text)
                throw new InvalidOperationException("Selection changed a status binding.");
            if (reverse.Selected.Length != 0 || Selections.TryGetValue(dialog, out _))
                throw new InvalidOperationException("A refreshed result retained a stale selection.");
            return new JsonObject
            {
                ["drag_range"] = true, ["reverse_drag"] = true, ["binding_preserved"] = true,
                ["stale_cleared"] = true, ["native_controls_unchanged"] = true
            };
        }
        finally
        {
            if (Selections.TryGetValue(dialog, out var selection)) selection.Clear();
            dialog.Close();
        }
    }
}
