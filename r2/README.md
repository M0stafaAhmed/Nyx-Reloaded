# R2 · Cognitive path in progress

This branch contains an opt-in backend adapter. The original NYX installation, Studio reference, default chat route and frontend remain unchanged. R3 and R4 follow R2. Product validation with Prometheus stays in R5.

## Isolated checks

From the repository root use Python 3.10+ with FastAPI and its compatible test client (httpx in the tested environment).

~~~powershell
python -m unittest discover -s r1 -v
python -m unittest discover -s r2 -v
~~~

The tests use a temporary HTTP server on loopback, a FastAPI test application and fixture selectors. No downloaded model or personal prompt is required. The CPU selector additionally requires the NYX PyTorch and Transformers environment. No threshold is inferred from training accuracy.

## Trusted configuration

- scoring points to the existing decision/bridge/methods.json. The adapter reproduces trainer 16ec0bcf canonicalization and checks all dataset.method_content_hashes plus the raw methods.json digest when recorded.
- inventory is a separate JSON object keyed by exactly the same IDs. Each row contains domain, subdomain, relative path (forward slashes) and sha256 of the original file bytes under root. Scoring documents and the full files serve different purposes. Selected content is loaded once per turn without newline normalization.
- checkpoint points to an existing single-file safetensors export with metrics.json. Keep policy outside the directory. The policy JSON requires score set to raw_logit, a reviewed numeric threshold, positive integer max_domains and max_methods, catalog_sha256 from catalog_hash(load_catalog(scoring, inventory, metrics)), and files mapping every checkpoint filename to its SHA-256. The trusted operator supplies this policy. An unknown trainer threshold alone cannot enable routing. Explicit thresholds and limits in provenance.selection_policy must agree. Do not edit the original export.
- The adapter ranks eligible one-logit scores descending, ties by ID, subject to both limits. Checkpoint loading and hashing occur per turn during development. No caching or performance claim.

## Studio integration boundary

For a separate loopback-only Studio build, put the Reloaded root on the backend Python path. Call the following from backend startup after app construction with trusted settings. Keep the route disabled on shared or tunneled instances.

~~~python
from r2.mount import install
install(app, owner=studio_owner_subject, scoring=scoring, inventory=inventory,
        checkpoint=checkpoint, policy=policy, root=method_root, port=55547,
        context=active_context_tokens, reserve=reserved_tool_tokens)
~~~

The optional POST /api/nyx/r2/chat/completions uses Studio's get_current_subject dependency and checks the configured owner. It admits one concurrent request per mount per process. Send a conversation string and request object containing model Prometheus, plain text messages, max_tokens and stream false. The caller owns history. No user-provided paths or endpoint overrides are accepted. Remove the mount and restart the isolated app to roll back.

For each new user message StudioTurn.open selects once. The host can pass completed call/result pairs to the same instance for a continuation. The HTTP route only accepts new text turns. It does not dispatch tools. The adapter checks the baseline render, verifies a single open method block, counts rendered tokens through /tokenize including special tokens, and sends the same checked body to /v1/chat/completions. The render endpoint is a proxy for actual model input. Only a completed assistant text field is returned. Direct whole-file echoes and literal think tags are rejected. This cannot guarantee detection of partial disclosures.

## Remaining work

Connect the composer in the isolated UI, verify the actual operator policy and original checkpoint format, and integrate attachment handling, streaming and persisted history. The reference Studio app has not been started here. Actual rendering, template identity, GPU behavior, visible output and saved history need integrated evidence. Keep unsupported routes disabled and do not substitute a different injection position.
