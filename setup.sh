#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
umask 077
export PYTHON="${PYTHON:-python3.12}"
"$PYTHON" -B -c 'import sys; assert sys.version_info >= (3,12), "Python 3.12+ required"'
git --version
if [[ "${1:-}" == --python-only ]]; then
  echo 'Skipping Go build. An already built engine will still be used.'
else
  export GOENV=off GOFLAGS='' GOTOOLCHAIN=local GOPROXY=off GOSUMDB=off GOWORK=off GO111MODULE=off CGO_ENABLED=0 GOTELEMETRY=off
  go version
  mkdir -p .build
  (cd engine && go test main.go main_test.go && go build -trimpath -o ../.build/engine main.go)
fi
./rmind --lexical doctor
"$PYTHON" -B -m unittest discover -s tests -v
echo 'Setup passed. Run ./demo.sh next.'
