# Get It Taxed 0.2.0 — release and original-goal acceptance

The original requirements remain the acceptance authority. This corrective release must pass the Linux suite, native Windows suite, installed desktop audit, independent saved-workbook oracle and update recovery gates on the exact released commit. Published `BUILD-RECEIPT.txt` identifies that commit and workflow; `SHA256SUMS.txt` identifies installer and portable bytes. A separate signed-update workflow validates actual upgrade from 0.1.0 before activating the online feed.

## Five reported correctness failures

| Reported failure | Executable correction | Evidence |
|---|---|---|
| A=100 plus B=200 incorrectly accepted as 100 | Candidate population reconciliation rejects an omitted compatible source; explicit union reconstructs both file populations independently | `test_relations.py`: actual indexed files, compound row identity, missing partition and changed catalog tests |
| Required count classified as blank | Blind requirement inventory precedes plans; exact required targets, metrics, columns and citations must survive planning, repair and recovery | `test_compiler_v2.py`, `test_output_contract.py`, `test_planning_failure_recovery.py`: omitted count, dropped measure, altered comparator/field/citation and surviving independent task regressions |
| Largest master worksheet exceeded default budget | Lossless blank geometry, paged instructions, source families and on-demand details; no silent truncation | Private master capacity test: 32 sheets, 68,643 cells, 14 requests, maximum 30,804 prompt bytes, 485,256 conservative units including reserved output capacity |
| Groups computed but could not be published | Shared query shape/width contract, multiple measures, rectangular owned output, downstream cell selectors | `test_relations.py`, `test_service_release.py`, private source probes |
| Unresolved scalar retained 777 | Clear current outputs, remove unresolved formula cache, explanatory note; independently reopen saved package and compare every requested write | `test_publication_integrity.py`, `test_saved_report_integrity.py`, `test_validation_gate.py`, `test_planning_failure_recovery.py` |

Prompt-budget units above are conservative UTF-8 bytes plus reserved output units, not measured provider token usage. The private capacity test uses a deterministic provider double and synthetic operations; it does not claim that a real model correctly interpreted every private audit instruction.

## Corrective original-goal map

| Goal | Functional implementation and validation | Remaining acceptance boundary |
|---|---|---|
| G01 source completeness | `relations`, `relation_schema`, `catalog_proof`, `source_scope`: unions, join cardinality, indexed membership, source-class and row-role exclusions with evidence, independent reconstruction | Semantic population attribution remains a reviewed interpretation; unreadable, contradictory or unresolved source classes prevent clean acceptance |
| G02 requirement completeness | `requirements`, `planning`, `planning_recovery`: independent manifest, bound original citations, required metrics/predicates, ordered columns and measures, owner coverage, recovery of reviewed tasks, import provenance guard | No finite model pair proves every arbitrary natural-language requirement; unresolved interpretation is explicit |
| G03 large templates | `planning_context`, checkpointed document requests, compact blank geometry; private master measured within default budget | A densely populated historical report is a different workload; resource budgets remain explicit |
| G04 relational math | Typed union/join, exact duplicate policies, multiple grouped measures, group predicates, numeric and publication reconstruction | Untested arbitrary relational workloads are not certified by the fixtures |
| G05 safe output | Task geometry/precision checks, stale-output clears, formula-cache clears, notes, primary/secondary hyperlinks, source evidence index and saved-package verification | Native Excel's interactive note/link UI differs by version; workbook structures and targets are checked directly |
| G06 dates/formulas | Calendar month arithmetic, explicit period and expiry interpretation, typed ranges, supported arithmetic/date/lookup/criteria functions and independent evaluation | Full Excel/VBA/external-link/data-model compatibility is not implemented; unsupported formulas are preserved and unresolved |
| G07 bounded execution | Per-logical-cell initial+three attempts, durable counter/history, precommit publication checks, controlled acceptance revocation, stable per-branch workbook publication budget, deadlines | A final permitted attempt interrupted by a provider failure is exhausted; no invisible fifth attempt |
| G08 dynamic scope/template | Workbook-wide settings, exact aliases, source metadata scopes, renamed/moved settings and schema, added/removed sheets, changed thresholds, dependency repair | Arbitrary ambiguous changes still require evidence or interpretation resolution |
| G09 scale | Actual private multi-file indexing, 64-file relational fixture, 117 sections/801 partitions, 701 distinct schemas, paged repair context tests | No benchmark establishes performance for millions of files on Anna's hardware |
| G10 model choice | Five protocol adapters, model/reasoning/endpoint configuration, encrypted key storage, offline/LAN/online policies, protocol and interruption tests; desktop **Test configured models** uses the actual saved roles against a separate known-answer oracle | Live hosted-provider and user-local-model acceptance requires an authorized configured endpoint; no live credentials supplied in this release session |
| G11 maintenance | Byte-reproducible signed update, default stable feed, offline import, native published 0.1.0 upgrade/rollback gate and retained state | Operational status must be established by the published feed and successful update workflow, not source presence alone |
| G12 publisher trust | Optional certificate-store Authenticode signing, SHA-256/timestamp and Windows trust checks; pinned Ed25519 update authenticity retained | CA-issued certificate not supplied; do not claim a Windows-trusted publisher signature |
| G13 real acceptance | Uploaded source archive inspected privately, snapshot/index integrity, representative calculations compared with independent raw OOXML reads; completed historical workbook inspected | Historical workbook and source exports refer to different audit periods; no complete matching-period accepted baseline or live-model full-template run established |
| G14 formal closure | This original-goal map, component contracts, public workflow receipts and private acceptance records | Full original-goal acceptance cannot be marked closed while the explicit boundaries above remain |

## Native deployment gates

`build.yml` runs all automated tests on Linux and Windows. The Windows job builds a self-contained .NET desktop with its private Python runtime, installs the resulting executable, runs the installed WPF-to-engine audit, opens saved XLSX values with an independent oracle and exercises eight native activation/recovery cases.

`publish-update.yml` reconstructs the signed update from the exact tested portable bytes and public signature only. It then uses the actual published 0.1.0 private engine to verify/stage the new archive, launches the real Windows recovery component, checks provider configuration, DPAPI credential and original task counters, runs the upgraded desktop audit, rolls back and upgrades again. Only then can it publish the update asset and stable feed. Publisher private keys and customer data never enter CI.

## Private evidence handling

Real source files and the completed reference workbook stay outside the Git repository and release packages. Private source-probe manifests identify selected files and exact original row coordinates; their independent oracle reads raw source package XML without the product's index or role labels. A passing representative probe establishes those particular populations and calculations. It cannot certify all annexures or substitute a different-period total as Anna's accepted baseline.

The private archive contains 183 inputs: 182 indexed workbooks and one signature-confirmed Office owner artifact. The final index records 778,757 body candidates with no extraction errors. Ambiguous source rows remain explicit. Eight representative probes across four branch folders matched 36,902 physical detail rows, 199 groups and 398 count/sum results against an independent raw-XML reader. These are declared population tests, not a live-model interpretation of the entire master template.

## Release decision

Installer readiness, functional regressions, representative source acceptance, live-model semantic acceptance and complete professional-audit acceptance are separate decisions. The release handoff must state which gates actually completed and link to their evidence. This document does not convert an unsupported feature into an implemented requirement or authorize an all-green completeness claim.
