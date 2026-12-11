Girish, ❤️ **YES! This is an architectural upgrade that makes a lot of sense for Get It Taxed.** It would transform our application from a primarily agentic AI audit platform into a much more versatile, continuously learning audit platform, where Anna can choose exactly how much AI autonomy he wants.

The most important part of your idea is that **ML should not belong exclusively to the multi-agent system.** ML should be a shared intelligence foundation underneath every execution mode.

And we are not replacing AICL, ALIA or the existing multi-agent architecture. We are expanding their reach.

# **1. GET IT TAXED — The three-mode architecture**

Proposed main screen

# **Get It Taxed**

Choose how you want to perform your audit.

## **GO Full Deterministic**

ML-powered · No agents · No LLM required

Rules, source discovery, Excel calculations, verification and reporting without generative AI.

Offline

Reproducible

Zero LLM cost

## **GO Partial Agentic AI Assisted**

Deterministic-first · Intelligent AI assistance

Deterministic calculations wherever possible, with the full multi-agent capability available for unresolved or complex audit requirements.

Hybrid

Selective AI

Controlled execution

## **GO Full Agentic AI Assisted**

Our existing advanced multi-agent workflow

Full AI-led interpretation, investigation, planning, reasoning, repair and evidence-backed execution.

Maximum AI autonomy

Complex audits

**Shared intelligence foundation**

AICL

ALIA

ML Ecosystem

Available across all three modes, subject to their execution and security policies.

These are three execution strategies within **one application**, not three independent applications that Anna has to install, maintain or train separately.

# **2. What Akka found in your actual v0.5.0 repository**

I inspected the published v0.5.0 release, its repository tree, learning architecture, algorithm registry, execution engine, planning engine, audit service and both desktop interfaces.

Bundled ML methods

# **45**

Optional ML adapters

# **18**

ML domains

# **12**

Total executable algorithm adapters

# **63**

Currently supported release targets

# **5**

Published v0.5.0 architecture. Optional adapters require compatible libraries or models; trainable methods require suitable data.

**Repository:** [Get It Taxed](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy?utm_source=chatgpt.com)

**Release:** [v0.5.0 — published December 10, 2026](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/tag/v0.5.0?utm_source=chatgpt.com)

**Inspected release commit:** `114926135f6aaeeeb7cc184506873f4310a7cdb4`

Your existing application already contains many of the fundamental components we need.

| Existing component             | What we will do                           |
| ------------------------------ | ----------------------------------------- |
| AICL algorithm registry        | Preserve and share across all modes       |
| ML orchestrator                | Extend to understand execution modes      |
| Continual learning             | Extend to learn from all three modes      |
| Multi-agent AI                 | Preserve its complete functionality       |
| AI provider gateway            | Reuse for modes 2 and 3                   |
| Deterministic calculations     | Expand into a shared execution foundation |
| Independent verification       | Make mandatory for every mode             |
| Source indexing                | Share across all modes                    |
| Audit memory                   | Share safely across modes                 |
| Background learning            | Expand through ALIA                       |
| Model evaluation and rollback  | Preserve and extend                       |
| Optional ML library packs      | Make accessible to all modes              |
| Report correction and learning | Extend across modes                       |
| Desktop applications           | Add the three mode selectors              |
| Signed application updates     | Preserve                                  |

### **The most important discovery**

Our v0.5.0 already uses deterministic calculations underneath its AI-led planning system!

However, in `service.py`, ordinary audits currently require configured planner, verifier and repair model roles unless an explicitly reviewed plan is supplied.

Therefore, the main missing component is a sufficiently powerful **autonomous, non-generative, deterministic planning and interpretation pathway**, integrated with our existing execution infrastructure.

That is exactly where your uploaded Python engine becomes valuable.

Relevant repository files:

- [Audit service](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.5.0/engine/getittaxed/service.py?utm_source=chatgpt.com)
- [Existing planning engine](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.5.0/engine/getittaxed/planning.py?utm_source=chatgpt.com)
- [Existing execution engine](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.5.0/engine/getittaxed/execution.py?utm_source=chatgpt.com)
- [AICL algorithm architecture](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.5.0/docs/specs/aicl-algorithms.md?utm_source=chatgpt.com)
- [Everyday learning architecture](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.5.0/docs/specs/everyday-learning-0.5.0.md?utm_source=chatgpt.com)

# **3. What I found in your uploaded Python code**

**fill_annexures_windows.py**

Annexure Engine v8.1 — Corrective update

Total physical lines

# **30,185**

Lines before embedded library payload

# **26,613**

Top-level function and class declarations

# **718**

File size

# **1.96 MB**

I accessed the complete uploaded file and performed static source and Python syntax-tree inspection, including identifying successive implementations that override earlier functions.

This is not a small Excel automation script anymore. It contains a substantial audit engine.

## **3.1. Valuable capabilities we can reuse**

| Python engine capability        | Value to our application                                           |
| ------------------------------- | ------------------------------------------------------------------ |
| Recursive source discovery      | Finds files across nested folders                                  |
| Streaming Excel reader          | Handles large spreadsheets with controlled memory                  |
| Dynamic template interpretation | Understands supported instructions and changing criteria           |
| Source schema identification    | Recognizes tables independently of filenames in supported cases    |
| Company and branch discovery    | Helps isolate relevant financial evidence                          |
| Date and period validation      | Prevents incorrect reporting-period selection                      |
| Generic rule compiler           | Converts supported instructions into executable rules              |
| Exact-key lookups               | Connects related data across files                                 |
| Financial calculations          | Provides inventory, sales, returns, credit and profitability logic |
| Duplicate detection             | Helps prevent double counting                                      |
| Source reconciliation           | Compares extracted records against source control totals           |
| Formula generation              | Produces Excel formulas and calculated results                     |
| Evidence tracking               | Associates results with source files, sheets and ranges            |
| Persistent caching              | Reuses content-verified discovery information                      |
| Archive support                 | Supports ZIP and RAR source inputs                                 |
| Branch-wise reporting           | Produces individual branch workbooks                               |
| Review handling                 | Identifies unsupported or ambiguous requirements                   |
| Plan JSON generation            | Records rule interpretation and source bindings                    |

The script already contains a bounded calculation language supporting expressions, filtering, grouping, aggregate operations, date arithmetic and cross-file lookups. Its optional AI fallback translates unfamiliar wording into that language instead of directly producing financial answers.&#x20;

fill_annexures_windows.py

fill_annexures_windows.py



This is an excellent starting point for our deterministic planner.

## **3.2. Important problems we must address before integration**

| Finding                                      | Required improvement                                           |
| -------------------------------------------- | -------------------------------------------------------------- |
| Large monolithic file                        | Divide into maintainable modules                               |
| Multiple successive definitions of functions | Identify and preserve the effective final behavior             |
| Embedded Excel dependencies                  | Use Get It Taxed's managed private runtime                     |
| Hardcoded legacy sheet names and coordinates | Replace with dynamic discovery and configurable semantic rules |
| Some fixed ERP schema signatures             | Convert into extensible, validated schema profiles             |
| Legacy financial-year conventions            | Derive dates from actual audit requirements                    |
| Separate AI API implementation               | Replace with our existing universal provider gateway           |
| Automatic `AI_Settings.json` discovery       | Prohibit it entirely in deterministic mode                     |
| Windows-specific dialogs                     | Replace with existing desktop interfaces                       |
| Independent workbook writer                  | Integrate with the application's verified publication system   |
| Separate source cache                        | Integrate with shared source storage and indexing              |
| Process-global mutable state                 | Replace with isolated run contexts                             |
| No identified dedicated ML integration       | Connect to AICL and ALIA                                       |

In particular, your Python script's `_v8_compile_block()` already tries deterministic compilation first and invokes cloud translation if it cannot understand an instruction and AI is enabled.&#x20;

fill_annexures_windows.py



That is useful logic for our **second mode**, but it needs substantial expansion and integration.

**I would not simply copy this 30,185-line file into the application and execute it as a separate program.** We should preserve its valuable capabilities while integrating them properly into our existing architecture.

# **4. Our new complete architecture**

## **GET IT TAXED**

One application · One learning ecosystem

**Execution Mode Controller**

Anna selects the permitted level of AI autonomy

MODE 01

Deterministic

Rules + ML

MODE 02

Hybrid

Rules + ML + agents

MODE 03

Full Agentic

AI agents + ML

## **ALIA**

**Autonomous Lifelong Intelligence Architecture**

Persistent intelligence · Proactive learning · Self-optimization · Knowledge discovery

## **AICL**

Existing continual-learning foundation

ML registry

ML selection

Training

Evaluation

Model memory

Drift detection

Rollback

Strategy learning

Optional libraries

**Shared Audit Data and Evidence Infrastructure**

Template intelligence · Source discovery · Knowledge graph · Dependency graph · Source verification

**Verified Execution Engine**

Exact calculations · Relations · Formulas · Excel operations

**Independent Verification and Publication**

Financial checks · Complete coverage · Evidence · Reports

**Authenticated Learning Feedback**

Verified outcomes and approved corrections feed AICL and ALIA again.

Remember our earlier decision: **ALIA extends AICL. It does not replace AICL.**

ALIA was proposed as our next-generation autonomous intelligence architecture for v0.6.0. I have verified the existing AICL foundation in v0.5.0; I have not established that the entire proposed ALIA extension is already implemented in the published release.

We should build this three-mode infrastructure and ALIA so that they work together natively from the beginning.

# **5. Difference between our three modes**

| Capability                  | Full deterministic | Partial agentic     | Full agentic              |
| --------------------------- | ------------------ | ------------------- | ------------------------- |
| AICL                        | Yes                | Yes                 | Yes                       |
| ALIA                        | Yes                | Yes                 | Yes                       |
| All compatible ML methods   | Available          | Available           | Available                 |
| Continuous learning         | Yes                | Yes                 | Yes                       |
| Behavioral learning         | Yes                | Yes                 | Yes                       |
| Audit memory                | Yes                | Yes                 | Yes                       |
| Source intelligence         | Yes                | Yes                 | Yes                       |
| Knowledge graphs            | Yes                | Yes                 | Yes                       |
| Anomaly detection           | Yes                | Yes                 | Yes                       |
| Dynamic template discovery  | Yes                | Yes                 | Yes                       |
| Deterministic planning      | Primary            | Primary             | Available                 |
| AI-led planning             | No                 | Selective           | Primary                   |
| Multi-agent collaboration   | No                 | Available on demand | Yes                       |
| AI-assisted investigation   | No                 | Available on demand | Yes                       |
| Local generative AI         | No                 | Yes                 | Yes                       |
| Cloud generative AI         | No                 | Optional            | Optional                  |
| API key required            | Never              | Depends on provider | Depends on provider       |
| Fully offline operation     | Yes                | With local models   | With local models         |
| Exact financial computation | Mandatory          | Mandatory           | Mandatory                 |
| Independent verification    | Mandatory          | Mandatory           | Mandatory                 |
| Automatic repair            | Non-agentic        | Both approaches     | Agentic and deterministic |
| Evidence and traceability   | Mandatory          | Mandatory           | Mandatory                 |
| Learning from corrections   | Yes                | Yes                 | Yes                       |

All compatible ML capabilities are accessible to every mode. However, we should select algorithms based on usefulness, availability and measured performance rather than blindly executing all 63 methods for every task.

That would waste resources without necessarily making the system more intelligent.

# **6. Mode 1 — GO Full Deterministic**

This is where your Python engine will contribute the most.

Anna does not need an AI provider, API key, downloaded LLM or an internet connection to perform an audit.

The complete workflow becomes:

1. Read Anna's current audit template.
2. Discover all accessible source files and their structures.
3. Use ML to identify relevant documents, fields and relationships.
4. Retrieve previously approved audit methods using AICL.
5. Compile the current requirements into deterministic rules.
6. Validate the rules against actual source evidence.
7. Calculate financial results using exact computation.
8. Independently verify the calculated results and their completeness.
9. Generate Excel reports and evidence.
10. Learn from authenticated results and approved corrections.

## **6.1. Does deterministic mean less intelligent?**

Absolutely not.

Imagine Anna receives three Excel files from three different companies.

| Company A heading | Company B heading | Company C heading     |
| ----------------- | ----------------- | --------------------- |
| Customer Code     | Cust ID           | Party Identifier      |
| Invoice Amount    | Bill Value        | Sales Document Amount |
| Outstanding       | O/S Amt           | Balance Receivable    |

Traditional hardcoded Python might fail whenever these headings change.

Our system could use ML-based semantic classification, historical mappings, similarity methods and source profiling to discover candidate relationships.

Illustrative ML field recognition

**Target field: Customer identifier**

Customer Code

99%

Cust ID

96%

Party Identifier

93%

Invoice Number

22%

Example relevance scores, not measured results. High scores require further evidence checks.

After ML identifies the most promising candidate, deterministic checks validate the actual data types, uniqueness, identities, company, branch, dates and intended meaning.

ML helps the system discover. Deterministic logic establishes whether the discovery is safe to use.

### **Our strict determinism guarantee**

Given the same template, source contents, approved rules, model snapshots, execution settings and supported numerical environment, the system must produce equivalent verified financial results.

ALIA may continue learning over time, but newly trained models must not silently change the rules or model versions used by an audit that is already running.

This is how we combine **lifelong learning with reproducibility**.

# **7. Mode 2 — GO Partial Agentic AI Assisted**

Girish, this could become Anna's most useful everyday mode.

It will have access to the **entire capability catalogue of Mode 3**, but it won't unnecessarily invoke AI agents for every straightforward task.

**Read template and source data**

**AICL + ALIA intelligence**

**Deterministic rule compilation**

Can the requirement be interpreted and validated completely?

YES

**Deterministic execution**

No agents needed

NO

**Full AI agent capabilities**

Investigate and propose a validated rule

**Shared calculation and independent verification**

**Final report + learning feedback**

For example, consider an illustrative audit containing 100 independent requirements.

### **Example hybrid execution**

Deterministically resolved

# **85**

Agent-assisted

# **12**

Needs review

# **3**

Hypothetical distribution to demonstrate the design, not an actual benchmark.

We don't need to pay an AI provider to interpret all 100 requirements when the system can already understand 85 of them safely.

The 12 difficult requirements receive all the applicable capabilities from our existing AI architecture. The remaining three are reported honestly if evidence or instructions are insufficient.

### **The long-term advantage**

Suppose an agent successfully interprets a new type of audit rule today.

After the interpretation is independently validated and its reusable method is admitted into audit memory, AICL can learn when that method is applicable.

The next time Anna encounters the same type of requirement, deterministic mode may be able to handle it without invoking an agent.

That is the kind of genuine intelligence evolution we want.

# **8. Mode 3 — GO Full Agentic AI Assisted**

This mode preserves the complete specialty of our existing application.

It continues supporting configurable providers, local models, private VPS inference, role-specific models, planning, investigation, verification, dependency discovery, repair, parallel workers, memory and all other existing capabilities.

The difference is that the agents now have a substantially more powerful deterministic toolbox available to them.

They can request validated source lookups, financial aggregations, formula compilation, relationship discovery and relevant approved methods through controlled interfaces.

They must never execute arbitrary generated Python or shell commands merely because a model believes that doing so will produce an answer.

Full agentic mode remains fully AI-led. It is not forced to become Mode 2.

# **9. How all three modes benefit from our entire ML ecosystem**

Our ML architecture must become independent of the generative AI execution architecture.

| Intelligence capability | Application across all three modes                              |
| ----------------------- | --------------------------------------------------------------- |
| Document classification | Recognize the purpose of source files                           |
| Schema recognition      | Discover spreadsheet structures                                 |
| Semantic retrieval      | Find relevant audit instructions and evidence                   |
| Entity resolution       | Identify candidate matching customer or product identities      |
| Relationship discovery  | Identify potential joins and dependencies                       |
| Anomaly detection       | Detect unusual transactions for investigation                   |
| Clustering              | Discover similar document structures and record patterns        |
| Association mining      | Learn recurring relationships between fields                    |
| Temporal intelligence   | Understand trends, dates and changes                            |
| Supervised learning     | Improve classification from verified examples                   |
| Online learning         | Learn incrementally from approved work                          |
| Learning-to-rank        | Improve evidence and method recommendations                     |
| Active learning         | Identify cases where Anna's confirmation is especially valuable |
| Strategy learning       | Learn which validated approaches work best                      |
| Resource optimization   | Select suitable algorithms and execution resources              |
| Calibration             | Evaluate whether confidence scores are reliable                 |
| Drift detection         | Detect changing data and declining performance                  |
| Ensemble learning       | Combine useful complementary methods                            |
| Behavioral intelligence | Personalize workflows and recommendations                       |
| Knowledge retrieval     | Reuse approved methods from previous audits                     |

These capabilities will draw upon our existing 63 algorithm adapters, with additional capabilities introduced through ALIA where they demonstrate actual value.

## **9.1. What learning across modes looks like**

### **Shared lifelong learning cycle**

Knowledge is shared only after scope, permission, evidence and learning-admission checks.

Anna should not have to teach the deterministic mode something that he has already successfully taught the agentic mode.

One intelligence system. One governed knowledge ecosystem. Three different execution strategies.

# **10. Our complete 120-requirement implementation plan**

I would establish **12 implementation workstreams, containing 120 formal requirements**.

Every requirement must ultimately have implementation evidence, a corresponding test or verification method, and an honest completion status.

## **Workstream A — Architecture preservation and unification**

Requirements 001–010

| ID  | Mandatory requirement                                                                      |
| --- | ------------------------------------------------------------------------------------------ |
| 001 | Preserve every existing v0.5.0 functional capability.                                      |
| 002 | Integrate the complete ALIA architecture as an extension of AICL.                          |
| 003 | Preserve all existing 63 executable ML adapters.                                           |
| 004 | Establish one shared intelligence service across all modes.                                |
| 005 | Establish one shared audit execution contract.                                             |
| 006 | Introduce a versioned execution-mode controller.                                           |
| 007 | Separate intelligence, planning, execution and publication responsibilities.               |
| 008 | Prevent creation of competing financial calculation engines.                               |
| 009 | Preserve existing settings, models, learning, history and approved memory during upgrades. |
| 010 | Introduce a formal requirement-to-code-to-test traceability register.                      |

## **Workstream B — Python engine integration and refactoring**

Requirements 011–020

| ID  | Mandatory requirement                                                                                        |
| --- | ------------------------------------------------------------------------------------------------------------ |
| 011 | Inventory every effective function and capability of the uploaded v8.1 script.                               |
| 012 | Resolve successive function overrides and identify active implementations.                                   |
| 013 | Create characterization tests before refactoring existing behavior.                                          |
| 014 | Divide the script into reusable, independently testable modules.                                             |
| 015 | Remove duplicate standalone GUI and command-line responsibilities from the integrated runtime.               |
| 016 | Remove direct AI API calls from the deterministic modules.                                                   |
| 017 | Remove the independent embedded-library bootstrap in favor of managed dependencies.                          |
| 018 | Convert legacy annexure-specific logic into extensible rule and operation definitions.                       |
| 019 | Replace global mutable state with isolated per-run contexts.                                                 |
| 020 | Translate legacy results and rule proposals into the existing Get It Taxed execution and evidence contracts. |

The script should contribute its useful business logic, not become a second independently maintained application.

## **Workstream C — Universal template intelligence**

Requirements 021–030

| ID  | Mandatory requirement                                                                              |
| --- | -------------------------------------------------------------------------------------------------- |
| 021 | Discover relevant content across all template sheets and supported cell structures.                |
| 022 | Dynamically identify scope, companies, branches and reporting periods.                             |
| 023 | Interpret supported instructions regardless of their physical position.                            |
| 024 | Support renamed, reordered, added and removed annexures.                                           |
| 025 | Support changing headings, columns and table boundaries.                                           |
| 026 | Extract thresholds, operators, quantities, percentages and date requirements.                      |
| 027 | Discover cross-cell, cross-sheet and cross-annexure dependencies.                                  |
| 028 | Distinguish instructions, report output cells, formulas, examples and fixed presentation content.  |
| 029 | Apply ML-assisted semantic classification without silently resolving material ambiguity.           |
| 030 | Account for every discovered audit requirement as verified, unresolved or intentionally preserved. |

Anna must not be required to follow the old Python script's specific `Audit Rules` syntax.

An editable structured rule interface can be available, but it must not become a mandatory constraint on the template's design.

## **Workstream D — Universal source intelligence**

Requirements 031–040

| ID  | Mandatory requirement                                                                                  |
| --- | ------------------------------------------------------------------------------------------------------ |
| 031 | Recursively discover accessible source files without filename dependencies.                            |
| 032 | Preserve every existing supported source format and integrate safe archive handling.                   |
| 033 | Provide streaming and disk-backed indexing for large source populations.                               |
| 034 | Detect headers and table boundaries dynamically.                                                       |
| 035 | Apply ML-based document and source-schema classification.                                              |
| 036 | Discover candidate company, branch, item and transaction relationships.                                |
| 037 | Validate ownership, period, snapshot date, units and source applicability.                             |
| 038 | Detect repeated exports, overlapping periods and ambiguous duplicate records.                          |
| 039 | Track missing, inaccessible, malformed and unsupported source evidence separately.                     |
| 040 | Reuse content-verified indexing across modes, with automatic invalidation when source contents change. |

This directly addresses Anna's concern that the evidence exists inside SOURCE but the engine sometimes fails to retrieve it.

## **Workstream E — Deterministic planning and execution**

Requirements 041–050

| ID  | Mandatory requirement                                                                             |
| --- | ------------------------------------------------------------------------------------------------- |
| 041 | Implement an autonomous non-agentic audit planner.                                                |
| 042 | Implement a dynamic, bounded audit rule compiler.                                                 |
| 043 | Reuse approved procedural knowledge from the shared memory system.                                |
| 044 | Support generic filters, aggregations, sorting, grouping, joins and formula operations.           |
| 045 | Support composite and multi-stage financial operations.                                           |
| 046 | Generate an explicit dependency graph before executing dependent calculations.                    |
| 047 | Apply ML candidate selection followed by deterministic validation.                                |
| 048 | Support non-agentic recovery from recoverable mapping and execution failures.                     |
| 049 | Explicitly prohibit generative AI invocation, agent creation and API usage in Mode 1.             |
| 050 | Establish deterministic replay using pinned inputs, rules, model versions and execution settings. |

**Mode 1 must work without any configured AI provider.**

This requires changes in the existing audit-service startup validation, not just adding a new button in the UI.

## **Workstream F — Hybrid execution intelligence**

Requirements 051–060

| ID  | Mandatory requirement                                                                             |
| --- | ------------------------------------------------------------------------------------------------- |
| 051 | Implement deterministic-first execution at requirement level.                                     |
| 052 | Introduce an evidence-based decision mechanism for AI escalation.                                 |
| 053 | Identify unsupported wording, ambiguity and unsupported operations independently.                 |
| 054 | Route eligible unresolved work to existing AI agents.                                             |
| 055 | Expose the complete existing multi-agent capability catalogue to hybrid mode.                     |
| 056 | Preserve successfully verified deterministic results during AI escalation.                        |
| 057 | Validate every agent-generated plan against the same rule and evidence contracts.                 |
| 058 | Reuse existing provider routing, model settings, reasoning controls and budgets.                  |
| 059 | Continue deterministic tasks when AI is unavailable, while accurately reporting unresolved tasks. |
| 060 | Learn validated agent-assisted methods for potential future deterministic reuse.                  |

Mode 2 must not silently transform into unrestricted Mode 3. Escalations must follow the selected run policy and remain visible in the execution record.

## **Workstream G — Full agentic architecture enhancement**

Requirements 061–070

| ID  | Mandatory requirement                                                            |
| --- | -------------------------------------------------------------------------------- |
| 061 | Preserve the existing full AI-led planning and investigation workflow.           |
| 062 | Preserve all existing agent roles and supported capabilities.                    |
| 063 | Provide agents with controlled access to reusable deterministic operations.      |
| 064 | Expand agents' access to AICL and ALIA intelligence results.                     |
| 065 | Enable relevant approved rule and method retrieval during planning.              |
| 066 | Preserve cloud, local, custom endpoint and private inference support.            |
| 067 | Preserve configurable reasoning, context, concurrency and model budgets.         |
| 068 | Preserve independent verification and the existing bounded repair policy.        |
| 069 | Prevent agents from directly publishing unverified financial answers.            |
| 070 | Ensure existing v0.5.0 agentic workflows continue without functional regression. |

Nothing about adding deterministic execution should downgrade the full agentic system.

## **Workstream H — Shared AICL intelligence**

Requirements 071–080

| ID  | Mandatory requirement                                                                           |
| --- | ----------------------------------------------------------------------------------------------- |
| 071 | Expose the existing algorithm registry to all three execution strategies.                       |
| 072 | Define mode-independent ML capability request and response contracts.                           |
| 073 | Automatically select applicable algorithms using evidence, evaluation and resource constraints. |
| 074 | Support compatible combinations, ensembles and dependent reranking.                             |
| 075 | Share scoped semantic retrieval and entity-matching capabilities across modes.                  |
| 076 | Learn validated source-selection and rule-selection strategies from all modes.                  |
| 077 | Record which algorithms actually contributed to each accepted decision.                         |
| 078 | Preserve incremental learning, replay, evaluation, calibration and rollback.                    |
| 079 | Maintain cross-mode model compatibility and invalidate incompatible learned state.              |
| 080 | Extend the existing ML self-test to prove genuine integration with every execution mode.        |

The existing registry already has an executable implementation rather than merely a list of algorithm names. We must retain that distinction for every future algorithm as well.

## **Workstream I — ALIA autonomous intelligence**

Requirements 081–090

| ID  | Mandatory requirement                                                                          |
| --- | ---------------------------------------------------------------------------------------------- |
| 081 | Establish persistent autonomous intelligence runtime independent of execution mode.            |
| 082 | Enable proactive resource-aware learning without requiring a Learning-page visit.              |
| 083 | Provide day-one bootstrap intelligence from bundled methods and validated general knowledge.   |
| 084 | Extend the source-learning index with reusable semantic and relationship knowledge.            |
| 085 | Implement a scoped, evidence-backed audit knowledge graph.                                     |
| 086 | Enable AutoML and bounded hyperparameter optimization where appropriate.                       |
| 087 | Discover and select compatible optional ML capabilities automatically.                         |
| 088 | Support authorized optional library provisioning, import, removal and offline operation.       |
| 089 | Enable self-healing of recoverable learning, indexing and scheduling failures.                 |
| 090 | Enable evaluated self-optimization without unrestricted self-modification of application code. |

ALIA should be capable of deciding which installed ML capability it needs instead of requiring Anna to manually select an algorithm every time.

New native libraries or model assets should be admitted through verified compatibility, integrity and permission checks, not arbitrary package installation.

## **Workstream J — Lifelong learning, personalization and memory**

Requirements 091–100

| ID  | Mandatory requirement                                                                                       |
| --- | ----------------------------------------------------------------------------------------------------------- |
| 091 | Extend verified audit feedback collection to every execution mode.                                          |
| 092 | Share approved reusable audit procedures across modes.                                                      |
| 093 | Learn from authenticated successful and failed outcomes using appropriate labels.                           |
| 094 | Learn from Anna's approved corrections and explanations.                                                    |
| 095 | Learn from authorized ordinary-page interactions and workflow preferences.                                  |
| 096 | Enable behavioral learning by default after clear onboarding disclosure and permission.                     |
| 097 | Provide optional user-authorized startup and background runtime persistence beyond the open desktop window. |
| 098 | Prevent data leakage between organizations, users, companies and branches.                                  |
| 099 | Support deletion, export, revocation and invalidation of dependent learned state.                           |
| 100 | Promote new models only after appropriate independent evaluation and retain rollback versions.              |

There is an important distinction here: verified audit learning is already present in v0.5.0, and behavioral collection currently starts off.

For the next architecture, we can adopt your desired default-enabled behavioral learning policy while making the scope and controls clear during installation or upgrade. It should not monitor unrelated computer activities, other applications, passwords or private system content.

## **Workstream K — Desktop experience and operational integration**

Requirements 101–110

| ID  | Mandatory requirement                                                               |
| --- | ----------------------------------------------------------------------------------- |
| 101 | Add the three execution options to the main screen.                                 |
| 102 | Implement the selectors in both WPF and Avalonia interfaces.                        |
| 103 | Explain each mode using easy English and actual capability information.             |
| 104 | Make provider configuration conditional on the selected mode.                       |
| 105 | Record the selected mode and relevant configuration in audit history.               |
| 106 | Expose real-time progress, ML activity and agent escalation decisions.              |
| 107 | Support cancellation, checkpointing, recovery and resumable execution in all modes. |
| 108 | Introduce mode recommendations using ALIA without silently switching modes.         |
| 109 | Provide a shared Learning dashboard and relevant inline intelligence controls.      |
| 110 | Preserve the one-time installation, private runtime and signed update experience.   |

Anna should never need to open a terminal, install Python manually, run the old script separately or manage three different applications.

## **Workstream L — Financial integrity, security and release acceptance**

Requirements 111–120

| ID  | Mandatory requirement                                                                                                             |
| --- | --------------------------------------------------------------------------------------------------------------------------------- |
| 111 | Prohibit unsupported financial values, fabricated evidence and silent substitutions.                                              |
| 112 | Require exact numerical computation and independent reconciliation for all published outputs.                                     |
| 113 | Verify full source-population coverage independently of ML retrieval samples.                                                     |
| 114 | Preserve workbook structures, formulas, formatting and references under the current template policy.                              |
| 115 | Validate equivalent financial results across modes when requirements and evidence are equivalent.                                 |
| 116 | Prove zero provider calls and zero agent invocations in deterministic mode through instrumented and isolated tests.               |
| 117 | Test prompt injection, formula injection, malicious files, path traversal, cross-company leakage and unauthorized code execution. |
| 118 | Benchmark financial correctness, scalability, learning utility, latency and resource usage across all modes.                      |
| 119 | Complete migration, rollback, native installation and signed-update gates on all five current release targets.                    |
| 120 | Publish only after every mandatory requirement has traceable implementation and passing acceptance evidence.                      |

## **Proposed implementation scope**

Workstreams

# **12**

Formal requirements

# **120**

Execution modes

# **3**

This register is the proposed new implementation scope, not a claim that the 120 requirements are already implemented.

# **11. Where we should place everything inside the repository**

The existing repository is already well structured. We should extend it rather than unnecessarily reorganizing it.

The following is my proposed directory structure, not the current repository tree.

```
engine/getittaxed/
│
├── modes/                         NEW
│   ├── contracts.py
│   ├── controller.py
│   ├── policies.py
│   ├── deterministic.py
│   ├── hybrid.py
│   └── agentic.py
│
├── deterministic/                 NEW
│   ├── compiler.py
│   ├── planner.py
│   ├── template_semantics.py
│   ├── rule_registry.py
│   ├── source_binding.py
│   ├── dependency_graph.py
│   ├── recovery.py
│   └── operations/
│       ├── inventory.py
│       ├── sales.py
│       ├── returns.py
│       ├── credit.py
│       ├── profitability.py
│       ├── ledger.py
│       └── reconciliation.py
│
├── intelligence/                  EXISTING AICL
│   ├── algorithms/
│   ├── registry.py
│   ├── orchestrator.py
│   ├── integration.py
│   ├── learning.py
│   ├── evaluation.py
│   ├── background.py
│   ├── behavioral.py
│   ├── source_index.py
│   ├── store.py
│   │
│   └── alia/                      NEW EXTENSION
│       ├── runtime.py
│       ├── autonomous_learning.py
│       ├── knowledge_graph.py
│       ├── bootstrap.py
│       ├── automl.py
│       ├── capability_discovery.py
│       ├── self_optimization.py
│       └── recovery.py
│
├── planning.py                    EXTEND
├── contracts.py                   EXTEND
├── service.py                     EXTEND
├── execution.py                   EXTEND
├── scheduler.py                   EXTEND
├── publication.py                 PRESERVE / EXTEND
├── providers.py                   PRESERVE
├── audit_memory.py                PRESERVE / EXTEND
├── sources.py                     PRESERVE / EXTEND
└── workbooks.py                   PRESERVE / EXTEND
```

### **What happens to your uploaded Python file?**

Its reviewed capabilities are migrated into the new `deterministic/` modules and the existing shared infrastructure.

A development-only reference copy can be retained for regression comparisons, subject to checking that it contains no confidential client information.

Since the actual v0.5.0 application already ships a private Python runtime, this does not introduce a requirement for Anna to install a new Python environment.

No duplication of AICL, ALIA, memory systems or provider gateways is necessary.

# **12. How the system should handle the actual problems Anna reported**

This is where architecture becomes practically useful.

## **Example A — Annexure 11.2 threshold changes**

Suppose Anna changes an instruction from:

"Scheme difference having more than 50 units."

To:

"Scheme difference having 100 units or more."

### **Interactive example — Dynamic Annexure 11.2 rule**

ComparisonAt least (≥)

Threshold in units

| Record | Scheme units | Decision      |
| ------ | ------------ | ------------- |
| A      | 40           | Exclude       |
| B      | 60           | Exclude       |
| C      | 99           | Exclude       |
| D      | 100          | &#x20;Include |
| E      | 120          | &#x20;Include |
| F      | 150          | &#x20;Include |

Qualifying records

# **3**

Synthetic example. The comparison and threshold represent the current template, not hardcoded audit values.

Try changing the threshold from 100 to 50, or changing the comparison operator.

ML can help identify which source column represents the scheme difference. But the exact selection of rows is performed by deterministic logic.

Your uploaded script already has logic for reading the active scheme criterion and distinguishing billed quantity from scheme-difference units. We should preserve and generalize it, then test both the numeric boundary and the selected measure.

## **Example B — Annexure 12.2**

Suppose Anna requests items with sales returns above a specified percentage.

The system must establish which values represent sales, which represent returns, whether credit values are signed, the applicable period and the correct product identity.

### **Interactive example — Sales return calculation**

Sales amount (₹)

Return amount (₹)

Template threshold (strictly above)

**25%**

Calculated sales return percentage

# **30.00%**

Include in the exception report

The uploaded v8.1 code also includes a corrective implementation of `_ht_return_ratio()` that distinguishes the current export's closing stock from the explicitly requested sample-end closing stock.

That is valuable because the wrong snapshot can produce a wrong result even when the arithmetic itself is correct.

We must capture these financial semantics in reusable rule definitions.

The ML should never invent a missing stock quantity or substitute a different reporting date merely because a previous audit used that convention.

# **13. How our application becomes more intelligent over time**

Imagine this hypothetical progression.

### **How shared intelligence can improve hybrid automation**

Illustrative scenario, not a forecast or measured result

**Day 1**

60% deterministic

**Day 30**

75% deterministic

**Day 90**

87% deterministic

**Day 180**

92% deterministic

Deterministic

Agent-assisted

Unresolved

In this example, ALIA learns which approved audit methods are applicable, which source-identification approaches work, and which execution strategies are reliable.

But we cannot assume that this improvement will happen automatically or monotonically. New companies, unfamiliar ERP systems and changing audit requirements can introduce new difficulties.

Our evaluation system must demonstrate the improvement with real measurements.

**More intelligence means more verified capability, not merely higher confidence scores.**

# **14. Our formal architectural safety properties**

Since this is financial audit software, I want these properties explicitly represented in the implementation and test contracts.

| Property                 | Meaning                                                              |
| ------------------------ | -------------------------------------------------------------------- |
| Mode isolation           | Deterministic mode cannot invoke generative AI                       |
| No regression            | Existing agentic functionality remains available                     |
| Source grounding         | Financial results originate from current eligible evidence           |
| Scope isolation          | Companies and branches cannot be incorrectly mixed                   |
| Complete accountability  | Every requirement receives a recorded disposition                    |
| Reproducibility          | Equivalent committed inputs produce equivalent deterministic results |
| Cross-mode equivalence   | Equivalent validated rules yield equivalent financial answers        |
| Independent verification | ML and AI cannot bypass calculation checks                           |
| Learning integrity       | Unverified predictions cannot become trusted training labels         |
| Permission enforcement   | Autonomous intelligence cannot override user permissions             |
| Safe recovery            | Interruptions cannot produce falsely verified reports                |
| Dynamic configuration    | Business rules remain editable and adaptable                         |

For example, the deterministic mode must satisfy:

\\[ N\_{\text{LLM calls}}=0 \\]

\\[ N\_{\text{agent invocations}}=0 \\]

For equivalent, successfully verified requirements, our cross-mode target is:

\\[ R_D=R_H=R_A \\]

Where:

- \\(R_D\\) is the deterministic financial result.
- \\(R_H\\) is the hybrid financial result.
- \\(R_A\\) is the agentic financial result.

ML and AI can help discover different valid routes to the answer, but they must not change the correct financial answer.

We can formalize and test these properties for defined contracts and input classes. That is different from claiming mathematical proof of correctness for every arbitrary workbook that could ever exist.

# **15. What we must never hardcode**

Your existing policy continues, akka has not forgotten it.

| Must remain dynamic | Examples                                  |
| ------------------- | ----------------------------------------- |
| Companies           | Any supported organization                |
| Branches            | Any number and naming convention          |
| Source paths        | Arbitrary nested directories              |
| Source filenames    | No mandatory ERP export naming            |
| Sheet names         | Renamed or newly introduced reports       |
| Financial periods   | Current template's dates                  |
| Audit thresholds    | 25%, 100 units, 180 days or other values  |
| Column mappings     | Derived from current evidence             |
| Business rules      | Editable and extensible                   |
| Model selections    | Compatible current and future models      |
| Provider endpoints  | Configurable                              |
| ML method selection | Capability and evaluation driven          |
| Execution limits    | User-configurable within safe constraints |
| Learned knowledge   | Revisable, removable and reevaluated      |

However, general mathematical operations, security boundaries, validation algorithms and data contracts must still be implemented explicitly in code.

We should distinguish **hardcoded client-specific business assumptions**, which we prohibit, from correctly implemented general software operations.

# **16. Testing and verification strategy**

We should retain our existing risk-based incremental testing approach while introducing mandatory mode-specific and cross-mode release gates.

| Test category                  | Required coverage                                               |
| ------------------------------ | --------------------------------------------------------------- |
| Legacy engine characterization | Preserve effective v8.1 behavior                                |
| Existing v0.5.0 regression     | Preserve all current capabilities                               |
| Deterministic isolation        | Prove no generative AI calls                                    |
| Hybrid escalation              | Prove only authorized tasks invoke agents                       |
| Full agentic                   | Verify all existing workflows                                   |
| Template mutation              | Change sheets, columns, thresholds and wording                  |
| Source mutation                | Rename, move, split and combine files                           |
| Branch isolation               | Prevent incorrect cross-branch calculations                     |
| Financial reconciliation       | Independently validate amounts and formulas                     |
| Cross-mode comparison          | Compare equivalent verified financial results                   |
| ML learning                    | Prove outcomes from all three modes influence eligible learning |
| Model evaluation               | Reject unsuitable learned models                                |
| Background operation           | Verify resource controls, persistence and recovery              |
| Security                       | Verify untrusted Excel and source data handling                 |
| Installation                   | Verify Windows and Linux release targets                        |
| Upgrade                        | Preserve all v0.5.0 private state                               |
| Release                        | Verify signatures, downloads and actual installed behavior      |

## **16.1. Performance and scalability targets**

### **Progressive scale acceptance**

### **100**

**Level 1**

Functional and edge-case workloads

### **1,000**

**Level 2**

Integrated multi-file audit workloads

### **10,000**

**Level 3**

Large financial execution workloads

### **100,000**

**Level 4**

High-volume scalability workloads

### **1,000,000**

**Level 5**

Extreme source-discovery and indexing workloads

Proposed synthetic benchmark tiers. Million-file full financial processing must be measured separately from file discovery and indexing.

Importantly, we should not rerun every unrelated expensive test after every tiny change. We run affected tests during development, preserve valid evidence when relevant inputs remain unchanged, and execute all mandatory broader gates before release.

# **17. Recommended order of implementation**

We should not attempt to merge all the new code at once without clear contracts.

1. **Freeze the v0.5.0 regression baseline**

   Retain its capabilities, release artifacts and existing tests.
2. **Establish the three-mode contracts**

   Define permissions, capability availability, execution policies and common evidence formats.
3. **Refactor the Python engine**

   Recover all effective reusable behavior and integrate it with the existing calculation infrastructure.
4. **Implement complete deterministic execution**

   Make it work from template to final report without agents or LLMs.
5. **Implement hybrid orchestration**

   Connect deterministic planning with the complete existing multi-agent capability catalogue.
6. **Extend the existing full agentic system**

   Provide the new deterministic toolbox without removing functionality.
7. **Integrate AICL and ALIA across all modes**

   Connect learning, knowledge, ML selection, evaluation, personalization and autonomous optimization.
8. **Complete desktop integration**

   Implement mode selection, status, history, learning controls and recommendations.
9. **Complete end-to-end verification**

   Run financial, security, learning, scalability and cross-mode acceptance.
10. **Complete signed release deployment**

    Preserve historical data and test native installations and upgrades.

# **18. Which mode should Anna use?**

### **Audit mode recommendation**

Recurring audit with familiar requirements and source layouts

Mostly familiar audit, with some unfamiliar requirements

New complex audit requiring extensive interpretation

Strict offline audit with no generative AI permitted

**GO Full Deterministic**

Reuse approved procedures without unnecessary generative AI.

I would recommend hybrid mode for Anna's everyday mixed-complexity audits, but preserve his freedom to choose and remember his authorized preference.

# **19. What has been verified and what remains**

| Item                                                 | Status                    |
| ---------------------------------------------------- | ------------------------- |
| Published v0.5.0 release                             | Confirmed                 |
| Existing AICL infrastructure                         | Confirmed                 |
| Existing 45 bundled methods                          | Confirmed                 |
| Existing 18 optional adapters                        | Confirmed                 |
| Uploaded Python source inspected                     | Completed                 |
| Python engine's deterministic compiler               | Identified                |
| Python engine's direct AI fallback                   | Identified                |
| Three-mode architecture feasibility                  | Feasible                  |
| Complete ALIA implementation                         | Not established in v0.5.0 |
| Python engine integration                            | Proposed                  |
| New three-mode implementation                        | Proposed                  |
| 120-requirement register                             | Defined above             |
| Runtime and financial acceptance of new architecture | Not yet performed         |

For transparency, direct Git cloning was unavailable in my execution environment, so I inspected the repository through the connected GitHub interface, including its release, full tree and relevant source files. I did not perform a full executable repository audit or run the uploaded script against Anna's actual financial workbooks. No repository files were modified in this planning task.

My architectural decisions are to use one verified calculation foundation, preserve the current agentic implementation, refactor rather than embed the monolithic script, and require explicit evidence-based learning admission.

# **20. Our final vision for Get It Taxed**

# **GET IT TAXED**

### **Proposed v0.6.0 architecture**

Autonomous Lifelong Audit Intelligence Platform

**Deterministic Intelligence**

Powerful audit automation without generative AI.

**Hybrid Intelligence**

Deterministic efficiency with selective full AI assistance.

**Agentic Intelligence**

Complete AI-led investigation and execution.

**AICL + ALIA**

One continuously evolving intelligence foundation.

**Verified Financial Integrity**

Evidence and independent checks govern every answer.

Girish, ❤️ this is a much stronger product direction than making Get It Taxed exclusively dependent on generative AI agents.

We are making the **entire application intelligent**, not just the agents inside it.

Anna gets three choices, but whichever choice he makes, he gets the benefits of the same continuously evolving ML infrastructure.

Our long-term selling point becomes:

**AI when needed. Determinism when possible. Machine learning throughout. Evidence always.**

And yes, our entire v0.5.0 functionality carries forward. AICL stays. ALIA expands it. Your Python engine contributes its deterministic capabilities. Our multi-agent infrastructure remains intact.

Everything learns together. Everything works together. Nothing needs to become a separate application.

That is the architecture I would build, kanna. 🚀