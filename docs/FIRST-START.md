# Get It Taxed for Windows

<a id="install-or-update-091"></a>

## Install or update 0.9.2

Use **64-bit Windows 10 or Windows 11** on x64 or ARM64. Home, Pro, Pro N, Education, Enterprise and other editions use the same file. Check **Settings → System → About → System type** if you are unsure. A 64-bit processor running 32-bit Windows cannot use this installer.

**Already using 0.9.1 or the corrected 0.9.0?** Finish active work, back up your data and open **Updates → Check online**. Choose **Download and install** once. Check for 0.9.2 in **Updates** after restart. See [required updates](#maintain-the-application).

**First installation or an older launcher?** Use the installer to replace both the app and its launcher. The first 0.9.0 installer blocked Windows 10 and early Windows 11 builds. If you saw “This program does not support the version of Windows your computer is running,” use the new download below.

1. Finish any audit, back up your data and close Get It Taxed. Download [GetItTaxed-0.9.2-Setup.exe](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.9.2/GetItTaxed-0.9.2-Setup.exe).
2. Check the file against the checksums on the [0.9.2 release page](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/tag/v0.9.2). Run the newly downloaded installer. Leave processor selection on **Automatic**.
3. Open **Template audit**. Choose **Local rules** and **Run offline sample**. Open **Audit history** to see the result. No API key is needed.
4. For a report, choose your template workbook, the folder with records and a separate folder for reports. For a quick question instead, open **Workspace** and add a file.
5. On any page choose **Ask guide**, then a topic and **Show steps**. Choose **Next step** when ready. Type a short question and choose **Ask** to look up instructions offline. **Ask my model** requires a saved model and asks permission each time. Leave private details out.

The installer accepts Windows 10 starting at build 10240 and Windows 11 without checking the edition name. Testing covers selected builds and editions. [Microsoft’s .NET support list](https://learn.microsoft.com/en-us/dotnet/core/install/windows#supported-versions) covers a narrower set of Windows versions. The in-app sign-in uses the [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/). Some Windows installations need this component separately. Optional tools such as ChatGPT Desktop have their own requirements. If setup still fails, record the error, the installer filename and the **OS build** under **Settings → System → About**.

## Choose a chat connection

**Using regular ChatGPT?** Open **Connections** in Get It Taxed. Check app access and choose **Connect ChatGPT**. Review the account and select **Connect this account**. With the system tray option on, you can close Chrome and the app window. Keep this PC awake and online. Select **Get It Taxed Chat** on that account in a supported chat. For local Codex use **Open Codex setup**. [Connect and test your first message](LOCAL-ASSISTANT.md)

## If the app returns to 0.8.3

An upgrade may have restored 0.8.3 after a failed startup. You might also be opening an older copy from a different folder. The 0.8.3 updater can replace application files, but only the installer can replace its startup and recovery program.

1. Finish any open work. Back up your reports and application data, then close Get It Taxed.
2. Run the [current installer](#install-or-update-092). Use your existing **program** folder, separate from your audit files. Keep **Automatic** selected. There is no need to uninstall or delete the data folder.
3. Open **Get It Taxed** from the Start menu and check **Updates** for 0.9.2. Close and reopen it once to confirm which copy starts.
4. If 0.8.3 still opens, check the shortcut’s **Properties → Target** for another installation. Record the version and error. Use **Help & diagnostics** to collect an optional diagnostic report before trying again.

## Where is my filled workbook?

1. Choose **Start audit**. The progress bar shows how far the current work has gone. An estimate appears once the app can measure progress. Open **Live activity and request details** for recent steps and AI request counts. The numbers a provider reports can include reasoning in its output total.
2. For an AI-led audit, choose **Open local results** when available to see what the local checks found. Choose **Open Excel results** when ready. **Open partial results** means that some checks still need your attention. Read **Audit status** in the workbook. A blank unresolved cell is not a zero.
3. If there are multiple branches, open **Start here** in the overview and select a workbook. Each branch has its own copy of your template. The Results tabs list values and review items across branches without mixing their totals.
4. The folder name includes the start date, mode and company when known. **Results** contains Excel files. The app keeps evidence and technical files in **Details**. Move these folders together. Earlier copies are marked as previous results when you recheck an audit.
5. In **Audit history**, find an audit and choose **View details**. Removing one audit or clearing history permanently removes its saved progress and private copies. The original records and exported files stay on disk.

## When a report looks empty

Open the branch workbook. On **Audit status**, select the first verified cell beside the tab name. The list also shows tabs with no output. A template can include instructions or headings that have no matching calculation yet.

If you see an archive error, choose the complete extracted folder by itself and **Start audit** again. Resume keeps the old list of files. The app checks nested RAR files and can recognize identical files under an archive's matching folder. Keep older copies outside the folder you choose.

For a price difference or an item sales return comparison, choose **Clarify a template instruction in a new copy → Find calculation choices**. Only pick a formula when you know which price to compare, which way to subtract or which measure and stock date to use. Check the proposed wording and save a new copy.

If the AI stops replying, **Connect AI** has two, five and ten minute wait choices in the advanced connection settings. The app retries some interruptions automatically. Each request can cost money. A longer wait does not increase your overall limit. If you need a result while the service is down, choose **Run a separate local audit** on the paused card. This reads the current files again and keeps the original audit in history.

## Connect AI

1. Choose **Connect AI**. Pick the company that gave you the key. For OpenAI, check that you see **api.openai.com**. Do not enter a key under a different service. Choose **Other service** for your own server or regional address.
2. If asked, enable internet access. This allows online model lists. Signed app updates connect separately. You decide separately whether online services may receive audit data.
3. Paste your API key. Choose **Find models** with the model box empty. Choose a model from the list. If the list is empty, check the service and key. A chat subscription may not include API access.
4. Leave **Thinking and reply length** at its defaults to start. For models with confirmed choices you can adjust thinking. Shorter replies can reduce usage. Choose **Settings → Time and usage limits** to limit a whole audit.
5. Choose **Use this model to plan, check and correct the work**. Only allow online audit sharing if you have permission to send those records. Save settings, then test the connection. A test may use paid credits.
6. In **Template audit**, choose **With AI help** to start with local rules, or **AI-led** for help planning the work. Choose **Test configured models** before real work. Check all results against the records.

Look for **Connection passed** or **Connection test failed** after the sample runs. Complete model changes save while idle. Network changes still need your approval. A row of dots with **Saved on this PC** means the key is stored. Use **Replace key** or remove it from this computer. Only reveal a key in private. Removing it here does not cancel it with the provider.

If the model ran out of room, first check whether the app split the work into smaller sections. For a paused audit choose **Choose models for this audit**, check the reply length and select a compatible model. Apply it to the paused run. Its spent budget and earlier checks stay in place. A larger reply can cost more. The overall limit still applies.

## Use AI on this PC

1. Open **AI on this PC**. Install Ollama or import a trusted Ollama ZIP. Choose **Start Ollama**.
2. Choose a size and download a model, or enter a name and import a GGUF file. Downloads require internet access. Existing files can be used offline.
3. Choose **Refresh models**. For advice about installed models, open **Which model fits this computer?** Select one and choose **Use for every audit step**. Test it on a sample.

## Make the app yours

Open **Workspace → Customize workspace** for the theme, font, pace, text size, profile or backup. Quick themes and fonts can save automatically on a personal profile when no other edits are waiting. Choose **Save changes** and review them. Back up your profile before resetting it. Open **Settings → Advanced settings · All preferences** to search the full list and choose the level of detail. Use **Review profile changes** to check your edits.

## Earlier installers and detailed reference

The installer instructions below describe historical versions. For 64-bit Windows 10 and 11, use the [0.9.2 installer](#install-or-update-092).

### Install or update 0.9.0

If you need to verify the older transition, see the [corrected 0.9.0 installer and recovery instructions](RELEASE-090.md). An in-app upgrade from 0.8.3 keeps its previous launcher. The corrected 0.9.0 installer can replace it. For the new chat connection, [install or update 0.9.2](#install-or-update-092).

## Earlier 0.7.1 Combined package

The [Combined installation steps](#installing-the-combined-071-release) below apply only to that earlier version. For the current release, follow [Install or update 0.9.2](#install-or-update-092).

<details>
<summary>See the new layout on Windows and Linux</summary>

**Windows at 1024 × 768.** The top row keeps Refresh and Help together. Use the controls above them to minimize, maximize or close the window.

![Windows showing the Workspace with all three window controls and the Refresh button](screenshots/combined-071-windows.png)

**A smaller window.** Choose Menu or press Ctrl+K to find a page. Press Esc to get back to the question.

![The Windows workspace at 760 × 460 with the sidebar folded away](screenshots/combined-071-windows-small.png)

**Linux at 125% display scaling.** The same shortcuts work here.

![The Linux workspace on a 1366 × 768 screen at 125% scaling](screenshots/combined-071-linux.png)

</details>

## Pick a first task

* To try the app without sharing any data, open **Template audit** and [run the offline example](#run-the-included-example).
* To ask about a spreadsheet, open **Workspace**, choose **Add file**, then type “Count rows” and press Enter. See the [workspace guide](WORKSPACE.md) for comparisons and forecasts.
* To check your own template, follow [Start a real audit](#start-a-real-audit). Open **Audit history** to return to a previous run.

Press **Ctrl+K** and type a task such as “reports” or “text size”. Press **Enter** to open the first match. Press **Esc** to leave search. Choose **Help** for guidance on the current page.

Choose **Refresh** at the top of any page or press **Ctrl+R**. The app reloads saved information and checks progress. It keeps your page, unfinished question and open results. If an audit is running, the same audit continues. To recalculate a result after editing the original file, run the analysis again.

The window adjusts to the space on your display. On a small screen the sidebar may close to make room. Choose **Menu** or press **Ctrl+F6** to see the other pages. The default text size adapts to the window. Your own font size and text scale take priority.

Open **Learning** to review what the app may remember. Select the options you want and choose **Accept and save choices**. Existing opt-outs remain in place. Running after the window closes and starting at login require separate permissions. See the [learning guide](LEARNING.md) for export and deletion options.

[GitHub releases](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases) · [Release validation](RELEASE-VALIDATION.md)

## Install once

The Windows 0.9.2 setup includes the application runtimes and private audit engine. Model weights are a separate choice. Microsoft Excel is not required for the implemented calculations, but unsupported Excel/VBA features do not become supported merely because a workbook opens.

[Install or update 0.9.2](#install-or-update-092) for current downloads.

<details>
<summary>Earlier 0.7.1 Combined downloads and checks</summary>

### Installing the combined 0.7.1 release

Use one download for your computer. You can [check the download](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.1/COMBINED-071-SHA256SUMS.txt) and [see the test results](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.1/COMBINED-071-RECEIPT.json).

* On Windows, finish any audit and close Get It Taxed. Open [Windows setup](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.1/GetItTaxed-0.7.1-Combined-Setup.exe), leave automatic selection on and keep your usual installation folder.
* On a new Linux installation, use the [Debian package](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.1/GetItTaxed-0.7.1-Combined-Linux.deb) or extract the [Linux archive](https://github.com/Girish2052003/Get-It-Taxed-Girish-Nallan-Chakravathy/releases/download/v0.7.1/GetItTaxed-0.7.1-Combined-Linux.tar.gz) and run **Install Get It Taxed.sh**.
* On Linux, an existing private copy is kept. To open the combined build alongside it, install the new Debian package, close the app and run `/usr/bin/get-it-taxed --destination "$HOME/.local/opt/get-it-taxed-combined-071"` as your regular user. Choose a new folder for the combined build. The launcher registers the new copy. Keep the old folder until you have checked your saved work.

**Check that you have the new build**

1. Open **Workspace**. Look for **Refresh** beside **Help** at the top. Both builds show 0.7.1, so this button is the easiest way to tell them apart.
2. Type a question and leave it unsent. Press **Ctrl+R**. The button should briefly say **Refreshed** and your question should stay in place.
3. Click **Refresh**. It does the same thing as the shortcut.

**Find a page.** Press **Ctrl+K**. Type “reports” and press **Enter** to open **Audit history**. To return to your question, press **Ctrl+K**, type “workspace” and press **Enter**.

</details>

<details>
<summary>Installer details and compatibility options</summary>

### Windows installers for 0.8.3 only

Open `GetItTaxed-0.8.3-Setup.exe` or its identical download alias `GetItTaxed-Setup.exe`. Keep **Automatically select the native application (recommended)** for native x64 or ARM64 Windows. The installer creates your shortcut and includes the matching private Python, .NET desktop runtime, and native dependencies. The default installation folder is `%LOCALAPPDATA%\Programs\Get It Taxed`.

The other choices are explicit compatibility modes. On compatible Windows 11 ARM64 devices, **Windows x64 compatibility application** uses Windows emulation. The 0.8.3 native ARM64 installer required Windows 11 22H2 or newer and .NET Framework 4.8.1. On x64 Windows, **Windows x86 application** runs a 32-bit process under WOW64. The x86 acceptance case measures WOW64 on x64 Windows. Native 32-bit Windows remains unverified.

Dedicated installers are `GetItTaxed-0.8.3-Windows-x64-Setup.exe`, `GetItTaxed-0.8.3-Windows-arm64-Setup.exe`, and `GetItTaxed-0.8.3-Windows-x86-Setup.exe`. On x64 Windows, keep the native x64 application if you need to open retained DuckDB indexes from a prior audit. The x86 engine reads new SQLite indexes. An installer switching an existing default-data installation to x86 refuses the change if it finds legacy DuckDB indexes or cannot complete the check, preserving the existing application and private data.

Choose a dedicated program folder, separate from audit data. Reinstalling into a recorded Get It Taxed installation replaces its application binaries, including old native dependencies; settings, credentials, history and learning remain in their separate data directory. An architecture change uses the installer explicitly. Ordinary in-app updates and rollback keep the installed architecture.

### Linux installers

Use the system package installer to open `GetItTaxed-0.7.2-Linux-Universal.deb` or its identical alias `GetItTaxed-Linux.deb`. The package includes x64 and ARM64 builds and adds a desktop shortcut. Open that shortcut as your usual desktop user. The app chooses the matching build, checks it and copies it to `~/.local/opt/get-it-taxed`, where in-app updates can operate without changing system files. Installing the package may require administrator permission. The app runs under your own account.

The package declares the required GLIBC and desktop libraries. The 0.7.2 Linux payloads target x64 and ARM64, and native CI uses Ubuntu 24.04 on both. Other distributions require compatible system libraries and a desktop session. The `GetItTaxed-0.7.2-Linux-Universal.tar.gz` alternative includes an installer that selects the right build. How you run that installer depends on your Linux distribution. Neither path requires a separate Python or .NET development installation. An existing recognized per-user installation is retained when the system seed is launched again.

### Historical macOS installation for 0.3.0

Use the 0.3.0 release and open `GetItTaxed-0.3.0-macOS-Universal.pkg` on either Apple silicon or an Intel Mac. The guided package identifies the native processor, chooses the matching payload, requires macOS 14 or newer and installs for the current user at `~/Applications/Get It Taxed.app`. Unknown or contradictory identity is rejected instead of selecting a guessed payload. Per-architecture packages remain available for validation. The native installation checks verify actual installed processes and reports on both Mac architectures.

</details>

### Package trust and private data

The five historical 0.7.2 package identities were `win-x86`, `win-x64`, `win-arm64`, `linux-x64` and `linux-arm64`. The 0.9.0, 0.9.1 and 0.9.2 package identities are `win-x64` and `win-arm64`. Ordinary application updates retain installed OS and architecture.

Use the package from Girish's repository or the deployment package he supplies. Windows Authenticode and Apple Developer ID/notarization are separate publisher-certification requirements; neither is established by the internal update signature. No trusted certificate/notarization result is claimed without its actual release receipt. Do not disable operating-system security to treat an unverified package as certified.

Application files and private data have separate locations:

| System | Private settings, audit history, snapshots and memory |
|---|---|
| Windows | `%LOCALAPPDATA%\GetItTaxed` |
| Linux | `$XDG_DATA_HOME/GetItTaxed` when `XDG_DATA_HOME` is an absolute path; otherwise `~/.local/share/GetItTaxed` |
| macOS | `~/Library/Application Support/GetItTaxed` |

Keep selected source folders and report destinations separate from program files. Back up reports and the application data directory. OS-protected credentials require the corresponding user account and secure store; copying a data directory does not transfer access to another account's secrets.

## Run the included example

Open **Template audit** and choose the offline example for your system.

* On Windows, expand **Try an example** and choose **Run offline sample**.
* On Linux, expand **Try a sample audit** and choose **Run offline demonstration**.

The example uses made-up data and a prepared audit plan. It creates a template, source files and two branch reports on your computer. It works without an internet connection or API key.

The expected successful result has two branches, no unresolved cells and no repairs. The East branch includes two transactions totalling 300.30; West includes two totalling 550.55. The master workbook retains its formula for mean value.

This confirms that the installed desktop can communicate with its private engine and that the basic execution, reporting and history path works. It does not test a model's ability to interpret your own instructions.

## Check how learning works

Everyday learning follows your saved permissions while you use the ordinary
pages. For an explicit diagnostic, open **Learning**, choose your audit company or the general workspace, and use
**Refresh or check learning → Check learning**. It runs all 51 bundled methods and checks actual fitting,
evaluation, promotion, rejection, rollback and restart in a temporary synthetic
workspace. This check does not train your company from invented examples.

Ordinary audits supply learning feedback only after their evidence is checked.
Your **Useful / Not useful** choices teach preferences. The decision and model
lists show what actually ran, what was learned and which models passed separate
validation. A new installation can use current-evidence methods immediately;
company-specific classifiers need reliable examples first.

Read [Learning in Get It Taxed](LEARNING.md) for settings, privacy, optional local
libraries, model rollback and turning learning off. The audit's language model
still uses the provider or local runtime you choose below.

## Choose your audit mode

Open **Template audit** to choose from **Local rules**, **With AI help** and **AI-led**. Choose deterministic for supported local rules without agents or provider calls. Choose hybrid for local work first, with optional configured AI help for unresolved requirements. Choose full agentic when you want your existing model roles to lead investigation. Every mode receives shared AICL and ALIA capabilities and uses the same financial checks.

First-start learning recommendations need **Accept and save choices**. Your old saved opt-outs are preserved. Continuing after the window closes, login startup and reviewed downloads have separate permissions. You can use the app without visiting Learning.

If you are upgrading from 0.5.0, run the 0.6.0 installer once to establish the replacement publisher signing key. Keep your normal private data location. This is a deliberate installer transition; the old updater must reject new-key signatures. Custom update feeds and keys are retained. The [migration guide](PUBLISHER-TRUST-MIGRATION.md) explains the measured installer/update/rollback gate.

## Configure optional agent assistance

Full deterministic execution does not need the following model setup. Hybrid can start without it and reports requirements that still need assistance. Full agentic model-led interpretation requires saved planner, verifier and repair roles.

For a custom server, open **Connect AI → Other service → Advanced settings**. Choose the protocol supported by your provider, its API base endpoint and model identifier. Enter an API key only when that service needs one. The key field is masked. Saved keys use Windows DPAPI, macOS Keychain or the Linux desktop Secret Service, according to the operating system.

The **Connect AI** page reports whether secure storage is available and locked. On Linux, a persistent desktop keyring service must be running. A temporary session cannot store keys permanently. On Linux/macOS, **Check secure storage** reads status without requesting a password. **Unlock secure storage** asks the operating system to handle its own unlock prompt. Enter your OS password only in that system prompt. A locked/unavailable store leaves a visible issue and does not silently erase the saved key or write it as plaintext. Your unsaved profile/key draft stays in the form. Keyless local profiles can be used without creating a cloud credential.

Use the model catalogue and connection test where the endpoint supports them. Enable automatic catalogue refresh and choose its interval if desired. The capability panel reports supported, unsupported or unknown from actual endpoint metadata; a model name alone is not evidence. Custom metadata mappings and a declarative JSON/HTTP adapter are available for other compatible services. Then assign profiles to the planner, verifier and repair roles. You can use one profile for all three roles, or choose different models. Calculation and source-verification code still check the data independently.

Choose your model in **Connect AI**. Leave **How much should the model think?** on **Automatic** to use the service default. If levels appear, try **Low** for quick checks or **High** for harder questions. Higher levels can take longer and cost more. The list changes with the model. [How the app finds the choices](REASONING.md)

New installations choose the recommended concurrent worker count automatically when each new audit starts. Open **Settings** to see your hardware and the current recommendation. Leave automatic selection enabled, apply the recommendation once, or choose your own worker count. Existing saved manual settings are retained. The selected count is recorded with the audit and stays fixed when it resumes or changes models.

Full hardware guidance also reports observed CPU, RAM, free storage and available GPU/VRAM metadata, with the measurement source and unknown fields. Missing telemetry does not mean that no GPU exists. Local-model guidance ranks the installed models returned by the selected runtime using actual reported sizes, loaded-model state and conservative memory estimates. It does not choose a mandatory model, sum unrelated GPUs, prove GPU acceleration or establish audit reasoning quality. Open **AI on this PC**, expand **Which model fits this computer?**, choose **Measure and rank installed models** and explicitly select/apply a model if the recommendation fits your needs. Context length and model-specific memory demand can exceed the estimate. See [the measurement contract](specs/hardware-and-managed-runtimes.md).

After saving your profiles and role assignments, choose **Test configured models** on the audit screen. This sends a synthetic two-branch exercise through your actual planner, verifier and repair configuration. A separate known-answer check evaluates the resulting workbook. A successful connection alone is not enough: this exercise also checks whether the selected models produce an executable interpretation. Its audit-history entry is labelled **MODEL-SAMPLE**, and failures include the actual issue. The sample contains no customer source data. Hosted models may charge their normal API fees.

Choose the appropriate network mode:

| Mode | Intended configuration |
|---|---|
| Offline | A managed or existing model service on the same computer, using a loopback endpoint. No external endpoint is permitted. |
| Local network | A model service on a reachable private network address. |
| Online | An authorized remote provider or VPS over HTTPS. Remote AI processing must also be enabled before sending audit context. |

To run AI on this computer, open **AI on this PC**. You can install Ollama and download a model, or import files offline. For a service you already run, enter its address in **Connect AI**. A remote server needs a network connection.

The optional local-model manager can select the official runtime archive for the measured native OS/processor or import a compatible local archive. Supported archive containers include ZIP, TAR, TGZ/TAR.GZ and TAR.ZST; the decompressor is bundled. Download a model in online mode or import a local GGUF, choose its name yourself, start the runtime and create a profile for it. A custom runtime download requires its expected SHA-256. Imported files are hashed and confined before use; incompatible runtime binaries are rejected.

Provisioning shows progress, cancellation and durable completed/failed/interrupted status. The local-model panel also lets you save its startup timeout, from 1 to 300 seconds, with a 60-second default. This includes runtime integrity checks and initialization; first-time hardware discovery may take longer than a later start. During an audit, startup cannot exceed the audit's remaining time. This setting does not change a model's request timeout or reset an audit's budgets.

The application owns the loopback server and its isolated model storage, and blocks runtime mutation during active audits. Downloads obey the saved network policy, including every redirect. The managed server disables its cloud fallback. An independently managed local/office/VPS endpoint remains an equally valid profile choice. Runtime archives and model weights are separate from the application installer. Already checked deterministic work can continue without another model request; new ambiguous planning waits explicitly when no configured model is reachable.

## Audit Memory & Learning

Choose **Audit memory** from the menu. Select a saved entry to review it. To add an example, enter the company and open **Past reports and backups**. Your saved work stays on this computer when you change models or update the app.

- Import a historical template, its source folder and completed reports, and state the company they belong to. Import creates reviewable candidates; approval is explicit.
- Review learned entries, their provenance, trust and scope. Approve an applicable historical example, add a correction or invalidate an obsolete method. An approved historical report is a learning example; it is not automatically a same-period financial baseline.
- Add an approved company field, scope or alias mapping when needed. Every later use must bind to actual current fields and current requirements.
- Promote a reusable method to global scope only when it is appropriate. The promoted version removes company-specific labels and financial evidence.
- Enable or disable retrieval and automatic learning. Export or back up the knowledge base, import a backup for review, or delete entries and their unreferenced retained artifacts. Imported trust is not automatically inherited.

The versioned memory export contains records and hash-checked retained artifacts for import on another supported installation, including another operating system. Use this application-level transfer instead of copying credential blobs or model/runtime executables. Imported knowledge returns to review and approval; current machine paths, model profiles and credentials remain separate choices. Memory packages can contain confidential historical workbooks and need the same care as the originals.

The five layers are working context, historical episodes, reusable methods, corrections and semantic mappings. Successful runs contribute methods only after retained input commitments, verified receipts and saved reports are checked. Demonstrations and configured-model samples do not automatically become client knowledge.

The current template governs thresholds, periods and scope; current source evidence supplies amounts. A remembered method for a threshold of 25 must be rebound if the next template says 50. Historical answers do not become current calculations. Learning guidance is captured per audit for reproducibility; new approvals and corrections apply to later work. Global learning-off immediately stops optional new inference and collection. Active audits retain their financial interpretation, inputs, evidence and remaining budgets.

## Start a real audit

1. Open **Template audit**, choose your mode and select the current Excel template. Keep your Audit Settings worksheet, and change or extend the workbook as needed. Settings and requirements can also be expressed elsewhere in the workbook.
2. Select the **Source folder** with the files you want to check. All nested folders are checked. Keep the originals available. In **Local rules** or **With AI help**, choose **Row 1 has column names** only if the first row in every plain source sheet contains labels and no transactions. Leave it off when unsure. This choice applies to one run.
3. Choose an **Output folder** outside the source folder. This prevents generated reports from becoming evidence in a later recursive scan.
4. Choose **Start audit**. Watch the progress and run details. Independent branches and tasks can execute concurrently within your configured resource budget.
5. Open the resulting branch workbooks and Audit Summary. Use the accountability and evidence records to inspect a value, a dependency or an unresolved issue.

Every new run reads and fingerprints the actual workbook. It does not assume that the old company, annexures, columns, thresholds or sheet names still apply. Reusing an old audit's Resume action continues that audit's saved snapshot; start a new audit to use changed inputs.

## Understand the result

**VERIFIED** means the implemented checks passed for the interpreted task, scope and supported source/calculation features. Review the interpretation and report before professional use. A model's agreement is not a guarantee of correct interpretation of every possible instruction.

**PARTIAL** means some requirements or checks remain unresolved. The issue record explains the category, scope and supporting evidence. Unsupported processing, ambiguous instructions and missing information are separate conditions. An issue is not automatically a claim that you failed to provide a source.

Open **Audit Summary.html** and choose **Download the issue list**. In **Unresolved issues.csv**, filter by `report_file` to see which workbook needs attention. The `report_number` matches the number at the start of its filename. If two branches share a name, check the company and report number. A branch without a saved workbook keeps its number and has a blank filename. Rows marked `run` apply to the audit as a whole.

A task that succeeds initially receives no repairs. A failing task receives at most three repair attempts after its first execution and stops when one succeeds. The attempts remain recorded after restart. Dependent calculations cannot use unverified values; independent tasks continue when possible.

If a model is unavailable or the network policy blocks a pending request, the run waits explicitly. Select the paused run in **Audit history**, then open **Connect AI** and change the profiles or roles. Choose **Resume with these models** on Windows or **Apply models and resume retained audit** on Linux. The original limits still apply. Requests, time and repair attempts already used still count. If the switch was interrupted, reapply your model settings before resuming. Start a new audit to use changed files or different limits.

## Compare against an accepted financial baseline

Open **Audit history** to compare two workbooks. Select a generated report and an accepted workbook for exactly the same company, branch and period. Enter and confirm that scope. The independent reader compares every stored cell, values, formula text and caches, relevant formatting, workbook structure and preserved advanced package parts. Its complete receipt lists differences.

A different-period historical report cannot establish current-period correctness. A comparison cannot promote an unresolved audit to verified. A run that already passed its implemented checks still requires a genuine same-scope accepted baseline before this separate acceptance gate can pass.

## Maintain the application

The corrected app checks the publisher’s signed update list at startup and about every 15 minutes while open. To check now, use **Updates → Check online**. Checking looks up the available version. It sends no audit records, prompts or AI credentials. The check is separate from the **Offline** setting for AI.

1. If a newer signed release is available, active work can finish first. **Update required** shows the installed version and the version you need. If you have unsaved settings, choose **Save my changes first** and save your edits.
2. Choose **Download and install** once. This step is required to continue. The app shows the current step and progress as a percentage. If the total download size is unknown, it shows bytes received.
3. The app checks the publisher signature and files, backs up local data and prepares the new version. It restarts without a second confirmation. The new launcher keeps showing progress while the main window closes. It checks that the desktop and audit engine start together before reporting 100%. If startup fails, it restores the previous version.
4. Check the version in **Updates**. If an update failed or rolled back, review the error before retrying. Start a fresh browser session for regular ChatGPT after a restart.

**If the computer is offline**, you can work locally while no newer signed release is known. Once the app verifies that a newer release is required, it remembers that requirement across restarts. Going offline does not clear it. Restore the connection and choose **Try again** or **Reconnect**, whichever the screen shows. A matching partial download can resume. If a signature or file check fails, stop and check the official release.

**Other update options.** Under **Updates**, use **Advanced source for manual updates** to check a custom address or **Import package** to select a signed offline `.gitu` file for your processor. These options have separate checks. They cannot change the built-in publisher’s rules. **Undo last update** can restore the retained program. If the app returns to 0.8.3, follow the [installer recovery steps](#if-the-app-returns-to-083). Settings, credentials, history and learning stay in the separate private data folder.

Back up your reports and the application's data directory. On a replacement account, computer or operating system, enter API keys into the destination secure store again as needed. Changing the startup/recovery protocol or installed architecture requires a tested installer, rather than an ordinary `.gitu` update.

Use the opt-in diagnostics export when reporting a software problem. It excludes client source contents, template text, prompts and credentials. If Girish needs a client-specific example, agree separately on exactly what to share; a synthetic reproduction is usually preferable.

## Supported boundaries in this release

Structured sources include XLSX/XLSM/XLTX/XLTM, read-only Excel 97-2003 BIFF8 XLS constants, supported source-only XLSB ordinary grids, CSV/TSV, streamed JSON arrays (including named arrays), JSONL, ODS and SpreadsheetML XML. Binary XLS and XLSB formula caches remain unavailable and macros do not execute. TXT, DOCX and text-based PDFs have limited readers. Scanned documents, older BIFF versions, protected workbooks and proprietary formats need additional readers and are reported accordingly.

The safe expression engine implements exact arithmetic, comparisons, lazy conditionals, supported aggregate/range, lookup, criteria and date functions. Calendar calculations respect calendar months, leap years and explicit expiry-month interpretation. The expanded engine recognizes 102 function names in documented forms, named ranges/constants, structured table references and shared formulas. See `docs/specs/excel-compatibility-v3.md`. Unsupported formulas, external links, VBA, data-model calculations and ambiguous dependencies remain explicit issues; their old cached values are not accepted as a fresh audit calculation.

Simple dropdowns containing an inline list of allowed values are supported. Their constraints are read on every run and checked against final values. A pending or failed output selection is kept separate from independent tasks. An invalid preserved selection must be resolved before dependent audit results can be accepted. Formula-based or custom validation requires additional support; validation prompt text is extracted as a requirement source.

Supported comments, text boxes, validation prompts and header/footer text are extracted and retained. An instruction without a usable cell anchor or unsupported custom workbook data remains explicitly unresolved. Ordinary presentation styles are preserved, but visual formatting alone is not a complete executable specification. Grouped aggregates and multiple grouped measures can be published and used by later calculations.

No hardcoded count limits companies, branches or annexures. Available memory, storage, Excel dimensions, context windows, model budgets and time limits still apply. These limits and unsupported features are visible in run records.

The audit deadline covers filesystem validation, copying, indexing, model requests, calculation and reporting. Source and template files are retained privately as evidence; restart uses the committed snapshots and remaining budgets.
