# Restore NYX from a GitHub source ZIP

The public ZIP provides the NYX program. The original workstation sends a separate private data release to the owner's GitHub account. A new Windows PC can retrieve it through **Restore-NYX.cmd**. This is a one-way snapshot and fresh install. Keep the original machine and [verified backups](RECOVERY.md) until the new PC passes acceptance.

## Original workstation

1. Stop training and close NYX before scanning. Use the [standalone ZIP](https://github.com/M0stafaAhmed/Nyx-Reloaded/archive/refs/heads/consolidation/standalone.zip) extracted into a new short folder. No source checkout or Git push is needed.
2. Run **Sync-NYX.cmd**. A timestamped text file under `D:\NYX\logs` lists the relative destinations, sizes and local sources. Check the list and review your data and training metadata for sensitive information and transfer rights before typing `SYNC`. The list itself stays local.
3. Sign into GitHub as M0stafaAhmed in the browser if prompted. The script creates `M0stafaAhmed/Nyx-Reloaded-Data` as a private repository with a README when missing. It refuses public destinations, forks or another owner. Keep the repository private and check its access list. Anyone granted read access can download these files. The assets are not client-side encrypted.
4. Wait for **NYX | Verified private release** with a tag. This means the uploaded asset sizes and server SHA-256 digests matched, the release was published and the latest tag was read back. Rerun the same command after a connection failure. Identical inputs reuse verified parts. A changed snapshot makes a new release and transfers the full set again. Earlier releases remain intact.

For a report only run `./Sync-NYX.ps1 -Plan` from PowerShell. Use `-Root` for another data root, `-Checkpoint` for an exact merged folder name or `-ProfilePath` for one specific Studio profile. By default the script checks data/studio, the original user Studio directory, data/nyx and the earlier Nyx-Standalone test profile. Identical relative paths must have identical contents. Conflicting versions stop the scan. An explicit profile limits the upload to runs and uploads from that profile.

## Included and excluded

- Prometheus.gguf, Decision base model, legacy checkpoints, training datasets, Studio dataset uploads and all detected merged Decision runs, with B1K selected initially. The local plan shows the exact allowed file types and paths included. Incomplete runs without a joint head stay on the original PC. Files outside the allowed data paths and extensions stay local. No other GGUF is selected.
- Only these files are uploaded. Data files may themselves contain private text. Check them before uploading. No database, login, chat history, environment, other personal libraries, installer binaries or untracked source is included. The original AI-Thinking private repo supplies the pinned revision on restore.
- The sync command stages 512 MiB parts one at a time outside Git, then publishes the private release after verification. No local source file is moved or deleted. It never pushes model files to Nyx-Reloaded.

## New Windows PC

Extract the same ZIP in a fresh short directory. Run **Restore-NYX.cmd**, choose the port (8899 by default) and a dedicated data directory. Use the same GitHub account. Keep enough disk space for two copies of the selected data plus the Windows build. An initial install needs network access. The installer provisions local tools, fetches the pinned AI-Thinking snapshot, verifies the download and restores files, builds the application, probes CUDA and starts the server. Open the loopback URL, complete the fresh account setup, select Prometheus from local models and enable thinking. Check the selected checkpoint and look for an assisted NYX turn. Use **Start-NYX.cmd** afterwards.

An interrupted restore can reuse verified downloads. The script refuses to replace a different existing file. Choose a fresh data directory to try another snapshot. An explicit previous release can be selected with `./Install-NYX.ps1 -FromGitHub -Tag nyx-v1-...`. The normal **Install-NYX.cmd** remains available for a local transfer or setup without an account. See [installation prerequisites](INSTALL.md).
