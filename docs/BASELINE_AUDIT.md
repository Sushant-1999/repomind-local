# Baseline audit

Reviewed all 11 tracked files at `fe8a47a` on clean `main` tracking `origin/main`. The only ignored output was .build/. Review covered .gitignore, README.md, rmind, setup.sh, demo.sh, publish.sh, repomind.py, localmodel.py, engine/main.go, engine/main_test.go and tests/test_local.py. The release script was inspected only.

On macOS arm64 with Python 3.15.0, SQLite 3.54.1, Git 2.56.0 and Go 1.26.4, `export PYTHON=python3`, `./setup.sh` and `./demo.sh` passed before edits. Both Go tests and all 11 Python tests passed. The synthetic demo indexed one file per repository, changed zero files on its second pass and returned bakery/publish.go and courier/receive.go at lines 5–7. No real model or private checkout was used.

## Existing capabilities

A Python CLI registered local roots, read Git-tracked working-tree text and maintained separate SQLite FTS5 and hybrid indexes. A Go helper extracted syntax and streamed vector scores. Hashes avoided recomputing unchanged chunks, a transaction protected multi-repo sync, and the fixed loopback client supported local embedding and cited chat. Existing security measures included a private umask, simple sensitive-file filters, a root check, a filename allowlist for publishing and no automatic network sync.

## Findings at baseline

Severity reflects potential impact in a local development environment. Findings are review observations. They do not imply exposure occurred.

| Severity | Finding | PR 01 disposition |
| --- | --- | --- |
| High | State was created before checking the selected root. Resolution followed links, a predictable repos.tmp could redirect writes and existing database and journal modes were unchecked. | Preflight separation, private ownership and modes, link checks and atomic registry replacement |
| High | Source checks used resolve followed by a separate open. A changed path could redirect reads. Credential filters missed common formats. | Descriptor-relative no-follow reads, file checks and broader exclusions. Detection remains heuristic |
| Medium | Manually edited JSON could contain duplicate aliases, non-path values or unsafe names. Errors could display private paths or arguments. | Bounded schema validation, safe diagnostics and explicit exit codes |
| Medium | Git inherited global configuration and had no timeout. Helper symlinks and abnormal analyzer termination were unchecked. | Restricted Git invocation, checked engine path, failure propagation and rollback |
| Medium | Ambiguous literal matching could cause excessive backtracking. Ctrl-C could emit a traceback. | Deterministic separator matching and interruption handling |
| Medium | HTTP response size and shape were insufficiently guarded. Citation bounds cannot verify claims. | Deferred to PR 02 and PR 11 |
| Medium | Sync stored full path lists and hash maps, reread all files and held one writer during embedding. Vector scans were linear. | Retained for compatibility. Profile in PR 04, PR 06 and PR 07 |
| Low | Scripts defaulted to python3.12 even on newer installations. The exact allowlist hid future tests and documentation. | Shared interpreter discovery and explicit manifest additions |

See [ARCHITECTURE.md](ARCHITECTURE.md) for current behavior and [ROADMAP.md](ROADMAP.md) for planned capabilities. This audit does not measure retrieval accuracy, large-corpus performance or target-device memory usage.
