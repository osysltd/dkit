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

- Start with the relevant sections of the [root guide](README.md), including
  prerequisites, warnings and troubleshooting for the affected operation.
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

## Execution and communication

- Work through the agreed scope without routine confirmation prompts. Resolve
  ordinary implementation choices and continue independent work if blocked.
- Ask when a user decision, missing input or additional authority is necessary.
  Explain the consequence of each viable choice. Silence grants no permission.
- Use the user's language. Report material risks, blockers and concrete results.
- If delegation is authorized, split independent work, assign one editor per
  file and have the lead verify the integrated changes and checks.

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

- The [OS installer](install-droidian-x23.sh) owns Boot Manager integration
  and the setup it prepares for first boot.
- [Drivers](drivers/) own kernel modules and their builds. The [toolchain](drivers/toolchain/)
  owns kernel and compiler inputs. [Firmware](firmware/) owns peripheral packages.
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
- Group shared code under `tools/lib/` by responsibility. Use `bluetooth/`,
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
- Open it in a visible terminal tab and show that tab to the user:
  `wsl -d Debian -e bash <WSL path>/x23-term/x23.sh open`. This attaches to the
  existing shell and connection if there is one.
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
  after reporting completion. All chats share it, so run one command at a time
  and never interrupt a command that you did not start. Do not open a connection
  per command or leave a privileged shell running. Close it on the user's request.
- Before sending commands, confirm the session still belongs to the intended
  device and account and is ready for input. Serialize commands. If SSH or
  `sudo` prompts, tell the user which window to use and why. Let them type the
  password directly into the terminal's hidden input. Never request it in chat,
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
- Consider memory, battery, startup time and SD card writes. Measure nontrivial
  optimizations before and after under comparable conditions.

## Third-party sources and patches

- Each driver and firmware package owns a `source-manifest.json`. Pin the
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
- Record each confirmed defect in the task state as soon as it is found.
  Include the affected path, expected and actual behavior, evidence, impact
  and status. Track the fix and verification separately. Close the defect
  only after verification.
- List every unresolved defect in the handoff with the blocker, next action
  and condition for closing it. During implementation or repair, also keep
  confirmed defects that remain unfixed or still reproduce after a correction
  in `DEFECTS.md` at the repository root. Create it only when needed. Missing,
  blocked or unperformed checks and pending deployment are not defects by
  themselves; track them in the task state and handoff, not in `DEFECTS.md`.
  Once a correction passes its regression checks, remove that defect from the
  file even if device verification or deployment remains pending. Keep the
  task incomplete until all required verification and deployment succeed.
  For read-only work, record findings in the response. Redact sensitive
  details. Recording a defect never replaces fixing it.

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

- Review the final diff, affected consumers and failure paths. For documentation
  alone, verify claims, paths, links and formatting statically.
- For code changes, use [the test runner](tests/run.sh) from the repository root
  on Linux or WSL. Check its prerequisites. Start with the affected group, for
  example `bash tests/run.sh --group cards` or `bash tests/run.sh installer`,
  then run `bash tests/run.sh` before delivery.
- Investigate every failing test, including failures in other components.
  Keep implementation or repair open while any confirmed defect remains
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

- Update the root guide for installation, recovery or layout changes. Update the
  relevant component README for changes to usage, dependencies or build steps.
- Keep instructions consistent with the code and tests. Include prerequisites,
  risks and recovery steps where applicable. Distinguish tested configurations
  from proposed support. Keep working notes and run logs out of user guides.
