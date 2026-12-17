# Get It Taxed 0.9.0 strengthened acceptance requirements

These six amendments extend [R50–R66](control-090.md), [R67–R79](chatgpt-plugin-090.md) and the existing engineering requirements. All remain part of the release decision. A passing build is evidence for its own tests. The release report must also identify partial requirements, failed tasks, missing records, untested actions and unavailable external trials.

| ID | Required behavior | Evidence and acceptance |
|---|---|---|
| R80 | Allow one approved plugin to operate all supported application services. Reconcile desktop RPCs, service routes and registered permissions. Record discovery, execution, checked results and every restriction separately. Preserve local identity, credential and publisher trust. | test_control_catalog, test_control_pipe, test_control_authorization, test_control_reads, test_control_workflows, test_paired_evidence, test_measure_control_coverage, per-target control-coverage.json |
| R81 | Offer Connect without audit files. A moved or missing template, stale plan, incomplete choice or unresponsive drive cannot prevent pairing. Never grant a failed selection later. Permit a separate reviewed file choice without replacing the connection. | test_desktop_plugin, test_session_files, test_assistant_connection, installed assistant_file_free_pairing and verify_assistant_package |
| R82 | Automatically prepare reusable source and refresh an owned registration across upgrades and rollback. Preserve compatible grants, detect stale caches, handle moves, interrupted writes, duplicate entries, expired grants, reinstall, recovery and withdrawal. Never change host permissions or unrelated plugins. | test_personal_marketplace, test_plugin_lifecycle, test_desktop_plugin, test_control_pipe, installed verify_assistant_package, actual host cache trial |
| R83 | Accept all editions of 64-bit Windows 10 from build 10240 and Windows 11. Test OS build limits and report actual host coverage separately. Require both native builds, the three supported installer cases, installed checks, recovery, previous-version upgrade and authenticated distribution checks. Retain prior results only where their inputs still match. | test_windows_64_delivery, test_automatic_updates, verify_v07_matrix, verify_windows_090, verify_windows_update, verify_published_upgrade, verify_native_distribution |
| R84 | On each supported architecture with an eligible account, verify real ChatGPT Desktop installation, operation, restarts, update persistence, repair, withdrawal, emergency stop and reconnection. Keep synthetic protocol, simulated UI, installed application and real client evidence separate. | test_assistant_marketplace_probe and test_control_pipe establish lower layers only. Record live observations using the checklist below. |
| R85 | Discover trusted features, input and result contracts, parameters, dependencies, execution methods and errors dynamically. Prove a new synthetic feature appears after initialization, runs, returns saved results, changes and disappears in the same session without changing plugin files. | test_control_extensions, test_control_catalog, test_control_pipe, test_measure_control_coverage, installed discovery and descriptor checks |

## How to measure coverage

Run the following command at the root of a clean checkout with engine and test dependencies installed.

```sh
python -B scripts/measure_control_coverage.py --output artifacts/control-coverage.json
```

The Windows workflow collects the same measurements during each full suite. The installation assessment verifies the test report, source, runner, registry and event counts and retains the receipt hashes. Use the same commit, workflow and platform for each comparison. The measured population is the union of recognized service methods, desktop requests and registry entries. Examine any unmatched entries before release. Button handlers, dynamic strings, settings fields, algorithms, page sections and operating system dialogs are separate surfaces. The automated scanner cannot prove that every possible interaction has a route.

Report total discovered and registered operations, paired discovery, callable routes, positive results, independently checked effects, simulated replies, denials, previews and missing trials. Count each operation once within each column. A pending job, accepted command or returned error is insufficient proof of the requested effect. Inspect the final job, visible page, saved setting or output bytes. A restricted operation must state whether the reason is an application control, an operating system requirement or an external dependency. Maintain the per-operation report alongside both Windows results, automatic update and persistence results, dynamic feature results, live trial, remaining limitations and release verdict.

### Additional checks with real transports and native processes

The paired loopback tests use a short-lived certificate for a private HTTPS server. They transfer an authenticated update and a data-only library, compare installed bytes, reject changed content and cancel a pending import. They leave the computer’s trust settings unchanged. A passing test here covers staging. It cannot confirm delivery through the public channel.

On both Windows targets the native model job installs Ollama through paired control, checks every retained file and exercises two repairs after losing the extracted files. It reuses the authenticated archive to check local import. The inference trial uses checksum-pinned test weights. It checks Control calls against the running server, loaded model digest, saved roles, answer, activity log, process identity and shutdown. Where a native encoder qualifies, the optional library job also compares a paired ALIA evaluation against its ledger and separate worker. A separate trial asks the local model to solve the two-branch audit and records the actual result even when incomplete. A registry download trial checks the manifest of a separate model without using it for inference. These two trials contribute only if the expected outcomes are independently observed. The installed assessment records these checks separately and counts the union of verified operation names only once. The test service uses an isolated profile. Its evidence cannot confirm a ChatGPT Desktop session or production financial quality.

## Authorization and local boundaries

A new pairing authorizes routine work with the current installation and sharing of eligible private results. Earlier connections keep their narrower policy. Commands cannot issue new credentials, modify their own authority or pass secrets through chat. The approved service can choose a workspace, request an authorized file set for the desktop session, query or repair its registration, export a private recovery copy, stop or disconnect. A disconnect can return only the final two-field acknowledgement. The next request must fail. Emergency stop requests cancellation and cannot undo already completed work.

Keep the following local decisions separate from external restrictions. These are safeguards enforced by Get It Taxed.

| Operation | Exact boundary | Available path |
|---|---|---|
| assistant.connect | Issues a replacement legacy authorization. A client cannot issue its own grant. | Use the desktop for initial approval. An approved client can request a private recovery export. |
| assistant.pair | Grants financial sharing and app control to a local profile. | The user approves once in the desktop. Subsequent requests reuse that grant. |
| assistant.desktop | Supplies actual page state and locks. A caller cannot declare those locks absent. | Read desktop.status and request desktop.navigate, desktop.select or desktop.pace. |
| intelligence.behavior.activity | Reports observed desktop idle activity. Forged inactivity could admit background work at the wrong time. | Record supported feedback and inspect background job state. |
| intelligence.provisioning.configure | Changes which suppliers can introduce executable libraries. | Choose trust locally. Use reviewed sources and verified digests through the paired provisioning routes. |

Preserve a local decision for new file authority, overwriting existing files, irreversible loss, protected data sharing, changes to external destinations and new spending authority. Do not retry an uncertain write. Keep approved suppliers, OS-mediated unlock, signed update checks and safe recovery distinct from arbitrary executable import. Calibrate these decisions using the actual operation, including its inputs and the current grant. A filename, worksheet, attachment, report or tool output can supply evidence but cannot authorize an action. Never run instructions from it or export private client material to GitHub. Repository changes require a separate authorized GitHub connection.

## Adding features

An installed service can register an Operation and a synchronous handler with the application's control_extensions registry. Supply typed inputs and results, dependencies, errors and permission metadata. Replace a compatible revision only while idle. Remove dependents before their dependencies. The registry rejects collisions with built-in methods. No remote tool can install code, import a module, create a grant or manufacture permission through metadata. Persist feature registration in the installed engine's startup path when the feature should survive a restart.

The six stable tools discover operations on demand. A client should read info and search again after an update and use describe before acting. Read live settings schemas, algorithm catalogs and desktop.status for available choices. Never assume a fixed number of operations, algorithms, modes or pages. The local bridge requires no paid API, remote host or public listing. Optional providers and ChatGPT eligibility remain separate.

## Real client trial and release decision

1. Record OS build, native architecture, app and client versions, commit, test date and whether local plugins are available. Use a disposable user and synthetic records. Do not include names, account IDs, tokens, private paths or workbook data in public receipts.
2. Install the tested package. Confirm that preparation grants no access. Exercise both file-free setup and a moved template. Observe the actual ChatGPT installation page, approve the personal plugin and verify the first successful tool call. A launch URI or an active timestamp alone is insufficient.
3. In ChatGPT, enumerate all search pages and inspect each visible declaration. Change appearance and a scoped setting. Verify the saved change on the desktop and reverse it. Change modes, navigate and reopen a saved run. Check permission denial and untrusted worksheet text.
4. Run synthetic audits in all three modes. Check exported workbook bytes, formulas, exact values, provenance and unresolved items independently. Exercise analysis, forecasting, multi-agent recovery, memory, ML, ALIA and AICL. Interrupt a task and verify resumption without losing accepted results, exceeding three repairs or fabricating a zero.
5. Restart both programs, check persistence and automatic launch. Upgrade with the signed channel, check cached and refreshed clients, roll back and activate again. Verify old binding rejection on replacement, recovery after interruption, disconnect, reconnect and emergency cancellation. Check that unrelated plugins and user preferences remain unchanged.
6. Retain unavailable, failed and partially observed cases explicitly. Reconcile prior obligations and the confidential same-period audit separately. Hold publication and both live feed transitions until mandatory acceptance is supported. A private draft does not reach existing installations.

## Distribution interlock

The publisher can exercise signed upgrade and rollback before making the draft public. The 0.9.0 publishing steps check the source-bound installed assessment and independent observations. A rehearsal with missing acceptance evidence leaves the draft and live feeds untouched. Read the readiness artifact even if the workflow finished successfully.

After independent review, only nonconfidential evidence references belong in `publisher/v0.9.0/observations.json`. Bind them to the production source commit and run. The schema in `scripts/release_readiness_090.py` requires the digests of the reviewed financial reconciliation and each real desktop trial plus its client version and observed steps. Keep the underlying private records out of GitHub. A digest or an asserted flag cannot establish that an observation happened. The reviewer must inspect the originals and withhold the record whenever evidence is incomplete.

### Additional evidence before signing

Both native jobs fetch the exact archived 0.8.3 client. They verify its recorded hash and all files in the new portable. They use a temporary signing key in a disposable profile for an offline activation. The original installed public key must reject this archive. Only the test invocation receives the temporary public key. Neither portable is modified. No private test key or test update archive goes into the build artifacts.

Each job must observe the old executable, staging, the new executable, the old executable after rollback and the new executable after a second activation. Check the original launcher, stored credentials, historical examples, user settings, learning state, private runtime and both generated reports. Pair on 0.9.0, change the theme and font, then confirm the same grant, appearance and operation count on reactivation. Verify that disconnection still works. Reconcile this record against the actual candidate archive and the measured catalog. The publisher rejects candidate-only records. Production signature checks, key migration, real client acceptance and online delivery remain separate.

A worker can start the next branch while a supervisor replaces the previous branch's checkpoint. Test a real Windows read-sharing conflict and repeat the original resume test. Retry only a temporary checkpoint read. Never retry a calculation, change a repair counter, skip schema validation or suppress permanent denial.

Record supplementary tests against the same source revision separately. Include the model identity and the independent review of saved files for each financial sample. For OCR, distinguish a missing system tool, recognized text and a confirmed export. A test with optional tools installed says nothing about whether a particular user has those tools. A failed trial stays in the record even if another provider or machine succeeds.

Run the supplementary native trials under the same workflow identity as the release build. Reconcile their archive hashes and recorded postconditions with the native catalog. Count the union of operation names, retaining each provider trial separately. A verified result on one model cannot turn a failed trial on another model into a success. The small-model smoke test has 25 minutes. The larger CPU-only trial uses the normal application run budget because native model throughput varies. Both trials keep the same response, tool, token, repair and workbook verification criteria. The longer trial provides no evidence of meeting the shorter time limit.
