#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
. ./python.sh
git --version
if [[ "${1:-}" == --python-only ]]; then
  echo 'Skipping Go build. An already built engine will still be used.'
else
  export GOENV=off GOFLAGS='' GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off GOWORK=off GO111MODULE=off CGO_ENABLED=0 GOTELEMETRY=off
  go version
  if [[ -L .build || -L .build/engine || -d .build/engine ]]; then
    echo 'Unsafe build destination. Remove linked paths or engine directory first.' >&2
    exit 2
  fi
  mkdir -p .build
  (cd engine && go test -v main.go main_test.go && go build -trimpath -o ../.build/engine main.go)
fi
./rmind --lexical doctor
"$PYTHON" -E -s -B -m unittest discover -s tests -v
echo 'Setup passed. Run ./demo.sh next.'
