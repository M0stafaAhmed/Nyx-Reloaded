# R4 · Training components

Diagnostic work on feature/r4-training, based on b363feef. No weights, runtime hooks, serving changes or activation. Requires Python 3.12 with its standard library. Run from the project root.

~~~powershell
python -m unittest discover -s r4 -v
python r4/prepare.py dataset.jsonl --catalog catalog/subdomains.json --seed 42 --output preview.json
~~~

Point --catalog at the AI-Thinking registry. Studio will eventually provide it and the seed. The preview contains source text, so keep it private. Choose a fresh output path. Each invocation reads one session only. Ten files mean ten separate sessions. The program never writes to the input or replaces an existing output. No weights are inherited.

Draft schema nyx.author/1 uses prompt and decision. Use methods for selected, missing for uncertain and uncovered for incomplete. For incomplete, methods may cover a subset. Optional context uses role and text. Give translations and paraphrases a common family. Advanced requirements replace methods using contract §8.1. The registry checks membership only. Original method digests, lifecycle status, reviewer identity and permission must be checked before training.

Preview groups link declared families and normalized identical prompts transitively. The split is provisional, allocating roughly 5 percent per non-training partition with at least one group each if seven groups exist. It does not verify semantic siblings, historical exclusions, partition-specific eligibility or slice coverage. All rows remain drafts. No preview is a release manifest.

The action helper covers clean prefixes and flags contradictions for review. Complex overlapping alternatives and recovery states still need reviewed traces. The loss function is a numerical reference for the differentiable trainer. It never treats unjudged IDs as negatives. The independent coverage oracle and paired family bootstrap consume already scored cases. Comparison inputs require external checks for matching evidence and passed guardrails. Diagnostic verdicts do not imply promotion.

Still open under contract §§4 and 8–10: Studio job lifecycle and review, immutable lineage and final splits across runs, verified pristine base and tokenizer, encoder training and calibration, independent controls, final limits and hardware evidence, export and restoration. D01–D06 remain open. No R3 acceptance or R2-B binding implied.

Rollback by returning to the unchanged R3 branch. No project data migration required.
