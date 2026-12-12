# Delivery roadmap

The baseline already supports multi-repository indexing, Go syntax extraction, local embeddings, hybrid retrieval and a CLI. The entries below describe the intended improvements to that baseline. Only PR 01 is in this change.

| PR | Status | Scope |
| --- | --- | --- |
| 01 | Implemented for review | Baseline audit, engineering standards, path and state boundaries, CLI errors and offline regressions |
| 02 | Planned next | Harden the local Ollama client with bounded responses, protocol validation, timeouts, cancellation and mock failures |
| 03 | Planned | SQLite schema versioning, migrations and recovery |
| 04 | Planned | Reduce incremental sync I/O and per-repository path memory while preserving deletion and rollback |
| 05 | Planned | Richer Go AST, symbol identities and call evidence |
| 06 | Planned | Efficient embedding batches, caching and model lifecycle |
| 07 | Planned | Hybrid ranking improvements and evaluation |
| 08 | Planned | Cross-repository dependency and contract graph |
| 09 | Planned | Repository summaries and hierarchical architecture knowledge |
| 10 | Planned | Bounded multi-step investigations |
| 11 | Planned | Claim verification, evidence grounding and compact context |
| 12 | Planned | CLI refinements, reproducible benchmarks, diagnostics and optional automation |

Keep offline lexical operation available throughout. Target sequential local inference on a 24 GB M4 Pro with Gemma 4 12B, EmbeddingGemma 2 270M and an initial 16,384-token chat context. These are deployment targets. No target-machine or model validation was performed in PR 01.
