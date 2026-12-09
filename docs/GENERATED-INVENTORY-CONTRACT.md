# Generated inventory references and retained measurement compatibility

## Current generation contract

New inventory requests constrain worksheet names to names in the current workbook
and ask the model to cite delivered reference handles. A configuration-only page
may legitimately contain no financial output requirements. Period declarations
must cite the date-value evidence, rather than only the nearby period label.

The original template-reference resolver remains authoritative: schema-valid JSON
does not establish that a citation supports a claim. This change does not invent
references, turn ambiguous instructions into facts, or certify an incomplete
inventory as complete. Current ordinary planning separately permits partial work
when another pass accepted a page; both-pass failure or conflicting global scope
still pauses execution. Unresolved cells and incomplete inventory remain explicit,
and this policy is not full financial acceptance. If any inventory pass remains
incomplete, the final publication gate withholds all intended financial values,
table outputs and formula caches. Internally checked receipts remain provisional
evidence; they do not earn verified output labels or additional repair attempts.
Imported historical
coordinate/instruction citations keep their
existing compatibility path. The model's generated schema does not enumerate all
workbook reference identifiers, so its size is not proportional to every cell.
Lossless inventory batching includes this generated schema, including the current
worksheet-name set, in the engine's request-size check. Budget preflight and
request dispatch use the same checkpoint fingerprint.

## A measured page selection belongs to its original requests

Initial capacity measurement and later dispatch now construct the same initial
primary and blind inventory envelopes. A measured page selection records a
provider-independent streaming fingerprint of their roles, page numbers, wording,
payloads and generated schemas, using the captured selected page size.

Before reusing an existing measured selection, the engine compares that commitment.
A missing or changed commitment raises `PlanningContractIncompatible` for
`planning-page-selection` before inference dispatch or checkpoint creation.
Existing measurements, page layouts, request charges, attempts and checkpoints
remain unchanged. This also covers a crash after measurement was saved but before
the first inventory checkpoint was created.

Changing only a model/profile does not change this generation-contract identity.
Same-contract resumes can reuse the captured layout; the old token measurements
remain evidence about the profiles originally measured. They do not become a
claim that a newly selected model has been measured. Manual and unknown selections
remain explicitly unmeasured.

## Evidence boundary

The regression executes the actual historical selection implementation and prompt
wording against a controlled counting endpoint. It reproduces a saved measured
selection with two durable request charges and no inventory checkpoint. Before
the fix, current code reused it for a different request contract. After the fix,
reuse pauses without a network call, new checkpoint, changed receipt bytes or
budget refund.

Independent review covered pending and accepted checkpoint incompatibility,
same-contract model changes, manual/unknown selection status and cancellation.
The pre-integration Linux follow-up suite recorded 854 passing tests and 14 explicit environment
skips in `validation/engine-suite-contract-followup-0.4.0.json`. A live model must
still demonstrate complete financial interpretation separately.
