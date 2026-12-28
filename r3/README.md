# R3 · Native Studio tools

Owner direction, 29 December 2026. Use Studio's existing tools, settings, permissions, sandbox, approval UI, results, background jobs and web integration as provided. Keep a single dispatcher. No new tool server, custom file tools, additional output limits, alternative shell, or second UI. Earlier proposed NYX tool replacements and independent result limits are superseded for native turns. Keep the prior test matrix as observations, not a claim of matching behavior.

## Routing

The overlay examines the finalized local Prometheus request before NYX text admission. A tool-enabled request, a populated tool list, MCP, retrieval, image tool, deep research or a conversation carrying tool calls/results stays in Studio. Once native for this run, keep it native through retries and continuations. Preserve the original request and generation decision. Never replay an admitted NYX text turn through a second dispatcher. External providers and other models remain unchanged.

Native tool turns do not currently receive NYX method selection. The local text-only route remains unbound pending R2-B. No fallback from a 503 to a tool turn. Do not infer network isolation, exact byte-limit behavior, working shell engines or effective permissions from a successful branch test. Studio controls those behaviors. Treat the older restricted-profile guarantees as unverified.

## Evidence and next operator check

Source reference: Studio 9ccda129, tree 14b9250e2b42d28701151d854f2e5dfc380b800e. The composer constructs enable_tools, enabled_tools and permission fields before dispatch. Native implementations include core/inference/tools.py, tool_tasks.py and os_sandbox.py. Tool availability depends on the selected model, runtime, platform and Studio settings.

From a fresh checkout run .\r3\check-native.ps1 -Python $StudioPython to run the R1/R2 suites, export a fresh overlay and verify the staged package and Node helper. The previous check-r2a.ps1 is specific to the R2 branch. Use the Studio Python environment. Rebuild the staged frontend before browser checks. Do not replace the working installation.

In a fresh isolated Studio chat with a tool-capable local Prometheus model, enable a native tool in the normal UI. Use a harmless fixture request, e.g. ask Python for the sum of 17 and 25. Verify a real tool event and one result, not only the number 42. Inspect network events for the native run and absence of /api/nyx/r2/chat/completions. Check the configured approval behavior, continuation, cancellation and reopened history. Use a separate new chat with tools off to verify the unbound NYX response. Record unsupported capabilities rather than changing Studio settings automatically.

Status: admission tests only. Native execution, Windows build, browser and operator acceptance pending.
