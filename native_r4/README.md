# NYX R4 native Studio development overlay

Contract v2.2 D01–D03 / S02 development, awaiting operator verification. No model activation or API changes. Use Python 3.12+ and a fresh sibling export. The original Studio checkout, data and working app are left alone.

## Stage on Windows

From the Nyx-Reloaded feature/native-r4 checkout, substitute the actual Unsloth source checkout if named differently. The target must not exist. The inherited Git export verifies the pinned Studio tree. Only the decision trainer receives a guarded hook. Never use this on a working installation.

~~~powershell
python .\native_r4\stage.py D:\NYX\source\Nyx-R4-native-01 --source D:\NYX\source\Nyx-Reloaded-unslothAI
if ($LASTEXITCODE -ne 0) { throw "Stop before launch" }
$env:NYX_R4_NATIVE = "1"
~~~

Use the existing isolated Studio build and launch procedure targeting the new directory in this same PowerShell session. Check the loaded backend path. Do not launch the old installation or the global shortcut. The launcher must preserve the environment variable. No frontend changes. For a prepared disposable stock export, omit --source. Optional --registry accepts an approved AI-Thinking subdomains.json. The default six-ID allowlist covers only the initial batch. It is not the release catalog.

## Owner acceptance run

- Only use the original full seven-question local JSONL. No additional eval upload, no slice, no route-only file. Select the pristine MiniLM folder, Decision model, full fine-tune, 512 context, one epoch, seed 3407 and Eval Steps 0. Start with a conservative physical batch and an isolated project. Keep other generation workloads unloaded.
- Look for **NYX development only** before baseline evaluation. If missing stop the run and check the worker environment. The adapter provides separate native train/dev items before native fallback splitting. It uses one question per item with its entire original state. Streamlit, Open WebUI, the prior CPU panel and a second training engine are unnecessary.
- The first file should yield 616 training and 84 validation decisions from 88 and 12 requests. Check nyx-preparation.json under the new output directory, all 700 counts and render lengths, the first failing row if any, baseline evaluation, training exit and checkpoint reopening. The receipt describes preparation only. This is a different objective from joint encoding. Evaluate combinations independently before any release.
- The native encoder runs a CPU-side probe using a ceiling one token higher than the allowed length. A saturated probe is rejected, including when Studio would cut the state. No over-budget item is forwarded. The normal model loader still runs before the tokenizer preflight. Do not increase context or modify model configuration to bypass errors.
- Sibling links cover known reference groups plus normalized matches. No general multilingual equivalence detector, historical evaluation ledger or independent final test is claimed. The same prompts were exposed in diagnostics. Other datasets require family review. No result is promotable. Never click Use in Decision API during R4.
- To disable, stop the isolated worker, run Remove-Item Env:NYX_R4_NATIVE -ErrorAction SilentlyContinue and restart the original unchanged Studio. Keep evidence in the isolated directory. Remove no original data.
- Optional local component checks from repository root: python -m unittest discover -s native_r4
