# NYX changelog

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
