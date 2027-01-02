# Local NYX verification

Use a development checkout and a system temporary folder outside Git. Keep your stable installation, training outputs and chat profile in place. Run tests only on source you trust. The runner executes code from both revisions when given a baseline ref.

## First run

Open a terminal at the repository root. GitHub Desktop can open the repository folder. A local Git executable, Python 3.12 or newer, Node with TypeScript stripping, uv, FastAPI and its TestClient dependencies are required for the complete regression group. The installed NYX checkout can supply the Windows tools. GitHub Actions and the GitHub CLI are unnecessary.

```powershell
.\Test-NYX.ps1 -Mode Regression -Prepare
```

When the installation and source are separate, add `-InstalledCheckout` with the path to the installed source directory containing `.nyx/install.json`. The driver prefers its bootstrap Python and uses its ready CUDA interpreter for the FastAPI bridge if available. Override the driver with `-Python`. With multiple installed GGUF files, pass `-Model` with one filename for live runs. Use `-Checkpoint` for an alternate local export folder name or `-Server` to disambiguate installed CUDA server binaries. The driver never chooses the first of multiple models.

Regression uses existing matching Studio test packages or two small lockfile-pinned packages. The first run with `-Prepare` may download missing packages from npm and cache verified archives under the Git directory. Subsequent regression runs can omit the flag. The Windows bootstrap and production UI build require `-Prepare` and may download toolchains or dependencies. All tests execute locally.

## Modes

| Mode | Evidence |
| --- | --- |
| Quick | Decision, binding, catalog, transport, negative controls and standalone wiring |
| Regression | Quick coverage, real loopback fixtures, selected Studio tests, Python/TypeScript bridge and installer discovery under the setup lock |
| Windows | Installer discovery, entry point, engine selection, simulated SSD service, disposable copy and managed Python checks, local bootstrap and interrupted resume for each channel |
| Live | One source revision, isolated model load, paired Decision off/on, quality checks and timings |
| Performance | Matched live comparison to a local baseline with an explicit percentage tolerance |
| Full | Regression, production Studio build, Windows and matched live comparison |

Use `python -B nyx_qa/run.py regression --prepare` on Linux. The runner tests committed Git snapshots. Stage the intended inputs for `Quick -Staged`. Untracked or unstaged source changes block a run. It never stages files in your checkout. Entering an ignored output location or using the default under the Git directory avoids marking the source dirty. Each report gets a new directory. Copy a report outside Git for long-term retention.

Exit 0 means the requested scope passed. Exit 1 indicates a failure. Exit 2 indicates missing requirements or invalid arguments. Skips, missing test files and unmeasured live operation cannot certify a release. Only a complete successful Full report is marked READY. A check never pushes, merges or changes your active branch.

## Before publishing

Stop other model and training workloads first. Fetch the reference branch, then run this from a clean preview checkout. Supply the tolerance you approved after inspecting repeat measurements. A fetch downloads the reference without changing the current branch.

```powershell
git fetch origin refs/heads/main:refs/remotes/origin/main
if ($LASTEXITCODE) { throw 'Baseline fetch failed' }
$installed = Read-Host 'Installed NYX checkout containing .nyx'
$model = Read-Host 'GGUF filename in the installed models folder'
$limit = Read-Host 'Allowed warm median regression in percent'
if ([string]::IsNullOrWhiteSpace($limit)) { throw 'Choose a measured budget first' }
.\Test-NYX.ps1 -Mode Full -Prepare -InstalledCheckout $installed -Model $model -BaselineRef origin/main -Tolerance $limit
```

Use a known-good ancestor as the reference. The same driver runs that revision and the candidate in separate temporary profiles, loading one model at a time. Alternatively use Live and save its report, then supply `-Baseline` with that JSON file. A previous baseline must be successful and comparable. Review `report.json`, including the commit and tree, before publishing the exact tested revision. Keep the last accepted commit and report. Do not promote a different merge result without repeating the tests.

The default [workload](cases.json) uses synthetic, exact-answer controls for direct, specialist and multilingual turns. Review the case labels against the accepted checkpoint before freezing them. Supply `-Cases` for a custom JSON file in the same format. Use optional `required_methods` arrays of catalog IDs for independently labelled tasks. Change the workload only with a new baseline. Do not put private user prompts in cases. `-Context`, `-MaxTokens` and `-Repeats` override the workload. These test budgets do not change the installed model settings.

The worker runs the real selected source modules, Decision service, chat binding and local GGUF generation under a temporary Studio profile. It observes method selection, actual reads, the fitted request at transport, engine acceptance and completion separately. It rejects missing injection, incorrect answers, duplicate requests, failed completion and unexpected route changes. These observations do not prove that the model followed every instruction internally. The GPU test exercises the backend, not the browser or a real user's account. The UI tests are component and stream fixtures. Before broad release, also review real stop, regenerate, tool use, switching models, restart and saved chat behavior in a disposable installation.

Reports contain IDs, fingerprints, counters and timings, without raw prompts, answers, method texts or credentials. File fingerprints sample model bytes and metadata for comparability. They are not whole-file integrity proofs. First measurements are kept separate from warm measurements. The comparison uses per-case warm medians for end-to-end time, first visible stream event, Decision time, throughput, sampled process-tree RAM and device-wide VRAM. The first event may include reasoning. Selection includes file reads. Timing spans overlap. Context tokens, load time and short read/render timings are diagnostic. Other GPU processes can distort VRAM and speed. Prefer more repetitions for acceptance. The same permitted percentage applies to higher latency/memory and lower throughput. Synthetic controls do not establish general answer quality.

## Optional local Git hooks

Use these only in a development clone without existing hooks. Inspect `git config --show-origin --get core.hooksPath` and your Git hooks directory first. If you have hooks already, integrate these commands with them instead of replacing them. After preparing dependencies, opt in with `git config --local core.hooksPath nyx_qa/hooks`. Undo this local setting with `git config --local --unset core.hooksPath` only if you set it here. The hooks require PowerShell on PATH.

Pre-commit runs Quick on the index and refuses partial staging. Pre-push runs Regression on the matching checked-out tip. Neither substitutes for Full before promotion. A direct web/API write or a clone without the local setting can bypass hooks. No machine-wide hook is installed.

## Channels and recovery

The installed branch determines the update channel. Use a fresh destination with `Restore-NYX.ps1 -Channel development -DataRoot <new-folder>` for previews. A plain source clone can run tests but only a configured installation receives Studio updates. Check the branch displayed in Settings → About. Unknown branches, detached HEADs and mismatched pending jobs stop the updater. Resume or cancel a pending job on its original branch. Rollback restores the last eligible application revision and interface on that branch. Keep separate backups of data and models. A successful health probe only confirms server startup.

The development README uses the preview installer URL. Keep stable download links and installation examples on main when preparing a release.
