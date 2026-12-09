# Retained source population compatibility

Source extraction now preserves inferred structural rows as ambiguous candidates
in the executable population. Updating the source cache version only changes
new extraction: an older retained audit can still refer to a previously reduced
row body. Reusing an old numerical receipt does not restore those omitted rows.

Financial execution therefore has a separate compatibility gate. It checks the
complete retained inventory's table metadata for positive counts of the older
automatically excluded inferred roles:

| Older inferred role | Why new financial admission is blocked |
| --- | --- |
| `summary` | Total wording, a formula, or agreement with a preceding sum did not independently establish a row's business role. |
| `section` | A merged or isolated caption did not establish that the row could be removed from the financial population. |
| `repeated_header` | A legitimate record could contain the same values as the headings. |
| `repeated_preamble` | Repeated report text alone did not establish a safe exclusion. |
| Ordinary inferred `header_row` and its preamble | Text captions, even before numeric rows, did not establish permission to omit the first physical records. |

The gate depends on the recorded exclusions, **not solely on the extraction
version**. Intrinsically named JSON records and native Excel Table layouts
remain executable when their actual population is compatible. An old plain CSV
whose inferred heading was omitted requires fresh extraction. Native Excel
table totals use the distinct `declared_total` role and remain supported.
Current `ambiguous_*` candidates are already retained in the row body; their
ordinary grounded inclusion/exclusion rules still apply.

## Historical access and new work

Existing inventories, indexed body rows, structural evidence, reports, and
receipts remain readable as historical evidence. The compatibility gate does
not edit, migrate, reindex, delete, or relabel those original artifacts. An
explicit recheck updates current run links and output status notices so an old
report is clearly historical until current admission succeeds.

An affected retained run cannot execute or independently verify financial
results under the current engine. The scheduler checks before ledger ownership,
attempt claims, or reuse of old verified receipts. Application resume and model
reconfiguration check before changing saved settings, counters or budgets.
Explicit resume also checks formerly verified runs; there is no completed-run
shortcut. It first withholds current report links, then authenticates retained
inputs. A failed or unavailable preflight preserves the original report bytes,
receipts, task attempts and model charges while recording the current waiting
state and historical-output status.
The supervised invocation also checks after the normal committed-catalog
integrity proof and before planning or financial reuse.

An affected run receives `source_population_incompatible` with this action:
start a new audit from the current original SOURCE files. This is explicit new
work with a new input population, not a silent continuation or a reset of the
older run's spent attempts, request budget, or execution time. Changing a model
profile cannot repair an already reduced source population.

The full retained SOURCE is checked because an omitted row might contain a
company, branch, or other relevant evidence that never reached any previously
selected task. Checking only the old plan's selected tables would preserve that
selection omission.

## Bounded diagnostics and cost

The compatibility scan reads existing catalog metadata only. It does not
materialize row bodies, enumerate structural records, parse original workbooks,
or create another extraction cache. It retains the full affected-table count
and at most sixteen examples containing table hashes and inferred-role counts.
Public messages contain no source filenames, worksheet names, or financial
records. The gate supplements the existing catalog/snapshot integrity checks;
it does not weaken or replace them.

## Regression evidence

`engine/tests/test_legacy_population_compatibility.py` constructs real SQLite
row stores using the former excluded-role storage contract and source versions
v12/v13. Before the fix, the current independent verifier accepted a reduced
count of one when the physical candidate body contained two rows, in both
direct-table and relational operations. The scheduler also reused that retained
numerical receipt, and ordinary resume/model switching proceeded.

The regression suite verifies that those financial paths now refuse the old
population while named JSON records and native declared totals still execute
and verify. Old ordinary CSV headers are separately covered as omitted rows.
It also checks read-only history access, unchanged original artifacts
and durable counters, rejection before model repair spending, bounded metadata
diagnostics, and the internal Application barrier after catalog verification.
These are synthetic compatibility regressions, not acceptance of an actual
customer audit.

See [source heading decisions](specs/source-header-decisions.md) for v18 fresh
populations and [retained result rechecking](RETAINED-RESULT-RECHECKING.md) for
bounded receipt admission and current/historical report presentation.
