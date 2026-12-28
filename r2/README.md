# R2 · Backend turn preparation in progress

Run `python -m unittest discover -s r2 -v` at repository root. This component has no active UI hook. R1 experiments remain available. R3 and R4 follow R2 in sequence.

The backend calls begin once per new user message with an approved method root and an ordered trusted catalog. Pass the same immutable Turn to prepare for each completed tool exchange. Methods are kept separate from user content and tool events. The integration must supply a renderer that counts the actual final request with its tokenizer and must send that same rendering. No live request is sent here.

The optional CPU adapter follows the NYX trainer's pair encoding and 320-token limit. It accepts a separate local checkpoint export with a trusted routing.json containing catalog_sha256 from catalog_hash, score set to raw_logit, an explicit numeric threshold, and files mapping all sibling filenames to SHA-256 digests. It expects one model.safetensors and local tokenizer files. Never invent a threshold or modify the original checkpoint to satisfy this interface. The adapter is provisional until mapped to a verified scoring policy and tested with real weights.

Remaining work includes the existing catalog and checkpoint bridge, Studio input hook, actual renderer, token accounting, and request transport. Tests use injected selectors and counts. They establish component behavior only.
