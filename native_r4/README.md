# NYX R4 native Studio development overlay

Contract v2.2 D01–D03 / S02 development, awaiting operator verification. No model activation or API changes. Use Python 3.12+ and a fresh sibling export. The original Studio checkout, data and working app are left alone.

## Long messages in standalone chat

The XLM-R Clef router measures the latest user text and the exact route schema against the active checkpoint. Only the decision copy is split. Each call passes the same serializer check before inference. Training limits, source methods and weights are unchanged.

The console reports separate route and method window counts. Any selected route window triggers method checks for the whole turn, including requirements from an uncertain fragment. Otherwise incomplete takes priority over uncertain, then direct. The method pass splits the available space after the longest title and training wrapper between request text and the description. Short requests stay together. Longer ones use paragraphs, grouping tiny items and overlapping oversized passages. If a full description cannot fit, its original prefix is checked at sentence or word boundaries. The classifier always gets descriptive text. The title alone is only a sizing probe.

Each distinct method window runs one check per catalog entry, so longer messages can take more time. The log reports score range, positive votes and retained count without request text. A single sparse pass keeps scores above 0.5. With multiple windows or at least a quarter of the catalog positive, the chat selector also requires the score to exceed the upper Tukey fence on log odds and have at least half of the strongest odds in that window. Multiple windows also require at least 2:1 odds in favor of a method. This is a heuristic for separating evidence from a common positive bias. It can miss relevant methods and is not a calibrated accuracy guarantee. Flat positive votes return low confidence. Results are deduplicated by ID and ordered by strongest retained score. Cancellation or a failed decision discards partial results.

Prometheus receives the original message and history. If the measured render plus reply budget overflows, the chat adapter retries with smaller prefixes of the ranked list. Only complete files are included. `NYX | context fit` reports reductions and `NYX | prefill verified` confirms the accepted render. If the highest-ranked reference cannot fit, the existing unassisted path remains available. A direct route needs no injection.

## Registry upgrade for the existing R4 export

Close Studio and all training workers. Use the checked-out scripts from feature/native-r4 with the adjacent nyx_catalog.json and methods.json. The snapshot is pinned by canonical digest. For a newer verified inventory use --registry pointing to AI-Thinking/catalog/subdomains.json and --methods for matching descriptions. Never supply a checkpoint or a dataset in place of the registry. Keep private data out of Git.

~~~powershell
.\native_r4\catalog-launch.ps1
~~~

The launcher targets the isolated Nyx-R4-native-01 directory, backs up changed preparation files, and launches Studio. Pass -Root or -Python to override paths. It leaves the frontend, weights, original data and native trainer unchanged. Run in a new PowerShell session. For rollback, stop Studio and restore nyx_prepare.py and any prior nyx_sources.json from the timestamped backup. The previous helper ignores the new profile.

Use the same launch command with -Mode title and -Mode description for paired development runs. The latter reads local methods.json beside the selected catalog by default, validates exact title prefixes against verified IDs, and pins the file hash at configuration time. Only supply trusted reviewed descriptions. A changed methods file requires reconfiguration. The default original mode keeps the incoming questions. Registry membership refreshes per job in every mode. A missing or malformed registry fails closed. The per-job nyx_catalog.json is a snapshot only.

Use the same pristine parent, dataset bytes, training settings, seed, registry and partitions. Check both receipts for identical membership and decision counts. The title and description variants use identical wrapping and do not change route questions or labels. Inspect actual per-item lengths. Compare method precision, recall and complete method sets on independent families before adopting descriptions. Aggregate accuracy alone cannot qualify either arm. No paired results are claimed.

In description mode, training and comparison try the complete reviewed description first. When it would exceed the encoder limit, they use the same sentence and word boundaries as chat. The full request, method ID, title, wrapper and label are preserved. A title without description text is insufficient. If no prefix fits, preparation stops with the source row and question ID. The original JSONL and catalog stay unchanged. Check `shortened_descriptions` in the run's `nyx-preparation.json` for the affected rows, IDs, retained character counts and instruction hashes.

NYX assigns request families to training or validation before expanding questions. The standalone trainer evaluates the complete validation split in batches, including splits over 2,000 decisions. Allow extra evaluation time for large runs.

## New disposable build

~~~powershell
python .\native_r4\stage.py D:\NYX\source\Nyx-R4-native-01 --source D:\NYX\source\Nyx-Reloaded-unslothAI
~~~

Use an absent target and the pinned Git checkout. Build Studio's frontend normally before first launch. For a disposable stock export omit --source. No automatic download or legacy six-ID fallback.

## Owner acceptance run

- Use one local JSONL with a consistent verified question set per file. No additional eval upload, no slice, no route-only file. Select the pristine MiniLM folder, Decision model, full fine-tune, 512 context, one epoch, seed 3407 and Eval Steps 0. Start with a conservative physical batch and an isolated project. Keep other generation workloads unloaded.
- Look for **NYX development only** before baseline evaluation. If missing stop the run and check the worker environment. The adapter provides separate native train/dev items before native fallback splitting. It uses one question per item with its entire original state. Streamlit, Open WebUI, the prior CPU panel and a second training engine are unnecessary.
- The first file should yield 616 training and 84 validation decisions from 88 and 12 requests. Check nyx-preparation.json under the new output directory, all 700 counts and render lengths, the first failing row if any, baseline evaluation, training exit and checkpoint reopening. The receipt describes preparation only. This is a different objective from joint encoding. Evaluate combinations independently before any release.
- The native encoder runs a CPU-side probe using a ceiling one token higher than the allowed length. A saturated probe is rejected, including when Studio would cut the state. No over-budget item is forwarded. The normal model loader still runs before the tokenizer preflight. Do not increase context or modify model configuration to bypass errors.
- Sibling links cover known reference groups plus normalized matches. No general multilingual equivalence detector, historical evaluation ledger or independent final test is claimed. The same prompts were exposed in diagnostics. Other datasets require family review. No result is promotable. Never click Use in Decision API during R4.
- To disable, stop the isolated worker, run Remove-Item Env:NYX_R4_NATIVE -ErrorAction SilentlyContinue and restart the original unchanged Studio. Keep evidence in the isolated directory. Remove no original data.
- Optional local component checks from repository root: python -m unittest discover -s native_r4
