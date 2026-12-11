# Deterministic compiler and legacy evidence boundary

## Result

The v0.6 compiler translates current workbook instructions into existing task,
relation, execution, evidence and publication contracts. It never evaluates
financial results, creates an agent, calls a provider, imports the private legacy
application, or depends on its client-specific annexure layout.

The seven finite portable capability families below are implemented and have
current compiler/executor acceptance. This is not a claim that every effective
legacy function, historical layout or possible future instruction has been
migrated. The sanitized inventory, original AST characterization and application
tests establish different kinds of evidence and remain separately identified.
Uncompiled material instructions remain explicit unresolved tasks or inventory
issues and prevent verified completion.

## Public interface

```python
planner = DeterministicPlanner(
    run_dir, emit=None, cancel=None, memory_store=None, settings=None
)
manifest, scope, issues = planner.inventory_requirements(template)
plan = planner.build(template, inventory)

# Hybrid mode may supply independently reviewed original requirements.
plan = planner.build_from_inventory(template, inventory, manifest, scope, issues)
# Equivalent:
plan = planner.build(template, inventory, manifest=manifest, scope=scope)
```

`compile_task(requirement, template, inventory, scope, guidance=None)` returns an
ordinary task, including an explicit unresolved operation for an unsupported or
ambiguous requirement. `repair_dependencies(plan, template, inventory)` uses the
shared current-cell and verified-dependency contracts. A supplied manifest is
validated and preserved; the compiler does not rediscover it or treat a reviewer's
free-form description as executable authority.

`recover_operation(task, context, template=None)` is available only within an
existing persisted attempt numbered two through four. It verifies the captured
plan file against `input-commitment.json`, requires the original captured task
and manifest, validates the narrowed company/branch/period scope, and uses only
integrity-checked memory retained for that run. It returns a changed operation
with the same dependencies or `None`. The worker still applies the existing
effective-task validator, executor and independent verifier. Recompilation is
not a new attempt budget or a new memory approval.

## Supported portable semantics

| Current template meaning | Emitted shared contract | Evidence or refusal boundary |
| --- | --- | --- |
| Company, company roster, branch roster, reporting interval | Existing scoped plan and source fields/metadata locators | Original label/value citations; conflicting scope remains unresolved |
| Scalar totals, extrema, averages, row counts, nonblank field counts, distinct counts | Existing aggregate reducer | Physical duplicates remain unless current text explicitly requires deduplication |
| Row detail, current ordered headings and physical gaps | Table projection and column offsets | Complete actual heading citations; no invented output layout |
| Definitions in captions or `label = expression` headings | Bounded shared expression and project stages | Exact current source fields; calculation cycles and unknown operands block |
| Grouped measures followed by derived ratios | Source/project/group/project/table | Exact reduction order, current percentage semantics and independent reconstruction |
| Hidden named control measures and numeric expressions inside reductions | Group measures with field or numeric expression operands | Current source operands, separate paid/free controls; aggregate rounding applies once unless the row expression explicitly calls `ROUND` |
| Partitioned detail measures before a grouped report | Group/typed join back to detail/group/table | Complete original partitions; explicit subsequent reduction of partitioned values |
| Inclusive/strict thresholds, ranges, membership and text containment | Typed filter leaves | Entire clause must parse; numeric words and scaled numbers use the shared strict parser |
| AND, OR, NOT and grouped output conditions | Bounded shared predicate trees | Every branch is grounded and independently reconstructed |
| Explicit typed field-to-field comparisons | Shared `value_field` predicate | Both operands, comparison type and comparator come from current citations; numeric-looking exact identifiers stay distinct |
| Blank/nonblank selection | Typed nullable predicates | Observed source blanks only; unavailable formulas or unmatched join values remain unknown |
| Relative day/month/year dates and exact ISO dates | Shared calendar bounds | Current period anchor and cited duration; ambiguous slash dates remain unresolved |
| Forward date-field aging | Typed `field_offset` with explicit clamp/preserve month-end policy | Current positive duration/anchor/policy; negated or contrary instructions reject a proposed rule |
| Exact start/end snapshot | Cited `date_basis` on source relation | Scope applied before observed-population decision; absent exact snapshot remains missing |
| Explicit typed keyed joins and chained joins | Existing join relation with cardinality | Text identity retains leading zeros; no fuzzy product or path keys |
| Composite transaction identity and bidirectional population ownership | Typed multi-key joins and partitioned distinct counts | Current invoice, party, item, batch, date, paid/free quantity and monetary controls; no undeclared pack conversion |
| Source-specific filters, duplicate policy and date formats | Bound source/project selection | Complete named current input, five finite date orders and traced duplicate exclusions |
| Renamed, moved, split source partitions | Catalog bindings and explicit unions | Every compatible current population is inspected; repeated exports remain ambiguous |
| Explicit dataset selection | Current native name, sheet, header or preamble label | Excluded populations carry current label/citation proofs; filenames are not dataset semantics |
| Explicit source header and positive detail identifiers | Existing source header/detail rules | Retains the complete physical population and evidence for structural decisions |
| Stable output ordering | Existing typed order contract | Original projected output key and independent comparator verification |
| Proved final columns alongside missing requested columns | Shared partial table contract and separate partial receipts | Complete row population and selection required; unknowns never become blanks, zero, verified upstream results or fulfilled requirements |
| One unavailable grouped measure with known siblings | `partial_measure_contract: 1` below an explicit partial final table | Complete group identities; unknown measure consumers cannot establish selection, ordering, joins or a later aggregate |
| Intermediate field pass-through | `field_availability_contract: 1` on a project below an explicit partial table | Original blank/unavailable provenance survives; unavailable formulas cannot become observed blanks |
| Exact or explicitly normalized text agreement | `single` with optional `comparison: case_whitespace` | Finite positive authority only; first literal and every corroborating proof survive |
| Existing workbook formulas and scalar cell references | Existing formula and dependency contracts | Original formulas preserved; current static constants separated from verified outputs |
| Approved field mappings and named approved procedures | Shared retained memory | Approved trust required; current fields, scope and predicates are rebound |
| ML candidate ranking | Retained audit intelligence advice | Inspection order only; no amount, source exclusion or ambiguity authority |

For example, the following synthetic caption uses the current dataset labels and
current template thresholds, without requiring an `Audit Rules` sheet:

```text
List Category, Gross, Returned, Return percentage;
group by Category;
Calculate Gross = SUM(Sales);
Calculate Returned = SUM(Signed returns);
Calculate Return percentage = -[Returned] / [Gross];
having Return percentage > 25% starting at B5
```

The percentage is a fraction. The current output number format determines its
Excel display; an unknown raw source percentage representation is not inferred
from its magnitude. The threshold is parsed from the current caption, including
its strict comparator. Moving the table or changing its headings does not select
a different canned annexure.

An exact snapshot instruction is `date basis: snapshot end`, `as of sample end`,
or `date basis for <current dataset>: snapshot end`. The source relation stores
the original requirement citation and, for the last form, the exact source
label. Independent execution checks the source label and snapshot wording again.
The transaction date basis remains the default. A period-wide source interval
does not prove an exact closing snapshot date.

## Legacy inventory provenance

The AST inventory records every declaration generation, its source span, AST
digest, call-symbol digests and category. It also tracks aliases that capture an
earlier implementation before a later definition overrides the original name.
Conditional, nested and external bindings remain marked for runtime review;
the static record does not claim that optional branches executed.

The public record contains no original source text, private paths, business
literals, embedded dependencies or credentials. Public symbol identities are
digests. The optional private-name output is for authorized local review only
and must stay outside the repository.

The initial characterization-vector commit `85533cc383e8f4b58e5a130aa44c7d98213c84cb` preceded compiler migration.
Its financial examples exercise the shared evaluator, and must not be described
as running the original financial program. The first private characterization
receipt separately selects eleven reviewed, source-hash-pinned declarations:
nine pure helpers and the final return-ratio body with its notes adapter. Four
later family receipts execute the reviewed effective business bodies with
explicit synthetic discovery, scope, layout and recording adapters.

| Original receipt | Named synthetic observations | Selected effective AST anchors | Traced named function entries |
| --- | ---: | ---: | ---: |
| Initial helpers/return ratio | 11 observation groups | 11 | No separate call trace |
| Credit/payment | 43 scenarios | 37 | 35 |
| Stock/expiry/batch | 54 scenarios | 52 | 50 |
| Margin/cost | 49 scenarios | 21 | 20 |
| Exact identity/consensus | 18 scenarios | 7 | No separate call trace |

The later four receipts contain **164 named synthetic scenarios**. Across all
five receipts there are **115 unique selected effective declarations**, and
the three explicit call traces establish **99 unique named function entries**.
These are different measures. An anchored class or unentered helper is not
counted as a traced function; a function entry is not branch coverage. The
machine-readable migration record links each affected declaration to its exact
receipt and preserves the complete 673 effective declarations plus 19 older
declarations retained by aliases.

Original-body observations establish signed returns, strict/inclusive percentage
boundaries, missing-stock withholding and undefined zero-sales behavior. The
helper observations establish numeric words/scales, calendar clamping, duration
boundaries and rejection of ambiguous numeric dates. The script refuses to
execute a changed private source version. Temporary extracted code is removed
after the bounded isolated subprocess exits.

Reproduce the private receipt only when the reviewed reference is available:

```sh
GETITTAXED_REVIEWED_LEGACY_SOURCE=/authorized/private/reference.py \
  PYTHONPATH=engine .venv/bin/python -m unittest \
  engine.tests.test_deterministic_legacy_characterization
```

The normal test run checks the committed receipt and AST anchors without needing
or redistributing the private source.

## Deliberately excluded standalone assumptions

| Legacy assumption or layer | v0.6 treatment |
| --- | --- |
| Fixed company identities, annexure numbers, default thresholds, captions, paths and output coordinates | Current cited requirement/source/layout binding |
| Embedded dependencies and standalone bootstrap | Existing managed private application runtime |
| Legacy desktop dialogs and command-line workflow | Existing application UI and run lifecycle |
| Adjacent AI settings discovery and direct provider calls | Prohibited in deterministic mode; existing configured gateways in permitted modes |
| Legacy publication/cache implementation | Existing application source commitments, checkpoints, verification and workbook publication |
| Undocumented fuzzy or implicit financial field substitutions | Current explicit aliases or scoped approved memory; ambiguity otherwise retained |

These are architectural replacements or intentional refusals. They do not prove
equivalence of every function categorized under those layers.

## Finite portable capability disposition

The earlier portable gaps are closed for the following enumerated contract.
Each family has original effective-body observations and current functional
acceptance; the JSON record names the exact executable tests and receipt hashes.

| Required finite family | Current generic replacement | Evidence prerequisite or declared difference |
| --- | --- | --- |
| Stock inactivity, slow movement, holds, physical counts and snapshots | Current scoped predicates, forward calendar age, exact item/location joins and grouped availability | Complete current population, exact observation/snapshot date and explicit duplicate policy; no choice between conflicting snapshots |
| Expiry, batch rates, adjustments and pending supplier allocations | Complete-document windows, current sign/percentage expressions, typed dates and final partial cells | Complete allocation lines and current controls; credit money cannot prove physical quantity or manufacturer |
| Credit age, dated terms, closing limits and receipts | Positive-invoice selection, date expressions, exact joins, field comparisons and partial outputs | Current terms, closing balances, receipt identity and cutoff; no invented sales prerequisite or zero missing term |
| Weighted margin and cost identity | Paid/free reconciliation, numeric grouped expressions, hidden control measures, exact transaction bridges and ownership windows | Current complete cost population, unit/pack evidence and tolerances; no summary/list-rate fallback or automatic numeric-pack wildcard |
| Historical before-bill credit-policy decisions and waivers | Exact covered bill/decision identity, age predicates and canonical timestamp control comparisons | Authentic coverage, policy and waiver authority are inputs; this is not a customer-master change-history engine |
| Returned payments, charges and statutory periods/payments | Scoped event grouping, receipt joins, required-month population, current rates/components, cutoff expressions and saved partial reports | Current reason classifications, required months, laws/rates and authentic payment records; no old legal defaults |
| Exact identity and corroborating manufacturer lookup | Exact composite identity, positively authorized normalization and single-value consensus | Current issuer/branch/temporal evidence; supplier is not manufacturer and disagreements remain unresolved |

Detailed evidence and migration choices are in
[credit/payment](legacy-credit-payments-migration-v1.md),
[stock/expiry](legacy-stock-expiry-migration-v1.md),
[margin/cost](legacy-margin-cost-migration-v1.md), and
[identity/consensus](legacy-identity-migration.md).

Direct compound numeric comparisons, multiline all/any clauses, static numeric
input-cell bounds, explicit source date formats and current numeric parsing
expressions are implemented. A compound field-to-field comparison can use named
current `Calculate` definitions. An unverified output/formula cell cannot become
a fixed filter threshold; an unsupported dependency binding remains explicitly
blocked. No arbitrary locale, currency, pack or timezone conversion is inferred.
Equal-format canonical UTC timestamps can be compared explicitly as text without
discarding the before-bill time; differing timestamp representations require
current normalization evidence.

No required capability remains open **within these seven finite families and
their declared evidence prerequisites**. `complete_legacy_behavioral_parity`
remains **false**: every original function, branch, optional reader, standalone
workflow and historical layout has not been executed or certified. The generic
current engine intentionally replaces fixed client defaults, implicit blank-to-
zero rules and warning-only partial financial success with current cited rules
and explicit incomplete results. Neither a source hash nor these tests can
authenticate a business attestation or establish current legal correctness.

Hybrid treats an explicitly unresolved final column as eligible incomplete
work. Provider unavailability retains the deterministic candidate. A replacement
must preserve known column contracts, selection, geometry and the bound row
basis; the proposal is still independently reviewed and its values separately
executed and verified. A partial receipt never feeds a downstream calculation.

## Verification

The focused deterministic tests execute generated plans, independently verify
the resulting values and writes, check formula preservation/publication, and
exercise altered evidence, checkpoint and recovered-operation rejection. They
also cover cancellation, no-provider instrumentation and approved-memory trust.
The test population is synthetic and uses arbitrary current worksheet names,
source filenames, column orders and physical table positions.

Shared source/engine tests remain owned by the application integration
workstream. The exact focused test command and final count are recorded in the
progress note; a receipt inventory is not counted as an end-to-end migration
test.
