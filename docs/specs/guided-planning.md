# Recovering an agent inventory with shorter declarations

A full agentic run can get stuck asking for pages it has already received. A
short model response or a completed HTTP request does not establish that the
model found every output. To investigate a run, inspect its private inventory
progress, planning checkpoints and attempt counts. Keep these records local
because they can contain workbook text.

## What changes during a run

The first inventory proposal uses the ordinary measured request. On an eligible
workbook, requesting the same delivered page twice fails that attempt even if
the model changes its notes. Empty declarations that omit a prepared output or
scope without raising an issue also fail. The next two attempts can use a
smaller response schema. The original workbook evidence is delivered again.
The last inventory attempt normally uses the complete planning language.

On the third inventory attempt, a labelled form can put each original heading
or question immediately next to the model's answer. The second source-mapping
attempt can use the same presentation. Each option represents exactly one
choice from the original form, in the same order. Every choice remains
available. If a key cannot be faithfully represented or the longer request
would exceed the byte budget, the shorter form remains available. The model
must answer every question again. No earlier partial answer is copied into
the new proposal. The engine validates both spellings and checks the same
expanded declaration. These changes do not add attempts or provider calls.

When the third inventory attempt misclassifies output roles, the final repair
can ask the model to compare three complete assignments of those roles.
The assignments cover the same original locations with the same set of
roles. They compare the alignment suggested by the current workbook grammar
with shifts of one position in either direction, representing skipped or
extra locations. The comparison is skipped if an assignment repeats, any
location has a fixed answer, or the request would exceed the context limit.
The application orders options by a digest of original evidence, pass and
option contents so the choice letters are reproducible and carry no ranking.
Each model must choose one complete assignment or indicate uncertainty.
Each must also select scope, citations, policy and comparison afresh.

For two or three eligible source columns, the third source-mapping attempt
can compare every one-to-one projection after an individual column error.
The physical header and scope fields remain separate model decisions. If the
second attempt confuses scope or the role of the first row, the third attempt
pairs each original field with its physical source column number. It asks for
the row role and every mapping again. A refusal, wrong role or incorrect
scope still blocks the proposal. The final source attempt retains the full
language. For both comparisons,
the original evidence accompanies every choice. The primary proposal, blind
pass and verifier retain separate roles. Reviewers receive the actual
expanded proposal without the menu. Retained choices must reproduce the
same field decisions and expanded proposal on resume.

The agent selects the company and date citations, comparison, branch policy,
duplicate policy and role of each potential output. Every question permits an
uncertain answer. A wrong role, invented field, unrecognized key, missing
answer or uncertainty prevents acceptance of the form. The engine converts
only a valid selection into a proposed declaration, resolves each reference
against the complete delivered records and runs the normal inventory checks.
The verifier receives the complete expanded primary proposal for independent
review. A separate blind pass starts from the original evidence without the
primary proposal or its decisions.

The source form is available only after both passes completed through the
short form, with no issues and one complete group of requested outputs. The
agent chooses physical scope fields, the header role and one physical source
column for each output heading. Exact headings cannot be redirected. The
reviewer sees the proposed operations, original workbook, physical header
cells and source descriptors. An inferred source heading requires a matching
declaration in the original instructions. An unverified mapping remains a
proposal. Scope discovery, complete source reading, duplicate preservation,
formula evaluation, dependency checks, independent result verification and
saved workbook checks still apply. Narrative numbers are substitutions from
verified measures.

## Eligibility and limits

The short form covers one complete, unfragmented workbook batch containing
one detail band with contiguous headings and prepared blank cells. Other
rows are adjacent label and value pairs. The supported settings describe
a single organization, an ISO date interval, source-based branch discovery,
one positive numeric selection repeated in the detail caption, and a declared
physical source header row. The grammar accepts simple counts, sums,
averages, minima, maxima and medians, existing formulas and a short observation.
Sheet names, addresses, entity names, dates, source column order, thresholds
and requested headings come from the documents at hand.

Additional clauses, competing thresholds, unrecognized rows, hidden sheets,
notes, merged cells, validations and multi-page inventories retain general
planning. The source form additionally requires a single indexed table with
one physical heading candidate, no ambiguous preamble, unique scope columns
and one-to-one projection choices. Other source layouts retain the general
source tools. A proposed synonym still depends on semantic review. A passing
protocol double cannot establish that a live provider chose the right alias.

Each phase keeps its original checkpoint and four-attempt ceiling. Requests
consume the configured durable model budget. A disconnected reviewer can
resume the retained proposal. An incompatible contract stops without resetting
paid calls or attempts. Retained short-form decisions must reproduce the
accepted expansion. A complete failure in both independent passes still pauses
financial execution. Imported plans and other modes retain their existing
contracts.

## Reproduction

Run `python -m unittest engine.tests.test_guided_planning engine.tests.test_contextual_decisions engine.tests.test_assignment_repair` with the engine on
the Python module search path. The local protocol doubles exercise a failed
retrieval loop and real service execution, including a separate inspection
schedule with moved cells, reordered fields, duplicate events, an inclusive
threshold, a leap-day cutoff and a second office. Other cases check altered
roles and citations, interrupted review, rejected proposals, changed request
contracts and exhausted attempts. These tests use no downloaded model weights.
A fresh, source-bound real-model evaluation is required to claim live success.
The synthetic financial diagnostic records rejected stages and canonical
field identifiers where available. It omits free-text failures, raw model
replies and copied worksheet labels from those rejection records.

## Reviewing a repaired proposal

When checking output roles, the model can see whether the destination is
a blank, a blank below headings, or a cell containing a formula. On the last
comparison it can read the possible actions next to each destination if
the request fits the existing size limit. No action is preselected.

Malformed task identifiers, dependencies, operations, citations and field
bindings go through the normal rejection and repair process. A failed
attempt stays charged after restart. A changed guided response contract
pauses a retained request for review. It does not replenish its budget.
