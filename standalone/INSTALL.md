# NYX on a second Windows PC

This is the browser candidate. Use Windows x64 with a compatible NVIDIA GPU and current driver, Windows PowerShell 5.1 and enough free space for the build, downloads and a second copy of the selected models. Internet is required for the first build. No preinstalled Git, Python, Node, uv or stock Studio is required. This installer does not install device drivers or change the system PATH.

## Copy from an older installation

For a new Git installation, save the current [Restore-NYX.ps1](https://raw.githubusercontent.com/M0stafaAhmed/Nyx-Reloaded/development/Restore-NYX.ps1) outside the old and new folders. Stop the old server and training. Keep an independent backup and keep the old installation intact until you verify the new one. Open PowerShell in the folder containing the downloaded script.

```powershell
.\Restore-NYX.ps1 -Channel development
```

The default destination is `D:\NYX` or the NYX folder in your Windows profile if D is unavailable. No folder arguments are required. The menu shows the GGUF engine and port (CUDA and 8899 on a new installation). Press V for Vulkan, C for CUDA or P to change the port, then enter a mode number. Copy includes discovery, a package review and confirmation in the same session. For an alternate destination use `-DataRoot`.

If setup stops, rerun the [same PowerShell block](../README.md#install-on-windows) to get the current bootstrap. For an unfinished Git installation, it checks the origin, branch and working tree, fetches the original branch and fast-forwards to the fetched commit before resuming. An active setup, local edits, divergent history or a failed fetch stops the update. Check the error and retry with the same command. Keep the source, models, build folders and lock files in place.

`-Plan` and an explicit revision keep the existing checkout at its selected revision. A completed installation starts with its saved settings. Use Settings > About for subsequent updates.

| Mode | What it does |
| --- | --- |
| `Migrate` | Find a previous installation and copy supported data into a separate folder. |
| `Fresh` | Create an empty profile. Guided chat stays off until you configure it. |
| `GitHub` | Restore the published data release. This can include chats and settings. See the [GitHub transfer guide](GITHUB-TRANSFER.md). |
| `Manual` | Choose a local transfer pack or supply individual files. |

If you already have a new checkout, run `.\Install-NYX.ps1` there with the same mode and folder options. For an existing working installation, update in Studio instead. Never run an old launcher from a renamed folder assuming its saved paths have changed.

### Optional separate preview

```powershell
.\Restore-NYX.ps1 -Plan -SearchRoot 'D:\' -DataRoot 'D:\NYX'
```

Omit `-SearchRoot` to scan fixed local drives. Search starts with files such as any .gguf in a models folder, studio.db, model.safetensors, joint_head.safetensors and install.json. For each match it walks up the expected NYX subfolders. The outer folder can have any name. Separate installations are listed independently, with the most matching categories first. Missing items in this list are search hints. Setup verifies the selected files separately. Certain system and generated directories, linked folders, offline placeholders, inaccessible entries and the destination are skipped. Use `-SourceRoot` instead of `-SearchRoot` to select a known data root directly.

The preview can download the new source, portable Git, uv and Python. It stops before copying data, installing PyTorch, building the app or starting the server. A subsequent run can reuse the checkout it prepared. A standalone preview does not save a source choice. The normal wizard checks the selection before copying. With one clear live installation, nested backup payloads are left out. Select a particular backup with `-SourceRoot` if needed.

### How COPY chooses Python

The Windows setup and maintenance tools use a small Python 3.12 environment. The application has a separate CUDA environment. On a new migration, NYX checks for the required Torch release for the detected CUDA build. It reads the wheel tags and verifies the recorded files. If a compatible Python 3.12 Torch is available, NYX keeps the default. Otherwise a verified standard Windows x64 Python 3.13 Torch selects 3.13. A different Torch version, a CPU wheel, a free-threaded build or an incompatible architecture cannot trigger a switch. An existing destination CUDA environment always keeps its Python version.

Look for `Selected CUDA Python` in the preview. COPY can provision a private Python 3.13 under the new checkout with uv. The preview does not provision that runtime. All packages must match the selected interpreter, including torchvision and torchaudio. If the selected local Torch fails verification when staged, the build stops before attempting a replacement download. When neither Python has a verified local Torch, a new installation uses 3.12 and missing packages can download. Fresh, GitHub, Manual and DATA installs keep the default for a new environment.

For a known CUDA build, the preview reads and hashes the recorded files for torch, torchvision and torchaudio. It checks the selected NYX environment, NYX profile and home caches, the original Studio cache and the standard Windows uv cache. For missing packages it also looks in the selected folder's `decision\.venv` and the original `%USERPROFILE%\.unsloth\studio\unsloth_studio` environment. These extra sources are optional. Setup never launches the old interpreters. Reading large DLLs can take time.

Each verified package shows its source. Rejected candidates include a reason. For each remaining package the preview asks the normal uv resolver for an offline dry run using a temporary target. Offline resolution alone does not count as file verification. A miss means installation may need a download. The preview does not run a CUDA kernel. The build checks the files again before installing them.

Local model folders retain `special_tokens_map.json` and `added_tokens.json` when present. This applies to the Decision base, supported training checkpoints and complete merged runs. It does not change which files a GitHub sync can upload.

### Confirm the copy

The wizard already includes this step. For advanced use, the following command skips discovery when the old and new locations are known.

```powershell
.\Restore-NYX.ps1 -Mode Migrate -SourceRoot 'D:\NYX-legacy' -DataRoot 'D:\NYX'
```

If both `data/nyx` and `data/studio` are present, choose one. The installer never merges their databases. It reads the actual selected folder even if the old settings still point to the new destination. Review the file count, space, profile and initial Decision checkpoint. If the saved checkpoint is unavailable you can select an available merged run.

- Type `COPY` to copy the selected data and try compatible local packages from your trusted NYX and original Studio installations. Package records check file integrity but do not authenticate the old installation.
- Type `DATA` to skip installed environments and the selected folder's package caches. The regular uv and Studio caches can still be used. Press Enter to cancel.
- The copy includes the selected GGUF files when present, supported base model files, datasets and uploads, supported checkpoint files and all complete merged Decision runs in the selected profile. NYX imports the supported chat and settings fields into a fresh database. Sign in or set up the new local account separately.
- The old code, login databases, virtual environments, arbitrary executable files, other GGUFs and unsupported training state stay behind. Keep the original for those files. When a merged run needs AI-Thinking and its pinned revision is missing, NYX fetches that revision from the public library.
- NYX builds an independent environment. Matching archive checksums allow reuse of cached tools. In COPY mode it verifies compatible installed torch, torchvision and torchaudio files and checks local caches before downloading unresolved dependencies. A GPU kernel check must still pass. Allow extra space for the new environment, temporary package files and the interface build.

The local copy records its source, profile, checkpoint, selected GGUF names, `COPY` or `DATA` choice, port and engine. Older records can omit settings. If CUDA is already prepared, setup reuses the environment and reruns the GPU check and installation tests. An older copy interrupted before CUDA was ready may need confirmation of package reuse. NYX checks the recorded source on every retry. The default verification mode checks the contents of existing files and stops on conflicts. Keep both folders and use a clean destination if they disagree. After startup, verify the selected model, assisted chat, history, datasets and training runs before retiring the old folder. An application rollback does not undo a data migration.

### Adding a model during setup

You can put a new GGUF directly in the destination `models` folder. Files outside the selected copy are left alone. For a local migration, the installer also checks the old `models` folder again when you resume. An explicit `A` selection in the current installer includes new files automatically. Otherwise you can add any new files by number or press Enter to keep the original selection. Previously skipped names stay skipped. Older installers only recorded the names selected, so they can offer unselected files for review once.

NYX checks new arrivals separately. A bad header or copy failure on an additional file produces a message and setup continues. For name conflicts, the copy mode below controls replacement. Keep the old copy until you confirm the new model loads. A missing or changed file from the original confirmed selection still stops migration to protect its integrity.

### Verified local copies

At the local copy prompt, press Enter for SHA-256 verification or type `FAST` for this run. This choice is separate from `COPY` or `DATA`. You can change it when resuming an interrupted installation. It also applies to manual local file imports.

**Default (Enter)** · Each approved file is streamed to a temporary file in its destination directory. NYX hashes the same chunks it writes, flushes the file, then reads the staged copy independently for SHA-256 verification. Only a matching file is published. Existing outputs are checked before reuse. Conflicts, changed sources, and failed copies stop setup without replacing existing files. As before, preview can validate headers and compare existing files.

**FAST** · Use this option at your own risk. NYX skips SHA-256 for local model, checkpoint and dataset transfers, including the read-back of staged data. A missing file is copied. A selected destination with a different byte count or a matching recorded SHA-256 failure is replaced from the source. The old file stays in place until the replacement has been written, flushed and checked for the expected size. Other equal-size files are skipped. FAST cannot detect silent corruption or different content of the same size.

The installer records confirmed equal-size mismatches under `.nyx-tools/copy-failures.json`. A failure applies only to that source and destination while their file IDs, sizes and modification times still match. Older installers did not record these failures. Choose the default check if you suspect damage in a file with a matching size. Keep your source and backups. Checks for the saved selection, imported profiles, downloaded tools, executable packages, GitHub backups and CUDA remain enabled.

The preview counts new large files by byte size across the selected models, checkpoints, datasets and other approved files. Extensions and hardware names have no role in this count. Between successive large writes in the same transfer, including repairs, NYX asks Windows to flush the volume and send ReTrim requests to the SSD holding the previous file. Small files and reused files do not trigger either command. There is no scheduled sleep or final maintenance pass.

Storage maintenance affects the whole destination volume. It needs a recognized, healthy local SSD and sufficient permissions. Setup reports skips and failed commands and continues copying without asking for elevation. Windows can flush its file system cache and notify the drive about unused space. Neither command guarantees that the SSD's internal write cache has reset. The transfer time includes verification and storage operations.

Optional environment variables override the defaults in `standalone/transfer.json` for one installer process. Use positive whole numbers. No setup changes are needed for the defaults.

| Setting | Purpose | Default |
| --- | --- | --- |
| `NYX_SSD_MIN_MIB` | Minimum size for counting a new large file | 512 MiB |
| `NYX_COPY_BUFFER_MIB` | Maximum size of each read | 8 MiB |
| `NYX_SSD_TIMEOUT_SECONDS` | Time limit for the Windows storage helper per gap | 120 seconds |

The profile export, Git library, packages and build retain their own validation rules and timings.

## NYX Studio updates

The Windows installation created by `Restore-NYX.ps1` tracks the currently installed Git branch. Use `-Channel development` for a separate preview installation. The updater accepts only `main` and `development`. It will not silently switch channels or apply another branch’s pending update. Its bundled Git, Node and Python handle updates for the signed-in owner on the installation computer. The channel checks only `https://github.com/M0stafaAhmed/Nyx-Reloaded.git`. It never downloads a personal backup, retrains a model or replaces the GPU environment. The portable GGUF runtime and the AI-Thinking data have separate lifecycles.

### Enable an existing installation once

If **Settings → About** already shows **Check for updates**, skip to [normal use](#normal-use).

For an older installed Git checkout on a supported branch, finish any active jobs and stop the server. Open PowerShell in the existing `NYX-Windows` folder. Run `.\Connect-NYX.ps1` once to check the remote and fast-forward the checkout. If it succeeds, run `.\Start-NYX.ps1` with your usual options and keep the window open while the interface builds. The first activation has no automatic rollback. Subsequent updates through Studio support rollback.

For an extracted ZIP or a checkout on the old standalone branch, follow the [Git connection guide](GITHUB-TRANSFER.md#new-windows-pc) first. Isolated test profiles and the upstream desktop shell do not run this channel.

### Normal use

- The sidebar checks after sign-in and every four hours while visible. A check also runs when returning to the tab. Successful checks are cached for 15 minutes. **Settings → About → Check for updates** requests a fresh check.
- Open **Review changes** to read the [NYX changelog](../CHANGELOG.md) inside Studio. For an available update, NYX requests only the notes for the checked revision from raw.githubusercontent.com. You can read scheduled and installed notes offline. **Installed history** shows earlier entries while an update is available. Reading notes leaves your installation and schedule unchanged.
- **Install on next start** fetches the exact revision and displays a pending change. **Cancel scheduled change** clears it before the next launch. No update is installed just because a check found one.
- Finish any active jobs and stop the server normally. Closing the browser tab alone may leave the server running. Use your usual NYX launcher. Source-only updates reuse the interface. Interface changes use a separate build and the npm cache, and may need internet access for missing dependencies. Keep several GB free for the build.
- The launcher verifies the new process through the configured local health endpoint before recording success. A failed build leaves the previous code in place. A failed server start restores the previous code and interface when safe. An interrupted switch is checked on the next launch. If local files changed during recovery, keep them and inspect the launcher output before proceeding.
- **Roll back to … on next start** schedules the preceding application revision. This covers application code and interface only. Keep separate backups of models, databases, chats and settings. The latest outcome is recorded in `.nyx/updates/last.json`. The updater leaves the previous interface in its transaction directory.
- Local source edits, conflicting files, an unexpected origin, a different branch or diverged history stop the update. A change to the Python dependency manifest, backend requirements, portable tool pins or CUDA setup needs a compatible installer. No forced reset or upstream package upgrade runs.

## Optional local install

Select **4 · Advanced import** for the manual procedure below.

1. Download the [standalone source ZIP](https://github.com/M0stafaAhmed/Nyx-Reloaded/archive/refs/heads/main.zip). Verify the source before running it. If Windows marks the downloaded archive as blocked, review its Properties before extracting. Use a new short folder such as `D:\NYX\source\NYX-Windows`. Keep this folder after installation.
2. Run `.\Install-NYX.ps1` in PowerShell from the extracted folder. It prepares private tools, defaults to port 8899 (P changes it, 8888 is reserved) and uses `D:\NYX` for data, or the user profile's NYX folder when drive D is absent. Choose a dedicated folder outside the source. It creates directories and copies missing files. Conflicts stop the import.
3. Enter the path to your trusted private transfer folder if you made one below. Otherwise press Enter. You can supply the complete AI-Thinking Git directory, a GGUF file and a merged Clef Decision checkpoint individually. Use only trusted files. When prompted, explicitly accept setup mode if the library or checkpoint is unavailable. Setup mode opens the app with guided chat off. Run `.\Install-NYX.ps1 -Mode Manual` later to add missing data.
4. Keep the console open. It runs the frontend build, Python package build, CUDA check and tests. On success it starts NYX. Open the loopback URL shown and use the local first-login instructions. Keep the setup code private. Select the imported GGUF from the local models list and turn on thinking for guided chat. A first-launch Decision default is supplied when a checkpoint was imported. Saved settings take precedence.
5. Stop with Ctrl+C. Next time, run `.\Start-NYX.ps1`. To change the saved port, rerun the installer with the server stopped. A one-time PowerShell override is `.\Start-NYX.ps1 -Port 9001`. Do not use `-Restored` on a fresh PC.

## Optional private transfer on the original PC

Use a fresh extraction of the same ZIP or the synced branch. Close training before copying. Run from the source directory on the original PC with Git and Python 3.12 available via the existing bootstrap environment or uv.

~~~powershell
.\Export-NYX-Private.ps1 -Destination 'E:\NYX-Private'
~~~

Choose an unused folder on a trusted drive outside Git. The script lists merged candidates in `D:\NYX\data\studio\outputs` and lets you pick a number or enter an absolute checkpoint directory. Select the trained run you want, including tokenizer, model and joint head files. The base training model alone cannot substitute for that run. Supply `-Checkpoint`, `-Library`, `-Model` to override paths, or `-SkipGGUF` if supplying the GGUF later. The exporter prints the models folder. Pick a file or press Enter to leave GGUF files out.

The pack contains a shallow Git snapshot of the required AI-Thinking revision and its tracked files, selected model assets and a marker. Keep the whole folder including hidden files private. Do not commit it or send it to a public repository. The exporter writes a new local folder only. It excludes the original Git remote, previous revisions, chats, logins, old environments and training datasets. Keep the [separate backup](RECOVERY.md) for history and recovery. Training from the original base requires the full base model folder and datasets separately.

## Windows CUDA upgrade

Stop NYX and fast-forward the existing checkout on its installed branch. Select a runtime per session. A working installation needs no rebuild, profile restore or new model download.

| PowerShell command | GGUF runtime | Local GGUF memory policy |
| --- | --- | --- |
| `.\Start-NYX.ps1` | Saved engine or original server | Saved settings |
| `.\Start-NYX.ps1 -Backend CUDA` | CUDA | Saved settings |
| `.\Start-NYX.ps1 -Backend CUDA -MaxVRAM` | CUDA | Maximum GPU budget with host overflow |
| `.\Start-NYX.ps1 -Backend Vulkan` | Portable Vulkan | Saved settings |

`-MaxVRAM` can also be used on its own with the configured server. These options apply only to an installed session. Omit them on the next start to restore the original behavior. Setup saves the GGUF engine in `.nyx/install.json`. New installs use CUDA unless you choose Vulkan. Earlier configurations without a saved choice keep their existing engine. You can pass `-Backend Vulkan` or `-Backend CUDA` to the installer to set the choice explicitly. The launcher prepares only the selected engine, including any missing DLLs. CUDA failures stop the launch and explain how to retry.

With `-Backend CUDA`, the launcher checks the PyTorch environment and the GGUF server separately. On the cu128 profile it selects llama.cpp b13866 CUDA 13.5 for Blackwell. Use a current NVIDIA driver with CUDA 13 support. The cu126 profile uses the CUDA 12.4 build for older devices. The portable server reuses matching local runtime libraries before downloading a separate DLL archive. Both downloads together are about 627 MiB on a fresh cu128 installation.

When using both switches, look for `NYX | GGUF` and a CUDA device name at startup. Load your chosen GGUF and look for `NYX | GGUF GPU weights` to check actual placement. The displayed host figure estimates the portion of the model in system memory. Windows, Python, cache and active conversations also consume RAM. The server log lives under `data/nyx/logs/llama-server` in the data folder.

With `-MaxVRAM`, GGUF files directly inside your models folder use Auto with the maximum VRAM budget, a safety reserve and one slot when concurrency was left at its default. Explicit context length and explicit concurrency are preserved. Smaller contexts leave more space for model layers. Saved manual layer counts and device placement are bypassed for this model at runtime. Models outside that folder retain their placement settings. An explicit CUDA launch stops if the server cannot see a CUDA device. MaxVRAM stops the load when the model reports zero GPU weights.

## Storage and recovery

- Source-local `.nyx-tools` contains the portable tools and downloaded archives. SHA-256 pins are in [tools.json](windows/tools.json). The Node pin matches the project's prebuilt manifest. MinGit, uv and the Windows CUDA archives use their GitHub release asset digests. uv provisions its managed Python 3.12.16. Existing compatible Studio cache entries remain read-only.
- Source-local `.nyx` contains environments, build markers and `install.json`. Do not move a built environment to another PC. Re-extract into a new folder for a different source version. The installer refuses to convert an existing manual build.
- Under the chosen data root, NYX uses `models`, `library\AI\AI-Thinking`, and a persistent `data\nyx` profile with `outputs` for merged runs. The training, backup, runtime and log directories are reserved separately. The installer leaves `data\studio` and the original user profile alone. By default the installer keeps the original local server or provisions portable Vulkan. For `-Backend CUDA`, a configured local server is reused if it lists a CUDA device. Otherwise NYX prepares its own pinned CUDA build. The previous runtime and any Vulkan archives are left intact.
- For Git installations, rerun the same bootstrap command. Setup reuses tools and compatible build output. If the application or dependency inputs changed, it saves the prior wheel and readiness markers under `.nyx/previous-build-*` and rebuilds. A public restore continues its selected backup release. A fresh setup or confirmed manual import remembers the selected mode during the build. For a ZIP installation, rerun `Install-NYX.ps1` from the same folder. CUDA setup retries missing packages. A corrupted archive, unknown environment, invalid method snapshot, unavailable port or failed CUDA probe stops setup. Check the console before retrying. Do not erase the working installation.
- This is a source installer with network downloads. The Windows GPU and actual checkpoint still require acceptance on the target machine. Technical package names, compatibility identifiers, license notices and references to upstream providers remain intact.
