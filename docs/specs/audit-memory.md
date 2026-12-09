# Audit Memory & Learning — schema 1

Get It Taxed 0.3.0 stores audit learning locally, separately from AI providers and
model settings. Switching a provider, changing a model, installing an application
update or restarting the application does not erase this store. Memory is an
optional source of planning guidance. A past report never supplies a value for a
current output cell.

## The five implemented layers

| Layer | What is retained | What can affect a new audit |
| --- | --- | --- |
| Working | Run identity, exact template/source hashes, current execution phase and bounded progress summaries. Detailed task receipts, attempts and planning checkpoints remain in the existing run store and execution ledger. | The existing run can resume its committed state. Working entries are not retrieved as cross-run advice. |
| Episodic | Imported historical examples or completed verified local runs, retained template/source/report bytes, summary counts, provenance, trust and lifecycle history. A company episode groups its branches from the same run. | Episodes provide the provenance for learned methods. Their report values and raw workbooks are never inserted into planning hints. |
| Procedural | Declarative method structure extracted from verified effective tasks, including aggregate types, relation/union/join structure, grouping, dependency slots, projection and supported expression grammar. Historical template/report imports also produce candidate formula and output-change patterns. Finite observation-writing features retain paragraph/list layout, sentence/paragraph length categories, typical word-length category, formality/evidence markers and value-placeholder frequency. | Approved patterns can suggest a method or observation format. Every scope, source identity, target, literal, comparison, rounding rule and other variable input must be bound to the current audit. No historical narrative is retrieved. |
| Corrective | User corrections with invalidation of the old example and its descendants; methods that succeeded after an actual bounded repair; and automatically collected unsuccessful-attempt candidates from immutable local attempt events. | A finite correction category, a safe method skeleton where supported, and bounded approved company-specific manual interpretation with historical values/references replaced. Failed-attempt candidates remain pending until user approval, and always retain an explicit negative disposition. Raw failure reasons and original notes are not attached to prompts. |
| Semantic | Verified logical-to-physical field mappings, source schema headings and company/branch/date column roles. Historical imports derive pending exact header matches. Users can approve their own company field mappings and company aliases. | Company-specific quoted identifiers, subject to current source binding and requirement checks. An alias never broadens which company's memory is retrieved. |

These layers are implemented in `engine/getittaxed/audit_memory.py`,
`audit_memory_patterns.py`, `audit_memory_style.py`, `audit_memory_guidance.py` and the bounded unsuccessful
attempt collector in `audit_experience.py`. SQLite metadata and content-addressed artifact
snapshots reside beneath the existing application data directory in `memory/`.
They are not part of a provider account, model context window or installation
version directory. No memory data is uploaded merely by enabling this feature.
When a user permits a remote planning provider, its normal planning request can
include the bounded approved hints; historical source/report files are not
attached by this feature.

## Trust and correctness

Each entry records a layer, scope, lifecycle state, version, timestamps, origin,
payload and provenance. The trust states are deliberately distinct:

- `pending`: retained evidence or a candidate method that has not been approved.
- `user_approved`: the user authorized use of an example or method. This does not
  establish that every historical financial calculation was independently correct.
- `engine_verified`: the method came from a locally completed audit whose retained
  commitments, task verification receipts and saved workbook publication receipts
  were checked. This means the supported engine checks passed; it is not a claim of
  universal financial correctness or acceptance against an absent external baseline.

The public memory RPC does not offer a method that awards `engine_verified`
trust. `learn_run` is called internally after the application has persisted the
verified final run. It validates the run's location and identity, final record and
manifest, template/plan/inventory commitments, retained source bytes, complete
local task receipts, every published report's SHA-256 and its publication receipt.
Unresolved, partial, missing or tampered receipts cannot become trusted learning.
Bundled demonstrations and model-acceptance samples do not become client learning.

Failed/partial/cancelled runs can contribute **pending failure candidates**, not
engine-verified successful methods. `learn_failures` uses the failure collector's
checked input commitments and immutable local attempt events. Its candidates
identify the observed failure category and attempt phase; an original method
shape is attached only when that exact failed operation is defensibly retained.
Unsuccessful repair attempts whose effective operation was not retained do not
receive an invented method shape. A timeout or unavailable provider does not
prove that a financial algorithm was wrong. After explicit user approval, the
retrieved pattern still says `previous_attempt_failed`, requiring investigation
and current verification rather than recommending execution of a failed method.

The optional collector has explicit candidate/time budgets and reports examined,
observed and skipped counts and truncation. It cannot change a financial run's
verification status. Failure candidates retain private task/attempt context for
inspection and input/ledger provenance; their source data remain in the original
retained audit run. They do not label old numerical results as accepted answers.

User approval of an episodic example approves its company-specific candidate
descendants. Imported global methods require a separate explicit approval.
Invalidation cascades to derived methods, including global derivatives. An
invalidated item cannot be reapproved in place; corrected evidence must enter as
a new versioned example or correction. Deletion removes the selected entry,
derived entries and snapshots not referenced by another memory entry. It does not
delete the original client files or the separate original audit run history.

## Current inputs remain authoritative

Procedural patterns are a closed data grammar, not executable audit plans.
Historical amounts, thresholds, literal text, source/table identities, cell
coordinates, periods and scope values become explicit current-input slots.
Arithmetic and supported function structure can remain; constants and variables
do not. An old `Quantity > 25` rule consequently cannot supply `25` to a new audit
whose current requirement says `Quantity > 50`.

The planner completes the independent current requirement inventory before
retrieving historical guidance. The retrieved methods then accompany the checked
planning request as optional, untrusted guidance. Current requirement citations,
source selection, scope, mathematical execution and independent verification
remain mandatory. Repair guidance uses the same boundary and does not change the
initial attempt plus at most three repairs contract.

Retrieval returns at most eight hints and at most 8,192 UTF-8 bytes for the complete
guidance object. Episodic payloads, working checkpoints, report values, artifact
paths and the original private note field are not attached. Procedural patterns
and sanitized corrective guidance are revalidated on retrieval and on import.

A manual correction retains its method meaning. For example, “exclude freight
from purchase value” and “include freight when current instructions request
landed cost” remain distinct company-specific interpretations. The desktop's
**Approve correction** action authorizes a bounded, quoted guidance copy. Old
numerical/date literals, English number-word quantities, local paths, filenames,
URLs, record identifiers and labelled credentials are replaced with explicit
current-input placeholders or a credential redaction marker. This copy is limited
to 1,400 UTF-8 bytes; an overlong explanation must be shortened rather than
silently truncated into a different rule. The original note stays in local
history for inspection.

Corrective guidance is explicitly marked `historical_hint_only` with
`current_template_and_source_evidence_required`. It is never inserted into the
requirement evidence index, never becomes a valid current requirement citation,
and cannot provide a financial constant. It is returned only after user approval,
only for that exact company, and is removed entirely on global promotion. Memory
package validation rejects company prose attached to a global method. Users can
inspect the actual sanitized guidance in the entry details; the UI states that
future planning requests through their selected model may contain this copy.

Relevance is ranked separately from trust. The same template structure ranks
highest, current physical-source-label overlap ranks next, and compatible general
method structures rank lower. Adding a worksheet, renaming an annexure or changing
columns does not discard all learning. A general match is explicitly labelled as
such; it does not establish semantic applicability to the new requirement.

Company-specific entries match the explicitly established company identity after
Unicode normalization, case folding and whitespace normalization. There is no
automatic alias expansion in this security boundary. An unknown company can
receive only explicitly approved, deidentified global methods. Literal semantic
mappings remain in their exact company scope. Source-column hints are included
only when their physical identifier occurs in the current inventory; they still
need a new actual table/field binding and current citations.

Identifier labels are deliberately bounded to short textual names. Numerals,
financial values, paths and formula syntax are excluded from retained semantic
labels. This restricts what can be learned as a reusable literal label; it does
not restrict which labels or values the current audit engine can read. A field
whose label contains a number continues to require fresh current interpretation.

Promoting a method globally strips all literal labels, aliases, company and branch
identifiers, private notes, private failed-attempt context and artifact references. Only the safe method structure
and provenance digests remain. Global lifecycle displays also omit private
invalidation/correction details. A global method has no financial answer to reuse.

## Captured guidance and resumption

The application pins a guidance receipt to the run's exact template, source
inventory, scope and planning/repair phase. The receipt is content-hashed and
checked on resume. This prevents a model change, later approval or memory edit
from silently changing a partially completed run's planning context or restarting
its interpretation/repair counters.

**Changes apply to new audits; active and resumed audits retain their captured
guidance.** The desktop shows this rule beside its enable/disable and automatic
learning controls. Start a new audit to use new approvals or invalidations. A
memory preference change does not retroactively revoke a report that already
passed its independent financial/publication checks.

## Historical import and portable backup

Historical import requires one or more completed workbooks and an explicit
company. The original historical master and SOURCE folder are independently
optional; omitted, null or empty paths mean unavailable. A supplied but unreadable
or invalid path fails rather than silently being discarded. Current audit inputs
must never be substituted for missing historical files. Both desktops expose
these optional inputs and permit a report-only import.

Every supplied report, template and source file is snapshotted and hashed.
When original SOURCE is supplied, all its files are retained recursively and
the indexed population must match the committed hashes. Pending header mappings
are proposed only when both the original master and SOURCE exist. A supplied
master permits the existing template/report changed-cell comparison. Without
it, the import extracts only observed formula grammar with fresh-input slots;
it records no changed-cell count, template shape commitment or inferred source
mapping. An absent SOURCE has no source hash or file/table count. None of these
imports establishes financial-answer correctness or a same-period baseline.

New imports carry bounded `historical_context` metadata with separate
`template`/`source` values of `provided` or `not_provided`. These values must agree
with the retained commitments and artifacts. They remain visible in approved
planning hints, deidentified global methods and portable backups; approval never
turns missing inputs into provided evidence. A workbook without usable formula
or text-style candidates is still retained as an episode, without inventing a
reusable method. Existing historical entries without this metadata remain valid.

A current template may describe a calculation in text while leaving its cells
without formulas. With current source tables and textual requirement evidence
(including workbook instruction objects), approved historical formula patterns
can be offered as `current_context_method_candidate` hints. Their
`applicability:not_established` flag requires the planner and verifier to establish
the method against the current requirements and records; retrieval does not
manufacture a source mapping or approve an old answer. For equal relevance,
corrective guidance retains priority and reusable method content ranks before
style recency. A large set of later style approvals therefore cannot alone evict
the corresponding method; remaining retrieval capacity still includes styles.

The original files remain untouched. Symbolic links, junctions/reparse points,
path traversal and nonregular inputs are rejected. A file that changes while
being snapshotted fails the import instead of becoming a committed example.
Failed imports remove only newly created, unreferenced artifacts. Pending artifact
references and file publication share a SQLite write transaction, so cleanup
cannot remove a snapshot still being used by another import. Cleanup is deferred
until that concurrent job commits a permanent reference or releases its pending
reference. Existing referenced memory is retained.

Observation format learning uses verified observation tasks or narrative cells
whose text actually changed from a supplied historical template. With no original
master, it offers explicitly unclassified report-text style candidates: the app
cannot establish whether a sentence was an instruction or an authored observation.
The missing-template limitation travels with those hints. Unchanged instructions
in a supplied master, short headings and numerical cells are not narrative
examples. Extraction returns
only finite categories; source prose, company names, amounts, thresholds and
literal record references never appear in style hints. Formality/evidence features
are observable language markers, not certification of a professional writing
standard or the correctness of a cited source. Historical style candidates still
require user approval. Current template wording and reporting requirements take
precedence over remembered presentation preferences.

Export and backup create the same portable `.gtmemory` ZIP format. It includes a
versioned JSON manifest, lifecycle metadata, preference values and retained
artifact bytes named only by SHA-256. It is a private evidence backup, so the
desktop explicitly identifies that its contents can include client documents.
The export destination must be outside all private application data; a backup
cannot overwrite the live memory database, audit receipts, settings or credentials.

Import validates the complete manifest shape, identifiers, company lineage,
acyclic parent links, pattern grammar, declared sizes and artifact hashes before
committing imported entries. The ZIP namespace is closed to `memory.json` and
`artifacts/<sha256>.blob`; arbitrary paths, links, duplicate entries and executable
pattern fields are rejected. Files are streamed and validated without executing
workbook macros or package contents. A 128 MiB manifest validation budget is
explicit; artifact storage also requires available disk space.

Imported trust always resets to `pending`, including backups that once contained
engine-verified entries. Previous lifecycle facts are retained as nonauthoritative
import history. The imported package cannot issue approvals, alter current
preferences or impersonate this installation's local execution receipts. The user
reviews and approves the examples to use on the receiving installation.

## Desktop workflow

The **Audit Memory & Learning** card in **Runtime settings** supports:

1. Enable/disable memory guidance and automatic verified-run learning.
2. Import a historical template, SOURCE folder and completed report set.
3. Filter and page through all five layers; inspect methods, trust, hashes,
   artifact references and lifecycle history.
4. Approve an example, create a deidentified global method, invalidate a method or
   record a correction that invalidates its old evidence.
5. Add an explicit company field mapping, scope column mapping or company alias.
6. Export/back up, import and delete retained memory.

For a source population with many artifacts, the inspection panel shows the first
20 artifact references and the total count. The exported manifest contains the
complete references. The full method and trust information remains visible in
the entry inspection panel. The UI disables mutations during an active audit;
the engine independently enforces the same boundary.

## Engine interfaces

Internal interfaces:

```python
MemoryStore(data_dir)
store.retrieve(template, inventory, scope, limit=8, run_id=None)
store.learn_run(run_dir, run_record=None, user_approved=False)
store.learn_failures(run_dir, run_record=None)
store.record_working(run_id, scope, template_sha256=None, source_sha256=None,
                     phase="", task_summary=None)
```

`retrieve` returns `{enabled, hints, policy, context_sha256}`. `learn_run` returns
`{learned, entry_ids, reason?}` and checks the same local receipts even if its
explicit user-approved flag permits learning while automatic learning is disabled.
That flag cannot turn an imported report into an engine-verified run.

Public RPC uses `store.dispatch(method, params)`:

| Method | Parameters |
| --- | --- |
| `memory.status` | None |
| `memory.configure` | `enabled?`, `auto_learn?` booleans |
| `memory.list` | `layer?`, `state?`, `company?`, `offset?`, `limit?` (1–500 per page) |
| `memory.get` | `id` |
| `memory.import_history` | `report_paths`, `company`, `template_path?`, `source_path?`, `title?` |
| `memory.approve` | `id`, `scope?` (`company` or `global`) |
| `memory.add_mapping` | `company`, `mapping_kind` (`field`, `scope`, `alias`), `logical`, `physical`, `schema_headers?` |
| `memory.invalidate` | `id`, `reason?` |
| `memory.correct` | `id`, finite correction `category`, private `note` |
| `memory.delete` | `id` |
| `memory.export`, `memory.backup` | `output_path` |
| `memory.import` | `package_path` |

No method accepts runnable code, a database query, a financial answer to publish,
or a model assertion that grants trust.

## Executable evidence and boundaries

`engine/tests/test_audit_memory.py` exercises pending/approved/engine-verified
trust, snapshot hashes, persistence and toggles, company isolation, explicit
global deidentification, correction/invalidation, private artifact deletion,
schema validation, hostile ZIP paths, tampered bytes, company-crossing imported
lineage and separate approval of imported global methods.

Its service regression executes two real worker/verification/publication runs
through the normal configured-provider path using a controlled local provider
fixture. The first run uses a threshold of 25 and produces two branch reports.
It then learns from the committed local receipts. The second run changes the
threshold to 50 and changes the source quantities and amounts. It verifies new
branch totals of 701.25 and 802.80, one qualifying transaction per branch, while
checking that blind requirement discovery did not receive historical hints and
that the saved current plan contains the new threshold. The same test checks that
finite verified observation-format features reach the actual observation planning
request without historical prose, and that meaningful approved manual method
interpretation reaches planning without its old threshold. Separate tests change worksheet names and add
annexures/columns while retaining relevant company methods and mapping hints.
This is functional
integration evidence; the provider fixture is not a live-model quality claim.

Memory improves reuse and accountability within this checked workflow. It does
not establish unrestricted semantic understanding, certify imported historical
reports, repair an absent acceptance baseline, or expand the underlying engine's
supported spreadsheet functions and file formats by itself.
