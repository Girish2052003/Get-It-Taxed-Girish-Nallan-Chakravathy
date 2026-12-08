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
Private child process, newline JSON on stdin/stdout; protocol version 1. Start `python.exe -m getittaxed host --data-dir <user path>`; dev `python -m getittaxed ...`.
Request {id:string,method:string,params:object}. Response {id,ok:true,result:object} or {id,ok:false,error:{code,message}}. Events {event:string,run_id?:string,data:object}. Stdout JSON only.
Methods: hello -> {name,version,protocol}; settings.get/save {settings}; models.list/test {profile}; audit.start {template_path,source_path,output_dir,plan_path?}; audit.cancel {run_id}; audit.resume {run_id}; audit.status {run_id}; history.list; run.details {run_id}; diagnostics.export {output_path}; updates.check; updates.inspect {package_path}; updates.install {package_path}; updates.rollback.
audit.start returns {run_id}; events progress {message,completed,total}, run.completed {status,output_dir,reports,issues,summary}, run.failed {message}. Start returns immediately; UI remains responsive.

## Settings (version 1)
{version:1,network_mode:offline|local|online,allow_remote_ai:false,max_workers:4,task_timeout_seconds:120,run_timeout_seconds:7200,max_tool_calls:100,max_tokens_per_run:1000000,profiles:[{id,name,protocol:openai_chat|openai_responses|anthropic|gemini|ollama,base_url,model,api_key?:input-only,has_api_key?:bool,reasoning_effort?:string,thinking_budget?:int,max_output_tokens:8192,temperature?:number,timeout_seconds:120,capabilities:{reasoning_efforts:[],structured_output:false,vision:false},extra_body:{}}],roles:{planner:profile_id,verifier:profile_id,repair:profile_id},updates:{manifest_url:'',trusted_public_key:'',auto_check:false}}
Credentials are removed from settings output and saved via DPAPI separate store. User controls advanced fields; unrecognized protocol unsupported. No remote AI unless configured and authorized.

## Provider availability and Chat completion limits

`ProviderUnavailable` represents a transport, endpoint or configuration condition in which no usable semantic proposal arrived. Planning checkpoints preserve the in-flight attempt and any already checked proposal; resume continues that phase. Every actual outbound request still reserves from the durable call/token budget. Invalid model JSON, an invalid schema, an incorrect interpretation or failed evidence verification are semantic failures, distinct from provider unavailability.

An OpenAI-compatible Chat profile may select `token_limit_parameter: "max_completion_tokens"` or `"max_tokens"`. The gateway sends exactly that field with the profile's `max_output_tokens` limit. It rejects attempts to override either token limit through arbitrary request fields. Other protocols use their own defined output-limit field. No provider or model fallback is implicit.
