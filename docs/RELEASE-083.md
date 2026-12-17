# Windows 0.8.3

[Download Windows setup](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.8.3/GetItTaxed-0.8.3-Setup.exe) · [Installation guide](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.8.3/docs/FIRST-START.md) · [Checksums](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.8.3/SHA256SUMS.txt)

Already installed? Finish the current audit, then choose **Updates → Check online → Download update**. Follow the prompts and reopen the app from its shortcut. Linux stays on 0.7.2.

## Start with a new template audit

Use a copy of the workbook and a separate results folder. The app keeps the original files unchanged. An older paused audit still has its original settings, source inventory, request counts and spending limits.

1. Choose **Template audit**, the master workbook, the source folder and the output folder.
2. For ordinary spreadsheets, confirm the first row contains column names only if that is true for every plain sheet. The engine can use an unambiguous layout even when there is no written instruction. Explicit instructions and filters take priority.
3. For an AI-led audit, leave **Prepare local Excel results before asking AI** on. The extra local pass can take time. It reuses the captured evidence without making model requests.
4. Choose **Open local results** when it appears. The local workbook has its own verification status. AI checks continue separately and may find different requirements.
5. Check **Audit status** and follow the links to the actual cells. A partial workbook still has work left. A review list explains why the app could not verify any values. A blank is never proof of a zero.

## Check an earlier report for a missing formula

Open **Clarify a template instruction in a new copy**. Choose an earlier completed workbook, then **Find calculation choices**. For invoice price differences, the app can point to the calculation used by matching formulas in the earlier report. Check the direction of subtraction, the rate being compared and the quantity multiplier. Review the wording and save a separate master only if it still fits this audit. Then run that copy against the current source folder.

This check requires one clear grid with consistent formulas for both variation columns. It accepts columns in different positions. Mixed rules, old values without formulas and cross-row calculations do not supply a suggestion. The app copies no amounts and never approves a historical rule on its own.

## What changed

- Windows ARM64 can install the reviewed Ollama 0.40.23 archive. The app checks the full download and all executable dependencies before excluding one unused x64 library. A different archive or file cannot use this exception.
- Large spreadsheets show row progress during long scans. The report writer counts real values, including zero and false. It excludes cleared cells and unused formatting.
- Local rules stop repeating an unresolved instruction when a fresh check against the same captured evidence still finds no calculation. The issue stays visible after reopening the audit. Temporary errors keep their repair allowance.
- A failed or incomplete AI review no longer removes valid local work in assisted mode. AI-led runs can keep the separate local workbook after a budget stop.
- The planner groups repeated evidence when it fits. It checks minimum request and token needs earlier and can pause after repeated timeouts. Resume keeps earlier usage and completed checks.
- The Windows activity panel distinguishes a stalled request, a limit and a result that needs review. History keeps the local copy linked to its AI audit.
- [Connect a local assistant](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/v0.8.3/docs/LOCAL-ASSISTANT.md) to start a local audit and share selected diagnostic information from ChatGPT Desktop or another local MCP client.

These changes do not guarantee that every wording, column or source layout can be interpreted. The app flags uncertain filters, incompatible populations and missing evidence for review. Check partial results against the source before using them.
