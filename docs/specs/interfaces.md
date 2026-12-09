# Component interfaces — version 1
All wire values are JSON, money/decimal values represented as strings. No secrets in persisted plans or audit output. Each task is branch-scoped by runner context.

## Inventory
`workbooks.inspect_template(path: str) -> dict` returns path, sha256, sheets [{name,state,cells:[{address,value,formula,style,kind}], merged_ranges, dimensions}], metadata. Cells include stored/format-bearing cells; relevant ranges/blank cells can be added by plan. Reads never mutate original.
`workbooks.write_report(template_path: str, output_path: str, writes: list[dict], annotations: list[dict]|None=None) -> dict` copy-on-write OOXML, each write {sheet,cell,value,kind: value|formula}; preserve unrelated ZIP parts. Verify structural integrity and reject conflicting/invalid writes.
`sources.index_sources(root: str, cache_dir: str, emit=None) -> dict` inventory {root,sha256,files:[{path,sha256,status,error,table_ids}],tables:[{id,path,sheet,columns,row_count,data_path,metadata}],errors:[]}. data_path persistent local rows/parquet/db. No content hardcoded. Cache keyed by hashes.
`sources.iter_records(inventory: dict, table_id: str)` yields {row:int,values:{column:JSON value},evidence:{path,sheet,row,sha256}}. Values preserve identifiers and decimal spellings.

## Audit plan
plan = {version:1, template_sha256:str, scope:{company:str|None,aliases:[],branches:[],period_start:ISO|None,period_end:ISO|None, metadata:{}}, cells:[{sheet,cell,kind:static|blank|output|formula|observation|unresolved,reason,task_id?:str}], tasks:[...], issues:[]}
task = {id:str,sheet:str,target:str,kind:str,depends_on:[id],operation:{...},requirement_refs:[{sheet,cell,text}],timeout_seconds?:number,max_tool_calls?:int}
operation types: aggregate, table, lookup, expression, observation, unresolved.
query fields: table_id; filters:[{field,op:eq|ne|gt|ge|lt|le|in|contains,value}]; scope_fields:{company?:column,branch?:column,date?:column}; aggregate:sum|count|min|max|average; field; columns:[{heading,field?,expression?}]; group_by:[field]; deduplicate:false|true (only explicit); rounding:{places:2,mode:half_even|half_up|down} optional.
expression: safe decimal expression string; named variables map from verified upstream results; references like `Annexure A!B4` resolved by planner into task IDs/variables. Existing Excel formulas preserve text; only supported evaluator forms accepted. observation: text with named result substitutions (never raw unverified AI figures). unresolved: reason + category.

## Execution
`execution.execute_task(task:dict, context:dict) -> dict` with {status:computed|unresolved,value,writes:[{sheet,cell,value,kind}],evidence:dict,reason?,category?}.
`execution.verify_task(task:dict,result:dict,context:dict) -> dict` with {passed:bool,checks:[dict],reason:str}. Independent arithmetic/selection checks, not just another call to execute_task.
context = {inventory,scope,upstream:{task_id:verified_result},template_path,run_dir,settings}; all serializable; paths confined to run.
`expressions.evaluate(expression:str, variables:dict) -> Decimal|bool|str` restricted arithmetic evaluator; safe field refs [Quantity], no eval. Exceptions meaningful.

## Scheduler and ledger
Agent 1 owns exact Ledger/Scheduler APIs, must document final signatures here and notify root promptly. Module-level execute/verify functions must be spawn-picklable for hard deadlines. Each task attempt is subprocess-isolated. Ledger SQLite transactional claim/resume, stable logical identity, attempts <=4 (initial +3), verifier required, verified results immutable under same input fingerprint. Failed dependencies block only descendants. Cancellation is not success. Root wires to above execution functions.

## Desktop-to-engine protocol
Private child process, newline JSON on stdin/stdout; protocol version 1, shared by Windows WPF and Linux/macOS Avalonia. The installed Windows interpreter is `app/engine/python.exe`; POSIX uses `app/engine/runtime/bin/python3.12`. Start the bundled interpreter with `-B -X utf8 -u -m getittaxed host --data-dir <user path>`; development may use `python -m getittaxed ...`.
Request {id:string,method:string,params:object}. Response {id,ok:true,result:object} or {id,ok:false,error:{code,message}}. Events {event:string,run_id?:string,data:object}. Stdout JSON only.
Methods: hello -> {name,version,protocol}; settings.get/save {settings}; models.list/test {profile}; audit.start {template_path,source_path,output_dir,plan_path?}; audit.cancel {run_id}; audit.resume {run_id}; audit.status {run_id}; audit.reconfigure {run_id,settings}; history.list; run.details {run_id}; diagnostics.export {output_path}; updates.check; updates.download; updates.inspect {package_path}; updates.install {package_path}; updates.rollback. Extended model, hardware, secure-store and memory methods below keep protocol version 1.
audit.start returns {run_id}; events progress {message,completed,total}, run.completed {status,output_dir,reports,issues,summary}, run.failed {message}. Start returns immediately; UI remains responsive.

## Settings (version 1)
Core settings fields: `{version:1,network_mode:offline|local|online,allow_remote_ai:false,max_workers:4,worker_selection:manual|automatic,task_timeout_seconds:120,run_timeout_seconds:7200,max_tool_calls:100,max_tokens_per_run:1000000,profiles:[{id,name,protocol:openai_chat|openai_responses|anthropic|gemini|ollama|json_http,base_url,model,api_key?:input-only,has_api_key?:bool,credential_state?:derived,reasoning_effort?:string,thinking_budget?:int,max_output_tokens:8192,temperature?:number,timeout_seconds:120,capabilities:{reasoning_efforts:[],structured_output:false,vision:false},extra_body:{}}],roles:{planner:profile_id,verifier:profile_id,repair:profile_id},model_discovery:{auto_refresh:true,auto_capabilities:true,refresh_minutes:60},updates:{manifest_url:configured_feed,trusted_public_key:'',auto_check:false,auto_download:false}}`. These illustrate core fields; validated declarative adapter/discovery mappings and learning settings are additional versioned contracts.

Credentials are input-only and saved through the native secure store, not returned in settings. `credential_storage`, `has_api_key` and `credential_state` are derived status; they do not alter audit execution fingerprints or persist as model parameters. Windows uses DPAPI, macOS Keychain, Linux a persistent Secret Service collection. Unavailable or locked services fail explicitly. A development-only session store requires an explicit environment request and is rejected by packaged installations. Advanced fields remain user-controlled; unsupported protocols/transport semantics fail. Remote AI requires configured authorization and policy.

`SettingsStore.save(data, *, validate_only=False)` normalizes and validates a candidate without credential/filesystem writes when `validate_only=True`. A fresh interactive store opts into automatic workers; legacy/programmatic manual settings retain their choice. Automatic measurement applies when a new run commits its execution settings, not during resume or an active model switch.

`planning_page_bytes:11000` is a captured whole-number resource setting in the range 2,048–22,000 bytes. It sizes lossless evidence pages for planning and repair; a complete request also contains instructions and other context. Both desktop Runtime settings pages read and write it. Smaller values require more retrieval calls. An absent value in a retained run means the original 11,000-byte layout, and model-routing revisions preserve that layout, accepted checkpoints and spent budgets. Users can select a different value for a new audit. The setting is not a token estimate or an automatic model capability claim.

## Provider availability and Chat completion limits

`ProviderUnavailable` represents a transport, endpoint or configuration condition in which no usable semantic proposal arrived. Planning checkpoints preserve the in-flight attempt and any already checked proposal; resume continues that phase. Every actual outbound request still reserves from the durable call/token budget. Invalid model JSON, an invalid schema, an incorrect interpretation or failed evidence verification are semantic failures, distinct from provider unavailability.

An OpenAI-compatible Chat profile may select `token_limit_parameter: "max_completion_tokens"` or `"max_tokens"`. The gateway sends exactly that field with the profile's `max_output_tokens` limit. It rejects attempts to override either token limit through arbitrary request fields. Other protocols use their own defined output-limit field. No provider or model fallback is implicit.

## Model catalogue and capabilities

`models.catalog {profile?:object,profile_id?:string,refresh?:bool}` resolves a supplied draft or saved profile and returns `{models:[{id,name,capabilities,evidence}],complete,cached,stale?,fetched_at?,expires_epoch?,refresh_error?}`. It follows supported pagination within a request budget; missing IDs or incomplete pages cannot become a complete refresh. Failed refresh can return an explicitly stale earlier complete cache. Cache identity includes endpoint/protocol/model, credential account and declarative mappings without exposing credential values.

`models.capabilities {profile?:object,profile_id?:string,refresh?:bool,probe?:bool}` returns field-level facts and their source, with unknown/unsupported conditions kept explicit. Metadata is the default evidence; an explicit synthetic probe exercises only its stated response behavior. Model names do not establish capabilities or financial quality. Both methods obey saved network policy. UI correlation guards prevent results for an older profile, endpoint, credential or draft revision from replacing current input; automatic discovery does not send an unsaved endpoint/key draft silently.

## Native credentials

`credentials.status {}` returns `{backend,persistent,available,locked,requires_unlock,message}` without requesting a user password. `credentials.unlock {}` invokes the native unlock mechanism and returns refreshed status. The application never receives the OS/keyring password from that UI operation. Linux requires a persistent default Secret Service collection and rejects a session collection. Key absence, locked storage and unavailable storage are different states; failures must not erase the metadata that a saved key exists.

## Hardware and model guidance

`runtime.recommendations {}` returns the existing version-1 worker schema: `{recommended_workers,current_workers,cpu,memory,assumptions,bounds,reasons,warnings,gpu:{status:'not_measured'},platform}`. `platform` contains separately observed native/process/installed identity and emulation state. This fast CPU/RAM advisor is distinct from full GPU discovery.

`hardware.discover {}` calls `discover_hardware(application_data_directory)` and returns `{version:1,measured_at,platform,cpu,memory,storage,gpu,acceleration,warnings,note}`. Byte counts are integers or null, each observation records its source, and acceleration entries set `inference_verified:false`. Storage refers to the actual data volume. Queries are bounded read-only OS/vendor operations; an unavailable telemetry API is not evidence that no device exists.

`models.local.recommendations {}` reads the configured loopback server's actual `/api/tags` and `/api/ps`, then returns ranked candidates, `recommended_model`, hardware observations, estimates, issues/errors, completeness, `manual_override:true` and `settings_changed:false`. `recommend_local_models(models,hardware=None,*,running_models=None)` never downloads/starts/selects a model. Estimates use reported sizes and explicit RAM/individual-GPU reserves; unrelated GPU capacities and unified memory are not added together. Context/KV-cache demand, runtime compatibility and audit quality remain unknown until independently exercised. See [hardware-and-managed-runtimes.md](hardware-and-managed-runtimes.md) for formulas and native API sources.

## Optional managed local runtime

`models.local.status {}` returns endpoint, `startup_timeout_seconds`, admitted runtime metadata, durable job/progress, measured host/recommended runtime platform, actual managed-process state, reachability and returned model inventory. The managed-runtime startup timeout persists in its registry, defaults to 60 seconds and accepts values from 1 to 300 seconds. `models.local.configure {endpoint?,startup_timeout_seconds?}` validates and saves runtime options. Manual startup uses that bounded policy; audit startup takes the minimum of the policy and the audit's actual remaining time. It does not change saved model-request timeouts or replenish any audit budget. `models.local.cancel {}` requests cancellation only of an outstanding provisioning job. `models.local.stop {}` stops the owned runtime. `models.local.use {model}` reasserts the selected installed model/loopback profile and assigns its roles; it does not preserve an edited foreign endpoint merely because a profile ID matches.

The asynchronous methods `models.local.runtime.install {}`, `models.local.runtime.download {url,sha256}`, `models.local.runtime.import {path,sha256?}`, `models.local.start {endpoint?}`, `models.local.pull {model}`, `models.local.import {paths:[GGUF_path,...],model}` and `models.local.delete {model}` return `{job_id,state:'running'}`. Poll status for completed/failed/cancelled/interrupted result. Official runtime install resolves the native asset and its publisher digest; custom runtime downloads require a digest. GGUF import checks its supported container header and independently hashes every selected part before content-addressed transfer and vendor model creation. A local import's self-computed hash records integrity without pretending that an absent expected digest authenticates its publisher.

The parent application owns process lifetime. Provisioning blocks starting/resuming an audit; active/reconfiguring audits block runtime/model mutation. Status/cancel/recommendation reads cannot stop an audit's serving process. Runtime archives are snapshot-hashed and extracted from the same owned handle; native binary identity, member population and helper permissions are checked before activation/start. Offline local inference has no cloud fallback. Model weights and optional runtime executables remain user choices outside application-update payloads.

## Audit routing, private data and portable memory

`audit.status` and `run.details` expose `invocation_active` separately from persisted status. UI ownership decisions bind replies to the captured engine/run/request generation. `audit.reconfigure` validates before pausing, retains successful receipts, original limits, consumed budgets and logical repair counters, and records a sanitized configuration revision. An interrupted settings/credential switch blocks ordinary resume until explicit reapplication; no secret enters the revision history.

Default data roots are `%LOCALAPPDATA%/GetItTaxed`, `~/Library/Application Support/GetItTaxed`, or an absolute `$XDG_DATA_HOME/GetItTaxed` with `~/.local/share/GetItTaxed` fallback. Versioned audit-memory exports carry validated records and content-addressed artifacts between supported installations; imports reset trust to pending. Credentials and native runtime/model executables are excluded from this portability contract. Existing financial execution, company isolation and current-source precedence requirements remain unchanged.

## Six-platform software updates

An installed payload is identified by its immutable `engine/getittaxed/release-platform.txt` and native executable anchors. Accepted identifiers are `win-x64`, `win-arm64`, `linux-x64`, `linux-arm64`, `osx-x64`, `osx-arm64`; host architecture does not override the installed update target.

A combined feed has `{release,signature,releases:{RID:{release,signature},...}}`. Each RID envelope independently signs `{version,platform,download_url,sha256,release_notes}`. The legacy Windows x64 root object signs exactly `{version,download_url,sha256,release_notes}` separately. All six commitments must describe the same version and their exact assets. No foreign-platform fallback is allowed.

`updates.download {}` may resume a matching signed package commitment; final package hash and full inspection remain mandatory. `.gitu` contains canonical signed `manifest.json`, `signature.ed25519`, and exact regular `app/` files. POSIX `executable_files` is signed and controls 0755/0644 extraction; links, unexpected files, special/privileged modes and foreign binaries fail.

`updates.install {package_path}` and `updates.rollback {}` stage a journalled transaction and return the installed `activation_executable` plus `restart_required`. The desktop validates that path, closes its engine, then invokes the independent launcher with `--activate`. POSIX keeps `GetItTaxed`, `bootstrap/launcher.py`, its own CPython and the publisher key outside `app/`; recovery does not import the replacement engine. Initial POSIX baselines must still match original installer commitments. Filesystem ownership locks remain held while the desktop is alive. Health-check failure/interrupted moves restore the previously verified application. Settings, secure credentials, history and memory remain separate.

Desktop automatic checking/downloading uses saved `updates.auto_check` / `auto_download` only while online and idle, at most every six hours. Both start disabled. Activation always requires its separate explicit install/restart action. Native installed GUI, protected-store, runtime/model and update/recovery receipts are independent gates; a headless form or metadata-only test cannot certify them.
