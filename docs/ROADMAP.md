# Delivery roadmap

PR 01 established the baseline. The remaining stages are implemented together on the local continuation branch. The numbers identify work areas and do not imply separate GitHub pull requests. Verification is offline with synthetic data.

| Stage | Implemented | Remaining validation or boundary |
| --- | --- | --- |
| 01 Foundation | Audit, engineering standards, private state, read-only source and Git checks | Trusted local filesystem and toolchain required |
| 02 Ollama | Fixed loopback, size and timeout limits, protocol checks, interruption cleanup | Validate real server replies and model availability on the target |
| 03 Storage | Atomic v0 to v1 migration, integrity checks and transactional rebuild | Physical damage may require fresh state |
| 04 Indexing | Bounded Git path processing, metadata fast path, full rehash, ordered deletion | Test on large and unusual filesystems |
| 05 Go | Qualified methods, generics, imports and physical declaration/call evidence | Syntax only, no Go type loading |
| 06 Embeddings | Batched chunk iteration, digest and input keyed vector reuse, sequential model requests | Measure model swaps and memory pressure |
| 07 Ranking | Exact term boosts, FTS5 and vector fusion, stable ties and role-weighted links | Evaluate with representative questions |
| 08 Graph | Indexed roles for messages, routes, modules, SQL, configuration and calls | Literal and name matches are candidates |
| 09 Knowledge | Repository and folder summaries, symbol counts, evidence examples and cross-repo links | Summaries are deterministic and generated on demand |
| 10 Investigation | Bounded expansion, cycle avoidance and referenced steps | No runtime tracing or autonomous tool use |
| 11 Evidence | Overlap trimming, live excerpt checks before generation, citation, term and quote checks | Semantic entailment still requires human review |
| 12 Operations | Diagnostics, synthetic benchmark, repeat retrieval and opt-in bounded foreground sync | No scheduler or background service installed |

The target remains sequential local inference on a 24 GB M4 Pro with Gemma 4 12B, EmbeddingGemma 2 270M and an initial 16,384-token chat context. Run the authorized synthetic model demo before indexing real repositories. The offline suite cannot validate that deployment.
