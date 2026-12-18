# Template compiler

The compiler reads the inspected workbook and a run-specific source inventory. It records output obligations in a separate pass before sending any task proposal. No worksheet, company, annexure, or physical field name is a built-in schema.

## Independent requirements

In a report with a fixed text identifier in each row, a two-column settings
table on another worksheet can restrict the matching source rows. For example,
the headings `Setting` and `Value` followed by `Region` and `West` add an exact
region match alongside the identifier. The planner cites both cells. The
verifier reads them again, checks the physical source columns and rejects
repairs that remove either condition. A setting cannot supply a missing row
identifier. Repeated, nonliteral or unclear choices require review.

For an inferred table with calculations in its headings, the engine withholds
an unrestricted query when a relevant field is selected in a settings table.
The same check applies to a proposed repair. Company, branch and period
continue through the existing scope checks.

`TemplatePlanner.inventory_requirements(template)` returns `(manifest, scope, issues)`. The first pass receives workbook content and geometry. Its role is to identify requested outputs, current scope and contradictions. Each proposed declaration is checked against the original snapshot, then receives an independent semantic review. Existing formulas and explicit simple count instructions with a named destination also have deterministic inventory checks. Natural-language interpretation can still miss a requirement. Semantically unresolved instructions must be reported.

`requirements.make_manifest(template, requirements, *, issues=None)` accepts independently authored declarations. Each declaration contains `sheet`, `target`, `metric`, `description` and `refs`. Supported metrics are count, sum, min, max, average, table, lookup, expression, observation and generic output. A reference identifies a sheet and cell, or a sheet and the content-addressed `instruction_id` for a worksheet note. The compiler retains the exact original wording. Numeric row-selection `predicates` can bind comparator, decimal value and an explicitly named logical field to the original instruction. A relation mapping can connect that logical field to a differently named physical source column. Scope aliases match complete identities in the cited wording.

`validate_requirement_manifest(manifest, template)` checks the workbook identity, original citations, structural obligations and manifest fingerprint. `validate_requirement_mapping(plan, manifest, template)` checks each requested anchor, its classification, matching task, metric, optional numeric comparisons, citations and unresolved issue carry-forward. It rejects extra task anchors. `requirement_gate_issues(plan,template)` exposes failures to final publication. Trust in imported or authored declarations is a service decision. A self-computed digest alone supplies no independent provenance.

The planner writes `requirement-manifest.json` before proposing operations. It attaches the same manifest to the final plan. A planning omission triggers a correction naming the output and metric. Exhausted outputs retain an unresolved execution task. Independently reviewable peers can survive a failed batch. Existing worksheet formulas retain their original expression and checked dependencies. Missing edges or cycles can receive up to three graph corrections after the original plan. They retain their target, expression, variable names and original requirement references. Unrepaired graph defects remain visible to the scheduler.

The provider schema distinguishes scalar requirements (no table-layout fields), resolved tables (required ordered columns), and unresolved tables (required explanation, no invented columns). Every alternative retains the complete closed object contract for constrained decoders. The local requirement validator remains authoritative for ordering, heading citations and financial semantics. Inventory guidance distinguishes template output slots from source data: an empty destination is not proof of missing source transactions. Instruction locations and output destinations are separate bindings.

When the current template requests branch discovery from SOURCE, the inventory
uses omitted or empty `scope.branches` to defer discovery until source planning.
That representation is explained in the provider schema and inventory guidance;
SOURCE not being present during inventory does not make the requested discovery
ambiguous. Explicitly expected branches remain a cited list. Source discovery
cannot broaden that list to other observed branches, companies or periods.

Independent scope and per-requirement validation errors are collected for one correction response. The response has a bounded summary and explicit omitted-error count; complete diagnostics remain in the phase checkpoint. Diagnostic isolation never accepts a filtered proposal. Any error rejects the original proposal, and the same original-plus-three correction ceiling remains in force.

Every workbook batch also receives a blind discovery pass containing its original
pages without the primary proposal, classifications or rejection feedback. If
either discovery pass exhausts its semantic attempts, the other pass and later
batches still run within the retained run budget. Their accepted declarations
remain available for explicit recovery. `inventory-progress.json` records each
pass's document pages, checkpoint, attempts and outcome; its `complete` flag stays
false until every pass and the combined manifest validate. Ordinary planning can
retain partial candidate work when another pass accepted that page; failure of
both passes or conflicting global scope pauses execution. Imported plans require
the strict, complete inventory contract. Recovery preserves unresolved targets
and unknown classifications. An incomplete pass can hide a global scope
declaration or cross-sheet rule, so final publication withholds every intended
financial value, including dynamic table outputs and verified-absence claims.
Original formulas remain intact with their caches cleared. Internally checked
candidate receipts remain explicitly provisional outside the intended cells.
This publication hold does not revoke those receipts, consume semantic repairs,
or change paid request history. Transport failures, cancellation and incompatible
retained contracts pause immediately.

## Bounded interpretation and retrieval

`PlanningDocuments(template,inventory)` creates workbook pages and a paged source directory. Populated cells and formulas preserve their exact original fields. Equal blank-cell attributes are represented as disjoint rectangles, and formatted rows as style-specific runs. Merges, references, symbolic ranges, validation rules and worksheet instructions remain explicit. Very long records have ordered JSON fragments. A fragment's identifier resolves to the complete paged record. The original workbook dictionary remains the authority for all citations.

`read(document,page=1)` returns a document ID, page number, total page count and entries. Anchors include workbook-index, sheet:<name>, workbook-metadata, source-families, family:<id>, table:<id>, source-files and source-errors. Source-family pages identify members, and table pages contain exact physical columns, original order, path, preamble, counts and metadata. No source row sample establishes membership. A family query expands its complete current membership in the execution layer.

The proposal and review adapters can request another local document page and carry bounded working notes forward. Every out-of-line requirement citation page is delivered to both roles before final acceptance. The planner permits at most 65,536 conservative UTF-8 prompt bytes per request including its response schema. The gateway independently reserves the actual configured maximum output tokens from the shared run budget. Limits produce explicit unresolved work. Input functions have no fixed worksheet, annexure, table or branch count.

The saved `planning_page_bytes` setting controls evidence pages for planning, source directories, requirement documents, dependency repair and task-repair retrieval. Its default is 11,000 bytes; the permitted resource range is 2,048–22,000 bytes. Smaller pages reduce the evidence delivered in one request and require more requests to read the same complete material. Workbook inventory can combine pages up to `2 * planning_page_bytes + 1024` bytes, and prompts also contain instructions, contracts, indexes and prior review feedback. Before dispatch, a batch is subdivided at its original document-page boundaries if its complete initial blind-discovery envelope would exceed the native request ceiling. Every original page retains its contents and order; this does not change the captured page size. Provider token counting and initial generation use the same resulting batches. The setting is therefore a page size, not an exact request-size or token limit. No token count or model capability is inferred from a model name or a guessed bytes-per-token ratio.

Each new audit captures this value in its settings. Retained runs without the field keep the original 11,000-byte layout. An explicit default has the same phase fingerprints as the absent legacy setting. A supervised model switch retains that layout and every accepted checkpoint, attempt and spent budget; a different page size is selected for a new audit. Current workbook edits are read normally when that new audit captures its inputs.

`planning_page_selection` is `manual` for existing/programmatic settings and `automatic` for a new interactive installation. Automatic selection queries the chosen profiles' context/input limits and documented input-token counting endpoints. It prepares the actual complete initial planner and blind-inventory requests through the same provider request builder used for generation. It counts every initial request at a candidate page size, reserves the configured maximum output, and halves the page size when a count exceeds the allowance, down to 2,048 bytes. This changes neither literal evidence nor completion budgets. If the endpoint or context limit is unknown, the saved page size remains the explicit fallback and both desktop interfaces display that uncertainty. If even the smallest page demonstrably exceeds capacity, planning pauses without inventing an accepted inventory.

Selection happens before any planning checkpoint identity exists. `planning-page-selection.json` records its coverage, counts, request hashes and capacity evidence; its hash is bound into `input-commitment.json`. Resume and supervised model changes reuse the committed layout without recounted requests or reset attempts. Legacy planning checkpoints are never repaged. The current user preference and initial execution history remain unchanged; the committed effective page size feeds both planning and repair contexts. A different layout is freely selectable for a new audit.

Token counting uses the same remote-audit consent and network policy as inference. Each count request reserves one actual request and its UTF-8 input bytes from the same durable run budget; failed calls are not refunded. Supported routes are OpenAI Responses `responses/input_tokens`, Anthropic `messages/count_tokens`, Gemini `models/{model}:countTokens`, and llama.cpp's Chat extension `chat/completions/input_tokens`. The complete Gemini generation input and complete llama.cpp Chat body are counted, including schema/template options. Active llama.cpp context is read from the matching model/alias's `meta.n_ctx`, never `n_ctx_train`. Anthropic's reported count is explicitly labelled a provider estimate. An arbitrary compatible Chat, Ollama or custom endpoint is not presumed to have a counting API.

This measurement covers the initial inventory requests only. Later model proposals, retrieval notes and repairs do not yet exist during preflight, so their eventual fit and financial interpretation are not certified by the starting layout. Native byte ceilings, run budgets and provider errors still apply. API references: [OpenAI Responses input tokens](https://developers.openai.com/api/reference/resources/responses/subresources/input_tokens/methods/count), [Anthropic token counting](https://platform.claude.com/docs/en/build-with-claude/token-counting), [Gemini countTokens](https://ai.google.dev/api/tokens), and [pinned llama.cpp server implementation](https://github.com/ggml-org/llama.cpp/blob/b12977/tools/server/server-context.cpp).

The gateway removes JSON separator whitespace without altering literal evidence whitespace or Unicode. Its explanatory schema shares identical repeated schema subtrees through local definitions; expanding those definitions reproduces the original contract exactly. Existing reference-bearing schemas remain unchanged. The constrained decoder receives the original portable schema, and local validation still applies the original response contract. This reduces repeated prompt traffic without removing workbook evidence, changing requested output limits or supplying an authored financial plan.

The `planning-checkpoints.json` file retains phase identity, input fingerprint, request/verification state, selected document page and attempts. An interrupted provider call resumes the current attempt. Each actual outbound request still spends budget. A rejected proposal consumes an attempt. Task proposals stop after initial execution and three corrections. A previously accepted checkpoint creates no new request.

A new AI-led run without a local preview checks the captured template before
indexing SOURCE. This early check compares each possible page size with the
original call limit and effective token allowance, including a configured USD
ceiling. It takes the smallest call count and smallest reservation independently
across the candidates. A single proven shortfall across every candidate pauses
the run without using the provider or scanning the source folder. If any
projection is unknown or these bounds fit, ordinary admission continues. The
early check skips existing source commitments, model ledgers, checkpoints,
imported plans, correction reviews, local previews and independent authored
requirements. None of the projections establish that a run will finish.

Automatic selection can now try a denser encoding if the original multi-batch
inventory exceeds either captured limit. Adjacent records with the same keys
can share fields across rows, including merged geometry, symbolic references,
validation data and worksheet instructions. The encoder reconstructs and
compares every table against its original records before use. It selects this
layout only when at least one lower bound improves and neither increases.
The byte ceiling, output allowance, review and blind pass remain unchanged.
The selection and initial request digest bind the chosen encoding across
resume and model switches, even when provider context is unknown. A retained
layout without the new flag continues using its original encoding.

The synthetic checks in `engine/tests/test_inventory_preflight.py` cover
a nine-batch geometry fixture, preservation of citations and geometry, a
mock provider and 1,000 bounded combinations of possible page projections.
These checks do not establish interpretation quality for live workbooks.

Before inventory dispatch, `inventory-capacity.json` records a lower bound for
the remaining mandatory model requests against the captured run limit and actual
spent calls. A fresh batch needs a primary proposal, independent review and blind
discovery. Accepted or exhausted phases need no further request; a retained valid
proposal only needs its pending review. If even that lower bound exceeds the
remaining budget, `PlanningBudgetInsufficient` pauses planning with the required
and available counts before creating another checkpoint or spending another
call. It recommends a new audit with an adequate budget or a context-compatible
larger evidence page. It never increases the user's limit or refunds spent calls
or attempts. The estimate excludes additional retrieval, repairs and later source
planning; passing it does not promise enough budget for a complete audit.

A later denied request or token reservation raises `ProviderBudgetExhausted`,
including when repairs or retrieval have spent capacity after the initial
preflight. Both budget implementations retain the spent counters, and the service
records `waiting` with `model_budget_exhausted`. The serial planner captures the
request counter durably before starting each logical attempt. If that counter is
unchanged when a reservation is denied, the provisional attempt made no request
and does not consume a semantic correction. An attempt that already sent a
proposal, review or retrieval request remains charged and in flight, with its
proposal/cursor retained. An interrupted sent request is never refunded. Older
checkpoints without an attempt-start counter keep their conservative recorded
attempts; resource exhaustion cannot migrate or reset them.

A checkpoint fingerprint also binds its planning instructions, input projection
and schema. An application update can change that contract even when the captured
workbook and source hashes still match. A mismatch raises
`PlanningContractIncompatible`, a paused-planning condition, before another model
request or attempt. The service retains `waiting` with the explicit
`planning_contract_incompatible` issue, checkpoint identity, and old/new
fingerprints. It must not turn this compatibility blocker into a recovered
partial plan, dispatch financial repairs, or publish reports. Both pending
proposals and accepted checkpoint values remain unchanged.

Existing checkpoints contain a combined fingerprint, not separately committed
copies of every original request component. Matching raw source/template hashes
alone therefore cannot prove that a new contract preserves the old interpretation.
No automatic checkpoint migration or fingerprint replacement is performed. A
compatible application build can continue the original request; an explicitly
started new audit captures the currently selected inputs and settings under its
own identity. Any future migration must verify the old request commitment,
establish unchanged captured evidence and a supported transformation, revalidate
the retained proposal under the new contract, and preserve the original attempt,
request and elapsed-time budgets. Reusing an old acceptance flag alone cannot
satisfy that migration proof.

## Measurement

The optional private input envelope test runs when `GIT_TAXED_PRIVATE_TEMPLATE` names a locally supplied workbook. It uses synthetic operations and a deterministic provider double to exercise both discovery and task requests. Financial interpretation, scope discovery in arbitrary prose, and correct mappings for a particular customer require separate acceptance evidence. The public tests also execute a repaired source-backed count across two actual indexed files, vary sheet names, source fields and thresholds, and exercise 117 sections, 801 source partitions and a catalog containing 701 distinct schemas.

## Repair retrieval and interrupted review

Repair proposals and semantic reviews can return `{"read_documents":[{"document":"…","page":1}],"notes":"…"}` to retrieve local pages. The repair input links to the compressed schema-family directory and an index of verified dependencies. Each dependency exposes separately addressable target writes, values and full evidence. Paged JSON carries typed paths, array/object sizes, and complete leaf values. The first page of a large upstream table does not serialize all following rows. Individual repair requests retain the 65,536-byte prompt ceiling. The per-attempt and global outbound call counts are reserved atomically and survive process restart.

Durable repair checkpoints bind the proposal and reviewer cursor to the original task, scope, template, catalog, configured model profiles and selected verified dependency fingerprints. A transport interruption remains distinct from missing financial evidence. During a remaining authorized task attempt, an interrupted review can continue from its existing validated proposal. A prior semantic approval is reusable only with a matching trusted approval receipt and unchanged bound inputs. Actual task execution and independent arithmetic verification still run. The original task attempt ceiling remains four, including interruptions. Reading more pages consumes actual request budget.

## Ordered tabular output contracts

Blind extraction declares a table's ordered `output_columns` before proposing a source query. Each column has a `heading`, a `role`, and original worksheet `refs` containing the literal requested heading or wording. Ordinary projections use `value`. Grouped results list each `group` column, followed by each requested `count`, `sum`, `min`, `max`, or `average` measure. Multiple requested measures remain separate columns even if they can share the same source population. An ambiguous table may instead declare `columns_unresolved` with its reason and can only map to explicitly unresolved work. A generic scalar output declaration cannot certify a table.

The compiler and final gate compare ordered roles and exact headings. The repair worker also checks that replacing the operation preserves its existing published shape. A physical source column can be rebound while keeping the requested logical heading. Replacing a grouped count-and-sum with a count-only operation, changing `sum` to `count`, and dropping an ordinary projection now fail deterministic checks.

Output columns also preserve physical geometry. Each inventory column may carry
`column_offset`, a zero-based offset from the table target grounded in that
heading's own exact template-cell citation. The output operation carries matching
`column_offsets`; the list begins at zero, strictly increases, has one entry per
output column and stays within the worksheet bounds. Omission retains contiguous
legacy output. Uniquely aligned same-row heading citations can establish gaps
without an explicit model declaration; narrative-only or deliberately relocated
layouts retain their existing contract. A blank spacer is not a data column.
Formula dependency discovery checks membership in the actual emitted column
offsets, so a table cannot claim a static spacer or another table occupying that
gap merely because it lies inside the first table's bounding rectangle.

If an explicit column offset points to a correctly cited column but the proposed
table target is above its own header, the diagnostic identifies both the target
and actual cited heading location. It does not choose a replacement output cell. A complete uniquely cited header row aligned
to the proposed origin cannot be bypassed by omitting optional offsets: a target
above that header remains invalid, including sparse layouts. Header-inclusive
targets on the header row and data targets below it keep their existing contracts.

Scope reconciliation coalesces independently cited declarations for the same
canonical company name across workbook pages and the blind inventory. It retains
all original citations and explicit branch lists, rather than producing duplicate
overlapping company audits. Distinct company names are never combined merely
because their aliases overlap, and conflicting periods/scalar declarations remain
explicit scope issues. Current company-specific scope is not silently overridden.

## Section-derived source fields

A source/family leaf can declare `context_fields:{logical_field:{kind:"section",column:1,prefix?,suffix?,after?,before?}}`. The integer column is a physical one-based source-column position established from current source metadata, not a predefined business column. A declaration adds a logical field alongside mapped detail fields; it cannot overwrite one. It can supply projection/grouping fields or an explicit company/branch scope binding. No company, account, branch or source label is encoded in the implementation.

Each detail row must point to its actual nearest preceding structurally recognized section in that source table. Section rows are excluded from the transaction population and retained separately as evidence. Prefix/suffix delimiters must match literal boundaries; after/before delimiters must occur exactly once in the remaining current text. There is no executable expression, regular expression, inferred position or fallback identity in this locator. An absent section/cell, failed extraction, mismatched delimiter or ambiguous possible new heading remains unavailable, with the appropriate category. An uncertain later heading cannot inherit a previously known account simply because it was not admitted as detail.

The execution evidence carries locator bindings, physical heading cells and text, extracted values, detail-row/section associations and unresolved boundaries. Independent verification reopens the committed source, reconstructs the boundary extraction separately and compares the provenance. The planner must read actual source structure before selecting these bindings; a valid extraction does not establish that an arbitrary heading is semantically the requested company/account without the normal task review and current-template requirements.

Table and family-member metadata link to `source-structure:<table_id>` when structural rows exist. This lazy document exposes every captured classified and uncertain structural row, original values, actual physical cell coordinates, source hash and extraction role/reason. It checks the source/index commitments and structural counts before admitting the document. Long headings use the same lossless fragments as other evidence; no sample truncates the heading population. Ambiguous rows remain explicitly ambiguous and remain in the transaction candidate population until a supported grounded rule handles them. Both planning and repair retrieval use this document, so a model can inspect actual delimiters rather than guess them from a heading count.

## Intermediate relational calculations

The `group` relation accepts an input relation, grouping fields and ordered measures, so each population can be aggregated at its required grain before joining. Measures include sum, count, min, max, average and `single`; `single` requires a consistent nonmissing source value in each group. The result fields are the group keys followed by measure headings. Stage filters, explicit deduplication and rounding retain the usual current-requirement grounding and population provenance. Joining already aggregated populations avoids multiplying amounts solely because one side has several detail rows.

The `project` relation produces ordered named fields or safe expressions from its input fields and current grounded constants. Projection expressions cannot depend on their siblings; another explicit stage is needed for such a dependency. Outer filters can select a derived ratio. Missing operands and zero denominators remain failures instead of invented zero values. Execution and independent reconstruction retain the contributing record lineage through both intermediate operations.

## Partial physical columns and inherited scope

A complete set of header citations can establish a noncontiguous output layout. Partial citations cannot erase a known physical column: a default contiguous mapping that disagrees with a cited heading is rejected until the layout is grounded. If all exact citations for a column lie below the proposed output row, the proposal is rejected even when multiple later headings were cited. Narrative-only projections remain supported where they do not contradict known physical evidence.

Expanding company scopes preserves applicable global branch aliases, period bounds and original citations. A grounded child period uses its own period citations; unrelated company aliases do not carry across company boundaries. Conflicting branch aliases fail explicitly. Scope discovery does not mutate the accepted scope.
