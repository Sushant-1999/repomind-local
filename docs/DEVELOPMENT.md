# Offline development

Run from the application root. Use Git, Python 3.12+ on little-endian hardware with SQLite FTS5, and Go 1.22+ for the analyzer. No package installation, GitHub account, local model service or real checkout is needed.

```sh
export PYTHON=python3
./setup.sh
./demo.sh
git diff --check
git status --short --branch --ignored --untracked-files=all
```

Setup checks Python, runs all Go tests, builds .build/engine, probes FTS5 and runs unittest discovery. The demo registers two temporary repositories, syncs twice and checks the producer and listener paths. Confirm zero changed files on the second pass. Both scripts use private temporary fixtures for tests. For offline verification, run the demo without flags. The model evaluation options require an approved local server.

To isolate a failure, run the individual suites.

```sh
export GOENV=off GOFLAGS='' GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off
export GOWORK=off GO111MODULE=off CGO_ENABLED=0 GOTELEMETRY=off
(cd engine && go test -v main.go main_test.go)
python3 -E -s -B -m unittest discover -s tests -v
./rmind --lexical doctor
```

Use `./setup.sh --python-only` in a fresh checkout to exercise the line-based fallback. An existing engine is still used. Apply gofmt to changed Go files. Review new files separately because ordinary git diff omits untracked files. Keep .gitignore and the explicit publish.sh file list in sync.

## CLI contract

An explicit PYTHON must name one working interpreter. With no override, the scripts probe python3 and then python3.15 through python3.12. A newer interpreter can be selected through python3 or PYTHON.

The registry is a UTF-8 JSON object up to 1 MiB. Keys start with an ASCII letter or digit and contain at most 48 letters, digits, underscores, dots or hyphens. Each value is a distinct absolute physical Git root. Use `add-repo` to register it. Repeating the same pair is safe. Root availability is checked on registration and sync. An existing index can still be queried while a checkout is absent.

| Exit | Meaning |
| --- | --- |
| 0 | Success or help |
| 1 | Runtime failure such as Git, local I/O, SQLite, model response or citation check |
| 2 | Usage, interpreter, configuration, unsafe path, unknown alias or no results |
| 130 | Keyboard interrupt during CLI execution |

A sync is complete when the transaction commits. Progress output alone does not establish a commit. After interruption, inspect status and rerun sync. To diagnose a failure, start with lexical doctor, verify state permissions and check out the exact root locally. Never paste private diagnostics into a public issue.

## Continuation branch checks

The Go suite contains six tests, including a check that diagram-only facts stay out of the index. The Python suite covers simulated HTTP responses, migration rollback, metadata skips, cache reuse, graph scope, investigations, evidence checks, repeat sync and mock hybrid chat. The module/route integration case requires the Go helper. Doctor reports the active engine and version details.

The expanded demo checks both unchanged counts, index health, graph roles, investigation and retrieval. Run the larger deterministic fixture separately.

```sh
python3 -E -s -B benchmark.py --files-per-repo 1600
```

It creates two private temporary Git checkouts with 3,200 small Go files in total. It times the initial sync, a no-edit sync, a one-file edit and 20 warm lexical queries after one warm-up. It checks file counts, index consistency and recovery of both aliases in the top five. Results depend on local load and filesystem caching. Real inference and production repository behavior require separate evaluation.

For a private existing index, opening the database upgrades its schema. Run sync before searching. Use the same global mode flag on sync, verify and queries. Rebuild replaces only the chosen index, including its model identity, after a successful full pass. For unrecoverable corruption, preserve the original according to retention policy and register roots in a fresh private state directory.

## Chat checks

The offline suite sends HTTP requests through in-memory streams and uses simulated model responses. It checks access controls, stale evidence, follow-ups, ranking, scope, formatting and partial answers. For a manual browser check with disposable registered fixtures, run `./rmind --lexical chat` after a lexical sync. Confirm that a search opens a source excerpt, a scope change starts a fresh conversation and a reload clears the chat list and requires the full private link again. Ask for a service diagram, switch between the two views and check the source line links. Stop the listener with Ctrl+C. Use synthetic inputs for model evaluation. Confirm that a valid citation opens the correct lines and that the explanation distinguishes candidate links from runtime guarantees.

For a teaching regression check on the approved model host, run `./office-setup.sh --teach`. The synthetic question asks for a diagram and ends by requesting only theory. Check for plain-language purpose, concepts and a worked example with references. Review the actual reasoning even when the check passes. The offline tests simulate missing and remote model tags, prose-only intent, checks on both teaching passes and a busy router with probes and logger helpers. They do not measure actual Gemma quality.
