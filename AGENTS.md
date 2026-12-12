# Working on RepoMind Local

Build a local, multi-repository code intelligence tool. A useful answer can be checked against a repository alias, a working-tree path and physical line numbers. Label inferred relationships and unknowns. Never present name or string matches as proof of runtime behavior.

## Start each session

- Read this file, README.md, docs/ARCHITECTURE.md, docs/SECURITY.md and the relevant roadmap entry. Inspect the current branch, status including untracked files, and changes before editing. Preserve work in progress.
- Establish the requested PR scope. The roadmap describes future work. Do not implement later stages without a request. Use disposable synthetic fixtures unless the user explicitly authorizes other inputs.
- Stay within the application checkout and task-specific temporary directories. Do not inspect personal registries, private repositories or unrelated paths.

## Boundaries

- Python 3.12+ and Go standard libraries only. Use SQLite with FTS5 and float32 BLOBs, Git CLI, Go parser/AST and the fixed loopback Ollama HTTP API. No package downloads, third-party modules, containers, external databases, telemetry or cloud services.
- Keep CLI orchestration and storage in repomind.py, filesystem and Git checks in safety.py, local HTTP in localmodel.py and source parsing/scoring in engine/. Pass data over pipes. Never execute, import, build, test or modify indexed code. Do not run repository hooks or fetch/pull source.
- Keep config, SQLite files, journals, vectors and logs outside the application and source checkouts. Treat questions, results, paths and errors as sensitive. Use explicit safe diagnostics. Never send indexed data outside the machine.
- Work offline by default. Do not install or start Ollama, pull models, contact external systems, run publish.sh or publish changes without explicit authorization. Keep lexical mode independent of inference.

## Implementation and review

- Prefer small, readable changes, snake_case Python, pathlib, parameterized SQL, argument arrays without a shell, and idiomatic gofmt-formatted Go. Preserve CLI compatibility, deterministic ordering, incremental hashes, physical line ranges and transaction rollback.
- Design for an 8 GB development machine. Bound file reads, batches, context and candidate lists. Stream vectors. Never materialize the corpus or vector index. Plan sequential inference for a 24 GB target.
- Work on the requested branch. Keep the exact-path .gitignore allowlist and the initial-release manifest aligned with intended files. Never force-add runtime data. Do not commit, push, merge or open a PR unless requested.
- Add offline regression tests for changed behavior, including error paths. Follow docs/DEVELOPMENT.md. Run setup and the two-repo demo, gofmt any changed Go files, check whitespace and inspect ignored files.
- Done means the requested scope is implemented, docs match behavior, tests and demo pass, and the final review accounts for every file. Report commands, actual counts, limitations and anything unverified. Distinguish measured results from expectations.
