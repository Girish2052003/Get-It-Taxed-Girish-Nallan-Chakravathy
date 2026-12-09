# Relational source API

Query tasks retain their `aggregate`, `lookup` and `table` kinds. Each operation supplies exactly one legacy `table_id` or declarative `relation`. Shapes, predicates and projections are JSON data. No SQL or caller-provided code enters the source engine.

| Relation | Required members | Result |
| --- | --- | --- |
| `group` | `type,input,group_by,measures` | Reduces the complete scoped input before a later join or projection. Named measures support `sum,count,min,max,average,single`. Optional input filters, explicit duplicate policy and rounding apply at this stage. |
| `project` | `type,input,columns` | Produces explicitly named fields or safe arithmetic expressions from the preceding relation. Later groups, joins and outer filters can consume those values. Optional rounding is local to this stage. |
| `source` | `type,table_id` | Source records in physical row order. Optional `fields` maps logical names to physical headings. Without a map all physical headings are available. |
| `family` | `type,family_id` | Explicitly includes all indexed members of the named schema family in inventory order. Optional `member_label:{kind,value}` selects an exact source-class label. Coverage still checks excluded members. Optional `fields` resolves normalized headings independently of column order. |
| `union` | `type,inputs` | Concatenates members in declaration order. Logical field sets must match. `types` maps logical columns to `exact`, `text`, `decimal` or `date`. Decimal casts keep exact values, text keeps leading zeros, dates become ISO days. Duplicate source populations in the same union are rejected. |
| `join` | `type,left,right,how,on,cardinality` | Keyed inner, left, full, semi or anti join. Each element of `on` supplies `left,right,type`. Complete composite keys are mandatory. One-to-one, many-to-one, one-to-many and many-to-many are spelled `one_to_one`, `many_to_one`, `one_to_many`, `many_to_many`. Unique sides are checked across their complete scoped population, including unmatched keys. |

Join columns retain their logical names. Map colliding headings separately on each side. Semi and anti joins expose left fields. A left or full outer join can project an unmatched field with an explicit table column `nullable:true`. A genuinely missing source value remains missing. Multi-column joins use tuple keys and exact matching unless a type conversion is declared. Each join enforces both matched-pair and output-row budgets. The default `context.settings.relation_max_rows` is 1,048,576 per join. Excel destination grid limits and configured worker timeouts also apply.

Example of summing two source partitions after binding changed headings:

```json
{
  "type": "aggregate",
  "relation": {
    "type": "union",
    "types": {"amount": "decimal", "ref": "text"},
    "inputs": [
      {"type": "source", "table_id": "<first catalog ID>", "fields": {"amount": "Net", "ref": "Item"}},
      {"type": "source", "table_id": "<next catalog ID>", "fields": {"amount": "Total", "ref": "Code"}}
    ]
  },
  "aggregate": "sum",
  "field": "amount"
}
```

## Source coverage and evidence

Schema family identities are SHA-256 fingerprints of record type plus sorted normalized heading names. Source identities additionally include relative path, source-content hash and table ordinal. Identical bytes under two inventoried paths represent two physical inputs. Row references concatenate ordered `[table_id, original_row_number]` pairs, preserving native coordinates even when partitions and both sides of a join contain row 2.

Every query, including a legacy single-table query, scans structured catalog descriptors for unaccounted compatible populations. Identical layouts, supersets, all queried physical fields, or strong overlap after a heading change can identify candidates. Distinct named Excel tables in one workbook carry a native boundary for nonidentical schemas. Equal widths alone carry no dataset semantics. An unaccounted compatible candidate yields `ambiguous`. The engine never concatenates it implicitly. Fully renamed schemas with no shared physical evidence require an explicit reviewed logical mapping. No schema similarity test establishes arbitrary business equivalence.

A reviewed `population_exclusions` entry can distinguish a different source class using its indexed source labels and the actual template:

```json
{
  "table_id": "<candidate ID>",
  "reason": "different_dataset",
  "requirement": {"sheet": "Instructions", "cell": "A1", "text": "Total outbound orders."},
  "selected": {"table_id": "<included ID>", "kind": "preamble", "value": "Outbound orders"},
  "candidate": {"kind": "preamble", "value": "Return credits"}
}
```

Use `header`, `preamble`, `sheet` or `native_name` for both source labels. Labels must match the captured metadata on both sides. The selected label or an optional selected `term` must appear as whole words in the actual task requirement and in the included source label, and must distinguish the candidate. A `family_id` in place of the candidate `table_id` covers only members matching its cited candidate label. Any residual candidate is still checked. Filenames, untraced assertions, or equal headings across two files cannot justify this exclusion. The planner and semantic reviewer assess whether the distinguishing label matches the intended dataset. Alternatively a literal static template directive can identify an excluded source: `Exclude source {"path":"other.csv","sheet":null,"table_no":0}`. Its entry contains `table_id,sheet,cell,text`. Duplicate/selected exclusions fail.

## Scope and calendar

Source/family leaves accept `scope_fields` (logical names), `scope_evidence`, and an optional `date_format`. An active company, branch or period needs one binding per input. The operation's row bindings are inherited unless the leaf supplies its own. Filtering happens before joins, preventing a matching key in an unrelated branch from contaminating the calculation.

`scope_evidence` binds a dimension to source metadata. A preamble locator specifies its actual one-based source `row,column`. A `path_component` locator specifies a zero-based `index` into root-relative path components. Optional literal `prefix,suffix` delimiters must match the real text. For entity or branch names an optional `identity` must occur at word boundaries in the source label. The actual extracted identity is then compared with the checked scope and aliases. The receipt includes locator, raw label and resolved identity. A manufacturer column in the data does not override an explicitly evidenced source producer identity.

```json
{
  "company":{"kind":"preamble","row":1,"column":1},
  "branch":{"kind":"path_component","index":0},
  "date":{"kind":"preamble","row":2,"column":1,"mode":"interval"}
}
```

A date binding reads an independently identifiable source reporting period. `interval` includes fully enclosed windows, excludes disjoint windows and rejects partial overlap unless the query instead supplies a usable row date. Where applicable inputs declare reporting intervals, those intervals collectively must cover the requested bounded period. Adding a point-in-time snapshot cannot fill an uncovered interval. `as_of_start` and `as_of_end` require the stated single-day snapshot to match that boundary. `as_of` tests the day for inclusion in the audit interval. A task cannot equate missing scope evidence to a zero.

A date predicate accepts an ISO literal grounded in the template dates or a calendar-relative bound such as `{"base":"period_end","months":3,"end_of_month":false}`. Nonzero offsets need a cited month duration. Numeric source predicates and grouped numeric filters likewise use actual template grounding.

## Grouping and publication

`group_by` on an aggregate produces one column per key followed by its reduction. Instead of `aggregate,field`, grouped operations may supply `measures:[{heading,aggregate,field?},…]`. `count` counts rows. `sum,min,max,average` use the actual operand field. The operation's explicit rounding policy applies to its reductions. `having` uses normal predicates on group keys, `$aggregate` for a single reduction, or named measure headings. Predicates compare the computed reduction after its declared rounding. The receipt lists each group's complete input-row identity list and inclusion verdict. Counts, projections and final geometry are independently reconstructed.

Rows preserve duplicates unless `deduplicate:true` requests whole-record deduplication or `deduplicate_by:[fields…]` requests retaining the first selected row for each explicit key. Input order is deterministic. Removed identities remain in the receipt. An empty grouped or table body has `outcome:"no_matching_records"` and contains only requested headings. With headers disabled it has zero writes. `matching_records` counts selected source/relation rows, while a group's `output_records` counts published groups after HAVING. A verified empty result can therefore still have source matches.

Tabular operations can declare `column_offsets:[0,1,3]` to publish their three logical columns at the target's first, second and fourth physical columns. For example, a target of `B4` writes `B`, `C` and `E`, preserving `D`. Offsets are exact nonnegative integers, begin at zero, strictly increase, match the output-column count and remain within the Excel grid. Omission retains a contiguous layout. The same mapping applies to optional heading rows, detail rows and final grouped outputs; it does not change intermediate relation field names or values.

Each independently inventoried `output_columns` entry can declare `column_offset`. Its own exact current heading citation must establish that physical position. A complete, uniquely cited same-row header sequence aligned with the declared target column also supplies its positions automatically; the inventory does not compact out blank spacers. Ambiguous or narrative-only citations cannot justify a new physical offset. Contiguous legacy inventories and deliberately relocated narrative layouts retain their existing contract. Requirement matching and repair validation preserve physical positions as well as headings and calculation roles. The independent writer reconstructs the physical destinations separately from the production grid; output ownership and formula dependencies use the selected columns, not the whole span across their gaps. Existing spacer values and formulas are not table outputs and cannot be cleared as stale table values.

## Aggregation before a join

A final grouped output cannot undo duplicated values caused by joining populations at different granularities. A `group` relation makes the reduction an explicit input to the join:

```json
{
  "type": "group",
  "input": {"type": "source", "table_id": "<current catalog ID>"},
  "group_by": ["Product"],
  "measures": [
    {"heading": "Total", "aggregate": "sum", "field": "Amount"},
    {"heading": "Records", "aggregate": "count"},
    {"heading": "Stock", "aggregate": "single", "field": "Closing stock", "value_type": "decimal"}
  ]
}
```

Each group has at least one key and one named measure. Measures cannot overwrite keys or one another. `count` has no operand field; all other measures require one. Numeric reductions use exact decimal arithmetic. A repeating average requires an explicit `rounding:{places,mode}` at this stage. The outer operation's rounding does not silently alter an inner reduction. Empty inputs produce no groups; they do not manufacture a zero-valued group.

`single` is a checked consistency assertion for a value repeated across detail rows. Every input must contain an available value, and all values must agree. It supports explicit `value_type:exact|text|decimal|date`, defaulting to exact comparison. Decimal `13` and `13.0` agree when decimal comparison is selected. Conflicting snapshots, missing values and unavailable formula cells fail. It does not choose a first, minimum or maximum value merely to hide disagreement.

Optional `filters` use the ordinary predicate grammar on the group's input fields. `deduplicate:true` or `deduplicate_by:[fields]` applies to the selected logical input records before reduction only when explicitly declared. An outer operation's duplicate rule applies to its final relation and cannot retrospectively remove input records already summed. A plan must state the intended stage and retain the fields that define record identity. Whole-record deduplication rejects compared fields with unavailable formula/error values; two unknown values are not proof of equality. Ordinary physically blank values remain comparable. Explicit observed keys, or a preceding projection of the intended comparison fields, define a narrower comparison without claiming unknown values are equal.

Group keys retain exact wire identity, including leading-zero text. Results follow first input occurrence order. The production implementation partitions by exact key tokens; the independent verifier sorts those tokens, reconstructs partitions, restores first occurrence order and recalculates measures using the independent arithmetic path. Every stage records all input identities, selected positions, exclusions, group membership, reduced values and output provenance. Each physical occurrence remains in lineage, including repeated occurrences introduced by an explicitly declared join.

Group and project outputs obey `context.settings.relation_max_rows`, as joins do. Reducing a large input into fewer groups does not impose a new business limit on source files or records. Scope, deadlines and available memory still constrain execution.

## Derived fields between relations

A `project` node takes `input` and `columns:[{heading,field|expression,value_type?,nullable?,unit?}]`. Output headings must be unique. Expressions use the existing bounded arithmetic/formula grammar with the preceding input fields and the operation's checked template constants. They cannot reference another column being created by the same project node; use another explicit stage for that dependency. Constants cannot replace any input or intermediate field.

`value_type` may be `exact`, `text`, `decimal` or `date`. Decimal values stay exact wire strings; the final table projection still declares `value_type:decimal` when publishing numeric workbook cells. `nullable:true` is allowed only on a direct field projection and only passes through a proven outer-join absence. A physically blank or unavailable source operand remains unresolved. Every source variable referenced by a derived expression must be available; the stage cannot conceal a missing operand in an unchosen expression branch. A zero denominator is an arithmetic error under the ordinary expression semantics, never an implicit zero ratio.

Outer filters can compare a derived ratio or margin, and an outer table can publish those filtered records. All nested expression numbers, generated function text and numeric/date filter values pass the same original-template grounding as direct table calculations. Scope and compatible-population checks still reach every physical source below the transformations. Grouping or renaming cannot hide an omitted partition. The verifier reconstructs projection columns with the independent evaluator and compares the complete stage receipt as well as the final saved values.

The synthetic `test_relation_stages` suite covers a one-item amount of 100 and two related rows of −20 and −10: reducing both inputs first yields 30%, while a raw join followed by summation would incorrectly yield 15%. The initial fixture explicitly supplies its percentage formula; separate tests use ordinary percent-bearing wording and the bounded unit contract below. The suite also checks conflicting repeated values, exact/repeating arithmetic, duplicate policies, cardinality, resource limits, missing/zero operands, nullable outer fields, tampered lineage, omitted populations and historical-method redaction. These are generic operations, with no company, report-family or annexure-specific selection rules.

## Percentage quantities and comparison

Numeric columns can declare `unit:"fraction"` or `unit:"percent_points"`. A fraction of `0.30` and percentage-point quantity `30` represent the same percentage. A direct field projection inherits a known unit; an explicit declaration cannot contradict it. Groups preserve consistent operand units, and conflicting or partly unknown units cannot be summed as though they were alike. Join-key unit compatibility and duplicate identity retain this distinction. Decimal precision and unit scale are separate concepts.

A predicate with `value_type:"percentage"` requires an explicit percentage literal, for example `{"field":"Rate","op":"gt","value":"25%","value_type":"percentage"}`. It interprets that threshold as the exact fraction `0.25`, and requires an actual matching percentage in the task's cited template text. The same number in unrelated count wording is insufficient. `%`, `percent`, `percentage` and `per cent` suffixes are recognized. The left operand is an observed fraction, an explicit percentage string, or a known `percent_points` quantity converted by its unit. A plain untagged numeric left operand is interpreted as a fraction by this declared predicate; the planner must establish that field's current meaning.

The safe audit-expression primitive `PERCENT_POINTS(numerator,denominator)` computes the exact ratio in percentage points. It requires a real percentage indication in the current template citations. It does not permit unrelated numeric literals, invent a denominator, supply missing values or catch a zero denominator. Repeating results require an explicit rounding policy when materialized as decimal values. Its arithmetic runs through the two existing independent exact evaluators. It is an audit-expression primitive, **not an Excel function**: an existing workbook formula `=PERCENT_POINTS(...)` remains unsupported.

Known unit inference follows supported arithmetic and unit-preserving wrappers such as `ABS`, `ROUND` and `IF`; a point result cannot be relabelled as a fraction. A transformation whose percentage-unit meaning is not defined fails explicitly. This is a finite unit contract, not universal dimensional analysis.

Presentation rounding can change a threshold result and must be declared at the correct stage. At the expression-execution level, a derived Boolean such as `=[Returned]/[Sold]>25%` uses exact rational comparison before decimal materialization, and tests distinguish values immediately above, exactly at and immediately below the threshold. The independent requirement mapper currently accepts the direct cited percentage predicate; it does not certify that an outer `eq:true` filter on a derived Boolean is equivalent to that requirement. Such an expression alone cannot close the independent requirement gate. Neither a native calculation oracle nor matching arithmetic removes the need to verify the current source-field meaning and complete population.

## Integration and verification

- `contracts.query_is_tabular(op)` and `query_output_width(op)` provide publication shape and cell ownership even when the body has no rows.
- `relations.schema_family_id(table)` and `validate_query_schema(op,inventory)` expose bounded catalog planning and return the input logical column names. `query_scope_inputs(op,inventory)` expands physical source/field mappings with `table,scope_fields,date_format,scope_values`; `query_scope_bindings` returns the simpler table/column pairs.
- `relations.verify_catalog(inventory)` hashes the source snapshots and indexes, authenticates all catalog ordinals, metadata and row counts, and returns a commitment. The runner can supply this as `context.verified_catalog_sha256` after verification. Without the commitment each independent verification checks the complete catalog. The checker always rehashes the inputs it actually reads.
- The writer hashes typed join keys. The checker independently sorts those keys, binary-searches equal-key ranges, verifies multiplicity, reconstructs the projected join positions, and checks all source/selection/group/geometry receipts. Source filters use separate row-wise and column-wise paths. Financial reductions use rational arithmetic and independent scaled integers.
- Data and evidence for a task occupy memory proportional to its selected population and join-pair ledger. Exceeding a join budget yields `resource_limit`. Unsupported formats and semantics, unrecognized natural-language dataset descriptions and missing source files remain distinct from proven no-match results.

## Detail records in grouped exports

Ordinary inferred headings and preceding preamble remain candidate records in
v18. A source/family `header` decision binds exact physical rows/cells to the
current requirement with explicit `record` or `header` modes. This interpretation
precedes detail-key classification and scope/context derivation; it does not
weaken the existing identifier rules below. See
[the source-header contract](source-header-decisions.md) for closed fields,
independent reconstruction, family checks and retained-inventory compatibility.

The index retains candidate section, header and summary records with their physical row and the reason for uncertainty. Source/family leaves can define a positive detail identifier for a reviewed task:

```json
{
  "detail_key": {
    "fields":["Invoice"],
    "exclude_roles":["ambiguous_summary"],
    "requirement":{"sheet":"Instructions","cell":"B1","text":"Count detail entries with an Invoice. Omit summary rows with a blank Invoice."}
  }
}
```

The check binds the citation to the actual task and template. Use logical field names from the instruction and map them to the observed physical headings. Every ordinary detail must carry all identifiers. An uncertain line can be excluded only if it has an approved structural role and every required identifier is physically absent. An extraction error or a source formula cannot stand in for a blank. Partially populated keys, unapproved roles, unavailable keys, or the absence of any positive example leave the query unresolved. Evidence records each excluded physical row, original structural reason and every inspected identifier. The verifier reconstructs these classifications separately. Confirmed source-native structural records remain in the indexed structural ledger.

An optional `include_roles` list explicitly permits uncertain rows whose complete cited identifiers are physically populated. Its allowed role names are the same three ambiguous roles. For example, a template requiring every transaction with a Customer identifier, explicitly including the customer named Total, can use `fields:["Customer"], exclude_roles:[], include_roles:["ambiguous_summary"]` with that exact current instruction citation. The total-like name and coincident amount no longer remove the transaction. Omitting `include_roles` preserves the old exclusion-only behavior. A partial key, an unavailable key or a role absent from the relevant permission list remains unresolved. Execution and independent verification both reconstruct the full physical population and the saved selection evidence.

Detail identifiers must map to physical source fields. A derived section value cannot decide whether its own heading is a transaction. For `context_fields` with `kind:section`, a fresh merged single-text `section_candidate` supplies context only after the cited detail-key rule independently establishes its exclusion with blank physical identifiers. A candidate explicitly admitted as detail never becomes a section. Unpromoted section/header candidates and excluded isolated-text boundaries interrupt inherited context, so a later transaction cannot silently retain an earlier account or branch. Receipts bind each promoted section to its physical row, inspected key and current requirement; retained older `section` records are separately labeled `legacy_index_section`, without claiming that their earlier inference meets the fresh population contract. Scope discovery applies the same detail classification and actual-template grounding before deriving companies or branches. Approved positive candidates contribute their scopes; unresolved populations and unavailable scope fields produce explicit scope issues instead of disappearing.

## Independent worksheet probe

`PYTHONPATH=engine python scripts/acceptance_probe.py --inventory INVENTORY --manifest MANIFEST --output RESULT` compares a privately declared grouped query to original XLSX ZIP/XML. The manifest contains `template_path` and `cases`. Each case supplies `id,scope,task,oracle`. The oracle declares an explicit independent `sources` list (root-relative path, worksheet, header row, optional last row, logical-to-physical field map, optional exact cell citations), `required_fields`, `group_by`, and `measures` of count/sum. Optional `skip_merged_sections` accepts a single nonformula label anchored in a horizontal merge. Optional `skip_labeled_totals:{label_field,labels,blank_fields}` identifies independently declared summary lines. Unexplained rows or formula/error operands fail this comparison. The checker reads original package XML and exact decimal spellings independently of the extraction index. It compares all group keys/quantities and each original path/worksheet/SHA-256/row identity, and exits nonzero on any failed case. Keep client manifests, source names, template statements and detailed results private.
