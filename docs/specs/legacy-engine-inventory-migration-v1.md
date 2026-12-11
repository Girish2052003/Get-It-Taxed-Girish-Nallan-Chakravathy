# Deterministic compiler and legacy evidence boundary

## Result

The v0.6 compiler translates current workbook instructions into existing task,
relation, execution, evidence and publication contracts. It never evaluates
financial results, creates an agent, calls a provider, imports the private legacy
application, or depends on its client-specific annexure layout.

The supported grammar is executable end to end. This is not a claim that every
effective legacy function has been migrated. The sanitized inventory, original
AST characterization and application tests establish different kinds of evidence
and remain separately identified below. Uncompiled material instructions remain
explicit unresolved tasks or inventory issues and prevent verified completion.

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
| Inclusive/strict thresholds, ranges, membership and text containment | Typed filter leaves | Entire clause must parse; numeric words and scaled numbers use the shared strict parser |
| AND, OR, NOT and grouped output conditions | Bounded shared predicate trees | Every branch is grounded and independently reconstructed |
| Explicit typed field-to-field comparisons | Shared `value_field` predicate | Both operands, comparison type and comparator come from current citations; numeric-looking exact identifiers stay distinct |
| Blank/nonblank selection | Typed nullable predicates | Observed source blanks only; unavailable formulas or unmatched join values remain unknown |
| Relative day/month/year dates and exact ISO dates | Shared calendar bounds | Current period anchor and cited duration; ambiguous slash dates remain unresolved |
| Exact start/end snapshot | Cited `date_basis` on source relation | Scope applied before observed-population decision; absent exact snapshot remains missing |
| Explicit typed keyed joins and chained joins | Existing join relation with cardinality | Text identity retains leading zeros; no fuzzy product or path keys |
| Renamed, moved, split source partitions | Catalog bindings and explicit unions | Every compatible current population is inspected; repeated exports remain ambiguous |
| Explicit dataset selection | Current native name, sheet, header or preamble label | Excluded populations carry current label/citation proofs; filenames are not dataset semantics |
| Explicit source header and positive detail identifiers | Existing source header/detail rules | Retains the complete physical population and evidence for structural decisions |
| Stable output ordering | Existing typed order contract | Original projected output key and independent comparator verification |
| Proved final columns alongside missing requested columns | Shared partial table contract and separate partial receipts | Complete row population and selection required; unknowns never become blanks, zero, verified upstream results or fulfilled requirements |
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
as running the original financial program. The later private characterization
receipt records separate execution of eleven reviewed, source-hash-pinned AST
declarations: nine pure helpers and the final return-ratio body with its notes
adapter. The financial body receives explicitly synthetic discovery, identity
and stock adapters; it does not exercise the original source discovery system.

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

## Remaining portable migration gaps

The following legacy capabilities are **not certified as migrated**. Current
unsupported wording or unavailable evidence fails explicitly.

1. Direct compound predicate operands without a separate
   supported `Calculate` declaration. The shared arithmetic can express the
   calculation, but that legacy surface grammar is not fully translated.
2. Natural age/expiry phrasing and multiline all/any list headings. Explicit
   relative date comparisons and inline Boolean expressions are supported.
3. Cell-referenced numeric filter bounds, inferred locale/currency conversions
   and source-specific parsing declarations beyond the current shared contracts.
4. Legacy implicit lookup-consensus rules, item alias choices, and domain-specific
   financial recipes whose full effective dependencies have not been
   characterized. Current explicit typed joins and approved mappings are
   supported.
5. The field-level partial-table gap is now closed for separately bound final
   projections and missing final measures: the compiler preserves current
   headings and physical gaps, declares absent operands explicitly, and uses
   the shared independently checked partial receipt. Missing selection, group,
   join or ordering operands still withhold the task. This closes the reviewed
   missing-stock observation, not every uncharacterized financial recipe.
6. Function-by-function equivalence for all effective legacy declarations and
   retained overridden implementations. Inventory coverage is complete; runtime
   behavior coverage is deliberately narrower and the machine-readable migration
   record reports this distinction.

These gaps block a claim of complete legacy behavioral parity. They do not
permit an incomplete audit to receive verified completion.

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
