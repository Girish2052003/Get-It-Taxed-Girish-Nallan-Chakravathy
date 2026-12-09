# Branch integration audit

All 23 reviewed remote branch heads passed Git ancestry checks against local integration checkpoint `1800e42b59407aacdc0007480d41c213c078ace0`. This checkpoint records the ancestry review. The final publication commit must preserve the reviewed application tree and original branch histories. Exact-source workflow receipts identify that commit and establish native validation, remote branch cleanup, and publication.

| Branch | Reviewed head | Preservation decision |
| --- | --- | --- |
| `benchmark/financial-workbooks/e21` | `28c7a50b2e544f67f2f6c8f811f1b1609768e8f5` | Preserve the isolated million-workbook financial experiment and independently source-bound 10,000-workbook and live-model receipts. |
| `benchmark/unique-workbooks/e21` | `3bfc08721d39aaff147ad05c6c11644425730910` | Preserve the independent unique-workbook benchmark and its workflow. |
| `build/0.3.0-audit-memory` | `f8ac00ac756cc4e4c60f136f9f0be70b7ee9fcc5` | Already reachable from the reviewed main. |
| `build/0.3.0-crt-probe` | `19b769535f417f8c76506126d74bcea081f31faa` | Already reachable from the reviewed main. |
| `build/0.3.0-native-final` | `b4e282298137be141a5130c913c9a1ac78fe325f` | Already reachable from the reviewed main. |
| `build/0.3.0-platforms` | `9fc54b1bc19078b41ac5dda0be93ad12531bfc46` | Already reachable from the reviewed main. |
| `build/0.4.0-acceptance` | `98b009724bbf742c0ed04c3cb88aee4d8068a962` | Preserve acceptance work through the combined financial history. |
| `build/0.4.0-acceptance-combined` | `0215a80fe3c4bb006981d62ebba9b50d231f87d2` | Preserve the combined acceptance history, shared with the financial branch. |
| `build/first-deployment` | `76096871104d9b10893df1ade761e2cf53d938bc` | Already reachable and retained by v0.1.0. |
| `build/release-0.2.0` | `58d0068804fc4270e8b0472d641f9628a1a756da` | Already reachable and retained by v0.2.0. |
| `build/verified-platform-e21` | `edd15e544dc86d84648f381cd21a8d730958d381` | Integrate runtime library observations and credential fixture coverage. |
| `build/windows-linux-completion-20261209` | `412ada041a60b096a8873f84027edc75899b01da` | Integrate Windows/Linux compatibility and installer work, checkpoint retry, and benchmark cleanup. |
| `build/windows-linux/verified-completion-e21` | `176ba0c5f7d61398ee8b6a9b29144621c8fdac60` | Integrate capacity-aware repair accounting, source population and text fidelity, and the hosted financial-scale gate. |
| `diagnostics/arm-migration` | `300a92ae6b6d0c025b959177ec24559632ef8be0` | Preserve the historical ARM migration diagnostic workflow. |
| `diagnostics/mac-readiness` | `729ef6c171c4a71f76f10d6cb7797e6012be0b12` | Preserve the historical Mac diagnostic outside current release acceptance. |
| `diagnostics/managed-model` | `8a243cb800e61805e8b78481215578f8972f49f7` | Already reachable from the reviewed main. |
| `main` | `4d8576e4df0fb93e7187e63a845629614732171f` | Retain the primary branch and its published history. |
| `review/0.4.0-combined-edge-cases` | `8d57e3eac92a908003899bf6b7bab0c9ca2ca5c6` | Preserve PR #4 prefix-row and explicitly anchored century handling and tests. |
| `work/0.4.0-financial-acceptance` | `0215a80fe3c4bb006981d62ebba9b50d231f87d2` | Preserve the combined acceptance history and reviewed financial planning behavior. |
| `work/0.4.0-mixed-heading-evidence` | `fc9f24616366e289bfc67104328cca50d92e3570` | Preserve PR #2 evidence and tests with the broader combined heading implementation. |
| `work/0.4.0-streamed-json-source` | `252c0a74e3da934fc32d9787cf8c5b4e63c23020` | Preserve PR #1 streamed named JSON ingestion and tests. |
| `work/0.4.0-xlsb-evidence` | `6aa7880fa8ff700aab546fb81426c232eb1f6c48` | Preserve PR #3 source-only XLSB parsing, evidence, and interoperability tests. |
| `work/corrective-0.2.0` | `37e04df7b4905ddd3464195d29b59831420de3f5` | Already reachable from the reviewed main. |

## Concurrent follow-up review

After the reviewed tree was published as main `a346805c77f2c19ac25d28b2c3fc1a582e7458ce`,
`build/windows-linux/verified-completion-e21` advanced from `176ba0c` to
`69c7a1652b1c7f1b2f5abb94531527d0712801df`. The follow-up was fetched and integrated;
all 23 live branch heads passed ancestry checks against local checkpoint
`03f8131`. Its new generated-reference and retained-request contracts, isolated
hardware probes, SQLite fixture correction and original source-bound receipts
are preserved. The semantic merge shares the actual generated schema across
request sizing and dispatch and shares request identity across capacity preflight
and resume. The main-specific storage probe now uses the same isolated engine
import boundary. Earlier measurements above remain identified by their original
heads; the JSON audit records this additional review separately.

The live cleanup workflow repeats enumeration and ancestry checks against the
successfully tested final main. A later unmerged branch update blocks deletion.

## Release tags

| Tag | Retained object |
| --- | --- |
| `v0.1.0` | `76096871104d9b10893df1ade761e2cf53d938bc` |
| `v0.2.0` | `58d0068804fc4270e8b0472d641f9628a1a756da` |
| `v0.3.0` | `62339d7e1fdfb9e3ba3ed5a9cc03dd307a9451dc` |

## Conflict resolutions

- Source integration keeps streamed JSON, source-only XLSB, mixed-heading evidence, prefix-row handling, and OOXML cached-computation protections. The combined index uses a common reader revision and checks retained source evidence before reusing it for a new execution.
- Financial planning preserves partial page recovery and strict validation for imported inventory plans. Separate table populations with incompatible filters remain unresolved with their citations, and retained planning attempts and provider budgets carry forward on resume.
- Windows/Linux verification combines distro, libc, ABI, and library observations with strict payload checks. Fresh Linux execution receipts bind the kernel-observed executable and digest to the tested ABI, with translation status unknown where evidence is unavailable. The merge retains the owned credential fixture, bounded Windows checkpoint retries, and output containment checks.
- Benchmark and diagnostic histories remain available with their own workload scope and evidence. The latest benchmark delta closes application, stream, and database resources on success and failure.

## Cleanup and release gates

The release build requires the engine, 10,000-workbook synthetic financial execution, native, and universal build and install gates before branch cleanup. Cleanup checks that the live main SHA equals the tested SHA, verifies every current branch head is reachable from it, and applies branch deletions in one atomic Git push with an explicit lease for each deleted ref. It then verifies that the sole remote branch is still the tested main. Tags are outside the deletion set.

Draft creation, release promotion, and stable-feed activation each require a fresh sole-main check at the applicable tested SHA. The feed push also leases main at that SHA. The Git ref push and GitHub release operations are separate, so the workflow checks current remote state at each gate.

The reviewed identities and ancestry results are available in [branch-integration-20261209.json](branch-integration-20261209.json).
