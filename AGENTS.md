# Repository instructions

These rules cover the whole repository. Droidian runs as a second system on the
SD card of a Volla Phone X23 (`vidofnir`). Preserve the installed Volla OS.

## Authority and scope

- For questions, analysis and review, inspect files and report findings only.
  For a specification, write only the requested document. Neither task authorizes
  builds, project execution, installations or device changes.
- For implementation or repair, complete the requested change, its tests and
  documentation. Run the relevant local checks within the granted permissions.
  Then synchronize and verify the affected components on the confirmed phone.
- Keep the user's exclusions and acceptance criteria. Implementation and repair
  include routine phone synchronization as defined below. Unrelated device
  access, publication and destructive work require separate authorization.

## Repository navigation

- Start with the [repository task index](README.md#documentation-entry-point).
  Follow the applicable guides for prerequisites, warnings and troubleshooting.
- For tools, read the [tools guide](tools/README.md) and the installer header.
  For a driver or peripheral, read its own README and build instructions.
- Trace the affected entry point, callers, shared code and tests before proposing
  a change. Extend the review when a dependency crosses component boundaries.

## Evidence and decisions

- Start with a concrete question and identify what would answer it. Check intended
  behavior in the guide, actual logic in source and coverage in tests.
- Cite `file:line` for findings. Separate source inspection, offline results and
  observations on hardware. State what remains unknown and how to verify it.
- Resolve conflicts from the task and evidence. Explain any change in advice.
- Reopen a settled question only when inputs change or new evidence warrants it.

## Audits and reviews

For general audits, reviews and refactoring proposals cover all topics below.
For narrower requests cover only relevant topics. Name what you inspected
even without findings. Flag unchecked areas. Advice grants no authority.

Order findings by user impact and cost of further work. Give each a stable ID
and include the following.

- **Evidence and impact.** Cite the requirement and inspected `file:line`
  locations. Trace the affected path through callers and dependencies.
  State the expected and actual behavior, cause and consequences.
- **Correction.** Specify the smallest complete fix, where and how to apply
  it, what to reuse or remove and which consumers and data it affects.
  If the cause is uncertain, give the decisive diagnostic first.
- **Check.** Give steps and observable success criteria. For defects name
  the regression test and assertion that fails before the fix and passes
  afterwards. For structural changes give the relevant static checks.
  Distinguish proposed checks from observed results.

### Audit coverage

- **Compatibility.** Trace obsolete aliases, adapters, fallback paths,
  formats, settings and tests to their purpose, consumers and stored data.
  Propose removal. Justify any required exceptions.
  Leave decisions about conversion, reset or recreation of data to the user.
- **Clarity.** Check weak types, repeated conversions, redundant layers,
  duplication, hidden control flow, unclear ownership and outdated guides.
  Preserve validation and serialization at external boundaries. Compare the
  files and approximate bytes a reader needs for one task before and after.
- **Workflows.** Trace promised actions from entry to visible result,
  including errors, correction, cancellation, retry and restart. Identify
  unreachable actions, missing connections, ignored results and the exact
  step where users cannot proceed or recover.
- **End-to-end tests.** Map each main scenario to actual assertions. Mark
  coverage as complete, partial or absent. List missing steps and propose
  the smallest set of tests covering them, including failure and recovery.
  Prefer extending maintained tests.
- **Placement.** Check ownership, layout, copies and separation of production
  and test files. For each move give the rule, destination and references
  to update.
- **Usage.** Trace callers, dynamic discovery, registrations, configuration,
  scripts, docs, external consumers and stored data. Check beyond search
  results and test references. Distinguish unused, partly used and overly
  complex features. Propose removal or simplification. List dependencies
  losing their last consumer and evidence needed to resolve doubts.

For compatibility and clarity, compare a local fix preserving ownership and
data with a fix across all affected consumers without a new subsystem. Use
the same example. For each option name files, consumers, removals, data and
external effects, risks, effort and checks. Recommend one. Explain if only
one is feasible.

## Goals and autonomous execution

- For each work request, set a clear goal without asking for confirmation.
  Define the expected result and how to verify it. Preserve the user's scope,
  exclusions and permissions. Answer ordinary questions directly.
- Use built-in goal tracking when available. Otherwise track the goal and
  progress as part of the task. Reuse an existing goal for the same work and
  leave unrelated goals intact. Treat follow-ups as guidance for the current
  task unless the user changes the objective.
- Track implementation, checks and deployment evidence per requirement.
  Keep local task records under `.work/<task>/` at the repository root.
  Use a distinct directory per task and reuse it across handoffs. Never
  commit these records or create a root `TASK_STATUS.md`.
  For large tasks that permit file edits beyond a requested deliverable,
  keep decisions, progress and next steps in `.work/<task>/TASK_STATUS.md`.
  After context loss or handoff, read the task records, check what changed
  and resume from the last verified result.
- Start immediately and carry the work through all required phases in order.
  Never ask whether to continue. After planning or reporting progress, take
  the next authorized step without waiting for a reply. Resolve routine
  choices from the request, guides and code.
  Investigate failures, correct their causes within scope and verify the fixes.
- Ask only for a necessary decision, input only the user can supply or missing
  authority. Explain what depends on the answer and the consequences of each
  choice. Reuse answers and approvals within their scope. Silence grants no
  permission. Continue independent work while waiting and resume dependent
  work as soon as the blocker clears.
- Continue until the result is verified, the user asks to pause or stop, or
  no authorized step can advance the task. For each blocker, report what
  remains, why it is blocked, what would unblock it and the next action.
- Use the user's language. Report material risks, blockers and concrete results.

### Parallel execution and work packages

- For multi-step work, start with a finite list of requirements, each with
  an ID, acceptance criteria and dependencies. Preserve existing IDs. Add
  requirements only for user changes or clarifications and confirmed defects.
  Group related requirements into ordered work packages.
- Use subagents autonomously without asking for separate approval whenever
  parallel work can shorten completion time and the environment permits it.
  All agents share the task's scope, permissions and exclusions. Maximize
  useful parallelism within the active package. Agent count and utilization
  are not goals. Handle small tasks directly when delegation adds overhead
  without saving time.
- The lead maintains a queue of ready tasks, tracks dependencies and worker
  availability, and prioritizes work that unblocks others or determines the
  overall completion time. As soon as a worker is free, assign the next
  independent ready task while others continue. Reassess the queue whenever
  a result arrives or a dependency changes.
- Assign one editor per file and avoid duplicate assignments. The lead also
  performs ready work, integrates results and independently verifies each
  change and its checks before acceptance. Keep working while useful tasks
  remain available.
- When keeping `.work/<task>/TASK_STATUS.md`, record requirement and package
  status, assignments, dependencies, ready tasks and verification results.
- Finish the active package before starting the next. Close it once its
  deliverables are integrated, required package checks pass (including
  applicable phone development tests) and confirmed in-scope defects are
  fixed and verified. Reopen affected packages if later evidence invalidates
  their results. Keep full final verification, one consolidated deployment
  and installed-version checks at task level wherever required.
- **Subagent naming.** Every subagent's name must follow the format
  `<task> <model> <effort>`. Separators may vary. Use the resolved model
  and reasoning effort. Never invent values or use placeholders such
  as `default`, `defaults` or `inherited`. Names neither select nor verify
  these settings.
- Give each shared resource one owner for the duration of an operation,
  including the SSH session, phone, peripherals and shared build directories.

## Scope and compatibility

- Develop the entire project without backward compatibility. When a contract
  changes, update all affected callers, commands, formats, installers, tests
  and documentation together. Remove obsolete paths, aliases and fallbacks
  for earlier versions as part of the change.
- Protect existing user data. Explain any impact on saved data and obtain
  explicit approval before overwriting, converting or deleting it.
- Before adding device or kernel support, trace consumers and compare effort,
  maintenance, data impact and tests. Get agreement on significant cost or
  scope increases.

## Architecture and ownership

- The [OS installer](install-droidian.sh) owns Boot Manager integration
  and the setup it prepares for first boot.
- [Drivers](drivers/) own kernel modules and their builds. The [toolchain](drivers/toolchain/)
  owns kernel and compiler inputs. [Firmware](firmware/) owns peripheral packages.
- System services and their libraries belong in `system/<component>/`, with their
  source manifest, patches, build scripts and packages. `system/nfc/` owns the
  phone's NFC stack. Shared input verification and package download code belongs
  in [build](build/README.md), not in a device toolchain.
- The [tools installer](tools/install.sh) handles deployment and removal.
  The [launcher](tools/dkit.sh) dispatches commands and applies privilege rules.
- Keep each application in [apps](tools/apps/) and shared logic in [lib](tools/lib/).
  Keep model-specific tool behavior in [device profiles](tools/devices/).
  Preserve the [generic profile](tools/devices/generic.sh) for unknown phones.
- Keep permanent regression coverage in [tests](tests/).

### Categories for new work

- Assign each new tool, library and test to its owning category from the start.
- Put each tool in `tools/apps/<category>/`. Use `wifi`, `network`, `bluetooth`,
  `cards` or `phone` according to its primary purpose in the tools guide.
  Keep the wrapper and its companion files together under one globally unique
  command name. Preserve relative paths on the phone. Use `tools/lib/apps.sh`
  for discovery and `APP_DIR` for files belonging to the current tool.
- Group shared code under `tools/lib/` by responsibility. Native PC/SC provider
  source, its built library and `<name>.source-manifest.json` build-input record
  belong together in `tools/lib/cards/`.
  Use `bluetooth/`,
  `cards/` and `reports/` for domain libraries and `installer/` for helpers
  excluded from deployment. Reserve the library root for shared runtime
  infrastructure. Keep model-specific code in `tools/devices/`.
- Mirror the application category in `tests/<category>/` for application and
  domain tests. Keep Reports tests in `tests/phone/`, shared runtime and tools
  installation tests in `tests/core/`, and repository, build and OS installer
  checks in `tests/repository/`. Keep the runner at `tests/run.sh`.
- Reuse an existing category whenever it fits. Create a new one only for a
  distinct responsibility with actual consumers. Update these rules, the
  guides, discovery, deployment and layout checks together as applicable.
  Enforce placement in the repository file checks. Reject catch-all
  directories, empty placeholders and loose application or test files.
  Keep one layout, without compatibility paths. Synchronize completed
  changes according to the development and deployment rules below.

## Device and installation safety

- Only Volla Boot Manager should run the OS installer on a phone. Use isolated
  test inputs for offline checks. Never run the installer by hand on real media.
- Preserve checks for internal storage, partition identity, image format and
  available space before writing. Stop on ambiguous targets or failed validation.
- Keep Droidian on the SD card. Protect Volla OS, shared calibration data and
  the option to boot the original system. Preserve kernel update safeguards.
- Chameleon slot 1 is reserved for `ISO14443A_READER`, not a saved card.
  Reuse it for reader and sniffer checks; do not ask for an empty card slot
  while this reserved reader slot is available. Do not store card dumps in
  slot 1. Restore its reader configuration and the original active slot after
  each check. Slots 2 and above hold the user's saved cards and must be preserved.
- The Chameleon reader workflow must save the available data read from a card
  both on the phone and in slots 2 and above. Use a free slot first; once those
  slots are full, replace the oldest in a ring. This includes partial readouts
  and card types without a dedicated emulator. Preserve and report what was
  actually read; do not claim that saved public data reproduce protected card
  functions. Slot 1 is always excluded from storage and rotation.
- Formatting, repartitioning, flashing, erasing an installation or writing to
  real partitions requires explicit authorization covering the target and effect.
  Verify the target, data at risk and recovery path before proceeding.

### Development, debugging and deployment

- Treat implementation, debugging, testing and deployment as separate
  phases. Deployment is the final step of a completed change.
- Never reinstall all tools, rebuild the installation or run the
  installer after each intermediate edit or debugging attempt.
- For changes that affect the phone, run focused local checks and test
  the affected behavior on the confirmed phone during development.
  Repeat the phone test after each relevant correction until it passes.
  Local checks alone cannot satisfy this requirement.
- Reuse a separate working copy on the phone across iterations. Transfer
  only files needed for the test that are missing or have changed,
  including dependencies. Never upload the entire tools directory or
  a full tools archive to refresh the working copy after an edit.
- Run the code directly from the working copy whenever possible.
  Preserve the active installation, installed file hashes, packages,
  services, shortcuts, settings and user data during experimentation.
- Diagnose failures, correct the implementation and repeat focused
  tests until the affected functionality works as intended.
- Do not use installation as a substitute for debugging or as a
  routine way to refresh development files.
- Once the implementation is complete, the required local checks pass
  and development tests on the phone succeed, perform one
  consolidated deployment of the completed changes.
- Verify the actual installed version and affected functionality after
  deployment. Development-copy verification alone is insufficient.
- If a defect is found after deployment, return to development and
  debugging. Deploy again only after the correction is verified.
- Early installation is permitted only when the behavior under test
  genuinely depends on installation, system integration or the installed
  environment. Explain the technical necessity and minimize its scope.
- Avoid redundant installations, downloads, rebuilds, service restarts,
  privilege escalation and writes to the SD card. Reuse verified
  unchanged components.

### Required phone synchronization

- After completing development and verification, synchronize all
  accumulated phone-affecting changes in one consolidated deployment
  with the confirmed Droidian installation. Use the persistent session
  below. Reuse verified files already on the phone and transfer only
  missing or changed files. The single deployment rule applies to the
  installed system. Keep testing the working copy throughout development.
  Repository-only instructions, tests and documentation need no device access.
- Update the affected installed components and their dependencies together.
  Check for obsolete installed files and verify the active paths, versions or
  file hashes on the phone. Check that the affected functionality works within
  the authorized scope. Preserve unrelated files, settings and user data.
- The device safety and security rules still apply. If the phone is unavailable,
  a check fails or an operation needs additional authority, report what was
  applied, what remains pending and the blocker. Keep the task incomplete
  until synchronization and verification succeed.

### Persistent interactive phone session

- For authorized phone work, manage the connection, commands and verification
  yourself. Use the confirmed phone and account. Ask only for missing details.
  Keep host identity checks enabled.
- Work in one visible shell that the user and the agent share. The local helper
  `../x23-term/x23.sh`, outside Git next to this checkout, keeps it in a GNU
  screen session on the phone over one SSH connection from WSL. The user types
  the SSH password once and sees every command. Do not set up SSH keys, drive a
  plain `ssh` tab or send the user to the phone to type commands.
- Start the helper in a visible terminal tab titled `X23 SSH` and bring it to
  the foreground as soon as phone work starts.
  From Windows PowerShell, open the tab with this command for the D: checkout:

  ```powershell
  wt.exe -w 0 new-tab --title "X23 SSH" --suppressApplicationTitle C:\Windows\System32\wsl.exe -d Debian -e bash /mnt/d/Projects/x23-term/x23.sh open
  ```

  If the checkout has moved, use the matching WSL path to the helper. Pass
  `-d Debian` to `wsl.exe`. When reopening manually, use a PowerShell tab and
  start the command with `wsl.exe`. An SSH profile starts `ssh` directly and
  fails with `unknown option -- d` if given the WSL arguments.
  It attaches to the existing shell and connection if there is one.
  If SSH or GNU screen exits, show its output and exit status in the same tab
  and keep the tab open for the user to close, even when the exit status is zero.
- Keep the connection usable when Droidian has zero free space on `/`.
  Store the helper’s phone-side scripts, logs, status and session files in a
  private directory under the authenticated account’s `/run/user/<uid>`
  tmpfs. Check that the runtime directory belongs to that account and is
  writable. A full root filesystem is a condition to diagnose from the shared
  shell. Open the tab and attempt the connection before checking disk space.
- Run commands from PowerShell, not Git Bash, which rewrites the paths:
  `wsl -d Debian -e bash <WSL path>/x23-term/x23.sh run '<command>' [seconds]`.
  It types one line into the shared shell, waits, prints the output and returns
  the command's exit code. The helper itself returns 3 without a connection or
  shell, 4 if the shell is busy or waits for a password and 5 if the command is
  still running. Then use `x23.sh read [lines]` to follow the screen. Put
  longer work in a script, copy it over the same connection with
  `scp -o ControlPath=/run/x23.sock` in WSL and run it in the shared shell.
- Use `scp` over that existing connection for all file transfers to and from
  the phone. Compare file hashes first and transfer only missing or changed
  files and required dependencies. Do not use `rsync`, install transfer tools
  on the phone or upload a full tools directory or archive to refresh a copy.
- Keep this shell open between commands, checks and follow-up tasks, including
  after reporting completion. The shell is shared, so run one command at a time
  and never interrupt a command that you did not start. Do not open a connection
  per command or leave a privileged shell running. Close it on the user's request.
- Before sending commands, confirm the session still belongs to the intended
  device and account and is ready for input. Serialize commands. If SSH or
  `sudo` prompts, tell the user which window to use and why. Let them type the
  password directly into the terminal's hidden input. Never ask them to send it,
  capture keystrokes, record the prompt, store secrets or weaken authentication.
- Wait for completion, check the exit status and verify the result on the phone.
  Continue automatically without asking the user to confirm password entry.
  Poll the terminal yourself at intervals to follow progress and to detect the
  prompt, the established connection and each command's result. Do not wait for
  the user to announce that a step is done or that the terminal is connected.
  Pause only for input that only the user can supply, such as a password or a
  host key the user must verify. An open connection grants no additional
  authority for device changes.
- If disconnected during authorized work, reopen the interactive connection,
  verify the target and check what completed before retrying. If the available
  tools cannot maintain an interactive window, explain the specific limitation
  and request only the minimum help needed.

## Development conventions

- Write code, comments, program messages and documentation in English. Use
  UTF-8 without a BOM and LF for project text. Follow [.gitattributes](.gitattributes).
- Keep the OS installer compatible with Android `/system/bin/sh`. Use Bash
  features only where Bash is guaranteed. Respect the target system's utilities.
- Make the smallest complete change. Reuse existing code with matching behavior.
  Add abstractions, general mechanisms or features only for a concrete need
  with an identified consumer.
  Avoid duplicate state, unnecessary dependencies and unrelated refactoring.
- Validate external inputs. Handle failure, interruption and cleanup. Restore
  temporary system changes without undoing settings that predated the operation.

### Source file size

- Limit each project-authored source file to 1,000 physical lines, including
  comments, blank lines and a final line without a newline. This covers scripts,
  tests, build logic, patches, headers and generators in every language.
- At 500 lines, review whether the file has separate responsibilities. This is
  guidance, not a test failure. Split only along meaningful boundaries. Preserve
  initialization order, cleanup, error handling and tests. Keep the OS installer
  self-contained for Boot Manager. Never compress formatting to meet the limit.
- Exclude data-only files, generated output and unchanged third-party sources.
  If stored in the checkout, reserve root `generated/` and `vendor/` for the
  latter two categories respectively. Keep authored adapters and patches outside.
- [The file checks](tests/repository/test_files.sh) measure sources directly. Extend discovery
  when introducing a new source format. Do not keep per-file counts or allowances.

## Cleanup and optimization

- Trace consumers before removal. Clean up obsolete code, dependencies, tests
  and documentation together. Check remaining references and installed paths.
- After each phase, check for lingering processes and unfinished operations.
  Remove only unneeded task-owned temporary files and obsolete outputs.
- Consider memory, battery, startup time and SD card writes. Measure nontrivial
  optimizations before and after under comparable conditions.

## Third-party sources and patches

- Each driver, firmware package and system component owns a `source-manifest.json`. Pin the
  official repository, full commit, tree, selected paths and submodule identities.
  Share kernel and compiler pins through the [toolchain manifest](drivers/toolchain/source-manifest.json).
  Bind downloads to an approved URL, byte length and SHA-256. Record any
  missing historical provenance explicitly. Never infer it from local builds.
- Prefer upstream APIs and supported build options. Keep project code and
  build adapters in their owning files. Declare overlays and path changes.
  Put necessary upstream changes in small reviewed unified diffs under the
  component's `patches/`, one responsibility per patch. Document its consumer.
  Do not hide source edits in substitutions, generated fragments, header
  aliases or runtime overrides. Keep one implementation of each change.
- Declare the patch order, exact size and SHA-256 of each patch and the
  SHA-256 of every affected file before and after each step. Only a new file
  may have a null preimage. Check paths, positions, context and bytes exactly.
  Reject offsets, fuzz, whitespace repair, three-way merges, linked targets,
  undeclared files and partial or previously applied changes.
- Keep original downloads, prepared inputs and outputs separate. Verify
  against immutable inputs before use. Reuse only verified complete caches.
  Stage replacements privately and preserve the last valid copy on failure.
  Offline operations must fail on missing inputs without contacting a server.
- Use the [shared verifier](build/README.md) before compilation and delivery.
  Keep external input and patch checksums in the owning source manifests.
  Use Git to review project scripts and build outputs without maintaining
  separate hashes for them. Never present an existing binary as rebuilt after
  a recipe change. Update provenance, licenses and documentation as applicable.
- Run `bash tests/run.sh integrity` and the full offline suite. Verify changed
  series against pinned Git objects and test rejection, cache reuse, recovery
  and affected consumers. Report gaps in source, build and device checks separately.

## Binary artifacts and reproducibility

- Preserve original OS images. Keep local `*.img` inputs out of Git as specified
  by [.gitignore](.gitignore). Work on separate outputs when preparing images.
- Rebuild maintained binaries from source. Never patch compiled files by hand.
  Record source, revision, toolchain and build steps for binary updates.
  Verify external inputs against trusted checksums when available.
- Build cross-compiled device firmware on a host machine with the pinned
  toolchain, never on the phone. The phone is a deployment target, not a build
  host: flash only the resulting binary to it. This covers the Chameleon-Mini
  firmware (host avr-gcc 5.4.0; the phone receives only the `.hex` and `.eep`).
- Use [kernel.sh](drivers/toolchain/kernel.sh) for the target kernel. Check module
  version and required symbols. Separate [build and comparison](drivers/build-all.sh)
  from replacement of tracked binaries. Use `--update` only for an agreed update.
- Check privileges, downloads, free space and ownership of build directories
  before starting. Keep shared build outputs exclusive to one build at a time.

## Security and privacy

- Use the least privilege required. Respect each tool's `ROOT` setting. Never
  change network exposure, authentication or security defaults without approval.
- Limit live checks to explicitly authorized equipment, networks and operations.
- Keep credentials, private keys, recordings and device identifiers out of Git
  and reports. Never publish `backup.tar.gz` of a phone, its older
  name `x23-backup.tar.gz`, or raw calibration data.
  Review and redact diagnostics before sharing them.

## Defect handling

- During implementation or repair, fix every confirmed project defect found
  during the task, including pre-existing defects and those in other components,
  tests or build tools. Their age or location never justifies deferral.
  Respect explicit exclusions, read-only tasks and device safety rules.
- During implementation or repair, record each confirmed defect immediately
  in `.work/<task>/DEFECTS.md`. Create the file only when needed.
  Include the affected path, expected and actual behavior, evidence, impact
  and status. Track the fix and verification separately. Close the defect
  only after verification.
- Reserve the repository root `DEFECTS.md` exclusively for confirmed defects
  the user explicitly agreed to leave unfixed. Create it only when needed.
  Move the entry there with its impact, the decision and any stated reason.
  Treat it as an explicit exclusion while the decision stands. If reopened,
  move it back to the active task's defect file. A blocker, delay or lack
  of a reply never implies agreement.
- List every unresolved in-scope defect in the handoff with the blocker,
  next action and condition for closing it. Track outstanding checks and
  pending deployment in task progress and the handoff. Neither alone is a
  defect. Keep the task incomplete until all required verification and
  deployment succeed. For read-only work, record findings only in the
  response. Redact sensitive details.

### Failure investigation

- On failure, stop speculative edits and retries. Preserve the relevant error,
  inputs and environment. Trace the failing path and establish the cause.
- If evidence is insufficient, choose the smallest safe diagnostic that resolves
  the open question. Group related fixes by cause. Review each correction
  and its consumers, then verify it narrowly before broader checks.
- Never weaken a valid assertion, skip a failing test or retry until it passes
  to obtain a clean result.

### Test coverage and reproduction

- Cover new and changed observable behavior with permanent tests. Include
  positive, negative and boundary cases wherever they exercise distinct
  outcomes or risks. Explain material omissions. Avoid duplicate tests.
- Require a regression test for any fix affecting behavior, data, security,
  privacy, concurrency, resource lifetime, recovery, cleanup, error handling
  or diagnostics, regardless of frequency or fix size. Exercise the affected
  path and assert the violated contract. Cite an existing maintained check
  if it already catches the defect. If no such consequence applies, explain
  why a new test is unnecessary.
- Run the focused test before the fix and again afterwards under the same
  conditions. Confirm the original failure is on the affected assertion.
  A recorded failure on the same uncorrected code counts as the first run.
- If reproducing the failure would undo existing work, be unsafe or cost
  disproportionately more than the fix, document why and cite the assertion
  and original path that would fail. Only the pre-fix run may be waived.
  For unavailable hardware, cover the logic with an isolated fixture and
  keep any required device verification open.

## Verification and completion

- Mark the goal achieved only when evidence confirms every acceptance criterion.
  Keep the task open while any required work, check, phone synchronization
  or installed-version verification remains outstanding.
- Before acceptance, verify integration in the owning project files. Review
  the final diff, consumers and failure paths. For documentation alone,
  verify claims, paths, links and formatting statically.
- Before builds or tests, check prerequisites, resources and time limits.
  Do not edit inputs during final verification. After any change, reassess
  prior results and rerun invalidated checks.
- For code changes, use [the test runner](tests/run.sh) from the repository root
  on Linux or WSL. Start with the affected group, for
  example `bash tests/run.sh --group cards` or `bash tests/run.sh installer`,
  then run `bash tests/run.sh` before delivery.
- Investigate every failing test, including failures in other components.
  Keep implementation or repair open while any confirmed in-scope defect remains
  unresolved, a failure is unexplained or a required check is failing or
  blocked. For an optional check, document evidence that it is inapplicable
  before excluding it from acceptance. The full offline suite is mandatory
  for code changes.
- Keep offline tests independent of real devices and personal data. Use isolated
  temporary directories because tests run concurrently. Report skipped checks.
- For hardware claims, record the device, OS build, kernel, relevant peripheral
  and observed result. Simulation alone cannot establish hardware compatibility.
- Summarize changed files, checks and results. Identify unmet criteria, blockers
  and the next decisive check. Keep incomplete verification visible.

## Workspace and Git

- Check Git status and relevant staged and unstaged diffs before editing. Reread
  changed files, preserve others' work and avoid unrelated formatting changes.
- Work in the current checkout and branch. Branch changes, additional worktrees,
  commits and pushes each require explicit authorization.
- Always use `git mv` to rename or move tracked files and directories.
- Edit the owning files. Keep temporary data separate, remove only task-owned
  scratch files and retain required evidence. Verify final status and file endings.

## Documentation

- Keep the root README as the documentation entry point and task index.
  State its role in the README itself and link each task directly to its
  owning guide. Keep installation, first boot and recovery instructions in
  the installation guide. Keep the approved ZIP links, sizes and SHA-256 rows
  in the root in the format read by `Prepare-Upload.ps1`. Change these
  records, their consumers and tests together if the contract changes.
- Link from the root README directly to the guides in `docs/` and to the
  relevant tool and component READMEs. The root README owns navigation.
  Keep `docs/` for cross-component guides and references, without a README.
  Put detailed OS installation and recovery in [install.md](docs/install.md),
  build entry points in [build.md](docs/build.md), offline checks in
  [testing.md](docs/testing.md), CLI syntax in [commands.md](docs/commands.md),
  cross-component radio checks in [bluetooth-doctor.md](docs/bluetooth-doctor.md)
  and [nfc-doctor.md](docs/nfc-doctor.md),
  and dated test evidence in the owning records listed in the
  [qualification index](docs/qualification.md). Keep built-in NFC,
  ChameleonMini and Proxmark3 results in their respective records. Put paired
  runs in the interoperability record with the reader, target and observation
  roles stated. Keep each result with one owner and link to it from other guides.
- Keep hardware-specific prerequisites, supported variants, use, build,
  outputs and recovery beside the owning component. Use the README in each
  driver, firmware or system component directory. Shared build verification
  belongs in [build/README.md](build/README.md), the Wi-Fi build toolchain in
  [drivers/toolchain/README.md](drivers/toolchain/README.md), and the build of
  all Wi-Fi modules in [drivers/README.md](drivers/README.md).
- Keep dkit installation, removal, recovery and the category tables in
  [tools/README.md](tools/README.md). Put detailed usage in the owning existing
  category's README under `tools/apps/`. Keep native shared library build
  recipes next to the library under `tools/lib/`. Link to an existing
  procedure where several tools use it.
- Put a complete procedure in one owning document. Use short summaries and
  links at entry points. Keep scope, prerequisites, risks, exceptions,
  failure, cancellation, retry, recovery and acceptance with the procedure
  when they apply. Preserve these conditions and required reading when
  splitting a guide. Use the root task map and follow applicable dependencies.
- Use a descriptive top-level heading and headings by topic. Use lowercase
  topic filenames with `.md`, and `README.md` for component entry points.
  Link to repository paths with exact relative casing and valid anchors.
  Required links must resolve in a clean checkout. Keep private notes, proposals
  and individual run logs outside guide navigation.
- Before removing a duplicate or an obsolete section, compare its scope and
  exceptions with the remaining owner. Check inbound links and anchors,
  script messages, test references and any machine-read Markdown. Update
  affected consumers in the same change. Keep documentation-only files out of
  the installed runtime tree.
- Keep instructions consistent with the code and tests. Include prerequisites,
  risks and recovery steps where applicable. Distinguish tested configurations
  from proposed support. Keep working notes and run logs out of user guides.

### Task specifications

Write a self-contained document with the objective, scope, exclusions,
verified facts, decisions, constraints and acceptance criteria. Cite applicable
contracts and inspected source. Preserve requirement IDs and link related
finding IDs. For each open or partial requirement give the remaining work.

- **Where.** Name the exact file and function, key, schema, entry or section.
  Anchor new files to existing integration points. For open decisions name
  the known boundary and question.
- **Change.** State the required behavior, concrete edits, code to extend or
  reuse unchanged, inputs, dependencies and affected consumers.
- **Verification.** Name test files and cases to extend or where to add new
  scenarios. Give commands or steps, relevant inputs, revision, configuration,
  platform and observable pass criteria. Separate static, build and behavioral
  checks. Explain where automation cannot apply and give a manual check.

Establish causes from source and existing diagnostics before prescribing
repairs. If uncertain, specify a focused check, inputs, expected observations
and the decision for each outcome. Add instrumentation to the plan only for
a named open question. Preserve acceptance criteria. Diagnostics alone do
not make a repair ready to implement. Require a representative baseline
before choosing optimizations and comparable before and after checks.

Before handoff, verify the plan against actual code, consumers, tests, failure
and cleanup paths. Resolve what inspection can settle. Ensure the executor
needs no prior chat, report, temporary files or earlier specification.

On updates reconcile every original criterion with current evidence and
approved changes. Retain only outstanding work, checks, restrictions and
decisions. Omit history, logs and reasons for unfinished work. Preserve the
original unless asked to update it. Deliver only the requested documents.
