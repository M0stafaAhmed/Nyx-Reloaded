# NYX on a second Windows PC

This is the browser candidate. Use Windows x64 with a compatible NVIDIA GPU and current driver, Vulkan support for the default portable server, Windows PowerShell 5.1 and enough free space for the build, downloads and a second copy of the selected models. Internet is required for the first build. No preinstalled Git, Python, Node, uv or stock Studio is required. This installer does not install device drivers or change the system PATH.

For an automatic restore on a fresh PC, see the [GitHub transfer guide](GITHUB-TRANSFER.md).

## NYX Studio updates

The Windows installation created by `Restore-NYX.ps1` uses Git on `main`. Its bundled Git, Node and Python handle updates for the signed-in owner on the installation computer. The channel checks only `https://github.com/M0stafaAhmed/Nyx-Reloaded.git`. It never downloads a personal backup, retrains a model or replaces the GPU environment. The portable GGUF runtime and the AI-Thinking data have separate lifecycles.

### Enable an existing installation once

If **Settings → About** already shows **Check for updates**, skip to [normal use](#normal-use).

For an older installed Git checkout on `main`, finish any active jobs and stop the server. Open PowerShell in the existing `NYX-Windows` folder. Run `.\Connect-NYX.ps1` once to check the remote and fast-forward the checkout. If it succeeds, run `.\Start-NYX.ps1` with your usual options and keep the window open while the interface builds. The first activation has no automatic rollback. Subsequent updates through Studio support rollback.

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

1. Download the [standalone source ZIP](https://github.com/M0stafaAhmed/Nyx-Reloaded/archive/refs/heads/main.zip). Verify the source before running it. If Windows marks the downloaded archive as blocked, review its Properties before extracting. Use a new short folder such as `D:\NYX\source\NYX-Windows`. Keep this folder after installation.
2. Run `.\Install-NYX.ps1` in PowerShell from the extracted folder. It prepares private tools, asks for a free local port (Enter uses 8899, 8888 is reserved) and offers `D:\NYX` for data, or the user profile's NYX folder when drive D is absent. Choose a dedicated folder outside the source. It creates directories and copies missing files. Conflicts stop the import.
3. Enter the path to your trusted private transfer folder if you made one below. Otherwise press Enter. You can supply the complete AI-Thinking Git directory, a GGUF file and a merged Clef Decision checkpoint individually. Use only trusted files. When prompted, explicitly accept setup mode if the library or checkpoint is unavailable. Setup mode opens the app with guided chat off. Rerun the installer later to add missing data.
4. Keep the console open. It runs the frontend build, Python package build, CUDA check and tests. On success it starts NYX. Open the loopback URL shown and use the local first-login instructions. Keep the setup code private. Select the imported GGUF from the local models list and turn on thinking for guided chat. A first-launch Decision default is supplied when a checkpoint was imported. Saved settings take precedence.
5. Stop with Ctrl+C. Next time, run `.\Start-NYX.ps1`. To change the saved port, rerun the installer with the server stopped. A one-time PowerShell override is `.\Start-NYX.ps1 -Port 9001`. Do not use `-Restored` on a fresh PC.

## Optional private transfer on the original PC

Use a fresh extraction of the same ZIP or the synced branch. Close training before copying. Run from the source directory on the original PC with Git and Python 3.12 available via the existing bootstrap environment or uv.

~~~powershell
.\Export-NYX-Private.ps1 -Destination 'E:\NYX-Private'
~~~

Choose an unused folder on a trusted drive outside Git. The script lists merged candidates in `D:\NYX\data\studio\outputs` and lets you pick a number or enter an absolute checkpoint directory. Select the trained run you want, including tokenizer, model and joint head files. The base training model alone cannot substitute for that run. Supply `-Checkpoint`, `-Library`, `-Model` to override paths, or `-SkipGGUF` if supplying the GGUF later. The default GGUF is `D:\NYX\models\Prometheus.gguf`.

The pack contains a shallow Git snapshot of the required AI-Thinking revision and its tracked files, selected model assets and a marker. Keep the whole folder including hidden files private. Do not commit it or send it to a public repository. The exporter writes a new local folder only. It excludes the original Git remote, previous revisions, chats, logins, old environments and training datasets. Keep the [separate backup](RECOVERY.md) for history and recovery. Training from the original base requires the full base model folder and datasets separately.

## Windows CUDA upgrade

Stop NYX and fast-forward the existing checkout on main. Select a runtime per session. A working installation needs no rebuild, profile restore or new model download.

| PowerShell command | GGUF runtime | Prometheus memory policy |
| --- | --- | --- |
| `.\Start-NYX.ps1` | Original configured server | Saved settings |
| `.\Start-NYX.ps1 -Backend CUDA` | CUDA | Saved settings |
| `.\Start-NYX.ps1 -Backend CUDA -MaxVRAM` | CUDA | Maximum GPU budget with host overflow |
| `.\Start-NYX.ps1 -Backend Vulkan` | Portable Vulkan | Saved settings |

`-MaxVRAM` can also be used on its own with the configured server. These options apply only to an installed session. Omit them on the next start to restore the original behavior. The CUDA server and its dependencies are downloaded only when requested.

With `-Backend CUDA`, the launcher checks the PyTorch environment and the GGUF server separately. On the cu128 profile it selects llama.cpp b13866 CUDA 13.5 for Blackwell. Use a current NVIDIA driver with CUDA 13 support. The cu126 profile uses the CUDA 12.4 build for older devices. The portable server reuses matching local runtime libraries before downloading a separate DLL archive. Both downloads together are about 627 MiB on a fresh cu128 installation.

When using both switches, look for `NYX | GGUF` and a CUDA device name at startup. Load `Prometheus.gguf` and look for `NYX | Prometheus GPU weights` to check actual placement. The displayed host figure estimates the portion of the model in system memory. Windows, Python, cache and active conversations also consume RAM. The server log lives under `data/nyx/logs/llama-server` in the data folder.

With `-MaxVRAM`, Prometheus loads use Auto with the maximum VRAM budget, a safety reserve and one slot when concurrency was left at its default. Explicit context length and explicit concurrency are preserved. Smaller contexts leave more space for model layers. Saved manual layer counts and device placement are bypassed for this model at runtime. Other models retain their placement settings. An explicit CUDA launch stops if the server cannot see a CUDA device. MaxVRAM stops the load when the model reports zero GPU weights.

## Storage and recovery

- Source-local `.nyx-tools` contains the portable tools and downloaded archives. SHA-256 pins are in [tools.json](windows/tools.json). The Node pin matches the project's prebuilt manifest. MinGit, uv and the Windows CUDA archives use their GitHub release asset digests. uv provisions its managed Python 3.12.16. Existing compatible Studio cache entries remain read-only.
- Source-local `.nyx` contains environments, build markers and `install.json`. Do not move a built environment to another PC. Re-extract into a new folder for a different source version. The installer refuses to convert an existing manual build.
- Under the chosen data root, NYX uses `models`, `library\AI\AI-Thinking`, and a persistent `data\nyx` profile with `outputs` for merged runs. The training, backup, runtime and log directories are reserved separately. The installer leaves `data\studio` and the original user profile alone. By default the installer keeps the original local server or provisions portable Vulkan. For `-Backend CUDA`, a configured local server is reused if it lists a CUDA device. Otherwise NYX prepares its own pinned CUDA build. The previous runtime and any Vulkan archives are left intact.
- On interruption, rerun Install-NYX.cmd from the same folder. Select the same data root and pack. Completed tools and the finished wheel are reused. CUDA setup retries missing packages. A corrupted archive, unknown environment, invalid method snapshot, unavailable port or failed CUDA probe stops setup. Check the console before retrying. Do not erase the working installation.
- This is a source installer with network downloads. The Windows GPU and actual checkpoint still require acceptance on the target machine. Technical package names, compatibility identifiers, license notices and references to upstream providers remain intact.
