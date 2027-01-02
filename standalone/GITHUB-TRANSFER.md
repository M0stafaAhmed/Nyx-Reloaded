# Restore NYX from GitHub

Run `.\Install-NYX.ps1 -FromGitHub -Port 8899` from an updated checkout. The installer downloads the full published v2 backup from Nyx-Reloaded-Data over HTTPS and fetches the pinned Git revision directly from AI-Thinking. Both must be public for this mode. A failed public request stops without invoking GitHub CLI or opening a sign-in prompt. Copy Prometheus.gguf manually.

**Anyone can download everything in a public release**, including any exported chats, settings, training metadata and datasets. Only restore a snapshot you trust. Use the [local installer](INSTALL.md) to skip the online restore. If the data repository is private, its owner can explicitly run `.\Install-NYX.ps1 -PrivateBackup` to use the authenticated transfer instead.

## Original workstation (private uploads only)

`Sync-NYX.ps1` refuses public destinations. Skip this section when installing an existing public release. Keep the original machine and [verified backups](RECOVERY.md) until the new PC passes acceptance.

1. Check for [NYX updates](INSTALL.md#nyx-studio-updates) in **Settings → About**. Apply any scheduled update and confirm the installed revision. Use the same revision on the target PC. Finish training and stop the server before scanning. No Git push is needed.
2. Run `.\Sync-NYX.ps1`. A timestamped text file under `D:\NYX\logs` lists the relative destinations, sizes and local sources. Check the list and review your data and training metadata for sensitive information and transfer rights before typing `SYNC`. The list itself stays local.
3. Sign into GitHub as M0stafaAhmed in the browser if prompted. The script creates `M0stafaAhmed/Nyx-Reloaded-Data` as a private repository with a README when missing. It refuses public destinations, forks or another owner. Keep the repository private and check its access list. Anyone granted read access can download these files. The assets are not client-side encrypted.
4. Wait for **NYX | Verified private release** with a tag. This means the uploaded asset sizes and server SHA-256 digests matched, the release was published and the latest tag was read back. Rerun the same command after a connection failure. Identical inputs reuse verified parts. Uploads use the release ID directly. A matching empty draft left by an older sync can be reused after checking its identity and contents. A changed snapshot otherwise creates a new release and transfers the full set again. Earlier releases remain intact.

For a report only run `./Sync-NYX.ps1 -Plan` from PowerShell. Use `-Root` for another data root, `-Checkpoint` with `B1K` or `V11` for the initial default (both checkpoints are always included) or `-ProfilePath` for one specific Studio profile. By default the script checks data/studio, the original user Studio directory, data/nyx and the earlier Nyx-Standalone test profile. Identical relative paths must have identical contents. Conflicting versions stop the scan. An explicit profile limits the upload to runs and uploads from that profile.

### Select your chat history

Run these commands in PowerShell from the NYX source folder. The first command only prepares a local report. Check the source path and counts before approving the upload.

```powershell
.\Sync-NYX.ps1 -ChatProfile 'D:\NYX\data\studio' -Plan
.\Sync-NYX.ps1 -ChatProfile 'D:\NYX\data\studio'
```

Without `-ChatProfile`, the first profile containing studio.db in the search order above supplies the history and settings. Profiles are never merged. Use `-ChatProfile` to choose the database independently of model and dataset discovery. Use `-SkipProfile` to omit the history and settings.

## Included and excluded

- Private sync v2 includes the Decision base files, both complete merged checkpoints (V11 and B1K), training datasets and Studio dataset uploads. B1K is the initial default unless settings override it. Both runs must be available. The scanner skips legacy decision/checkpoints, all other output directories and nested checkpoint folders. Their training history can still appear in the UI.
- No GGUF is included. Copy `D:\NYX\models\Prometheus.gguf` manually to the new PC's `models` directory under the selected data root. If prompted during setup, supply its path or press Enter to add it later. Keep both files until verified.
- The v2 installer requires a v2 release. Old v1 drafts, including partially uploaded parts, are left untouched and never reused. An interrupted v2 transfer can resume using the same inputs.
- A filtered export includes chat threads and messages, projects, prompt templates, supported chat and application preferences, and training history. Chat text, instructions, datasets and training metadata can contain sensitive material. Review them before upload.
- The raw databases, login state, saved credentials, browser-local preferences, external attachment files, trusted folder permissions, environments, logs and source directories are excluded. The original AI-Thinking repo supplies the pinned revision on restore.
- The sync command stages 512 MiB parts one at a time outside Git, then publishes the private release after verification. No local source file is moved or deleted. It never pushes model files to Nyx-Reloaded.

## New Windows PC

Run the current `.\Restore-NYX.ps1 -Mode GitHub` from the public NYX repository, outside the target folder. It checks out the tip of `main`, configures fast-forward updates and uses port 8899. The source goes under `D:\NYX\source\NYX-Windows` (or the user profile if D: is absent). Use `-Revision` or `-Tag` only for an intentional version override on a fresh install. Running without arguments opens the [installation menu](INSTALL.md#copy-from-an-older-installation).

The installer checks published releases in descending publication order. It skips drafts, prereleases, unrelated tags and incompatible or incomplete v2 manifests and reports rejected v2 candidates. Each part must have the expected size, upload state and digest. The full download and each reconstructed file are checked before copying. A failed transfer stops the restore. Retry with the same data folder to use the recorded revision and tag, even if a new release appeared meanwhile. A completed installation keeps its selected backup and local messages. To restore a different snapshot, use a fresh checkout and data directory.

For an existing standalone checkout, stop NYX and run `Connect-NYX.ps1` from `main` with `-Folder` set to the existing source directory. It checks the remote, branch, tracked edits and commit ancestry before switching. The earlier branch remains available. Run `.\Start-NYX.ps1` from the connected folder. For subsequent updates use [Settings → About → Check for updates](INSTALL.md#nyx-studio-updates).

On a fresh GitHub restore the launcher checks NVIDIA compute capability with nvidia-smi before fetching the backup. It selects cu128 for capability 10 or later and cu126 for older GPUs. Existing environments keep their build. Update the NVIDIA Windows driver first. A real CUDA kernel must run successfully before assisted startup. Complete local NYX account setup separately.

Use the updated standalone checkout or extract its ZIP in a fresh short directory. Run `.\Install-NYX.ps1 -FromGitHub`, choose the port (8899 by default) and a dedicated data directory. Keep enough disk space for two copies of the selected data plus the Windows build. An initial install needs network access. The installer provisions local tools, fetches the pinned AI-Thinking snapshot, verifies the download and restores files, builds the application, probes CUDA and starts the server. The installer imports the selected records into a fresh database after building. Repeating the same import keeps any newer messages. It refuses to overwrite an unrelated profile. Open the loopback URL, complete fresh account setup, check your chat history and preferences, select Prometheus from local models and enable thinking. Check the selected checkpoint and look for an assisted NYX turn. Use `.\Start-NYX.ps1` afterwards.

An interrupted restore can reuse verified downloads. The script refuses to replace a different existing file. Choose a fresh data directory to try another snapshot. An explicit previous release can be selected with `./Install-NYX.ps1 -FromGitHub -Tag nyx-v2-...`. The normal `.\Install-NYX.ps1` remains available for a local transfer or setup without an account. See [installation prerequisites](INSTALL.md).
