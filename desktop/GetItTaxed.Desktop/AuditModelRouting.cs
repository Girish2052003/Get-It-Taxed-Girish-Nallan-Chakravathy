using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

internal static class AuditModelRouting
{
    internal static bool IsPaused(JsonObject? run) => run.Text("run_id").Length > 0 && !run.Flag("invocation_active")
        && run.Text("status") is "waiting" or "cancelled" or "interrupted" or "failed" or "partial";

    internal static JsonObject ForRetainedRun(JsonObject run, JsonObject draft)
    {
        if (run.Text("checkpoint_error").Length > 0) throw new InvalidOperationException(run.Text("checkpoint_error"));
        if (!IsPaused(run) || run["settings"] is not JsonObject retained)
            throw new InvalidOperationException("Select a paused, resumable audit with its retained settings.");
        var result = (JsonObject)retained.DeepClone();
        // Same routing-only contract as the private engine. Resource edits in
        // the general settings draft do not change this retained run's limits.
        foreach (string field in new[] { "profiles", "roles", "network_mode", "allow_remote_ai", "model_discovery" })
        {
            if (draft.TryGetPropertyValue(field, out var value)) result[field] = value?.DeepClone();
            else result.Remove(field);
        }
        return result;
    }
}
