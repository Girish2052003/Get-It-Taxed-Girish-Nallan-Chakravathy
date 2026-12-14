using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows;
using System.Windows.Controls;
#else
using Avalonia.Controls;
using Avalonia.Interactivity;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private const string CostKey = "max_run_cost_usd", PriceKey = "max_usd_per_million_tokens";
    private readonly StackPanel runCostPanel = new();
    private readonly TextBox runCostLimit = new(), runTokenPrice = new();
    private readonly CheckBox removeCostLimit = new() { Content = "Remove the saved cost limit when I next save settings" };
    private readonly Button restoreCostDraft = new() { Content = "Restore saved cost values" };

    private void BuildRunCostControls(Panel parent)
    {
        parent.Children.Add(runCostPanel);
        WsLabel(runCostPanel, "Optional token cost limit for new audits", 17);
        WsLabel(runCostPanel, "Enter both values using 0–9 and a decimal point. Leave both blank to start without a limit. A limit of 0 blocks model requests.");
        var row = WsRow(runCostPanel);
        WsField(row, "Maximum per audit (USD)", runCostLimit, 230);
        WsField(row, "Maximum USD per million tokens", runTokenPrice, 275);
        WsLabel(runCostPanel, "Use a rate at least as high as every input and output price across all models and tiers used by the audit, including replacements. Verify prices before starting. This estimate covers token charges only. Do not rely on it for services with flat fees or add-ons.");
        WsLabel(runCostPanel, "Resuming an audit retains its original limits. Restoring shared runtime limits leaves these two settings unchanged.");
        runCostPanel.Children.Add(removeCostLimit);
        WsRow(runCostPanel).Children.Add(restoreCostDraft);
        restoreCostDraft.Click += (_, _) => LoadRunCost(settings);
#if WINDOWS
        removeCostLimit.Checked += (_, _) => RefreshRunCostInputs();
        removeCostLimit.Unchecked += (_, _) => RefreshRunCostInputs();
#else
        removeCostLimit.IsCheckedChanged += (_, _) => RefreshRunCostInputs();
#endif
        LoadRunCost(settings);
    }

    private void RefreshRunCostInputs() =>
        runCostLimit.IsEnabled = runTokenPrice.IsEnabled = removeCostLimit.IsChecked != true;

    private void LoadRunCost(JsonObject saved)
    {
        removeCostLimit.IsChecked = false;
        runCostLimit.Text = saved.Text(CostKey);
        runTokenPrice.Text = saved.Text(PriceKey);
        WsVisible(removeCostLimit, !string.IsNullOrEmpty(runCostLimit.Text) || !string.IsNullOrEmpty(runTokenPrice.Text));
        RefreshRunCostInputs();
    }

    private static bool ValidCostDecimal(string value)
    {
        if (value.Length is < 1 or > 64 || value[0] == '.' || value[^1] == '.') return false;
        int points = 0;
        foreach (char ch in value)
            if (!char.IsAsciiDigit(ch) && (ch != '.' || ++points > 1)) return false;
        return true;
    }

    private bool RunCostMatches(JsonObject source) =>
        removeCostLimit.IsChecked != true && (runCostLimit.Text ?? "") == source.Text(CostKey)
        && (runTokenPrice.Text ?? "") == source.Text(PriceKey);

    private void StoreRunCost(JsonObject next)
    {
        if (RunCostMatches(settings))
        {
            // Omit unchanged values. A stale desktop saving unrelated preferences
            // must not remove or weaken a more recent limit in the shared store.
            next.Remove(CostKey);
            next.Remove(PriceKey);
            return;
        }
        bool configured = settings.Text(CostKey).Length > 0 || settings.Text(PriceKey).Length > 0;
        string cost = runCostLimit.Text ?? "", price = runTokenPrice.Text ?? "";
        if (removeCostLimit.IsChecked == true && configured)
            cost = price = "";
        else if (cost.Length == 0 && price.Length == 0)
        {
            if (configured)
                throw new UserInputException("Confirm removal of the saved cost limit in Runtime or restore the saved values.");
        }
        else if (!ValidCostDecimal(cost) || !ValidCostDecimal(price) || !price.Any(ch => ch is >= '1' and <= '9'))
            throw new UserInputException("Enter both cost values as up to 64 characters using 0–9 and an optional decimal point. The price per million must be positive.");
        // Preserve the entered digits and scale throughout the settings transaction.
        next[CostKey] = cost;
        next[PriceKey] = price;
    }

    // Only the isolated, synthetic workspace probe may exercise real settings saves here.
    private async Task<JsonObject> ExerciseRunCostAsync(JsonObject original, Func<Task<JsonObject>> snapshot)
    {
        if (!IntelligenceProbe || original.Text("network_mode") != "offline" || original.Flag("allow_remote_ai")
            || original.Text(CostKey).Length != 0 || original.Text(PriceKey).Length != 0)
            throw new InvalidOperationException("Run cost verification needs the empty synthetic offline configuration.");
        LoadSettings(original);
        void Refuse(string cost, string price)
        {
            runCostLimit.Text = cost; runTokenPrice.Text = price;
            try { StoreRunCost(new()); }
            catch (UserInputException) { return; }
            throw new InvalidOperationException("Invalid or unconfirmed cost fields reached the settings request.");
        }
        Refuse("", "2"); Refuse("1", ""); Refuse("1,2", "3"); Refuse("1", "0.00");
        Refuse("1", "2e1"); Refuse("１", "2"); Refuse("1", new string('1', 65));
        runCostLimit.Text = "0"; runTokenPrice.Text = "0.00000000000000000000000000000001";
        var exact = new JsonObject();
        StoreRunCost(exact);
        LearningRequire(exact.Text(CostKey) == "0" && exact.Text(PriceKey) == runTokenPrice.Text,
            "The cost control rounded or discarded a decimal string.");
        runCostLimit.Text = "2.75"; runTokenPrice.Text = "21.125";
        await SaveSettingsAsync();
        var stored = await snapshot();
        LearningRequire(stored.Text(CostKey) == "2.75" && stored.Text(PriceKey) == "21.125",
            "The engine did not retain the paired cost guard.");
        LoadSettings(stored);
        var unchanged = stored.DeepClone().AsObject();
        StoreRunCost(unchanged);
        LearningRequire(!unchanged.ContainsKey(CostKey) && !unchanged.ContainsKey(PriceKey),
            "An unrelated save would overwrite a newer limit.");
        Refuse("", "");
        restoreCostDraft.RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
        LearningRequire(runCostLimit.Text == "2.75" && runTokenPrice.Text == "21.125",
            "Restoring the saved cost pair from the draft failed.");
        removeCostLimit.IsChecked = true;
        LearningRequire(!runCostLimit.IsEnabled && !runTokenPrice.IsEnabled, "Removal left misleading cost editors enabled.");
        await SaveSettingsAsync();
        var cleared = await snapshot();
        LoadSettings(cleared);
        LearningRequire(cleared.Text(CostKey, "?") == "" && cleared.Text(PriceKey, "?") == "" &&
            string.IsNullOrEmpty(runCostLimit.Text) && string.IsNullOrEmpty(runTokenPrice.Text) &&
            removeCostLimit.IsChecked == false, "Explicit cost removal did not survive reloading.");
        return new JsonObject { ["paired_save_reload"] = true, ["invalid_pair_blocked"] = true,
            ["exact_decimal"] = true, ["explicit_removal"] = true, ["draft_restored"] = true };
    }
}
