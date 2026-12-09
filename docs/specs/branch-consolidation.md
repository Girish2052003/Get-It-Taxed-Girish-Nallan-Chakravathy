# Branch cleanup after integration

Native tests run before any cleanup or release staging. The main build workflow
calls `.github/workflows/delete-merged-branches.yml` after all required
exact-source gates. The caller must pass the tested commit SHA and should pass
the reviewed head inventory when cleanup is part of an audited consolidation.
The reusable workflow accepts only a push or manual caller on the matching
`refs/heads/main` commit. The caller must grant `contents: write`.

To review a cleanup without changing any local or remote branch refs, run

```bash
python3 scripts/delete_merged_branches.py --tested-main <tested-main-sha> \
  --receipt cleanup-plan.json
```

The plan fetches advertised commit objects when needed for ancestry checks. It
does not check out files, change tracking refs, write FETCH_HEAD, or push.
The receipt can be supplied as `--audited-heads cleanup-plan.json` or supplied
to the reusable workflow as its `audited_heads_json` input. A plain JSON object
mapping full `refs/heads/...` names to their exact SHAs is also accepted.
If the original audit predates the main update, use the actual tested main SHA
in the mapping and keep each audited non-main SHA pinned.

The script requires the live main head to equal the tested SHA. Every current
non-main branch must be an ancestor of that commit. Any unexpected branch,
missing branch or changed head relative to a supplied audited inventory blocks
cleanup. The second live enumeration detects changes during ancestry review.
Apply mode uses one atomic deletion push with an explicit old-SHA lease on
every deletion. The workflow fails on a protected ref, a changed lease or a
remote that does not support atomic pushes. There is no unleased or partial
fallback. Tags are outside the head inventory and are never deletion targets.

After deletion the remote must advertise only `refs/heads/main` at the exact
tested SHA. This includes the case where there was nothing to delete. Main is
never pushed by cleanup. Keep main protected against concurrent force pushes.
If another actor moves main or creates a new branch
during the push window, the postcondition fails and any release remains blocked.
A push failure can leave remote state uncertain until it is observed again.
The receipt records the candidate SHAs, verified ancestry, before and after head
inventories when available, and whether a push was attempted.

A release caller must require successful cleanup and independently recheck that
the sole live branch is the exact tested main immediately before publishing.
Cleanup does not publish releases or modify the stable update feed. The current
build can stage a source-bound draft only after every Windows/Linux native and
universal installation job succeeds and cleanup returns that same tested SHA.
Manual evidence runs cannot stage a release. Actual publication still requires
the separately authenticated update and previous-client upgrade workflow.

Immediately before release staging, release publication and feed activation,
the callers run `--require-only-main`. This mode is read-only and refuses even
fully merged remaining branches. It never substitutes deletion for the required
earlier cleanup job. Each check establishes the remote state at the time Git
advertises its refs. A branch created after that observation can be detected
by a later check. GitHub release edits and Git ref updates are separate remote
operations. Feed activation commits directly on the tested main and pushes
with an exact-SHA lease, so a concurrent main advance or rewind blocks that
feed update.
