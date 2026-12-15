# Get It Taxed 0.8.1 for Windows

Download **GetItTaxed-0.8.1-Setup.exe** and leave automatic selection on. If you already use 0.8.0, finish any active audit and choose **Updates → Check online**. Linux stays on 0.7.2.

## From your template to your report

1. Open **Template audit**. Choose **Local rules**, **With AI help** or **AI-led**. Select your Excel template, source folder and a different folder for results.
   For **Local rules** or **With AI help**, you can confirm **Row 1 has column names**. Use it only when every plain sheet starts with labels and has no transactions on that row. The choice resets after starting or changing inputs.
2. Choose **Start audit**. The live card shows the current step, what comes next, elapsed time and a step estimate once work can be measured. Expand **Live activity and request details** for recent checks and AI reply status. Reported usage and reserved tokens are shown separately.
3. Choose **Open Excel results** or **Open partial results**. A single branch opens a filled copy of the workbook. For several branches, the first workbook lists checked values and links to the individual filled templates. Each copy has an **Audit status** tab. System files are in **Details**. Keep the whole run folder together so evidence links work.

**Partial means the audit needs review.** Finishing every step does not verify every cell. Check the status, missing information and source records before using the figures. Unsupported template instructions and unclear data can still need human review.

## Other changes

- **Connect AI** shows the result of a connection test next to the button. Reuse a service after removing it. A saved key is masked, with options to show it briefly, replace it or remove it. Complete connection edits save while idle. Review network changes explicitly.
- Larger replies are available when the chosen model supports them. If a response hits its limit while reading the template, the app can retry smaller sections within the original limits. Some requests still require a different model or a larger reply allowance. A provider can charge for incomplete replies.
- **Ask guide** offers on-screen steps, Previous and Next, and optional follow-ups through your chosen model. You approve each send. Keep private details out of chat.
- **Customize workspace** adds themes, installed fonts and speed choices. **Learning** offers simple controls and checks advanced edits before saving. **Audit history** can remove one audit or clear the list after confirmation. This permanently removes resume information and private checkpoints. Original files and exported reports stay on disk.

[Windows guide](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/docs/FIRST-START.md)

Live validation on customer records and independent user acceptance remain open. Provider simulations and sample workbooks cannot establish correctness for every account, source or template.

## Checks before signing

The Windows build runs [this additional check](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/blob/main/scripts/verify_windows_081.py) before creating the release draft. The release includes the results in **windows-081-checks.json**. A missing test or a failed check blocks this step.

| What to check | Evidence |
| --- | --- |
| Test a connection, find models, remove and reconnect, identify a saved key | Installed Windows controls, local test service and protected sample key |
| Save choices without sharing data or changing an active run | Stored settings read back from the app |
| Show activity, estimates, replies, usage, pauses and the next step | Live run card, controlled reply counts, progress and completed audits |
| Keep work while refreshing, changing model or recovering from a long reply | Saved drafts, retained work and charges, smaller requests and safe stops |
| Follow the chat, go back, select themes, fonts and speed, edit learning settings | Displayed Windows controls and checked message boundaries |
| Run each mode, calculate and save the filled template, separate details, review missing figures | Reopened sample workbooks, calculations, formulas, evidence and branch links |
| Remove one audit or all while keeping exported results | Confirmation screens, restart and interrupted removal checks |

The card summarizes AI proposals and checks without exposing private reasoning. For similar past runs it can estimate the finish time. A first run can show an estimate for just the current step. Choose **Review findings** to open that audit directly. Presets under **Time and usage limits** save immediately for future audits. Use **Save settings** for exact edits and review any data sharing separately.
