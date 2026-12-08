# Get It Taxed engineering contract
Read docs/specs/requirements.md and docs/specs/interfaces.md before changes.
This is a new, general audit platform. The example workbook is NOT a schema.
Never add company, branch, annexure, filename, threshold, column-position or period-specific logic.
Financial values use decimal strings and explicit rounding. No eval/exec, AI-generated code execution, or unrestricted SQL from a model.
Initial execution + at most 3 repair attempts per logical task, persisted across restart. Stop immediately on verified success.
Only verified upstream values may feed downstream calculations. No silent zeros, fabricated missing evidence, or silent cloud fallback.
Use private source data only outside the public repository. Commit synthetic fixtures as generators.
The public repository contains source, specifications, tests and packaging, never credentials/client workbooks.
Every implemented claim needs code and executable validation; distinguish unsupported, ambiguous, missing and processing failure.
No test can demonstrate correctness for all future natural-language templates. Report measured coverage honestly.
