# Standalone source record

- Baseline NYX commit ff7fc683066fcbc33cfd57d87025041f8fc9c8a5 on feature/native-r4. All 85 original tracked paths remain. The preparation helper adds candidate-only catalog resolution.
- Public [Studio source](https://github.com/unslothai/unsloth/tree/a80044a2ee9df5dda3ad282e4c84a9361ae2cf54), tree 14b9250e2b42d28701151d854f2e5dfc380b800e. Imported studio, unsloth, unsloth_cli, pyproject.toml, MANIFEST.in, LICENSE and COPYING. Upstream workflows, root installers and unrelated repository assets were not imported.
- Unmodified import plus NYX tree 5f14016f608a2234c95a3ace1ff4bcc5b2c3deb1. This tree must remain reachable for the comparison tool.
- Browser integration tree 79db01221c76358289e5dd0b4aca1f8197bd9fd5 before documentation and comparison tools. Preserve license notices in LICENSE, COPYING, studio/LICENSE.AGPL-3.0 and vendored directories. Review distribution and branding separately.

## Changes to the pinned source, 2026-12-31

- studio/backend/routes/inference.py and core/inference/llama_cpp.py contain the existing NYX native chat delegation. Both match the historical overlay generated from the pinned inputs.
- studio/backend/core/training/decision_trainer.py uses the historical trainer hook with the helper imported from native_r4.nyx_prepare. Its catalog and descriptions now travel with the package.
- studio/backend/utils/update_status.py reports updates disabled. No PyPI lookup. The app provider, sidebar and settings About tab no longer offer web Studio updates. unsloth_cli/commands/studio.py refuses the update command. This does not disable the independent AI method library or all networking.
- pyproject.toml includes the integration modules and both catalog files in the wheel.

## Linux CPU evidence

Python 3.12.16, Node 24.24.0, npm 11.21.3, uv 0.13.15. Clean local Git clone, frontend type check and Vite build, local wheel, dedicated virtual environment, 157 compatible packages. The clean build used GOMAXPROCS=2, GOMEMLIMIT=2600MiB and a 4096 MiB Node heap limit after an earlier type check exited unsuccessfully. The observed package list is recorded separately. Vite reported nonfatal CSS and chunk-size warnings.

- Candidate checks: 6 passed. Explicit plain mode on an unused loopback port returned HTTP 200 healthy and HTTP 200 HTML. A missing method library was rejected in assisted mode.
- NYX component suites: native_r4 28, r1 4, r2 33 and legacy r4 25. The latter used a separate CPU test environment matching r4/requirements-cpu.txt. The r2 JavaScript suite passed 10 tests. These are targeted suites, not the full upstream test collection.
- The source comparison covered 13,071 inputs in a locally reconstructed historical export, not the owner's actual Windows folder. The real Windows checkout, GPU, llama.cpp, Prometheus, checkpoint routing, replay and live training remain outside these results. No production approval.
