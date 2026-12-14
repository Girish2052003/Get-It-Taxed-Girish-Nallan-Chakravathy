using System.Globalization;
using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private sealed record MeasureEditor(StackPanel Panel, ComboBox Model, ComboBox Frequency, TextBox Horizon,
        TextBox Confidence, ComboBox Quality, TextBox Coverage, TextBox MaximumError, TextBox Scenario, TextBox Risk);
    private readonly Dictionary<string,MeasureEditor> wsMeasureEditors=new(StringComparer.Ordinal);
    private readonly StackPanel wsMeasureEditorHost=new();
    private string measureEditorContext="";
    private Button? probeMeasureChoices;

    private string[] AdditionalMeasureNames()
    {
        if (!wsOptions.TryGetValue("additional_metrics",out var box)) return [];
        string value=WsText(box);
        if (value.Length==0) return [];
        return value==AdditionalNamesCaption && wsAdditionalNames.Length>0 ? wsAdditionalNames
            : value.Split('|',StringSplitOptions.TrimEntries);
    }

    private void ClearMeasureForecastEditors()
    {
        wsMeasureEditors.Clear();
        measureEditorContext="";
        wsMeasureEditorHost.Children.Clear();
    }

    private void BuildMeasureForecastChoices(Panel host)
    {
        var section=OptionalSection(host,"Separate forecast choices");
        WsLabel(section,"Each additional measure normally uses the shared forecast choices. Set different options only when you need them. Leave a field blank to use the shared choice.");
        var button=WsButton(WsRow(section),"Choose options for added measures",()=>
        {
            RefreshMeasureForecastEditors();
            ApplyWorkspaceAppearance();
            return Task.CompletedTask;
        });
        if (IntelligenceProbe) probeMeasureChoices=button;
        section.Children.Add(wsMeasureEditorHost);
    }

    private void RefreshMeasureForecastEditors()
    {
        if (measureEditorContext!=QuestionScopeContext()) ClearMeasureForecastEditors();
        measureEditorContext=QuestionScopeContext();
        string[] names=AdditionalMeasureNames();
        if (names.Length>8 || names.Any(string.IsNullOrWhiteSpace) || names.Distinct().Count()!=names.Length)
            throw new UserInputException("Enter up to eight distinct additional measure headings first.");
        foreach (var removed in wsMeasureEditors.Keys.Except(names).ToArray()) wsMeasureEditors.Remove(removed);
        wsMeasureEditorHost.Children.Clear();
        if (names.Length==0) { WsLabel(wsMeasureEditorHost,"Choose additional measures above first."); return; }
        string[] models=wsConfig["schema"].Entries().Where(row=>row.Text("key")=="forecast_model")
            .SelectMany(row=>row["options"].Entries()).Select(row=>row.TextValue()).Where(x=>x.Length>0).Distinct().ToArray();
        foreach (string name in names)
        {
            if (!wsMeasureEditors.TryGetValue(name,out var editor))
            {
                var panel=new StackPanel();
                WsLabel(panel,name,16);
                var basics=WsRow(panel);
                var model=new ComboBox { ItemsSource=new[]{"Shared choice"}.Concat(models).ToArray(),SelectedIndex=0 };
                var frequency=new ComboBox { ItemsSource=new[]{"Shared intervals"}.Concat(ForecastIntervals).ToArray(),SelectedIndex=0 };
                var horizon=new TextBox();
                var confidence=new TextBox();
                WsField(basics,"Model",model,205);
                WsField(basics,"Time interval",frequency,165);
                WsField(basics,"Periods ahead (0 auto)",horizon,170);
                WsField(basics,"Interval confidence (%)",confidence,175);
                var detail=OptionalSection(panel,"Quality and hypothetical changes");
                var quality=new ComboBox { ItemsSource=new[]{"Shared choice","Report only","Match or beat baseline"},SelectedIndex=0 };
                var coverage=new TextBox(); var error=new TextBox(); var scenario=new TextBox(); var risk=new TextBox();
                var checks=WsRow(detail);
                WsField(checks,"Baseline policy",quality,220);
                WsField(checks,"Minimum coverage (%)",coverage,165);
                WsField(checks,"Maximum error (own units)",error,175);
                var assumptions=WsRow(detail);
                WsField(assumptions,"Hypothetical change (%)",scenario,180);
                WsField(assumptions,"Risk threshold (own units)",risk,190);
                WsLabel(detail,"The last two fields affect only this measure. Blank error, scenario and risk fields do not copy assumptions from the primary measure.");
                editor=new(panel,model,frequency,horizon,confidence,quality,coverage,error,scenario,risk);
                wsMeasureEditors[name]=editor;
            }
            wsMeasureEditorHost.Children.Add(editor.Panel);
        }
    }

    private void ApplyMeasureForecastChoices(JsonObject request)
    {
        if (measureEditorContext!=QuestionScopeContext()) { ClearMeasureForecastEditors(); return; }
        var names=request["additional_metrics"].Entries().Select(x=>x.TextValue()).ToHashSet(StringComparer.Ordinal);
        var all=new JsonObject();
        foreach (var (name,editor) in wsMeasureEditors)
        {
            if (!names.Contains(name)) continue;
            var options=new JsonObject();
            if (editor.Model.SelectedIndex>0) options["model"]=editor.Model.SelectedItem?.ToString();
            if (editor.Frequency.SelectedIndex>0) options["frequencies"]=new JsonArray(JsonValue.Create(editor.Frequency.SelectedItem?.ToString()));
            if (WsText(editor.Horizon).Length>0) options["horizon"]=ReadFuturePeriods(editor.Horizon,allowAuto:true);
            if (WsText(editor.Confidence).Length>0)
            {
                int value=WsPositive(editor.Confidence,"Measure confidence");
                if (value>=100) throw new UserInputException("Measure confidence must be below 100%.");
                options["confidence"]=(value/100m).ToString(CultureInfo.InvariantCulture);
            }
            if (editor.Quality.SelectedIndex>0)
                options["forecast_baseline_policy"]=editor.Quality.SelectedIndex==2 ? "not_worse_than_baseline" : "report";
            if (WsText(editor.Coverage).Length>0)
            {
                int value=WsText(editor.Coverage)=="0"?0:WsPositive(editor.Coverage,"Minimum coverage");
                if (value>100) throw new UserInputException("Minimum coverage cannot exceed 100%.");
                options["forecast_min_coverage_pct"]=value;
            }
            foreach (var (key,input) in new[]{("max_mae",editor.MaximumError),("scenario_pct",editor.Scenario),("risk_threshold",editor.Risk)})
                if (WsText(input).Length>0) options[key]=WsText(input);
            if (options.Count>0) all[name]=options;
        }
        if (all.Count>0) request["measure_forecast_options"]=all;
    }
}
