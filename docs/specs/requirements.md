# Get It Taxed — binding product requirements

Status: implementation contract, not a claim that every future template is interpretable.

## Product and installation
R01 Name: Get It Taxed. R02 New multi-agent platform, no prior Vx architectural dependencies.
R03 C#/.NET Windows desktop plus private Python engine and SQL allowed; introduce extra languages only with measurable need.
R04 One Windows installer bundles runtimes/dependencies; anna never writes code or runs installation commands.
R05 Local data, no mandatory online account/activation/telemetry. Offline operation with preinstalled reachable local model.
R06 No arbitrary company/branch/annexure caps; resource and spreadsheet limits are explicit.

## Template and evidence
R07 Every run snapshots and hashes the actual template and source files. Changed content/format/formulas/instructions invalidates affected plans.
R08 Template is a complete evolving specification: settings may appear anywhere, be added/moved/renamed; no fixed schema/annexure names.
R09 Preserve workbook parts, styles, headings, sheet order/visibility and formulas unless authorized output targets require changes.
R10 Inventory populated, formatted, merged, formula-referenced and requested output cells; classify every relevant cell/range; unclassified cells block verified completion.
R11 New/removed/renamed sheets, columns, thresholds and wording drive a fresh checked execution plan.
R12 Recursively inventory all accessible source files; report unreadable/unsupported files distinctly. Do not equate retrieval failure with absence.
R13 Company/branch/period/aliases resolve from evidence and template; produce isolated branch workbooks.
R14 Lineage contains source hashes, paths, sheets/pages, rows/cells, predicates, transformations, counts and exclusions.
R15 Missing/ambiguous/contradictory/unsupported/processing failure/dependency blocked are distinct outcomes. No invented values or excuses.
R16 Preserve legitimate duplicate transactions; deduplicate only with explicit rules; document removed rows.

## Execution and assurance
R17 AI produces a schema-validated declarative plan, never executable code or arbitrary SQL.
R18 Deterministic exact financial arithmetic, explicit precision/rounding, independent checks; zero and unknown differ.
R19 Resolve cross-cell/sheet dependencies, detect cycles and unsupported formula semantics; preserve and evaluate supported Excel formulas.
R20 Parallel/concurrent independent tasks with resource bounds; serialize workbook commits.
R21 Verification is mandatory; successful initial execution has zero repairs. Stop after first successful repair.
R22 Maximum three repairs after initial attempt, counters survive crash/restart; new task IDs cannot reset the logical budget.
R23 Task/run deadlines, tool budgets, cancellation, progress, durable checkpoints; failure does not block unrelated work.
R24 Every required output is verified or explicitly unresolved. Unresolved upstream values never become numeric defaults.
R25 Final gate separately checks scope, coverage, provenance, math, reconciliation and workbook structure. Partial outputs are visibly partial.
R26 A different model agreeing is not mathematical evidence; semantic ambiguity remains an issue.

## Models and configuration
R27 UI selects provider, endpoint, model, credentials, capabilities, reasoning, tokens, budgets, timeouts, concurrency and role routing.
R28 Native OpenAI-compatible/chat, OpenAI Responses, Anthropic Messages, Gemini and Ollama protocols; configurable compatible services (DeepSeek/Qwen/Kimi etc.), extensible adapters.
R29 Credentials protected by Windows DPAPI, never workbook/logs/diagnostics. Local host/LAN/VPS/cloud/hybrid modes, explicit outbound authorization.
R30 Support only parameters declared for model; no invented universal reasoning settings. Connection/capability probes; no silent model fallback.
R31 Fully offline blocks external network; cloud/VPS requires reachability. Existing deterministic work may finish without AI; new ambiguous planning waits explicitly.

## Maintenance
R32 Girish publishes versioned updates; anna downloads/installs through app or imports an offline package.
R33 Verify pinned publisher signature + hashes, prevent path traversal and incompatible versions; never update mid-audit.
R34 Staged version directories, settings/history preserved, backup and rollback, failed-update recovery.
R35 Diagnostics export is opt-in/redacted; no client data automatically uploaded.
R36 Versioned contracts, reproducible run metadata, portable history/export and replaceable providers/runtimes.

## Acceptance and honest release gate
R37 Synthetic tests vary companies, branches, column order, filenames, thresholds/operators, periods, annexures, formulas, duplicates and missing evidence.
R38 Test retries 0/1/2/3/exhausted, cancellation, hang deadline, concurrent dependencies, restart persistence, tampered update and offline routing.
R39 Windows packaging/build/install smoke tests plus end-to-end template -> sources -> verified reports.
R40 Traceability maps each requirement to real code/tests/status. Mark provider live tests, publisher signing and unsupported formula/file features honestly.
A first release cannot certify arbitrary future tasks, 100-year binary compatibility or accuracy without its defined evidence/checks.
