# R4 · Decision training in isolated Studio

Branch `feature/r4-training`, based on R3 `b363feef`. See [acceptance evidence](EVIDENCE.md). A completed diagnostic job leaves serving unchanged and cannot activate itself. R4 remains open for workstation and independent release evidence.

## Using the panel

In the staged Studio instance sign in as the configured owner and reload once. Open **NYX training**, choose **one** UTF-8 JSONL file and preview the proposed split. Check the labels and the family links, enter the observable justification and confirm only if all examples are approved for this use. Edit or remove disputed examples before confirming the batch. A new run starts from the pinned base and fresh heads. The reference picker compares against an earlier compatible diagnostic checkpoint without inheriting its weights. The separate resume control restores a complete epoch only for a matching interrupted job. Keep split and training seeds separate.

Use Save copy with a new name or explicitly overwrite an existing draft. Reopening never starts training. History shows the run ID, elapsed time, problems and verdict. Better, Worse and Same apply to matched diagnostic routing cases only. Can't compare yet means no defensible comparison. A failed job has a private worker.log in its run directory. Job files contain source data. Keep the whole training profile private and reuse the same profile across sessions so the exclusion ledger remains available.

## Workstation check from repository root

Use an isolated Python 3.12 environment. The direct dependencies in requirements-cpu.txt were tested on Linux. Install the CPU torch wheel from the PyTorch CPU index first. Never change the serving environment to install trainer packages. The Studio backend needs its own FastAPI and psutil. The operator check requires a clean feature branch, a separate original Studio checkout at tree 14b9250e2b42d28701151d854f2e5dfc380b800e, an AI-Thinking checkout, an existing R2 owner profile and a new sibling output directory. Verify local paths before use. Example variables represent local paths.

~~~powershell
& $TrainingPython -m unittest discover -s r4 -v
& $TrainingPython r4/verify_workstation.py --studio $StudioSource --studio-python $StudioPython --thinking $ThinkingCheckout --profile $OwnerProfile --output $NewDirectory --frontend
~~~

The verifier reads D:\NYX\decision\models by default. Use --base for a separate pristine directory if needed. It checks the hashes of six upstream files from [the pinned revision](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/tree/1427fd652930e4ba29e8149678df786c240d8825). It never downloads an alternative or changes those files. A mismatch stops setup. Output includes workstation.json, acceptance.log, training, fixture and studio-copy. The optional --frontend flag runs npm ci and the pinned build in the disposable copy. The checker does not start Studio. Supply the existing NYX_R2_PROFILE and set NYX_R4_HOME to the new training directory only for that copy. Launch the staged copy with the existing isolated Studio workflow. Do not point the original installation at it.

Use a single backend process. The gate checks active generation and rejects competing HTTP mutations during training. Finish any existing generation and native jobs before starting. The coordinator never unloads managed or unmanaged servers. If insufficient RAM remains it refuses the job. Restoration is recorded separately as no unload requested. WebSockets, external processes, managed unload and restore, and full native job coordination still require operator validation. Keep CPU workers on the staged profile only.

## Inputs, evaluation and recovery

The authoring format uses prompt and decision. Add methods for selected, missing for uncertain, uncovered for incomplete, and context when needed. Use family for translations, paraphrases and sibling variations. Alternative acceptable sets use requirements instead of methods. The review ledger links identical prompts, numbered variations and declared families. It quarantines unresolved families or protected overlaps. Semantic aliases beyond those links and historical partitions absent from the ledger require review. Never import previous protected data as a fresh dataset.

The provisional 70/5/5/5/5/5/5 allocation applies at 100 independent groups. Small sets can leave required partitions empty. The service accepts diagnostic runs only. Each job snapshots its code hashes, split, source, catalog and plan before fitting. One CPU encoder is frozen. The single-logit scoring head is discarded. Training statistics standardize the features for two fresh heads. Validation family loss selects the epoch. Temperature fitting uses calibration cases. Uncertainty rejection thresholds remain unset pending cost evidence. Calibration scores alone do not authorize deployment.

Optional --plan is an operator setup input, never another dataset. Without measured limits no comparative verdict is issued. The supported plan keys are primary=family_accuracy, uncertainty=paired_bootstrap_95, tie=equivalence_band, margin, minimum, minimum_slice, max_drop, false_direct_max, activation_max, p95_ms and peak_bytes. Set limits from actual hardware and acceptable errors before seeing final cases. Never use a test fixture plan as release policy. Repeated synthetic rows cannot establish deployment quality.

CPU checkpoints are staged, hashed and reopened by a separate interpreter. Recovery state stays in private SQLite storage. The dataset, review, sources, settings and code must match. For offline inspection run the following.

~~~powershell
& $TrainingPython r4/audit.py $TrainingHome $JobId --require-release
~~~

Exit 2 indicates a blocked diagnostic release. A nonzero failure also occurs for corrupt evidence. Shadow approval, continuity-copy and rollback primitives are offline only. No production activation endpoint exists. Roll back the test environment by closing the isolated copy and returning to unchanged R3. Retain its training directory for the exclusion history.
