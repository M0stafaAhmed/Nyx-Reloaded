# NYX on a second Windows PC

This is the browser candidate. Use Windows x64 with a compatible NVIDIA GPU and driver, Vulkan support, Windows PowerShell 5.1 and enough free space for the build, downloads and a second copy of the selected models. Internet is required for the first build. No preinstalled Git, Python, Node, uv or stock Studio is required. This installer does not install device drivers or change the system PATH.

For an automatic restore on a fresh PC, see the [private GitHub transfer guide](GITHUB-TRANSFER.md).

## Optional local install

1. Download the [standalone source ZIP](https://github.com/M0stafaAhmed/Nyx-Reloaded/archive/refs/heads/main.zip). Verify the source before running it. If Windows marks the downloaded archive as blocked, review its Properties before extracting. Use a new short folder such as `D:\NYX\source\NYX-Windows`. Keep this folder after installation.
2. Double-click **Install-NYX.cmd**. It prepares private tools, asks for a free local port (Enter uses 8899, 8888 is reserved) and offers `D:\NYX` for data, or the user profile's NYX folder when drive D is absent. Choose a dedicated folder outside the source. It creates directories and copies missing files. Conflicts stop the import.
3. Enter the path to your trusted private transfer folder if you made one below. Otherwise press Enter. You can supply the complete AI-Thinking Git directory, a GGUF file and a merged Clef Decision checkpoint individually. Use only trusted files. When prompted, explicitly accept setup mode if the library or checkpoint is unavailable. Setup mode opens the app with guided chat off. Rerun the installer later to add missing data.
4. Keep the console open. It runs the frontend build, Python package build, CUDA check and tests. On success it starts NYX. Open the loopback URL shown and use the local first-login instructions. Keep the setup code private. Select the imported GGUF from the local models list and turn on thinking for guided chat. A first-launch Decision default is supplied when a checkpoint was imported. Saved settings take precedence.
5. Stop with Ctrl+C. Next time, run **Start-NYX.cmd**. To change the saved port, rerun the installer with the server stopped. A one-time PowerShell override is `./Start-NYX.ps1 -Port 9001`. Do not use `-Restored` on a fresh PC.

## Optional private transfer on the original PC

Use a fresh extraction of the same ZIP or the synced branch. Close training before copying. Run from the source directory on the original PC with Git and Python 3.12 available via the existing bootstrap environment or uv.

~~~powershell
.\Export-NYX-Private.ps1 -Destination 'E:\NYX-Private'
~~~

Choose an unused folder on a trusted drive outside Git. The script lists merged candidates in `D:\NYX\data\studio\outputs` and lets you pick a number or enter an absolute checkpoint directory. Select the trained run you want, including tokenizer, model and joint head files. The base training model alone cannot substitute for that run. Supply `-Checkpoint`, `-Library`, `-Model` to override paths, or `-SkipGGUF` if supplying the GGUF later. The default GGUF is `D:\NYX\models\Prometheus.gguf`.

The pack contains a shallow Git snapshot of the required AI-Thinking revision and its tracked files, selected model assets and a marker. Keep the whole folder including hidden files private. Do not commit it or send it to a public repository. The exporter writes a new local folder only. It excludes the original Git remote, previous revisions, chats, logins, old environments and training datasets. Keep the [separate backup](RECOVERY.md) for history and recovery. Training from the original base requires the full base model folder and datasets separately.

## Storage and recovery

- Source-local `.nyx-tools` contains the portable tools and downloaded archives. SHA-256 pins are in [tools.json](windows/tools.json). The Node pin matches the project's prebuilt manifest. MinGit, uv and the optional Vulkan llama.cpp archive use their GitHub release asset digests. uv provisions its managed Python 3.12.16. Existing compatible Studio cache entries remain read-only.
- Source-local `.nyx` contains environments, build markers and `install.json`. Do not move a built environment to another PC. Re-extract into a new folder for a different source version. The installer refuses to convert an existing manual build.
- Under the chosen data root, NYX uses `models`, `library\AI\AI-Thinking`, and a persistent `data\nyx` profile with `outputs` for merged runs. The training, backup, runtime and log directories are reserved separately. The installer leaves `data\studio` and the original user profile alone. Existing `runtime\llama.cpp\llama-server.exe` is used when present. Otherwise a pinned Vulkan build is prepared privately.
- On interruption, rerun Install-NYX.cmd from the same folder. Select the same data root and pack. Completed tools and the finished wheel are reused. CUDA setup retries missing packages. A corrupted archive, unknown environment, invalid method snapshot, unavailable port or failed CUDA probe stops setup. Check the console before retrying. Do not erase the working installation.
- This is a source installer with network downloads. The Windows GPU and actual checkpoint still require acceptance on the target machine. Technical package names, compatibility identifiers, license notices and references to upstream providers remain intact.
