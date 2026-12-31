# Standalone Windows rehearsal

Keep the original export, all worktrees, the previous environment, the user profile and the model library intact. Use a fresh full clone on the standalone branch under D:\NYX\source\Nyx-Standalone. Keep the backup and all local reports private. Never attach databases, authentication data or method repositories to an issue.

## 1. Inspect

Use Git, uv, Node 24 and npm 11.10+ in a normal PowerShell window. Start in the candidate repository. Install managed Python 3.12 if missing.

~~~powershell
uv python install 3.12 --no-bin
if ($LASTEXITCODE -ne 0) { throw 'Python setup failed' }
.\Inspect-NYX.ps1
~~~

Inspection checks the original Studio profile under the current Windows user, the existing GGUF and runtime paths, the pinned method commit, Git worktrees and tracked sources. It prints a limited status preview per checkout. The three previously observed cache folders are reported separately and remain unaudited. Stop and review any other differences. Preserve every local extra. Counted sets of merged Decision files are a preflight indicator only. Keep the partial run too.

## 2. Build and prepare a verified copy

~~~powershell
$Python = & uv python find --managed-python 3.12
if ($LASTEXITCODE -ne 0 -or !$Python) { throw 'Python 3.12 missing' }
& $Python -B .\standalone\build.py
if ($LASTEXITCODE -ne 0) { throw 'Build failed' }
~~~

The build needs several additional GB and refuses to replace an existing .nyx. On Windows the bootstrap interpreter runs recovery and provisions the separate CUDA environment for PyTorch Clef checkpoints. Prometheus uses the existing llama.cpp runtime. Do not rebuild a working candidate in place.

Close **both** Studios, training, and anything writing to the source folders. Keep them stopped until copying finishes. Listener checks are extra protection. Offline copying requires a quiet source.

~~~powershell
.\Backup-NYX.ps1 -Action Prepare -StudioStopped
~~~

Prepare makes a timestamped snapshot in D:\NYX\backups, verifies it and restores only the Studio profile into a new D:\NYX\data\studio. It refuses an existing destination. Record the printed snapshot ID and compare the counts. If restore fails after backup succeeds, use Verify and Restore with that ID. Never rename or remove the original to make space.

| Snapshot scope | Behavior |
| --- | --- |
| Studio profile | Chat, auth and RAG databases, SQLite WAL and journals, outputs, uploads, attachments, history, settings, other accounts and remaining profile files |
| External folders | decision/models, decision/datasets, decision/checkpoints, library/AI including hidden files, config and runtime/llama.cpp copied to the snapshot. They stay in place for normal use |
| Optional | Add -IncludeModels to copy models and embed as well. This adds the large GGUF files and any loose files there |
| Exclusions | Studio virtual environments, top-level cache, compiled_cache, mxc-runtime, run, __pycache__, the restore marker and rebuildable SQLite WAL indexes. Other source trees, arbitrary project folders and data outside the selected roots are outside this snapshot |

Files and directories are preserved by relative path. This is a content backup. It preserves file modification times where supported. ACLs, alternate streams and link topology are outside its scope. Redirected entries in the selected folders stop the copy. Verification reads back SHA-256 hashes and runs SQLite integrity and count checks on scratch copies. Staged Windows data uses a private user ACL. The snapshot contains sensitive local data and is unencrypted. A second independent protected disk copy is needed for disk failure protection.

## 3. Test before switching

On Windows, stop the previous server and use the following command from the updated checkout. Earlier standalone builds keep their original Python environment. The first assisted launch creates .nyx/venv-cu126 from the existing application wheel and checks local packages before downloading anything. No frontend rebuild or second restore is needed. Each assisted launch runs a small CUDA calculation before starting Studio. If it fails, startup stops. Keep the original environment and backup. Use the PyTorch Decision API runtime for a local Clef checkpoint. The CUDA check does not verify a particular checkpoint or GGUF offload.

### Local package reuse

Setup leaves the original Studio environment and its uv cache in place. It skips matching packages already installed in the candidate. It reads the old user's `%USERPROFILE%\.unsloth\studio\cache\uv\archive-v0` directly, so an older uv index version does not force a download. Only use this with your own trusted cache. RECORD hashes detect broken files but do not authenticate the publisher.

The script checks names, versions, Python 3.12 Windows x64 wheel tags and recorded file hashes. It streams verified package contents into temporary wheels under `.nyx`, installs independent copies offline and removes the temporary wheels on normal exit. Allow several GiB of temporary disk space. The eligible dependency versions come from the Windows compatibility test in `windows-cu126-observed.txt` and the CUDA pins. The application always comes from the standalone wheel.

Each of torch, torchvision and torchaudio can be reused independently. Only missing or unusable CUDA packages proceed to the next step. For those and remaining dependencies, uv tries its default cache offline before online resolution. Setup ignores inherited UV_CACHE_DIR and uses copy mode. Check for `NYX | Studio cache hit` or `NYX | Already installed`. A cold-cache torch download can be about 2.4 GiB. If the verified runtime already exists, startup goes straight to the CUDA check.

~~~powershell
.\Start-NYX.ps1 -Restored -Port 8899
~~~

Check that the console reports D:\NYX\data\studio and D:\NYX\runtime\llama.cpp\llama-server.exe. Use a separate browser profile at http://127.0.0.1:8899/ and check /api/health. Verify the expected account, existing threads, one old attachment, uploaded datasets and a locally trained Decision checkpoint. Select a compatible run. Confirm Prometheus loads with actual Vulkan GPU offload and verify method selection and injection on a fresh prompt. A health response alone cannot prove those behaviors.

Existing absolute references in settings, attachments or training records are not rewritten. Verify their targets before opening external files, resuming training or changing settings. Do not run any destructive tools, cleanup or training against the old paths. Verify follow-ups, tools, cancel, retry, switching, performance and rollback before any promotion. Plain mode uses only the disposable profile. A launch without -Restored also uses that disposable profile.

## 4. Backup and rollback

After closing Studio, choose the corresponding command. Replace SNAPSHOT_ID with the exact ID printed earlier.

~~~powershell
.\Backup-NYX.ps1 -Action Backup -Candidate -StudioStopped
.\Backup-NYX.ps1 -Action Verify -Snapshot SNAPSHOT_ID
~~~

Backup uses the original profile unless -Candidate is passed. Restore is a separate recovery operation for a **missing** destination only.

~~~powershell
.\Backup-NYX.ps1 -Action Restore -Snapshot SNAPSHOT_ID -StudioStopped
~~~

Restore never overwrites external folders. To roll back the rehearsal, stop the candidate and return to the original installation using its existing procedure. Keep new conversations and training done in the candidate separately backed up. There is no automatic two-way merge. Keep older worktrees, installers, models, partial outputs, backups and every Git branch until separate review and owner acceptance.
