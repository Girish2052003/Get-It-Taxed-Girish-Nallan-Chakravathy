# v0.6 desktop modes and ALIA

WPF and Avalonia share the execution-mode and ALIA logic in
`GetItTaxed.Desktop/MainWindow.Alia.Shared.cs`. Their framework-specific files
only construct controls, connect events and render native state.

## User controls

The audit page displays three explicit choices. `audit.start` receives the
selected `execution_mode`; changing a recommendation never changes that
selection. Status and history display the retained mode. Resume sends the
existing run ID, and provider reconfiguration retains the versioned mode fields
along with the original execution limits.

Deterministic and hybrid audits can start without provider profiles. A
model-planned agentic audit requires saved planner, verifier and repair roles.
The existing explicitly reviewed declarative-plan workflow remains available.
Hybrid work keeps local results when optional AI assistance is unavailable.

Mode guidance states its basis: saved provider roles, endpoint/network
permission, and actual ALIA workflow guidance. It does not claim learned mode
performance or template coverage without supporting evidence. Real
`intelligence.decision` events display the capability, reported algorithms and
summary. Hybrid escalation progress displays the requirement identifiers and
recorded reason; no simulated progress percentage is added.

The first-use ALIA review is on the audit page. A new installation displays
recommended choices; upgrades preserve existing false privacy choices. Only
the explicit **Accept and save choices** button sends consent. Automatic
library and model-data downloads are never preselected and require a reviewed catalogue
fingerprint. Source preparation has a separate disclosed permission. Refreshes
preserve unsaved drafts. Pause and workflow navigation suggestions are available
from every page, without visiting Learning.

The scoped Learning dashboard includes bootstrap provenance, graph evidence,
workflow guidance, uncertain structure, independent experiments, resource/cache
plans and actual preparation jobs. Changing company or branch clears retained
results and selections. Source folder authorization requires a retained audit
review and an explicit checkbox. Existing folders can be revoked and jobs
cancelled. Source paths are shown only in this private, intentional permission
view.

Optional local model import accepts declared HTTPS source and licence metadata.
The same optional-capability selector also accepts `model_asset` catalogue
entries. It displays the selected archive hash, source, licence and expansion
budget before installation. Manual installation sends the reviewed catalogue
fingerprint; a stale selection is rejected. Once-authorized background installs
use the same catalogue commitment and durable download budgets. Model admission
is followed by a supported encoder's bounded functional check when its libraries
are available. An unavailable or failed check stays explicitly unqualified.
Missing provenance remains explicit. The separate asset evaluation is a bounded
local functional check of supported encoders. The bundled prior is labelled as
project-authored synthetic structural training and evaluation. Neither an asset
hash nor an installed library is presented as proof of real-world model quality.

## Focused acceptance

Build the two projects using the repository's pinned SDK and package lockfiles:

```sh
dotnet restore desktop/GetItTaxed.CrossPlatform.Tests/GetItTaxed.CrossPlatform.Tests.csproj --locked-mode
dotnet build desktop/GetItTaxed.CrossPlatform.Tests/GetItTaxed.CrossPlatform.Tests.csproj --no-restore
dotnet restore desktop/GetItTaxed.Desktop/GetItTaxed.Desktop.csproj --locked-mode
dotnet build desktop/GetItTaxed.Desktop/GetItTaxed.Desktop.csproj --no-restore
```

The focused headless controls probe uses a fresh output directory and explicit
development interpreter/engine locations:

```sh
GETITTAXED_PYTHON="$PWD/.venv/bin/python" \
GETITTAXED_ENGINE_DIR="$PWD/engine" \
dotnet desktop/GetItTaxed.CrossPlatform.Tests/bin/Debug/net10.0/GetItTaxed.CrossPlatform.Tests.dll \
  /tmp/get-it-taxed-alia-controls --alia-only
```

The probe raises actual production button click events and uses the private
engine. It verifies both no-provider local modes against a planless synthetic
workbook, explicit onboarding persistence and upgrade opt-outs, branch scope,
honest bootstrap provenance, actual ML event rendering, mode advice without
switching, reviewed source authorization/revocation, retained
history/configuration, quick pause and an agentic
transport-failure/resume path. The local HTTP probe always returns 503; it is
not model inference or a quality claim.

Both installed desktop applications support a separate native check:

```text
GetItTaxed --integration-test <fresh-output-directory> --alia-only
```

That path requires the packaged private interpreter and a native GUI session.
The full existing native integration also includes these ALIA bindings. A
headless control result is explicitly labelled as headless, and a WPF
cross-target build is not reported as native Windows GUI acceptance.
