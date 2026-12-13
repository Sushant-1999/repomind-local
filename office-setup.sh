#!/bin/bash
# Run from any location. Only --serve starts an installed local Ollama server.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
export OLLAMA_HOST=127.0.0.1:11434

usage() {
  cat <<'EOF'
Usage: ./office-setup.sh [--serve|--check|--models|--teach|--architecture|--compare|--offline|--help]
  no arguments   Build, test, run offline demo, then run the local model demo
  --serve        Start the installed local-only Ollama in this terminal
  --check        Check local model tags, embeddings and chat only
  --models       Repeat just the synthetic model demo, including doctor
  --teach        Check that the selected model produces a cited text-only lesson
  --architecture Test a three-service explanation with the local model
  --compare      Compare installed 12B and 26B models on one synthetic retrieval
  --offline      Build, test and run the offline demo without Ollama
No installs, downloads, registry changes or work repository indexing.
EOF
}
if [[ $# -gt 1 ]]; then usage >&2; exit 2; fi
case "${1-}" in
  --help|-h) usage; exit 0 ;;
  --serve)
    command -v ollama >/dev/null || { echo 'Install the approved Ollama CLI first.' >&2; exit 1; }
    export OLLAMA_NO_CLOUD=1 OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_NUM_PARALLEL=1
    export OLLAMA_KV_CACHE_DISK_SIZE=0
    echo 'Leave this terminal open. Verify cloud is disabled and the listener is 127.0.0.1:11434.'
    exec ollama serve
    ;;
  --check) exec ./rmind doctor ;;
  --models) exec ./demo.sh --models ;;
  --teach) exec ./demo.sh --teach ;;
  --architecture) exec ./demo.sh --architecture ;;
  --compare) exec ./demo.sh --compare ;;
  --offline|'') ;;
  *) usage >&2; exit 2 ;;
esac

stage='build and offline tests'
trap 'echo "Setup stopped during $stage. Review the preceding error." >&2' ERR
echo "Running $stage..."
./setup.sh
stage='offline two-repository demo'
echo "Running $stage..."
./demo.sh
if [[ "${1-}" == --offline ]]; then
  echo 'PASS: offline setup complete.'
  exit 0
fi
stage='local model demo (rerun with ./office-setup.sh --models)'
echo "Running $stage on $OLLAMA_HOST..."
./demo.sh --models
echo 'PASS: office setup complete. Review the answer before registering approved repositories.'
