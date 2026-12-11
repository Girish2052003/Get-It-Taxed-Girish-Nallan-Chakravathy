# Reviewed model-data provisioning

ALIA uses the existing `MLProvisioner` for both executable library packs and safe model-data archives. A catalogue change alters its complete SHA-256 commitment. Existing permission for a library-only catalogue cannot silently authorize a newly added model. Automatic downloads still require explicit catalogue consent, online permission, eligible idle resources, the existing work lease, per-archive and daily byte budgets, and enough free storage.

## Catalogue entry

Legacy entries without `kind` remain library packs. A model entry has `kind: "model_asset"` and these fields:

| Field | Contract |
| --- | --- |
| `id`, `title` | Unique bounded identity and review title. |
| `url`, `sha256`, `bytes` | HTTPS archive URL without embedded credentials; exact SHA-256 and compressed byte population. |
| `platform` | `any` for portable model data, or one supported exact application platform. |
| `algorithms` | Exactly one of `sentence_transformer`, `cross_encoder`, `sequence_classifier`, `named_entity_recognition`. |
| `extracted_bytes`, `file_count` | Exact extracted population, bounded to 64 GiB and 10,000 files. Automatic selection also respects the configured worker memory budget. |
| `content_sha256` | SHA-256 of the sorted compact JSON mapping from relative file names to SHA-256 values, using the existing local-asset fingerprint format. |
| `provenance` | `{source, licence}`; a bounded public HTTPS source without credentials/query/fragment and a nonempty licence description. These are catalogue declarations, not inferred publisher authentication. |

Model entries cannot declare Python ABI or library distributions. Libraries remain separate platform/ABI-checked executable packs. The existing published catalogue format keeps `schema: 1`, `kind: "get-it-taxed-optional-ml-catalogue"` and its version-bound `packs` list; each member can now declare its kind. Local catalogues may continue to use a `sources` list or a bare list.

`intelligence.provisioning.install {source_id, consent:true, catalogue_sha256?}` installs the selected library or model entry. Desktop and autonomous callers provide the exact reviewed catalogue commitment. The existing `.asset {algorithm_id,path,sha256?,provenance?,consent:true}` remains the offline local-directory import. No model data is fetched merely by calling recommendations, status, catalogue configure or catalogue discovery.

## Archive admission

The ZIP contains `manifest.json` and only declared regular files under `model/`. The manifest is `{schema:1, kind:"get-it-taxed-model-asset", algorithm_id, provenance, files, content_sha256}`. Each `files` value contains exactly `sha256` and `bytes`; provenance and algorithm must match the reviewed catalogue.

Admission freezes the archive, verifies its exact hash and byte count, checks the complete manifest population, then extracts into a private staging directory. Traversal, absolute paths, duplicate/case-colliding paths, links, special/encrypted/executable entries, unlisted files and budget overruns are rejected. Only tensor, tokenizer, configuration and licence data types are admitted. Python/native binaries and pickle-style weights are excluded. Neural configurations cannot request `auto_map`, `trust_remote_code`, an unapproved Sentence Transformer module or activation import, or an override disabling local-only safetensors loading. The existing inference adapters continue to use local files, safetensors and `trust_remote_code=False` in the isolated worker.

Each extracted member is bounded and hashed while written. A completed directory is renamed atomically into the private model store. Only then, under existing maintenance and foreground coordination, may its full content pin enter `local_assets`. An interrupted or invalid replacement leaves the prior configured model intact. Later mutation of a pinned file makes the existing asset verifier reject it. Explicitly imported local-folder choices are not automatically replaced because optional libraries are missing.

The same nonrefundable reservation journal records both library and model downloads. Interrupted transfers cannot replenish the daily budget. Permission, catalogue, network, CPU/memory/power and foreground changes cancel work at bounded steps. Model discovery does not grant consent. A model requiring more resources stays unavailable and the bundled methods remain available.

## Functional qualification

After model admission, supported sentence/cross encoders attempt the existing bounded local retrieval smoke check when their required libraries are available. Installing a later library pack also checks previously admitted supported encoders that were waiting on those libraries. Unsupported heads and unavailable/failed checks remain explicitly unqualified in `functional_evaluation`. A successful smoke check records only its exact probes and asset hash. It does not establish real-world semantic accuracy, financial authority or usefulness on the current audit.

Post-install qualification has a separate trusted maximum of 30 seconds in
total, including worker startup, with ordinary cancellation, resource limits and
foreground preemption. Its receipt records the requested per-call budgets,
observed per-call durations and total duration. It does not enlarge saved audit
or training limits. An ordinary explicit `asset.evaluate` request retains the
saved training budget and can qualify already admitted bytes without another
download. Managed catalogue models remain unavailable to ordinary algorithm
selection until a passing receipt matches their current complete content hash;
user parameters and retained model parameters cannot activate the internal
qualification path. Legacy explicit local-folder imports retain their existing
behavior and missing-provenance disclosure.

The isolated worker retains at most one model object, keyed by algorithm,
canonical local path and complete content hash. The application cache stores no
request text, embeddings, scores or decisions. Asset validation still precedes
every use; a changed file cannot be hidden by residency. Replacing or closing
the worker discards the cache, and optional CPU inference uses one native
thread. A measured cold load that cannot fit the unchanged ordinary request
budget is reported as `cold_budget_unavailable`, without launching the worker
or recording an algorithm-quality failure.

Native-library admission still scans the complete file and directory
population on each request. It reuses parsed manifests and verified content
only while metadata and all inode/size/time/mode fingerprints are unchanged;
one non-following stat per entry avoids repeated path traversal. A changed
manifest, replacement file, extra entry, link or executable permission
invalidates admission before worker execution.
The scan retains each observed path string and constructs a `Path` object only
when an invalidated fingerprint requires full hashing. This reduces temporary
allocations while preserving every metadata read and integrity check.

An ordinary orchestrator request uses one absolute monotonic deadline from
selection through parameter preparation, worker ownership, current library
admission, resource checks and execution. Admission and startup spend the
caller's remaining allowance; neither phase grants the algorithm a fresh
request budget. The deadline is trusted Python call-site state, outside
adapter configuration and learned model parameters. Complete population,
fingerprint, hash and notification checks remain required.

The saved `worker_startup_timeout_ms` policy remains separate. When an ordinary
request supplies an earlier deadline, startup uses the smaller effective
allowance and records both the configured `budget_ms` and the
`effective_budget_ms`. Direct training or qualification calls without an outer
request deadline retain their existing separate startup cap and execution
limits. Post-install qualification retains its independently bounded allowance
described above; saved ordinary request, training and memory limits do not grow.

Readiness, request transmission, reply polling, memory observation,
deserialization and output validation must finish while the applicable
deadline remains valid. A ready pipe cannot make a late reply eligible. Expiry
withdraws every prediction from the request, including an earlier ensemble or
sequence result when later work consumes the remainder. The caller receives
`fallback`, empty prediction/model fields and no `decision_id`; the service
does not emit an `intelligence.decision` notification for that request.

If computation and validation finished on time but receipt persistence finishes
late, the already recorded content-addressed execution history remains
truthful. It establishes computation, without establishing delivery or use.
The returned prediction and decision identity are still withheld. Results
already late before acceptance do not receive an accepted execution receipt.
Synchronous filesystem work, database persistence and process cleanup may
finish after the deadline; the guard controls result eligibility and records
observed durations. Native acceptance separately measures actual request wall
time under the unchanged saved limits.

The existing idle supervisor can prepare one admitted encoder under its
ordinary enabled/background/proactive permissions, memory/CPU/power checks and
foreground cancellation. This local action uses no network, works offline and
does not require permission for future automatic downloads. Managed archive
bytes must still match their current catalogue entry; an explicit offline
folder needs its admitted file/content pins and declared provenance. Failed
preparation has a bounded retry delay and at most three attempts per running
supervisor. It does not load every available model. Bootstrap status reports
the current worker's readiness separately from the prior functional receipt.

The initial structural prior remains labelled `synthetic_general_prior`; installing or declaring model files does not turn it into pretrained intelligence. Status distinguishes a download initiated through the authorized background path from an explicit catalogue installation.

## Preparing an archive offline

`scripts/build_ml_model_asset.py` packages a previously obtained, reviewed complete model/tokenizer directory. It does not download, run or train a model, and does not infer a licence. For example, supply actual reviewed values in place of these illustrative paths and publisher URLs:

```bash
python scripts/build_ml_model_asset.py \
  --model /path/to/reviewed-safetensors-model \
  --output /path/to/prepared/model.zip \
  --entry /path/to/prepared/model-catalogue.json \
  --algorithm sentence_transformer \
  --id reviewed-encoder \
  --title "Reviewed local encoder" \
  --url https://publisher.example/model.zip \
  --source-url https://publisher.example/model-source \
  --licence "The model's actual declared licence"
```

The input must contain only admitted data files. The archive must be hosted at the exact declared URL before download use. Inspect the generated entry and its hashes, import that catalogue through the desktop, then explicitly authorize the chosen installation or bounded autonomous catalogue use.

## Release publisher model and CPU libraries

The release policy in `scripts/optional_ml_model_policy.json` pins the public
[paraphrase-MiniLM-L3-v2 publisher revision](https://huggingface.co/sentence-transformers/paraphrase-MiniLM-L3-v2/tree/4ca70771034acceecb2e72475f72050fcdde4ddc).
It includes twelve exact file commitments: safe tensor weights, tokenizer and
configuration data, the upstream model card and Apache-2.0 licence text. The
69,569,488-byte weights have SHA-256
`cf1e4e2d420c664973037c3c73125d7a8fc69952495093ef8f50596f8943a433`.
No weights are stored in the repository or default application installation.
The complete archive is generated during an explicit release build, and the
application downloads it only under the reviewed catalogue permission.

The existing optional catalogue builder has two linked stages. Build the
portable data stage once, then provide that stage and its adjacent archive to
each native library job:

```bash
python scripts/build_optional_ml_catalogue.py \
  --model-assets --output artifacts/models \
  --release-base-url https://github.com/OWNER/REPOSITORY/releases/download/v0.6.0

python scripts/build_optional_ml_catalogue.py \
  --model-catalogue artifacts/models/optional-ml-catalogue-model-assets.json \
  --output artifacts/native \
  --release-base-url https://github.com/OWNER/REPOSITORY/releases/download/v0.6.0
```

The portable stage emits
`GetItTaxed-model-paraphrase-minilm-l3-v2-4ca70771034a.gitmodel` and its catalogue.
An optional `--model-file-cache` points to a prepared
`<cache>/<model-id>/<relative-file>` population; it avoids network work but
still checks every pinned hash and byte count. Files fetched from a publisher
are checked before the data archive is built, then the actual archive passes
the same application admission mechanism. Transport redirects cannot downgrade
HTTPS or embed credentials.

The native policy pins Sentence Transformers, Transformers, safetensors,
tokenizers and their recorded CPU dependency closure. PyTorch uses an exact
platform/ABI-specific wheel URL and SHA-256 from the official
[CPU wheel origin](https://download.pytorch.org/whl/cpu/torch/), rather than a
CUDA dependency or a second package index. Other dependencies are binary-only
PyPI wheels with exact versions and recorded archive hashes. The library
manifest preserves distribution licences from those wheels. The eight bundled
setuptools Windows script-generator templates are omitted explicitly, with a
manifest reason; they are not used by inference. Other native headers, Python
ABIs and complete file populations retain the existing checks.

A clean parent interpreter without optional libraries admits the actual native
pack and runs the registered sentence encoder in the existing isolated worker
against the exact publisher model. The receipt binds native library bytes,
publisher data bytes, the model policy and an authored retrieval probe. It
requires finite output, the complete expected score population, a passing
bounded functional result, no optional imports in the parent and unchanged
admitted files. A compatible library alone cannot advertise an adapter for
which no pinned model was exercised. Missing native CPU wheels or unavailable
binary closures remain explicit per-platform entries; transport, archive and
inference failures fail the build.

Merge the model and all actual native stages, keeping their archives adjacent
to the input catalogue files:

```bash
python scripts/build_optional_ml_catalogue.py \
  --merge artifacts/models/optional-ml-catalogue-model-assets.json \
          artifacts/native/optional-ml-catalogue-linux-x64-cp312.json \
  --require-model-assets --output artifacts/ML-Catalogue.json
```

Release automation supplies every native target, not only the illustrative
Linux stage above. Merge rejects altered source identities, policies, model
files, native receipts or neural references absent from the same release.
Publish both `.gitml` libraries and `.gitmodel` data archives with the merged
catalogue. A successful authored probe establishes only a bounded functional
result; real-world semantic and financial correctness remain unqualified.

## Focused evidence

`engine/tests/test_ml_model_assets.py` exercises actual download-stream handling, archive extraction, full content pins, rejection cases, explicit provenance, cancellation, stale-catalogue protection, prior-model preservation, durable budgets and the offline builder. Its tiny safetensors payload is explicitly format-only synthetic data. Missing libraries or failed inference never become a pretrained-quality success.

`engine/tests/test_optional_ml_models.py` checks complete publisher populations,
bounded streaming, cache tampering, model/native catalogue linkage, immutable
source/policy commitments, exact CPU wheel origin/hash selection, GPU dependency
rejection and the narrow setuptools launcher omission. These contract fixtures
are synthetic. Actual pretrained inference evidence comes from the native
release builder's separate worker receipt.

For native stages containing the pinned sentence encoder, the additional
application acceptance uses these actual adjacent archives:

```bash
python scripts/verify_pretrained_provisioning.py \
  --native-catalogue artifacts/native/optional-ml-catalogue-linux-x64-cp312.json \
  --model-catalogue artifacts/models/optional-ml-catalogue-model-assets.json \
  --output artifacts/pretrained-provisioning.json
```

It runs the real once-authorized model-then-library installation, checks that
the model stays unqualified before dependencies arrive, executes all three
local retrieval probes in the actual worker, preserves saved resource limits,
and checks that a subsequent tick downloads nothing. The transport fixture
streams the complete actual release archive bytes, and eligible idle telemetry
is explicit test input. This proves application provisioning and inference;
it does not claim public-network delivery, real idle detection, native GUI
interaction or semantic/financial certification.

It also exercises the actual ordinary orchestrator request under the unchanged
audit budget, closes the worker, checks explicit cold deferral without a new
worker, revokes proactive permission to verify the local gate, then warms the
model offline with automatic downloads disabled and repeats the ordinary
request. The receipt distinguishes the orchestrator's request duration,
including selection and admission, from the complete service-call wall time.
`engine/tests/test_intelligence_deadlines.py` separately exercises the deadline
boundaries with controlled clocks; these fixtures do not establish native
throughput or a measured speed improvement.

The headless desktop probe supports `--provisioning-only`. It raises real production button handlers against the actual private engine, checks the model's hash/licence display, explicit consent, offline rejection, and the exact once-authorized catalogue permission round trip. It deliberately downloads no weights and claims no native GUI or model-quality acceptance. Both desktop platforms also include these checks in their complete ALIA integration path.
