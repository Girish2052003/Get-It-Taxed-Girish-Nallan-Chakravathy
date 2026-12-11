# Publisher key handoff for 0.6

Version 0.6 establishes a new Ed25519 publisher key through an explicit trusted
installer. An existing 0.5 updater must reject a package signed only by that new
key. Neither a feed response nor an update package can silently replace the
independent Linux recovery bootstrap's key.

## Installing the new trust root

Obtain the 0.6 installer from the publisher's authenticated release location and
check its exact hash against the release's `SHA256SUMS.txt` and source-bound build
receipt. The installer is the trust handoff: its origin must be established
before it runs. The new key alone cannot authenticate its own replacement of an
old trusted publisher. An operating-system code-signing certificate, where one
is actually supplied and verified, is an additional origin check; the release
does not claim a certificate that was not used.

On Windows, run the ordinary 0.6 Setup installer. It recognizes an existing owned
installation, replaces program files and the startup component, and clears old
program rollback directories when their publisher key differs. The separate
user data directory remains in place. Custom update settings and credential
references are retained in the user's configuration.

On Linux, ordinary launch of a newer system seed continues to preserve an
existing user copy. Close the application and explicitly run the **new** trusted
seed's installer with its migration option:

```bash
/path/to/new-seed/bootstrap/runtime/bin/python3.12 -I -B \
  /path/to/new-seed/bootstrap/install_user.py \
  --seed /path/to/new-seed \
  --destination "$HOME/.local/opt/get-it-taxed" \
  --migrate-publisher-trust --register
```

The system package's installed seed or a verified newly extracted portable may
be used. This runs as the ordinary desktop user. The installer refuses a running
application, an unrelated pending update, a different platform or a non-newer
key-changing seed. It verifies and stages the complete new program first, then
replaces the fixed program entries while keeping all other files in place. A
separate installer journal prevents ordinary startup during an incomplete
transition. Re-running the trusted installer finishes a verified transition or
restores the previous complete program. Old-key program recovery copies are
retained in a distinct publisher-trust backup; the new ordinary updater cannot
select them as its rollback target.

## Feed and preference continuity

| Installed trust generation | Built-in feed | Normal updater behavior |
| --- | --- | --- |
| Original clients through 0.5 | `updates/stable.json` | Continue authenticating the final original-key 0.5 release |
| Installer-established 0.6 and later | `updates/stable-v2.json` | Authenticate subsequent updates with the newly installed key |

The original feed remains byte-identical to the signed 0.5 publisher metadata.
The 0.6 settings reader moves only an exact old built-in feed URL whose
`trusted_public_key` is empty. A custom URL, an explicit key override, or an
intentionally disabled feed stays as saved. Automatic checking, automatic
downloading, network permissions and all other preferences remain as saved.
Reading settings does not rewrite the settings file.

## Required native release evidence

The publisher gate retains all eleven earlier-client upgrade, rollback and
re-upgrade cases to the final original-key 0.5 update. It also requires five
separate native installer handoffs, one for each supported Windows and Linux
payload. Windows x86 execution on x64 remains explicitly labelled WOW64; Linux
claims retain their measured process/kernel ABI boundary.

Each handoff uses the recorded published 0.5 portable. Windows also uses an exact
recorded 0.5 Setup asset, verified before execution. The sequence is:

1. The actual 0.5 client rejects the correctly signed new-key 0.6 package without
   staging or changing the old application.
2. The actual 0.6 installer replaces the program and establishes the new key,
   preserving every pre-existing user file, protected credential, audit record,
   source population, approved memory item, preference and evaluated model.
3. The installed 0.6 client authenticates and activates a real newer,
   acceptance-only 0.6.1 payload. The desktop runs the independent workbook oracle.
4. The ordinary updater rolls back to the installer-established 0.6 baseline,
   then reactivates the same signed 0.6.1 package and reuses retained learning.

The acceptance-only build comes from the exact production candidate commit. Its
only source edits are four version declarations, recorded with before/after
hashes. Native packaging, installed desktop and recovery gates remain enabled.
Its complete packaged engine source population is checked against that commit,
with text line endings canonicalized. Acceptance artifacts stay in workflow
artifacts; neither the production release upload nor either public feed receives
the acceptance-only version. CI consumes public signatures and metadata only.
The private signing key is never part of a workflow, repository or package.

A successful main-branch production build automatically starts this isolated
acceptance build. The trigger accepts only the completed production workflow
from this repository's `main` branch and checks out its exact commit. Manual
dispatch remains available for the same explicit source and version identities.
Neither trigger grants release-writing permission to the acceptance workflow.

Unit tests of settings, journals and synthetic receipt rejection do not establish
native release acceptance. Publication remains blocked until the actual native
workflow receipts pass. Live online verification follows feed activation and
checks each client against the feed belonging to its trust generation.

## Acceptance metadata layout

The publisher stores `publisher/v0.6.0/trust-migration.json` with `schema: 1`,
`production_version: "0.6.0"`, `acceptance_version: "0.6.1"`,
`acceptance_only: true`, the exact `source_commit`, and the successful
`workflow_run_id` for **Build acceptance-only publisher trust transition**.
Each acceptance platform's public `manifest.json`, `signature.ed25519` and
reconstruction-only `feed.json` goes under
`publisher/v0.6.0/acceptance-v0.6.1/<platform-directory>/`. These envelopes are
never activated as a user feed. No placeholder successful receipt is accepted.
