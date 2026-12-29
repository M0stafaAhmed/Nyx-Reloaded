# R4 · Training components

Diagnostic work on feature/r4-training, based on b363feef. No weights, runtime hooks, serving changes or activation. The preview requires Python 3.12 with its standard library. Run from the project root.

~~~powershell
python -m unittest discover -s r4 -v
python r4/prepare.py dataset.jsonl --catalog catalog/subdomains.json --seed 42 --output preview.json
~~~

Point --catalog at the AI-Thinking registry. Studio will eventually provide it and the seed. The preview contains source text, so keep it private. Choose a fresh output path. Each invocation reads one session only. Ten files mean ten separate sessions. The program never writes to the input or replaces an existing output. No weights are inherited.

Draft schema nyx.author/1 uses prompt and decision. Use methods for selected, missing for uncertain and uncovered for incomplete. For incomplete, methods may cover a subset. Optional context uses role and text. Give translations and paraphrases a common family. Advanced requirements replace methods using contract §8.1. The registry checks membership only. Original method digests, lifecycle status, reviewer identity and permission must be checked before training.

Preview groups link declared families and normalized identical prompts transitively. The split is provisional, allocating roughly 5 percent per non-training partition with at least one group each if seven groups exist. It does not verify semantic siblings, historical exclusions, partition-specific eligibility or slice coverage. All rows remain drafts. No preview is a release manifest.

The action helper covers clean prefixes and flags contradictions for review. Complex overlapping alternatives and recovery states still need reviewed traces. The loss function is a numerical reference for the differentiable trainer. It never treats unjudged IDs as negatives. The independent coverage oracle and paired family bootstrap consume already scored cases. Comparison inputs require external checks for matching evidence and passed guardrails. Diagnostic verdicts do not imply promotion.

Still open under contract §§4 and 8–10: Studio job lifecycle and review, complete lineage and final split verification, verified pristine base and tokenizer, production training and calibration, independent controls, final limits and hardware evidence, export and restoration. D01–D06 remain open. No R3 acceptance or R2-B binding implied.

Rollback by returning to the unchanged R3 branch. No project data migration required.

## Reviewed CPU diagnostic path · 2026-12-29

The full test suite now needs the CPU dependencies in requirements-cpu.txt. In an isolated Python 3.12 environment install the matching torch build from the PyTorch CPU index first, then install the remaining pins. These are direct test dependencies, not a verified Windows release lock. No external model is downloaded by the tests.

~~~powershell
python -m unittest discover -s r4 -v
~~~

1. Studio's future review screen must bind the exact preview digest to reviewer identity, source permissions, locale, family review and per-case rationale. Call ledger.freeze with one SQLite connection to the same private history database for all sessions. It transactionally saves a deterministic reviewed snapshot. A protected match or conflicting prior allocation quarantines the family. This covers normalized prompt and explicit family matches since the ledger began. It cannot detect every semantic sibling, recover forgotten history or substitute for importing historical exclusions. Unresolved review quarantines the entire family. No other session's examples enter the training batch.
2. LocalEncoder expects a trusted external pin containing source, 40-character revision, license, kind and exact filename to SHA-256 mapping for an unsharded local safetensors encoder. It copies and checks the pinned files, loads offline and rejects mismatched weights and oversized requests. Declaring upstream in metadata does not establish authenticity. The owner base, tokenizer, license and pooling strategy must still be independently verified. Never derive trusted pins from unverified local files.
3. engine.fit consumes approved training rows by session ID. It freezes the encoder and initializes two new CPU float32 heads. With batch size one it optimizes necessity and valid action mass along one seeded legal trace per example per epoch. Only terminal choices and reviewed negatives compete with positive method labels. No previous head or optimizer state is loaded. predict is uncalibrated and cannot serve Studio. Cancellation raises Interrupted. Caller owns the isolated process and must not publish a cancelled run.
4. checkpoint.save stages, reopens and verifies all tensors before publishing a diagnostic safetensors file via a same-volume hard link. Existing files are never replaced. Use a private directory on a filesystem supporting hard links. Store the returned hash independently. checkpoint.reopen checks bytes, registry and encoder bindings. These files have no activation authority or resumable optimizer state.

The test-only four-case corpus has no evaluation families. Its purpose is to assert optimizer updates, deterministic replay, masked gradients and cancellation. No performance or release conclusion follows. These components do not implement the Studio review screen, job supervisor, deployment path, final split eligibility, calibration or independent end-task evaluation.
