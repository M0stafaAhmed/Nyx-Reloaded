# R1 · Prometheus feasibility

Mostafa closed R0 on 28 December 2026. This records owner acceptance only. R1 remains open. No changes to the working NYX installation.

## What would count as success?

A fresh synthetic ticket must affect the answer only when the selected file reaches the open assistant think region before generation. The original user message must survive unchanged. Neither the marker nor method text may enter the visible answer or persisted user message. A successful HTTP request, a rendered tag, or a green unit test alone cannot establish this.

## Reproduce on Windows

From the Reloaded checkout, with the original router already running and Prometheus available, use Python 3.10 or newer.

~~~powershell
python -m unittest discover -s r1 -v
python r1/studio_guard.py ..\Nyx-Reloaded-unslothAI
python r1/probe.py
~~~

The probe sends only synthetic traffic to loopback. It may load Prometheus and take several minutes. Keep only one model resident. It neither starts Studio nor changes its settings. The report contains hashes and verdicts. No prompt, generated reasoning or answer is printed. Review the server's own logging separately.

## Evidence and remaining gates

- Studio snapshot 9ccda129, studio/backend/routes/inference.py lines 632–670, 36868–36889 and 56760–56764. Running the pinned predicate in isolation returned false for external plain chat and true for managed GGUF passthrough with a reasoning-only assistant fixture. Both accepted visible text and rejected empty and pending-tool cases. This shows a difference in explicit continuation flags. Automatic server prefill could still change the outcome. Never move the fixture into visible content to make this check pass.
- Studio core/inference/external_provider.py lines 2525–2530 conditionally forwards the two flags. routes/llama_compat.py lines 25–76 and 516–527 exclude POST /apply-template from passthrough. Inspect the managed child directly on its own loopback port. Confirm process ownership, exact GGUF, template, Vulkan adapter and actual offload before attributing measurements to it.
- NYX 16ec0bcf, tools/server/server-context.cpp lines 6005–6016 and 6392–6405 use the same parser. tools/server/server-common.cpp lines 1593–1614 also allow automatic prefill. The installed binary and template need runtime verification. The direct probe uses identical request bodies at both endpoints. A render is a proxy for the generation input until the installed path is verified.
- Disabled and selected-only are deliberately identical wire controls. The fixture is synthetic, with no real selector. An exact ticket response tests a narrow observable effect. A length stop is inconclusive. Neither general usefulness nor R2 routing follows from this result.

## Next step — R2 backend integration

R1 produced probes and route constraints. Build the turn path in R2, tools in R3 and training in R4. The following experiments belong to the final product checks.

### Deferred runtime checks

Continue development with isolated checks. Collect the router report alongside the assembled product in R5. Keep any failed route disabled. For a separate Studio session, use an isolated profile and distinct port. Try its llama_cpp provider against the router, then release the loaded model before a separate managed Vulkan trial. Capture only synthetic request field presence and hashes at the outbound boundary. Replay that exact body against the corresponding engine render endpoint. Compare with the observed generation input, visible response and reopened saved user turn. Repeat with fresh codes. Record each route separately and require an end-to-end pass before recommending it. If blocked, document the failing boundary and obtain Mostafa's decision before changing placement.
