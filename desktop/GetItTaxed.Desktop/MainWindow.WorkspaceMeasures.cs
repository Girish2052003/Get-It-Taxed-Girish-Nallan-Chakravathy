using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private string[] wsAdditionalNames = [];
    private string additionalNamesContext = "";
    private string AdditionalNamesCaption => string.Join(" | ", wsAdditionalNames);

    private void ClearAdditionalMeasureDraft()
    {
        if (wsOptions.TryGetValue("additional_metrics", out var editor)
            && WsText(editor) == AdditionalNamesCaption) editor.Text = "";
        wsAdditionalNames = []; additionalNamesContext = "";
    }

    private void AdoptAdditionalMeasures(JsonNode? supplied)
    {
        wsAdditionalNames = supplied.Entries().Select(x => x.TextValue()).Where(x => x.Length>0).ToArray();
        additionalNamesContext = QuestionScopeContext();
        wsOptions["additional_metrics"].Text = AdditionalNamesCaption;
    }

    private void ApplyAdditionalMeasures(JsonObject request)
    {
        if (additionalNamesContext != QuestionScopeContext() && wsAdditionalNames.Length>0) ClearAdditionalMeasureDraft();
        string value = WsText(wsOptions["additional_metrics"]);
        if (value.Length==0) return;
        var names = value==AdditionalNamesCaption && wsAdditionalNames.Length>0 ? wsAdditionalNames
            : value.Split('|', StringSplitOptions.TrimEntries);
        if (names.Length>8 || names.Any(string.IsNullOrWhiteSpace))
            throw new UserInputException("Enter up to eight other exact additive column headings, separated by |.");
        request["additional_metrics"] = new JsonArray(names.Select(name => (JsonNode?)JsonValue.Create(name)).ToArray());
    }

    private void BuildAdditionalMeasures(StackPanel host, JsonObject analysis)
    {
        if (analysis["additional_measures"] is not JsonObject report) return;
        var totals=report["totals"].Entries().OfType<JsonObject>().ToArray();
        if (totals.Length==0) return;
        var panel=OptionalSection(host,"Additional business measures");
        WsLabel(panel,"Each measure uses the same checked source rows. Values retain their own units; never add unlike measures together. Ranking follows the primary measure.");
        WsTable(panel,"All additional totals",report["totals"],"metric","value",["lines","unit_basis"]);
        var names=totals.Select(row=>row.Text("metric")).ToArray();
        var pick=new ComboBox { ItemsSource=names, SelectedIndex=0 };
        WsField(panel,"Explore measure",pick,230);
        var body=new StackPanel(); panel.Children.Add(body);
        void Draw()
        {
            if (pick.SelectedItem is not string selected) return;
            body.Children.Clear();
            JsonObject[] Rows(string key)=>report[key].Entries().OfType<JsonObject>()
                .Where(row=>row.Text("metric")==selected).ToArray();
            WsTable(body,"Breakdowns",null,"group","value",["dimension","primary_rank","lines","unit_basis"],Rows("groups"));
            WsTable(body,"Shown and omitted totals",null,"dimension","total",["shown","omitted","groups_omitted"],Rows("partitions"));
            WsTable(body,"Period comparisons",null,"period","current",["dimension","group","previous","difference","change_pct"],Rows("comparisons"));
            WsTable(body,"Observed history",null,"date","value",["lines","unit_basis"],Rows("series"));
            ApplyWorkspaceAppearance();
        }
        pick.SelectionChanged+=(_,_)=>Draw();
        Draw();
    }
}
