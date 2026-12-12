# Offline development

Run from the application root. Use Git, Python 3.12+ on little-endian hardware with SQLite FTS5, and Go 1.22+ for the analyzer. No package installation, GitHub account, local model service or real checkout is needed.

```sh
export PYTHON=python3
./setup.sh
./demo.sh
git diff --check
git status --short --branch --ignored --untracked-files=all
```

Setup checks Python, runs both Go tests, builds .build/engine, probes FTS5 and runs unittest discovery. The demo registers two temporary repositories, syncs twice and checks the producer and listener paths. Confirm zero changed files on the second pass. Both scripts use private temporary fixtures for tests. Never pass `--models` for offline verification.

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
