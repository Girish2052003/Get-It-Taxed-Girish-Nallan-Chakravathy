# Learning in Get It Taxed 0.5.0

Learning takes part in real audits. It helps find relevant evidence, spot patterns,
suggest document and spreadsheet roles, rank approved knowledge and order ready
work. Verified outcomes and your feedback teach later models. Your current
template, current source files and the existing independent checks still decide
every financial result.

You do not need an API key, GPU or extra ML library for the bundled methods.
The audit's language-model interpretation still needs your chosen local or remote
model, just as before. Statistical learning complements that model and the audit
core; it does not make unsupported documents readable by itself.

## 1. See learning work

1. Open **Learning** in the application.
2. Choose the company used in your audit. You can also explicitly choose your
   general learning workspace for preferences that are not company-specific.
3. Read the recorded choices. Each decision says which methods ran, whether a
   trained model was used, and whether a method was unavailable or could not
   finish within the chosen limits.
4. Open the saved model list to inspect training counts, separate evaluation
   counts, measured errors and the model's status.
5. Use **Check learning** for an isolated check of all 45 bundled methods and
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

New reliable feedback continues to trigger fitting after the replay window fills.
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

The bundled inventory has 45 methods. There are 18 additional executable
adapters for optional libraries and, where needed, local model weights. See the
[algorithm specification](specs/aicl-algorithms.md) for implementations, inputs
and limitations. The domains are document, spreadsheet, semantic, retrieval,
relationships, anomalies, patterns, time, continual learning, reliability,
personalization and operations.

## 7. Safe personalization

The Learning page can suggest its existing review, train and check actions.
Suggestions use the current workspace and can improve from your actual choices.
The page distinguishes a learned suggestion from one made before an evaluated
preference model exists. A suggestion never performs an action automatically.
Only known desktop actions can be clicked; model text cannot become a command.

Usefulness feedback also changes later algorithm selection. A preference for an
interface action or a fast method is not permission to change an audit rule,
switch your AI provider, remove evidence or declare a financial result correct.

## 8. Control CPU, memory and time

The baseline prediction budget is 1.2 seconds per capability request. The default
maximum population is 128 items; results state when sampling occurred. The
original evidence remains available to the audit. Inputs, JSON model sizes,
candidate counts, event history and training populations have separate limits.

The worker starts separately from the desktop/audit host. Startup has a separate
five-second readiness allowance. Slow actions are stopped and the existing audit
workflow continues. CPU and available memory come from the existing hardware
reader. The default worker-memory budget is 1 GiB, reduced when measured available
memory would otherwise consume the configured 256 MiB reserve. Both values and
automatic resource adaptation can be changed in advanced settings.

Windows/Linux worker resident memory is sampled during actions. Crossing the
budget stops that worker. Sampling is not an operating-system reservation: it
can miss short peaks, and unknown hardware observations remain unknown. Optional
large neural libraries may need more memory than the default. Their absence or
failure does not remove the bundled methods or the original audit features.

## 9. Add optional local libraries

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

Turning learning off leaves the existing audit architecture operational. It stops
new learning decisions for new runs and uses the existing workflow. A retained
audit continues with its captured configuration, which is part of its evidence;
start a new audit when changing that configuration should apply to execution.

## 12. Evidence and limits

[The implementation contract](specs/aicl-0.5.0.md) maps the architecture to code
and executable checks. [Release validation](RELEASE-VALIDATION.md) records what
actually passed. The installed native desktop gate exercises the real engine,
not a web mock-up. Full audit regression, saved financial outputs, native
installation, prior-client upgrades and published delivery retain their gates.

Continual learning means the application can continue collecting reliable
feedback and evaluating updates over its use. It does not promise zero future
mistakes, perfect forecasts, every document format, unlimited hardware or a
model that improves on every update. Rejected candidates and explicit fallbacks
are normal, inspectable outcomes.
