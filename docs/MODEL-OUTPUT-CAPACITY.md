# Explicit model completion and output-capacity stops

The provider gateway checks the endpoint's explicit generation-stop metadata
before it parses or accepts a JSON answer. A response stopped at its output or
context limit pauses the current planning or repair attempt with
`model_output_capacity`. Even syntactically valid JSON is not accepted when the
endpoint explicitly says generation stopped at capacity: the prefix may omit
required instructions, records, or output cells.

| Protocol | Explicit capacity indicator |
| --- | --- |
| OpenAI Chat Completions, including compatible local/private endpoints | First selected choice has `finish_reason: "length"` |
| OpenAI Responses | `status: "incomplete"` and `incomplete_details.reason: "max_output_tokens"` |
| Anthropic Messages | `stop_reason: "max_tokens"` or `"model_context_window_exceeded"` |
| Gemini generateContent | First selected candidate has `finishReason: "MAX_TOKENS"` or `"CONTINUATION"` |
| Ollama chat | `done_reason: "length"` |

These are protocol conditions, independent of provider, company, workbook,
annexure, or model name. A custom `json_http` mapping has no declared stop-field
contract; arbitrary fields in that response are not assigned another protocol's
meaning. Adding a custom completion-status mapping remains separate work.

Missing metadata, an ordinary stop, or a token count equal to the configured
limit does not establish truncation. Invalid JSON with a normal or absent native
completion marker retains the existing semantic-failure policy.

## Explicitly unfinished responses

A valid JSON prefix is also rejected when native protocol metadata explicitly
contradicts completion for another reason. Filtering, refusal, unfinished
asynchronous work, unexpected tool calls and unrecognized explicit stop values
pause with `model_response_incomplete`; they are not called output-capacity
failures. Examples include Responses `failed`, `in_progress` or an incomplete
filtered response; Chat `content_filter`; Gemini `SAFETY`; Anthropic `refusal`
or `pause_turn`; and Ollama `done: false`. An unknown explicit native stop value
is retained only as `other` and cannot authorize a finished financial answer.

Normal documented completion states remain supported, as do missing-marker
compatible endpoints. Custom `json_http` fields still acquire no invented native
meaning. Native completion checks run before JSON acceptance; they cannot prove
the semantic completeness of an answer from a normally completed or
missing-marker endpoint. Original inventory, review and evidence checks remain
necessary.

## Counters, budgets, and resume

Every outbound generation request is charged before contacting the endpoint.
The truncation pause does not refund its reserved tokens or tool call, raise
the output limit, change models, or make an automatic continuation request.
The current logical attempt remains in flight. Its previous genuine semantic
failures, accepted proposal, retrieval cursor, and already verified sibling
receipts remain retained. A paused fourth attempt can resume as attempt four;
the scheduler never creates an extra repair phase.

Changing only a profile's `max_output_tokens` preserves an in-progress repair
session's checked proposal and retrieval cursor. Model, endpoint, protocol,
reasoning, role, and other routing/context changes keep their existing
revalidation behavior. An older full-profile checkpoint can be read through
the compatibility lookup when that original profile is unchanged. The new
identity does not retroactively recover an older checkpoint whose full profile
was already changed. Neither case resets the durable attempt or model budget.

The user may explicitly adjust a profile or choose a more suitable model and
resume through the ordinary application settings flow. Existing run-level
call, token, elapsed-time, and repair limits still apply. A run whose total
execution deadline or durable budget is exhausted cannot gain more allowance
by changing a model profile.

Planning pauses before creating executable financial work. During task repair,
already running independent siblings can settle and retain their receipts;
additional dispatch pauses. A waiting branch does not publish a completed
financial report.

## Metadata-only local receipts

Each decoded generation HTTP response is recorded additively in the existing
run's `model-budget.sqlite`, in `model_response_events`. Each event has a local
sequence, UTC receive timestamp, and JSON `metadata` containing only:

- Protocol and application role.
- Configured maximum output tokens.
- Allowlisted stop/status values, or `not_reported`/`other`.
- Whether those explicit fields establish a capacity stop.
- A controlled `complete`, `incomplete` or `not_reported` completion state.
- Valid nonnegative integer input, output, total, and reasoning token counts
  when the selected native protocol reports them.

Prompt text, generated text, arbitrary stop messages, response IDs, model
names, endpoint URLs, credentials, and unknown free-form strings are omitted.
Reported usage is diagnostic evidence; it never replaces or reduces the
conservative durable reservation. Custom JSON mappings produce no invented
native usage or stop metadata. Older budget databases are compatible; the
observation table is created only when a response is recorded.

## Validation and evidence boundaries

`test_provider_output_capacity.py` reproduces the prior defect through native
and compatible HTTP adapter response contracts: truncated invalid JSON was
previously treated as a semantic failure, while valid JSON prefixes could be
accepted. It verifies precise pauses, unchanged normal-stop behavior, safe
metadata receipts, and retained planning identity/budgets on resume.

`test_execution_output_capacity.py` exercises real spawned workers and a
loopback endpoint. It checks retained task attempts, spent calls, proposal and
review cursors, verified siblings, the fourth-attempt boundary, legacy
checkpoint readback, actual model-change revalidation, and the ordinary
Application planning pause before financial execution.

`test_provider_incomplete_response.py` uses a physical two-output workbook and
valid JSON that omits one required output. Eight native unfinished-response
envelopes previously produced a supposedly complete inventory. They now pause
before a manifest exists, retaining the first attempt and charged request. Six
normal/missing-marker controls still accept the complete inventory. Spawned
filtered-review and Application regressions additionally verify the typed pause
and retained proposal across resume.

These controlled regressions establish adapter and scheduler behavior. They
are not live-model financial acceptance. A retained live experiment that
reports exactly the configured number of generated tokens, but has no saved
HTTP finish metadata, supplies evidence consistent with truncation; it does
not establish the exact stop reason retrospectively. Its prior failures and
charged requests remain unchanged.

## Primary protocol references

- [OpenAI Chat Completions finish_reason](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)
- [OpenAI Responses incomplete output and reasoning capacity](https://developers.openai.com/api/docs/guides/reasoning)
- [Anthropic stop reasons](https://platform.claude.com/docs/en/build-with-claude/handling-stop-reasons)
- [Gemini generateContent finishReason](https://ai.google.dev/api/generate-content)
- [Ollama chat response](https://docs.ollama.com/api/chat) and [official done-reason implementation](https://github.com/ollama/ollama/blob/main/llm/server.go)

These references were checked on 9 December 2026. A future incompatible
protocol requires an updated adapter contract and tests.
