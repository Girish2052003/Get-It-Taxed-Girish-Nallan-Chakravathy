# Saved preferences for a new audit

## Using the desktop

1. Save a company or workspace override in Workspace settings for the intended execution mode. A workspace can belong to a company or stand alone.
2. Open New audit, select the mode and choose **Use saved company or workspace preferences for this audit**. This option starts off. Opening a profile in Workspace alone has no effect on a new audit.
3. Enter the exact saved names or use **Copy names from Workspace**. Supply both names for a workspace owned by a company. Omit the workspace name for company preferences alone. Leave the company name blank for a standalone workspace.
4. Choose **Review saved preferences**. Check the source of each limit, hidden-file inclusion, model assignments and applicable network policy. A setting marked automatic is subject to capacity measurements at execution. Save any draft edits in Workspace first, then repeat the review.
5. Choose **Start audit**. On acceptance the desktop clears the selection. A subsequent audit needs a new opt-in. Changing the mode, names or account invalidates the desktop review.

Both the WPF and Avalonia screens use the same review controls. An ordinary unscoped start uses the existing application, global and mode defaults. Demonstrations and model acceptance checks have separate entry points.

## Scope and limits

The active organization and user own the preferences. Inheritance proceeds from application and factory defaults through global, mode, company and workspace overrides. The most specific requested layer must have saved overrides for the selected mode. A missing workspace cannot silently select its company. Case and whitespace matter. The same workspace name under another company identifies a different profile.

An audit applies the worker selector and limit, task and run deadlines and hidden-source inclusion. Assisted modes also take the planning-page selector and limit, tool and token limits, and planner, verifier and repair assignments. Inherited role assignments come from the shared provider settings. Readiness advice reflects the reviewed assignments and the network policy. It cannot establish endpoint availability. Deterministic execution excludes generative model requests and the profile review does not access credentials.

A preference name grants no access to additional files or services. The master and source evidence determine financial company, branches and reporting dates. Profile names never become filters or bind external references. The hidden-file choice affects discovery within the supplied evidence roots. Review exclusions in the source inventory. A profile cannot grant cloud, credential, background-processing or learning permissions. It cannot authorize an imported plan. Display and forecast options remain in their respective workspaces.

## Local engine protocol

The optional version 1 extension adds a read-only `audit.profile` method. A client with a saved company-owned workspace can send the following parameters.

```json
{"execution_mode":"deterministic","company":"Review defaults","workspace_id":"Quarterly"}
```

The result contains the scope type, mode, revision, effective limits, origin of each setting, assigned role identifiers and current network policy. The `review_sha256` digest binds these choices to the account, exact scope and relevant public provider definitions. The response omits raw scope labels, credentials and provider endpoints. The digest checks consistency. It supplies no authentication or additional permissions.

For `audit.start` supply the usual template, source and output arguments, an explicit `execution_mode` and `preference_scope` containing the same names plus the returned `review_sha256`. Omit `preference_scope` entirely for ordinary defaults. The service rejects unknown nested options, unreviewed names and stale digests before audit admission. Reopen the review after a settings revision, including changes in another scope. The service checks the review under the application lock while capturing the run.

`audit.status` includes `preference_scope` only for an explicitly selected profile. This receipt retains scope type, mode, revision, origins and review digest. It does not record the company or workspace label. The actual settings are available through `audit.configuration` and hidden-source inclusion is visible on the run. Resume retains the original inputs, scope receipt and execution settings. Later profile edits never replace them. The existing separately authorized model reconfiguration protocol remains unchanged.

## Reproducible checks

Run the following from the repository root with the engine dependencies installed. The tests generate temporary synthetic data.

```sh
PYTHONPATH=engine:engine/tests:. python -B -m unittest -v test_audit_preferences
```

`engine/tests/test_audit_preferences.py` checks exact inheritance, malformed choices, account and revision changes, provider configuration changes, hidden-file exclusions, signed amounts in separate branch workbooks and restart with identical report hashes. Hybrid and agentic runs use a local protocol fixture and inspect its requests for scope labels. These tests make no model-quality claim.

For the desktop check, use a fresh output directory and a .NET 10 SDK.

```sh
GETITTAXED_PYTHON="$(command -v python)" GETITTAXED_ENGINE_DIR="$PWD/engine" \
  dotnet run -c Release --project desktop/GetItTaxed.CrossPlatform.Tests -- \
  "$(mktemp -d)" --alia-only
```

The shared ALIA test exercises the actual review and start buttons. Inspect `audit_preference_scope` and `scoped_role_advice` inside the ALIA result. The Avalonia headless runner checks control behavior. Native WPF and Avalonia window behavior require the corresponding installed application probes on each target platform.
