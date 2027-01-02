# NYX changelog

## 2027-01-02 — PowerShell test launcher

### Fixed

- Test-NYX.ps1 now locates its checkout after PowerShell binds the arguments. An empty installation path no longer stops Live before the model check. You can still select a separate installation with -InstalledCheckout.

## 2027-01-02 — Local regression checks and separate preview updates

### Added

- Run Test-NYX.ps1 in a development checkout for local regression checks. Live Windows and GPU checks require a configured installation.
- Use the development channel for preview installations. The updater follows the installed branch and checks the channel on pending updates, recovery and rollback.

### Before updating

- Keep a separate development checkout and data folder. Finish pending updates on their original branch.

## 2027-01-02 — Optional fast local transfers

### Added

- Enter `FAST` during setup or recovery to skip SHA-256 for local data transfers for one run. Missing files are copied and size mismatches or recorded failures are repaired. Other equal-size files are skipped, which can miss damage. Press Enter to keep full verification.

## 2027-01-02 — Resume interrupted Windows setup

### Fixed

- Rerunning the normal PowerShell installer now updates an unfinished Git checkout to the latest `main` before resuming, including after CUDA setup. This brings in the fix for the installation test that tried to acquire the running installer's lock.
- Setup remembers confirmed choices, verifies existing copies and reuses compatible build output. A completed installation still starts with its saved settings.
- Resuming a migration discovers additional GGUF files without changing the original selection. A problem with an optional new model no longer blocks the remaining setup.

## 2027-01-02 — Stream and verify local copies

### Changed

- Setup computes SHA-256 as it copies each new file and checks the staged destination before publishing it. Local migration and manual model imports use the same streaming copier.
- Between new large files, setup tries a volume flush and ReTrim on the destination SSD. The size threshold is configurable. Unavailable maintenance is reported and file verification continues.

## 2027-01-02 — Avoid unnecessary copy overhead

### Changed

- Small migrations and short resumes skip the disk query. NYX now considers the total size of a batch and reserves unbuffered transfers for files large enough to put pressure on available memory.
- Setup checks Robocopy options on empty test folders first. Older versions that cannot exclude extra file streams use the individual copier.

## 2027-01-02 — Automatic Windows copy settings

### Added

- Local migration selects a transfer method using file sizes, storage, available memory and CPU capacity. The console reports the chosen settings and elapsed time.
- Large files can use unbuffered Robocopy. Groups of small files on known solid-state storage can use several copy streams.

### Before updating

- Let any current copy finish. A running installer keeps its original copy method. Keep the old data until you have checked the new installation.

## 2027-01-02 — Guided Windows setup and saved GGUF engine

### Changed

- Choose a local copy, fresh install, published backup or manual import from one PowerShell installer. The copy wizard shows its checks before confirmation.
- New installs start GGUF models with CUDA by default. You can save Vulkan instead. Existing installations keep their configured server.
- Setup prints the models folder and accepts any GGUF filename. Choose files by number when several are available.

### Fixed

- A clean preview checkout can pick up new installer changes on main without downloading the repository again.
- The optional MaxVRAM setting now covers GGUF files in the local models folder regardless of name.

### Before updating

- Stop old servers and training before copying. Keep the old folder until you verify the new installation.

## 2027-01-02 — Recognize Windows managed Python versions

### Fixed

- Setup now recognizes both 3.13 and 3.13.18 in the CUDA environment configuration. This also covers managed Python 3.12 installations.

## 2027-01-02 — Match CUDA Python to the local Torch package

### Added

- The migration preview reads the Python tags on existing Torch packages. COPY can use a verified Python 3.13 build of Torch instead of downloading the same Torch release for Python 3.12.
- Setup keeps the old installation intact and checks every package against the selected Python and CUDA versions. An existing NYX runtime keeps its interpreter.

### Before updating

- Use Install-NYX.ps1 with -Plan to see the selected CUDA Python. COPY may need a separate managed Python interpreter and any missing packages.

## 2027-01-02 — Reuse installed PyTorch when cached copies are missing

### Fixed

- COPY can recover matching packages from the original Studio and Decision environments when the caches are missing or incomplete. Setup keeps both environments intact.
- The preview explains why a package was rejected and checks each unresolved package with uv offline. The verified count includes only packages that passed file checks.

## 2027-01-02 — Verify cached CUDA packages before copying

### Fixed

- Local migration keeps the tokenizer maps in Decision models and checkpoints. The GitHub upload filters are unchanged.
- The migration preview checks the installed packages and local caches, including the original Studio cache. It reports which PyTorch packages passed file checks and which still need resolution.

### Before updating

- If you already ran a preview, update the new checkout and run Install-NYX.ps1 with -Plan again. Use -SourceRoot to skip another disk search.

## 2027-01-02 — Set up NYX from a previous installation

### Added

- Choose a fresh start, a local copy, a GitHub restore or individual files from the Windows setup menu.
- Find renamed installations by their files, review each folder separately and preview what can be copied.
- Copy complete Decision runs, supported datasets, chat settings, history and Prometheus. Reuse compatible PyTorch packages from a trusted installation when available.

### Before updating

- Existing installations can update normally. For a new local copy, stop the old server and training, keep the original folder and choose a separate destination.

## 2027-01-01 — Select several checkpoints at once

### Added

- In Compare-NYX.ps1, enter several checkpoint numbers on one line. Try 14 5 6 7 or 14,5,6,7. You can also use slashes, dashes or a mix of separators. A dash selects the two numbers you type.
- The menu shows examples, tracks how many choices remain and lists the comparison order before asking for the evaluation file.

### Changed

- A mistake only clears the line you just entered. You can still select one checkpoint at a time or paste one full folder path per line.

## 2027-01-01 — Release notes in Studio

### Added

- Open Review changes in Settings → About to read what’s new before you install an update.
- You can also read the notes for a scheduled update or revisit your installed version offline.

### Fixed

- Review changes now stays inside NYX and shows release notes in plain language.

### Before updating

- Finish any running jobs and stop the server after scheduling the update. Start NYX as usual and keep PowerShell open while the interface rebuilds.

## 2027-01-01 — Simpler Windows startup

### Removed

- The one-time update helper is retired. Existing installations with the update channel can update directly from Settings → About.

### Changed

- The Windows guides now use PowerShell for startup. Your existing launchers still work.

## 2027-01-01 — Updates from NYX

### Added

- Check for NYX updates from Settings → About and choose when to install them. You can cancel a scheduled update before restarting.
- After an update, you can schedule a return to the previous version. This restores the application and interface only. Keep separate backups of your data.
