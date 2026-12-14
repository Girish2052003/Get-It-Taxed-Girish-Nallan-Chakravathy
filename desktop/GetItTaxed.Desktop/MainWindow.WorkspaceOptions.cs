using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private readonly Dictionary<string, TextBox> wsOptions = new();
    private readonly CheckBox wsConsolidate = new() { Content = "Combine multiple companies for this calculation" };
    private readonly CheckBox wsTies = new() { Content = "Include ties at the cutoff", IsChecked = true };
    private readonly ComboBox wsRankOrder = new() { ItemsSource = new[] { "top", "bottom" }, SelectedIndex = 0 };
    private readonly ComboBox wsAccountingSign = new()
    {
        ItemsSource = new[] { "Require a sign convention", "Debit is positive", "Credit is positive" },
        SelectedIndex = 0
    };
    private readonly ComboBox wsDecimal = new() { ItemsSource = new[] { "Check source", ",", "." }, SelectedIndex = 0 };
    private readonly ComboBox wsDuplicates = new() { ItemsSource = new[] { "retain", "exact", "reject" }, SelectedIndex = 0 };
    private readonly ComboBox wsDateFormat = new() { ItemsSource = EventDateLabels, SelectedIndex = 0 };
    private readonly TextBox wsExchangeRates = new() { AcceptsReturn = true, MinHeight = 75, MaxHeight = 240 };
    private readonly TextBox wsCompany = new();
    private readonly ComboBox wsLayer = new();
    private string wsProfileScope = "mode", wsSelectedCompany = "";
    private readonly TextBlock wsScopeNote = new();
    private void BuildProfileScope(Panel panel)
    {
        var row = WsRow(panel);
        wsLayer.ItemsSource = new[] { "mode", "company", "global", "workspace" };
        wsLayer.SelectedIndex = 0;
        WsField(row, "Save changes to", wsLayer, 155);
        WsField(row, "Company profile name", wsCompany, 220);
        WsField(row, "Workspace profile name", wsScopeName, 225);
        WsButton(row, "Load scope", async () =>
        {
            if (wsDirty && !await WsConfirm("Discard unsaved edits and load this scope?")) return;
            var target = wsLayer.SelectedItem?.ToString() ?? "mode";
            var company = target is "company" or "workspace" ? WsText(wsCompany) : "";
            var space = target == "workspace" ? WsText(wsScopeName) : "";
            if (target == "workspace" && space.Length == 0) throw new UserInputException("Enter a workspace profile name.");
            if (target == "company" && company.Length == 0) throw new UserInputException("Enter a company profile name.");
            var request = new JsonObject { ["mode"] = WorkspaceMode, ["scope"] = target };
            if (company.Length > 0) request["company"] = company;
            if (space.Length > 0) request["workspace_id"] = space;
            SetWorkspaceBusy(true);
            try
            {
                var response = await RequestAsync("workspace.settings", request);
                wsProfileScope = target; wsSelectedCompany = company; wsSelectedWorkspace = space;
                AdoptWorkspaceProfile(wsModeIndex, response);
            }
            finally { SetWorkspaceBusy(false); }
        });
        panel.Children.Add(wsScopeNote);
        WsLabel(panel, "Load the profile before you edit it. To limit results to one company, open Data options, then Company and dates.");
    }
    private JsonObject ScopedProfile(JsonObject request)
    {
        request["scope"] = wsProfileScope;
        if (wsSelectedCompany.Length > 0) request["company"] = wsSelectedCompany;
        if (wsSelectedWorkspace.Length > 0) request["workspace_id"] = wsSelectedWorkspace;
        return request;
    }
    private void WsOptions(Panel parent, params (string Key, string Label)[] fields)
    {
        var row = WsRow(parent);
        foreach (var (key, label) in fields)
        {
            var box = new TextBox(); wsOptions.Add(key, box);
            WsField(row, label, box, 180);
        }
    }
    private void BuildAnalysisOptions(Panel options)
    {
        var controls = new StackPanel();
        options.Children.Add(new Expander { Header = "Company and dates", Content = controls });
        WsOptions(controls, ("company_key", "Company column"), ("company_value", "Company value"),
            ("start", "Start YYYY-MM-DD"), ("end", "End YYYY-MM-DD"),
            ("fiscal_month", "Fiscal start month"), ("rolling_days", "Rolling days"),
            ("target_grain", "Target key columns"), ("eligible_areas", "Eligible areas"));
        WsLabel(controls, "Separate multiple target keys or eligible areas with a vertical bar ( | ). Use the same grouping as your targets, such as salesperson and month.");
        controls.Children.Add(wsConsolidate);
        var advanced = new StackPanel();
        options.Children.Add(new Expander { Header = "Ranks, pivots, currencies and formats", Content = advanced });
        WsOptions(advanced, ("additional_metrics", "Other additive measures, use |"));
        BuildMeasureForecastChoices(advanced);
        WsOptions(advanced, ("rank_limit", "Number of ranks"), ("pivot", "Pivot column"), ("unpivot", "Unpivot columns, use |"));
        var ranking = WsRow(advanced);
        WsField(ranking, "Ranking direction", wsRankOrder, 170);
        WsField(ranking, "Decimal separator", wsDecimal, 145);
        WsField(ranking, "DR / CR amounts", wsAccountingSign, 250);
        WsField(ranking, "Duplicate rows", wsDuplicates, 145);
        ranking.Children.Add(wsTies);
        WsLabel(advanced, "Retain counts every record. Exact keeps one copy of identical rows. Reject stops at the first duplicate. Use a decimal point for exchange rates.");
        WsOptions(advanced, ("currency_to", "Result currency"), ("places", "Decimal places"), ("weight_column", "Weight column"));
        WsField(advanced, "Exchange rates, one per line   ·   source | target | YYYY-MM-DD | rate", wsExchangeRates);
        var roles = new StackPanel();
        options.Children.Add(new Expander { Header = "Choose what each column means", Content = roles });
        WsLabel(roles, "Enter the exact heading for a role where automatic recognition needs help. Leave other fields blank.");
        WsOptions(roles, new[] { "amount", "quantity", "customer", "area", "product", "seller", "invoice", "occasion", "transaction",
            "company", "branch", "currency", "unit", "target", "cost", "returns", "return_qty", "average_inventory" }
            .Select(name => ("role_" + name, JsonFields.Label(name))).ToArray());
    }
    private void BuildDecisionOptions(Panel options)
    {
        var controls = new StackPanel();
        options.Children.Add(new Expander { Header = "What-if changes and risk", Content = controls });
        WsLabel(controls, "Enter all three baseline amounts for a profit scenario. Leave percentage changes blank to keep that assumption unchanged.");
        WsOptions(controls, ("revenue", "Revenue"), ("procurement", "Procurement"), ("expenses", "Expenses"),
            ("volume_pct", "Volume change (%)"), ("unit_cost_pct", "Unit cost change (%)"), ("expense_pct", "Expense change (%)"));
        WsLabel(controls, "For an inventory simulation, use a demand measure in matching units. Enter service level as a fraction, for example 0.95.");
        WsOptions(controls, ("risk_threshold", "Risk threshold"), ("stock_on_hand", "Stock on hand"), ("service_level", "Service level"),
            ("max_mae", "Maximum holdout MAE"), ("simulations", "Simulation draws"), ("training_budget_seconds", "Training seconds"),
            ("selection_windows", "Selection periods"), ("calibration_windows", "Calibration periods"));
    }
    private void ClearAnalysisOptions()
    {
        ClearQuestionScope(); ClearAdditionalMeasureDraft();
        if (wsMultiDimensions.Length > 1 && WsText(wsDimension) == MultiDimensionCaption) wsDimension.Text = "";
        wsMultiDimensions = []; wsMultiDimensionSource = "";
        wsCountRows.IsChecked = false;
        foreach (var input in wsOptions.Values) input.Text = "";
        wsConsolidate.IsChecked = false; wsTies.IsChecked = true; wsExchangeRates.Text = "";
        wsRankOrder.SelectedIndex = wsAccountingSign.SelectedIndex = wsDecimal.SelectedIndex = wsDuplicates.SelectedIndex = wsDateFormat.SelectedIndex = 0;
    }
    private void ApplyAnalysisOptions(JsonObject request, string action)
    {
        if (wsSelectedCompany.Length > 0) request["company"] = wsSelectedCompany;
        if (wsSelectedWorkspace.Length > 0) request["workspace_id"] = wsSelectedWorkspace;
        string Read(string key) => WsText(wsOptions[key]);
        ApplyAdditionalMeasures(request);
        string companyField = Read("company_key"), companyValue = Read("company_value");
        if (companyField.Length > 0 || companyValue.Length > 0)
        {
            if (companyField.Length == 0 || companyValue.Length == 0) throw new UserInputException("Supply both company column and value.");
            var filters = request["filters"] as JsonObject ?? new();
            if (filters.ContainsKey(companyField) && filters.Text(companyField) != companyValue)
                throw new UserInputException("The selected group and company filters disagree.");
            filters[companyField] = companyValue;
            if (request["filters"] is null) request["filters"] = filters;
        }
        if (wsConsolidate.IsChecked is true) request["consolidate"] = true;
        foreach (string key in new[] { "start", "end" }) if (Read(key).Length > 0) request[key] = Read(key);
        foreach (string key in new[] { "rolling_days", "fiscal_month" })
            if (Read(key).Length > 0) request[key] = WsPositive(wsOptions[key], JsonFields.Label(key));
        foreach (string key in new[] { "eligible_areas", "target_grain" })
            if (Read(key).Length > 0)
                request[key] = new JsonArray(Read(key).Split('|', StringSplitOptions.TrimEntries).Select(v => (JsonNode)JsonValue.Create(v)!).ToArray());
        if (Read("rank_limit").Length > 0)
        {
            request["rank_limit"] = WsPositive(wsOptions["rank_limit"], "Rank limit");
            request["rank_direction"] = wsRankOrder.SelectedItem?.ToString();
            request["include_ties"] = wsTies.IsChecked is true;
        }
        var roles = new JsonObject();
        foreach (var (name, control) in wsOptions)
            if (name.StartsWith("role_", StringComparison.Ordinal) && WsText(control).Length > 0)
                roles[name[5..]] = WsText(control);
        if (roles.Count > 0) request["roles"] = roles;
        foreach (string key in new[] { "pivot", "currency_to", "weight_column" })
            if (Read(key).Length > 0) request[key] = Read(key);
        if (Read("unpivot").Length > 0)
            request["unpivot"] = new JsonArray(Read("unpivot").Split('|', StringSplitOptions.TrimEntries).Select(v => (JsonNode)JsonValue.Create(v)!).ToArray());
        if (wsDuplicates.SelectedIndex > 0) request["duplicates"] = wsDuplicates.SelectedItem?.ToString();
        if (wsDateFormat.SelectedIndex > 0)
            request["date_format"] = EventDateFormats[wsDateFormat.SelectedIndex];
        if (wsAccountingSign.SelectedIndex > 0)
            request["accounting_sign"] = wsAccountingSign.SelectedIndex == 1 ? "debit_positive" : "credit_positive";
        request["decimal_separator"] = wsDecimal.SelectedIndex switch { 1 => ",", 2 => ".", _ => "check" };
        if (Read("places").Length > 0)
            request["places"] = Read("places") == "0" ? 0 : WsPositive(wsOptions["places"], "Decimal places");
        if (WsText(wsExchangeRates).Length > 0)
        {
            var rates = new JsonArray();
            foreach (string line in WsText(wsExchangeRates).Split(['\r','\n'], StringSplitOptions.TrimEntries | StringSplitOptions.RemoveEmptyEntries))
            {
                string[] values = line.Split('|', StringSplitOptions.TrimEntries);
                if (values.Length != 4) throw new UserInputException("Enter each rate as source | target | YYYY-MM-DD | rate.");
                rates.Add(new JsonObject { ["from"] = values[0], ["to"] = values[1], ["date"] = values[2], ["rate"] = values[3] });
            }
            request["exchange_rates"] = rates;
        }
        if (action == "analytics") return;
        ApplyMeasureForecastChoices(request);
        var scenario = new JsonObject();
        foreach (string key in new[] { "revenue", "procurement", "expenses", "volume_pct", "unit_cost_pct", "expense_pct" })
            if (Read(key).Length > 0) scenario[key] = Read(key);
        if (scenario.Count > 0) request["profit_scenario"] = scenario;
        foreach (string key in new[] { "risk_threshold", "stock_on_hand", "service_level", "max_mae" })
            if (Read(key).Length > 0) request[key] = Read(key);
        foreach (string key in new[] { "simulations", "training_budget_seconds", "selection_windows", "calibration_windows" })
            if (Read(key).Length > 0) request[key] = WsPositive(wsOptions[key], JsonFields.Label(key));
    }
}
