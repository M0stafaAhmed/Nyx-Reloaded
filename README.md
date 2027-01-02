# Nyx-Reloaded

**Development channel.** This checkout follows `development` for previews. Use [stable](https://github.com/M0stafaAhmed/Nyx-Reloaded/tree/main) for the released installer. For development and local acceptance see [Test-NYX](nyx_qa/README.md).

## Install on Windows

Use a separate destination for development. Add `-DataRoot` with a new folder to the command if the default location is already in use. When running a downloaded copy outside Git, explicitly pass `-Channel development`. A new download without channel information defaults to stable. Existing checkouts keep their channel.

Use 64-bit Windows PowerShell on a Windows x64 PC with an NVIDIA GPU and a working driver. Close your old NYX server and training jobs before copying. Keep your old folder and backups. Git, Python, Node, uv and stock Studio are not prerequisites.

[Download the PowerShell installer](https://raw.githubusercontent.com/M0stafaAhmed/Nyx-Reloaded/development/Restore-NYX.ps1) or paste this block in PowerShell to get and run the same script from this repository.

```powershell
& {
    $setup = Join-Path $env:TEMP ("Restore-NYX-" + [guid]::NewGuid() + ".ps1")
    Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/M0stafaAhmed/Nyx-Reloaded/development/Restore-NYX.ps1' -OutFile $setup -ErrorAction Stop
    powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File $setup -Channel development
}
```

Setup prepares a private copy of the tools and downloads the source from the selected channel. It shows the destination, port and GGUF engine. You can accept the defaults by choosing a setup mode.

| Choose | What happens |
| --- | --- |
| **1 · Copy** | Find an older NYX installation on local drives. Review the data and compatible packages, then type `COPY` to continue in the same window. |
| **2 · Fresh** | Create an empty profile. Add models later. Guided chat needs a library and a Decision checkpoint. |
| **3 · GitHub** | Restore the published backup including its chats and settings. You will be asked to confirm. GGUF files are separate. |
| **4 · Advanced** | Choose a transfer folder or individual files. |

If there are several installations, profiles or models, choose from the lists. For several GGUF files you can enter numbers, `A` for all (including new files found on resume) or `S` to skip. Copying leaves the old files in place. A separate preview command is optional. Both COPY and DATA choose the [Windows file copy settings](standalone/INSTALL.md#verified-local-copies) automatically.

**Local copy verification** · Press Enter for the default SHA-256 checks. Type `FAST` to skip hashing local data for this run. It copies missing files and replaces selected files with a different size or a recorded verification failure. **Use FAST at your own risk.** A file of the same size can contain different or corrupted data. Keep a backup.

**Interrupted setup?** Close the old server and rerun the same PowerShell block above. The installer checks for the latest commit on its original channel, updates an unfinished checkout and resumes the confirmed selection. Keep the original folder available. You can choose `FAST` again when resuming a copy. If you chose a custom destination, use the same `-DataRoot` again.

**Where do my models go?** Put your `.gguf` files directly in the models folder printed by setup, usually `D:\NYX\models` or `$env:USERPROFILE\NYX\models`. Keep their filenames. Open the local address shown, usually `http://127.0.0.1:8899`, and select your model in NYX.

**GPU and port** · New installations select CUDA for the GGUF server. Press `V` before choosing a mode to save Vulkan instead, `C` for CUDA or `P` to change the port. Decision uses its own PyTorch CUDA environment. CUDA device checks and model placement are separate. A failed CUDA check stops the launch. NYX never silently switches to Vulkan.

**Next launch** · Use the `Start-NYX.ps1` command printed at the end of setup. The same installer detects a finished installation and starts it with its saved settings. For advanced options see [setup and recovery](standalone/INSTALL.md), [GPU choices](standalone/INSTALL.md#windows-cuda-upgrade) and [GitHub transfer](standalone/GITHUB-TRANSFER.md).

NYX is an independent custom build of Unsloth Studio. The browser About page links to the pinned upstream source, the NYX source and license information.

## Update NYX from Studio

The installed Windows Git edition checks the installed Git branch. Settings shows either `development` or `main`. Choose **Settings → About → Check for updates**. Open **Review changes** to read the [NYX changelog](CHANGELOG.md) inside Studio. Select **Install on next start** when you're ready. Your current chat and training sessions keep running.

Finish any active jobs, stop the server with Ctrl+C and run `.\Start-NYX.ps1` in PowerShell with your usual options. The launcher rebuilds the interface only when needed and checks the new server. Return to **Settings → About** to confirm the installed revision. See the [update guide](standalone/INSTALL.md#nyx-studio-updates) for older installations, cancellation and rollback.

## Compare local Decision checkpoints

Run `.\Compare-NYX.ps1` from the installed checkout. It finds the source beside the script and selects the ready CUDA Python environment using the same helper as Start-NYX. It does not install packages, start Studio, train models or change the active checkpoint.

1. Enter the number of checkpoints to compare. Press Enter for two.
2. Pick numbers in the order you want to compare them. For four checkpoints, `14 5 6 7`, `14,5,6,7`, `14-5-6-7`, `14/5/6/7` and `[14][5][6][7]` all select the same four entries. You can mix separators or enter a few numbers at a time. A dash separates two choices, so `5-7` selects only 5 and 7. If a line contains duplicate, invalid or excess numbers, re-enter that line. Earlier lines stay selected.
   The menu lists complete checkpoints from `data/nyx/outputs` under the data root in `.nyx/install.json`. You can also paste one full folder path per line, including paths with spaces or commas. Check the displayed order before supplying the dataset.
3. Enter one evaluation JSONL file. Use requests held out from every selected training run. The scores cover the route and supplied candidates only. A matching training-file hash triggers a warning, but a different hash does not rule out overlap.

The script loads one model at a time. It prints scores and paired exact-match counts for every pair, then saves a timestamped JSON report in `.nyx/reports`. Use `-ReportDir` to change that destination. Reports contain local paths and should stay out of Git.

For noninteractive comparisons, pass `-Checkpoints @($a, $b, $c) -Dataset $file` or use the original `-CheckpointA $a -CheckpointB $b -Dataset $file`. To check a dataset without loading checkpoints, run `.\Compare-NYX.ps1 -AuditOnly -Dataset $file`. Explicit `-NYXRoot` and `-Python` overrides are still available for custom layouts.

## Windows backup and standalone test

Follow the [offline recovery and acceptance guide](standalone/RECOVERY.md) for inspection, backup, verified restore, launch and rollback. Start-NYX.ps1 -Restored uses the staged profile at D:\NYX\data\studio, the existing llama.cpp executable and port 8899. Manual test builds without installer settings default to the disposable profile. The build does not migrate anything.

## What lives here

- `studio/` contains the application, including integrated chat interception, final GGUF prompt preparation and Decision training.
- `unsloth/` and `unsloth_cli/` contain the pinned Python sources. The local wheel retains the internal package name for compatibility. Do not install it into another Studio environment.
- `native_r4/` and `r2/` implement the NYX selector, catalog, method handoff, training data checks and turn handling. The historical r1–r4 development code and tests are preserved.
- `standalone/` builds and runs the isolated browser target. The original overlay scripts are historical tools. Do not run catalog-launch.ps1, stage.py, upstream setup scripts or a Studio updater to start this build.

No checkout of Open WebUI, a separate Studio repository or a global Studio installation is required. The supported target here is browser + Python, not the upstream desktop shell. The browser offers the NYX channel only. Upstream Studio updates remain disabled in the browser and bundled CLI. The retained upstream desktop and installer sources are not release targets.

## Manual developer build

Use a full, non-shallow clone in a **new** short directory. Install Git, Python 3.12, uv, Node 24 and npm 11.10+ first. Building downloads dependencies and requires several GB. Windows builds use PyTorch 2.11 with CUDA 12.6 for local Clef inference. The Linux smoke build uses CPU PyTorch. Supply llama-server separately for GGUF. Existing Windows builds upgrade the Decision environment on first assisted startup without rebuilding the UI or restoring the profile again.

~~~powershell
git clone --single-branch --branch development https://github.com/M0stafaAhmed/Nyx-Reloaded.git D:\NYX\source\Nyx-Standalone
Set-Location D:\NYX\source\Nyx-Standalone
py -3.12 standalone/build.py
if ($LASTEXITCODE -ne 0) { throw 'Build failed. Do not start.' }
.\Start-NYX.ps1 -Plain
~~~

On Linux run `python3.12 standalone/build.py`, then `.nyx/venv/bin/python -I standalone/launch.py --plain`. The build refuses to overwrite an existing candidate. If TypeScript runs out of memory, use a fresh clone with GOMAXPROCS=2 and GOMEMLIMIT=2600MiB. Check `http://127.0.0.1:8899/api/health` and open `http://127.0.0.1:8899/`. Stop with Ctrl+C.

The disposable launcher uses a dedicated virtual environment and home under `.nyx/`. It does not pull from Git, apply patches, import an old profile or stop another server. Port 8888 is reserved. Plain mode explicitly disables selection. Never point a test build at a live database.

## Assisted verification still required

The Windows launcher pins D:\NYX\runtime\llama.cpp\llama-server.exe for assisted tests. Verify actual GPU offload and select a compatible Decision checkpoint in the candidate. Supply a local AI-Thinking Git library containing commit 59754cc741c754d0399803a213f18ca08e26ac1f. The original method files, personal data, model weights, training datasets and histories are external. They must never be committed to this public repository.

~~~powershell
.\Start-NYX.ps1 -Library 'D:\NYX\library\AI\AI-Thinking'
~~~

Validate the chosen checkpoint, plain and assisted turns, prefill, tools, cancellation, retry, training and recovery on the workstation before any switch. The inherited chat logic can log an unassisted turn if the Decision API is unavailable. A successful HTTP response alone cannot certify method injection. The legacy replay workflow is retained separately. The new launcher targets the owner's description-mode chat path.

## Check the original before retiring anything

Run the following from the clean candidate checkout. This comparison is read-only and uses the preserved Git objects. It reports discrepancies without uploading files.

~~~powershell
py -3.12 standalone/compare_export.py 'D:\NYX\source\Nyx-R4-native-01' --worktree 'D:\NYX\source\Nyx-R4-work-01'
~~~

Review every difference. This compares tracked source inputs, not all local data or generated files. Keep the original checkout, extra files, environments, profiles, databases, models, libraries, backups and every other branch. Rollback during this phase means stopping this candidate and using the untouched original launch procedure.

See [source provenance and verification](standalone/PROVENANCE.md).
