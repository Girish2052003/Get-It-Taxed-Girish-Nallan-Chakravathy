# Local model management and custom JSON APIs

## User choice

All provider profiles remain available: OpenAI-compatible Chat, Responses, Anthropic, Gemini, Ollama and a declarative synchronous JSON adapter. No model weights, provider account or inference vendor is mandatory. The optional managed runtime is Ollama; other local runtimes, private servers and hosted APIs connect through their configured endpoints. The default application remains offline, with no configured model and no cloud fallback.

## Managed runtime

The **Local models** page can install the official standalone Windows Ollama ZIP for the measured native x64 or ARM64 operating system, import a local ZIP, or download a user-specified ZIP with the publisher's SHA-256. The native OS measurement controls automatic selection even when the application itself runs under x64 emulation on ARM64. A missing matching asset or unknown architecture is an explicit failure; another architecture is never silently substituted. Official installation reads the release asset's published digest; custom downloads require a digest. Local imports record their digest and optionally compare a supplied publisher digest. A local digest alone is an integrity record, not a publisher certificate.

Archives are copied into an owned temporary handle while hashing, then extracted from that same handle into a private staging directory. Replacing or changing an external source path after admission cannot substitute different executable bytes under the checked archive hash. Traversal, symlinks, duplicate case-insensitive paths, Windows device names and alternate streams are rejected. The prior installation remains registered until extraction and validation succeed. Runtime receipts record every imported file's hash. Starting verifies those hashes before launching the runtime with a fixed `serve` argument, a loopback-only endpoint, isolated model storage and `OLLAMA_NO_CLOUD=1`. Secrets and proxy credentials are not inherited. No shell command is constructed from a model response.

On Windows, import and every subsequent start also inspect the actual PE headers of the runtime executable and bundled executable libraries. A mislabeled or mixed architecture ZIP is rejected before registration or launch. The receipt and settings display distinguish the measured native recommendation from the installed runtime architecture. These header checks establish structural compatibility; the health check and native subprocess tests establish that the serving process actually starts. Model weights remain architecture independent and user selected.

The reviewed official Ollama v0.40.21, v0.40.22, [v0.40.23](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49968021062/attempts/1) and [v0.40.24](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/actions/runs/49968021062/attempts/2) ARM64 ZIPs each include `lib/ollama/cuda_v13/vcruntime140_1.dll` with an x64 PE header and no direct or delayed import users in their respective native populations. The v0.40.22 file also contains CHPE/Arm64EC metadata; its x64 header alone is not a claim that it can execute only x64 instructions or that it supports ordinary ARM64 ABI. Each version has its own recorded whole-archive/path/file-hash combination. The installer may remove only that exact combination after bounded parsing of every native file's direct and delayed import tables establishes that none references the extra. Changed bytes, an unknown archive, unsupported import metadata or a reference to that file cannot inherit any exception. The runtime receipt records the removal and number of checked import tables; every remaining executable/library still must satisfy the unchanged native ARM64 admission checks. Static import inspection does not establish all possible dynamic loads or successful inference; actual native lifecycle and model execution remain separate acceptance gates.

Before an official archive download begins, the existing job persists `runtime_selection` with the selected release tag, exact public archive URL and SHA-256, native platform/architecture and available numeric release/asset IDs. Later progress updates and admission failure retain this selection, while a new job starts with fresh provenance. Selection does not register an installed runtime or claim that its bytes were admitted. Release bodies, headers and metadata credentials are excluded. Both native runtime probes include the selection in a failed-job receipt, so an upstream packaging change can be traced to its selected bytes.

The manager owns its process. Explicit stop and application shutdown terminate the owned process tree; no persisted PID is used to terminate another process. Selected managed model profiles restart the runtime in the parent application supervisor before an audit, so terminating an audit worker cannot orphan a model runtime owned by that worker. Integrity checking, native validation, startup and health checking share one startup deadline and observe cancellation. The persisted `startup_timeout_seconds` option defaults to 60 seconds and is validated within 1–300 seconds. Both desktop runtime panels expose it. Automatic audit startup additionally takes the minimum of that option and the audit's actual remaining time; no saved audit or provider-request limit changes. A model selected from an already running external loopback server creates a regular local profile; it does not claim process ownership or attempt to start a second server. Existing external model profiles are not automatically started or modified.

## Models

- Import one GGUF file or all shards of a split GGUF model. Version and magic are checked, each file is hashed and uploaded through Ollama's digest-bound blob API, and a model is registered only after the create endpoint succeeds and the installed inventory confirms it.
- Download a user-entered Ollama model only in online mode. Cloud model aliases are refused by this local manager.
- List installed models, choose one for the three audit roles, or delete an unused model through the server API. Deletion refuses models still referenced by a configured profile, including untagged `:latest` aliases and compatible `/v1` local endpoints.
- Long operations run as a tracked job with progress, cancellation and a durable outcome. A prior running job becomes interrupted after restart; it never becomes completed merely because the application reopened.

Model provisioning does not establish reasoning quality. `Test configured models` runs the separate known-answer synthetic audit. A successful connection, successful model import and correct financial-audit output are separate results.

## Host API

`LocalModelManager(data_dir, settings_getter, emit=None, settings_saver=None)` owns managed state. `is_busy` reports startup or a pending provisioning job. `ensure_for_settings(settings, *, cancel=None, deadline_seconds=None)` starts only selected profiles tagged `managed_local=true` and verifies that their weights remain installed. `None` uses the saved startup policy; a supplied finite remaining deadline can only shorten it.

`dispatch("models.local." + action, params)` supports `status`, `configure`, `cancel`, `stop`, `use`, `start`, `runtime.install`, `runtime.import`, `runtime.download`, `import`, `pull`, and `delete`. `configure` validates and saves the loopback endpoint and/or startup timeout before reporting success. Import/download/start/delete actions return a job identifier; `status.job` exposes running/completed/failed/cancelled/interrupted with progress and a result or error. `close()` cancels pending work and stops the owned runtime.

The host prevents model mutations during an active audit and prevents an audit from starting while provisioning is pending. Changing runtime settings or installing an application update also waits until provisioning finishes.

## Declarative synchronous JSON protocol

A profile can select `json_http` and define an `adapter` object in the interface:

```json
{
  "path": "/infer",
  "request": {
    "model": {"$input": "model"},
    "instructions": {"$input": "system"},
    "prompt": {"$input": "user"},
    "max_new_tokens": {"$input": "max_output_tokens"}
  },
  "response_path": ["result", "text"],
  "api_key_header": "Authorization",
  "api_key_prefix": "Bearer "
}
```

A placeholder inserts a JSON value, without interpolation or executable expressions. Required bindings are `model`, `system`, `user` and exactly one `max_output_tokens`. Optional inputs are the response `schema`, supported `reasoning_effort`, `thinking_budget` and `temperature`. Credentials come only from the encrypted key store and are sent in the specified safe header. Paths cannot replace the endpoint host or include credentials/query parameters. Response paths contain only JSON object field names or nonnegative array indexes. The received answer still passes the normal JSON contract validation and deterministic audit gates.

Optional `models_path`, `models_response_path` and `models_id_path` describe a model inventory. Without them, the user enters the identifier manually. This implements new synchronous JSON schemas without adding executable Python adapters; streaming protocols, OAuth flows, non-JSON encodings and unknown future authentication mechanisms still need dedicated support.

## Verification

`test_local_models.py` exercises real loopback HTTP transfers, checksum failure, archive path protections, failed import recovery, model inventory/use/delete, interruption, offline denial, native architecture selection and header validation, and real native subprocess start/stop/restart on Windows and POSIX. The subprocess is a clearly identified protocol fixture, not an LLM. Windows uses a small C# HTTP server compiled explicitly for x64 or ARM64; its compiler is required in Windows CI (a local development machine without that compiler reports an explicit skip). The desktop builds with the native WPF controls. `test_declarative_provider.py` sends an actual HTTP request through an unfamiliar schema and checks the enforced limit, required instructions, secure key transport, response extraction, and rejected endpoint escapes.

Sources: [Ollama API](https://github.com/ollama/ollama/blob/main/docs/api.md), [Ollama standalone Windows runtime](https://docs.ollama.com/windows), [Ollama local-only configuration](https://docs.ollama.com/faq).

`scripts/verify_managed_runtime.py --data-dir DIR --evidence FILE` is the separate real-vendor lifecycle gate for native Windows CI. It uses the actual manager to download the matching official runtime with its publisher checksum, starts the actual server with offline application policy, checks `/api/version` and an empty `/api/tags` response, measures the owned server PID using `IsWow64Process2`, stops it, reopens the manager and restarts it, and verifies shutdown. Its receipt explicitly states that no weights were downloaded and no inference was tested. It removes its isolated runtime data after verification so the build does not depend on a preinstalled model server or retained model weights.

## Live model catalogue and capability evidence

`ModelCatalog(data_dir, gateway_factory)` exposes `catalog(profile, refresh=False)` and `capabilities(profile, probe=False, refresh=False)`. Results are cached by endpoint, protocol, model (for capabilities), adapter mapping, metadata mapping and a one-way credential fingerprint. Cache files contain no raw API key. Model identifiers come from the selected endpoint; there is no application model-name catalogue to become stale.

The settings interface refreshes the selected provider when its page opens, when another saved provider is selected, and at the configured interval while the page is open. Each profile and connection retains its own refresh time; opening a cached list keeps that list's original timestamp. Switching profiles does not inherit the previous provider's waiting interval. Separate queued catalogue and capability reads survive an in-flight request, and revision checks prevent an old response from overwriting the current selection. Automatic catalogue reads require the saved enabled policy and unchanged saved endpoint/account; the user can stop automatic refresh or refresh explicitly. A complete standard catalogue follows Gemini page tokens and `has_more`/`last_id` cursors. A repeated/invalid cursor, malformed row or missing model ID rejects the refresh; an older complete cache remains visible as stale with the failure reason. A single response list is supported for a declaratively mapped custom inventory. Automatic discovery never switches a running audit or silently replaces the selected model.

Capabilities are typed declarations from provider metadata, including Gemini token limits and thinking metadata, Ollama model information, explicit `capabilities` objects, and documented parameter lists. A provider with a different metadata response can supply a relative endpoint and field paths in its profile:

```json
{
  "metadata_path": "/model-info/{model}",
  "capability_fields": {
    "vision": ["supports", "images"],
    "reasoning_efforts": ["reasoning", "levels"],
    "max_input_tokens": ["limits", "input"]
  }
}
```

Metadata controls are restricted to the configured endpoint and fixed JSON paths. Returned capability evidence records `supported`, `unsupported` or `unknown`, with its provider field. No capability is inferred from a model name. A thinking flag does not establish a numeric thinking budget or a list of supported effort values. An unknown field stays available for explicit user configuration; lack of metadata does not prove lack of capability. Changing the endpoint/protocol/model removes previously discovered capabilities for the old selection.

An optional JSON probe sends one synthetic request without source files. Its evidence is `accepted_by_endpoint`, which establishes that one configured request produced valid JSON. It does not establish universal schema enforcement, comprehensive parameter support or financial reasoning accuracy. Remote inference probes obey the saved remote-AI consent policy. Read-only metadata requests need the appropriate network mode and HTTPS for remote endpoints but do not require permission to transmit audit data. Offline mode continues to permit only this computer. A metadata outage preserves earlier facts with their original timestamp and a stale flag rather than reporting them as freshly verified.

The **Settings** page presents a measured CPU/memory recommendation from `recommend_workers(settings)`, including assumptions and warnings. Applying it changes the draft worker count; the user saves it for new work. It does not silently rewrite an active audit's budget, infer a GPU, or claim to benchmark the selected model. The same provider profiles remain available during model selection and supported audit reconfiguration.

Both desktop interfaces expose **Automatically fit evidence to model context when supported** and **Evidence per model request (page bytes)**. Automatic mode measures all starting inventory requests with supported counting APIs and the selected profiles' declared context/input limits before checkpoint identities exist. It can reduce the saved page ceiling; the current template remains complete. New installations enable this preference, while legacy/programmatic settings remain manual. If measurement is unsupported or limits are unknown, the interface reports that the saved page value is the fallback. Counting uses the current audit's network consent and request budget. Later model proposals and repairs are not known during this initial measurement, so their eventual fit is not guaranteed by it.

The manual value is persisted as `planning_page_bytes`, defaults to 11,000, and permits 2,048–22,000 bytes. Smaller pages can help a slower endpoint finish a request sooner while increasing the calls needed to read the complete evidence. Instructions and other context also add to each request, so the byte value is not a token estimate. New audits capture a committed effective layout; resume and model changes retain it and all consumed budgets. Anna can change the automatic preference or manual value for a new audit. See [the compiler contract](template-compiler.md) for supported APIs, exact measurement coverage, lossless fragmentation and checkpoint compatibility.

## Constrained response portability

Planning and repair use exclusive final-answer versus evidence-read alternatives. Every alternative carries its own object fields, required keys and additional-property policy. The provider gateway also distributes common object constraints into required-only alternatives when necessary, preserving the exact JSON contract for grammar-constrained endpoints that otherwise ignore constraints beside `anyOf`. The received result is independently checked locally against the original contract, including alternatives. This addresses an observed real llama.cpp schema compatibility failure; it does not supply an expected audit plan to the model.

Additional executable checks: `test_model_catalog.py` covers live loopback refresh/cache, pagination, explicit metadata mappings, unknown capability handling, stale failure retention and network policy. `test_provider_schema.py` uses an exhaustive key/type truth table plus actual transport interception to verify schema equivalence and exclusive repair retrieval. These are protocol fixtures; actual model-audit acceptance remains separately recorded from them.

Metadata and schema sources: [Gemini model metadata](https://aistudio.google.com/api-reference/models), [Ollama model details](https://docs.ollama.com/api/show), [llama.cpp JSON schema implementation](https://github.com/ggml-org/llama.cpp/blob/b12977/common/json-schema.cpp).
