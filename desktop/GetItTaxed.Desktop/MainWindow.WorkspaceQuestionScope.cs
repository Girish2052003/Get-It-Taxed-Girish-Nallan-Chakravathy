using System.Text.Json.Nodes;
#if WINDOWS
using System.Windows.Controls;
#else
using Avalonia.Controls;
#endif

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    // Question-derived restrictions are explicit, temporary draft values, not
    // persistent settings or hidden conversation memory. Never carry them to
    // a different source, account, company, workspace or execution mode.
    private JsonObject wsQuestionScope = new();
    private string questionScopeContext = "";
    private readonly StackPanel wsQuestionScopeHost = new();
    private string QuestionScopeContext() => new JsonArray(WsText(wsSource), WorkspaceMode,
        wsSelectedCompany, wsSelectedWorkspace).ToJsonString();

    private void ClearQuestionScope()
    {
        wsQuestionScope = new(); questionScopeContext = "";
        wsQuestionScopeHost.Children.Clear();
    }

    private void RefreshQuestionScope()
    {
        if (questionScopeContext != QuestionScopeContext()) ClearQuestionScope();
        wsQuestionScopeHost.Children.Clear();
        if (wsQuestionScope.Count == 0) return;
        WsLabel(wsQuestionScopeHost, "Limits from your question (kept for this data)");
        foreach (var (key, value) in wsQuestionScope)
        {
            if (key == "filters" && value is JsonObject filters)
                foreach (var (field, literal) in filters) WsLabel(wsQuestionScopeHost, $"{field} = {WsValue(literal)}");
            else if (key != "include_ties") WsLabel(wsQuestionScopeHost, $"{JsonFields.Label(key)}: {WsValue(value)}");
        }
        WsButton(WsRow(wsQuestionScopeHost), "Clear question limits", () =>
        {
            ClearQuestionScope(); ApplyWorkspaceAppearance();
            wsStatus.Text = "Question limits cleared. Your other data options remain unchanged.";
            return Task.CompletedTask;
        });
    }

    private void ApplyQuestionScope(JsonObject request)
    {
        if (questionScopeContext != QuestionScopeContext()) { ClearQuestionScope(); return; }
        foreach (var (key, value) in wsQuestionScope)
        {
            if (key == "filters" && value is JsonObject filters)
            {
                var current = request["filters"] as JsonObject ?? new();
                foreach (var (field,literal) in filters)
                {
                    if (current.ContainsKey(field) && !JsonNode.DeepEquals(current[field],literal))
                        throw new UserInputException("A data option conflicts with a question filter. Clear question limits or review data options.");
                    current[field] = literal?.DeepClone();
                }
                if (request["filters"] is null) request["filters"] = current;
            }
            else
            {
                if (request.ContainsKey(key) && !JsonNode.DeepEquals(request[key],value))
                    throw new UserInputException("A data option conflicts with a question limit. Clear question limits or review data options.");
                request[key] = value?.DeepClone();
            }
        }
    }

    private void AdoptQuestionScope(JsonNode? supplied)
    {
        if (supplied is not JsonObject additions || additions.Count == 0) return;
        if (questionScopeContext != QuestionScopeContext()) ClearQuestionScope();
        questionScopeContext = QuestionScopeContext();
        foreach (var (key,value) in additions)
        {
            if (key == "filters" && value is JsonObject filters)
            {
                var current = wsQuestionScope["filters"] as JsonObject ?? new();
                foreach (var (field,literal) in filters) current[field] = literal?.DeepClone();
                if (wsQuestionScope["filters"] is null) wsQuestionScope["filters"] = current;
            }
            else if (key is "start" or "end" or "rank_limit" or "rank_direction" or "include_ties")
                wsQuestionScope[key] = value?.DeepClone();
        }
        RefreshQuestionScope();
    }
}
