# R2-A · Adaptive decision interface

R2-A provides a backend contract and isolated verification. R2-B binds new weights after R4. The previous selector, checkpoint profiles, scoring bridge and training text conversion are retired. Existing installations and external data stay untouched.

**Studio integration.** Use the existing composer, chat errors and history. Future controls belong in native settings or a Studio side tab. No additional application, dashboard, or wrapper. Local Prometheus NYX text requests deliberately return HTTP 503 until a real provider is bound. Studio tool turns stay native and do not use the NYX provider. This build is for isolation tests only. Other model paths stay unchanged.

## Windows component check

Run from a clean feature branch with the pinned Studio source checkout beside Reloaded. Choose a Python 3.12+ interpreter with FastAPI and httpx, Node 24 and Git. The command exports a fresh sibling directory, preserving prior builds. Capture the printed revision, interpreter, stage path, skipped tests and result.

~~~powershell
.\r2\check-r2a.ps1
~~~

Use -Python to select the Studio environment and -StudioSource for a different source location. This script neither installs packages nor changes branches. Build Studio separately in the generated directory for actual operator checks. The script does not start a server or certify an installed Windows UI.

## Independent checks

~~~powershell
python -m unittest discover -s r1 -v
python -m unittest discover -s r2 -v
node --test r2/nyx-turn.test.mjs
~~~

## Startup and trust boundary

Omit NYX_R2_PROFILE for the disabled route. An authenticated loopback caller receives only an unavailable response. To restrict even that response to one Studio subject set the variable to an absolute local JSON file containing only {"owner":"your-studio-subject"}. Never point this build at a previous profile. Unknown keys, duplicate keys, invalid subjects and malformed explicit configuration fail startup. No request or profile may supply a provider. Fixtures are test-only and excluded from the overlay.

One call binds the immutable prompt, user and assistant history, extracted attachment bytes, new turn ID, catalog and bundle identity and input token ceiling after tool and output reserves. Each provider returns JSON text using nyx.decision/1. Validate exact fields and identities before file access. Only direct and selected can generate. Incomplete and uncertain halt with HTTP 422. Unavailable halts with HTTP 503. X-NYX-Decision carries the outcome. Native errors use fixed messages and never render backend payloads. Invalid inputs and file errors block execution. The real provider, calibration, deadlines and catalog ingestion belong to the later binding.

## Studio integration boundary

Build from the pinned Git tree in a new, disposable sibling directory. The command exports committed files only. It rejects a changed tree or hook, an existing target or a target under the reference or Reloaded repository. No switch, push or original checkout edits are needed.

~~~powershell
python -m r2.overlay ..\Nyx-Reloaded-unslothAI ..\Nyx-R2A-new
~~~

Use a new target every time. After export run:

~~~powershell
python -m r2.verify_stage ..\Nyx-R2A-new
~~~

This checks staged files and both hooks, tests the packaged route in a fresh interpreter with synthetic authentication and exercises the staged runtime in a temporary test harness. It runs the SQLite check below. It does not install fixtures into Studio.

The reviewed chat-adapter.ts captures the unmodified text before awaits. Only local Prometheus text turns without Studio tool context select the NYX route. Use a new tools-off chat and a positive output limit to test it. Studio tool turns use the existing native stream or durable run path. See ../r3/README.md. The hook checks the thread, original user text and session, disables durable dispatch for this turn and rejects replay. The authenticated POST /api/nyx/r2/chat/completions gets only allowlisted text and sampling fields. Only one active request is allowed per mount per process.

The backend renders the baseline and checks placement, counts tokens using /tokenize, then sends the same body to /v1/chat/completions. With engine_stream enabled it collects text deltas until stop and DONE, ignoring structured reasoning. The UI receives one checked answer through the existing Studio chunk consumer. Partial display is deliberately withheld. Cancelling the UI discards late replies but may leave generation running to completion. No guarantee of detecting partial method disclosures.

## Evidence and limits

The two input blobs were checked against Studio 9ccda129. The overlay was tested against those two files in staging. The tests cross the TypeScript and Python boundary using a FastAPI test client, synthetic selector and engine, and simulate a JSON transcript round trip. A separate HTTP fixture covers ordinary and streamed model responses. A separate integration check exercises Studio's actual SQLite module below. The full Studio build, live composer autosave, actual owner profile, real weights and binary media remain unverified. No real Prometheus outcome is inferred from these checks.

## Source reuse and text attachments

- Studio snapshot 9ccda129 contributes the existing composer, collectTextParts, modelVisibleMessage and attachmentBodyText. Use the full serialized text part, never the capped preview. Stop when the host excludes a file, the part is incomplete or the corresponding user turns no longer align. The adapter does not read arbitrary disk paths, download URLs or implement a separate document parser.
- Open WebUI snapshot 8c1a7fe4 (upstream 8f8ff29b), backend/open_webui/utils/middleware.py, contributes get_citation_ids and an adapted get_source_context in sources.py. Use whole escaped text and filenames, omit paths and paragraph insertions. Numbering is scoped to the current supplied history. See OPEN-WEBUI-LICENSE.txt.

Attachment text remains separate from the original prompt. Both count against the actual rendered token budget. Binary extraction and upstream completeness are outside this test.

## Database and coverage

The second command uses the pinned Studio storage module with a temporary home, separate processes and standard logging substituted for Studio logging. It needs no operator profile. It passes two synthetic turns through the NYX client and test backend with a fixture selector and engine. The test constructs Studio message rows and calls the original sync_chat_messages and list_chat_messages directly. Each write is repeated, then a new process opens the database. An injected SQLite failure on the second new row must roll back both changes. The test checks the restored conversation, including the Arabic attachment, against the original visible messages and checks for the fixture's private markers.

This exercises real database transactions. Browser autosave scheduling, the authenticated history HTTP routes and a full application restart still need product-level evidence. The normal application continues to use Studio's existing history system. No second history store is installed.

A01 covers absent configuration and fixture exclusion. A02 covers all five states. A03 covers malformed envelopes, replay, changed methods and path escape. A04 covers zero, one, three and seven selections plus overflow. A05 covers continuation, new turns, one frontend POST, abort and session change. The client suppresses retries. The server rejects replay of the last 4,096 request IDs per mount, including failed admissions after dispatch. Cross-process request deduplication and engine cancellation are not proven. A06 uses the pinned Studio storage module. A skipped symlink test requires separate Windows evidence. Keep R2-A open until the new isolated Windows build is checked.
