using System.Text.Json.Nodes;

namespace GetItTaxed.Desktop;

public partial class MainWindow
{
    private bool mlProvisioningBusy, mlProvisioningRunning, mlProvisioningReading;
    private DateTime mlProvisioningLastRead = DateTime.MinValue;
    private JsonObject mlProvisioningSnapshot = new();
    private sealed record MlPackGroup(JsonObject Value)
    {
        public string Id => Value.Text("id");
        public override string ToString() => string.Join(", ", Value["library_names"].Entries().Select(item => item.TextValue()))
            + (Value.Flag("available") ? " · installed" : " · optional");
    }
    private sealed record MlPackSource(JsonObject Value)
    {
        public string Id => Value.Text("id");
        public override string ToString() => Value.Text("title", Id) + " · " + (Value.Text("kind") == "model_asset" ? "model data" : "library pack") + " · " + Value.Text("platform")
            + (Value.Number("bytes") > 0 ? " · " + (Value.Number("bytes") / 1048576d).ToString("0.#") + " MiB" : " · size not supplied");
    }
    private sealed record MlAssetAlgorithm(string Id, string Label) { public override string ToString() => Label; }
    private sealed record MlInstalledPack(string Id, string Label) { public override string ToString() => Label; }

    private async Task RefreshMlProvisioningAsync()
    {
        if (!ready || closing || mlProvisioningReading) return;
        var connected = engine; mlProvisioningReading = true; RefreshMlProvisioningAvailability();
        try
        {
            var recommendations = await RequestAsync("intelligence.provisioning.recommendations");
            var status = await RequestAsync("intelligence.provisioning.status");
            if (closing || !ReferenceEquals(connected, engine)) return;
            mlProvisioningSnapshot = (JsonObject)recommendations.DeepClone();
            string prior = (mlPackGroups.SelectedItem as MlPackGroup)?.Id ?? "";
            var groups = recommendations["groups"].Entries().OfType<JsonObject>().Select(value => new MlPackGroup((JsonObject)value.DeepClone())).ToArray();
            mlPackGroups.ItemsSource = groups;
            mlPackGroups.SelectedItem = groups.FirstOrDefault(value => value.Id == prior) ?? groups.FirstOrDefault();
            mlAssetAlgorithms.ItemsSource = groups.Where(group => group.Value.Flag("needs_model_asset"))
                .SelectMany(group => group.Value["algorithms"].Entries())
                .Select(value => new MlAssetAlgorithm(value.Text("id"), value.Text("id") + " · " + value.Text("description"))).ToArray();
            if (mlAssetAlgorithms.SelectedItem is null && mlAssetAlgorithms.ItemsSource is IEnumerable<MlAssetAlgorithm> assets)
                mlAssetAlgorithms.SelectedItem = assets.FirstOrDefault();
            ApplyMlProvisioningStatus(status);
            mlProvisioningSummary.Text = recommendations.Text("summary", "Choose an optional library group to see its benefits and measured resource guidance.");
            ShowMlPackGroup();
        }
        finally { mlProvisioningReading = false; RefreshMlProvisioningAvailability(); }
    }

    private void ShowMlPackGroup()
    {
        if (mlPackGroups.SelectedItem is not MlPackGroup group) return;
        string benefits = string.Join(Environment.NewLine, group.Value["algorithms"].Entries().Select(algorithm =>
            algorithm.Text("id") + ": " + algorithm.Text("description") + "\n" + algorithm.Text("reason")));
        var guidance = group.Value["resource_guidance"];
        mlProvisioningDetails.Text = benefits + "\n\nResource guidance\n" + (guidance?.TextValue() is { Length: > 0 } guidanceText
            ? guidanceText : guidance?.ToJsonString(JsonFields.Indented) ?? "No measurement is available.");
        mlPackSources.ItemsSource = group.Value["matching_sources"].Entries().OfType<JsonObject>()
            .Select(value => new MlPackSource((JsonObject)value.DeepClone())).ToArray();
        if (mlPackSources.ItemsSource is IEnumerable<MlPackSource> sources) mlPackSources.SelectedItem = sources.FirstOrDefault();
        ShowMlPackSource();
        RefreshMlProvisioningAvailability();
    }

    private void ShowMlPackSource()
    {
        if (mlPackSources.SelectedItem is not MlPackSource source) { mlPackSourceDetails.Text = "No reviewed catalogue entry is selected."; return; }
        var value = source.Value;
        string text = (value.Text("kind") == "model_asset" ? "Safe model data" : "Executable library pack") + " · "
            + string.Join(", ", value["algorithms"].Entries().Select(item => item.TextValue()))
            + "\nArchive SHA-256: " + value.Text("sha256") + "\nDownload: " + value.Text("url");
        if (value.Text("kind") == "model_asset")
            text += "\nExtracted size: " + (value.Number("extracted_bytes") / 1048576d).ToString("0.###") + " MiB · " + value.NumberText("file_count") + " files"
                + "\nDeclared source: " + value["provenance"].Text("source") + "\nDeclared licence: " + value["provenance"].Text("licence")
                + "\nThe downloaded bytes must match this entry. Supported encoders receive a bounded local functional check; task meaning and financial accuracy remain unqualified.";
        mlPackSourceDetails.Text = text;
    }

    private void ApplyMlProvisioningStatus(JsonObject status)
    {
        string state = status["job"].Text("state");
        mlProvisioningRunning = status.Flag("busy") || state is "running" or "queued" or "downloading" or "installing";
        mlProvisioningProgress.Text = state.Length > 0
            ? JsonFields.Label(state) + " · " + status["job"].Text("summary", status["job"].Text("message"))
            : "No optional library operation is running.";
        if (status["job"]?["result"]?["functional_evaluation"] is JsonObject evaluation)
            mlProvisioningProgress.Text += "\nModel functional check: " + JsonFields.Label(evaluation.Text("status"))
                + (evaluation.ContainsKey("passed") ? " · passed: " + evaluation.Flag("passed").ToString().ToLowerInvariant() : "")
                + ". This does not certify task semantics or financial results.";
        var packs = status["packs"].Entries().Select(item => new MlInstalledPack(item.Text("id", item.Text("pack_id")),
            item.Text("title", item.Text("id", item.Text("pack_id"))))).Where(item => item.Id.Length > 0).ToArray();
        string previous = (mlInstalledPacks.SelectedItem as MlInstalledPack)?.Id ?? "";
        mlInstalledPacks.ItemsSource = packs;
        mlInstalledPacks.SelectedItem = packs.FirstOrDefault(pack => pack.Id == previous) ?? packs.FirstOrDefault();
        mlProvisioningLastRead = DateTime.UtcNow;
    }

    private async Task PollMlProvisioningAsync()
    {
        if (!ready || closing || !mlProvisioningRunning || mlProvisioningReading || (DateTime.UtcNow - mlProvisioningLastRead).TotalSeconds < 2) return;
        var connected = engine; mlProvisioningReading = true; bool finished = false;
        try
        {
            var status = await RequestAsync("intelligence.provisioning.status");
            if (closing || !ReferenceEquals(connected, engine)) return;
            ApplyMlProvisioningStatus(status); finished = !mlProvisioningRunning;
        }
        finally { mlProvisioningReading = false; RefreshMlProvisioningAvailability(); }
        if (finished) await RefreshMlProvisioningAsync();
    }

    private async Task RunMlProvisioningAsync(string method, JsonObject parameters)
    {
        if (!MlProvisioningIdle || mlProvisioningBusy || mlProvisioningRunning)
            throw new InvalidOperationException("Finish the active audit or existing library operation before changing optional libraries.");
        if (mlPackConsent.IsChecked is not true)
            throw new InvalidOperationException("Confirm that you trust this source and authorize the selected catalogue lookup, library or model change.");
        if (method != "intelligence.provisioning.configure") parameters["consent"] = true;
        var connected = engine; mlProvisioningBusy = true; RefreshMlProvisioningAvailability();
        try
        {
            var result = await RequestAsync(method, parameters, TimeSpan.FromMinutes(2));
            if (closing || !ReferenceEquals(connected, engine)) return;
            mlPackConsent.IsChecked = false;
            mlProvisioningProgress.Text = result.Text("summary", result.Text("state", result.Text("status")));
            var status = await RequestAsync("intelligence.provisioning.status");
            if (closing || !ReferenceEquals(connected, engine)) return;
            ApplyMlProvisioningStatus(status);
        }
        finally { mlProvisioningBusy = false; RefreshMlProvisioningAvailability(); }
        if (!mlProvisioningRunning) await RefreshMlProvisioningAsync();
    }

    private Task FindPublishedMlPacksAsync() => RunMlProvisioningAsync("intelligence.provisioning.discover", new JsonObject());

    private Task InstallSuggestedMlPackAsync()
    {
        if (mlPackSources.SelectedItem is not MlPackSource source)
            throw new InvalidOperationException("No trusted download source is selected. Import a local library pack or a trusted catalogue first.");
        return RunMlProvisioningAsync("intelligence.provisioning.install", new JsonObject { ["source_id"] = source.Id,
            ["catalogue_sha256"] = mlProvisioningSnapshot.Text("catalogue_sha256") });
    }
    private Task DownloadMlPackAsync()
    {
        string url = (mlPackUrl.Text ?? "").Trim(), hash = (mlPackHash.Text ?? "").Trim();
        if (url.Length == 0 || !System.Text.RegularExpressions.Regex.IsMatch(hash, "^[A-Fa-f0-9]{64}$"))
            throw new InvalidOperationException("Enter the publisher's pack URL and its complete trusted SHA-256 checksum.");
        return RunMlProvisioningAsync("intelligence.provisioning.download", new JsonObject { ["url"] = url, ["sha256"] = hash });
    }
    private async Task ImportGuidedMlPackAsync()
    {
        string? path = await ChooseIntelligenceLibraryPackAsync(); if (path is null) return;
        var parameters = new JsonObject { ["path"] = path };
        string hash = (mlPackHash.Text ?? "").Trim(); if (hash.Length > 0) parameters["sha256"] = hash;
        await RunMlProvisioningAsync("intelligence.provisioning.import", parameters);
    }
    private async Task ImportMlCatalogueAsync()
    {
        string? path = await ChooseMlCatalogueFileAsync(); if (path is null) return;
        if (new System.IO.FileInfo(path).Length > 2 * 1024 * 1024)
            throw new InvalidOperationException("The selected pack catalogue exceeds the 2 MiB metadata limit.");
        var data = JsonNode.Parse(await System.IO.File.ReadAllTextAsync(path));
        var choices = await RequestAsync("intelligence.provisioning.recommendations");
        var runtime = choices["runtime"] as JsonObject
            ?? throw new InvalidOperationException("The engine could not identify its private runtime for this catalogue.");
        string version = (await RequestAsync("hello")).Text("version");
        var sources = SelectMlCatalogueSources(data, runtime, version);
        await RunMlProvisioningAsync("intelligence.provisioning.configure", new JsonObject { ["sources"] = sources });
        await RefreshMlProvisioningAsync();
    }

    private static JsonArray SelectMlCatalogueSources(JsonNode? catalogue, JsonObject runtime, string version)
    {
        JsonArray? entries = catalogue as JsonArray;
        bool published = false;
        if (catalogue is JsonObject document)
        {
            published = document["packs"] is JsonArray;
            entries = published ? document["packs"] as JsonArray : document["sources"] as JsonArray;
            if (published && (document["schema"] is not JsonValue schema || !schema.TryGetValue<int>(out int format) || format != 1
                || document.Text("kind") != "get-it-taxed-optional-ml-catalogue" || document.Text("application_version") != version))
                throw new InvalidOperationException("The published catalogue must match this application's version and supported catalogue format.");
        }
        if (entries is null || entries.Count > 200)
            throw new InvalidOperationException("The catalogue must contain a bounded sources or packs list with URLs, platform identities and trusted hashes.");
        var selected = new JsonArray();
        foreach (var value in entries)
        {
            if (value is not JsonObject source)
                throw new InvalidOperationException("Every catalogue entry must describe one optional library pack or safe model archive.");
            bool model = source.Text("kind", "library_pack") == "model_asset";
            if (source.Text("platform") != runtime.Text("platform") && !(model && source.Text("platform") == "any")) continue;
            if (!model && (published || source.ContainsKey("python")) && !JsonNode.DeepEquals(source["python"], runtime["python"])) continue;
            // Published receipts include provenance, verification and archive
            // detail. Only the executable-source contract enters configure;
            // its own validation still checks every retained field.
            var admitted = new JsonObject();
            string[] fields = ["id", "title", "kind", "url", "sha256", "platform", "algorithms", "bytes", "python", "distributions"];
            if (model) fields = [.. fields, "extracted_bytes", "file_count", "content_sha256", "provenance"];
            foreach (string key in fields)
                if (source.TryGetPropertyValue(key, out JsonNode? field)) admitted[key] = field?.DeepClone();
            selected.Add(admitted);
        }
        return selected;
    }
    private Task AdmitMlAssetAsync()
    {
        if (mlAssetAlgorithms.SelectedItem is not MlAssetAlgorithm algorithm)
            throw new InvalidOperationException("Choose the algorithm that will use this local model folder.");
        string path = (mlAssetPath.Text ?? "").Trim();
        if (!System.IO.Directory.Exists(path)) throw new InvalidOperationException("Choose an existing model folder.");
        var parameters = new JsonObject { ["algorithm_id"] = algorithm.Id, ["path"] = System.IO.Path.GetFullPath(path) };
        string hash = (mlAssetHash.Text ?? "").Trim(); if (hash.Length > 0) parameters["sha256"] = hash;
        string source = (mlAssetSource.Text ?? "").Trim(), licence = (mlAssetLicence.Text ?? "").Trim();
        if ((source.Length > 0) != (licence.Length > 0)) throw new InvalidOperationException("Provide both a declared HTTPS source and a licence, or leave both blank to retain explicit missing provenance.");
        if (source.Length > 0) parameters["provenance"] = new JsonObject { ["source"] = source, ["licence"] = licence };
        return RunMlProvisioningAsync("intelligence.provisioning.asset", parameters);
    }
    private async Task EvaluateMlAssetAsync()
    {
        if (!MlProvisioningIdle || mlProvisioningBusy) throw new InvalidOperationException("Finish the audit or current library operation first.");
        if (mlAssetAlgorithms.SelectedItem is not MlAssetAlgorithm algorithm)
            throw new InvalidOperationException("Choose a supported local encoder first. Its admitted source, licence and fingerprint will be checked.");
        mlProvisioningBusy = true; RefreshMlProvisioningAvailability(); var connected = engine;
        try
        {
            var parameters = AliaScopeParameters(); parameters["algorithm_id"] = algorithm.Id;
            var result = await RequestAsync("intelligence.alia.asset.evaluate", parameters, TimeSpan.FromMinutes(5));
            if (closing || !ReferenceEquals(connected, engine)) return;
            mlProvisioningDetails.Text = result.ToJsonString(JsonFields.Indented);
            mlProvisioningSummary.Text = "Local asset evaluation · " + JsonFields.Label(result.Text("status")) + " · " + result.Text("reason")
                + "\nThis bounded local smoke check does not establish real-world task accuracy or financial authority.";
        }
        finally { mlProvisioningBusy = false; RefreshMlProvisioningAvailability(); }
    }
    private Task RemoveMlPackAsync()
    {
        if (mlInstalledPacks.SelectedItem is not MlInstalledPack pack) throw new InvalidOperationException("Choose an installed optional library pack first.");
        return RunMlProvisioningAsync("intelligence.provisioning.remove", new JsonObject { ["pack_id"] = pack.Id });
    }
    private async Task CancelMlProvisioningAsync()
    {
        var connected = engine;
        await RequestAsync("intelligence.provisioning.cancel");
        var status = await RequestAsync("intelligence.provisioning.status");
        if (closing || !ReferenceEquals(connected, engine)) return;
        ApplyMlProvisioningStatus(status); RefreshMlProvisioningAvailability();
    }
}
