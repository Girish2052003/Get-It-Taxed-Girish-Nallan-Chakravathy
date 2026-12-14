# Learning in Get It Taxed 0.6.0

Learning takes part in real audits. It helps find relevant evidence, spot patterns,
suggest document and spreadsheet roles, rank approved knowledge and order ready
work. Verified outcomes and your feedback teach later models. Your current
template, current source files and the existing independent checks still decide
every financial result.

You do not need an API key, GPU or extra ML library for the bundled methods.
All three audit modes use this same intelligence service. Full deterministic execution needs no language model. Hybrid mode can continue local work without one. Full agentic interpretation uses your chosen local or remote model. Statistical learning does not turn unreadable or ambiguous evidence into a verified answer.

**Use the application normally. You do not need to visit Learning to teach it.**
Verified audits supply checked experience automatically. The ordinary pages also
offer independent activity-learning controls. New installations show recommended choices clearly and require **Accept and save choices** before permission is granted. Existing saved opt-outs stay in force. Once authorized, page choices, permitted settings, action outcomes and app task durations can teach local preferences. Suggestions appear on the pages where you already work.
Learning remains the optional place to inspect and manage the details.

## ALIA and the three modes

AICL is still the shared learning infrastructure. ALIA extends it with a persistent per-user runtime, scoped knowledge graph, workflow prediction, evaluated model searches and proactive work. Turning off these extensions leaves the existing AICL controls available. No permission grants access to unrelated computer activity, passwords, API keys or raw keystrokes.

The first-start panel explains each choice separately: local learning, personalization, idle work, selected-source preparation, continuing after the window closes, login startup, and downloads from a reviewed catalogue. A checked recommendation is not a saved authorization. Choose the options you want and use **Accept and save choices**. Source preparation applies to folders selected after that permission or individually reviewed and authorized later; previously selected folders are not silently watched. You can revoke each folder.

The runtime yields to audits and checks CPU, memory, power, storage and deadlines before optional work. It retains interrupted jobs honestly and resumes eligible work after restart. A sleeping or switched-off computer cannot train. Closing the window permits continued work only when persistent runtime has been authorized. Login startup is a separate choice.

The day-one structural prior is trained and evaluated on project-authored synthetic layouts. It provides useful starting guidance without pretending to know a new company's financial rules. Optional pretrained semantic assets show their source, licence, exact hashes, sizes and qualification state. They need suitable installed libraries and reviewed permission; byte integrity alone does not establish semantic or financial quality.

New models use separate training, parameter-selection and final-evaluation groups. Scoped transfer, workflow transitions, task portfolios and bounded AutoML use the existing registry, workers and model store. Cancelled or revoked experiments cannot promote a model. Graph relationships and cached source features are invalidated when their supporting evidence changes.

See [the acceptance guide](V06-ACCEPTANCE.md) for what the chronological benchmarks measure, and what they do not establish.

## 1. See learning work

1. Open **Learning** in the application.
2. Choose the company used in your audit. You can also explicitly choose your
   general learning workspace for preferences that are not company-specific.
3. Read the recorded choices. Each decision says which methods ran, whether a
   trained model was used, and whether a method was unavailable or could not
   finish within the chosen limits.
4. Open the saved model list to inspect training counts, separate evaluation
   counts, measured errors and the model's status.
5. Use **Check learning** for an isolated check of all 51 bundled methods and
   real model fitting, evaluation, promotion, rejection, rollback and restart.
   This uses synthetic examples. It does not train your client models or prove
   that every future real audit will be correct.

The page also shows totals across the current user/organization workspace and
companies that already have learning activity. An empty company list can simply
mean that no real audit or approved feedback has been collected yet.

## 2. Understand the four states

| State | Meaning |
|---|---|
| Ready | The method is installed and can act on suitable current inputs without a retained trained model. |
| Awaiting evaluated model | The code is installed, but this workspace does not yet have an accepted trained model for it. |
| Active | A locally evaluated model is available. A particular request may still choose another suitable method. |
| Unavailable | A needed optional library or model is absent, disabled, incompatible or invalid. The reason is shown. |

Available code is different from a trained model. A new installation can run
retrieval, similarities, anomaly and pattern analyses immediately where the
current inputs are suitable. It cannot honestly claim to have learned your
company's document labels before seeing reliable examples.

## 3. What teaches the application

The existing audit-memory checks authenticate completed audit evidence before
it can supply learning labels. Examples include a verified document/task role,
a grounded header or record declaration, an accepted field mapping, a cited
source binding and measured task duration. A negative source label is recorded
only when verified evidence explicitly says it is a different dataset. A file
that was merely unused is not automatically a wrong file.

Approved memory and **Useful / Not useful** choices teach relevance preferences.
These remain preferences, not new financial facts. Clicking a suggested desktop
action teaches which presented action you chose. Predictions are never turned
into their own training labels. Failed attempts retain their original failure
category; a timeout does not prove a proposed financial interpretation false.

Demonstration audits and model-acceptance samples are excluded from client
training. Repeated completion or feedback with the same receipt does not teach
the same example twice, including after a restart or history pruning.

## 4. How a new model becomes active

The default minimum is 12 reliable examples, with useful label variation and
examples from at least three independent audit or feedback groups. You can
change the minimum and replay limits in Learning settings.

Earlier groups are used for fitting. Later groups are held back to evaluate the
result. A candidate must beat the training-derived baseline and the active
models on the same unseen evaluation population by the configured improvement
margin. Otherwise it is retained as rejected, and the current models remain.

Automatic promotion can be turned off. You can train and inspect candidates,
reproduce their saved evaluation, and explicitly promote an accepted model.
Imported model bytes are never directly activated. Local fitting and evaluation
must establish a new model from authorized local examples.

The default fitting budget is five seconds per algorithm action, with a bounded
number of candidates. Large optional libraries may need a larger time/memory
budget. A budget failure is visible and does not weaken the audit checks.

## 5. Continued learning, drift and rollback

New reliable feedback continues to queue fitting after the replay window fills.
The trigger uses durable insertion progress, rather than a count that stops
changing when old examples are pruned. Recent independent groups share the
replay window so one large workbook does not remove every earlier audit.

Where an adapter supports incremental learning, it can update an earlier model
only when the old fitting examples remain part of the new fitting population.
Otherwise it fits again. Models retain their parameters, implementation version,
feature contract, fitting/evaluation IDs and content fingerprints.

The system also measures predictions before adding their outcomes to training.
An increase in recent error records drift. If a retained earlier model performs
better on the same new observations and automatic promotion is enabled, the
system restores it. You can also request rollback to a valid earlier model.
Monitoring needs two complete error windows for that model. The settings reject
a history limit smaller than those windows. If other activity has filled the
bounded history before enough model observations remain, the result explicitly
says that more retained history is needed; it does not claim a drift decision.
Old evaluation examples needed by retained models remain available even when
the moving replay window has advanced.

Withdrawing, correcting or deleting approved memory invalidates derived models.
A durable revocation record covers interruptions between the memory and learning
databases. A model with withdrawn evidence cannot continue to rank new requests.

The desktop's private engine runs a small background scheduler while the app is
open. By default it checks every five seconds and waits for 30 seconds without
app input. It also checks CPU load, available memory, battery and active audits.
An unknown resource reading defers optional training. The limits can be changed
in the learning settings. Offline operation does not stop available local work.

Verified audit completion queues work, including when completion happens in a
separate audit process. It does not wait for a training run. Pending work is saved
in the private database and resumes on the next launch. Cancelled, failed,
resource-paused and interrupted jobs have distinct states. They do not become
successful training or advance its progress. The ordinary-page controls show
pending work and let you cancel it. Closing the app stops its own workers.
The separately authorized ALIA runtime can continue eligible background work
after the window closes; disabling persistent execution removes that behavior.

## 6. How algorithms are chosen

Audit components request a capability, such as relevant evidence or possible
entity matches. The registry checks executable adapters, input requirements,
local libraries/assets, trained-model availability and your disabled-method list.
Selection uses observed usefulness, errors, execution time, input features,
CPU headroom and configured limits. It can select one method, combine several
rankings, or pass an earlier result to a later reranking stage.

The modes are **adaptive**, **single**, **ensemble** and **sequence**. A sequence
really passes selected current candidates to the next method. An ensemble
combines measured results; listing several method names is not an execution.
The decision log records actual methods, versions, errors, timing, input
fingerprints and sampling boundaries. It does not copy entire source documents
or current financial values into the decision history.

The bundled inventory has 51 methods. There are 18 additional executable
adapters for optional libraries and, where needed, local model weights. See the
[algorithm specification](specs/aicl-algorithms.md) for implementations, inputs
and limitations. The domains are document, spreadsheet, semantic, retrieval,
relationships, anomalies, patterns, time, continual learning, reliability,
personalization and operations.

## 7. Safe personalization

Every existing navigation page shares the same optional behavior controls and
suggestion area: Audit, History, Providers, Local models, Runtime, Audit memory,
Learning, Updates and Diagnostics. Home, running-audit and report work stay in
their existing Audit/History views. There is no separate training task for you.
Suggestions distinguish an evaluated preference from an initial suggestion.
They can recommend your next page and previously preferred allowed settings or
available local models. You choose whether to act. A suggestion cannot rearrange
your forms, change your provider or apply settings by itself.

The collector accepts only declared event fields: page/action identifiers,
success or failure, bounded duration, a few allowed setting choices, and hashed
identifiers for offered local models. It rejects arbitrary form text. It does
not store passwords, API keys, keystrokes, report figures, file paths or activity
in other applications. Input hooks update an app-idle timer without retaining
the key or pointer content. Choices stay within the current local workspace.

Turning off behavior collection stops new events independently of verified
audit learning. Turning off personalized suggestions stops their use. **Forget
app-use learning** removes its examples and derived models. Changing workspace
discards queued old-workspace events and stale asynchronous page responses.

Usefulness feedback also changes later algorithm selection. A preference for an
interface action or a fast method is not permission to change an audit rule,
switch your AI provider, remove evidence or declare a financial result correct.

## 8. Control CPU, GPU, memory and time

The baseline prediction budget is 1.2 seconds per capability request. The default
maximum population is 128 items; results state when sampling occurred. The
original evidence remains available to the audit. Inputs, JSON model sizes,
candidate counts, event history and training populations have separate limits.

The 128-item inference budget is not a permanent first-128-files rule. A persistent
local source index rotates through files and tables, retains row progress, mixes
representative and unfamiliar examples, and samples across large tables. A later
part of SOURCE can therefore receive attention within bounded work. Index items,
stored feature bytes and scan time are limited; receipts state partial coverage.
Changed files or feature formats invalidate their old index entries. This sparse
text/feature index is an aid to retrieval, not a claim that every row has already
been read or that it is a neural embedding database. The financial engine keeps
its complete source catalogue and performs the required source checks.

The worker starts separately from the desktop/audit host. Startup has a separate
15-second readiness allowance, separately configurable from action time. Slow actions are stopped and the existing audit
workflow continues. CPU and available memory come from the existing hardware
reader. The default worker-memory budget is 1 GiB, reduced when measured available
memory would otherwise consume the configured 256 MiB reserve. Both values and
automatic resource adaptation can be changed in advanced settings.

Windows/Linux worker resident memory is sampled during actions. Crossing the
budget stops that worker. Sampling is not an operating-system reservation: it
can miss short peaks, and unknown hardware observations remain unknown. Optional
large neural libraries may need more memory than the default. Their absence or
failure does not remove the bundled methods or the original audit features.

Compatible local neural models can use a GPU when **Use a compatible local GPU
when its checks and resource limits pass** is enabled in Learning preferences.
This preference is enabled by default, but it does not install a runtime,
download weights, grant network access or enable learning that you disabled.
The existing isolated worker checks available host memory, measured CPU load,
power state and each GPU's own free memory before attempting acceleration.
Unknown readings, a small workload, low reserves or an incompatible device keep
the CPU path. Separate GPUs' memory is never added together.

| Learning preference | Default | Effect |
|---|---|---|
| Maximum GPU memory | 1,024 MiB | Caps this worker's PyTorch allocator on its selected device |
| GPU memory reserved for other work | 256 MiB | Requires that much measured free device memory before and after inference |
| Minimum text items before trying a GPU | 4 | Avoids accelerator setup for smaller requests |

GPU batches contain at most 32 items. Admission requires a successful native
matrix operation, and each completed inference synchronizes the device and
checks its measured peak allocation and remaining reserve. The decision records
the selected device, checks and fallback reason. The allocator cap does not
reserve memory against other applications or cover every vendor allocation;
existing worker time and sampled host-memory limits still apply. A recognized
device execution failure permits one CPU attempt within the same request
deadline. Invalid model bytes or untrusted code never become an automatic retry.

Full deterministic audits pin neural inference to CPU so changing GPU headroom
cannot change their inference backend. Older retained runs without accelerator
policy also retain CPU execution. Hybrid and full agentic workflows can use
the compatible accelerator route; their financial calculations and independent
verification remain the same exact execution contracts.

## 9. Add optional local libraries

Open **Local models** and expand **Learning tools and models**, or use the shortcut in **Learning**, to see optional library groups, their uses,
measured hardware information and their current missing requirements. You can
import a trusted pack, select an explicitly configured compatible download, or
provide its HTTPS URL and expected SHA-256. **Find published ML packs** explicitly
loads this version's catalogue while online, without downloading any library.
Only actually built, checked packs for the current private Python and processor
are offered. Missing compatible binary libraries stay unavailable. A trusted catalogue can be imported
without typing library commands. The app asks for permission, shows progress,
supports cancellation, and reports a failed or interrupted installation honestly.
It also lets you register a complete local model directory and remove a pack.
No optional pack is fetched merely because a recommendation appeared.

Use **Import library pack** only for an archive you chose and trust as executable
code. An optional expected SHA-256 lets you check the complete archive against a
trusted value. The importer checks its file population, hashes, links, paths,
Python ABI, process architecture and native library headers. A Linux pack must
also match the measured C runtime. Wrong-platform packs are rejected.

Packs live in the private data directory outside the signed application. The
worker imports only admitted roots; the parent does not execute package startup
hooks. A changed or invalid pack becomes unavailable. Libraries are not silently
downloaded, and package installation never edits signed application files.

For maintainers, `scripts/build_ml_library_pack.py --help` describes how to build
a pack from an already installed, trusted site-packages directory on the matching
platform/Python version. A pack's distribution metadata records actual library
versions. Native dependencies, licensing and platform support remain properties
of those chosen libraries; a Windows x64 pack is not a Windows ARM64 pack.

The published automatic catalogue currently supplies CPU libraries. GPU use
requires a compatible GPU-enabled PyTorch build imported through the same trusted
library-pack route, with its installed dependencies and a working local driver.
The native probes support the CUDA API exposed by compatible PyTorch builds,
including compatible ROCm builds; they do not establish support for every GPU or
vendor package. The unchanged admission checks, 8 GiB archive limit and 16 GiB
expanded-file limit apply. A runtime that cannot pass them remains unavailable.
No additional accelerator libraries or drivers are silently downloaded.

Pretrained adapters additionally need an explicitly configured local model
directory in `local_assets`. They use local-only loaders and do not run remote
model code. A supplied file-hash population pins model content. Tiny local test
weights establish loader/API execution only; they do not establish useful
semantic understanding or audit quality.

## 10. Keep workspaces separate

The OS account/private data directory is the outer local security boundary.
Inside it, installation, organization, user and company identities separate
learning feedback, models, decisions, approved memory and performance.
The original 0.4.x memory belongs to the default `local / local` workspace.
Changing a namespace does not move or re-approve its old knowledge.

New audits capture their learning configuration and model choices. A paused audit
continues under its original workspace, even if the current UI workspace changes.
The present global learning-off switch still stops optional new inference and
collection, including in an older captured audit. It does not rewrite saved
audit evidence or alter any financial requirement.
An old audit without the 0.5.0 learning contract keeps its old execution identity.

These are local ownership rules, not cloud account authentication or encryption
against another administrator of the same OS account. A distributed authenticated
multi-user service is a separate deployment extension, not a shipped global
service. Keep financial documents and learning exports private.

## 11. Export, import, forget and disable

Exports contain a selected scope's feature and model history, with a content
fingerprint. They exclude credentials and runtime executable packages. Imports
must match the selected organization/user/company scope. Examples become pending
unless you explicitly review them as preferences. Their old financial authority
is not inherited, and imported models are never activated. An invalid import
leaves the store unchanged.

**Forget** removes that scope's learning records, model state and decisions;
original audit reports and evidence remain. The separate Memory page controls
historical knowledge. Ordinary application upgrades preserve private data, so
approved library packs and learned models survive replacement of program files.
Older application versions only understand their original record contracts.

Turning learning off leaves the existing audit architecture operational and
stops optional new inference and collection immediately. Turning automatic
learning off stops new feedback/training. Saved observations remain inspectable
until you explicitly forget them. Compatible learning survives an application
update; incompatible feature contracts are kept unavailable instead of guessed
into a new shape. Compaction retains examples needed by live models and pinned
audit evidence. Rebuildable source indexes are not portable financial knowledge.

## 12. Correct a report during ordinary work

1. Open the audit in **History** and select its published report.
2. In the report-review area, choose the problem type and explain the method or
   evidence that needs checking. You can select a separate edited Excel copy to
   show the expected differences. Keep the original published report unchanged.
3. Save the proposal. The app shows differences but does not learn your numbers.
4. Choose **Investigate**. This starts a new normal audit against the committed
   template and source inputs. Its planner receives your answer-free method
   proposal, clearly marked as unverified. All ordinary checks and limits apply.
5. Review the independently generated report. If you supplied an edited proposal,
   the generated result must match it. Then explicitly approve the method.

Changed inputs, incomplete verification or a mismatching edited report prevent
approval. Approval admits checked methods with evidence links; it does not train
the app to reuse a replacement amount or count. The old report stays available.
Rejecting or withdrawing the correction invalidates the methods admitted through
that approval and their derived learning.

## 13. Learn which approach helped

Each decision retains the algorithms, order and allowed parameter choices that
actually ran. Verified source use and explicit exclusions can credit a matching
candidate; unrelated successful audits and merely unused files cannot. A receipt
can be recorded once. This evidence can change later algorithm and combination
choices for similar inputs. It measures observed use, not a claim that one method
caused an audit to succeed or saved a known number of paid model calls.

Planning and repair can also request current source-analysis capabilities during
an investigation. These requests retain their input/decision receipts and use
the existing model-call, context and repair budgets. Older paused runs keep their
original protocol. New runs never gain extra repair attempts by asking for ML.

## 14. Evidence and limits

[The implementation contract](specs/aicl-0.5.0.md) maps the architecture to code
and executable checks. [Release validation](RELEASE-VALIDATION.md) records what
actually passed. The installed native desktop gate exercises the real engine,
not a web mock-up. Full audit regression, saved financial outputs, native
installation, prior-client upgrades and published delivery retain their gates.

`scripts/benchmark_lifelong_learning.py` compares separate learning-on and
learning-off installations over chronological synthetic sessions. It checks a
recommendation before giving that session's feedback, then checks real saved
financial reports against independently authored expected values. Its report
includes measured timing, resources, calls and repairs; human effort stays
unmeasured. CI runs it once per final build and attaches `lifelong-learning.json`
to the source-bound release. A gain in this controlled preference scenario does
not establish gains for every algorithm or real client.

Continual learning means the application can continue collecting reliable
feedback and evaluating updates over its use. It does not promise zero future
mistakes, perfect forecasts, every document format, unlimited hardware or a
model that improves on every update. Rejected candidates and explicit fallbacks
are normal, inspectable outcomes.
