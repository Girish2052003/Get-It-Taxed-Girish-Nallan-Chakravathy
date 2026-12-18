# Component interfaces — version 1
All wire values are JSON, money/decimal values represented as strings. No secrets in persisted plans or audit output. Each task is branch-scoped by runner context.

## Everyday learning extension

These methods use the existing private engine connection and local namespace.
See [the nine-workstream contract](everyday-learning-0.5.0.md) for admission,
evidence and lifecycle rules.

| Request | Purpose and boundary |
|---|---|
| `intelligence.behavior.record {event,company?,expected_scope?}` | Admit a schema-checked permitted interaction only with behavior consent. |
| `intelligence.behavior.record_batch {events,company?,expected_scope?}` | Atomically admit at most 64 events; repeated IDs are deduplicated and stale scopes rejected. |
| `intelligence.behavior.activity {idle_ms}` | Update app-idle scheduling without persisting user input content. |
| `intelligence.behavior.recommendations {page,actions,company?,expected_scope?,context?}` | Rank offered known page actions and return evaluated preference hints or explicit cold-start state. |
| `intelligence.behavior.preferences {page,company?,expected_scope?,setting?,candidate_tokens?}` | Return hints for a permitted setting or offered model hashes; never apply settings. |
| `intelligence.behavior.forget {company?,expected_scope?}` | Remove the scope's behavior and derived preference state; retain independent audit evidence. |
| `intelligence.background.status {company?}` | Read scoped durable work and current defer/resource/startup diagnostics. |
| `intelligence.background.cancel {job_id,company?}` | Cancel eligible scoped work without treating it as completed. |
| `intelligence.compact {company?}` | Reclaim unused scoped state while preserving live/pinned evidence and replay protection. |
| `corrections.submit {run_id,report_path,category,reason,edited_path?}` | Capture a private pending report proposal; financial values are not learned. |
| `corrections.list {run_id?}` / `corrections.get {id}` | Read reviews in the current namespace, including the selected follow-up audit. |
| `corrections.investigate {id}` | Start a distinct ordinary audit with committed, scoped, unverified method guidance. |
| `corrections.approve {id,verified_run_id?,report_path?,confirmed:true}` | Independently revalidate the investigation and explicit method approval. |
| `corrections.reject {id,reason?}` | Reject a proposal or revoke its approved derived knowledge. |
| `intelligence.provisioning.recommendations {}` / `.status {}` | Show registry-derived groups, current runtime/hardware and durable operation state without network access. |
| `intelligence.provisioning.discover {consent:true,url?}` | Explicitly fetch this version's compatible published catalogue, without downloading library code. |
| `intelligence.provisioning.configure {sources}` | Save an explicitly selected bounded catalogue with registry/platform/checksum metadata. |
| `intelligence.provisioning.install {source_id,consent:true}` | Download and admit the selected compatible published pack. |
| `intelligence.provisioning.download {url,sha256,consent:true}` | Authorized HTTPS pack download with a required expected digest. |
| `intelligence.provisioning.import {path,sha256?,consent:true}` | Admit a chosen local pack offline with existing file/runtime checks. |
| `intelligence.provisioning.asset {algorithm_id,path,sha256?,consent:true}` | Fingerprint and register chosen safe local model files. |
| `intelligence.provisioning.remove {pack_id,consent:true}` / `.cancel {}` | Explicit pack removal or bounded cancellation of pending work. |

Provisioning operations return a job identity; status distinguishes completion,
failure, cancellation and interruption. Privacy switches and lightweight behavior
requests remain available during an audit. Report-review mutation, namespace
changes, library mutation and execution-setting changes retain exclusive idle
ownership. A correction investigation takes normal audit ownership before that
reservation is released. Model text never becomes a desktop command.

## Inventory
`workbooks.inspect_template(path: str) -> dict` returns path, sha256, sheets [{name,state,cells:[{address,value,formula,style,kind}], merged_ranges, dimensions}], metadata. Cells include stored/format-bearing cells; relevant ranges/blank cells can be added by plan. Reads never mutate original.
`workbooks.write_report(template_path: str, output_path: str, writes: list[dict], annotations: list[dict]|None=None) -> dict` copy-on-write OOXML, each write {sheet,cell,value,kind: value|formula}; preserve unrelated ZIP parts. Verify structural integrity and reject conflicting/invalid writes.
`sources.index_sources(root: str, cache_dir: str, emit=None) -> dict` inventory {root,sha256,files:[{path,sha256,status,error,table_ids}],tables:[{id,path,sheet,columns,row_count,data_path,metadata}],errors:[]}. data_path persistent local rows/parquet/db. No content hardcoded. Cache keyed by hashes.
`sources.iter_records(inventory: dict, table_id: str)` yields {row:int,values:{column:JSON value},evidence:{path,sheet,row,sha256}}. Values preserve identifiers and decimal spellings.

Source extraction version `v18` inventories declared OOXML computation dependencies,
including array/data-table result ranges, native-table calculated columns/totals,
pivot output ranges and query-owned tables. Stored cached values in affected
placements are unavailable evidence; preserving their workbook parts does not
execute their calculation. Ordinary constants outside those placements remain
available. A present but unused macro or ordinary hyperlink alone does not make
all source values unavailable.

Ordinary grids retain every undeclared inferred heading and its earlier populated
preamble in the physical record population. Text labels may provide descriptive
field aliases, but their appearance or a following numeric row does not authorize
excluding them. The initial candidate is `ambiguous_header`; retained preamble
rows are `ambiguous_section`. A source/family leaf can declare `header` with
`mode: record|header`, the exact physical row and all occupied cells, plus the
original template requirement. Each explicitly bound preamble row has its own
mode. Only those exact rows are admitted or excluded; repeated later rows keep
their existing ambiguity. Families may supply bounded alternative layouts, with
exactly one full physical match required for each member. Citation and cell
matching establish provenance, while ordinary semantic review remains responsible
for interpreting the instruction. See [source-header-decisions.md](source-header-decisions.md).

Native Excel Table declarations retain their explicit header and totals contract;
intrinsically named-record formats have no inferred heading row. Missing declared
computation rows and refresh-owned populations remain symbolic unresolved ranges
rather than invented cached records. The reader includes streamed named JSON
arrays and the bounded ordinary-grid XLSB adapter.

`sources.verify_inventory_integrity(inventory, *, require_current_reader=False)`
retains historical integrity/readback behavior by default. New audit execution
and publication pass `require_current_reader=True`. Intact retained extractions
whose old reader could have trusted newly recognized computed values or omitted
possible source records at an inferred header boundary raise
`SourceCompatibilityError`, with category `source_contract_incompatible` and
recorded/current reader versions, source path and dependency details. The service
records `waiting` before financial dispatch or publication, retaining existing
receipts, hashes and attempts. A new audit captures the editable current inputs;
the guard does not silently rewrite an old audit's evidence or reset its budget.
The header check uses captured non-native header/preamble metadata to identify
an inferred exclusion; a text-to-number transition does not establish that the
omitted row was structural. Readable versionless historical indexes receive the
same execution guard. Explicit native headers, intrinsically named records and
older populations that retained their candidate rows remain eligible after the
normal integrity and computation checks. A version label alone does not determine
whether the population is compatible.

Current-reader admission also streams retained OOXML literal text for changed
ST_Xstring identities. A changed inline string, referenced shared string or
nonformula text-result cell requires a new capture; unused shared entries,
already unavailable formula caches and unchanged rich-text runs remain usable.
The original old raw-text inventory and source bytes remain readable and intact.

Fresh inferred summary, section and repeated-heading clues also remain ambiguous
physical candidates. The metadata-only whole-catalog population guard raises
`SourcePopulationIncompatible`, category `source_population_incompatible`, for
proven old inferred exclusions before task attempts or receipt reuse. It includes
omitted non-native heading/preamble rows and older inferred summary, section and
repeated-heading exclusions. Native declared totals and safe old named-record
populations retain their contracts. The guard preserves historical reads and
requires a fresh audit from current original sources without reindexing an old
run, changing its counters or refunding spent budgets. The `v18` cache namespace
prevents fresh extraction from reusing an earlier population contract. Existing
cited physical detail identifiers still govern positive inclusion, blank-key
exclusion and promotion of section context; a header declaration does not relax
those separate controls.

## Audit plan
plan = {version:1, template_sha256:str, scope:{company:str|None,aliases:[],branches:[],period_start:ISO|None,period_end:ISO|None, metadata:{}}, cells:[{sheet,cell,kind:static|blank|output|formula|observation|unresolved,reason,task_id?:str}], tasks:[...], issues:[]}
task = {id:str,sheet:str,target:str,kind:str,depends_on:[id],operation:{...},requirement_refs:[{sheet,cell,text}],timeout_seconds?:number,max_tool_calls?:int}
operation types: aggregate, table, lookup, expression, observation, unresolved.
query fields: table_id; filters:[{field,op:eq|ne|gt|ge|lt|le|in|contains,value}]; scope_fields:{company?:column,branch?:column,date?:column}; aggregate:sum|count|min|max|average; field; columns:[{heading,field?,expression?}]; group_by:[field]; deduplicate:false|true (only explicit); rounding:{places:2,mode:half_even|half_up|down} optional.
Tabular operations may use `column_offsets:[0,1,3]` for physical columns relative to their target; omitted offsets retain contiguous placement. Offsets begin at zero and strictly increase, with one offset per projected/grouped output. Independent `output_columns[].column_offset` values require exact current heading citations; complete unique aligned heading rows can supply them automatically. `contracts.query_output_offsets(op)` returns the actual selected offsets, while `query_output_width(op)` returns their physical span. Ownership, static-input exclusion, repair invariants and formula dependencies use selected offsets so spacers remain separate.
Instead of `table_id`, a query may supply a finite `relation` tree. Source/family, union and typed joins can contain `group:{type,input,group_by,measures,filters?,where?,deduplicate?,deduplicate_by?,rounding?,date_format?,partial_measure_contract?}` and `project:{type,input,columns,rounding?,filters?,where?,deduplicate?,deduplicate_by?,date_format?,field_availability_contract?}` nodes. Group measures are `sum,count,count_nonblank,count_distinct,min,max,average,single`; `single` requires all observed values to agree. Project expressions use the preceding node's fields and checked operation constants. Nested filters and expressions retain current-template grounding, source coverage, exact arithmetic and independent reconstruction. See [relational-api.md](relational-api.md) for the base relation/provenance contracts; the additive v0.6 availability and calendar contracts below are validated by the same relation schema.
expression: safe decimal expression string; named variables map from verified upstream results; references like `Annexure A!B4` resolved by planner into task IDs/variables. Existing Excel formulas preserve text; only supported evaluator forms accepted. observation: text with named result substitutions (never raw unverified AI figures). unresolved: reason + category.

### Typed selection and forward calendar fields

`where` is a bounded tree of `{all:[...]}`, `{any:[...]}` or `{not:...}` with typed
filter leaves. It admits at most 512 nodes, depth 32, and 128 children per
all/any gate. Every branch is independently reconstructed. A required predicate
under OR is entailed only when every admitted branch enforces it. Existing
`filters` remain a mandatory conjunction; group/project stages use the same
selection contracts before their own transform.

A leaf may use `{field,op,value_field,value_type}` for `eq/ne/gt/ge/lt/le` with
`value_type: exact|text|decimal|date`. `value_field` is exclusive with a literal
`value`. Both physical operands, comparator and type require original current
wording and source lineage. Numeric units must agree. Text identifiers retain
leading zeros. `{field,op:is_blank|is_not_blank}` contains no value member;
unavailable formulas or unmatched joins are not observed blanks.

A date leaf may instead include `field_offset`:

```json
{"field":"Held date","op":"le","value_type":"date",
 "value":{"base":"period_end","months":0},
 "field_offset":{"months":1,"month_end":"preserve"}}
```

The field is shifted **forward**, then compared with the reporting bound.
`field_offset` is exactly `{months:N,month_end:clamp|preserve}` or `{days:N}`;
N is a nonnegative integer bounded at 120000 months or 3650000 days. It is
exclusive with `value_field`, admits only the six comparison operators and
requires date type. `clamp` preserves the day when possible; `preserve` also
preserves an observed month-end (February end to March end). Execution and the
verifier implement the calendar arithmetic independently. Overflow is unresolved.

Current wording such as `age of [Held date] as of period end at least one month
preserving month ends` grounds the duration, reversed date comparator, bound and
policy. The compiler also excludes starts after that reporting bound. Plain
calendar-month wording records `clamp`; preserve requires explicit positive
authority. Attached negation or contrary policies cannot authorize a fragment
of a proposed rule. An independent required predicate retains the exact offset
and policy when checking population entailment. The existing relative-bound
`{base,months,end_of_month?}` and exclusive `{base,days}` forms remain distinct
from this offset of an observed source field.

### Grouped expression and consensus operands

A group measure is normally `{heading,aggregate,field}` (row `count` has no
field). A numeric `sum/min/max/average` may use an exclusive `expression` operand
instead of `field`. Variables must be fields of the immediate input relation.
Expressions admit numeric operands and the existing arithmetic grammar with
`ABS, ROUND, ROUNDUP, ROUNDDOWN, TRUNC, INT, CEILING, FLOOR, SUM, MIN, MAX`.
String functions, source-code execution and implicit constants are not admitted.
All literal numbers retain exact current-template grounding and source operands
participate in complete-population coverage and lineage.

Each row expression is evaluated exactly through the existing independent
arithmetic paths. Aggregate rounding is applied once after reduction. Row
rounding requires an explicit current `ROUND` call. Unsupported/nonterminating
row arithmetic without such a rule remains a whole-task failure.

`single` may specify `value_type`; its default agreement is exact. Only a text
single measure may add `comparison:case_whitespace`. Positive current clauses
must name the field or output: `normalize case and whitespace for Manufacturer`,
or `Manufacturer references must agree after case and whitespace normalization`.
Negation or an exact-agreement contradiction rejects that normalization. The
reduction returns the first observed literal and retains every corroborating
source row; it does not choose a majority, supplier substitute or fuzzy match.

## Execution
`execution.execute_task(task:dict, context:dict) -> dict` with {status:computed|partial|unresolved,value,writes:[{sheet,cell,value,kind}],evidence:dict,reason?,category?}.
`execution.verify_task(task:dict,result:dict,context:dict) -> dict` with {passed:bool,checks:[dict],reason:str}. Independent arithmetic/selection checks, not just another call to execute_task.
context = {inventory,scope,upstream:{task_id:verified_result},template_path,run_dir,settings}; all serializable; paths confined to run.
`expressions.evaluate(expression:str, variables:dict) -> Decimal|bool|str` restricted arithmetic evaluator; safe field refs [Quantity], no eval. Exceptions meaningful.

### Explicit partial final table projection

A top-level `table` operation may opt into `partial_output_contract:1`. Absent
this flag, the existing whole-task behavior is unchanged. An unavailable final
column has exactly `{heading,unresolved:{category,reason,requested_expression,
required_fields}}`, where the category is `missing`, `ambiguous`, or
`unsupported`. The original requested expression/field must appear in an exact
checked original task citation. It is descriptive evidence, never executable
authority. Bound columns retain their existing field/expression definitions.

Partial projection requires a completely admitted source inventory and a fully
proved row population, relation, selection and ordering. Missing scope, filters,
join/cardinality dependencies, group identities, or ordered keys withhold the
whole table. Ordinary group measures remain atomic; only the explicit grouped
availability extension below can carry an unknown measure to the final table.
Unavailable final operands, a zero denominator in a final
expression, or an explicitly cited final `NA()` availability rule can become
cell-level unknowns. The latter requires the exact expression in a checked
original template citation and accepts only the evaluator's canonical explicit
`NA()` result; an arbitrary `#N/A` error is not equivalent. For example, an
originally requested `IF` can withhold a payment after its stated cutoff while
retaining known liability. No statutory deadline or payment rule is inferred.
General grammar, arithmetic limits,
rounding and nonterminating decimal failures remain whole-task failures. Both
arithmetic paths reconstruct these decisions independently.

#### Observed numeric presentation

For terminal observed listings with direct numeric fields, the engine can
publish an otherwise withheld long XML literal as its unique fixed-scale
decimal when both spellings encode the identical normal binary64 number.
The proof requires an original numeric cell, a resolved fixed source style,
a matching snapshot and a compatible unscaled destination. Text, formulas,
expressions and genuinely different hidden digits cannot use this rule.
Standalone exact-text presentation retains priority. The projection leaves
selection, arithmetic and destination styles unchanged.

The verifier reconstructs each `observed_decimal_equivalence` entry using
integer quotient and remainder checks. The receipt includes the source cell,
hash, XML literal, common binary rational, fixed decimal and output style.
Saved-report verification compares the complete numeric value even when an
accounting style displays fewer places. Run
`PYTHONPATH=engine python -m unittest engine.tests.test_observed_precision`.

#### Availability through relation stages

A `group` below an explicit partial final table may set
`partial_measure_contract:1`. All input rows, selection and group keys must be
proved. Missing/ambiguous/unsupported raw numeric operands can withhold one
measure for that group, and conflicting `single` values can withhold its
consensus. Known sibling measures and other groups remain available. Numeric
expression operands receive the same raw-input preflight; arithmetic/rounding
errors after preflight remain atomic. An unknown prior grouped measure cannot
feed another aggregate. Unknowns used in filters, order keys, duplicate keys or
join/group identity still withhold the entire task.

A `project` below an explicit partial final table may set
`field_availability_contract:1`. Pure field pass-through preserves genuine
observed blanks and source-unavailable provenance without calculating a value.
Missing/formula-unavailable/unmatched-join fields stay unavailable when consumed
later. Expressions remain strict intermediate calculations; this flag cannot
turn their failure into a partial calculation. The compiler emits these flags
only inside a top-level `table` with `partial_output_contract:1`; schema validation
rejects them outside that boundary.

Group receipts include the complete partition positions, known measure values
and `unavailable_measures` category/reason/required-field records. Project receipts
preserve the mapped unavailable records alongside the same physical provenance.
Independent reconstruction checks both, including reason and lineage tampering.
No stage availability marker is a zero, known blank, complete result or verified
upstream value. Only final publication may withhold the affected output cells.

A partial result carries `status:"partial"`, `partial_output_contract:1`, known
`writes` only, and the complete rectangular `value` matrix. Every unknown matrix
position is an explicit `{unresolved:{...}}` object, never a blank or zero.
`unresolved_cells` identifies the exact physical sheet/cell, row/column index,
heading, category/reason, original requested expression, required fields, source
row identity and lineage digest. Verification reconstructs the exact known
writes, ordered unknown positions, reasons, lineage and full population evidence.
Its successful subset check additionally returns `fully_verified:false` and
`partial_output_contract:1`; `contracts.valid_result` never accepts it.

The scheduler returns partial receipts under `partial_results`, separate from
fully verified `results`. Ledger state `partial` is terminal for that attempt,
with immutable history in `audit_partial_receipts`. Unavailable evidence does
not consume repair attempts repeatedly. Resume re-verifies the same captured
inputs without executing, claiming another attempt, rewriting the receipt or
refunding budgets. Actual later gate rejection uses the existing bounded
revocation/repair mechanism. A partial task supplies no upstream values; its
dependent tasks remain blocked. It cannot establish successful financial
learning or verified audit completion.

Publication retains exact requested headings, offsets and cell ownership,
writes only independently accepted known values, and clears/annotates the exact
unknown cells as unresolved. Original formulas retain their text without a
certified cache. Unknown dropdown outputs are not claimed valid selections.
Incomplete requirement discovery still withholds every output. Cell ledger and
evidence links use `tasks.partial_results.<id>.evidence`; the report and evidence
index remain explicitly partial.

## Scheduler and ledger
Agent 1 owns exact Ledger/Scheduler APIs, must document final signatures here and notify root promptly. Module-level execute/verify functions must be spawn-picklable for hard deadlines. Each task attempt is subprocess-isolated. Ledger SQLite transactional claim/resume, stable logical identity, attempts <=4 (initial +3), verifier required, verified results immutable under same input fingerprint. Failed dependencies block only descendants. Cancellation is not success. Root wires to above execution functions.

## Desktop-to-engine protocol
Private child process, newline JSON on stdin/stdout; protocol version 1, shared by Windows WPF and Linux/macOS Avalonia. The installed Windows interpreter is `app/engine/python.exe`; POSIX uses `app/engine/runtime/bin/python3.12`. Start the bundled interpreter with `-B -X utf8 -u -m getittaxed host --data-dir <user path>`; development may use `python -m getittaxed ...`.
Request {id:string,method:string,params:object}. Response {id,ok:true,result:object} or {id,ok:false,error:{code,message}}. Events {event:string,run_id?:string,data:object}. Stdout JSON only.
Methods: hello -> {name,version,protocol}; settings.get/save {settings}; models.list/test {profile}; audit.start {template_path,source_path,output_dir,plan_path?}; audit.cancel {run_id}; audit.resume {run_id}; audit.status {run_id}; audit.configuration {run_id}; audit.reconfigure {run_id,settings}; history.list; run.details {run_id}; diagnostics.export {output_path}; updates.check; updates.download; updates.inspect {package_path}; updates.install {package_path}; updates.rollback. Extended model, hardware, secure-store and memory methods below keep protocol version 1.
audit.start returns {run_id}; events progress {message,completed,total}, run.completed {status,output_dir,reports,issues,summary}, run.failed {message}. Start returns immediately; UI remains responsive.

## Settings (version 1)
Core settings fields: `{version:1,network_mode:offline|local|online,allow_remote_ai:false,max_workers:4,worker_selection:manual|automatic,task_timeout_seconds:120,run_timeout_seconds:7200,max_tool_calls:100,max_tokens_per_run:1000000,profiles:[{id,name,protocol:openai_chat|openai_responses|anthropic|gemini|ollama|json_http,base_url,model,api_key?:input-only,has_api_key?:bool,credential_state?:derived,reasoning_effort?:string,thinking_budget?:int,max_output_tokens:8192,temperature?:number,timeout_seconds:120,capabilities:{reasoning_efforts:[],structured_output:false,vision:false},extra_body:{}}],roles:{planner:profile_id,verifier:profile_id,repair:profile_id},model_discovery:{auto_refresh:true,auto_capabilities:true,refresh_minutes:60},updates:{manifest_url:configured_feed,trusted_public_key:'',auto_check:false,auto_download:false}}`. These illustrate core fields; validated declarative adapter/discovery mappings and learning settings are additional versioned contracts.

Credentials are input-only and saved through the native secure store, not returned in settings. `credential_storage`, `has_api_key` and `credential_state` are derived status; they do not alter audit execution fingerprints or persist as model parameters. Windows uses DPAPI, macOS Keychain, Linux a persistent Secret Service collection. Unavailable or locked services fail explicitly. A development-only session store requires an explicit environment request and is rejected by packaged installations. Advanced fields remain user-controlled; unsupported protocols/transport semantics fail. Remote AI requires configured authorization and policy.

`SettingsStore.save(data, *, validate_only=False)` normalizes and validates a candidate without credential/filesystem writes when `validate_only=True`. A fresh interactive store opts into automatic workers; legacy/programmatic manual settings retain their choice. Automatic measurement applies when a new run commits its execution settings, not during resume or an active model switch.

`planning_page_bytes:11000` is a captured whole-number resource setting in the range 2,048–65,536 bytes. It sizes lossless evidence pages for planning and repair; a complete request also contains instructions and other context. Both desktop Runtime settings pages read and write it. Smaller values require more retrieval calls. An absent value in a retained run means the original 11,000-byte layout, and model-routing revisions preserve that layout, accepted checkpoints and spent budgets. Users can select a different value for a new audit. The setting is not a token estimate or an automatic model capability claim.

`planning_page_selection:manual|automatic` defaults to manual for legacy/programmatic settings; a fresh interactive installation chooses automatic. Before the first planning identity, automatic mode measures every initial planner/blind-inventory request using supported provider input-count APIs and declared context/input limits, with the selected maximum output reserved. It reduces the page ceiling if needed, or explicitly retains the manual fallback when measurement is unknown. A known impossible fit pauses planning. Counts use normal AI consent and the existing durable request/token budget. The chosen value and count evidence are stored in `planning-page-selection.json`, whose SHA-256 is bound into `input-commitment.json`; `audit.status`, `run.details` and the output manifest expose `planning_selection`. Resume/model changes reuse that committed layout without recounted requests or reset attempts. The original user settings/history remain intact, and legacy checkpoints retain their original layout. This preflight does not certify unknown future proposal/repair sizes or financial-model quality.

## Provider availability and Chat completion limits

`ProviderUnavailable` represents a transport, endpoint or configuration condition in which no usable semantic proposal arrived. Planning checkpoints preserve the in-flight attempt and any already checked proposal; resume continues that phase. Every actual outbound request still reserves from the durable call/token budget. Invalid model JSON, an invalid schema, an incorrect interpretation or failed evidence verification are semantic failures, distinct from provider unavailability.

A retained planning fingerprint mismatch is separately reported as a `waiting`
run with issue category `planning_contract_incompatible`, containing the
checkpoint identity and retained/current request fingerprints. It preserves the
old checkpoint without migration and prevents fallback plan creation, financial
repairs and report publication. A different application contract is not a failed
financial interpretation; source/template hashes alone cannot authorize reuse
of an old semantic approval under a new request contract.

`planning_budget_insufficient` is a separate waiting issue with the minimum remaining inventory calls, remaining/used durable calls, and the unchanged configured limit. This lower bound accounts for completed checkpoints and retained proposals; it excludes later retrieval, task planning and repairs. Lossless inventory batching fits complete native initial-request envelopes below the engine limit before any provider call. An inadequate budget does not spend a call, reset checkpoints or silently increase the limit.

`model_budget_exhausted` means a call or token reservation was denied before sending that request. It is a resource pause with safe quota counts, not a rejected semantic proposal. Checkpoints retain already-sent attempts and pending reviews/retrievals; only a newly reserved logical attempt proven to have sent zero requests can remain uncharged. Run quotas and prior charges never reset on resume.

An OpenAI-compatible Chat profile may select `token_limit_parameter: "max_completion_tokens"` or `"max_tokens"`. The gateway sends exactly that field with the profile's `max_output_tokens` limit. It rejects attempts to override either token limit through arbitrary request fields. Other protocols use their own defined output-limit field. No provider or model fallback is implicit.

### Complete responses and interrupted transfers

Audit requests ask for a single JSON answer. HTTP byte chunks can split a UTF-8 character. The engine reads the bounded body to completion before accepting any proposal. A broken transport, an event stream, an extra JSON envelope or an incomplete envelope leaves the charged request without an accepted result. The application does not implement incremental SSE execution.

The native response adapters validate the complete list of answer blocks. A valid JSON prefix cannot conceal an unfinished message, refusal, tool action, malformed part or conflicting additional candidate. Recognized reasoning blocks are separate from the proposed text. Text parts are assembled before JSON and schema checks. A clean stop followed by malformed proposal data uses the ordinary bounded repair policy. An explicit interruption pauses the attempt with the original budget. Custom JSON mappings continue to use their declared response path.

The tests in `test_provider_response_boundaries.py` exercise complete and interrupted byte streams, malformed suffixes and contradictory native content with controlled endpoints. These tests make no claim about model accuracy on live financial work.

## Model catalogue and capabilities

`models.catalog {profile?:object,profile_id?:string,refresh?:bool}` resolves a supplied draft or saved profile and returns `{models:[{id,name,capabilities,evidence}],complete,cached,stale?,fetched_at?,expires_epoch?,refresh_error?}`. It follows supported pagination within a request budget; missing IDs or incomplete pages cannot become a complete refresh. Failed refresh can return an explicitly stale earlier complete cache. Cache identity includes endpoint/protocol/model, credential account and declarative mappings without exposing credential values.

`models.capabilities {profile?:object,profile_id?:string,refresh?:bool,probe?:bool}` returns field-level facts and their source, with unknown/unsupported conditions kept explicit. Metadata is the default evidence; an explicit synthetic probe exercises only its stated response behavior. Model names do not establish capabilities or financial quality. Both methods obey saved network policy. UI correlation guards prevent results for an older profile, endpoint, credential or draft revision from replacing current input; automatic discovery does not send an unsaved endpoint/key draft silently.

## Native credentials

`credentials.status {}` returns `{backend,persistent,available,locked,requires_unlock,message}` without requesting a user password. `credentials.unlock {}` invokes the native unlock mechanism and returns refreshed status. The application never receives the OS/keyring password from that UI operation. Linux requires a persistent default Secret Service collection and rejects a session collection. Key absence, locked storage and unavailable storage are different states; failures must not erase the metadata that a saved key exists.

## Hardware and model guidance

`runtime.recommendations {}` returns the existing version-1 worker schema: `{recommended_workers,current_workers,cpu,memory,assumptions,bounds,reasons,warnings,gpu:{status:'not_measured'},platform}`. `platform` contains separately observed native/process/installed identity and emulation state. Linux reports the visible kernel and executable ABI with `emulated: null`. A translation layer can present matching kernel and process identities. This fast CPU/RAM advisor is distinct from full GPU discovery.

`hardware.discover {}` calls `discover_hardware(application_data_directory)` and returns `{version:1,measured_at,platform,cpu,memory,storage,gpu,acceleration,warnings,note}`. Byte counts are integers or null, each observation records its source, and acceleration entries set `inference_verified:false`. Storage refers to the actual data volume. Queries are bounded read-only OS/vendor operations; an unavailable telemetry API is not evidence that no device exists.

`models.local.recommendations {}` reads the configured loopback server's actual `/api/tags` and `/api/ps`, then returns ranked candidates, `recommended_model`, hardware observations, estimates, issues/errors, completeness, `manual_override:true` and `settings_changed:false`. `recommend_local_models(models,hardware=None,*,running_models=None)` never downloads/starts/selects a model. Estimates use reported sizes and explicit RAM/individual-GPU reserves; unrelated GPU capacities and unified memory are not added together. Context/KV-cache demand, runtime compatibility and audit quality remain unknown until independently exercised. See [hardware-and-managed-runtimes.md](hardware-and-managed-runtimes.md) for formulas and native API sources.

## Optional managed local runtime

`models.local.status {}` returns endpoint, `startup_timeout_seconds`, admitted runtime metadata, durable job/progress, measured host/recommended runtime platform, actual managed-process state, reachability and returned model inventory. The managed-runtime startup timeout persists in its registry, defaults to 60 seconds and accepts values from 1 to 300 seconds. `models.local.configure {endpoint?,startup_timeout_seconds?}` validates and saves runtime options. Manual startup uses that bounded policy; audit startup takes the minimum of the policy and the audit's actual remaining time. It does not change saved model-request timeouts or replenish any audit budget. `models.local.cancel {}` requests cancellation only of an outstanding provisioning job. `models.local.stop {}` stops the owned runtime. `models.local.use {model}` reasserts the selected installed model/loopback profile and assigns its roles; it does not preserve an edited foreign endpoint merely because a profile ID matches.

The asynchronous methods `models.local.runtime.install {}`, `models.local.runtime.download {url,sha256}`, `models.local.runtime.import {path,sha256?}`, `models.local.start {endpoint?}`, `models.local.pull {model}`, `models.local.import {paths:[GGUF_path,...],model}` and `models.local.delete {model}` return `{job_id,state:'running'}`. Poll status for completed/failed/cancelled/interrupted result. Official runtime install resolves the native asset and its publisher digest; custom runtime downloads require a digest. GGUF import checks its supported container header and independently hashes every selected part before content-addressed transfer and vendor model creation. A local import's self-computed hash records integrity without pretending that an absent expected digest authenticates its publisher.

The parent application owns process lifetime. Provisioning blocks starting/resuming an audit; active/reconfiguring audits block runtime/model mutation. Status/cancel/recommendation reads cannot stop an audit's serving process. Runtime archives are snapshot-hashed and extracted from the same owned handle; native binary identity, member population and helper permissions are checked before activation/start. Offline local inference has no cloud fallback. Model weights and optional runtime executables remain user choices outside application-update payloads.

## Audit routing, private data and portable memory

`audit.status` and `run.details` expose `invocation_active` separately from persisted status. UI ownership decisions bind replies to the captured engine/run/request generation. `audit.configuration {run_id}` returns that run's captured, sanitized `settings`, `run_id`, `status`, `invocation_active`, `configuration_update_pending`, and any `checkpoint_error`. It does not read credential values, invoke secure-store unlock, recalculate defaults or hardware recommendations, or mutate the run. API keys remain input-only.

`audit.reconfigure` accepts a currently running audit or an explicitly selected retained audit in `waiting`, `cancelled`, `interrupted`, `failed`, or `partial` state. It validates before pausing, retains successful receipts, original limits, consumed budgets, input commitments and logical repair counters, and records a sanitized configuration revision before resuming the same run. Another active audit, a recorded supervisor failure or an invalid history prevents the change. An interrupted settings/credential switch blocks ordinary resume until explicit reapplication; no secret enters the revision history.

Both desktop applications provide an explicit **Apply models and resume retained audit** action. It reads the selected run's captured configuration and replaces only model profiles, role assignments, network authorization and model-discovery settings with the current draft. The engine saves those routing fields onto the existing global configuration, preserving separately saved resource and maintenance preferences for future audits. The retained run's own revision keeps its original limits, including after an interrupted switch and explicit recovery. Ordinary **Save settings** while idle does not start or resume an audit. These actions remain separate from starting a new audit with new inputs and resource settings.

Default data roots are `%LOCALAPPDATA%/GetItTaxed`, `~/Library/Application Support/GetItTaxed`, or an absolute `$XDG_DATA_HOME/GetItTaxed` with `~/.local/share/GetItTaxed` fallback. Versioned audit-memory exports carry validated records and content-addressed artifacts between supported installations; imports reset trust to pending. Credentials and native runtime/model executables are excluded from this portability contract. Existing financial execution, company isolation and current-source precedence requirements remain unchanged.

`memory.import_history {company,report_paths,template_path?,source_path?,title?}` retains the actual supplied historical files with pending trust. The original historical master and SOURCE are independently optional. New entries expose `historical_context:{template:provided|not_provided,source:provided|not_provided}`; absent inputs have no fabricated commitments, counts or source mappings. Report-only imports propose answer-free formula grammar and finite unclassified text-style candidates. Missing-context limits remain in approved hints and exported/imported or deidentified methods. Approval does not establish financial correctness or a same-period baseline. See [audit-memory.md](audit-memory.md) for all lifecycle methods and trust checks.

## Platform-specific software updates

An installed payload is identified by its signed-package `engine/getittaxed/release-platform.txt` and matching native executable anchors. Accepted identifiers are `win-x86`, `win-x64`, `win-arm64`, `linux-x64`, `linux-arm64`, `osx-x64`, `osx-arm64`; host architecture does not override the installed update target. The `linux-arm32` identity is additionally recognized for a preparation-only build recipe, and is excluded from current publisher feed construction until its own release requirements are established. This identifies the installed application binaries, not a fixed model, provider or user setting. Historical x86 receipts distinguish a 32-bit OS from a 32-bit process on x64 Windows. Version 0.9.0 ships only Windows x64 and ARM64.

A combined feed has `{release,signature,releases:{RID:{release,signature},...}}`. Each RID envelope independently signs `{version,platform,download_url,sha256,release_notes}`. The legacy Windows x64 root object signs exactly `{version,download_url,sha256,release_notes}` separately. All platform commitments must describe the same version and their exact assets. Historical releases from 0.4.0 through 0.8.3 use the platform list for their version. The 0.9.0 feed includes only win-x64 and win-arm64 plus the separate legacy x64 envelope. Historical 0.3.0 verification requires its exact original six-envelope population, including Apple. The version determines the expected population; omitted metadata cannot select a weaker legacy check. Older root-only 0.1.0/0.2.0 Windows metadata remains verifiable. No foreign-platform fallback is allowed, and no GitHub release immutability setting is required.

`updates.download {}` may resume a matching signed package commitment; final package hash and full inspection remain mandatory. `.gitu` contains canonical signed `manifest.json`, `signature.ed25519`, and exact regular `app/` files. POSIX `executable_files` is signed and controls 0755/0644 extraction; links, unexpected files, special/privileged modes and foreign binaries fail.

`updates.install {package_path}` and `updates.rollback {}` stage a journalled transaction and return the installed `activation_executable` plus `restart_required`. The desktop validates that path, closes its engine, then invokes the independent launcher with `--activate`. POSIX keeps `GetItTaxed`, `bootstrap/launcher.py`, its own CPython and the publisher key outside `app/`; recovery does not import the replacement engine. Initial POSIX baselines must still match original installer commitments. Filesystem ownership locks remain held while the desktop is alive. Health-check failure/interrupted moves restore the previously verified application. Settings, secure credentials, history and memory remain separate.

For the corrected Windows 0.9.0 desktop, the [publisher update policy](automatic-updates.md) supersedes legacy optional settings. The built-in channel uses the bundled key independently of custom update sources and AI network settings.

- `updates.automatic.check {}` reads signed metadata. It returns `available`, `version`, `platform`, `message` and `recovery_hold`. A previously verified newer release remains required offline after rechecking the saved signature.
- **Download and install** starts `updates.automatic.fetch {}`. An explicit retry after rollback or interruption can supply `{"retry": true}`. A ready result lets the desktop call `updates.automatic.install {}` when idle. These calls accept no caller-selected path, publisher, key or version.
- `updates.progress` events contain `stage`, `message`, `percent` and `indeterminate` in `data`. The updated launcher can keep showing progress after the desktop closes. The 0.8.3 updater replaces only the app folder, so obtaining that launcher requires the corrected installer.

Native GUI, protected storage, model execution and recovery each require independent installed tests. A headless form or metadata check cannot certify these results.

### Decimal separators in text exports

The desktop **Check source** option sends `decimal_separator="check"`. For
the selected CSV or TSV measure, each export is checked separately. If both
period and comma conventions parse its column and give different amounts,
choose the decimal point or decimal comma explicitly. A debit or credit
marker supplies a sign only. Grouped digits must follow a supported grouping
pattern. A comma-radix export that fails the ordinary point parser still
needs the comma selection. The app does not infer a locale from a branch.

An API client omitting this option retains the documented point default and
receives a warning for such conflicting text interpretations. JSON numeric
values and workbook numbers retain their stored decimal point. This check
covers the selected metric. It does not purport to infer the format of
unselected auxiliary fields or automatically repair mixed-locale exports.

## Windows 0.8.1

* The Windows template form sends `guided_output:true` on audit.start. In this mode output_dir is Details. A completed publication can also supply result_dir, result_workbook and filled_templates. Legacy callers and demonstration outputs retain their existing contract. The original, independently verified files remain in Details. The new Excel views display current checked writes and review lists. Never use a combined view as a branch receipt.
* Optional audit.status flags compact and activity read the current invocation, elapsed seconds, report count and provider totals. Compact responses omit large history and evidence fields. Totals reflect reported requests only. Reasoning may overlap output. Reservations remain authoritative for spending limits.
* history.delete takes run_id and confirmed set to true. history.clear takes run_ids covering the current list and confirmed set to true. Both require idle execution. Responses return deleted and cleanup_pending counts. The transaction removes selected private checkpoints and matching ledger records while preserving output files, settings, independent audit memory and learning.
* intelligence.validate takes config and returns valid set to true on success without a write. intelligence.configure remains the validated commit.
* A credential never returns over RPC. On explicit confirmation Windows can reveal one locally decrypted profile key for 15 seconds. Only the current Windows account can decrypt it. Guide requests require separate approval and may include a reviewed preceding exchange for the same provider and model. The activity panel excludes private reasoning and raw provider messages.

## Windows 0.8.2

An archive member identity keeps its slash-separated name. The packaged decoder receives an OS-native selector and the app checks the selected member's CRC when present. A top-level archive can carry the fingerprinted flag `extracted_copy`. Every file member must have the same relative name and SHA-256 as its physical counterpart inside the adjacent folder named for the archive, with or without a matching outer archive directory. Nested archives are excluded from this shortcut. Integrity checks reconstruct membership and check the physical bindings. An incomplete or different overlapping copy is a processing failure. Independent folders and unrelated duplicate records keep their identities. Start a new run to capture a corrected source population.

`workspace.clarify` accepts `action=choices` to return possible full caption replacements from the selected template. This is a read operation. A preview with `expected_template_sha256` rejects a stale choice. A confirmed revision still requires the exact preview digest. Inline item-return criteria share the existing measure and date checks. No proposed business convention is selected automatically.

A planning interruption saves its stage and retry count before another call. Each automatic retry consumes one of the remaining repair opportunities, in addition to the ordinary run reservations. Only an interrupted original inventory proposal with separable evidence can be subdivided on timeout or a dropped transfer. A saved proposal can resume at review. Access errors, explicit service refusal (HTTP 500 or 503), rate limits and Retry-After pause before another request. A rejected inventory can carry bounded guidance to omit empty optional fields, retain documented scope and cite numeric filters. The model must submit a corrected proposal that passes all the original checks. A separate local run reads current files with local defaults after confirmation and preserves the paused run's identity and budget.

The delivery copy opens on its appended status tab when a workbook view is present. It links visible tabs to verified positions, counts cells needing review and compares delivered worksheet data against the checked report. The authoritative report is kept in Details.

## 0.8.3 local checks and assistant

For new guided AI-led runs, audit.start accepts optional boolean local_preview and preview_first_row_headings. Only the local child uses that heading choice. Its own output folder, run ID and ledger are distinct. It reuses the captured inventory and the template digest. The AI plan cannot consume the preview as verified input. Resume the parent. Delete the child first, or clear both together.

Audit status includes local_preview_run_id, local_preview_status, local_preview_cells, local_preview_dir and local_preview_workbook when available. Guided delivery distinguishes result_kind values template, summary and review. filled_cells excludes blank writes. result_sha256 maps each delivered filename to its digest.

The local desktop service accepts assistant.status, assistant.connect and assistant.disconnect. Connection requires three absolute local paths, first_row_headings and share_results booleans and confirmed set to true. Disconnect requires only confirmed set to true. Each replacement withdraws prior approval. The ZIP launcher reads approval from the default private profile and checks for revocation before and after each request.

The stdio MCP transport offers get_it_taxed_info, get_it_taxed_start, get_it_taxed_status, get_it_taxed_results, get_it_taxed_diagnostics and get_it_taxed_cancel. Explicit sharing adds get_it_taxed_read for bounded chunks from a named session result. Tool arguments cannot select paths, change credentials, modify source files or make GitHub writes. See [the setup guide](../LOCAL-ASSISTANT.md).

When workspace.clarify requests choices, optional reference_path selects a previous workbook for local formula matching. A consistent same-row difference and product in an unambiguous layout can annotate one existing invoice choice with reference_sheet, reference_rows and reference_sha256. This does not select or approve a rule. The original workbook is unchanged and the review-and-save flow still requires the exact text of the new instruction.

## 0.9.0 application control

The versioned [application control contract](control-090.md) extends the
local assistant without expanding earlier grants. Only explicit full_control
connections have access to the shared desktop dispatcher. Each request must
pass operation discovery, argument validation and user-grant checks at execution.
The new desktop registers its navigation targets through assistant.desktop.
The private assistant.changed event refreshes the desktop after a change.

## 0.9.1 regular ChatGPT

These requests use the private desktop protocol. They are unavailable to
assistant tools. See the [browser session contract](chatgpt-chat-091.md).

| Request | Successful reply |
|---|---|
| `assistant.chat.start {"confirmed":true}` | `{active:true,url}` for the default browser. The optional site_origin must match the confirmed, exact private Get It Taxed Chat site. A new session invalidates the previous link. Never log the URL. |
| `assistant.chat.status {}` | `{active,connected,version,site_origin,last_contact_utc,last_verified_utc,tool_success_recent}`. Recent browser contact alone cannot verify a ChatGPT tool call. |
| `assistant.chat.stop {}` | `{active:false,connected:false,version}`. Leave the local plugin grant intact. |

## 0.9.2 desktop connection controls

These commands are private to the desktop and excluded from assistant discovery. See [R90–R97](connections-092.md). A remembered account requires an existing approved full-control grant with private sharing. Keep the endpoint result out of diagnostics.

| Request | Contract |
|---|---|
| `assistant.chat.start` | Confirmed local choice with optional exact site_origin and boolean remember, default false. A remembered start adds an independent grant_id to the active URL result. The host opens only the private /desktop path and retains the bearer in native memory. |
| `assistant.chat.configure` | confirmed true plus one or more of auto_reconnect (boolean), idle and lifetime. Each duration has a decimal digit string value and unit minutes, hours, days or years. A zero value disables the deadline. |
| `assistant.chat.status` | Includes remembered, paused, expired, auto_reconnect, lifetime and idle alongside the previous reachability fields. Contains no session credential. |
| `assistant.chat.pause` | Close access, persist pause for a remembered session and retain deadlines. |
| `assistant.chat.resume` | User request to reopen unexpired access. Return inactive when unavailable. |
| `assistant.chat.restore` | Reopen automatically only with matching remembered approval and enabled recovery. A paused or expired grant stays closed. |
| `assistant.chat.stop` | End ChatGPT consent and disable restoration until the user grants access again. |
