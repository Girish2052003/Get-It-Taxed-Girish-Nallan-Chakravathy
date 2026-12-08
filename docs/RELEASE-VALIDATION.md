# First deployment validation

This document is updated with actual evidence before delivery. Status during development: integration and native Windows packaging checks in progress.

## Acceptance principles

A verified output means its concrete scope, provenance, deterministic calculation, independent checks and structural output checks passed for the interpreted task. It does not constitute universal proof that every future natural-language instruction will be understood correctly.

Code enforces the maximum three-repair rule, immutable attempt records and no downstream consumption of unverified values. Unsupported inputs are reported explicitly. A final audit with unresolved interpretation or source-processing issues is PARTIAL.

## Test evidence

- Kernel tests exercise 0/1/2/3 repairs, exhaustion, process timeout, restart, cancellation, cycles, dependencies and independent arithmetic.
- Evidence tests exercise moved/renamed sources, aliases, scope boundaries, decimals, exact duplicate policies, formula preservation and traceability.
- Application tests exercise provider protocols using local mock transports, offline rejection, credential handling, signed/tampered update packages and a two-branch offline end-to-end run.
- Windows CI builds and installs the private Python + self-contained .NET deployment, runs unit tests and the example, and independently checks generated workbook values.

## Material validation boundaries

- External provider adapters have contract tests. Live paid-model calls require the user's configured endpoint and credentials and are not implied by those tests.
- Native window rendering and clean installation are separate from mathematical tests. Consult the CI run for observed Windows checks.
- Publisher signature verification is implemented. Windows Authenticode signing requires a publisher certificate; no such certificate is silently assumed.
- Exact Excel compatibility is a supported-function contract, not all of Excel. Unsupported features remain unresolved.
- Large-scale capability requires workload benchmarks; the code has no fixed company/annexure counts, but “millions of files” is not a measured performance claim.
- Scanned-PDF OCR and arbitrary proprietary readers are not presently included. Additional readers can be added without changing audit task semantics.
- Automatic future model API compatibility cannot be guaranteed; protocols are replaceable components.
