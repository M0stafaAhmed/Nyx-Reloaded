# R2 · Cognitive path in progress

This branch builds an isolated Studio copy with a composer hook and an authenticated backend route. The original NYX and Studio checkouts remain unchanged. R3 and R4 follow R2. Product validation with Prometheus stays in R5.

## Isolated checks

From the repository root use Python 3.12+, Node 24, Git and FastAPI and its compatible test client (httpx in the tested environment).

~~~powershell
python -m unittest discover -s r1 -v
python -m unittest discover -s r2 -v
node --test r2/nyx-turn.test.mjs
~~~

The tests use a temporary HTTP server on loopback, a FastAPI test application and fixture selectors. No downloaded model or personal prompt is required. The CPU selector additionally requires the NYX PyTorch and Transformers environment. No threshold is inferred from training accuracy.

## Trusted configuration

- scoring points to the existing decision/bridge/methods.json. The adapter reproduces trainer 16ec0bcf canonicalization and checks all dataset.method_content_hashes plus the raw methods.json digest when recorded.
- inventory is a separate JSON object keyed by exactly the same IDs. Each row contains domain, subdomain, relative path (forward slashes) and sha256 of the original file bytes under root. Scoring documents and the full files serve different purposes. Selected content is loaded once per turn without newline normalization.
- checkpoint points to an existing single-file safetensors export with metrics.json. Keep policy outside the directory. The policy JSON requires score set to raw_logit, a reviewed numeric threshold, positive integer max_domains and max_methods, catalog_sha256 from catalog_hash(load_catalog(scoring, inventory, metrics)), and files mapping every checkpoint filename to its SHA-256. The trusted operator supplies this policy. Missing or "unknown" recorded thresholds or limits allow read-only inspection but block live routing even with a reviewed policy. Explicit thresholds and limits in provenance.selection_policy must agree. Do not edit the original export.
- The adapter ranks eligible one-logit scores descending, ties by ID, subject to both limits. Checkpoint loading and hashing occur per turn during development. No caching or performance claim.

## Studio integration boundary

Build from the pinned Git tree in a new, disposable sibling directory. The command exports committed files only. It rejects a changed tree or hook, an existing target or a target under the reference or Reloaded repository. No switch, push or original checkout edits are needed.

~~~powershell
python -m r2.overlay ..\Nyx-Reloaded-unslothAI ..\Nyx-R2-isolated
~~~

The generated source still needs Studio's own frontend build and backend setup. Use a separate profile, loopback-only listener and test ports. Do not expose this build through a tunnel. Set NYX_R2_PROFILE in the isolated backend process to an absolute local JSON file with keys owner (Studio subject), scoring, inventory, checkpoint, policy, root (absolute paths), context (actual token capacity), reserve (tool tokens), port (loopback llama.cpp port) and optionally engine_stream (boolean). Keep the profile outside Git. Missing configuration stops this build. Roll back by closing the isolated copy.

The reviewed chat-adapter.ts captures the unmodified text before awaits. Only a local model with exact ID Prometheus selects the new route. Other models retain Studio's original dispatch. Turn tools off and set a positive output limit. The hook checks the thread, original user text and session, disables durable dispatch for this turn and rejects replay. The authenticated POST /api/nyx/r2/chat/completions gets only allowlisted text and sampling fields. Only one active request is allowed per mount per process.

The backend renders the baseline and checks placement, counts tokens using /tokenize, then sends the same body to /v1/chat/completions. With engine_stream enabled it collects text deltas until stop and DONE, ignoring structured reasoning. The UI receives one checked answer through the existing Studio chunk consumer. Partial display is deliberately withheld. Cancelling the UI discards late replies but may leave generation running to completion. No guarantee of detecting partial method disclosures.

## Evidence and limits

The two input blobs were checked against Studio 9ccda129. The overlay was tested against those two files in staging. The tests cross the TypeScript and Python boundary using a FastAPI test client, synthetic selector and engine, and simulate a JSON transcript round trip. A separate HTTP fixture covers ordinary and streamed model responses. A separate integration check exercises Studio's actual SQLite module below. The full Studio build, live composer autosave, actual owner profile, real weights and binary media remain unverified. No real Prometheus outcome is inferred from these checks.

## Source reuse and text attachments

- Studio snapshot 9ccda129 contributes the existing composer, collectTextParts, modelVisibleMessage and attachmentBodyText. Use the full serialized text part, never the capped preview. Stop when the host excludes a file, the part is incomplete or the corresponding user turns no longer align. The adapter does not read arbitrary disk paths, download URLs or implement a separate document parser.
- Open WebUI snapshot 8c1a7fe4 (upstream 8f8ff29b), backend/open_webui/utils/middleware.py, contributes get_citation_ids and an adapted get_source_context in sources.py. Use whole escaped text and filenames, omit paths and paragraph insertions. Numbering is scoped to the current supplied history. See OPEN-WEBUI-LICENSE.txt.
- NYX-Llama-Chat 16ec0bcf, ui/apps/chat/cli/nyx_dataset/diagnostics.py, contributes the original canonical_text, canonical_method and method_content_hashes in training_text.py. See NYX-LICENSE.txt.

The selector receives the original prompt alone. The private inference copy retains the original user role with a separate attached_files section. Method files remain in the assistant prefill only. Both count against the rendered budget. This covers text supplied by Studio, not binary media or proof of completeness of upstream extraction. The source wrappers are formatting, not a security boundary. Staging copies both notices into the isolated backend package.

## Profile and database checks

The isolated backend checks the local profile before installing its NYX route. The read-only check can also run independently. It verifies the profile fields and path types, method inventory and contents, checkpoint file digests, and explicit scoring policy. It does not deserialize weights, validate calibration, authenticate the account or contact Prometheus. A missing threshold stays unresolved. Correct the reviewed configuration instead of guessing.

~~~powershell
python -m r2.profile_check "$env:NYX_R2_PROFILE"
python -m r2.studio_history_check ..\Nyx-R2-isolated\studio\backend
~~~

The second command uses the pinned Studio storage module with a temporary home, separate processes and standard logging substituted for Studio logging. It needs no operator profile. It passes two synthetic turns through the NYX client and test backend with a fixture selector and engine. The test constructs Studio message rows and calls the original sync_chat_messages and list_chat_messages directly. Each write is repeated, then a new process opens the database. An injected SQLite failure on the second new row must roll back both changes. The test checks the restored conversation, including the Arabic attachment, against the original visible messages and checks for the fixture's private markers.

This exercises real database transactions. Browser autosave scheduling, the authenticated history HTTP routes and a full application restart still need product-level evidence. The normal application continues to use Studio's existing history system. No second history store is installed.
