# Relational source API

Query tasks retain their `aggregate`, `lookup` and `table` kinds. Each operation supplies exactly one legacy `table_id` or declarative `relation`. Shapes, predicates and projections are JSON data. No SQL or caller-provided code enters the source engine.

| Relation | Required members | Result |
| --- | --- | --- |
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

## Integration and verification

- `contracts.query_is_tabular(op)` and `query_output_width(op)` provide publication shape and cell ownership even when the body has no rows.
- `relations.schema_family_id(table)` and `validate_query_schema(op,inventory)` expose bounded catalog planning and return the input logical column names. `query_scope_inputs(op,inventory)` expands physical source/field mappings with `table,scope_fields,date_format,scope_values`; `query_scope_bindings` returns the simpler table/column pairs.
- `relations.verify_catalog(inventory)` hashes the source snapshots and indexes, authenticates all catalog ordinals, metadata and row counts, and returns a commitment. The runner can supply this as `context.verified_catalog_sha256` after verification. Without the commitment each independent verification checks the complete catalog. The checker always rehashes the inputs it actually reads.
- The writer hashes typed join keys. The checker independently sorts those keys, binary-searches equal-key ranges, verifies multiplicity, reconstructs the projected join positions, and checks all source/selection/group/geometry receipts. Source filters use separate row-wise and column-wise paths. Financial reductions use rational arithmetic and independent scaled integers.
- Data and evidence for a task occupy memory proportional to its selected population and join-pair ledger. Exceeding a join budget yields `resource_limit`. Unsupported formats and semantics, unrecognized natural-language dataset descriptions and missing source files remain distinct from proven no-match results.

## Detail records in grouped exports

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

## Independent worksheet probe

`PYTHONPATH=engine python scripts/acceptance_probe.py --inventory INVENTORY --manifest MANIFEST --output RESULT` compares a privately declared grouped query to original XLSX ZIP/XML. The manifest contains `template_path` and `cases`. Each case supplies `id,scope,task,oracle`. The oracle declares an explicit independent `sources` list (root-relative path, worksheet, header row, optional last row, logical-to-physical field map, optional exact cell citations), `required_fields`, `group_by`, and `measures` of count/sum. Optional `skip_merged_sections` accepts a single nonformula label anchored in a horizontal merge. Optional `skip_labeled_totals:{label_field,labels,blank_fields}` identifies independently declared summary lines. Unexplained rows or formula/error operands fail this comparison. The checker reads original package XML and exact decimal spellings independently of the extraction index. It compares all group keys/quantities and each original path/worksheet/SHA-256/row identity, and exits nonzero on any failed case. Keep client manifests, source names, template statements and detailed results private.
